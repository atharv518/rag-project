"""
tests/test_config.py

Tests for Pydantic Settings validation, embedding configuration checks,
CORS restrictions, and strict production/staging security enforcement.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _valid_production_kwargs() -> dict:
    return {
        "APP_ENV": "production",
        "APP_DEBUG": False,
        "DATABASE_URL": "postgresql+asyncpg://user:pass@db.example.com:5432/prod_db",
        "JWT_SECRET_KEY": "a9f8d7c6b5e4a3d2c1b0f9e8d7c6b5a49f8d7c6b5e4a3d2c",
        "APP_CORS_ORIGINS": ["https://app.example.com"],
        "STORAGE_BACKEND": "supabase",
        "SUPABASE_URL": "https://proj.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "service-role-token-value",
        "ALLOW_ORG_DATA_ON_FREE_TIER": False,
        "LOG_LEVEL": "INFO",
    }


def test_valid_development_settings() -> None:
    s = Settings(APP_ENV="development")
    assert s.EMBEDDING_DIMENSIONS == 768
    assert s.EXTERNAL_AI_DATA_TIER == "free"
    assert s.ALLOW_ORG_DATA_ON_FREE_TIER is False


def test_valid_production_settings() -> None:
    s = Settings(**_valid_production_kwargs())
    assert s.APP_ENV == "production"
    assert s.APP_DEBUG is False


@pytest.mark.parametrize("bad_dim", [0, -1, 512, 1536, 2048, 3072])
def test_invalid_embedding_dimensions_rejected(bad_dim: int) -> None:
    with pytest.raises(ValidationError):
        Settings(APP_ENV="testing", EMBEDDING_DIMENSIONS=bad_dim)


def test_invalid_chunk_overlap_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(APP_ENV="testing", CHUNK_SIZE_TOKENS=256, CHUNK_OVERLAP_TOKENS=256)

    with pytest.raises(ValidationError):
        Settings(APP_ENV="testing", CHUNK_SIZE_TOKENS=256, CHUNK_OVERLAP_TOKENS=-1)


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(APP_ENV="testing", LOG_LEVEL="VERBOSE")


def test_wildcard_cors_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(APP_ENV="development", APP_CORS_ORIGINS=["*"])


def test_production_rejects_debug_mode() -> None:
    kwargs = _valid_production_kwargs()
    kwargs["APP_DEBUG"] = True
    with pytest.raises(ValidationError, match="APP_DEBUG must be false"):
        Settings(**kwargs)


def test_production_rejects_insecure_jwt_secret() -> None:
    kwargs = _valid_production_kwargs()
    kwargs["JWT_SECRET_KEY"] = "short"
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(**kwargs)

    kwargs["JWT_SECRET_KEY"] = "change-this-to-a-secure-random-32-byte-hex-string"
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(**kwargs)


def test_production_rejects_localhost_database_and_cors() -> None:
    kwargs = _valid_production_kwargs()
    kwargs["DATABASE_URL"] = "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres"
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(**kwargs)

    kwargs = _valid_production_kwargs()
    kwargs["APP_CORS_ORIGINS"] = ["http://localhost:5173"]
    with pytest.raises(ValidationError, match="Localhost origins"):
        Settings(**kwargs)


def test_production_rejects_allow_org_data_on_free_tier() -> None:
    kwargs = _valid_production_kwargs()
    kwargs["ALLOW_ORG_DATA_ON_FREE_TIER"] = True
    with pytest.raises(ValidationError, match="ALLOW_ORG_DATA_ON_FREE_TIER"):
        Settings(**kwargs)


def test_production_requires_supabase_credentials_when_storage_is_supabase() -> None:
    kwargs = _valid_production_kwargs()
    kwargs["SUPABASE_SERVICE_ROLE_KEY"] = ""
    with pytest.raises(ValidationError, match="SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY"):
        Settings(**kwargs)
