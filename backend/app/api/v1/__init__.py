"""
app/api/v1/__init__.py

API version 1 router aggregator.
"""

from fastapi import APIRouter

from app.api.v1.administration import router as administration_router
from app.api.v1.chat import router as chat_router
from app.api.v1.documents import router as documents_router
from app.api.v1.health import router as health_router
from app.api.v1.identity import router as identity_router
from app.api.v1.workspace import router as workspace_router

v1_router = APIRouter(prefix="/v1")
v1_router.include_router(health_router)
v1_router.include_router(identity_router)
v1_router.include_router(documents_router)
v1_router.include_router(chat_router)
v1_router.include_router(administration_router)
v1_router.include_router(workspace_router)

__all__ = ["v1_router"]
