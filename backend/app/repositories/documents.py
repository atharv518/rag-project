"""Document queries share the same scope predicate as citations and vector search."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.db.models import Document, Source
from app.repositories.evidence import CompanyScope, Scope, scoped
from app.schemas.documents import DocumentInfo


async def listing(db: AsyncSession, scope: Scope) -> list[DocumentInfo]:
    query = select(Document, Source).outerjoin(
        Source, (Source.document_id == Document.id) & ~Source.active
    )
    rows = await db.execute(scoped(query, scope).order_by(Document.created_at.desc(), Document.id))
    result = []
    for doc, candidate in rows:
        audience = "personal"
        if isinstance(scope, CompanyScope):
            audience = "admins" if doc.admin_only else "members"
        replacement = candidate if doc.status == "indexed" else None
        result.append(
            DocumentInfo(
                id=doc.id,
                name=doc.name,
                size=doc.file_size_bytes,
                audience=audience,
                version=doc.version,
                status=doc.status,
                chunks=doc.chunk_count,
                failure=candidate.failure if candidate else None,
                replacement=replacement.state if replacement else None,
                replacement_name=replacement.name if replacement else None,
            )
        )
    return result


async def managed(db: AsyncSession, scope: Scope, doc_id: UUID):
    query = scoped(select(Document), scope).where(Document.id == doc_id)
    doc = await db.scalar(query.with_for_update(of=Document))
    if not doc:
        raise NotFoundError("Workspace or resource unavailable.")
    sources = (await db.scalars(select(Source).where(Source.document_id == doc_id))).all()
    if doc.storage_key and not any(s.id.hex == doc.storage_key for s in sources):
        raise ConflictError("Migrate the legacy storage reference before managing this file.")
    return doc, next((s for s in sources if not s.active), None)
