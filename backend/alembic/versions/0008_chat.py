"""Private workspace chat and guest history."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0008_chat"
down_revision = "0007_ingestion"


def upgrade():
    op.create_table(
        "chat_turns",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("conversation_id", sa.Uuid, nullable=False, index=True),
        sa.Column("user_id", sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), index=True),
        sa.Column(
            "guest_id", sa.Uuid, sa.ForeignKey("guest_sessions.id", ondelete="CASCADE"), index=True
        ),
        sa.Column(
            "organization_id", sa.Uuid, sa.ForeignKey("organizations.id", ondelete="CASCADE")
        ),
        sa.Column("membership_id", sa.Uuid, sa.ForeignKey("memberships.id", ondelete="CASCADE")),
        sa.Column("messages", JSONB, nullable=False),
        sa.Column("sources", JSONB, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(user_id IS NULL) <> (guest_id IS NULL) AND "
            "(organization_id IS NULL OR user_id IS NOT NULL) AND "
            "(organization_id IS NULL) = (membership_id IS NULL)",
            name="ck_turn_workspace",
        ),
    )
    op.execute("ALTER TABLE chat_turns ENABLE ROW LEVEL SECURITY")


def downgrade():
    op.drop_table("chat_turns")
