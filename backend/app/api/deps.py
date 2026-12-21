"""
app/api/deps.py

Shared FastAPI dependency providers.
Includes database session dependency, settings dependency, and privacy gate provider.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.core.privacy_gate import PrivacyGateEnforcer, privacy_gate
from app.db.session import async_session_maker


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Provide an asynchronous database session for a single request lifecycle."""
    async with async_session_maker() as session:
        try:
            yield session
        finally:
            await session.close()


def get_app_settings(request: Request) -> Settings:
    """Provide active application settings from app state."""
    return getattr(request.app.state, "settings", settings)


def get_privacy_gate() -> PrivacyGateEnforcer:
    """Provide the privacy gate enforcer instance."""
    return privacy_gate
