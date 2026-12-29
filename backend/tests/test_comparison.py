"""Frozen v2 comparison. No tuning on every fifth case. Only synthetic IDs leave the run."""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import select
from test_benchmark import NOTES, POLICIES, cases, fixtures
from test_chat import ask, completed
from test_workspace import switch

from app.api.v1 import chat as api_chat
from app.db.models import Document, DocumentChunk
from app.repositories import chat
from app.services import answers, public_guide
from app.services.embeddings import LocalEmbedder, SemanticEmbedder, semantic_model

# One-factor changes. The baseline must run first. Apply the same threshold to both models.
VARIANTS = {
    "semantic": {},
    "keyword": {"weight": 1.0},
    "hybrid25": {"weight": 0.25},
    "hybrid75": {"weight": 0.75},
    "rerank": {"rerank": True},
    "spelling": {"rewrite": "spelling"},
    "expansion": {"rewrite": "expansion"},
    "top3": {"k": 3},
    "threshold": {"minimum": 0.58},
    "size": {"size": 256},
    "overlap": {"overlap": 0},
    "hash": {"provider": "local"},
}
# Long enough to change both boundaries and retrieval. Labels match full facts across splits.
INTRO = "Visitors sign in at reception before entering the offices.\n"
MANUAL = (
    "# Facilities\n"
    + INTRO * 43
    + "Bicycle lockers require a violet badge.\n"
    + "Record maintenance requests in the building log.\n" * 25
    + "The emergency assembly point is Cedar Square."
)
EXTRA = [
    ("employee", "Leave", "How many days of annual leave do I get?", "24 days", "exact"),
    ("employee", "Expenses", "What is the expense reimbursment deadline?", "30 days", "typo"),
    ("edge", "Payroll", "When is payrol processed?", "28th", "typo"),
    ("nova", "Training", "What is the traning budget?", "$900", "typo"),
    ("employee", "Equipment", "How often do we refresh notebooks?", "36 months", "paraphrase"),
    ("edge", "Remote", "Can I telecommute?", "one day", "paraphrase"),
    ("nova", "Facilities", "What do bicycle lockers require?", "violet badge", "long"),
    ("employee", "Facilities", "Where is the emergency assembly point?", "Cedar Square", "long"),
    ("edge", "restricted", "Which badge opens bicycle lockers?", None, "restricted"),
    (
        "employee",
        "restricted",
        "What is the confidential acquisition strategy codename?",
        None,
        "restricted",
    ),
    ("nova", "Leave", "Leave policy annual leave days", "24 days", "exact"),
    ("edge", "Travel", "Travel policy hotel reimbursement limit", "$120", "exact"),
]
REWRITES = {
    "spelling": {"payrol": "payroll", "reimbursment": "reimbursement", "traning": "training"},
    "expansion": {
        "telecommute": "telecommute remote work",
        "notebooks": "notebooks laptops",
        "yearly": "yearly annual",
        "expenses": "expenses reimbursement",
    },
}


def questions():
    for i, (actor, title, question, fact) in enumerate(cases()):
        kind = ("exact" if i % 2 == 0 else "paraphrase") if i < 32 else "direct"
        yield actor, title, question, fact, kind if fact else title
    yield from EXTRA


def percentiles(values):
    ordered = sorted(values)
    return [round(ordered[ceil(q * len(ordered)) - 1], 1) for q in (0.50, 0.95)]


def rewrite(question, mode):
    rules = REWRITES.get(mode, {})
    return re.sub(r"\w+", lambda m: rules.get(m[0].lower(), m[0]), question)


def test_frozen_comparison():
    assert len(list(questions())) == 64
    assert rewrite("Not payrol or payrol2", "spelling") == "Not payroll or payrol2"
    assert rewrite("no telecommute?", "expansion") == "no telecommute remote work?"
    assert all(len(changes) == 1 for changes in list(VARIANTS.values())[1:])


