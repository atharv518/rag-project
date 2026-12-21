"""
tests/test_models.py

Tests verifying SQLAlchemy ORM models, foreign keys, unique constraints,
pgvector dimension consistency, database session URL helpers, and
offline Alembic SQL generation.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app.core.config import settings
from app.db.models import (
    Base,
    Document,
    DocumentChunk,
    Membership,
    Organization,
    UsageRecord,
    User,
)
from app.db.session import build_connect_args, is_supabase_url, should_use_null_pool


def test_all_core_tables_registered_in_metadata() -> None:
    """All 6 Phase 1 tables exist in SQLAlchemy Base.metadata."""
    expected_tables = {
        "users",
        "organizations",
        "memberships",
        "documents",
        "document_chunks",
        "usage_records",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_membership_unique_constraint_and_foreign_keys() -> None:
    """Memberships enforce UNIQUE(user_id, organization_id) and cascade delete."""
    table = Membership.__table__
    unique_constraints = [c for c in table.constraints if c.name == "uq_membership_user_org"]
    assert len(unique_constraints) == 1
    assert {col.name for col in unique_constraints[0].columns} == {"user_id", "organization_id"}

    fks = {fk.column.table.name: fk.ondelete for fk in table.foreign_keys}
    assert fks["users"] == "CASCADE"
    assert fks["organizations"] == "CASCADE"


def test_document_and_chunk_scope_and_vector_dimension() -> None:
    """Documents and chunks allow optional tenant/owner IDs and use configured vector dim."""
    doc_table = Document.__table__
    assert doc_table.c.organization_id.nullable is True
    assert doc_table.c.owner_user_id.nullable is True

    chunk_table = DocumentChunk.__table__
    assert chunk_table.c.organization_id.nullable is True
    assert chunk_table.c.owner_user_id.nullable is True
    assert chunk_table.c.embedding.type.dim == settings.EMBEDDING_DIMENSIONS


def test_usage_record_supports_anonymous_and_personal_and_org() -> None:
    """UsageRecord allows null user_id and null organization_id for guest/personal modes."""
    usage_table = UsageRecord.__table__
    assert usage_table.c.user_id.nullable is True
    assert usage_table.c.organization_id.nullable is True
    assert usage_table.c.anonymous_identifier.nullable is True


def test_user_and_organization_unique_indexes() -> None:
    """Users.email and Organizations.slug are unique and non-nullable."""
    assert User.__table__.c.email.nullable is False
    assert User.__table__.c.email.unique is True
    assert Organization.__table__.c.slug.nullable is False
    assert Organization.__table__.c.slug.unique is True


def test_session_url_pool_and_ssl_detection() -> None:
    """Supabase and port-6543 URLs select NullPool + SSL + disabled statement cache."""
    local_url = "postgresql+asyncpg://postgres:postgres@localhost:5432/test_db"
    assert is_supabase_url(local_url) is False
    assert should_use_null_pool(local_url) is False
    assert build_connect_args(local_url) == {}

    supa_session = "postgresql+asyncpg://postgres.ref:pass@aws-1-eu-central-1.pooler.supabase.com:5432/postgres"
    assert is_supabase_url(supa_session) is True
    assert should_use_null_pool(supa_session) is True
    assert build_connect_args(supa_session) == {
        "ssl": "require",
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
    }

    supa_tx = "postgresql+asyncpg://postgres.ref:pass@aws-1-eu-central-1.pooler.supabase.com:6543/postgres"
    assert should_use_null_pool(supa_tx) is True
    assert build_connect_args(supa_tx)["statement_cache_size"] == 0


def test_alembic_offline_upgrade_and_downgrade_sql() -> None:
    """Alembic generates valid offline SQL for both upgrade head and downgrade to base."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_exe = Path(sys.executable).parent / "alembic"

    up = subprocess.run(
        [str(alembic_exe), "upgrade", "head", "--sql"],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr
    assert "CREATE EXTENSION IF NOT EXISTS vector" in up.stdout
    assert "CREATE TABLE document_chunks" in up.stdout
    assert "ix_document_chunks_embedding_hnsw" in up.stdout

    down = subprocess.run(
        [str(alembic_exe), "downgrade", "0001_initial_schema:base", "--sql"],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert down.returncode == 0, down.stderr
    assert "DROP TABLE document_chunks" in down.stdout
    assert "DROP TYPE IF EXISTS membership_role_enum" in down.stdout
