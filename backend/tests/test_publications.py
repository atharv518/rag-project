"""Gate 7. Real HTTP authorization, worker, storage and PostgreSQL, controlled upstream HTTP."""

import os
from uuid import UUID

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from test_chat import LEAVE, ask, completed
from test_ingestion import chunks, submit, upload
from test_workspace import accept, account, company, issue, switch

from app.core.config import Connector, Settings
from app.core.errors import AppValidationError, ExternalServiceError
from app.db.models import Publication
from app.repositories.chat import hybrid
from app.repositories.evidence import CompanyScope
from app.services import connectors
from app.services.embeddings import LocalEmbedder
from app.services.ingestion import Ingestion

WEB = Connector(kind="website", url="https://docs.example.org/leave")
REPO = Connector(kind="github", url="https://github.com/demo/handbook/blob/main/leave.md")


async def test_atomic_publication_and_history(api, monkeypatch):
    c, sessions, config = api
    _, admin = await account(c, "editor")
    org = await company(c, "nova")
    invite = await issue(c, org, "reader")
    path = org + "/documents"
    date = "X-Effective-Date"
    assert (await upload(c, path=path, **{date: "2099-01-01"})).status_code == 422
    doc = await submit(
        c, b"Annual leave is 18 days.", path=path, **{date: "2025-02-01", "X-Audience": "members"}
    )
    private = await submit(c, b"Annual leave is 81 days.", path=path)
    await submit(c, b"Annual leave is 88 days.")
    queue = Ingestion(config, sessions)
    while await queue.step():
        pass
    target = f"{path}/{doc}"
    original = completed(await ask(c, org, LEAVE))
    # Admin has other evidence. Use the employee for the definitive policy check.
    assert "88 days" not in str(original)
    reader_id, reader = await account(c, "reader")
    assert (await accept(c, invite)).status_code == 200
    first = completed(await ask(c, org, LEAVE))
    assert "18 days" in first["messages"][1]["content"]
    old = org + "/citations/" + first["sources"][0]["id"]
    assert (await c.get(f"{path}/{private}/versions")).status_code == 404
    switch(c, admin)
    await submit(c, b"Annual leave is 24 days.", path=target + "/replace", **{date: "2026-01-01"})
    switch(c, reader)
    assert (await c.get(old)).status_code == 200
    assert "18 days" in str(completed(await ask(c, org, LEAVE)))
    with monkeypatch.context() as patch:

        async def incomplete(*args):
            return []

        patch.setattr(LocalEmbedder, "embed", incomplete)
        await queue.step()
    switch(c, admin)
    failed = (await c.get(path)).json()
    assert any(
        d["failure"] == "INVALID_INDEX" and d["active"] and d["version"] == 1 for d in failed
    )
    assert (await c.get(old)).status_code == 200
    assert (await c.post(target + "/retry")).status_code == 202
    while await queue.step():
        pass
    switch(c, reader)
    versions = (await c.get(target + "/versions")).json()
    assert [(v["version"], v["active"], v["effective_date"]) for v in versions] == [
        (2, True, "2026-01-01"),
        (1, False, "2025-02-01"),
    ]
    assert versions[1]["indexed_at"] < versions[0]["indexed_at"]
    assert (await c.get(old)).status_code == 404
    assert all(
        t["unavailable"] and not t["messages"] for t in (await c.get(org + "/conversations")).json()
    )
    current = completed(await ask(c, org, LEAVE))
    assert "24 days" in current["messages"][1]["content"]
    assert [s["version"] for s in current["sources"]] == [2]
    assert len(await chunks(sessions, doc)) == 1
    async with sessions() as db:
        scope = CompanyScope(reader_id, UUID(org[4:]))
        for weight in (1, 0.25, 0.75):
            rows = await hybrid(
                db,
                scope,
                LocalEmbedder.model,
                LocalEmbedder.vector(LEAVE),
                0.0,
                "annual leave ' OR 1=1",
                weight,
            )
            assert [row.content for row, _, _ in rows] == ["Annual leave is 24 days."]
    switch(c, admin)
    assert (await c.post(target + "/delete")).status_code == 204
    async with sessions() as db:
        assert not await db.scalar(
            select(func.count()).select_from(Publication).where(Publication.document_id == doc)
        )


def stub_upstream(monkeypatch, responses):
    client = httpx.AsyncClient

    async def address(host):
        return "93.184.216.34"

    def handle(request):
        assert request.url.host == "93.184.216.34"
        assert request.extensions["sni_hostname"] == request.headers["host"]
        if request.headers["host"] == "api.github.com":
            assert request.url.path == "/repos/demo/handbook/contents/leave.md"
            assert request.url.params["ref"] == "main"
            assert request.headers["accept"] == "application/vnd.github.raw+json"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        status, media, content = responses.pop(0)
        return httpx.Response(
            status, headers={"content-type": media}, stream=httpx.ByteStream(content)
        )

    monkeypatch.setattr(connectors, "public_address", address)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs),
    )


