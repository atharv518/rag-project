"""Enforce document ownership and make the parent the sole authority for chunk scope."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002_document_scope"
down_revision = "0001_initial_schema"


def upgrade() -> None:
    # Refuse to reinterpret existing private data or silently resize embeddings.
    op.execute("""
        LOCK TABLE documents, document_chunks IN ACCESS EXCLUSIVE MODE;
    """)
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT FROM pg_attribute WHERE attrelid = 'document_chunks'::regclass
                AND attname = 'embedding' AND atttypmod = 768 AND atttypid = 'vector'::regtype
            ) THEN
                RAISE EXCEPTION 'Unexpected vector schema. Plan a separate re-index first.';
            END IF;
            IF EXISTS (
                SELECT FROM document_chunks c JOIN documents d ON c.document_id = d.id
                WHERE c.visibility IS DISTINCT FROM d.visibility::text
                OR c.owner_user_id IS DISTINCT FROM d.owner_user_id
                OR c.organization_id IS DISTINCT FROM d.organization_id
            ) THEN
                RAISE EXCEPTION 'Conflicting chunk scope. Review ownership before migrating.';
            END IF;
        END $$;
    """)
    op.create_check_constraint(
        "ck_documents_ownership",
        "documents",
        "(visibility = 'public' AND owner_user_id IS NULL AND organization_id IS NULL) OR "
        "(visibility = 'personal' AND owner_user_id IS NOT NULL AND organization_id IS NULL) OR "
        "(visibility = 'organization' AND owner_user_id IS NULL AND organization_id IS NOT NULL)",
    )
    _owner_fk("CASCADE")
    for name in ("visibility", "owner_user_id", "organization_id"):
        op.drop_column("document_chunks", name)


def _owner_fk(action: str) -> None:
    name = "documents_owner_user_id_fkey"
    op.drop_constraint(name, "documents", type_="foreignkey")
    op.create_foreign_key(name, "documents", "users", ["owner_user_id"], ["id"], ondelete=action)


def downgrade() -> None:
    op.add_column("document_chunks", sa.Column("visibility", sa.String(50)))
    for column, parent, action in (
        ("owner_user_id", "users", "SET NULL"),
        ("organization_id", "organizations", "CASCADE"),
    ):
        op.add_column("document_chunks", sa.Column(column, postgresql.UUID(as_uuid=True)))
        op.create_foreign_key(None, "document_chunks", parent, [column], ["id"], ondelete=action)
    op.execute("""
        UPDATE document_chunks c SET visibility = d.visibility::text,
            organization_id = d.organization_id, owner_user_id = d.owner_user_id
        FROM documents d WHERE d.id = c.document_id
    """)
    op.alter_column("document_chunks", "visibility", nullable=False)
    for column in ("visibility", "owner_user_id", "organization_id"):
        op.create_index(f"ix_document_chunks_{column}", "document_chunks", [column])
    _owner_fk("SET NULL")
    op.drop_constraint("ck_documents_ownership", "documents", type_="check")
