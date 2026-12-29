"""One opaque private object per upload. Detached objects await durable cleanup."""

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Source(Base):
    __tablename__ = "document_sources"
    __table_args__ = (
        UniqueConstraint("document_id", "active", name="uq_source_slot"),
        CheckConstraint(
            "state IN ('pending','processing','indexed','failed')", name="ck_source_state"
        ),
        CheckConstraint("active = (state = 'indexed')", name="ck_active_source"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL")
    )
    active: Mapped[bool] = mapped_column(default=False)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    actor_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(255))
    size: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    backend: Mapped[str] = mapped_column(String(16))
    bucket: Mapped[str] = mapped_column(String(100))
    lease: Mapped[UUID | None]
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    failure: Mapped[str | None] = mapped_column(String(32))
    request_id: Mapped[str] = mapped_column(String(128))
    effective_date: Mapped[date | None]


class Publication(Base):
    """Only the parent version is active. Historical rows never retain passage text."""

    __tablename__ = "document_versions"

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    effective_date: Mapped[date | None]
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    digest: Mapped[str | None] = mapped_column(String(64))
