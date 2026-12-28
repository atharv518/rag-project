"""Reserve private storage before writing. Recheck authorization before linking."""

import asyncio
import hashlib
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppValidationError, ConflictError, ExternalServiceError
from app.db.models import Document, Source
from app.repositories.documents import managed
from app.repositories.evidence import CompanyScope, Scope
from app.services import workspace
from app.services.identity import active_user
from app.services.passages import extract
from app.services.storage import storage


def organization(scope: Scope):
    return scope.organization_id if isinstance(scope, CompanyScope) else None


async def submit(
    db: AsyncSession,
    config: Settings,
    scope: Scope,
    access: str,
    request_id: str,
    name: str,
    kind: str,
    data: bytes,
    admins: bool,
    doc_id: UUID | None,
):
    try:
        await extract(data, kind, check=True)
    except TimeoutError:
        raise AppValidationError("File validation timed out.") from None
    # Until linked, this reservation is an orphan. Crash recovery will reclaim it.
    source = Source(
        actor_id=scope.user_id,
        name=name,
        size=len(data),
        digest=hashlib.sha256(data).hexdigest(),
        backend=config.STORAGE_BACKEND,
        bucket=config.STORAGE_BUCKET_DOCUMENTS,
        available_at=func.now() + timedelta(minutes=5),
        request_id=request_id[:128],
    )
    db.add(source)
    await db.commit()
    try:
        async with asyncio.timeout(60):
            await storage(config, source).put(source.id, data)
    except Exception:  # noqa: BLE001 - suppress private storage diagnostics
        raise ExternalServiceError("Private storage unavailable.") from None

    actor = await active_user(db, access)
    org = organization(scope)
    if actor.id != scope.user_id:
        await workspace.deny(db, actor.id, org, "document.denied")
    if org:
        await workspace.resolve(db, scope.user_id, org, admin=True, write=True)
    if doc_id:
        doc, candidate = await managed(db, scope, doc_id)
        if candidate:
            if candidate.state != "failed":
                raise ConflictError("An upload is already being indexed.")
            candidate.document_id = None
            candidate.available_at = func.now()
            await db.flush()
        if doc.status != "indexed":
            doc.name, doc.file_type, doc.file_size_bytes = name, kind, len(data)
            doc.status, doc.error_message = "pending", None
    else:
        doc = Document(
            name=name,
            file_type=kind,
            file_size_bytes=len(data),
            uploaded_by=actor.id,
            visibility="organization" if org else "personal",
            admin_only=admins,
            organization_id=org,
            owner_user_id=None if org else actor.id,
        )
        db.add(doc)
        await db.flush()
    reservation = await db.scalar(
        select(Source)
        .where(
            Source.id == source.id, Source.document_id.is_(None), Source.available_at > func.now()
        )
        .with_for_update()
    )
    if not reservation:
        raise ConflictError("Upload reservation expired.")
    source.document_id = doc.id
    source.available_at = func.now()
    workspace.event(db, actor.id, org, "document.replace" if doc_id else "document.upload", doc.id)
    await db.commit()
    return doc.id


async def retry(db: AsyncSession, scope: Scope, doc_id: UUID, request_id: str):
    doc, source = await managed(db, scope, doc_id)
    if not source or source.state != "failed":
        raise ConflictError("Only failed jobs can be retried.")
    source.state, source.failure, source.lease = "pending", None, None
    source.available_at = func.now()
    source.request_id = request_id[:128]
    if doc.status != "indexed":
        doc.status, doc.error_message = "pending", None
    workspace.event(db, scope.user_id, organization(scope), "document.retry", doc_id)
    await db.commit()


async def remove(db: AsyncSession, scope: Scope, doc_id: UUID):
    await managed(db, scope, doc_id)
    await db.execute(
        update(Source)
        .where(Source.document_id == doc_id)
        .values(document_id=None, available_at=func.now())
    )
    await db.execute(delete(Document).where(Document.id == doc_id))
    workspace.event(db, scope.user_id, organization(scope), "document.delete", doc_id)
    await db.commit()
