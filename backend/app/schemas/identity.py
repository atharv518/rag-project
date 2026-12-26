from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr = Field(max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)


class Registration(Credentials):
    password: SecretStr = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=100, pattern=r"^[^\x00-\x1F\x7F]*$")


class Profile(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    full_name: str | None
    created_at: datetime


class GuestStatus(BaseModel):
    limit: int
    remaining: int
    resets_at: datetime


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal["workspaces", "sources", "privacy"]
    request_id: UUID


class PreviewAnswer(GuestStatus):
    answer: str
