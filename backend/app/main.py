"""
app/main.py

FastAPI application factory and entry point.
Includes lifespan management, CORS configuration, request correlation ID
tracking, structured error handling, and versioned API routing.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.api.v1 import v1_router
from app.core.config import Settings, settings
from app.core.errors import register_exception_handlers
from app.core.logging import get_logger, setup_logging
from app.db.session import check_db_connection
from app.services.ingestion import Ingestion

log = get_logger(__name__)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Assigns or propagates an X-Request-ID header and binds it to contextvars."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = request.headers.get("X-Request-ID", "")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", request_id):
            request_id = str(uuid.uuid4())
        request.state.request_id = request_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.clear_contextvars()

        response.headers["X-Request-ID"] = request_id
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application startup and shutdown events."""
    active_settings: Settings = getattr(app.state, "settings", settings)
    setup_logging(active_settings)
    log.info(
        "application_starting",
        environment=active_settings.APP_ENV,
        debug=active_settings.APP_DEBUG,
        ai_provider_tier=active_settings.EXTERNAL_AI_DATA_TIER,
    )

    await check_db_connection()

    async with app.state.ingestion.running():
        yield

    log.info("application_shutdown")


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application instance."""
    active_settings = app_settings or settings

    application = FastAPI(
        title="NovaKnowledge API",
        description="Multi-tenant public, personal, and enterprise AI/RAG knowledge platform API.",
        version="0.1.0",
        docs_url="/docs" if active_settings.APP_DEBUG else None,
        redoc_url="/redoc" if active_settings.APP_DEBUG else None,
        openapi_url="/openapi.json" if active_settings.APP_DEBUG else None,
        lifespan=lifespan,
    )
    application.state.settings = active_settings
    application.state.ingestion = Ingestion(active_settings)

    # 1. CORS Middleware
    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.APP_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 2. Correlation ID Middleware (wraps CORS so X-Request-ID is always attached)
    application.add_middleware(RequestIdMiddleware)

    # 3. Centralized Exception Handling
    register_exception_handlers(application)

    # 4. Versioned API Route Registration
    application.include_router(v1_router, prefix="/api")

    @application.get("/", tags=["Root"])
    async def root() -> dict[str, str | None]:
        return {
            "name": "NovaKnowledge API",
            "version": "0.1.0",
            "docs": "/docs" if active_settings.APP_DEBUG else None,
        }

    return application


app = create_app()
