"""Workspace writes serialize on the company row before re-reading membership."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AuthorizationError, ConflictError, NotFoundError
from app.db.models import Invitation, Membership, MembershipRole, Organization, User, WorkspaceEvent
from app.schemas.workspace import Company, Invite, Issued, Member, NewCompany, Pending, Team
from app.services import mail
from app.services.identity import digest


def event(
    db: AsyncSession,
    actor: UUID,
    org: UUID | None,
    action: str,
    target: UUID | None = None,
    role: MembershipRole | None = None,
    outcome: str = "success",
) -> None:
    db.add(
        WorkspaceEvent(
            actor_id=actor,
            organization_id=org,
            action=action,
            target_id=target,
            role=role,
            outcome=outcome,
        )
    )


async def deny(
    db: AsyncSession, actor: UUID, org: UUID | None, action: str, target: UUID | None = None
) -> NoReturn:
    await db.rollback()
    event(db, actor, org, action, target, outcome="denied")
    await db.commit()
    if action in ("upload.denied", "report.denied", "grant.denied", "invitation.denied"):
        raise AuthorizationError("Permission required.")
    if action == "admin.denied":
        raise AuthorizationError("Administrator access required.")
    if action == "invite.denied":
        raise NotFoundError("Invitation unavailable. Check your account, code and expiry.")
    raise NotFoundError("Workspace or resource unavailable.")


async def companies(db: AsyncSession, actor: UUID) -> list[Company]:
    rows = await db.execute(
        select(Organization, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == actor)
        .order_by(Organization.name, Organization.id)
    )
    return [Company(id=o.id, name=o.name, slug=o.slug, role=role) for o, role in rows]


async def create(db: AsyncSession, actor: UUID, form: NewCompany) -> Company:
    org = await db.scalar(
        insert(Organization)
        .values(**form.model_dump(), created_by=actor)
        .on_conflict_do_nothing(index_elements=["slug"])
        .returning(Organization.id)
    )
    if not org:
        raise ConflictError("Choose a different company slug.")
    db.add(Membership(user_id=actor, organization_id=org, role=MembershipRole.admin))
    event(db, actor, org, "company.create", actor, MembershipRole.admin)
    await db.commit()
    return Company(id=org, **form.model_dump(), role=MembershipRole.admin)


async def resolve(db: AsyncSession, actor: UUID, org: UUID, *, admin: bool, write: bool) -> Company:
    company = await db.scalar(
        select(Organization).where(Organization.id == org).with_for_update(read=not write)
    )
    role = await db.scalar(
        select(Membership.role).where(
            Membership.organization_id == org, Membership.user_id == actor
        )
    )
    if not company or not role:
        await deny(db, actor, org, "workspace.denied")
    if admin and role != MembershipRole.admin:
        await deny(db, actor, org, "admin.denied")
    return Company(id=org, name=company.name, slug=company.slug, role=role)


async def membership(db: AsyncSession, actor: UUID, org: UUID) -> Membership:
    member = await db.scalar(
        select(Membership)
        .where(Membership.user_id == actor, Membership.organization_id == org)
        .execution_options(populate_existing=True)
    )
    if not member:
        await deny(db, actor, org, "workspace.denied")
    return member


async def revoke_pending(db, actor, org, target):
    revoked = await db.scalars(
        update(Invitation)
        .where(*pending(org), Invitation.issued_by == target)
        .values(revoked_at=func.clock_timestamp())
        .returning(Invitation.id)
    )
    for invitation_id in revoked:
        event(db, actor, org, "invite.revoke", invitation_id)


def pending(org: UUID):
    return (
        Invitation.organization_id == org,
        Invitation.revoked_at.is_(None),
        Invitation.accepted_at.is_(None),
        Invitation.expires_at > func.clock_timestamp(),
    )


async def team(db: AsyncSession, org: UUID) -> Team:
    members = await db.execute(
        select(
            User.id,
            User.email,
            Membership.role,
            Membership.department,
            Membership.can_publish,
            Membership.can_invite,
        )
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.organization_id == org)
        .order_by(User.email)
    )
    invites = await db.scalars(
        select(Invitation).where(*pending(org)).order_by(Invitation.expires_at)
    )
    return Team(
        members=[Member(**row) for row in members.mappings()],
        invitations=[Pending.model_validate(i) for i in invites],
    )


async def issue(db: AsyncSession, actor: UUID, org: UUID, form: Invite, config: Settings) -> Issued:
    await resolve(db, actor, org, admin=False, write=True)
    member = await membership(db, actor, org)
    if member.role != "admin" and not (
        member.role == "manager" and member.can_invite and form.role == "employee"
    ):
        await deny(db, actor, org, "invitation.denied")
    email = form.email.lower()
    if await db.scalar(
        select(Membership.id)
        .join(User)
        .where(Membership.organization_id == org, func.lower(User.email) == email)
    ):
        raise ConflictError("This person already belongs to this company.")
    if await db.scalar(select(Invitation.id).where(*pending(org), Invitation.email == email)):
        raise ConflictError("Revoke the existing invitation first.")
    code = secrets.token_urlsafe(32)
    invitation = Invitation(
        id=uuid4(),
        organization_id=org,
        email=email,
        issued_by=actor,
        role=form.role,
        token_hash=digest(code),
        expires_at=datetime.now(UTC) + timedelta(hours=48),
    )
    db.add(invitation)
    event(db, actor, org, "invite.issue", invitation.id, form.role)
    await db.commit()
    result = Issued(**Pending.model_validate(invitation).model_dump(), code=code)
    if form.deliver:
        result.delivery = await mail.deliver(config, email, code)
        event(db, actor, org, "invite.email", invitation.id, outcome=result.delivery)
        await db.commit()
    return result


async def revoke(db: AsyncSession, actor: UUID, org: UUID, invitation_id: UUID) -> None:
    changed = await db.scalar(
        update(Invitation)
        .where(*pending(org), Invitation.id == invitation_id)
        .values(revoked_at=func.clock_timestamp())
        .returning(Invitation.id)
    )
    if not changed:
        await deny(db, actor, org, "invite.denied", invitation_id)
    event(db, actor, org, "invite.revoke", invitation_id)
    await db.commit()


async def accept(db: AsyncSession, user: User, code: str) -> Company:
    match = (Invitation.token_hash == digest(code), Invitation.email == user.email.lower())
    org = await db.scalar(select(Invitation.organization_id).where(*match))
    if not org:
        await deny(db, user.id, None, "invite.denied")
    company = await db.scalar(select(Organization).where(Organization.id == org).with_for_update())
    invite = await db.scalar(select(Invitation).where(*match, *pending(org)).with_for_update())
    if not invite or not company:
        await deny(db, user.id, org, "invite.denied")
    issuer = await db.scalar(
        select(Membership.id)
        .join(User)
        .where(
            Membership.user_id == invite.issued_by,
            Membership.organization_id == org,
            (Membership.role == "admin")
            | (
                (Membership.role == "manager") & Membership.can_invite & (invite.role == "employee")
            ),
            User.is_active,
        )
    )
    if not issuer:
        await deny(db, user.id, org, "invite.denied")
    if await db.scalar(
        select(Membership.id).where(
            Membership.organization_id == org, Membership.user_id == user.id
        )
    ):
        raise ConflictError("You already belong to this company.")
    invite.accepted_at = datetime.now(UTC)
    db.add(Membership(organization_id=org, user_id=user.id, role=invite.role))
    event(db, user.id, org, "invite.accept", invite.id, invite.role)
    await db.commit()
    return Company(id=org, name=company.name, slug=company.slug, role=invite.role)


async def change(
    db: AsyncSession, actor: UUID, org: UUID, target: UUID, role: MembershipRole | None
) -> None:
    member = await db.scalar(
        select(Membership).where(Membership.organization_id == org, Membership.user_id == target)
    )
    if not member:
        await deny(db, actor, org, "member.denied", target)
    if member.role == role:
        return
    if member.role == MembershipRole.admin:
        successor = await db.scalar(
            select(Membership.id)
            .join(User)
            .where(
                Membership.organization_id == org,
                Membership.user_id != target,
                Membership.role == "admin",
                User.is_active,
            )
        )
        if not successor:
            raise ConflictError("Promote another active member before changing the last admin.")
    await revoke_pending(db, actor, org, target)
    member.can_invite = member.can_publish = False
    if role is None:
        await db.delete(member)
    else:
        member.role = role
    event(db, actor, org, "member.remove" if role is None else "member.role", target, role)
    await db.commit()
