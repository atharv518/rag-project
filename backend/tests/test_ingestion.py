"""Gate 4, real HTTP sessions with disposable PostgreSQL, local objects and pgvector."""

import asyncio
import hashlib
import io
import json
import zipfile
from time import monotonic
from uuid import UUID, uuid4

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.actions import JavaScript
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import func, select, text, update
from test_workspace import accept, account, company, issue, switch

from app.core.config import Settings
from app.core.errors import AppValidationError, PrivacyPolicyViolationError
from app.db.models import Document, DocumentChunk, Source
from app.repositories.evidence import PersonalScope, nearest
from app.services.embeddings import LocalEmbedder, normalized, provider
from app.services.ingestion import Ingestion
from app.services.passages import MEDIA, split
from app.services.storage import LocalStorage, SupabaseStorage

PATH = "personal/documents"


def pdf(blank=False, unsafe=False):
    writer = PdfWriter()
    for number in (1, 2):
        page = writer.add_blank_page(500, 500)
        if blank:
            break
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            f"BT /F1 12 Tf 30 450 Td (Memo) Tj 0 -18 Td (Page {number} policy) Tj ET".encode()
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    if unsafe:
        writer.add_open_action(JavaScript("void(0)"))
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def docx(unsafe=False):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            """
        <Types><Override PartName="/word/document.xml"
        ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
        </Types>""",
        )
        archive.writestr(
            "word/document.xml",
            """
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Leave</w:t></w:r></w:p>
        <w:p><w:r><w:t>18   days</w:t></w:r></w:p></w:body></w:document>""",
        )
        if unsafe:
            archive.writestr("word/vbaProject.bin", b"blocked")
    return data.getvalue()


async def upload(c, data=b"private", name="demo.txt", path=PATH, **headers):
    return await c.post(
        path,
        content=data,
        headers={
            "Content-Type": MEDIA.get(name.split(".")[-1], "text/plain"),
            "X-File-Name": name,
            **headers,
        },
    )


async def submit(*args, **kwargs):
    response = await upload(*args, **kwargs)
    assert response.status_code == 202, response.text
    return UUID(response.json()["id"])


async def chunks(sessions, doc_id):
    async with sessions() as db:
        return (
            await db.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == doc_id)
                .order_by(DocumentChunk.chunk_index)
            )
        ).all()


async def test_four_formats_and_mapping(api):
    c, sessions, config = api
    user, _ = await account(c, "mapping")
    queue = Ingestion(config, sessions)
    for ext, data, expected, page, section in [
        ("txt", b"Training   manual", "Training manual", None, None),
        ("md", b"# Health\nStay home\n## Travel\nRail", "## Travel\nRail", None, "Travel"),
        ("docx", docx(), "Leave\n18 days", None, "Leave"),
        ("pdf", pdf(), "Page 2 policy", 2, None),
    ]:
        doc = await submit(c, data, "source." + ext)
        assert await queue.step()
        rows = await chunks(sessions, doc)
        assert rows
        row = rows[-1]
        assert (row.content, row.page_number, row.section) == (expected, page, section)
        assert len(row.embedding) == 768
        assert row.chunk_metadata["version"] == 1
        assert row.chunk_metadata["end"] - row.chunk_metadata["start"] == len(expected)
        if ext == "md":
            assert row.chunk_metadata["start"] == 19
        citation = (await c.get("personal/citations/" + str(row.id))).json()
        assert citation["version"] == 1 and citation["content"] == expected
        async with sessions() as db:
            matches = await nearest(db, PersonalScope(user), LocalEmbedder.vector(expected))
            assert matches[0].id == row.id
    await submit(c, pdf(blank=True), "scan.pdf")
    await queue.step()
    result = (await c.get(PATH)).json()[0]
    assert result["status"] == "failed" and result["failure"] == "NO_EXTRACTABLE_TEXT"


async def test_access_and_validation(api):
    c, sessions, config = api
    assert (await upload(c)).status_code == 401
    _, a = await account(c, "admin")
    org = await company(c, "acme")
    path = org + "/documents"
    invite = await issue(c, org, "member")
    assert (await upload(c, path=PATH + "?owner_user_id=" + str(uuid4()))).status_code == 422
    assert (await upload(c, Origin="https://invalid.test")).status_code == 403
    assert (await upload(c, **{"X-Audience": "admins"})).status_code == 422
    for name, data in [
        ("fake.pdf", b"hello"),
        ("bad.docx", docx(True)),
        ("active.pdf", pdf(unsafe=True)),
        ("bad.txt", b"abc\x00"),
        ("bad.txt", b"<script>"),
        ("../x.txt", b"file"),
        ("fake.txt", pdf()),
        ("bad.exe", b"MZ"),
        ("empty.txt", b""),
    ]:
        assert (await upload(c, data, name)).status_code == 422, name
    config.MAX_UPLOAD_SIZE_MB = 1
    assert (await upload(c, b"a" * (2 << 20))).status_code == 413
    assert not list(config.LOCAL_STORAGE_PATH.iterdir())
    private = await submit(c)
    restricted = await submit(c, path=path, **{"X-Audience": "admins"})
    shared = await submit(c, path=path, **{"X-Audience": "members"})
    queue = Ingestion(config, sessions)
    while await queue.step():
        pass
    link = org + "/citations/" + str((await chunks(sessions, restricted))[0].id)
    assert (await c.get(link)).status_code == 200
    await account(c, "member")
    assert (await upload(c, path=path)).status_code == 404
    assert (await accept(c, invite)).status_code == 200
    assert (await upload(c, path=path)).status_code == 403
    assert (await upload(c, path=f"{path}/{shared}/replace")).status_code == 403
    assert (await c.post(f"{path}/{shared}/delete")).status_code == 403
    assert (await c.post(f"{PATH}/{private}/delete")).status_code == 404
    assert (await c.get(PATH)).json() == []
    assert [d["id"] for d in (await c.get(path)).json()] == [str(shared)]
    assert (await c.get(link)).status_code == 404
    switch(c, a)
    assert (await c.post(f"{path}/{private}/delete")).status_code == 404
    assert (await c.post(f"{PATH}/{shared}/delete")).status_code == 404


