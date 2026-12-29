from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr

from app.db.models import MembershipRole


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewCompany(Input):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")
    slug: str = Field(min_length=2, max_length=60, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")


class Company(BaseModel):
    id: UUID
    name: str
    slug: str
    role: MembershipRole


class RoleChange(Input):
    role: MembershipRole


class Access(Input):
    department: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")
    can_invite: bool = False
    can_publish: bool = False


class Invite(RoleChange):
    deliver: bool = False
    email: EmailStr = Field(max_length=254)


class Accept(Input):
    code: SecretStr = Field(min_length=1, max_length=128)


class Pending(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    role: MembershipRole
    expires_at: datetime


class Issued(Pending):
    delivery: str = "manual"
    code: str


class Member(Access):
    id: UUID
    email: str
    role: MembershipRole


class Team(BaseModel):
    members: list[Member]
    invitations: list[Pending]


class Citation(BaseModel):
    id: UUID
    document_id: UUID
    name: str
    page_number: int | None
    content: str
    version: int
    section: str | None
    chunk_index: int | None
