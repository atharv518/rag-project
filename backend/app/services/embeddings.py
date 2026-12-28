"""Development feature hashing and policy-gated Gemini text embeddings."""

import asyncio
import hashlib
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Protocol
from uuid import UUID

import httpx

from app.core.config import SCHEMA_EMBEDDING_DIMENSIONS as DIMENSIONS
from app.core.config import Settings
from app.core.errors import AppValidationError, PrivacyPolicyViolationError
from app.core.privacy_gate import DataClassification, PrivacyGateEnforcer, Purpose
from app.services.passages import Passage


class Embedder(Protocol):
    model: str

    async def embed(self, chunks: list[Passage]) -> list[list[float]]: ...

    async def query(self, question: str) -> list[float]: ...


def normalized(values: list) -> list[float]:
    if len(values) != DIMENSIONS or any(type(v) not in (float, int) for v in values):
        raise AppValidationError("Invalid embedding shape.", error_code="INVALID_VECTOR")
    length = math.hypot(*values)
    if not math.isfinite(length) or not length:
        raise AppValidationError("Invalid embedding values.", error_code="INVALID_VECTOR")
    return [v / length for v in values]


class LocalEmbedder:
    model = "local-token-hash-v1"

    @staticmethod
    def vector(text: str) -> list[float]:
        values = [0.0] * DIMENSIONS
        for token in re.findall(r"\w{1,12}|[^\w\s]", text.casefold()):
            digest = hashlib.blake2b(token.encode(), digest_size=4).digest()
            values[int.from_bytes(digest) % DIMENSIONS] += 1
        return normalized(values)

    async def embed(self, chunks: list[Passage]) -> list[list[float]]:
        return await asyncio.to_thread(lambda: [self.vector(c.content) for c in chunks])

    async def query(self, question: str) -> list[float]:
        return self.vector(question)


@lru_cache(maxsize=1)
def semantic_model():
    from model2vec import StaticModel

    path = Path(__file__).resolve().parents[2] / ".models" / "potion-base-8M"
    if not path.is_dir():
        raise RuntimeError("Run scripts/prepare_embeddings.py first.")
    return StaticModel.from_pretrained(str(path))


class SemanticEmbedder:
    model = "potion-base-8M-bf8b056"

    @staticmethod
    def encode(texts: list[str]) -> list[list[float]]:
        # Zero padding preserves cosine distance in the existing pgvector column.
        vectors = semantic_model().encode(texts, max_length=None).tolist()
        return [normalized(v + [0.0] * (DIMENSIONS - 256)) for v in vectors]

    async def embed(self, chunks: list[Passage]) -> list[list[float]]:
        return await asyncio.to_thread(self.encode, [c.content for c in chunks])

    async def query(self, question: str) -> list[float]:
        return (await asyncio.to_thread(self.encode, [question]))[0]


class GeminiEmbedder:
    def __init__(self, config: Settings, org: UUID | None, synthetic: bool):
        self.config = config
        self.model = config.GEMINI_EMBEDDING_MODEL
        self.org = str(org) if org else None
        self.synthetic = synthetic
        self.gate = PrivacyGateEnforcer(
            default_tier=config.EXTERNAL_AI_DATA_TIER,
            allow_org_test_data_on_free_tier=config.ALLOW_ORG_DATA_ON_FREE_TIER,
        )

    async def embed(self, chunks: list[Passage]) -> list[list[float]]:
        return await self.dispatch([chunk.content for chunk in chunks], "RETRIEVAL_DOCUMENT")

    async def query(self, question: str) -> list[float]:
        return (await self.dispatch([question], "RETRIEVAL_QUERY"))[0]

    async def dispatch(self, texts: list[str], task: str) -> list[list[float]]:
        label = (
            DataClassification.ORGANIZATION_CONFIDENTIAL
            if self.org
            else DataClassification.PERSONAL_SENSITIVE
        )
        if self.synthetic:
            label = DataClassification.SYNTHETIC_TEST
        vectors = []
        async with httpx.AsyncClient(
            timeout=self.config.EMBEDDING_REQUEST_TIMEOUT_SECONDS
        ) as client:
            for text in texts:
                self.gate.evaluate_dispatch(
                    data_classification=label,
                    organization_id=self.org,
                    is_test_data=self.synthetic,
                    provider_name="gemini",
                    model_name=self.model,
                    purpose=Purpose.EMBEDDING,
                )
                if not self.config.GEMINI_API_KEY:
                    raise PrivacyPolicyViolationError("Missing provider configuration.")
                response = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:embedContent",
                    headers={"x-goog-api-key": self.config.GEMINI_API_KEY},
                    json={
                        "content": {"parts": [{"text": text}]},
                        "taskType": task,
                        "outputDimensionality": DIMENSIONS,
                    },
                )
                response.raise_for_status()
                vectors.append(normalized(response.json()["embedding"]["values"]))
        return vectors


def provider(config: Settings, org: UUID | None, digest: str, *, question=False) -> Embedder:
    demo = config.APP_ENV in {"development", "testing"}
    if config.EMBEDDING_PROVIDER == "local" and demo:
        return LocalEmbedder()
    if config.EMBEDDING_PROVIDER == "potion":
        return SemanticEmbedder()
    if config.EMBEDDING_PROVIDER == "gemini":
        approved = config.SYNTHETIC_QUESTION_DIGESTS if question else config.SYNTHETIC_FILE_DIGESTS
        return GeminiEmbedder(config, org, demo and digest in approved)
    raise PrivacyPolicyViolationError("Unsupported embedding provider.")
