"""
app/core/logging.py

Structured logging configuration using structlog.

* Development  → colourised, human-readable console output.
* Production   → JSON output (one JSON object per log line).

Includes automatic redaction of sensitive keys (passwords, API keys,
tokens, connection strings, raw document content, prompts) so secrets
or private text are never emitted to logs.
"""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from app.core.config import Settings

_SENSITIVE_KEY_MARKERS = (
    "password",
    "cookie",
    "access_hash",
    "refresh_hash",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "database_url",
    "service_role",
    "anon_key",
    "prompt",
    "document_content",
    "raw_content",
    "chunk_content",
    "raw_record",
    "history",
    "passage",
    "question",
)


def redact_sensitive_data(
    logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Structlog processor that masks values whose keys indicate secrets or raw payloads."""
    for key in list(event_dict.keys()):
        lower_key = key.lower()
        if any(marker in lower_key for marker in _SENSITIVE_KEY_MARKERS):
            event_dict[key] = "[REDACTED]"
        elif isinstance(event_dict[key], dict):
            event_dict[key] = redact_sensitive_data(logger, method_name, event_dict[key].copy())
        elif isinstance(event_dict[key], list):
            event_dict[key] = [
                redact_sensitive_data(logger, method_name, item.copy())
                if isinstance(item, dict) else item for item in event_dict[key]
            ]
    return event_dict


def setup_logging(settings: Settings) -> None:
    """Configure structlog and the stdlib root logger.

    Must be called during application startup (in the lifespan
    context manager inside ``app/main.py``).
    """
    is_development = settings.APP_ENV == "development"
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        redact_sensitive_data,
    ]

    if is_development:
        renderer: structlog.types.Processor = structlog.dev.ConsoleRenderer(colors=True)
    else:
        shared_processors.append(structlog.processors.dict_tracebacks)
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level)

    # Library diagnostics can contain object URLs or fragments from invalid PDFs.
    for name in ("httpx", "httpcore", "pypdf"):
        logging.getLogger(name).setLevel(logging.CRITICAL)

    if not is_development:
        logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structlog bound logger namespaced to *name*."""
    return structlog.get_logger(name)
