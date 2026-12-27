"""Add scoped access events, invitations and an admin-only audience for isolation checks."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM

from alembic import op

revision = "0005_workspaces"
down_revision = "0004_identity"


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("admin_only", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_check_constraint(
        "ck_documents_audience", "documents", "NOT admin_only OR visibility = 'organization'"
    )
    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "issued_by", sa.Uuid, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("role", ENUM(name="membership_role_enum", create_type=False), nullable=False),
        sa.Column("token_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "workspace_events",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("actor_id", sa.Uuid, index=True, nullable=False),
        sa.Column("organization_id", sa.Uuid, index=True),
        sa.Column("action", sa.String(48), nullable=False),
        sa.Column("target_id", sa.Uuid),
        sa.Column("role", sa.String(16)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    # Never silently expose restricted documents to all members on rollback.
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM documents WHERE admin_only)
        THEN RAISE EXCEPTION 'Resolve restricted documents before rollback';
        END IF; END $$""")
    op.drop_table("workspace_events")
    op.drop_table("invitations")
    op.drop_constraint("ck_documents_audience", "documents", type_="check")
    op.drop_column("documents", "admin_only")
