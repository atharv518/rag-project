"""Small, curated local public corpus. Only the development profile seeds it."""

import asyncio
from uuid import UUID, uuid5

from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.db.models import Document, DocumentChunk
from app.db.session import async_session_maker
from app.services.embeddings import SemanticEmbedder
from app.services.guest import SAMPLES

GUIDE = UUID("04cc860f-e56f-4f77-9852-4eb3da694fb5")
SECTIONS = {
    "workspaces": "Do I need a company account?",
    "sources": "What is a citation?",
    "privacy": "What happens when I sign in?",
}


async def seed(sessions=async_session_maker):
    if settings.APP_ENV not in {"development", "testing"}:
        raise RuntimeError("Only seed the local development or test profile.")
    passages = [title + "\n" + SAMPLES[key] for key, title in SECTIONS.items()]
    vectors = await asyncio.to_thread(SemanticEmbedder.encode, passages)
    async with sessions.begin() as db:
        created = await db.scalar(
            insert(Document)
            .values(
                id=GUIDE,
                visibility="public",
                name="NovaKnowledge guide",
                status="indexed",
                embedding_model=SemanticEmbedder.model,
                chunk_count=len(passages),
            )
            .on_conflict_do_nothing()
            .returning(Document.id)
        )
        if created:
            for index, (key, title) in enumerate(SECTIONS.items()):
                db.add(
                    DocumentChunk(
                        id=uuid5(GUIDE, key),
                        document_id=GUIDE,
                        section=title,
                        chunk_index=index,
                        content=passages[index],
                        embedding=vectors[index],
                        chunk_metadata={"version": 1},
                    )
                )


if __name__ == "__main__":
    asyncio.run(seed())
