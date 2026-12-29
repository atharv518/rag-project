"""Chunk reads share parent status, version, audience and workspace constraints."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import String, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, DocumentChunk, Membership, WorkspaceEvent
from app.schemas.workspace import Citation


@dataclass(frozen=True)
class PersonalScope:
    user_id: UUID


@dataclass(frozen=True)
class CompanyScope:
    user_id: UUID
    organization_id: UUID


@dataclass(frozen=True)
class PublicScope:
    guest_id: UUID


Scope = PersonalScope | CompanyScope
ChatScope = Scope | PublicScope


def visible(scope: ChatScope):
    query = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.name,
            Document.version,
            DocumentChunk.section,
            DocumentChunk.chunk_index,
            DocumentChunk.page_number,
            DocumentChunk.content,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.status == "indexed")
        .where(
            or_(
                DocumentChunk.chunk_metadata["version"].astext.is_(None),
                DocumentChunk.chunk_metadata["version"].astext == Document.version.cast(String),
            )
        )
    )
    return scoped(query, scope)


def scoped(query, scope: ChatScope):
    if isinstance(scope, PublicScope) and isinstance(scope.guest_id, UUID):
        return query.where(Document.visibility == "public")
    if isinstance(scope, PersonalScope) and isinstance(scope.user_id, UUID):
        return query.where(
            Document.visibility == "personal", Document.owner_user_id == scope.user_id
        )
    if (
        isinstance(scope, CompanyScope)
        and isinstance(scope.organization_id, UUID)
        and isinstance(scope.user_id, UUID)
    ):
        return query.join(Membership, Membership.organization_id == Document.organization_id).where(
            Document.visibility == "organization",
            Document.organization_id == scope.organization_id,
            Membership.user_id == scope.user_id,
            or_(
                ~Document.admin_only,
                Membership.role == "admin",
                Membership.department == Document.department,
                Membership.id == Document.grant_id,
                Membership.role.cast(String) == Document.reader_role,
            ),
        )
    raise ValueError("Explicit workspace required")


async def citation(db: AsyncSession, scope: ChatScope, chunk_id: UUID) -> Citation | None:
    row = (await db.execute(visible(scope).where(DocumentChunk.id == chunk_id))).mappings().first()
    return Citation(**row) if row else None


async def nearest(db: AsyncSession, scope: Scope, vector: list[float]) -> list[Citation]:
    query = (
        visible(scope)
        .where(DocumentChunk.embedding.is_not(None))
        .order_by(DocumentChunk.embedding.cosine_distance(vector))
        .limit(10)
    )
    return [Citation(**row) for row in (await db.execute(query)).mappings()]


async def history(db: AsyncSession, scope: Scope) -> list[Citation]:
    # Re-resolve every reference. Events carry identifiers only, never cached snippets.
    query = (
        visible(scope)
        .join(WorkspaceEvent, WorkspaceEvent.target_id == DocumentChunk.id)
        .where(WorkspaceEvent.actor_id == scope.user_id, WorkspaceEvent.action == "citation.open")
    )
    if isinstance(scope, CompanyScope):
        query = query.where(
            WorkspaceEvent.organization_id == scope.organization_id,
            WorkspaceEvent.created_at >= Membership.created_at,
        )
    else:
        query = query.where(WorkspaceEvent.organization_id.is_(None))
    query = query.order_by(WorkspaceEvent.created_at.desc()).limit(20)
    return [Citation(**row) for row in (await db.execute(query)).mappings()]
