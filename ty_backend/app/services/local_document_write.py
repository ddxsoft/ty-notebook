"""Local editor persistence shared by notes, editor and document routes."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Chunk, Document


def mark_local_content(document: Document, source: str) -> None:
    """Record whether BlockNote content came from the editor or was generated."""
    metadata = dict(document.document_metadata or {})
    metadata["_local_content_source"] = source
    document.document_metadata = metadata


async def save_local_text(session: AsyncSession, document: Document, body: str) -> None:
    """Replace chunks only on real changes and sync the projection before commit."""
    from app.infrastructure.database.local_search import sync_projection
    from app.utils.document_converters import create_document_chunks

    body = body or ""
    if document.id is None:
        await session.flush()
    if "chunks" in document.__dict__:
        existing = list(document.chunks)
    elif document.id is not None:
        existing = list(
            (
                await session.scalars(
                    select(Chunk)
                    .where(Chunk.document_id == document.id)
                    .order_by(Chunk.id)
                )
            ).all()
        )
    else:
        existing = []
    existing.sort(key=lambda chunk: (chunk.id is None, chunk.id or 0))
    unchanged = "".join(chunk.content or "" for chunk in existing) == body
    if not unchanged:
        await session.execute(delete(Chunk).where(Chunk.document_id == document.id))
        for chunk in await create_document_chunks(body):
            chunk.document_id = document.id
            session.add(chunk)
    document.content = body[:512]
    document.updated_at = datetime.now(UTC)
    document.content_needs_reindexing = False
    await session.flush()
    await sync_projection(session, document, body)
