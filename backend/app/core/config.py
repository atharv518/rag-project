"""
app/core/config.py

Centralised application configuration using pydantic-settings.
All environment variables are declared here with types, defaults, and
validation rules. Production and staging environments reject insecure
defaults at startup.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
_DEFAULT_ENV_FILE = _BACKEND_DIR / ".env"

_INSECURE_JWT_MARKERS = (
    "insecure",
    "change-this",
    "test-secret",
    "placeholder",
    "example",
)

_ALLOWED_GEMINI_EMBEDDING_DIMS = frozenset({768, 1536})
_MAX_PGVECTOR_HNSW_DIMS = 2000


def _resolve_env_file() -> str | None:
    """Return the .env file path unless running in isolated test mode."""
    if os.environ.get("APP_ENV") == "testing" or os.environ.get("RAG_IGNORE_DOTENV") == "1":
        return None
    return str(_DEFAULT_ENV_FILE) if _DEFAULT_ENV_FILE.exists() else None


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file."""

    model_config = SettingsConfigDict(
        env_file=_resolve_env_file(),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------ #
    # Database
    # ------------------------------------------------------------------ #
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres"

    # ------------------------------------------------------------------ #
    # Supabase
    # ------------------------------------------------------------------ #
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""
    SUPABASE_ANON_KEY: str = ""

    # ------------------------------------------------------------------ #
    # Storage
    # ------------------------------------------------------------------ #
    STORAGE_BACKEND: Literal["local", "supabase"] = "local"
    STORAGE_BUCKET_DOCUMENTS: str = "ragproject-documents"
    STORAGE_SIGNED_URL_EXPIRY_SECONDS: int = 900

    # ------------------------------------------------------------------ #
    # Gemini / LLM
    # ------------------------------------------------------------------ #
    GEMINI_API_KEY: str = ""
    GEMINI_LLM_MODEL: str = "gemini-2.0-flash"
    LLM_REQUEST_TIMEOUT_SECONDS: int = 30
    LLM_MAX_RETRIES: int = 3

    # ------------------------------------------------------------------ #
    # Embeddings
    # ------------------------------------------------------------------ #
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMENSIONS: int = 768
    EMBEDDING_PROVIDER: str = "gemini"
    EMBEDDING_REQUEST_TIMEOUT_SECONDS: int = 20

    # ------------------------------------------------------------------ #
    # Privacy Gate & AI Provider Data Governance
    # ------------------------------------------------------------------ #
    EXTERNAL_AI_DATA_TIER: Literal["free", "paid"] = "free"
    ALLOW_ORG_DATA_ON_FREE_TIER: bool = False

    # ------------------------------------------------------------------ #
    # JWT / Auth
    # ------------------------------------------------------------------ #
    JWT_SECRET_KEY: str = "insecure-dev-secret-key-change-in-production-min-32-chars"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #
    APP_ENV: Literal["development", "testing", "staging", "production"] = "development"
    APP_DEBUG: bool = True
    APP_CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    # ------------------------------------------------------------------ #
    # Logging
    # ------------------------------------------------------------------ #
    LOG_LEVEL: str = "DEBUG"

    # ------------------------------------------------------------------ #
    # Upload / Ingestion
    # ------------------------------------------------------------------ #
    MAX_UPLOAD_SIZE_MB: int = 20
    MAX_INGESTION_CONCURRENCY: int = 3
    INGESTION_TIMEOUT_SECONDS: int = 300

    # ------------------------------------------------------------------ #
    # Chunking
    # ------------------------------------------------------------------ #
    CHUNK_SIZE_TOKENS: int = 512
    CHUNK_OVERLAP_TOKENS: int = 100

    # ------------------------------------------------------------------ #
    # Quotas
    # ------------------------------------------------------------------ #
    GUEST_QUERY_QUOTA: int = 10

    @field_validator("EXTERNAL_AI_DATA_TIER", mode="before")
    @classmethod
    def _normalize_tier(cls, value: str) -> str:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("LOG_LEVEL")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in logging.getLevelNamesMapping():
            raise ValueError(f"Unsupported LOG_LEVEL: {value!r}")
        return normalized

    @field_validator("APP_CORS_ORIGINS")
    @classmethod
    def _validate_cors_origins(cls, origins: list[str]) -> list[str]:
        cleaned = [origin.strip() for origin in origins if origin.strip()]
        if "*" in cleaned:
            raise ValueError(
                "Wildcard '*' in APP_CORS_ORIGINS is disallowed when credentials are enabled."
            )
        return cleaned

    @model_validator(mode="after")
    def _validate_cross_field_rules(self) -> Settings:
        if not self.DATABASE_URL.strip():
            raise ValueError("DATABASE_URL must not be empty.")

        if self.EMBEDDING_DIMENSIONS <= 0:
            raise ValueError("EMBEDDING_DIMENSIONS must be a positive integer.")

        if self.EMBEDDING_DIMENSIONS > _MAX_PGVECTOR_HNSW_DIMS:
            raise ValueError(
                f"EMBEDDING_DIMENSIONS ({self.EMBEDDING_DIMENSIONS}) exceeds pgvector HNSW "
                f"vector index limit ({_MAX_PGVECTOR_HNSW_DIMS})."
            )

        if (
            self.EMBEDDING_PROVIDER == "gemini"
            and self.GEMINI_EMBEDDING_MODEL == "gemini-embedding-001"
            and self.EMBEDDING_DIMENSIONS not in _ALLOWED_GEMINI_EMBEDDING_DIMS
        ):
            raise ValueError(
                f"gemini-embedding-001 with pgvector HNSW supports dimensions "
                f"{sorted(_ALLOWED_GEMINI_EMBEDDING_DIMS)}, got {self.EMBEDDING_DIMENSIONS}."
            )

        if self.CHUNK_SIZE_TOKENS <= 0:
            raise ValueError("CHUNK_SIZE_TOKENS must be positive.")

        if self.CHUNK_OVERLAP_TOKENS < 0 or self.CHUNK_OVERLAP_TOKENS >= self.CHUNK_SIZE_TOKENS:
            raise ValueError(
                "CHUNK_OVERLAP_TOKENS must be >= 0 and strictly less than CHUNK_SIZE_TOKENS."
            )

        if self.MAX_UPLOAD_SIZE_MB <= 0 or self.MAX_INGESTION_CONCURRENCY <= 0:
            raise ValueError("Upload size and ingestion concurrency limits must be positive.")

        if self.GUEST_QUERY_QUOTA < 0:
            raise ValueError("GUEST_QUERY_QUOTA must be non-negative.")

        if self.APP_ENV in ("production", "staging"):
            self._validate_non_dev_security()

        return self

    def _validate_non_dev_security(self) -> None:
        """Enforce strict security invariants for staging and production."""
        if self.APP_DEBUG:
            raise ValueError(f"APP_DEBUG must be false when APP_ENV={self.APP_ENV!r}.")

        jwt_lower = self.JWT_SECRET_KEY.strip().lower()
        if len(self.JWT_SECRET_KEY.strip()) < 32 or any(
            marker in jwt_lower for marker in _INSECURE_JWT_MARKERS
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a strong, non-placeholder secret of at least 32 characters "
                f"when APP_ENV={self.APP_ENV!r}."
            )

        db_lower = self.DATABASE_URL.lower()
        if "localhost" in db_lower or "127.0.0.1" in db_lower or "postgres:postgres@" in db_lower:
            raise ValueError(
                f"Local/default DATABASE_URL is not allowed when APP_ENV={self.APP_ENV!r}."
            )

        if not self.APP_CORS_ORIGINS:
            raise ValueError(
                f"APP_CORS_ORIGINS must define at least one explicit origin when APP_ENV={self.APP_ENV!r}."
            )

        if self.APP_ENV == "production":
            if any("localhost" in o.lower() or "127.0.0.1" in o for o in self.APP_CORS_ORIGINS):
                raise ValueError("Localhost origins are disallowed in APP_CORS_ORIGINS in production.")
            if self.ALLOW_ORG_DATA_ON_FREE_TIER:
                raise ValueError("ALLOW_ORG_DATA_ON_FREE_TIER must be false in production.")

        if self.STORAGE_BACKEND == "supabase" and (
            not self.SUPABASE_URL.strip() or not self.SUPABASE_SERVICE_ROLE_KEY.strip()
        ):
            raise ValueError(
                "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required when STORAGE_BACKEND='supabase' "
                f"in APP_ENV={self.APP_ENV!r}."
            )


def get_settings() -> Settings:
    """Create and validate a Settings instance from the current environment."""
    return Settings()


# Module-level singleton ------------------------------------------------- #
settings = get_settings()
