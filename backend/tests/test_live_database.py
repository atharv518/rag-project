"""Exercise real migrations only in a fresh database on the fixed loopback test service."""

import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db import session
from app.db.models import Document, DocumentVisibility
from app.db.session import create_async_db_engine

ROOT = Path(__file__).resolve().parents[1]
# Never accept a caller-supplied host, database name or DSN for destructive tests.
SERVER = "nova_test:test_only@127.0.0.1:55432"
TABLES = {"users", "organizations", "memberships", "documents", "document_chunks", "usage_records"}
ENUMS = {"document_status_enum", "document_visibility_enum", "membership_role_enum"}


async def migrate(name, direction, revision, *, conflict=False):
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        direction,
        revision,
        cwd=ROOT,
        env={
            **os.environ,
            "DATABASE_URL": f"postgresql+asyncpg://{SERVER}/{name}",
            "RAG_IGNORE_DOTENV": "1",
            "APP_ENV": "testing",
        },
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await proc.communicate()
    if conflict:
        assert proc.returncode != 0 and b"Conflicting chunk scope" in output, output
    else:
        assert proc.returncode == 0, output.decode(errors="replace")


async def verify_schema(db):
    tables = await db.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")
    assert {r[0] for r in tables} == TABLES | {"alembic_version"}
    enums = await db.fetch("SELECT typname FROM pg_type WHERE typtype='e'")
    assert ENUMS <= {r[0] for r in enums}
    assert await db.fetchval("SELECT extversion FROM pg_extension WHERE extname='vector'")
    assert (
        await db.fetchval("""
        SELECT atttypmod FROM pg_attribute
        WHERE attrelid='document_chunks'::regclass AND attname='embedding'
    """)
        == 768
    )
    assert await db.fetchval("""
        SELECT EXISTS(SELECT FROM pg_indexes WHERE tablename='document_chunks'
        AND indexdef LIKE '%USING hnsw (embedding vector_cosine_ops)%')
    """)
    assert (
        await db.fetchval("""
        SELECT count(*) FROM pg_constraint WHERE contype='f'
        AND conrelid IN ('documents'::regclass,'document_chunks'::regclass,'memberships'::regclass)
    """)
        == 6
    )


async def exercise(db):
    user, org, doc = uuid4(), uuid4(), uuid4()
    await db.execute("INSERT INTO users(id,email) VALUES($1,'test@example.invalid')", user)
    await db.execute("INSERT INTO organizations(id,name,slug) VALUES($1,'Test','test')", org)
    membership = "INSERT INTO memberships VALUES($1,$2,$3,'employee',now())"
    await db.execute(membership, uuid4(), user, org)
    with pytest.raises(asyncpg.UniqueViolationError):
        await db.execute(membership, uuid4(), user, org)
    await verify_identity_rules(db, user, org)
    insert = """INSERT INTO documents(id, name, visibility, owner_user_id, organization_id)
                VALUES ($1, 'test', $2, $3, $4)"""
    await db.execute(insert, doc, "personal", user, None)
    await db.execute(insert, uuid4(), "public", None, None)
    await db.execute(insert, uuid4(), "organization", None, org)
    for visibility, owner, company in [
        ("personal", None, None),
        ("personal", user, org),
        ("public", user, None),
        ("public", None, org),
        ("organization", None, None),
        ("organization", user, org),
    ]:
        with pytest.raises(asyncpg.CheckViolationError):
            await db.execute(insert, uuid4(), visibility, owner, company)
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(insert, uuid4(), "personal", uuid4(), None)
    chunk = """INSERT INTO document_chunks(id,document_id,content,embedding)
               VALUES($1,$2,$3,$4::text::vector)"""
    a, b = str([1, 0] + [0] * 766), str([0, 1] + [0] * 766)
    await db.execute(chunk, uuid4(), doc, "near", a)
    await db.execute(chunk, uuid4(), doc, "far", b)
    with pytest.raises(asyncpg.DataError, match="dimensions"):
        await db.execute(chunk, uuid4(), doc, "invalid", "[1,0]")
    assert (
        await db.fetchval(
            """
        SELECT c.content FROM document_chunks c JOIN documents d ON c.document_id=d.id
        WHERE d.visibility='personal' AND d.owner_user_id=$1
        ORDER BY c.embedding <=> $2::text::vector LIMIT 1
    """,
            user,
            a,
        )
        == "near"
    )
    return user


