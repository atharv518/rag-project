"""FastAPI owns passwords and opaque sessions. No bearer credentials in API responses."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.db.models import AuthSession, UsedRefresh, User
from app.schemas.identity import Credentials, Registration

hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)
hash_slots = CapacityLimiter(4)
_dummy = hasher.hash(secrets.token_urlsafe(32))


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, repr=False)
class Tokens:
    access: str
    refresh: str
    access_seconds: int
    refresh_seconds: int


def rotate(session: AuthSession, config: Settings, now: datetime) -> Tokens:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    session.access_hash = digest(access)
    session.refresh_hash = digest(refresh)
    session.access_until = min(
        session.expires_at, now + timedelta(minutes=config.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    return Tokens(
        access,
        refresh,
        int((session.access_until - now).total_seconds()),
        int((session.expires_at - now).total_seconds()),
    )


async def register(db: AsyncSession, form: Registration) -> None:
    password_hash = await to_thread.run_sync(
        hasher.hash, form.password.get_secret_value(), limiter=hash_slots
    )
    # Always hash and return the same response, even for an existing account.
    await db.execute(
        insert(User)
        .values(
            email=form.email.lower(),
            full_name=(form.full_name or "").strip() or None,
            password_hash=password_hash,
        )
        .on_conflict_do_nothing()
    )
    await db.commit()


async def login(db: AsyncSession, config: Settings, form: Credentials) -> tuple[User, Tokens]:
    user = await db.scalar(select(User).where(func.lower(User.email) == form.email.lower()))
    stored = user.password_hash if user else None
    try:
        await to_thread.run_sync(
            hasher.verify, stored or _dummy, form.password.get_secret_value(), limiter=hash_slots
        )
    except (VerificationError, InvalidHashError):
        raise AuthenticationError("Email or password is incorrect.") from None
    if not user or not stored or not user.is_active:
        raise AuthenticationError("Email or password is incorrect.")
    now = datetime.now(UTC)
    session = AuthSession(
        user_id=user.id, expires_at=now + timedelta(days=config.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    )
    tokens = rotate(session, config, now)
    db.add(session)
    await db.commit()
    return user, tokens


async def active_user(db: AsyncSession, access: str) -> User:
    user = await db.scalar(
        select(User)
        .join(AuthSession)
        .where(
            AuthSession.access_hash == digest(access),
            AuthSession.access_until > func.now(),
            AuthSession.expires_at > func.now(),
            User.is_active,
        )
    )
    if not user:
        raise AuthenticationError("Sign in to access your workspace.")
    return user


async def renew(db: AsyncSession, config: Settings, token: str) -> Tokens:
    key = digest(token)
    session = await db.scalar(
        select(AuthSession).where(AuthSession.refresh_hash == key).with_for_update()
    )
    if not session:
        # A spent token must invalidate its entire login, including later rotations.
        family = select(UsedRefresh.session_id).where(UsedRefresh.digest == key).scalar_subquery()
        await db.execute(delete(AuthSession).where(AuthSession.id == family))
        await db.commit()
        raise AuthenticationError("Session expired. Please sign in again.")
    now = datetime.now(UTC)
    if session.expires_at <= now or not await db.scalar(
        select(User.is_active).where(User.id == session.user_id)
    ):
        await db.delete(session)
        await db.commit()
        raise AuthenticationError("Session expired. Please sign in again.")
    db.add(UsedRefresh(digest=key, session_id=session.id))
    tokens = rotate(session, config, now)
    await db.commit()
    return tokens


async def logout(db: AsyncSession, access: str, refresh: str) -> None:
    await db.execute(
        delete(AuthSession).where(
            or_(
                AuthSession.access_hash == digest(access),
                AuthSession.refresh_hash == digest(refresh),
                AuthSession.id
                == select(UsedRefresh.session_id)
                .where(UsedRefresh.digest == digest(refresh))
                .scalar_subquery(),
            )
        )
    )
    await db.commit()