@pytest.mark.parametrize(
    ("source", "media", "body", "removed"),
    [
        (
            WEB,
            "text/html",
            b"<head>secret</head><p>Annual leave is 18 days.</p><script>secret</script>",
            403,
        ),
        (REPO, "text/plain", b"# Leave\nAnnual leave is 18 days.", 404),
    ],
)
async def test_connected_lifecycle(api, monkeypatch, source, media, body, removed):
    c, sessions, config = api
    _, admin = await account(c, "editor")
    org = await company(c, "nova")
    other = await company(c, "edge")
    invite = await issue(c, org, "reader")
    config.CONNECTORS = {UUID(org[4:]): {"policy": source}}
    sync = "/connectors/policy/sync"
    responses = [
        (200, media, body),
        (200, media, body),
        (503, media, b""),
        (200, media, body.replace(b"18", b"24")),
        (removed, media, b""),
    ]
    stub_upstream(monkeypatch, responses)
    assert (await c.post(other + sync)).status_code == 404
    assert (await c.get(org + "/connectors")).json()["policy"]["kind"] == source.kind
    result = await c.post(org + sync)
    assert result.status_code == 200, result.text
    identifier = result.json()["id"]
    path = org + "/documents/" + identifier
    queue = Ingestion(config, sessions)
    await queue.step()
    item = (await c.get(org + "/documents")).json()[0]
    assert item["audience"] == "admins" and item["origin"] == source.url
    assert (await upload(c, path=path + "/replace")).status_code == 409
    assert (await c.post(path + "/reindex")).status_code == 409
    assert (await c.post(org + sync)).json()["status"] == "unchanged"
    assert (await c.post(org + sync)).status_code == 502
    assert "18 days" in str(completed(await ask(c, org, LEAVE)))
    _, reader = await account(c, "reader")
    await accept(c, invite)
    assert (await c.post(org + sync)).status_code == 403
    assert (await c.get(org + "/documents")).json() == []
    switch(c, admin)
    assert (await c.post(path + "/audience", json={"audience": "members"})).status_code == 204
    switch(c, reader)
    answer = completed(await ask(c, org, LEAVE))
    link = org + "/citations/" + answer["sources"][0]["id"]
    assert "secret" not in (await c.get(link)).text
    switch(c, admin)
    assert (await c.post(org + sync)).json()["id"] == identifier
    assert (await c.post(path + "/audience", json={"audience": "admins"})).status_code == 204
    switch(c, reader)
    assert (await c.get(link)).status_code == 404
    await queue.step()
    assert (await c.get(org + "/documents")).json() == []
    switch(c, admin)
    new = completed(await ask(c, org, LEAVE))
    assert "24 days" in str(new) and new["sources"][0]["version"] == 2
    assert (await c.post(org + sync)).json()["status"] == "removed"
    assert not responses
    assert not await chunks(sessions, UUID(identifier))
    assert (await c.get(org + "/documents")).json() == []
    assert (await c.get(org + "/conversations")).json()[-1]["unavailable"]
    while await queue.step():
        pass
    assert not any(p.is_file() for p in config.LOCAL_STORAGE_PATH.rglob("*"))


async def test_registry_and_network_limits(monkeypatch):
    with pytest.raises(ValidationError):
        Connector(kind="website", url="https://example.org/page?token=secret")
    with pytest.raises(ValidationError):
        Settings(CONNECTORS={UUID(int=1): {"../outside": WEB}})
    with pytest.raises(AppValidationError):
        await connectors.public_address("127.0.0.1")
    stub_upstream(
        monkeypatch,
        [(302, "text/html", b""), (200, "text/html", b"abcdef"), (200, "text/html", b"page")],
    )
    with pytest.raises(ExternalServiceError):
        await connectors.fetch(WEB, 100)
    with pytest.raises(AppValidationError):
        await connectors.fetch(WEB, 5)
    monkeypatch.setitem(
        connectors.REGISTRY, "example", lambda url, media, text: ("txt", text.upper())
    )
    assert await connectors.fetch(Connector(kind="example", url=WEB.url), 100) == ("txt", b"PAGE")


@pytest.mark.skipif(os.getenv("NOVA_CONNECTOR_SMOKE") != "1", reason="external public sites")
async def test_anonymous_public_sources(api):
    """Opt-in live transport check. Keep external content in the disposable local database."""
    c, sessions, config = api
    await account(c, "operator")
    org = await company(c, "samples")
    config.CONNECTORS = {
        UUID(org[4:]): {
            "example": Connector(kind="website", url="https://example.org/"),
            "guide": Connector(
                kind="github",
                url="https://github.com/github/gitignore/blob/main/README.md",
            ),
        }
    }
    queue = Ingestion(config, sessions)
    for key, phrase in (("example", "documentation examples"), ("guide", "gitignore")):
        response = await c.post(f"{org}/connectors/{key}/sync")
        assert response.status_code == 200, response.status_code
        doc = UUID(response.json()["id"])
        await queue.step()
        rows = await chunks(sessions, doc)
        assert any(phrase in row.content for row in rows)
        print(key, "indexed passages", len(rows))
        assert (await c.post(f"{org}/documents/{doc}/delete")).status_code == 204
        await queue.cleanup()
