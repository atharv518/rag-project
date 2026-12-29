"""
app/db/models/document.py

SQLAlchemy ORM model for the 'documents' table.
Tracks uploaded files, their storage references, processing status, and visibility scope.
"""

from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.document_chunk import DocumentChunk
    from app.db.models.organization import Organization
    from app.db.models.user import User


class DocumentStatus(str, enum.Enum):
    """Lifecycle statuses for document ingestion."""

    pending = "pending"
    processing = "processing"
    indexed = "indexed"
    failed = "failed"


class DocumentVisibility(str, enum.Enum):
    """Visibility scope of documents."""

    public = "public"
    personal = "personal"
    organization = "organization"


class Document(Base, TimestampMixin):
    """Document entity representing an uploaded knowledge file."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "connector", name="uq_company_connector"),
        CheckConstraint(
            "(connector IS NULL AND origin IS NULL) OR "
            "(connector IS NOT NULL AND origin IS NOT NULL AND visibility = 'organization')",
            name="ck_connector_origin",
        ),
        CheckConstraint(
            "num_nonnulls(department, grant_id, reader_role) = 0 OR "
            "(admin_only AND num_nonnulls(department, grant_id, reader_role) = 1)",
            name="ck_document_restriction",
        ),
        CheckConstraint(
            "NOT admin_only OR visibility = 'organization'", name="ck_documents_audience"
        ),
        CheckConstraint(
            "(visibility = 'public' AND owner_user_id IS NULL AND organization_id IS NULL) OR "
            "(visibility = 'personal' AND owner_user_id IS NOT NULL AND organization_id IS NULL) OR "
            "(visibility = 'organization' AND owner_user_id IS NULL AND organization_id IS NOT NULL)",
            name="ck_documents_ownership",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    admin_only: Mapped[bool] = mapped_column(Boolean, server_default=false(), nullable=False)
    department: Mapped[str | None] = mapped_column(String(48))
    # Opaque membership IDs are never reused. Removing a member leaves the file restricted.
    grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reader_role: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    connector: Mapped[str | None] = mapped_column(String(64))
    origin: Mapped[str | None] = mapped_column(String(1024))
    embedding_model: Mapped[str | None] = mapped_column(String(100))
    chunk_count: Mapped[int] = mapped_column(Integer, server_default="0")
    storage_key: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )
    storage_bucket: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )
    file_type: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    file_size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, name="document_status_enum", native_enum=True),
        default=DocumentStatus.pending,
        nullable=False,
        index=True,
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    visibility: Mapped[DocumentVisibility] = mapped_column(
        Enum(DocumentVisibility, name="document_visibility_enum", native_enum=True),
        default=DocumentVisibility.personal,
        nullable=False,
        index=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Relationships
    organization: Mapped[Organization | None] = relationship(
        "Organization",
        back_populates="documents",
    )
    owner_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[owner_user_id],
        back_populates="owned_documents",
    )
    chunks: Mapped[list[DocumentChunk]] = relationship(
        "DocumentChunk",
        back_populates="document",
        cascade="all, delete-orphan",
    )


@event.listens_for(Document, "before_insert")
@event.listens_for(Document, "before_update")
def validate_ownership(mapper, connection, target: Document) -> None:
    """Validate after SQLAlchemy synchronizes relationship foreign keys."""
    expected = {
        DocumentVisibility.public: (False, False),
        DocumentVisibility.personal: (True, False),
        DocumentVisibility.organization: (False, True),
    }
    visibility = target.visibility if target.visibility is not None else DocumentVisibility.personal
    actual = (target.owner_user_id is not None, target.organization_id is not None)
    if expected.get(visibility) != actual:
        raise ValueError("Document owner and organization must match visibility")
