"""Reserve private storage before writing. Recheck authorization before linking."""

import asyncio
import hashlib
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppValidationError, ConflictError, ExternalServiceError
from app.db.models import Document, Membership, Source
from app.repositories.documents import managed
from app.repositories.evidence import CompanyScope, Scope
from app.services import workspace
from app.services.identity import active_user
from app.services.passages import extract
from app.services.storage import storage


def organization(scope: Scope):
    return scope.organization_id if isinstance(scope, CompanyScope) else None


async def audience_fields(db, scope: CompanyScope, audience: str, replacement: bool):
    org, actor = scope.organization_id, scope.user_id
    await workspace.resolve(db, actor, org, admin=False, write=True)
    member = await workspace.membership(db, actor, org)
    admin = member.role == "admin"
    if not admin and (replacement or member.role != "manager"):
        await workspace.deny(db, actor, org, "upload.denied")
    if audience == "members" and (admin or member.can_publish):
        return {"admin_only": False}
    if audience == "admins" and admin:
        return {"admin_only": True}
    kind, _, value = audience.partition(":")
    if (
        kind == "department"
        and value
        and (
            value == member.department
            or (
                admin
                and await db.scalar(
                    select(Membership.id).where(
                        Membership.organization_id == org, Membership.department == value
                    )
                )
            )
        )
    ):
        return {"admin_only": True, "department": value}
    if admin and kind == "role" and value in ("manager", "employee"):
        return {"admin_only": True, "reader_role": value}
    if admin and kind == "grant":
        try:
            target = UUID(value)
        except ValueError:
            raise AppValidationError("Invalid recipient.") from None
        recipient = await db.scalar(
            select(Membership).where(
                Membership.organization_id == org, Membership.user_id == target
            )
        )
        if recipient:
            return {"admin_only": True, "grant_id": recipient.id}
    if admin:
        raise AppValidationError("Choose a valid company audience.")
    await workspace.deny(db, actor, org, "upload.denied")


async def submit(
    db: AsyncSession,
    config: Settings,
    scope: Scope,
    access: str,
    request_id: str,
    name: str,
    kind: str,
    data: bytes,
    audience: str,
    doc_id: UUID | None,
    expected_source: str | None = None,
    *,
    effective_date: date | None = None,
    connector: str | None = None,
    origin: str | None = None,
    expected_version: int | None = None,
):
    try:
        await extract(data, kind, check=True)
    except TimeoutError:
        raise AppValidationError("File validation timed out.") from None
    # Until linked, this reservation is an orphan. Crash recovery will reclaim it.
    source = Source(
        effective_date=effective_date,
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
    fields = await audience_fields(db, scope, audience, bool(doc_id)) if org else {}
    if doc_id:
        doc, candidate = await managed(db, scope, doc_id)
        if (
            doc.connector != connector
            or doc.origin != origin
            or (expected_version is not None and expected_version != doc.version)
        ):
            raise ConflictError("Source changed. Refresh the connected document.")
        if expected_source and (doc.storage_key != expected_source or candidate):
            raise ConflictError("Source changed during re-indexing.")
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
        if connector and await db.scalar(
            select(Document.id).where(
                Document.organization_id == org, Document.connector == connector
            )
        ):
            raise ConflictError("Another sync already created this document.")
        doc = Document(
            connector=connector,
            origin=origin,
            name=name,
            file_type=kind,
            file_size_bytes=len(data),
            uploaded_by=actor.id,
            visibility="organization" if org else "personal",
            **fields,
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
    action = "connector.sync" if connector else "document.replace" if doc_id else "document.upload"
    workspace.event(db, actor.id, org, "document.reindex" if expected_source else action, doc.id)
    await db.commit()
    return doc.id


async def reindex(db, config, scope, access, request_id, doc_id):
    doc, candidate = await managed(db, scope, doc_id)
    source = await db.scalar(select(Source).where(Source.document_id == doc_id, Source.active))
    if doc.connector:
        raise ConflictError("Sync the connected document instead.")
    if candidate or not source or doc.storage_key != source.id.hex:
        raise ConflictError("Re-index requires an indexed file with no pending replacement.")
    await db.commit()
    try:
        data = await storage(config, source).read(source.id, source.size)
    except Exception:  # noqa: BLE001 - hide private storage details
        raise ExternalServiceError("Private storage unavailable.") from None
    if hashlib.sha256(data).hexdigest() != source.digest:
        raise ConflictError("Stored file changed. Replace the document.")
    await submit(
        db,
        config,
        scope,
        access,
        request_id,
        source.name,
        source.name.rsplit(".", 1)[1].lower(),
        data,
        "admins",
        doc_id,
        source.id.hex,
        effective_date=source.effective_date,
    )


async def retry(db: AsyncSession, scope: Scope, doc_id: UUID, request_id: str):
    doc, source = await managed(db, scope, doc_id)
    if doc.connector:
        raise ConflictError("Sync again to recheck source access.")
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
