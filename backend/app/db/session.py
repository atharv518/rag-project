"""
app/db/session.py

Async SQLAlchemy engine, connection-option builders, and session factory.

Pool and driver strategy is selected automatically from the DATABASE_URL:
  - Local / non-Supabase connections on port 5432 → QueuePool with pre-ping.
  - Supabase hosts (session pooler on 5432 or transaction pooler on 6543)
    or any URL targeting port 6543 → NullPool, SSL required, and asyncpg
    prepared-statement caching disabled for PgBouncer/Supavisor safety.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import settings

log = structlog.get_logger(__name__)


def is_supabase_url(database_url: str) -> bool:
    """Return True if the connection URL targets a Supabase Postgres host."""
    return "supabase." in database_url.lower()


def should_use_null_pool(database_url: str) -> bool:
    """Return True when SQLAlchemy-side pooling should be bypassed."""
    return ":6543" in database_url or is_supabase_url(database_url)


def build_connect_args(database_url: str) -> dict[str, Any]:
    """Build asyncpg connect_args appropriate for direct vs Supabase pooler targets."""
    connect_args: dict[str, Any] = {}
    if is_supabase_url(database_url) or ":6543" in database_url:
        connect_args["ssl"] = "require"
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0
    return connect_args


def create_async_db_engine(database_url: str, *, debug: bool = False) -> AsyncEngine:
    """Construct an AsyncEngine configured for the given database URL."""
    connect_args = build_connect_args(database_url)
    if should_use_null_pool(database_url):
        db_engine = create_async_engine(
            database_url,
            poolclass=NullPool,
            connect_args=connect_args,
            echo=debug,
            hide_parameters=True,
        )
        log.debug("database engine created", pool="NullPool")
        return db_engine

    db_engine = create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
        echo=debug,
        hide_parameters=True,
    )
    log.debug("database engine created", pool="QueuePool")
    return db_engine


engine: AsyncEngine = create_async_db_engine(settings.DATABASE_URL, debug=settings.APP_DEBUG)

async_session_maker: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an ``AsyncSession`` for the duration of a single request."""
    async with async_session_maker() as session:
        try:
            yield session
        finally:
            await session.close()


async def check_db_connection() -> bool:
    """Check database availability and the vector column used by this application."""
    try:
        async with async_session_maker() as session:
            dimension = await session.scalar(text(
                "SELECT atttypmod FROM pg_attribute "
                "WHERE attrelid = to_regclass('document_chunks') AND attname = 'embedding' "
                "AND atttypid = to_regtype('vector') AND NOT attisdropped "
                "AND to_regclass('auth_sessions') IS NOT NULL"
                " AND 8 = (SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
                "AND tablename IN ('memberships','organizations','invitations',"
                "'workspace_events','documents','document_chunks','document_sources','chat_turns') AND rowsecurity)"
            ))
            if dimension != settings.EMBEDDING_DIMENSIONS:
                log.error("vector schema missing or incompatible")
                return False
        log.info("database connection check passed")
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("database connection check failed", error_type=type(exc).__name__)
        return False
