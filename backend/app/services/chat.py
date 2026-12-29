"""Chat retrieval, generation and persistence within one explicit workspace."""

import asyncio
from time import monotonic
from uuid import UUID, uuid4

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    ExternalServiceError,
    NotFoundError,
)
from app.db.models import ChatTurn, GuestSession, Membership, UsageRecord
from app.repositories import chat as repository
from app.repositories.evidence import ChatScope, CompanyScope, PublicScope
from app.schemas.chat import Question, Turn
from app.services import answers, embeddings, identity, insights

log = structlog.get_logger(__name__)


async def guest_id(db: AsyncSession, token: str) -> UUID:
    identifier = await db.scalar(
        select(GuestSession.id).where(
            GuestSession.digest == identity.digest(token), GuestSession.expires_at > func.now()
        )
    )
    if not identifier:
        raise AuthenticationError("Reopen public chat to renew your session.")
    return identifier


async def authorize(db: AsyncSession, scope: ChatScope, token: str) -> UUID | None:
    if isinstance(scope, PublicScope):
        if await guest_id(db, token) != scope.guest_id:
            raise AuthenticationError("Guest session changed.")
        return None
    user = await identity.active_user(db, token)
    if user.id != scope.user_id:
        raise AuthenticationError("Your account changed.")
    if isinstance(scope, CompanyScope):
        membership = await db.scalar(
            select(Membership.id).where(
                Membership.user_id == user.id, Membership.organization_id == scope.organization_id
            )
        )
        if not membership:
            raise NotFoundError("Workspace or resource unavailable.")
        return membership
    return None


async def retrieve(db: AsyncSession, scope: ChatScope, config: Settings, question: str):
    org = scope.organization_id if isinstance(scope, CompanyScope) else None
    states = await repository.index_states(db, scope)
    await db.commit()
    models = {model for state, model in states if state == "indexed"}
    if not models:
        if states:
            raise ConflictError(
                "Documents are processing or failed. Check their indexing status.",
                error_code="INDEX_UNAVAILABLE",
            )
        return []
    embedder = embeddings.provider(config, org, identity.digest(question), question=True)
    providers = [embedder]
    # Existing offline indexes keep their original coordinate space.
    if isinstance(embedder, embeddings.SemanticEmbedder):
        providers.append(embeddings.LocalEmbedder())
    if models.difference(p.model for p in providers):
        raise ConflictError(
            "The workspace needs reindexing for this embedding model.",
            error_code="INDEX_UNAVAILABLE",
        )
    results = []
    for current in providers:
        if current.model not in models:
            continue
        vector = await current.query(question)
        minimum = (
            0.20 if isinstance(current, embeddings.LocalEmbedder) else config.CHAT_MIN_SIMILARITY
        )
        if (
            config.HYBRID_SEARCH
            and config.CHAT_PROVIDER == "extractive"
            and isinstance(current, embeddings.SemanticEmbedder)
            and len(models) == 1
        ):
            matches = await repository.hybrid(
                db, scope, current.model, vector, minimum, question, 0.25
            )
        else:
            matches = await repository.rank(db, scope, current.model, vector, minimum)
        results.extend(answers.Evidence(*row) for row in matches)
    await db.commit()
    if not results and any(state != "indexed" for state, _ in states):
        raise ConflictError(
            "Some documents are processing or failed. Check their indexing status.",
            error_code="INDEX_UNAVAILABLE",
        )
    if len(models) == 1:
        return results[:5]
    return sorted(results, key=lambda e: e.similarity, reverse=True)[:5]


async def ensure_current(
    db: AsyncSession,
    scope: ChatScope,
    token: str,
    versions: dict[str, int],
    membership: UUID | None,
):
    if await authorize(db, scope, token) != membership:
        raise NotFoundError("Workspace or resource unavailable.")
    refs = await repository.references(db, scope, set(versions))
    if {key: ref.version for key, ref in refs.items()} != versions:
        raise ConflictError("Source access changed. Ask again.", error_code="SOURCE_CHANGED")
    return refs


async def prepare(db: AsyncSession, scope: ChatScope, form: Question):
    if form.conversation_id:
        exists = await db.scalar(
            repository.turns(scope).where(ChatTurn.conversation_id == form.conversation_id).limit(1)
        )
        if not exists:
            raise NotFoundError("Conversation unavailable.")
    key = identity.digest(f"chat:{scope}:{form.request_id}")
    previous = await db.scalar(repository.turns(scope).where(ChatTurn.key == key))
    if previous and (
        previous.messages[0]["content"] != form.question
        or form.conversation_id
        and previous.conversation_id != form.conversation_id
    ):
        raise ConflictError("Request ID already used for another turn.")
    return key, previous


async def respond(
    db: AsyncSession,
    scope: ChatScope,
    token: str,
    config: Settings,
    form: Question,
    key: str,
    previous: ChatTurn | None,
    membership: UUID | None,
) -> Turn:
    start = monotonic()
    if previous:
        refs = await ensure_current(db, scope, token, previous.sources, membership)
        await db.commit()
        return repository.present(previous, refs)
    try:
        async with asyncio.timeout(config.LLM_REQUEST_TIMEOUT_SECONDS):
            evidence = await retrieve(db, scope, config, form.question)
            retrieval_ms = round((monotonic() - start) * 1000, 2)
            versions = {str(e.source.id): e.source.version for e in evidence}
            await ensure_current(db, scope, token, versions, membership)
            await db.commit()
            result = (
                await answers.generator(config, scope).answer(form.question, evidence)
                if evidence
                else answers.Answer(answers.REFUSAL)
            )
    except (TimeoutError, httpx.TimeoutException):
        raise ExternalServiceError(
            "The provider timed out. Try again.", error_code="PROVIDER_TIMEOUT"
        ) from None
    except (httpx.HTTPError, KeyError, IndexError, ValueError, RuntimeError, TypeError):
        raise ExternalServiceError("The model is unavailable. Try again.") from None
    sources = {str(source.id): source.version for source in result.sources}
    if any(versions.get(k) != v for k, v in sources.items()):
        raise ExternalServiceError("Could not verify the answer.")
    await ensure_current(db, scope, token, versions, membership)
    public = isinstance(scope, PublicScope)
    org = scope.organization_id if isinstance(scope, CompanyScope) else None
    messages = [
        {"role": "user", "content": form.question},
        {"role": "assistant", "content": result.text},
    ]
    stored = await db.scalar(
        insert(ChatTurn)
        .values(
            key=key,
            conversation_id=form.conversation_id or uuid4(),
            user_id=None if public else scope.user_id,
            guest_id=scope.guest_id if public else None,
            organization_id=org,
            membership_id=membership,
            messages=messages,
            sources=sources,
        )
        .on_conflict_do_nothing()
        .returning(ChatTurn)
    )
    if not stored:
        _, stored = await prepare(db, scope, form)
        if not stored:
            raise ConflictError("Retry this question.")
    elif not public:
        db.add(
            UsageRecord(
                user_id=scope.user_id,
                organization_id=org,
                request_type="chat",
                request_key=key,
                department=select(Membership.department)
                .where(Membership.id == membership)
                .scalar_subquery()
                if org
                else None,
                gap=insights.topic(form.question) if org and not sources else None,
            )
        )
    refs = await ensure_current(db, scope, token, stored.sources, membership)
    await db.commit()
    log.info(
        "chat_completed",
        retrieval_ms=retrieval_ms,
        retrieved=len(evidence),
        cited=len(sources),
        elapsed_ms=round((monotonic() - start) * 1000, 2),
        provider=config.CHAT_PROVIDER,
    )
    return repository.present(stored, refs)