async def test_retry_replacement_and_cleanup(api, monkeypatch):
    c, sessions, config = api
    await account(c, "retry")
    queue = Ingestion(config, sessions)
    doc = await submit(c, b"one two three four five")
    path = f"{PATH}/{doc}"
    config.CHUNK_SIZE_TOKENS = 3
    config.CHUNK_OVERLAP_TOKENS = 1
    config.EMBEDDING_PROVIDER = "gemini"
    config.SYNTHETIC_FILE_DIGESTS = set()
    for _ in range(2):
        await queue.step()
        assert (await c.get(PATH)).json()[0]["failure"] == "PRIVACY_POLICY_VIOLATION"
        assert not await chunks(sessions, doc)
        attempts = await asyncio.gather(c.post(path + "/retry"), c.post(path + "/retry"))
        assert sorted(r.status_code for r in attempts) == [202, 409]
    config.EMBEDDING_PROVIDER = "local"
    async with sessions.begin() as db:
        await db.execute(
            update(Source).values(state="processing", lease=uuid4(), available_at=func.now())
        )
    await asyncio.gather(queue.step(), queue.step())
    rows = await chunks(sessions, doc)
    assert [r.content for r in rows] == ["one two three", "three four five"]
    link = "personal/citations/" + str(rows[0].id)
    assert (await c.get(link)).status_code == 200
    await submit(c, pdf(blank=True), "empty.pdf", path + "/replace")
    await queue.step()
    result = (await c.get(PATH)).json()[0]
    assert result["replacement"] == "failed" and result["status"] == "indexed"
    assert (await c.get(link)).status_code == 200
    await submit(c, b"updated", path=path + "/replace")
    assert (await c.get(link)).status_code == 200
    while await queue.step():
        pass
    assert (await c.get(link)).status_code == 404
    assert (await c.get("personal/history")).json() == []
    rows = await chunks(sessions, doc)
    assert (
        len(rows) == 1 and rows[0].content == "updated" and rows[0].chunk_metadata["version"] == 2
    )
    assert (await c.post(path + "/delete")).status_code == 204
    assert not await chunks(sessions, doc)
    assert (await c.get(PATH)).json() == []
    with monkeypatch.context() as patch:

        async def unavailable(*args):
            raise OSError("private diagnostic")

        patch.setattr(LocalStorage, "delete", unavailable)
        assert await queue.cleanup()
    async with sessions.begin() as db:
        source = (await db.scalars(select(Source))).one()
        assert source.failure == "CLEANUP_FAILED"
        source.available_at = func.now()
    assert await queue.cleanup()
    assert not list((config.LOCAL_STORAGE_PATH / config.STORAGE_BUCKET_DOCUMENTS).iterdir())


async def test_large_upload_and_delete_during_work(api):
    c, sessions, config = api
    await account(c, "responsive")
    queue = Ingestion(config, sessions)
    existing = await submit(c, b"The workshop starts at noon.")
    await queue.step()
    citation = "personal/citations/" + str((await chunks(sessions, existing))[0].id)
    assert (await c.post("public/session")).status_code == 200
    uploading = asyncio.create_task(submit(c, b"evidence " * 500_000))
    await asyncio.sleep(0.03)
    assert (await c.get("health")).status_code == 200
    assert (await c.get(citation)).status_code == 200
    large = await uploading
    task = asyncio.create_task(queue.step())
    for _ in range(100):
        await asyncio.sleep(0.01)
        if (await c.get(PATH)).json()[0]["status"] == "processing":
            break
    assert not task.done()
    start = monotonic()
    responses = await asyncio.gather(
        c.get("health"),
        c.get(citation),
        c.post("public/preview", json={"topic": "sources", "request_id": str(uuid4())}),
        c.post(
            "personal/chat",
            json={"question": "When does the workshop start?", "request_id": str(uuid4())},
        ),
    )
    elapsed = monotonic() - start
    print(f"4.5 MB concurrent probes {elapsed:.3f}s")
    assert [r.status_code for r in responses] == [200, 200, 200, 200]
    assert "event: done" in responses[3].text and "noon" in responses[3].text
    assert elapsed < 3 and not task.done()
    assert (await c.post(f"{PATH}/{large}/delete")).status_code == 204
    await task
    assert not await chunks(sessions, large)
    async with sessions() as db:
        assert await db.get(Document, large) is None


