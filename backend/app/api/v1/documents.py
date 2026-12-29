"""Authorize before consuming a bounded raw upload. Never accept owner or bucket fields."""

import asyncio
from datetime import UTC, date, datetime
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request

from app.api.v1.identity import ACCESS, DB, BodyTooLarge, BrowserRoute, Config
from app.api.v1.workspace import Actor, Admin, company_scope, limited, personal_scope
from app.core.errors import AppValidationError, ConflictError, RateLimitError
from app.repositories.documents import listing, managed, versions
from app.repositories.evidence import CompanyScope, Scope
from app.schemas.documents import Accepted, DocumentInfo, VersionInfo
from app.services import connectors, documents
from app.services.passages import MEDIA, validate_name

router = APIRouter(tags=["Documents"])
UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            media: {"schema": {"type": "string", "format": "binary"}} for media in MEDIA.values()
        },
    }
}


class UploadRoute(BrowserRoute):
    stream_upload = True


async def admin_scope(user: Actor, company: Admin):
    return CompanyScope(user.id, company.id)


connections = APIRouter(prefix="/org/{org_id:uuid}/connectors", route_class=BrowserRoute)


@connections.get("")
async def approved_sources(config: Config, company: Admin):
    return config.CONNECTORS.get(company.id, {})


@connections.post("/{key}/sync", dependencies=limited)
async def sync_source(
    request: Request,
    db: DB,
    config: Config,
    scope: Annotated[CompanyScope, Depends(admin_scope)],
    key: str,
):
    queue = request.app.state.ingestion
    if queue.uploads.locked():
        raise RateLimitError("Upload capacity reached. Please retry.")
    async with queue.uploads:
        result = await connectors.sync(
            db, config, scope, request.cookies.get(ACCESS, ""), request.state.request_id, key
        )
    queue.wake.set()
    return result


router.include_router(connections)


async def receive(request: Request, limit: int) -> bytes:
    data = bytearray()
    try:
        async with asyncio.timeout(60):
            async for part in request.stream():
                if len(data) + len(part) > limit:
                    raise BodyTooLarge("File exceeds the upload limit.")
                data.extend(part)
    except TimeoutError:
        raise AppValidationError("File upload timed out.") from None
    if not data:
        raise AppValidationError("Choose a non-empty file.")
    return bytes(data)


async def upload_scope(user: Actor, org_id: UUID):
    return CompanyScope(user.id, org_id)


def routes(prefix: str, read_scope, write_scope):
    api = APIRouter(prefix=prefix, route_class=BrowserRoute)
    uploads = APIRouter(prefix=prefix, route_class=UploadRoute, dependencies=limited)
    Reader = Annotated[Scope, Depends(read_scope)]
    Writer = Annotated[Scope, Depends(write_scope)]
    Uploader = Annotated[
        Scope, Depends(upload_scope if write_scope is admin_scope else personal_scope)
    ]

    @api.get("")
    async def list_documents(db: DB, scope: Reader) -> list[DocumentInfo]:
        return await listing(db, scope)

    @api.get("/{doc_id}/versions")
    async def list_versions(db: DB, scope: Reader, doc_id: UUID) -> list[VersionInfo]:
        return await versions(db, scope, doc_id)

    @uploads.post("", status_code=202, openapi_extra=UPLOAD)
    @uploads.post("/{doc_id}/replace", status_code=202, openapi_extra=UPLOAD)
    async def upload_document(
        request: Request,
        db: DB,
        config: Config,
        scope: Uploader,
        x_file_name: Annotated[str, Header(description="Percent-encoded UTF-8 filename")],
        x_audience: Annotated[str | None, Header(max_length=80)] = None,
        x_effective_date: Annotated[date | None, Header()] = None,
        doc_id: UUID | None = None,
    ) -> Accepted:
        if x_effective_date and x_effective_date > datetime.now(UTC).date():
            raise AppValidationError("Choose today or an earlier effective date.")
        if request.query_params or (x_audience and (doc_id or not isinstance(scope, CompanyScope))):
            raise AppValidationError("Scope and existing audience are fixed by the workspace.")
        if isinstance(scope, CompanyScope):
            await documents.audience_fields(db, scope, x_audience or "admins", bool(doc_id))
        if doc_id:
            current, candidate = await managed(db, scope, doc_id)
            if current.connector:
                raise ConflictError("Sync the connected source to replace it.")
            if candidate and candidate.state != "failed":
                raise ConflictError("An upload is already being indexed.")
        # Release membership locks and the pool connection during client and storage I/O.
        await db.commit()
        name = unquote(x_file_name).strip()
        kind = validate_name(name, request.headers.get("content-type", ""))
        queue = request.app.state.ingestion
        if queue.uploads.locked():
            raise RateLimitError("Upload capacity reached. Please retry.")
        async with queue.uploads:
            data = await receive(request, config.MAX_UPLOAD_SIZE_MB << 20)
            result = await documents.submit(
                db,
                config,
                scope,
                request.cookies.get(ACCESS, ""),
                request.state.request_id,
                name,
                kind,
                data,
                x_audience or "admins",
                doc_id,
                effective_date=x_effective_date,
            )
        queue.wake.set()
        return Accepted(id=result)

    @api.post("/{doc_id}/reindex", status_code=202, dependencies=limited)
    async def reindex_document(
        request: Request, db: DB, config: Config, scope: Writer, doc_id: UUID
    ) -> Accepted:
        await documents.reindex(
            db, config, scope, request.cookies.get(ACCESS, ""), request.state.request_id, doc_id
        )
        request.app.state.ingestion.wake.set()
        return Accepted(id=doc_id)

    @api.post("/{doc_id}/retry", status_code=202, dependencies=limited)
    async def retry_document(request: Request, db: DB, scope: Writer, doc_id: UUID) -> Accepted:
        await documents.retry(db, scope, doc_id, request.state.request_id)
        request.app.state.ingestion.wake.set()
        return Accepted(id=doc_id)

    @api.post("/{doc_id}/delete", status_code=204, dependencies=limited)
    async def delete_document(request: Request, db: DB, scope: Writer, doc_id: UUID) -> None:
        await documents.remove(db, scope, doc_id)
        request.app.state.ingestion.wake.set()

    router.include_router(api)
    router.include_router(uploads)


routes("/personal/documents", personal_scope, personal_scope)
routes("/org/{org_id:uuid}/documents", company_scope, admin_scope)
