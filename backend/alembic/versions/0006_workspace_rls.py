"""Limit direct database access to workspace records. FastAPI uses the table owner."""

from alembic import op

revision = "0006_workspace_rls"
down_revision = "0005_workspaces"


def upgrade() -> None:
    for table in (
        "organizations",
        "memberships",
        "invitations",
        "workspace_events",
        "documents",
        "document_chunks",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    # Preserve protection and any existing policies on tables surviving the rollback.
    pass
