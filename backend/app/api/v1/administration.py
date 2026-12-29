"""Scoped organization controls. Never accept a report scope from the client."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.api.v1.identity import DB, BrowserRoute
from app.api.v1.workspace import Actor, Admin, Joined, limited
from app.core.errors import AppValidationError
from app.db.models import Membership, Organization, UsageRecord
from app.db.models.workspace import DocumentationTask
from app.repositories.documents import managed
from app.repositories.evidence import CompanyScope
from app.schemas.workspace import Access, Input
from app.services import insights, workspace
from app.services.documents import audience_fields

router = APIRouter(prefix="/org/{org_id:uuid}", tags=["Administration"], route_class=BrowserRoute)


class SettingsChange(Input):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1F\x7F]+$")


class Audience(Input):
    audience: str = Field(min_length=1, max_length=80)


@router.post("/documents/{doc_id}/audience", status_code=204, dependencies=limited)
async def audience(db: DB, user: Actor, company: Admin, doc_id: UUID, form: Audience) -> None:
    scope = CompanyScope(user.id, company.id)
    fields = await audience_fields(db, scope, form.audience, False)
    doc, _ = await managed(db, scope, doc_id)
    doc.admin_only = fields["admin_only"]
    doc.department = fields.get("department")
    doc.reader_role = fields.get("reader_role")
    doc.grant_id = fields.get("grant_id")
    workspace.event(db, user.id, company.id, "document.audience", doc.id)
    await db.commit()


class Assignment(Input):
    topic: str = Field(max_length=48)
    user_id: UUID | None


@router.get("/access")
async def access(db: DB, user: Actor, company: Joined):
    member = await workspace.membership(db, user.id, company.id)
    manager = member.role == "manager"
    return {
        "department": member.department,
        "can_invite": manager and member.can_invite,
        "can_publish": manager and member.can_publish,
        "tasks": await insights.assignments(db, company.id, member.id),
    }


@router.post("/members/{user_id}/access", status_code=204, dependencies=limited)
async def permissions(db: DB, user: Actor, company: Admin, user_id: UUID, form: Access) -> None:
    target = await db.scalar(
        select(Membership).where(
            Membership.organization_id == company.id, Membership.user_id == user_id
        )
    )
    if not target or (target.role != "manager" and (form.can_invite or form.can_publish)):
        await workspace.deny(db, user.id, company.id, "grant.denied", user_id)
    if target.can_invite and not form.can_invite:
        await workspace.revoke_pending(db, user.id, company.id, user_id)
    for attr, value in form.model_dump().items():
        if getattr(target, attr) != value:
            setattr(target, attr, value)
            action = (
                "department.change"
                if attr == "department"
                else attr + (".grant" if value else ".revoke")
            )
            workspace.event(db, user.id, company.id, action, user_id)
    await db.commit()


@router.post("/settings", status_code=204, dependencies=limited)
async def settings(db: DB, user: Actor, company: Admin, form: SettingsChange) -> None:
    await db.execute(
        update(Organization).where(Organization.id == company.id).values(name=form.name)
    )
    workspace.event(db, user.id, company.id, "company.rename", company.id)
    await db.commit()


@router.get("/report")
async def report(db: DB, user: Actor, company: Joined, request: Request):
    member = await workspace.membership(db, user.id, company.id)
    if request.query_params or not (
        member.role == "admin" or member.role == "manager" and member.department
    ):
        await workspace.deny(db, user.id, company.id, "report.denied")
    return await insights.report(
        db, company.id, None if member.role == "admin" else member.department
    )


@router.post("/assignments", status_code=204, dependencies=limited)
async def assign(db: DB, user: Actor, company: Admin, form: Assignment) -> None:
    org = company.id
    if form.user_id is None:
        await db.execute(
            delete(DocumentationTask).where(
                DocumentationTask.organization_id == org, DocumentationTask.topic == form.topic
            )
        )
        workspace.event(db, user.id, org, "documentation.close")
    else:
        topics = await insights.groups(db, insights.window(org), UsageRecord.gap)
        if not any(row["label"] == form.topic for row in topics):
            raise AppValidationError("Choose a current knowledge gap.")
        assignee = await db.scalar(
            select(Membership.id).where(
                Membership.organization_id == org, Membership.user_id == form.user_id
            )
        )
        if not assignee:
            await workspace.deny(db, user.id, org, "grant.denied", form.user_id)
        await db.execute(
            insert(DocumentationTask)
            .values(organization_id=org, topic=form.topic, assignee=assignee)
            .on_conflict_do_update(
                index_elements=["organization_id", "topic"],
                set_={"assignee": assignee, "assigned_at": func.now()},
            )
        )
        workspace.event(db, user.id, org, "documentation.assign", form.user_id)
    await db.commit()
