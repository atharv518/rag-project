"""Phase 6 matrix on real pgvector, sessions and local files."""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, update
from test_chat import LEAVE, ask, completed
from test_ingestion import submit, upload
from test_workspace import accept, account, company, issue, switch

from app.db.models import UsageRecord
from app.services.ingestion import Ingestion


async def join(c, admin, path, name, role="employee", department="sales"):
    switch(c, admin)
    invitation = await issue(c, path, name, role)
    uid, cookies = await account(c, name)
    assert (await accept(c, invitation)).status_code == 200
    switch(c, admin)
    assert (
        await c.post(f"{path}/members/{uid}/access", json={"department": department})
    ).status_code == 204
    return uid, cookies


async def drain(queue):
    while await queue.step():
        pass


async def test_matrix(api):
    c, sessions, config = api
    queue = Ingestion(config, sessions)
    owner, admin = await account(c, "owner")
    path = await company(c, "matrix")
    manager, lead = await join(c, admin, path, "lead", "manager")
    staff, employee = await join(c, admin, path, "staff")
    _, other = await join(c, admin, path, "other", "manager", "support")
    endpoint = path + "/documents"
    access = f"{path}/members/{manager}/access"
    for aud in [
        "members",
        "admins",
        "department:support",
        "role:employee",
        "role:manager",
        "grant:" + str(staff),
    ]:
        await submit(c, b"Annual leave is 24 days.", path=endpoint, **{"X-Audience": aud})
    assert (
        await upload(c, path=endpoint, **{"X-Audience": "grant:" + str(uuid4())})
    ).status_code == 422
    assert (await c.post(path + "/settings", json={"name": "New name"})).status_code == 204
    assert (await c.get(path)).json()["name"] == "New name"
    assert (
        await c.post(f"{path}/members/{staff}/access", json={"can_invite": True})
    ).status_code == 403

    for cookies in (employee, lead):
        switch(c, cookies)
        for key in ("role", "remove", "access"):
            assert (
                await c.post(
                    f"{path}/members/{owner}/{key}", json={"role": "admin"} if key == "role" else {}
                )
            ).status_code == 403
        assert (await c.post(path + "/settings", json={"name": "bad"})).status_code == 403
        assert (
            await c.post(
                path + "/invitations", json={"email": "new@example.com", "role": "employee"}
            )
        ).status_code == 403
        for aud in (
            "admins",
            "members",
            "department:support",
            "grant:" + str(staff),
            "role:manager",
        ):
            assert (await upload(c, path=endpoint, **{"X-Audience": aud})).status_code == 403
    switch(c, employee)
    assert (await upload(c, path=endpoint, **{"X-Audience": "department:sales"})).status_code == 403
    await submit(c, b"Top private detail")
    switch(c, lead)
    doc = await submit(
        c, b"Travel to Oslo costs 17 credits.", path=endpoint, **{"X-Audience": "department:sales"}
    )
    assert (await c.post(f"{endpoint}/{doc}/delete")).status_code == 403
    assert (await c.post(f"{endpoint}/{doc}/reindex")).status_code == 403
    await drain(queue)
    for cookies, expected in [
        (
            admin,
            [
                "members",
                "admins",
                "department:support",
                "department:sales",
                "role:employee",
                "role:manager",
                "grant",
            ],
        ),
        (lead, ["members", "department:sales", "role:manager"]),
        (employee, ["members", "department:sales", "role:employee", "grant"]),
        (other, ["members", "department:support", "role:manager"]),
    ]:
        switch(c, cookies)
        rows = (await c.get(endpoint)).json()
        assert sorted(r["audience"] for r in rows) == sorted(expected)
        assert completed(await ask(c, path, LEAVE))["sources"]
        if cookies != employee:
            assert (await c.get("personal/documents")).json() == []
    switch(c, employee)
    answer = completed(await ask(c, path, "How much does travel to Oslo cost?"))
    assert "17 credits" in str(answer)
    link = path + "/citations/" + answer["sources"][0]["id"]
    assert (await c.get(link)).status_code == 200
    switch(c, other)
    assert (await c.get(link)).status_code == 404
    assert "17 credits" not in str(
        completed(await ask(c, path, "How much does travel to Oslo cost?"))
    )
    switch(c, admin)
    assert (
        await c.post(f"{path}/members/{staff}/access", json={"department": "support"})
    ).status_code == 204
    switch(c, employee)
    assert (await c.get(link)).status_code == 404
    assert (await c.get(path + "/conversations")).json()[-1]["unavailable"]
    audience_url = f"{endpoint}/{doc}/audience"
    assert (await c.post(audience_url, json={"audience": "members"})).status_code == 403
    switch(c, admin)
    assert (await c.post(audience_url, json={"audience": f"grant:{staff}"})).status_code == 204
    switch(c, employee)
    assert (await c.get(link)).status_code == 200
    switch(c, admin)
    assert (await c.post(audience_url, json={"audience": "department:sales"})).status_code == 204
    switch(c, employee)
    assert (await c.get(link)).status_code == 404
    switch(c, admin)
    assert (await c.post(f"{endpoint}/{doc}/reindex")).status_code == 202
    await drain(queue)
    row = next(r for r in (await c.get(endpoint)).json() if r["id"] == str(doc))
    assert row["version"] == 2 and row["audience"] == "department:sales"
    assert (
        await c.post(access, json={"department": "sales", "can_publish": True, "can_invite": True})
    ).status_code == 204
    switch(c, lead)
    await submit(c, path=endpoint, **{"X-Audience": "members"})
    for role in ("manager", "admin"):
        assert (
            await c.post(path + "/invitations", json={"email": "up@example.com", "role": role})
        ).status_code == 403
    invited = await issue(c, path, "newhire")
    await account(c, "newhire")
    assert (await accept(c, invited)).status_code == 200
    switch(c, lead)
    old = await issue(c, path, "later")
    switch(c, admin)
    assert (await c.post(access, json={"department": "sales"})).status_code == 204
    await account(c, "later")
    assert (await accept(c, old)).status_code == 404
    switch(c, lead)
    assert (await upload(c, path=endpoint, **{"X-Audience": "members"})).status_code == 403
    switch(c, admin)
    assert (
        await c.post(f"{path}/members/{manager}/role", json={"role": "employee"})
    ).status_code == 204
    switch(c, lead)
    assert (await c.get(path + "/report")).status_code == 403
    assert (await upload(c, path=endpoint, **{"X-Audience": "department:sales"})).status_code == 403
    assert "role:manager" not in (await c.get(endpoint)).text
    switch(c, admin)
    assert (await c.post(f"{path}/members/{staff}/remove")).status_code == 204
    invite = await issue(c, path, "staff")
    switch(c, employee)
    assert (await accept(c, invite)).status_code == 200
    assert "grant" not in (await c.get(endpoint)).text


