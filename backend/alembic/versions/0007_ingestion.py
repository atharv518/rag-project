"""Persist source ownership, work leases and pending object deletion."""

import sqlalchemy as sa

from alembic import op

revision = "0007_ingestion"
down_revision = "0006_workspace_rls"


def upgrade():
    op.add_column("documents", sa.Column("version", sa.Integer, nullable=False, server_default="1"))
    op.add_column("documents", sa.Column("embedding_model", sa.String(100)))
    op.add_column(
        "documents", sa.Column("chunk_count", sa.Integer, nullable=False, server_default="0")
    )
    op.execute("""
        UPDATE documents d SET chunk_count = (
            SELECT count(*) FROM document_chunks c WHERE c.document_id = d.id
        )
    """)
    op.create_table(
        "document_sources",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.Uuid, nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("backend", sa.String(16), nullable=False),
        sa.Column("bucket", sa.String(100), nullable=False),
        sa.Column("lease", sa.Uuid),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("failure", sa.String(32)),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.UniqueConstraint("document_id", "active", name="uq_source_slot"),
        sa.CheckConstraint(
            "state IN ('pending','processing','indexed','failed')", name="ck_source_state"
        ),
        sa.CheckConstraint("active = (state = 'indexed')", name="ck_active_source"),
    )
    op.execute("ALTER TABLE document_sources ENABLE ROW LEVEL SECURITY")
    op.execute("""
        CREATE INDEX ix_source_work ON document_sources(available_at)
        WHERE document_id IS NULL OR state IN ('pending','processing')
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM document_sources) THEN
            RAISE EXCEPTION 'Drain ingestion and remove managed sources before rollback';
          END IF;
        END $$
    """)
    op.drop_table("document_sources")
    op.drop_column("documents", "chunk_count")
    op.drop_column("documents", "embedding_model")
    op.drop_column("documents", "version")
