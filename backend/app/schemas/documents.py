from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.db.models import DocumentStatus


class VersionInfo(BaseModel):
    version: int
    effective_date: date | None
    indexed_at: datetime | None
    active: bool


class DocumentInfo(VersionInfo):
    id: UUID
    name: str
    size: int | None
    audience: str
    recipient_id: UUID | None = None
    connector: str | None
    origin: str | None
    status: DocumentStatus
    chunks: int
    failure: str | None
    replacement: DocumentStatus | None
    replacement_name: str | None


class Accepted(BaseModel):
    id: UUID
    status: Literal["pending"] = "pending"