async def test_analytics_and_recheck(api):
    c, sessions, config = api
    _, admin = await account(c, "owner")
    path = await company(c, "insights")
    manager, lead = await join(c, admin, path, "lead", "manager")
    _, a = await join(c, admin, path, "alice")
    _, b = await join(c, admin, path, "bob")
    _, other = await join(c, admin, path, "ops", "manager", "ops")
    elsewhere = await company(c, "elsewhere")
    completed(await ask(c, elsewhere, LEAVE))
    completed(await ask(c, "personal", LEAVE))
    report = path + "/report"
    private = "Who covers travel for PrivatePerson?"
    for cookie in (lead, a, b):
        switch(c, cookie)
        turn = completed(await ask(c, path, LEAVE))
        url = path + "/feedback/" + turn["key"]
        for rating in (
            "helpful",
            "unhelpful",
            "incorrect",
            "wrong_citation",
            "outdated",
            "missing_evidence",
        ):
            assert (await c.post(url, json={"rating": rating})).status_code == 204
        if cookie == a:
            assert (await c.get(report)).status_code == 403
            assert (
                await c.post(
                    path + "/assignments", json={"user_id": str(manager), "topic": "Leave"}
                )
            ).status_code == 403
        if cookie == lead:
            assert (await c.get(report)).json()["gaps"] == []
    switch(c, other)
    assert (await c.post(url, json={"rating": "helpful"})).status_code == 404
    completed(await ask(c, path, private))
    assert (await c.get(report)).json()["questions"] == 1
    assert (await c.get(report + "?department=sales")).status_code == 403
    switch(c, lead)
    data = (await c.get(report)).json()
    assert data["questions"] == 3 and data["unanswered"] == 3 and data["department"] == "sales"
    assert "activity" not in data and "assignments" not in data
    assert data["feedback"] == [dict(data["gaps"][0], label="missing_evidence")]
    assert data["gaps"] == [{"label": "Leave", "total": 3, "previous": 0, "current": 3}]
    async with sessions.begin() as db:
        await db.execute(
            update(UsageRecord)
            .where(UsageRecord.gap == "Leave")
            .values(created_at=func.now() - timedelta(days=8))
        )
    switch(c, admin)
    data = (await c.get(report)).json()
    assert data["questions"] == 4 and data["current"] == 1
    assert data["gaps"] == [{"label": "Leave", "total": 3, "previous": 3, "current": 0}]
    assert "PrivatePerson" not in str(data) and "Travel" not in str(data) and LEAVE not in str(data)
    assert (
        await c.post(path + "/assignments", json={"user_id": str(manager), "topic": "Leave"})
    ).status_code == 204
    assert (
        await c.post(path + "/assignments", json={"user_id": str(uuid4()), "topic": "Leave"})
    ).status_code == 403
    await submit(
        c, b"Annual leave is 24 days.", path=path + "/documents", **{"X-Audience": "members"}
    )
    await drain(Ingestion(config, sessions))
    switch(c, lead)
    assert (await c.get(path + "/access")).json()["tasks"][0]["topic"] == "Leave"
    assert "24 days" in str(completed(await ask(c, path, LEAVE)))
    switch(c, admin)
    assert (
        await c.post(path + "/assignments", json={"user_id": None, "topic": "Leave"})
    ).status_code == 204
    data = (await c.get(report)).json()
    assert data["assignments"] == [] and data["questions"] == 5 and data["unanswered"] == 4
    actions = {item["action"]: item for item in data["activity"]}
    assert actions["report.denied"]["outcome"] == "denied"
    assert actions["documentation.assign"]["outcome"] == "success"
    assert actions["documentation.assign"]["target_id"] == str(manager)
    assert all(item["actor_id"] and item["created_at"] for item in data["activity"])


async def test_invitation_email(api):
    c, _, config = api
    await account(c, "owner")
    path = await company(c, "mail")
    config.SMTP_HOST = "smtp.example.invalid"
    config.SMTP_FROM = "invite@example.com"
    form = {"role": "employee", "email": "receiver@example.com", "deliver": True}
    with patch("app.services.mail.smtplib.SMTP_SSL") as smtp:
        sent = (await c.post(path + "/invitations", json=form)).json()
        assert sent["delivery"] == "sent"
        message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        assert message["To"] == form["email"] and sent["code"] in message.get_content()
        smtp.side_effect = OSError("sensitive failure")
        form["email"] = "failed@example.com"
        failed = (await c.post(path + "/invitations", json=form)).json()
        assert failed["delivery"] == "failed"
    report = await c.get(path + "/report")
    assert sent["code"] not in report.text and "sensitive failure" not in report.text
    assert {
        item["outcome"] for item in report.json()["activity"] if item["action"] == "invite.email"
    } == {"sent", "failed"}
