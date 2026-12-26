"""Phase 2 HTTP and database isolation checks. Never use a configured cloud database."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.deps import get_db
from app.api.v1.identity import cookie
from app.core.config import Settings
from app.db.models import AuthSession, Membership, UsageRecord, User
from app.db.session import create_async_db_engine
from app.main import create_app

ORIGIN = "http://localhost:5173"
HEADERS = {"Origin": ORIGIN, "X-Nova-Client": "web"}
CREDS = {"email": "Ada@example.com", "password": "testOnly"}


@pytest.fixture
async def api(disposable_database, test_server, migrate_db):
    await migrate_db(disposable_database, "upgrade", "head")
    engine = create_async_db_engine(f"postgresql+asyncpg://{test_server}/{disposable_database}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    config = Settings(GUEST_QUERY_QUOTA=3, AUTH_REQUESTS_PER_MINUTE=100)
    app = create_app(config)

    async def database():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/v1/", headers=HEADERS
        ) as client:
            yield client, sessions, config
    finally:
        await engine.dispose()


async def test_browser_guards(client):
    path = "/api/v1/auth/login"
    assert (await client.post(path, json=CREDS)).status_code == 403
    assert (await client.post(path, headers={"Origin": ORIGIN}, json=CREDS)).status_code == 403
    assert (
        await client.post(path, headers=HEADERS | {"Origin": "https://other.invalid"}, json=CREDS)
    ).status_code == 403
    assert (await client.post(path, headers=HEADERS, content=b"z" * 16385)).status_code == 413


def test_production_cookie_flags():
    from starlette.responses import Response

    response = Response()
    cookie(response, Settings.model_construct(APP_ENV="production"), "nova_refresh", "example", 30)
    for flag in ["Secure", "HttpOnly", "SameSite=lax", "Path=/api/v1/auth"]:
        assert flag in response.headers["set-cookie"]


async def test_personal_lifecycle(api):
    client, sessions, _ = api
    assert (await client.get("users/me")).status_code == 401
    bad = await client.post("auth/register", json=CREDS | {"password": "short12"})
    assert bad.status_code == 422 and "short12" not in bad.text
    reg = await client.post("auth/register", json=CREDS | {"full_name": "Ada"})
    duplicate = await client.post(
        "auth/register",
        json=CREDS | {"email": "ada@example.com", "password": "changed test password"},
    )
    assert reg.status_code == duplicate.status_code == 202 and reg.json() == duplicate.json()
    wrong = await client.post("auth/login", json=CREDS | {"password": "wrong"})
    missing = await client.post("auth/login", json=CREDS | {"email": "unknown@example.com"})
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["error"]["message"] == missing.json()["error"]["message"]
    logged = await client.post("auth/login", json=CREDS)
    assert logged.status_code == 200
    assert logged.json()["email"] == "ada@example.com"
    assert set(logged.json()) == {"id", "email", "full_name", "created_at"}
    assert all("HttpOnly" in h for h in logged.headers.get_list("set-cookie"))
    assert (await client.get("users/me")).json() == logged.json()
    access = client.cookies["nova_access"]
    refresh = client.cookies["nova_refresh"]
    async with sessions.begin() as db:
        user = await db.scalar(select(User))
        assert user.password_hash.startswith("$argon2id$")
        assert await db.scalar(select(func.count()).select_from(Membership)) == 0
        session = await db.scalar(select(AuthSession))
        assert session.access_hash != access and session.refresh_hash != refresh
        session.access_until = datetime.now(UTC) - timedelta(seconds=2)
    assert (await client.get("users/me")).status_code == 401
    assert (await client.post("auth/refresh")).status_code == 204
    assert client.cookies["nova_refresh"] != refresh and client.cookies["nova_access"] != access
    assert (await client.get("users/me")).status_code == 200
    stale = dict(client.cookies)
    assert (await client.post("auth/logout")).status_code == 204
    assert not client.cookies
    client.cookies.update(stale)
    assert (await client.get("users/me")).status_code == 401
    assert (await client.post("auth/refresh")).status_code == 401


async def test_replay_expiry_and_inactive_account(api):
    client, sessions, _ = api
    await client.post("auth/register", json=CREDS)
    await client.post("auth/login", json=CREDS)
    old = client.cookies["nova_refresh"]
    assert (await client.post("auth/refresh")).status_code == 204
    current = dict(client.cookies)
    assert (
        await client.post("auth/refresh", headers={"Cookie": f"nova_refresh={old}"})
    ).status_code == 401
    assert (await client.get("users/me")).status_code == 401
    assert (
        await client.post(
            "auth/refresh", headers={"Cookie": f"nova_refresh={current['nova_refresh']}"}
        )
    ).status_code == 401
    await client.post("auth/login", json=CREDS)
    async with sessions.begin() as db:
        await db.execute(
            update(AuthSession).values(expires_at=datetime.now(UTC) - timedelta(days=1))
        )
    assert (await client.post("auth/refresh")).status_code == 401
    await client.post("auth/login", json=CREDS)
    async with sessions.begin() as db:
        await db.execute(update(User).values(is_active=False))
    assert (await client.get("users/me")).status_code == 401
    assert (await client.post("auth/refresh")).status_code == 401
    assert (await client.post("auth/login", json=CREDS)).status_code == 401


async def test_guest_concurrency_and_account_separation(api):
    client, sessions, _ = api
    sample = {"topic": "sources", "request_id": str(uuid4())}
    assert (await client.post("public/preview", json=sample)).status_code == 401
    assert (await client.post("public/session")).json()["remaining"] == 3
    replay = await asyncio.gather(*(client.post("public/preview", json=sample) for _ in range(3)))
    assert all(r.json()["remaining"] == 2 for r in replay)
    assert (
        await client.post("public/preview", json=sample | {"topic": "privacy"})
    ).status_code == 409
    results = await asyncio.gather(
        *(
            client.post("public/preview", json=sample | {"request_id": str(uuid4())})
            for _ in range(6)
        )
    )
    assert sorted(r.status_code for r in results) == [200, 200, 429, 429, 429, 429]
    client.cookies.clear()
    assert (await client.post("public/session")).json()["remaining"] == 0
    assert (await client.post("public/preview", json=sample)).status_code == 429
    await client.post("auth/register", json=CREDS)
    assert (await client.post("auth/login", json=CREDS)).status_code == 200
    async with sessions() as db:
        rows = (await db.scalars(select(UsageRecord))).all()
        assert len(rows) == 3 and all(r.user_id is None and r.anonymous_identifier for r in rows)


async def test_limits(api, monkeypatch):
    from app.services import guest

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 26, 10, 1, tzinfo=tz)

    monkeypatch.setattr(guest, "datetime", Clock)
    client, _, config = api
    config.AUTH_REQUESTS_PER_MINUTE = 1
    config.PUBLIC_REQUESTS_PER_MINUTE = 2
    config.PUBLIC_DAILY_BUDGET = 0
    assert (await client.post("auth/login", json=CREDS)).status_code == 401
    assert (await client.post("auth/login", json=CREDS)).status_code == 429
    assert (await client.post("auth/logout")).status_code == 204
    assert (await client.post("public/session")).json()["remaining"] == 0
    assert (
        await client.post("public/preview", json={"topic": "privacy", "request_id": str(uuid4())})
    ).status_code == 429
    assert (await client.post("public/session")).status_code == 429


async def test_parallel_refresh_reuse_revokes_only_one_login(api):
    client, sessions, _ = api
    await client.post("auth/register", json=CREDS)
    await client.post("auth/login", json=CREDS)
    other_access = client.cookies["nova_access"]
    client.cookies.clear()
    await client.post("auth/login", json=CREDS)
    old = client.cookies["nova_refresh"]
    results = await asyncio.gather(
        *(client.post("auth/refresh", headers={"Cookie": f"nova_refresh={old}"}) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [204, 401]
    assert (await client.get("users/me")).status_code == 401
    assert (
        await client.get("users/me", headers={"Cookie": f"nova_access={other_access}"})
    ).status_code == 200
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(AuthSession)) == 1
