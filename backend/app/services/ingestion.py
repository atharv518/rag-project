"""Bounded FastAPI workers. PostgreSQL owns the queue and the publication fence."""

import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import uuid4

import structlog
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppValidationError, PrivacyPolicyViolationError
from app.db.models import Document, DocumentChunk, Publication, Source
from app.db.session import async_session_maker
from app.services.embeddings import normalized, provider
from app.services.passages import extract, split
from app.services.storage import storage

log = structlog.get_logger(__name__)


class Ingestion:
    def __init__(self, config: Settings, sessions: async_sessionmaker = async_session_maker):
        self.config = config
        self.sessions = sessions
        self.wake = asyncio.Event()
        self.uploads = asyncio.Semaphore(config.MAX_INGESTION_CONCURRENCY)

    @asynccontextmanager
    async def running(self):
        tasks = [
            asyncio.create_task(self.worker()) for _ in range(self.config.MAX_INGESTION_CONCURRENCY)
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def worker(self):
        while True:
            self.wake.clear()
            try:
                if await self.step():
                    continue
            except Exception as exc:  # noqa: BLE001 - isolate failed jobs and database outages
                log.error("ingestion_worker_failed", failure=type(exc).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), 5)
            except TimeoutError:
                pass

    async def step(self) -> bool:
        # Skip documents already locked by a competing worker or a workspace mutation.
        async with self.sessions.begin() as db:
            row = (
                await db.execute(
                    select(Document, Source)
                    .join(Source, Source.document_id == Document.id)
                    .where(
                        Source.state.in_(("pending", "processing")),
                        Source.available_at <= func.now(),
                    )
                    .order_by(Source.available_at)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).first()
            if row:
                doc, source = row
                source.lease = uuid4()
                source.available_at = func.now() + timedelta(
                    seconds=self.config.INGESTION_TIMEOUT_SECONDS + 10
                )
                source.state = "processing"
                if doc.status != "indexed":
                    doc.status = "processing"
                org = doc.organization_id
        if row:
            await self.process(source, org)
        cleaned = await self.cleanup()
        return bool(row) or cleaned

    async def cleanup(self) -> bool:
        # A detached source can never be linked again once its reservation expires.
        async with self.sessions.begin() as db:
            source = await db.scalar(
                select(Source)
                .where(Source.document_id.is_(None), Source.available_at <= func.now())
                .order_by(Source.available_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if source is None:
                return False
            try:
                async with asyncio.timeout(30):
                    await storage(self.config, source).delete(source.id)
            except Exception:  # noqa: BLE001 - retain the cleanup record for any adapter failure
                source.failure = "CLEANUP_FAILED"
                source.available_at = func.now() + timedelta(minutes=1)
                log.warning("source_cleanup_failed", source_id=str(source.id))
            else:
                await db.delete(source)
        return True

    async def process(self, source: Source, org):
        started = monotonic()
        count = 0
        failure = None
        try:
            async with asyncio.timeout(self.config.INGESTION_TIMEOUT_SECONDS):
                data = await storage(self.config, source).read(source.id, source.size)
                if len(data) != source.size or hashlib.sha256(data).hexdigest() != source.digest:
                    raise AppValidationError("Invalid source.", error_code="SOURCE_MISMATCH")
                blocks = await extract(data, source.name.rsplit(".", 1)[1].lower())
                chunks = await asyncio.to_thread(
                    split, blocks, self.config.CHUNK_SIZE_TOKENS, self.config.CHUNK_OVERLAP_TOKENS
                )
                embedder = provider(self.config, org, source.digest)
                vectors = await embedder.embed(chunks)
                if await self.publish(source, chunks, vectors, embedder.model):
                    count = len(chunks)
                else:
                    failure = "SUPERSEDED"
        except (AppValidationError, PrivacyPolicyViolationError) as exc:
            failure = exc.error_code
        except TimeoutError:
            failure = "INGESTION_TIMEOUT"
        except Exception:  # noqa: BLE001 - provider and database details must stay private
            failure = "INDEX_FAILED"
        if failure and failure != "SUPERSEDED":
            await self.fail(source, failure)
        log.info(
            "ingestion_finished",
            request_id=source.request_id,
            document_id=str(source.document_id),
            duration_ms=round((monotonic() - started) * 1000),
            chunks=count,
            failure=failure,
        )

    async def locked(self, db, job):
        doc = await db.get(Document, job.document_id, with_for_update=True)
        if doc:
            current = await db.get(Source, job.id, with_for_update=True)
            if (
                current
                and current.document_id == doc.id
                and current.state == "processing"
                and current.lease == job.lease
            ):
                return doc, current
        return None

    async def fail(self, job, failure):
        async with self.sessions.begin() as db:
            locked = await self.locked(db, job)
            if locked:
                doc, source = locked
                source.state = "failed"
                source.failure = failure
                if doc.status != "indexed":
                    doc.status = "failed"
                    doc.error_message = failure

    async def publish(self, job, chunks, vectors, model) -> bool:
        if not chunks or len(chunks) != len(vectors) or not model:
            raise AppValidationError("Incomplete index.", error_code="INVALID_INDEX")
        # Validate even third-party adapters before touching the active index.
        for index, vector in enumerate(vectors):
            vectors[index] = normalized(vector)
        async with self.sessions.begin() as db:
            locked = await self.locked(db, job)
            if not locked:
                return False
            doc, source = locked
            await db.execute(
                update(Source)
                .where(Source.document_id == doc.id, Source.active)
                .values(document_id=None, available_at=func.now())
            )
            await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
            if doc.status == "indexed":
                doc.version += 1
            now = datetime.now(UTC)
            source.effective_date = source.effective_date or now.date()
            db.add(
                Publication(
                    document_id=doc.id,
                    version=doc.version,
                    indexed_at=now,
                    effective_date=source.effective_date,
                    digest=source.digest,
                )
            )
            doc.name = source.name
            doc.file_type = source.name.rsplit(".", 1)[1].lower()
            doc.file_size_bytes = source.size
            doc.uploaded_by = source.actor_id
            doc.storage_key = source.id.hex
            doc.storage_bucket = source.bucket
            doc.embedding_model = model
            doc.chunk_count = len(chunks)
            doc.status = "indexed"
            doc.error_message = None
            source.active = True
            source.state = "indexed"
            source.lease = None
            records = [
                {
                    "document_id": doc.id,
                    "chunk_index": index,
                    "content": chunk.content,
                    "embedding": vector,
                    "page_number": chunk.page,
                    "section": chunk.section,
                    "chunk_metadata": {
                        "version": doc.version,
                        "start": chunk.start,
                        "end": chunk.end,
                    },
                }
                for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
            ]
            await db.execute(insert(DocumentChunk), records)
        return True
