"""Scoped POST streams and reauthorized conversation history."""

import json
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.v1.identity import ACCESS, DB, GUEST, BrowserRoute, Config, Network
from app.api.v1.workspace import company_scope, personal_scope
from app.core.errors import AppError, NotFoundError
from app.db.models import ChatTurn
from app.repositories import chat as repository
from app.repositories.evidence import ChatScope, PublicScope, citation
from app.schemas.chat import Feedback, Question, Turn
from app.schemas.workspace import Citation
from app.services import chat, guest
from app.services.identity import digest

router = APIRouter(tags=["Chat"], route_class=BrowserRoute)
log = structlog.get_logger(__name__)


async def public_scope(request: Request, db: DB):
    return PublicScope(await chat.guest_id(db, request.cookies.get(GUEST, "")))


@router.get("/public/citations/{chunk_id}")
async def public_citation(
    db: DB, scope: Annotated[PublicScope, Depends(public_scope)], chunk_id: UUID
) -> Citation:
    result = await citation(db, scope, chunk_id)
    if not result:
        raise NotFoundError("Source unavailable.")
    return result


def event(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


def register(prefix: str, dependency):
    api = APIRouter(prefix=prefix, route_class=BrowserRoute)
    Workspace = Annotated[ChatScope, Depends(dependency)]

    @api.get("/conversations")
    async def conversations(db: DB, scope: Workspace) -> list[Turn]:
        return await repository.history(db, scope)

    @api.post("/feedback/{key}", status_code=204)
    async def feedback(db: DB, scope: Workspace, key: str, form: Feedback) -> None:
        turn = await db.scalar(repository.turns(scope).where(ChatTurn.key == key).with_for_update())
        if (
            not turn
            or repository.present(
                turn, await repository.references(db, scope, set(turn.sources))
            ).unavailable
        ):
            raise NotFoundError("Exchange unavailable.")
        turn.feedback = form.rating
        await db.commit()

    @api.post(
        "/chat",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def ask(
        request: Request, db: DB, config: Config, network: Network, scope: Workspace, form: Question
    ):
        public = isinstance(scope, PublicScope)
        token = request.cookies.get(GUEST if public else ACCESS, "")
        membership = await chat.authorize(db, scope, token)
        key, previous = await chat.prepare(db, scope, form)
        quota = None
        if public:
            request_type = "chat." + digest(f"{form.conversation_id}:{form.question}")[:40]
            current = await guest.charge(db, config, network, token, form.request_id, request_type)
            quota = current.model_dump(mode="json")
        await db.commit()

        async def stream():
            yield event("start", {"quota": quota})
            try:
                if await request.is_disconnected():
                    return
                turn = await chat.respond(db, scope, token, config, form, key, previous, membership)
                refs = {str(ref.id): ref.version for ref in turn.sources}
                text = turn.messages[1].content
                for index in range(0, len(text), 48):
                    if await request.is_disconnected():
                        return
                    await chat.ensure_current(db, scope, token, refs, membership)
                    await db.commit()
                    yield event("delta", {"text": text[index : index + 48]})
                await chat.ensure_current(db, scope, token, refs, membership)
                yield event("done", turn.model_dump(mode="json"))
            except AppError as exc:
                yield event("error", {"code": exc.error_code, "message": exc.message})
            except Exception as exc:  # noqa: BLE001 - never stream internal diagnostics
                log.error("chat_failed", failure=type(exc).__name__)
                yield event(
                    "error", {"code": "CHAT_FAILED", "message": "Chat interrupted. Try again."}
                )

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
        )

    router.include_router(api)


register("/public", public_scope)
register("/personal", personal_scope)
register("/org/{org_id:uuid}", company_scope)
