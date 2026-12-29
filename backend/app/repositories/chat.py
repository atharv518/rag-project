"""Filter before ranking. Resolve references again for every history read."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChatTurn, Document, DocumentChunk, Source
from app.repositories.evidence import ChatScope, CompanyScope, PublicScope, scoped, visible
from app.schemas.chat import Reference, Turn
from app.schemas.workspace import Citation


def turns(scope: ChatScope):
    query = select(ChatTurn)
    if isinstance(scope, PublicScope):
        return query.where(ChatTurn.guest_id == scope.guest_id)
    org = scope.organization_id if isinstance(scope, CompanyScope) else None
    return query.where(ChatTurn.user_id == scope.user_id, ChatTurn.organization_id == org)


async def references(db: AsyncSession, scope: ChatScope, ids: set[str]):
    if not ids:
        return {}
    query = visible(scope).where(DocumentChunk.id.in_([UUID(key) for key in ids]))
    return {
        str(row.id): Reference.model_validate(row, from_attributes=True)
        for row in await db.execute(query)
    }


def present(turn: ChatTurn, refs: dict[str, Reference]) -> Turn:
    allowed = all(key in refs and refs[key].version == v for key, v in turn.sources.items())
    return Turn(
        key=turn.key,
        feedback=turn.feedback if allowed else None,
        conversation_id=turn.conversation_id,
        created_at=turn.created_at,
        messages=turn.messages if allowed else [],
        sources=[refs[key] for key in turn.sources] if allowed else [],
        unavailable=not allowed,
    )


async def history(db: AsyncSession, scope: ChatScope):
    query = turns(scope).order_by(ChatTurn.created_at.desc()).limit(100)
    rows = (await db.scalars(query)).all()
    refs = await references(db, scope, {key for turn in rows for key in turn.sources})
    return [present(turn, refs) for turn in reversed(rows)]


async def index_states(db: AsyncSession, scope: ChatScope):
    query = scoped(select(Document.status, Document.embedding_model), scope).distinct()
    return (await db.execute(query)).all()


async def rank(db: AsyncSession, scope: ChatScope, model: str, vector: list[float], minimum: float):
    # Materialization prevents global ANN pruning from starving a small tenant.
    eligible = (
        visible(scope)
        .add_columns(DocumentChunk.embedding, Source.digest)
        .outerjoin(Source, (Source.document_id == Document.id) & Source.active)
        .where(Document.embedding_model == model, DocumentChunk.embedding.is_not(None))
        .cte("eligible")
        .prefix_with("MATERIALIZED")
    )
    score = (1 - eligible.c.embedding.cosine_distance(vector)).label("similarity")
    query = (
        select(*(eligible.c[name] for name in Citation.model_fields), eligible.c.digest, score)
        .where(score >= minimum)
        .order_by(score.desc(), eligible.c.id)
        .limit(5)
    )
    return [
        (Citation.model_validate(row, from_attributes=True), row.digest, row.similarity)
        for row in await db.execute(query)
    ]