async def test_atomic_publish_and_corrupt_source(api):
    c, sessions, config = api
    await account(c, "atomic")
    queue = Ingestion(config, sessions)
    config.CHUNK_SIZE_TOKENS = 2
    config.CHUNK_OVERLAP_TOKENS = 0
    doc = await submit(c, b"original")
    await queue.step()
    old = (await chunks(sessions, doc))[0].id
    path = f"{PATH}/{doc}"
    await submit(c, b"one two three four", path=path + "/replace")
    async with sessions.begin() as db:
        await db.execute(text("ALTER TABLE document_chunks ADD CHECK (chunk_index < 1)"))
    await queue.step()
    assert (await c.get(PATH)).json()[0]["failure"] == "INDEX_FAILED"
    assert [r.id for r in await chunks(sessions, doc)] == [old]
    async with sessions() as db:
        candidate = await db.scalar(select(Source).where(~Source.active))
        target = config.LOCAL_STORAGE_PATH / candidate.bucket / candidate.id.hex
        target.write_bytes(b"modified")
    assert (await c.post(path + "/retry")).status_code == 202
    await queue.step()
    assert (await c.get(PATH)).json()[0]["failure"] == "SOURCE_MISMATCH"
    assert [r.id for r in await chunks(sessions, doc)] == [old]


async def test_upload_lease_and_role_recheck(api, monkeypatch):
    c, sessions, config = api
    actor, _ = await account(c, "founder")
    org = await company(c, "scope")
    invite = await issue(c, org, "successor", "admin")
    founder = dict(c.cookies)
    await account(c, "successor")
    assert (await accept(c, invite)).status_code == 200
    successor = dict(c.cookies)
    switch(c, founder)
    storing = asyncio.Event()
    resume = asyncio.Event()
    original = LocalStorage.put

    async def paused(store, key, data):
        await original(store, key, data)
        storing.set()
        await resume.wait()

    monkeypatch.setattr(LocalStorage, "put", paused)
    path = org + "/documents"
    upload_task = asyncio.create_task(upload(c, path=path))
    await asyncio.wait_for(storing.wait(), 5)
    switch(c, successor)
    assert (await c.post(f"{org}/members/{actor}/remove")).status_code == 204
    resume.set()
    assert (await upload_task).status_code == 404
    assert (await c.get(path)).json() == []
    async with sessions.begin() as db:
        orphan = (await db.scalars(select(Source))).one()
        assert orphan.document_id is None
        orphan.available_at = func.now()
    assert await Ingestion(config, sessions).cleanup()
    assert not list((config.LOCAL_STORAGE_PATH / config.STORAGE_BUCKET_DOCUMENTS).iterdir())


def test_overlap_and_bad_vectors():
    parts = split([(3, "Policy", 0, " ".join(["text"] * 1000))], 512, 100)
    assert len(parts) == 3 and parts[1].start == 412 * 5
    for vector in [[1.0], [0] * 768, [float("nan")] * 768, [float("inf")] * 768, [True] * 768]:
        with pytest.raises(AppValidationError):
            normalized(vector)


async def test_managed_contracts(monkeypatch):
    config = Settings(
        SUPABASE_URL="https://example.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="test",
        GEMINI_API_KEY="test",
        EMBEDDING_PROVIDER="gemini",
        SYNTHETIC_FILE_DIGESTS=set(),
    )
    requests = []
    public = False

    def handler(request):
        requests.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            assert json.loads(request.content)["outputDimensionality"] == 768
            return httpx.Response(200, json={"embedding": {"values": [1] * 768}})
        if "bucket" in request.url.path:
            return httpx.Response(200, json={"public": public})
        return httpx.Response(200, content=b"text")

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
    )
    digest = hashlib.sha256(b"text").hexdigest()
    chunks = split([(None, None, 0, "text")], 512, 100)
    org = uuid4()
    with pytest.raises(PrivacyPolicyViolationError):
        await provider(config, org, digest).embed(chunks)
    config.SYNTHETIC_FILE_DIGESTS = {digest}
    with pytest.raises(PrivacyPolicyViolationError):
        await provider(config, org, digest).embed(chunks)
    assert not requests
    config.ALLOW_ORG_DATA_ON_FREE_TIER = True
    assert len((await provider(config, org, digest).embed(chunks))[0]) == 768
    store = SupabaseStorage(config, "private")
    key = uuid4()
    await store.put(key, b"text")
    assert await store.read(key, 4) == b"text"
    await store.delete(key)
    assert json.loads(requests[-1].content) == {"prefixes": [key.hex]}
    public = True
    with pytest.raises(ValueError, match="Private bucket"):
        await store.put(key, b"text")
    assert requests[-1].method == "GET"
