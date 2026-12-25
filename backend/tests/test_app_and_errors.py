"""
tests/test_app_and_errors.py

Tests for application startup (lifespan), OpenAPI docs toggling,
centralized error handling, RequestIdMiddleware, and sensitive log redaction.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.core.logging import redact_sensitive_data, setup_logging
from app.main import create_app, lifespan


@pytest.mark.anyio
async def test_lifespan_startup_and_shutdown_with_logging() -> None:
    """Lifespan startup runs setup_logging and check_db_connection cleanly without crashing."""
    test_settings = Settings(APP_ENV="development", APP_DEBUG=True, LOG_LEVEL="INFO")
    test_app = create_app(test_settings)

    with patch("app.main.check_db_connection", new_callable=AsyncMock) as mock_check:
        mock_check.return_value = True
        async with lifespan(test_app):
            mock_check.assert_awaited_once()

    # Restore testing logging state
    setup_logging(Settings(APP_ENV="testing", APP_DEBUG=False, LOG_LEVEL="INFO"))


@pytest.mark.anyio
async def test_openapi_docs_enabled_in_debug_and_disabled_in_prod() -> None:
    """OpenAPI/Swagger docs are exposed when APP_DEBUG=True and hidden when False."""
    dev_app = create_app(Settings(APP_ENV="development", APP_DEBUG=True))
    async with AsyncClient(transport=ASGITransport(app=dev_app), base_url="http://test") as ac:
        resp = await ac.get("/openapi.json")
        assert resp.status_code == 200
        assert resp.json()["info"]["title"] == "NovaKnowledge API"

    prod_like_app = create_app(Settings(APP_ENV="testing", APP_DEBUG=False))
    async with AsyncClient(
        transport=ASGITransport(app=prod_like_app), base_url="http://test"
    ) as ac:
        assert (await ac.get("/openapi.json")).status_code == 404
        assert (await ac.get("/docs")).status_code == 404


@pytest.mark.anyio
async def test_error_handlers_and_request_id_propagation() -> None:
    """AppError, RequestValidationError, and unhandled 500 errors return consistent JSON."""
    test_app = create_app(Settings(APP_ENV="testing", APP_DEBUG=False))
    test_router = APIRouter()

    class SampleBody(BaseModel):
        count: int

    @test_router.get("/__test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Document missing")

    @test_router.post("/__test/validate")
    async def validate_body(body: SampleBody) -> dict:
        return {"count": body.count}

    @test_router.get("/__test/crash")
    async def raise_unhandled() -> None:
        raise RuntimeError("sensitive internal detail: db_password=xyz")

    test_app.include_router(test_router)

    async with AsyncClient(
        transport=ASGITransport(app=test_app, raise_app_exceptions=False),
        base_url="http://test",
    ) as ac:
        # 1. AppError with propagated X-Request-ID
        r1 = await ac.get("/__test/not-found", headers={"X-Request-ID": "req-custom-123"})
        assert r1.status_code == 404
        assert r1.headers["X-Request-ID"] == "req-custom-123"
        assert r1.json() == {
            "error": {
                "code": "NOT_FOUND",
                "message": "Document missing",
                "request_id": "req-custom-123",
            }
        }

        # 2. RequestValidationError
        r2 = await ac.post("/__test/validate", json={"count": "not-an-int"})
        assert r2.status_code == 422
        body2 = r2.json()
        assert body2["error"]["code"] == "VALIDATION_ERROR"
        assert body2["error"]["request_id"] == r2.headers["X-Request-ID"]

        # 3. Unhandled 500 hides internal exception message
        r3 = await ac.get("/__test/crash")
        assert r3.status_code == 500
        body3 = r3.json()
        assert body3["error"]["code"] == "INTERNAL_ERROR"
        assert r3.headers["X-Request-ID"] == body3["error"]["request_id"]
        assert "db_password" not in body3["error"]["message"]
        assert "RuntimeError" not in body3["error"]["message"]


def test_logging_redacts_sensitive_fields() -> None:
    """Sensitive keys like api_key, password, token, and prompt are masked in logs."""
    event = {
        "event": "test_event",
        "gemini_api_key": "AIzaSecret123",
        "password": "my-password",
        "database_url": "postgresql://user:pass@host/db",
        "prompt": "confidential user text",
        "document_id": "doc-123",
        "metadata": {"records": [{"raw_record": "private"}, {"prompt": "private"}]},
    }
    sanitized = redact_sensitive_data(None, "info", event)
    assert sanitized["gemini_api_key"] == "[REDACTED]"
    assert sanitized["password"] == "[REDACTED]"
    assert sanitized["database_url"] == "[REDACTED]"
    assert sanitized["prompt"] == "[REDACTED]"
    assert sanitized["document_id"] == "doc-123"
    assert "private" not in str(sanitized)


@pytest.mark.anyio
async def test_cors_limits_browser_access(client) -> None:
    for origin, allowed in [("http://localhost:5173", True), ("https://other.invalid", False)]:
        response = await client.options(
            "/api/v1/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
        )
        assert response.status_code == (200 if allowed else 400)
        assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
