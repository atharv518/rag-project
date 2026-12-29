"""Company metrics use event-time department snapshots. Never select message bodies."""

import re
from datetime import timedelta

from sqlalchemy import func, select

from app.db.models import ChatTurn, Membership, WorkspaceEvent
from app.db.models import UsageRecord as Usage
from app.db.models.workspace import DocumentationTask

TOPICS = {
    "Leave": {"leave", "vacation", "holiday", "pto"},
    "Travel": {"travel", "hotel", "flight", "mileage"},
    "Expenses": {"expenses", "expense", "reimbursement", "receipt"},
    "Equipment": {"laptop", "laptops", "equipment", "device"},
    "Benefits": {"insurance", "benefits", "pension"},
    "Onboarding": {"onboarding", "orientation", "induction"},
}
MIN_PEOPLE = 3


def topic(question: str) -> str:
    words = set(re.findall(r"[a-z]+", question.lower()))
    return next((name for name, terms in TOPICS.items() if terms & words), "Other")


def window(org, department=None):
    filters = [
        Usage.organization_id == org,
        Usage.request_type == "chat",
        Usage.created_at >= func.now() - timedelta(days=14),
    ]
    if department is not None:
        filters.append(Usage.department == department)
    return filters


async def groups(db, filters, field, *, feedback=False):
    recent = Usage.created_at >= func.now() - timedelta(days=7)
    people = func.count(func.distinct(Usage.user_id))
    query = select(
        field.label("label"),
        func.count().label("total"),
        func.count().filter(recent).label("current"),
        people.filter(recent).label("new_people"),
        people.filter(~recent).label("old_people"),
    ).select_from(Usage)
    if feedback:
        query = query.join(
            ChatTurn,
            (ChatTurn.key == Usage.request_key)
            & (ChatTurn.organization_id == Usage.organization_id),
        )
    rows = await db.execute(
        query.where(*filters, field.is_not(None))
        .group_by(field)
        .having(people >= MIN_PEOPLE)
        .order_by(field)
    )
    result = []
    for row in rows:
        split = (row.new_people == 0 or row.new_people >= MIN_PEOPLE) and (
            row.old_people == 0 or row.old_people >= MIN_PEOPLE
        )
        result.append(
            {
                "label": row.label,
                "total": row.total,
                "current": row.current if split else None,
                "previous": row.total - row.current if split else None,
            }
        )
    return result


async def assignments(db, org, member_id=None):
    query = (
        select(DocumentationTask.topic, Membership.user_id, DocumentationTask.assigned_at)
        .join(Membership, Membership.id == DocumentationTask.assignee)
        .where(DocumentationTask.organization_id == org, Membership.organization_id == org)
    )
    if member_id:
        query = query.where(Membership.id == member_id)
    return [dict(row) for row in (await db.execute(query)).mappings()]


async def report(db, org, department):
    filters = window(org, department)
    recent = Usage.created_at >= func.now() - timedelta(days=7)
    totals = (
        await db.execute(
            select(
                func.count().label("questions"),
                func.count().filter(recent).label("current"),
                func.count(Usage.gap).label("unanswered"),
            )
            .select_from(Usage)
            .where(*filters)
        )
    ).one()
    result = dict(
        totals._mapping,
        department=department,
        gaps=await groups(db, filters, Usage.gap),
        feedback=await groups(db, filters, ChatTurn.feedback, feedback=True),
    )
    if department is None:
        result["assignments"] = await assignments(db, org)
        E = WorkspaceEvent
        rows = await db.execute(
            select(E.actor_id, E.action, E.target_id, E.role, E.outcome, E.created_at)
            .where(E.organization_id == org, E.action != "citation.open")
            .order_by(E.created_at.desc())
            .limit(40)
        )
        result["activity"] = [dict(row) for row in rows.mappings()]
    return result