async def verify_identity_rules(db, user, org):
    usage = """INSERT INTO usage_records(id,user_id,organization_id,anonymous_identifier,request_type)
               VALUES($1,$2,$3,$4,'test')"""
    for fields in [(user, org, None), (user, None, None), (None, None, "guest")]:
        await db.execute(usage, uuid4(), *fields)
    for fields in [
        (None, org, "guest"),
        (None, None, " "),
        (user, None, "guest"),
        (None, None, None),
    ]:
        with pytest.raises(asyncpg.CheckViolationError):
            await db.execute(usage, uuid4(), *fields)

    await db.execute("UPDATE memberships SET role='admin' WHERE user_id=$1", user)
    with pytest.raises(asyncpg.CheckViolationError, match="successor"):
        await db.execute("DELETE FROM memberships WHERE user_id=$1", user)
    with pytest.raises(asyncpg.CheckViolationError, match="successor"):
        await db.execute("UPDATE memberships SET role='employee' WHERE user_id=$1", user)
    successor = uuid4()
    async with db.transaction():
        await db.execute("UPDATE memberships SET role='employee' WHERE user_id=$1", user)
        await db.execute("INSERT INTO users(id,email) VALUES($1,'next@example.invalid')", successor)
        await db.execute(
            "INSERT INTO memberships VALUES($1,$2,$3,'admin',now())", uuid4(), successor, org
        )


@pytest.mark.skipif(os.getenv("NOVA_LIVE_TESTS") != "1", reason="requires Compose test-db")
async def test_live_round_trip(client, monkeypatch):
    admin = await asyncpg.connect(f"postgresql://{SERVER}/nova_test", timeout=5)
    name = "nova_audit_" + uuid4().hex
    try:
        identity = await admin.fetchrow("SELECT current_database(), current_user")
        if tuple(identity) != ("nova_test", "nova_test"):
            raise RuntimeError("Refusing unexpected test service")
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        try:
            await run_checks(name, client, monkeypatch)
        finally:
            await admin.execute(f'DROP DATABASE "{name}"')
    finally:
        await admin.close()


async def run_checks(name, client, monkeypatch):
    engine = create_async_db_engine(f"postgresql+asyncpg://{SERVER}/{name}")
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr(session, "async_session_maker", sessions)
    db = await asyncpg.connect(f"postgresql://{SERVER}/{name}")
    try:
        assert (await client.get("/api/v1/health")).status_code == 503
        await migrate(name, "upgrade", "head")
        await verify_schema(db)
        assert (await client.get("/api/v1/health")).status_code == 200
        async with sessions() as orm:
            orm.add(Document(name="orphan", visibility=DocumentVisibility.personal))
            with pytest.raises(ValueError, match="match visibility"):
                await orm.flush()
        user = await exercise(db)
        await migrate(name, "downgrade", "0001_initial_schema")
        assert (
            await db.fetchval(
                "SELECT count(*) FROM document_chunks WHERE owner_user_id=$1 AND visibility='personal'",
                user,
            )
            == 2
        )
        await db.execute("UPDATE document_chunks SET visibility='public'")
        await migrate(name, "upgrade", "head", conflict=True)
        await db.execute("UPDATE document_chunks SET visibility='personal'")
        await migrate(name, "upgrade", "head")
        await db.execute("DELETE FROM users WHERE id=$1", user)
        assert await db.fetchval("SELECT count(*) FROM usage_records") == 1
        assert await db.fetchval("SELECT count(*) FROM document_chunks") == 0
        assert await db.fetchval("SELECT count(*) FROM documents") == 2
        await migrate(name, "downgrade", "base")
        assert await db.fetchval("SELECT to_regprocedure('public.nova_keep_admin()')") is None
        assert not await db.fetchval("""
            SELECT EXISTS(SELECT FROM pg_tables WHERE schemaname='public'
                          AND tablename <> 'alembic_version')
        """)
        assert not await db.fetchval(
            "SELECT EXISTS(SELECT FROM pg_type WHERE typname=ANY($1))", list(ENUMS)
        )
        assert (await client.get("/api/v1/health")).status_code == 503
        await migrate(name, "upgrade", "head")
        # The separate migration process recreated enum types with new OIDs.
        await db.reload_schema_state()
        await verify_schema(db)
        await exercise(db)
        assert (await client.get("/api/v1/health")).status_code == 200
    finally:
        await db.close()
        await engine.dispose()
