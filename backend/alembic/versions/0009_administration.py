"""Team permissions, answer reviews and documentation assignments."""

import sqlalchemy as sa

from alembic import op

revision = "0009_administration"
down_revision = "0008_chat"


def upgrade():
    op.add_column("memberships", sa.Column("department", sa.String(48)))
    for name in ("can_invite", "can_publish"):
        op.add_column(
            "memberships", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.add_column("documents", sa.Column("department", sa.String(48)))
    op.add_column("documents", sa.Column("grant_id", sa.Uuid()))
    op.add_column("documents", sa.Column("reader_role", sa.String(16)))
    op.create_check_constraint(
        "ck_document_restriction",
        "documents",
        "num_nonnulls(department, grant_id, reader_role) = 0 OR "
        "(admin_only AND num_nonnulls(department, grant_id, reader_role) = 1)",
    )
    op.add_column("usage_records", sa.Column("department", sa.String(48)))
    op.add_column("usage_records", sa.Column("gap", sa.String(48)))
    op.create_index("ix_company_usage", "usage_records", ["organization_id", "created_at"])
    op.add_column("chat_turns", sa.Column("feedback", sa.String(32)))
    op.add_column(
        "workspace_events",
        sa.Column("outcome", sa.String(16), nullable=False, server_default="success"),
    )
    op.execute("UPDATE workspace_events SET outcome='denied' WHERE action LIKE '%.denied'")
    op.create_table(
        "documentation_tasks",
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("topic", sa.String(48), primary_key=True),
        sa.Column(
            "assignee",
            sa.Uuid(),
            sa.ForeignKey("memberships.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.execute("ALTER TABLE documentation_tasks ENABLE ROW LEVEL SECURITY")


def downgrade():
    op.drop_table("documentation_tasks")
    op.drop_column("workspace_events", "outcome")
    op.drop_column("chat_turns", "feedback")
    op.drop_index("ix_company_usage", table_name="usage_records")
    op.drop_constraint("ck_document_restriction", "documents")
    for table, columns in [
        ("usage_records", ("department", "gap")),
        ("documents", ("department", "grant_id", "reader_role")),
        ("memberships", ("department", "can_invite", "can_publish")),
    ]:
        for name in columns:
            op.drop_column(table, name)
