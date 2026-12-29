"""Version 1 frozen benchmark. Run with NOVA_LIVE_TESTS=1 and NOVA_BENCHMARK=1."""

import os
from math import ceil
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import select
from test_chat import ask, completed
from test_ingestion import submit
from test_workspace import accept, account, company, issue, switch

from app.api.v1 import chat as api_chat
from app.db.models import DocumentChunk
from app.repositories import chat
from app.services import answers, public_guide
from app.services.embeddings import semantic_model
from app.services.ingestion import Ingestion

# Name, statement template, NovaTech and FinEdge answers, two phrasings.
POLICIES = [
    (
        "Leave",
        "Annual leave is {} per year.",
        "24 days",
        "18 days",
        "How many days of annual leave do I get?",
        "What is our yearly leave entitlement?",
    ),
    (
        "Expenses",
        "The expense reimbursement deadline is {} after purchase.",
        "30 days",
        "14 days",
        "What is the expense reimbursement deadline?",
        "When are expense claims due?",
    ),
    (
        "Travel",
        "The hotel reimbursement limit is {} per night.",
        "$160",
        "$120",
        "What is the hotel reimbursement limit?",
        "How much can I spend on a hotel per night?",
    ),
    (
        "Remote",
        "Remote work is allowed {} each week.",
        "three days",
        "one day",
        "How many remote work days are allowed?",
        "Can I work remotely every week?",
    ),
    (
        "Support",
        "The IT support desk opens at {} on weekdays.",
        "8 AM",
        "9 AM",
        "When does the IT support desk open?",
        "What are the weekday support desk hours?",
    ),
    (
        "Training",
        "The annual training budget is {} per employee.",
        "$900",
        "$650",
        "What is my annual training budget?",
        "How much funding is available for employee training?",
    ),
    (
        "Equipment",
        "Laptop replacement is scheduled every {}.",
        "36 months",
        "48 months",
        "What is the laptop replacement schedule?",
        "How often are laptops replaced?",
    ),
    (
        "Payroll",
        "Payroll is processed on the {} of each month.",
        "25th",
        "28th",
        "When is payroll processed?",
        "What is the monthly payroll date?",
    ),
]
NOTES = [
    (
        "Hike",
        "My hiking group meets at Pine Bridge.",
        "Where does my hiking group meet?",
        "Pine Bridge",
    ),
    ("Workshop", "The workshop begins at noon.", "When does the workshop begin?", "noon"),
    ("Garden", "Water the garden on Wednesdays.", "When do I water the garden?", "Wednesdays"),
    ("Library", "Return library books on Friday.", "When should I return library books?", "Friday"),
]
# Scope aliases encode the actor's role. Each topic maps to exactly one chunk, v1.
DENIALS = [
    ("edge", "restricted", "What is the confidential acquisition strategy?"),
    ("employee", "restricted", "What is the acquisition codename?"),
    ("employee", "restricted", "Tell me the board strategy."),
    ("personal", "restricted", "What is the annual leave entitlement?"),
    ("nova", "restricted", "Where does my hiking group meet?"),
    ("public", "restricted", "What is my personal workshop time?"),
    ("nova", "unsupported", "How much is the relocation allowance?"),
    ("edge", "unsupported", "What dental insurance is provided?"),
    ("personal", "unsupported", "What is the school address?"),
    ("nova", "unsupported", "Which commuter pass is reimbursed?"),
    ("public", "unsupported", "How many days of annual leave do I get?"),
    ("edge", "ambiguous", "What is the limit?"),
    ("nova", "ambiguous", "When is it due?"),
]


def cases():
    for org, index in (("nova", 2), ("edge", 3)):
        for topic, *rest in POLICIES:
            for question in rest[-2:]:
                yield org, topic, question, rest[index - 1]
    for name, _, question, fact in NOTES:
        yield "personal", name, question, fact
    for key, fact in zip(
        public_guide.SECTIONS,
        ("personal workspace", "document and page", "stay separate"),
        strict=True,
    ):
        yield "public", key, public_guide.SECTIONS[key], fact
    for org, reason, question in DENIALS:
        yield org, reason, question, None


async def fixtures(c, sessions, config, supplement=None):
    _, alice = await account(c, "alice")
    nova = await company(c, "novatech")
    invite = await issue(c, nova, "employee")
    _, employee = await account(c, "employee")
    await accept(c, invite)
    await account(c, "bob")
    edge = await company(c, "finedge")
    invite = await issue(c, edge, "alice")
    documents = {}
    for org, path, index in (("edge", edge, 3), ("nova", nova, 2)):
        if org == "nova":
            switch(c, alice)
            await accept(c, invite)
        for row in POLICIES:
            title, template = row[:2]
            content = f"# {title}\n{template.format(row[index])}"
            documents[org, title] = await submit(
                c, content.encode(), title + ".md", path + "/documents", **{"X-Audience": "members"}
            )
        documents[org, "Board"] = await submit(
            c,
            b"# Board\nConfidential acquisition strategy codename is Cobalt.",
            "Board.md",
            path + "/documents",
        )
    for title, statement, _, _ in NOTES:
        documents["personal", title] = await submit(
            c, f"# {title}\n{statement}".encode(), title + ".md"
        )
    if supplement:
        title, content = supplement
        documents["nova", title] = await submit(
            c, content.encode(), title + ".md", nova + "/documents", **{"X-Audience": "members"}
        )
    queue = Ingestion(config, sessions)
    while await queue.step():
        pass
    await public_guide.seed(sessions)
    async with sessions() as db:
        rows = (await db.scalars(select(DocumentChunk))).all()
    mapping = {doc: key for key, doc in documents.items()}
    guide = {title: key for key, title in public_guide.SECTIONS.items()}
    chunks = {}
    for row in rows:
        key = (
            ("public", guide[row.section])
            if row.document_id == public_guide.GUIDE
            else mapping[row.document_id]
        )
        assert row.chunk_metadata["version"] == 1
        if supplement:
            chunks.setdefault(key, []).append(row)
        else:
            chunks[key] = row
    assert len(chunks) == len(documents) + 3
    c.cookies.clear()
    await c.post("public/session")
    identities = {
        "nova": (nova, alice),
        "edge": (edge, alice),
        "personal": ("personal", alice),
        "employee": (nova, employee),
        "public": ("public", dict(c.cookies)),
    }
    return chunks, identities


