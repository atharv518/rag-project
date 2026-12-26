"""Browser sessions, guest quotas and idempotent public requests."""

import sqlalchemy as sa

from alembic import op

revision = "0004_identity"
down_revision = "0003_membership_usage"


def upgrade() -> None:
    # Fail rather than choosing an account if existing emails differ only in case.
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)
    op.add_column("usage_records", sa.Column("request_key", sa.String(64)))
    op.create_unique_constraint("uq_usage_request_key", "usage_records", ["request_key"])
    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("access_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("refresh_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("access_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        "used_refresh_tokens",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("auth_sessions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    op.create_table(
        "guest_sessions",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        "rate_buckets",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("count", sa.Integer(), nullable=False),
    )
    # The backend connects as table owner. No browser-facing PostgREST policies.
    for table in (
        "users",
        "usage_records",
        "auth_sessions",
        "used_refresh_tokens",
        "guest_sessions",
        "rate_buckets",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    # Keep RLS on pre-existing tables, including any policies set outside Alembic.
    for table in ("rate_buckets", "guest_sessions", "used_refresh_tokens", "auth_sessions"):
        op.drop_table(table)
    op.drop_column("usage_records", "request_key")
    op.drop_index("uq_users_email_lower", table_name="users")
