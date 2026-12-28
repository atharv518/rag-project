"""Database-backed request limits shared across workers and browser sessions."""

import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthenticationError, ConflictError, RateLimitError
from app.db.models import AuthSession, GuestSession, RateBucket, UsageRecord
from app.schemas.identity import GuestStatus, PreviewAnswer, PreviewRequest
from app.services.identity import digest

SAMPLES = {
    "workspaces": "Your personal workspace belongs to your account. You can use it without joining a company.",
    "sources": "A citation points to the document and page or section that supports an answer. You can check the original passage there.",
    "privacy": "Guest requests stay separate from your account. Signing in does not move guest activity into your personal workspace.",
}


def network_key(config: Settings, peer: str) -> str:
    return hmac.digest(config.JWT_SECRET_KEY.encode(), peer.encode(), "sha256").hex()


async def reserve(db: AsyncSession, key: str, limit: int, end: datetime) -> None:
    if limit:
        stmt = insert(RateBucket).values(key=key, count=1, expires_at=end)
        stmt = stmt.on_conflict_do_update(
            index_elements=[RateBucket.key],
            set_={"count": RateBucket.count + 1},
            where=RateBucket.count < limit,
        ).returning(RateBucket.count)
        if await db.scalar(stmt):
            return
    raise RateLimitError("Request limit reached. Please try again later.")


async def throttle(db: AsyncSession, config: Settings, network: str, scope: str) -> None:
    now = datetime.now(UTC)
    end = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = (
        config.PUBLIC_REQUESTS_PER_MINUTE if scope == "public" else config.AUTH_REQUESTS_PER_MINUTE
    )
    await reserve(db, digest(f"minute:{scope}:{network}:{end}"), limit, end)
    # Commit independently so rejected logins still count. Amortize expiry cleanup.
    if secrets.randbelow(100) == 0:
        for table in (RateBucket, GuestSession, AuthSession):
            await db.execute(delete(table).where(table.expires_at < now))
    await db.commit()


def day_end() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)


def counters(guest: GuestSession, network: str) -> tuple[str, str, str]:
    end = guest.expires_at
    return (
        digest(f"guest:{guest.id}"),
        digest(f"network:{network}:{end}"),
        digest(f"public:{end}"),
    )


async def status(
    db: AsyncSession, config: Settings, guest: GuestSession, network: str
) -> GuestStatus:
    keys = counters(guest, network)
    result = await db.execute(
        select(RateBucket.key, RateBucket.count).where(RateBucket.key.in_(keys))
    )
    counts = dict(result.all())
    limit = config.GUEST_QUERY_QUOTA
    remaining = min(
        limit - counts.get(keys[0], 0),
        limit - counts.get(keys[1], 0),
        config.PUBLIC_DAILY_BUDGET - counts.get(keys[2], 0),
    )
    return GuestStatus(limit=limit, remaining=max(remaining, 0), resets_at=guest.expires_at)


async def open_guest(
    db: AsyncSession, config: Settings, network: str, token: str
) -> tuple[GuestStatus, str]:
    guest = await db.get(GuestSession, digest(token))
    if not guest or guest.expires_at <= datetime.now(UTC):
        token = secrets.token_urlsafe(32)
        guest = GuestSession(digest=digest(token), expires_at=day_end())
        db.add(guest)
        await db.commit()
    return await status(db, config, guest, network), token


async def preview(
    db: AsyncSession, config: Settings, network: str, token: str, form: PreviewRequest
) -> PreviewAnswer:
    current = await charge(db, config, network, token, form.request_id, f"preview.{form.topic}")
    return PreviewAnswer(**current.model_dump(), answer=SAMPLES[form.topic])


async def charge(
    db: AsyncSession, config: Settings, network: str, token: str, request_id, request_type: str
) -> GuestStatus:
    # Serialize retries for this guest. Atomic upserts also cover separate guests
    # sharing the network and the global daily budget. Roll back all on failure.
    guest = await db.get(GuestSession, digest(token), with_for_update=True)
    if not guest or guest.expires_at <= datetime.now(UTC):
        raise AuthenticationError("Reopen the preview to start a guest session.")
    request_key = digest(f"{guest.id}:{request_id}")
    previous = await db.scalar(select(UsageRecord).where(UsageRecord.request_key == request_key))
    if previous and previous.request_type != request_type:
        raise ConflictError("Request ID already used for another question.")
    if not previous:
        limits = (config.GUEST_QUERY_QUOTA, config.GUEST_QUERY_QUOTA, config.PUBLIC_DAILY_BUDGET)
        for key, limit in zip(counters(guest, network), limits, strict=True):
            await reserve(db, key, limit, guest.expires_at)
        db.add(
            UsageRecord(
                anonymous_identifier=str(guest.id),
                request_key=request_key,
                request_type=request_type,
                tokens_used=0,
            )
        )
    current = await status(db, config, guest, network)
    await db.commit()
    return current
