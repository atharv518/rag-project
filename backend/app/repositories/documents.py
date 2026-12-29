"""Document queries share the same scope predicate as citations and vector search."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import ConflictError, NotFoundError
from app.db.models import Document, Membership, Publication, Source
from app.repositories.evidence import CompanyScope, Scope, scoped
from app.schemas.documents import DocumentInfo, VersionInfo


async def listing(db: AsyncSession, scope: Scope) -> list[DocumentInfo]:
    recipient = aliased(Membership)
    query = (
        select(Document, Source, recipient.user_id, Publication)
        .outerjoin(
            Publication,
            (Publication.document_id == Document.id) & (Publication.version == Document.version),
        )
        .outerjoin(Source, (Source.document_id == Document.id) & ~Source.active)
        .outerjoin(
            recipient,
            (recipient.id == Document.grant_id)
            & (recipient.organization_id == Document.organization_id),
        )
    )
    rows = await db.execute(scoped(query, scope).order_by(Document.created_at.desc(), Document.id))
    result = []
    for doc, candidate, recipient_id, publication in rows:
        audience = "personal"
        if isinstance(scope, CompanyScope):
            audience = "admins" if doc.admin_only else "members"
            if doc.department:
                audience = "department:" + doc.department
            elif doc.reader_role:
                audience = "role:" + doc.reader_role
            elif doc.grant_id:
                audience = "grant"
        replacement = candidate if doc.status == "indexed" else None
        result.append(
            DocumentInfo(
                id=doc.id,
                name=doc.name,
                size=doc.file_size_bytes,
                audience=audience,
                recipient_id=recipient_id,
                version=doc.version,
                connector=doc.connector,
                origin=doc.origin,
                active=doc.status == "indexed",
                indexed_at=publication.indexed_at if publication else None,
                effective_date=publication.effective_date if publication else None,
                status=doc.status,
                chunks=doc.chunk_count,
                failure=candidate.failure if candidate else None,
                replacement=replacement.state if replacement else None,
                replacement_name=replacement.name if replacement else None,
            )
        )
    return result


async def versions(db: AsyncSession, scope: Scope, doc_id: UUID) -> list[VersionInfo]:
    query = (
        select(
            Publication.version,
            Publication.indexed_at,
            Publication.effective_date,
            (Publication.version == Document.version).label("active"),
        )
        .join(Document, Document.id == Publication.document_id)
        .where(Document.id == doc_id, Document.status == "indexed")
        .order_by(Publication.version.desc())
    )
    rows = (await db.execute(scoped(query, scope))).mappings().all()
    if not rows:
        raise NotFoundError("No published versions available.")
    return [VersionInfo(**row) for row in rows]


async def managed(db: AsyncSession, scope: Scope, doc_id: UUID):
    query = scoped(select(Document), scope).where(Document.id == doc_id)
    doc = await db.scalar(
        query.with_for_update(of=Document).execution_options(populate_existing=True)
    )
    if not doc:
        raise NotFoundError("Workspace or resource unavailable.")
    sources = (await db.scalars(select(Source).where(Source.document_id == doc_id))).all()
    if doc.storage_key and not any(s.id.hex == doc.storage_key for s in sources):
        raise ConflictError("Migrate the legacy storage reference before managing this file.")
    return doc, next((s for s in sources if not s.active), None)
