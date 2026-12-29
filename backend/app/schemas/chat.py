from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    conversation_id: UUID | None = None
    question: str = Field(min_length=1, max_length=1500, pattern=r"^[^\x00-\x08\x0b-\x1f\x7f]+$")


class Reference(BaseModel):
    id: UUID
    name: str
    version: int
    page_number: int | None
    section: str | None


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Literal[
        "helpful", "unhelpful", "incorrect", "wrong_citation", "outdated", "missing_evidence"
    ]


class Turn(BaseModel):
    key: str
    feedback: str | None
    conversation_id: UUID
    created_at: datetime
    messages: list[Message]
    sources: list[Reference]
    unavailable: bool = False
