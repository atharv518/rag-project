"""Invitation digests and append-only application events. Never store raw invitation codes."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.membership import MembershipRole


class Invitation(Base):
    __tablename__ = "invitations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    issued_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[MembershipRole] = mapped_column(Enum(MembershipRole, name="membership_role_enum"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceEvent(Base):
    __tablename__ = "workspace_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Retain identifiers even after deletion, including attempted unknown organization IDs.
    actor_id: Mapped[UUID] = mapped_column(index=True)
    organization_id: Mapped[UUID | None] = mapped_column(index=True)
    outcome: Mapped[str] = mapped_column(String(16), server_default="success")
    action: Mapped[str] = mapped_column(String(48))
    target_id: Mapped[UUID | None]
    role: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentationTask(Base):
    __tablename__ = "documentation_tasks"
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    topic: Mapped[str] = mapped_column(String(48), primary_key=True)
    assignee: Mapped[UUID] = mapped_column(ForeignKey("memberships.id", ondelete="CASCADE"))
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
