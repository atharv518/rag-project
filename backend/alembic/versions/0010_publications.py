"""Document publication ledger and organization-scoped connector provenance."""

import sqlalchemy as sa

from alembic import op

revision = "0010_publications"
down_revision = "0009_administration"


def upgrade():
    op.add_column("document_sources", sa.Column("effective_date", sa.Date()))
    op.add_column("documents", sa.Column("connector", sa.String(64)))
    op.add_column("documents", sa.Column("origin", sa.String(1024)))
    op.create_unique_constraint(
        "uq_company_connector", "documents", ["organization_id", "connector"]
    )
    op.create_check_constraint(
        "ck_connector_origin",
        "documents",
        "(connector IS NULL AND origin IS NULL) OR "
        "(connector IS NOT NULL AND origin IS NOT NULL AND visibility = 'organization')",
    )
    op.create_table(
        "document_versions",
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("effective_date", sa.Date()),
        sa.Column("indexed_at", sa.DateTime(timezone=True)),
        sa.Column("digest", sa.String(64)),
    )
    op.execute("ALTER TABLE document_versions ENABLE ROW LEVEL SECURITY")
    # Never fabricate publication times or effective dates for pre-migration versions.
    op.execute("""
        INSERT INTO document_versions (document_id, version, digest)
        SELECT d.id, d.version, s.digest FROM documents d
        LEFT JOIN document_sources s ON s.document_id = d.id AND s.active
        WHERE d.status = 'indexed'
    """)


def downgrade():
    op.drop_table("document_versions")
    op.drop_constraint("ck_connector_origin", "documents")
    op.drop_constraint("uq_company_connector", "documents")
    op.drop_column("documents", "origin")
    op.drop_column("documents", "connector")
    op.drop_column("document_sources", "effective_date")
