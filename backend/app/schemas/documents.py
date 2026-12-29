from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.db.models import DocumentStatus


class DocumentInfo(BaseModel):
    id: UUID
    name: str
    size: int | None
    audience: str
    recipient_id: UUID | None = None
    version: int
    status: DocumentStatus
    chunks: int
    failure: str | None
    replacement: DocumentStatus | None
    replacement_name: str | None


class Accepted(BaseModel):
    id: UUID
    status: Literal["pending"] = "pending"