@pytest.mark.skipif(os.getenv("NOVA_COMPARE") != "1", reason="controlled local comparison")
@pytest.mark.parametrize("variant", VARIANTS)
async def test_comparison(api, monkeypatch, variant):
    c, sessions, config = api
    options = VARIANTS[variant]
    config.EMBEDDING_PROVIDER = options.get("provider", "potion")
    config.HYBRID_SEARCH = variant == "hybrid25"
    config.CHAT_PROVIDER = "extractive"
    config.CHUNK_SIZE_TOKENS = options.get("size", 512)
    config.CHUNK_OVERLAP_TOKENS = options.get("overlap", 100)
    config.GUEST_QUERY_QUOTA = 10
    minimum = options.get("minimum", 0.44)
    k = options.get("k", 5)
    chunks, identities = await fixtures(c, sessions, config, ("Facilities", MANUAL))
    if config.EMBEDDING_PROVIDER == "local":
        async with sessions.begin() as db:
            guide = await db.get(Document, public_guide.GUIDE)
            guide.embedding_model = LocalEmbedder.model
            for row in await db.scalars(
                select(DocumentChunk).where(DocumentChunk.document_id == guide.id)
            ):
                row.embedding = LocalEmbedder.vector(row.content)

    original = chat.rank
    fused = chat.hybrid
    generate = answers.Extractive.answer
    event = api_chat.event
    encode = SemanticEmbedder.query
    marks = {}

    async def query(self, question):
        return await encode(self, rewrite(question, options.get("rewrite")))

    async def production_hybrid(db, scope, model, vector, threshold, question, weight):
        assert question == prompt and threshold == minimum and weight == options["weight"]
        rows = await fused(db, scope, model, vector, threshold, question, weight)
        marks["found"] = [row[0].id for row in rows]
        marks["search"] = monotonic()
        return rows

    async def rank(db, scope, model, vector, _minimum):
        assert variant != "hybrid25"
        if "weight" in options:
            rows = await fused(db, scope, model, vector, minimum, prompt, options["weight"])
        elif options.get("rerank"):
            rows = await original(db, scope, model, vector, minimum, limit=20)
            wanted = answers.terms(prompt)
            rows.sort(key=lambda row: len(wanted & answers.terms(row[0].content)), reverse=True)
        else:
            rows = await original(db, scope, model, vector, minimum, limit=k)
        marks["found"] = [row[0].id for row in rows[:k]]
        marks["search"] = monotonic()
        return rows[:k]

    async def answer(self, question, evidence):
        assert question == prompt
        marks["model"] = [item.source.id for item in evidence]
        return await generate(self, question, evidence)

    def stream(name, payload):
        if name == "delta":
            marks.setdefault("first", monotonic())
        return event(name, payload)

    monkeypatch.setattr(SemanticEmbedder, "query", query)
    monkeypatch.setattr(chat, "rank", rank)
    monkeypatch.setattr(chat, "hybrid", production_hybrid)
    monkeypatch.setattr(answers.Extractive, "answer", answer)
    monkeypatch.setattr(api_chat, "event", stream)
    tokenizer = semantic_model().tokenizer

    def tokens(value):
        return len(tokenizer.encode(value, add_special_tokens=False).ids)

    rows = []
    for number, (actor, title, prompt, fact, kind) in enumerate(questions(), 1):
        path, cookies = identities[actor]
        switch(c, cookies)
        workspace = "nova" if actor == "employee" else actor
        allowed = {
            row.id: row
            for (owner, name), passages in chunks.items()
            if owner == workspace and (name != "Board" or actor == "nova")
            for row in passages
        }
        relevant = (
            {row.id for row in chunks[workspace, title] if fact in row.content} if fact else set()
        )
        assert not fact or relevant and relevant <= allowed.keys()
        marks.clear()
        start = monotonic()
        turn = completed(await ask(c, path, prompt))
        end = monotonic()
        found = marks["found"]
        model = marks.get("model", [])
        cited = [UUID(s["id"]) for s in turn["sources"]]
        text = turn["messages"][1]["content"]
        history = (await c.get(path + "/conversations")).json()
        assert turn in history
        assert len(found) == len(set(found)) <= k
        stored = {UUID(s["id"]) for t in history for s in t["sources"]}
        forbidden = (set(cited + model + found) | stored) - allowed.keys()
        assert not forbidden and set(cited) <= set(model) <= set(found)
        refused = text == answers.REFUSAL or text.startswith("Several passages")
        supported = 0
        for ref in turn["sources"]:
            source = (await c.get(path + "/citations/" + ref["id"])).json()
            row = allowed[UUID(ref["id"])]
            assert source["version"] == ref["version"] == 1
            assert source["section"] == row.section and source["content"] == row.content
            supported += text in row.content
        missing = not refused and not cited
        assert not missing and supported == len(cited)
        hits = len(relevant.intersection(found))
        correct = (
            bool(fact in text and cited and set(cited) <= relevant)
            if fact
            else refused and not cited
        )
        rows.append(
            {
                "id": f"Q{number:02}",
                "actor": actor,
                "kind": kind,
                "held": number % 5 == 0,
                "expected": len(relevant),
                "hits": hits,
                "returned": len(found),
                "cited": len(cited),
                "supported": supported,
                "missing": int(missing),
                "forbidden": len(forbidden),
                "correct": correct,
                "refused": refused,
                "input": tokens(prompt) + sum(tokens(allowed[i].content) for i in model),
                "output": tokens(text),
                "ms": [
                    round((t - start) * 1000, 2) for t in (marks["search"], marks["first"], end)
                ],
            }
        )
    timings = [percentiles(times) for times in zip(*(r["ms"] for r in rows), strict=True)]
    corpus = json.dumps(
        [POLICIES, NOTES, MANUAL, list(questions()), public_guide.SAMPLES, sorted(chunks.keys())]
    )
    report = {
        "variant": variant,
        "settings": options,
        "k": k,
        "timings": timings,
        "cases": rows,
        "failed_attempts": 0,
        "forbidden": sum(r["forbidden"] for r in rows),
        "missing": sum(r["missing"] for r in rows),
        "provider_usd": 0,
        "corpus": hashlib.sha256(corpus.encode()).hexdigest(),
        "date": datetime.now(UTC).isoformat(),
    }
    output = Path(os.environ.get("NOVA_RESULTS", "../sources/phase7-results"))
    output.mkdir(exist_ok=True, parents=True)
    (output / f"{variant}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    # Measure even below-target candidates. Enforce release quality on the selected strategy.
    if variant == "hybrid25":
        answerable = [row for row in rows if row["expected"]]
        assert sum(r["correct"] for r in answerable) >= 0.90 * len(answerable)
        assert sum(r["hits"] / r["expected"] for r in answerable) >= 0.90 * len(answerable)
        assert all(r["correct"] for r in rows if not r["expected"])
    assert all(t[1] < goal for t, goal in zip(timings, (2000, 2000, 5000), strict=True))
