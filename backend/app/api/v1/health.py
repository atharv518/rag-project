"""
app/api/v1/health.py

Health check and diagnostic endpoints.
Route handler delegates connectivity checks and payload assembly to keep
routes free of business/infrastructure logic.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse

from app.api.deps import get_app_settings
from app.core.config import Settings
from app.db.session import check_db_connection
from app.schemas.health import HealthResponse

router = APIRouter(prefix="/health", tags=["Health"])


async def build_health_payload(active_settings: Settings) -> tuple[int, HealthResponse]:
    """Execute health probes and build status code + validated response model."""
    is_db_connected = await check_db_connection()

    app_status = "ok" if is_db_connected else "degraded"
    db_status = "ok" if is_db_connected else "error"
    http_code = (
        status.HTTP_200_OK if is_db_connected else status.HTTP_503_SERVICE_UNAVAILABLE
    )

    payload = HealthResponse(
        status=app_status,
        database=db_status,
        version="0.1.0",
        environment=active_settings.APP_ENV,
        ai_provider_tier=active_settings.EXTERNAL_AI_DATA_TIER,
    )
    return http_code, payload


@router.get(
    "",
    response_model=HealthResponse,
    summary="Application & Database Health Probe",
    description="Probes API readiness and PostgreSQL connectivity.",
)
async def health_check(
    active_settings: Annotated[Settings, Depends(get_app_settings)],
) -> JSONResponse:
    """Return application and database health status."""
    http_code, payload = await build_health_payload(active_settings)
    return JSONResponse(status_code=http_code, content=payload.model_dump())
