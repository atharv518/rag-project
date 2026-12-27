"""Gate 3. HTTP sessions plus real PostgreSQL, including same-vector decoys."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from app.db.models import Document, DocumentChunk, Invitation, Membership, WorkspaceEvent
from app.repositories.evidence import CompanyScope, PersonalScope, nearest, visible


async def account(client, name):
    client.cookies.clear()
    body = {"email": name + "@example.com", "password": "demoOnly"}
    assert (await client.post("auth/register", json=body)).status_code == 202
    response = await client.post("auth/login", json=body)
    assert response.status_code == 200
    return UUID(response.json()["id"]), dict(client.cookies)


def switch(client, cookies):
    client.cookies.clear()
    client.cookies.update(cookies)


async def company(client, slug):
    result = await client.post("organizations", json={"name": slug.title(), "slug": slug})
    assert result.status_code == 201 and result.json()["role"] == "admin"
    return "org/" + result.json()["id"]


async def issue(client, path, name, role="employee"):
    response = await client.post(
        path + "/invitations", json={"email": name + "@example.com", "role": role}
    )
    assert response.status_code == 201
    return response.json()


async def accept(client, invite):
    return await client.post("invitations/accept", json={"code": invite["code"]})


def test_scope_is_mandatory():
    for scope in [None, "public", CompanyScope(uuid4(), None), PersonalScope(None)]:
        with pytest.raises(ValueError):
            visible(scope)


async def test_roles_and_denials(api):
    c, sessions, _ = api
    assert (await c.get("organizations")).status_code == 401
    assert (await c.post("organizations", json={"name": "Nova", "slug": "nova"})).status_code == 401
    ada, a = await account(c, "ada")
    stale = await c.post(
        "organizations",
        json={"name": "Wrong", "slug": "wrong"},
        headers={"X-Nova-Account": str(uuid4())},
    )
    assert stale.status_code == 401 and (await c.get("organizations")).json() == []
    first = await company(c, "novatech")
    assert (
        await c.post("organizations", json={"name": "Other", "slug": "novatech"})
    ).status_code == 409
    assert (
        await c.post("organizations", json={"name": "   ", "slug": "bad slug"})
    ).status_code == 422
    assert (
        await c.post(first + "/invitations", json={}, headers={"Origin": "https://other.invalid"})
    ).status_code == 403
    for action in ["role", "remove"]:
        assert (
            await c.post(f"{first}/members/{ada}/{action}", json={"role": "employee"})
        ).status_code == 409
    bob, b = await account(c, "bob")
    second = await company(c, "finedge")
    invite = await issue(c, second, "ADA")
    assert invite["code"] not in (await c.get(second + "/team")).text
    assert (await accept(c, invite)).status_code == 404
    switch(c, a)
    assert (
        await c.post("invitations/accept", json={"code": invite["code"], "role": "admin"})
    ).status_code == 422
    assert (await accept(c, invite)).json()["role"] == "employee"
    assert (await accept(c, invite)).status_code == 404
    assert {r["slug"]: r["role"] for r in (await c.get("organizations")).json()} == {
        "novatech": "admin",
        "finedge": "employee",
    }
    assert (await c.get(second + "/team")).status_code == 403
    assert (
        await c.post(second + "/invitations", json={"role": "admin", "email": "c@example.com"})
    ).status_code == 403
    assert (await c.post(f"{second}/members/{bob}/remove", json={})).status_code == 403
    assert (await c.post(f"{first}/members/{bob}/remove", json={})).status_code == 404
    switch(c, b)
    assert (
        await c.post(f"{second}/members/{ada}/role", json={"role": "manager"})
    ).status_code == 204
    switch(c, a)
    assert (await c.get(second)).json()["role"] == "manager"
    assert (await c.get(second + "/team")).status_code == 403
    assert (await c.get(first)).json()["role"] == "admin"
    outsider, _ = await account(c, "outsider")
    assert (await c.get("organizations")).json() == []
    assert (await c.get("personal/history")).json() == []
    for path in [
        first,
        second + "/team",
        "org/history",
        "org//history",
        "org",
        "org/nope/history",
        "org/" + str(uuid4()),
    ]:
        denied = await c.get(path)
        assert denied.status_code == 404 and "Novatech" not in denied.text
        assert denied.headers["cache-control"] == "no-store"
    async with sessions() as db:
        events = (
            await db.scalars(select(WorkspaceEvent).where(WorkspaceEvent.actor_id == outsider))
        ).all()
        assert {e.action for e in events} == {"scope.denied", "workspace.denied"}
        assert any(str(e.organization_id) == first[4:] for e in events)
        assert (await db.scalar(select(Invitation))).token_hash != invite["code"]
        change = await db.scalar(
            select(WorkspaceEvent).where(WorkspaceEvent.action == "member.role")
        )
        assert (
            change.actor_id == bob
            and change.target_id == ada
            and change.role == "manager"
            and change.created_at
        )


async def test_invitation_lifecycle_and_concurrency(api):
    c, sessions, _ = api
    admin, a = await account(c, "admin")
    first = await company(c, "first")
    second = await company(c, "second")
    expired = await issue(c, first, "new")
    async with sessions.begin() as db:
        await db.execute(
            update(Invitation).values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    revoked = await issue(c, first, "new")
    path = f"/invitations/{revoked['id']}/revoke"
    assert (await c.post(second + path, json={})).status_code == 404
    assert (await c.post(first + path, json={})).status_code == 204
    valid = await issue(c, first, "new", "admin")
    old = await issue(c, first, "later", "admin")
    new, b = await account(c, "new")
    for invite in (expired, revoked):
        assert (await accept(c, invite)).status_code == 404
    attempts = await asyncio.gather(accept(c, valid), accept(c, valid))
    assert sorted(r.status_code for r in attempts) == [200, 404]
    assert (
        await c.post(f"{first}/members/{admin}/role", json={"role": "manager"})
    ).status_code == 204
    assert (
        await c.post(f"{first}/members/{admin}/role", json={"role": "admin"})
    ).status_code == 204
    await account(c, "later")
    assert (await accept(c, old)).status_code == 404
    switch(c, b)

    # Concurrent self-removal attempts must leave exactly one administrator.
    async def leave(actor, cookies):
        return await c.post(
            f"{first}/members/{actor}/remove",
            json={},
            headers={"Cookie": "nova_access=" + cookies["nova_access"]},
        )

    results = await asyncio.gather(leave(admin, a), leave(new, b))
    assert sorted(r.status_code for r in results) == [204, 409]
    async with sessions() as db:
        remaining = (
            await db.scalars(
                select(Membership).where(Membership.organization_id == UUID(first[4:]))
            )
        ).all()
        assert len(remaining) == 1 and remaining[0].role == "admin"


async def test_live_evidence_and_revocation(api):
    c, sessions, _ = api
    admin, a = await account(c, "alice")
    one = await company(c, "one")
    two = await company(c, "two")
    x, y = UUID(one[4:]), UUID(two[4:])
    invite = await issue(c, one, "member", "admin")
    user, b = await account(c, "member")
    assert (await accept(c, invite)).status_code == 200
    vector = [1.0] + [0.0] * 767
    ids = {}
    async with sessions.begin() as db:
        for label, owner, org in [
            ("private", user, None),
            ("other", admin, None),
            ("team", None, x),
            ("restricted", None, x),
            ("foreign", None, y),
            ("public", None, None),
            ("failed", None, x),
        ]:
            doc = Document(
                id=uuid4(),
                name=label,
                visibility="organization" if org else "personal" if owner else "public",
                organization_id=org,
                owner_user_id=owner,
                status="failed" if label == "failed" else "indexed",
                admin_only=label == "restricted",
            )
            ids[label] = uuid4()
            db.add(
                DocumentChunk(
                    id=ids[label],
                    document=doc,
                    content=label,
                    embedding=vector,
                    chunk_metadata={"organization_id": str(x), "user_id": str(user)},
                )
            )

    async def search(scope):
        async with sessions() as db:
            return {r.content for r in await nearest(db, scope, vector)}

    scope = CompanyScope(user, x)
    assert await search(scope) == {"team", "restricted"}
    assert await search(PersonalScope(user)) == {"private"}
    assert await search(CompanyScope(user, y)) == set()
    assert await search(CompanyScope(admin, y)) == {"foreign"}

    def link(space, label):
        return f"{space}/citations/{ids[label]}"

    for label in ["foreign", "public", "failed", "private", "other"]:
        assert (await c.get(link(one, label))).status_code == 404
    assert (await c.get(link("personal", "other"))).status_code == 404
    assert (await c.get(link("personal", "private"))).status_code == 200
    for label in ["team", "restricted"]:
        assert (await c.get(link(one, label))).json()["content"] == label
    assert len((await c.get(one + "/history")).json()) == 2
    switch(c, a)
    assert (await c.get(one + "/history")).json() == []
    assert (await c.get(link(two, "team"))).status_code == 404
    assert (
        await c.post(f"{one}/members/{user}/role", json={"role": "employee"})
    ).status_code == 204
    switch(c, b)
    assert await search(scope) == {"team"}
    assert (await c.get(link(one, "restricted"))).status_code == 404
    assert [r["content"] for r in (await c.get(one + "/history")).json()] == ["team"]
    switch(c, a)
    assert (await c.post(f"{one}/members/{user}/remove", json={})).status_code == 204
    switch(c, b)
    assert await search(scope) == set()
    for path in [one, one + "/team", one + "/history", link(one, "team")]:
        assert (await c.get(path)).status_code == 404
    assert (await c.get("organizations")).json() == []
    assert (await c.get("personal/history")).json()[0]["content"] == "private"
    assert (await c.get("users/me")).status_code == 200
