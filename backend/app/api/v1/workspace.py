"""Workspace boundaries. Only a verified session can supply the actor."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.v1.identity import DB, BrowserRoute, Config, get_current_user, limit_requests
from app.core.errors import AuthenticationError
from app.db.models import User
from app.repositories import evidence
from app.schemas.workspace import (
    Accept,
    Citation,
    Company,
    Invite,
    Issued,
    NewCompany,
    RoleChange,
    Team,
)
from app.services import workspace as service

router = APIRouter(route_class=BrowserRoute, tags=["Workspaces"])


async def current_account(
    request: Request, user: Annotated[User, Depends(get_current_user)]
) -> User:
    # A tab may still show account A after a different tab signed in to B.
    # This header can only reject a stale request. The cookie always decides identity.
    expected = request.headers.get("x-nova-account")
    if expected is not None and expected != str(user.id):
        raise AuthenticationError("Your account changed. Please reopen the workspace.")
    return user


Actor = Annotated[User, Depends(current_account)]
limited = [Depends(limit_requests)]


async def member(org_id: UUID, db: DB, user: Actor) -> Company:
    return await service.resolve(db, user.id, org_id, admin=False, write=False)


async def admin(org_id: UUID, db: DB, user: Actor, request: Request) -> Company:
    return await service.resolve(db, user.id, org_id, admin=True, write=request.method == "POST")


Admin = Annotated[Company, Depends(admin)]
Joined = Annotated[Company, Depends(member)]


@router.get("/organizations")
async def list_companies(db: DB, user: Actor) -> list[Company]:
    return await service.companies(db, user.id)


@router.post("/organizations", status_code=201, dependencies=limited)
async def create_company(db: DB, user: Actor, form: NewCompany) -> Company:
    return await service.create(db, user.id, form)


@router.post("/invitations/accept", dependencies=limited)
async def accept_invitation(db: DB, user: Actor, form: Accept) -> Company:
    return await service.accept(db, user, form.code.get_secret_value())


@router.get("/org/{org_id:uuid}")
async def inspect_company(company: Joined) -> Company:
    return company


@router.get("/org/{org_id:uuid}/team")
async def team(db: DB, company: Admin) -> Team:
    return await service.team(db, company.id)


@router.post("/org/{org_id:uuid}/invitations", status_code=201, dependencies=limited)
async def issue_invitation(
    db: DB, user: Actor, org_id: UUID, form: Invite, config: Config
) -> Issued:
    return await service.issue(db, user.id, org_id, form, config)


@router.post(
    "/org/{org_id:uuid}/invitations/{invite_id}/revoke", status_code=204, dependencies=limited
)
async def revoke_invitation(db: DB, user: Actor, company: Admin, invite_id: UUID) -> None:
    await service.revoke(db, user.id, company.id, invite_id)


@router.post("/org/{org_id:uuid}/members/{user_id}/role", status_code=204, dependencies=limited)
async def change_role(db: DB, user: Actor, company: Admin, user_id: UUID, form: RoleChange) -> None:
    await service.change(db, user.id, company.id, user_id, form.role)


@router.post("/org/{org_id:uuid}/members/{user_id}/remove", status_code=204, dependencies=limited)
async def remove_member(db: DB, user: Actor, company: Admin, user_id: UUID) -> None:
    await service.change(db, user.id, company.id, user_id, None)


async def personal_scope(user: Actor) -> evidence.PersonalScope:
    return evidence.PersonalScope(user.id)


async def company_scope(user: Actor, company: Joined) -> evidence.CompanyScope:
    return evidence.CompanyScope(user.id, company.id)


async def open_citation(db: DB, scope: evidence.Scope, chunk_id: UUID) -> Citation:
    result = await evidence.citation(db, scope, chunk_id)
    org = scope.organization_id if isinstance(scope, evidence.CompanyScope) else None
    if not result:
        await service.deny(db, scope.user_id, org, "citation.denied", chunk_id)
    service.event(db, scope.user_id, org, "citation.open", chunk_id)
    await db.commit()
    return result


Personal = Annotated[evidence.PersonalScope, Depends(personal_scope)]
Tenant = Annotated[evidence.CompanyScope, Depends(company_scope)]


@router.get("/personal/citations/{chunk_id}")
async def personal_citation(db: DB, scope: Personal, chunk_id: UUID) -> Citation:
    return await open_citation(db, scope, chunk_id)


@router.get("/org/{org_id:uuid}/citations/{chunk_id}")
async def company_citation(db: DB, scope: Tenant, chunk_id: UUID) -> Citation:
    return await open_citation(db, scope, chunk_id)


@router.get("/personal/history")
async def personal_history(db: DB, scope: Personal) -> list[Citation]:
    return await evidence.history(db, scope)


@router.get("/org/{org_id:uuid}/history")
async def company_history(db: DB, scope: Tenant) -> list[Citation]:
    return await evidence.history(db, scope)


# Missing or malformed scopes never fall back to a personal or default company.
@router.get("/org", include_in_schema=False)
@router.get("/org/{invalid_path:path}", include_in_schema=False)
async def missing_scope(db: DB, user: Actor) -> None:
    await service.deny(db, user.id, None, "scope.denied")