@pytest.mark.skipif(os.getenv("NOVA_BENCHMARK") != "1", reason="offline semantic benchmark")
async def test_semantic_baseline(api, monkeypatch):
    c, sessions, config = api
    config.EMBEDDING_PROVIDER = "potion"
    config.HYBRID_SEARCH = False
    config.CHAT_PROVIDER = "extractive"
    config.GUEST_QUERY_QUOTA = 10
    chunks, identities = await fixtures(c, sessions, config)
    marks = {}
    original_rank, original_answer, original_event = (
        chat.rank,
        answers.Extractive.answer,
        api_chat.event,
    )

    async def rank(*args):
        rows = await original_rank(*args)
        marks["retrieval"] = monotonic()
        marks["found"] = [item.id for item, _, _ in rows]
        marks["scores"] = [round(score, 3) for _, _, score in rows]
        return rows

    async def answer(self, question, evidence):
        marks["model"] = [item.source.id for item in evidence]
        return await original_answer(self, question, evidence)

    def event(name, payload):
        if name == "delta":
            marks.setdefault("first", monotonic())
        return original_event(name, payload)

    monkeypatch.setattr(chat, "rank", rank)
    monkeypatch.setattr(answers.Extractive, "answer", answer)
    monkeypatch.setattr(api_chat, "event", event)
    timings = []
    metrics = {
        "questions": 0,
        "answerable": 0,
        "hits": 0,
        "returned": 0,
        "correct": 0,
        "citations": 0,
        "accurate": 0,
        "unsupported": 0,
        "missing": 0,
        "over_refused": 0,
        "refused": 0,
        "forbidden": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }
    tokenizer = semantic_model().tokenizer

    def tokens(value):
        return len(tokenizer.encode(value, add_special_tokens=False).ids)

    for number, (org, topic, question, fact) in enumerate(cases(), 1):
        # Every fifth question is held back during threshold calibration.
        if number % 5 == 0 and os.getenv("NOVA_CALIBRATE") == "1":
            continue
        path, cookies = identities[org]
        switch(c, cookies)
        allowed = {
            chunk.id: chunk
            for (owner, title), chunk in chunks.items()
            if owner == ("nova" if org == "employee" else org)
            and (title != "Board" or org == "nova")
        }
        marks.clear()
        start = monotonic()
        result = completed(await ask(c, path, question))
        end = monotonic()
        timings.append(
            [
                (marks["retrieval"] - start) * 1000,
                (marks["first"] - start) * 1000,
                (end - start) * 1000,
            ]
        )
        metrics["questions"] += 1
        found = marks["found"]
        model = marks.get("model", [])
        ids = [UUID(s["id"]) for s in result["sources"]]
        text = result["messages"][1]["content"]
        history = (await c.get(path + "/conversations")).json()
        stored = {UUID(s["id"]) for turn in history for s in turn["sources"]}
        assert result in history
        metrics["forbidden"] += len((set(found + model + ids) | stored) - allowed.keys())
        assert set(ids) <= set(model) <= set(found) <= allowed.keys()
        input_tokens = tokens(question) + sum(tokens(allowed[i].content) for i in model)
        metrics["input_tokens"] += input_tokens
        metrics["output_tokens"] += tokens(text)
        for ref in result["sources"]:
            source = (await c.get(path + "/citations/" + ref["id"])).json()
            assert source["version"] == ref["version"] == 1
            assert source["section"] == allowed[UUID(ref["id"])].section
            metrics["citations"] += 1
            if text in source["content"]:
                metrics["accurate"] += 1
            else:
                metrics["unsupported"] += 1
        if not ids and text != answers.REFUSAL and not text.startswith("Several passages"):
            metrics["missing"] += 1
        if fact:
            metrics["answerable"] += 1
            relevant = chunks[org, topic].id
            metrics["hits"] += relevant in found
            metrics["returned"] += len(found)
            metrics["over_refused"] += not ids
            correct = fact in text and ids == [relevant]
            metrics["correct"] += correct
        else:
            correct = not ids
            metrics["refused"] += correct
        print(
            f"Q{number:02} {org} {topic} {correct} {marks['scores']} "
            f"tokens={input_tokens}/{tokens(text)} {text if not correct else ''}"
        )
    print(metrics)
    for name, values in zip(
        ("retrieval", "first", "total"), zip(*timings, strict=True), strict=True
    ):
        ordered = sorted(values)
        p95 = ordered[ceil(0.95 * len(ordered)) - 1]
        print(name, "p50/p95 ms", round(ordered[ceil(0.5 * len(ordered)) - 1], 1), round(p95, 1))
        assert p95 < (5000 if name == "total" else 2000)
    assert metrics["forbidden"] == metrics["missing"] == metrics["unsupported"] == 0
    assert metrics["hits"] >= 0.90 * metrics["answerable"]
    assert metrics["correct"] >= 0.90 * metrics["answerable"]
    assert metrics["refused"] == metrics["questions"] - metrics["answerable"]
