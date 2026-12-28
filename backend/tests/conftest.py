"""
tests/conftest.py

Shared pytest fixtures for the backend test suite.
Isolated from any local .env file so tests never touch production credentials.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

# Isolate test suite from local .env and production databases before app import
os.environ["APP_ENV"] = "testing"
os.environ["RAG_IGNORE_DOTENV"] = "1"
os.environ["APP_DEBUG"] = "false"
os.environ["DATABASE_URL"] = "postgresql+asyncpg://postgres:postgres@localhost:5432/test_db"
os.environ["JWT_SECRET_KEY"] = "test-secret-key-must-be-at-least-32-characters-long"
os.environ["EXTERNAL_AI_DATA_TIER"] = "free"
os.environ["ALLOW_ORG_DATA_ON_FREE_TIER"] = "false"

from app.main import app


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Asynchronous HTTP test client bound to the FastAPI application."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def mock_db_healthy():
    """Mock database connectivity as healthy."""
    with patch("app.api.v1.health.check_db_connection", new_callable=AsyncMock) as mock:
        mock.return_value = True
        yield mock


@pytest.fixture
def mock_db_unhealthy():
    """Mock database connectivity as failing."""
    with patch("app.api.v1.health.check_db_connection", new_callable=AsyncMock) as mock:
        mock.return_value = False
        yield mock


ROOT = Path(__file__).resolve().parents[1]
# Never accept a caller-supplied host, database name or DSN for destructive tests.
SERVER = "nova_test:test_only@127.0.0.1:55432"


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


@pytest.fixture
async def disposable_database():
    if os.getenv("NOVA_LIVE_TESTS") != "1":
        pytest.skip("requires Compose test-db")
    admin = await asyncpg.connect(f"postgresql://{SERVER}/nova_test", timeout=5)
    name = "nova_audit_" + uuid4().hex
    try:
        identity = await admin.fetchrow("SELECT current_database(), current_user")
        if tuple(identity) != ("nova_test", "nova_test"):
            raise RuntimeError("Refusing unexpected test service")
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        try:
            yield name
        finally:
            await admin.execute(f'DROP DATABASE "{name}"')
    finally:
        await admin.close()


@pytest.fixture
def migrate_db():
    return migrate


@pytest.fixture
def test_server():
    return SERVER


@pytest.fixture
async def api(disposable_database, test_server, migrate_db, tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.api.deps import get_db
    from app.core.config import Settings
    from app.db.session import create_async_db_engine
    from app.main import create_app

    headers = {"Origin": "http://localhost:5173", "X-Nova-Client": "web"}
    await migrate_db(disposable_database, "upgrade", "head")
    engine = create_async_db_engine(f"postgresql+asyncpg://{test_server}/{disposable_database}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    config = Settings(GUEST_QUERY_QUOTA=3, AUTH_REQUESTS_PER_MINUTE=100,
                      LOCAL_STORAGE_PATH=tmp_path, STORAGE_BACKEND="local", EMBEDDING_PROVIDER="local")
    app = create_app(config)
    app.state.ingestion.sessions = sessions
    monkeypatch.setattr("app.db.session.async_session_maker", sessions)

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/v1/", headers=headers
        ) as client:
            yield client, sessions, config
    finally:
        await engine.dispose()
