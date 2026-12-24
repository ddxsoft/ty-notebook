"""Local editor persistence shared by notes, editor and document routes."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Chunk, Document, DocumentType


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


async def current_generation(session: AsyncSession, document_id: int) -> str | None:
    return await session.scalar(
        text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"),
        {"id": document_id},
    )


async def apply_if_current(
    session: AsyncSession,
    document_id: int,
    space_id: int,
    expected_generation: str,
    body: str,
) -> bool:
    """Apply parsed content only when ID, space and generation are all current."""
    if not expected_generation:
        return False
    body = body or ""
    result = await session.execute(
        update(Document)
        .where(
            Document.id == document_id,
            Document.search_space_id == space_id,
            text(
                "EXISTS (SELECT 1 FROM documents_fts_content_map m "
                "WHERE m.document_id=documents.id AND m.generation=:expected)"
            ).bindparams(expected=expected_generation),
        )
        .values(
            content=body[:512],
            updated_at=datetime.now(UTC),
            content_needs_reindexing=False,
            blocknote_document=None,
            embedding=None,
        )
        .execution_options(synchronize_session="fetch")
    )
    if result.rowcount != 1:
        return False
    await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    from app.utils.document_converters import create_document_chunks

    for chunk in await create_document_chunks(body):
        chunk.document_id = document_id
        session.add(chunk)
    await session.flush()
    document = await session.get(Document, document_id)
    if document is None:
        return False
    from app.infrastructure.database.local_search import sync_projection

    await sync_projection(session, document, body)
    return True


async def persist_local_import(
    session: AsyncSession,
    *,
    title: str,
    body: str,
    search_space_id: int,
    metadata: dict,
    content_hash: str,
    unique_identifier_hash: str,
    expected_generation: str | None = None,
) -> Document | None:
    """Create/update a parsed file in Local mode without any model call."""
    from sqlalchemy.exc import IntegrityError

    existing = await session.scalar(
        select(Document).where(
            Document.unique_identifier_hash == unique_identifier_hash
        )
    )
    if existing is not None:
        if existing.content_hash == content_hash:
            return existing
        generation = expected_generation or await current_generation(
            session, existing.id
        )
        if not generation or not await apply_if_current(
            session, existing.id, search_space_id, generation, body
        ):
            return None
        await session.commit()
        return await session.get(Document, existing.id)

    document = Document(
        search_space_id=search_space_id,
        title=title,
        document_type=DocumentType.FILE,
        document_metadata=metadata,
        content="",
        embedding=None,
        content_hash=content_hash,
        unique_identifier_hash=unique_identifier_hash,
        blocknote_document=None,
        content_needs_reindexing=False,
    )
    session.add(document)
    try:
        await session.flush()
    except IntegrityError:
        # Another worker inserted the same source concurrently; only an equal
        # imported body is a deduplicated success, never an unconditional overwrite.
        await session.rollback()
        existing = await session.scalar(
            select(Document).where(
                Document.unique_identifier_hash == unique_identifier_hash
            )
        )
        if existing is not None and existing.content_hash == content_hash:
            return existing
        return None
    await save_local_text(session, document, body)
    await session.commit()
    await session.refresh(document)
    return document
