"""Atomic persistence of normalized parsed books into Reader Layer tables."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import ReaderBlock, ReaderChapter, ReaderItem
from app.services.reader.models import ParsedBook


async def persist_parsed_book(
    session: AsyncSession,
    item: ReaderItem,
    parsed_book: ParsedBook,
    *,
    commit: bool = True,
) -> ReaderItem:
    """Replace an item's chapter/block tree in one transaction.

    Chapters are inserted first so database IDs exist, parent links are then
    backfilled by stable ``chapter_key`` and blocks are added in reading order.
    """

    if item.id is None:
        raise ValueError("ReaderItem must be flushed before persisting parsed content")

    snapshot = {
        "title": item.title,
        "author": item.author,
        "kind": item.kind,
        "format": item.format,
        "source_lang": item.source_lang,
        "item_metadata": item.item_metadata,
        "total_chapters": item.total_chapters,
        "total_blocks": item.total_blocks,
        "parse_status": item.parse_status,
        "parse_error": item.parse_error,
    }

    try:
        # Blocks first, then chapters. Foreign keys on translations/progress/jobs
        # cascade when chapters are removed.
        await session.execute(
            delete(ReaderBlock).where(ReaderBlock.reader_item_id == item.id)
        )
        await session.execute(
            delete(ReaderChapter).where(ReaderChapter.reader_item_id == item.id)
        )

        chapter_pairs: list[tuple[Any, ReaderChapter]] = []
        chapter_models: list[ReaderChapter] = []
        for order_index, parsed_chapter in enumerate(parsed_book.chapters):
            blocks = list(parsed_chapter.blocks or [])
            chapter = ReaderChapter(
                reader_item_id=item.id,
                parent_id=None,
                chapter_key=str(parsed_chapter.chapter_key)[:128],
                order_index=order_index,
                level=max(1, int(parsed_chapter.level or 1)),
                title=(str(parsed_chapter.title or "").strip() or "Untitled")[:500],
                locator=dict(parsed_chapter.locator)
                if parsed_chapter.locator
                else None,
                block_count=len(blocks),
                char_count=sum(len(block.source_text or "") for block in blocks),
            )
            chapter_pairs.append((parsed_chapter, chapter))
            chapter_models.append(chapter)
        session.add_all(chapter_models)
        await session.flush()

        key_to_id: dict[str, int | None] = {
            str(parsed.chapter_key): chapter.id for parsed, chapter in chapter_pairs
        }
        for parsed_chapter, chapter in chapter_pairs:
            chapter.parent_id = (
                key_to_id.get(str(parsed_chapter.parent_key))
                if parsed_chapter.parent_key is not None
                else None
            )
        if chapter_pairs:
            await session.flush()

        block_models: list[ReaderBlock] = []
        for parsed_chapter, chapter in chapter_pairs:
            for order_index, parsed_block in enumerate(parsed_chapter.blocks or []):
                block_models.append(
                    ReaderBlock(
                        reader_item_id=item.id,
                        chapter_id=chapter.id,
                        order_index=order_index,
                        block_type=str(parsed_block.block_type or "paragraph")[:32],
                        source_text=parsed_block.source_text,
                        content_hash=parsed_block.content_hash,
                        locator=dict(parsed_block.locator)
                        if parsed_block.locator
                        else None,
                        translatable=bool(parsed_block.translatable),
                    )
                )
        if block_models:
            session.add_all(block_models)
            await session.flush()

        item.title = (str(parsed_book.title or "").strip() or item.title or "Untitled")[
            :500
        ]
        item.author = (
            str(parsed_book.author).strip()[:300]
            if parsed_book.author and str(parsed_book.author).strip()
            else None
        )
        item.kind = str(parsed_book.kind or "article")[:16]
        item.format = str(parsed_book.format or "markdown")[:32]
        item.source_lang = str(parsed_book.source_lang or "auto")[:16]
        if parsed_book.metadata:
            item.item_metadata = dict(parsed_book.metadata)
        item.total_chapters = len(chapter_models)
        item.total_blocks = len(block_models)
        item.parse_status = "ready"
        item.parse_error = None
        if commit:
            await session.commit()
        return item
    except Exception:
        await session.rollback()
        for attribute, value in snapshot.items():
            setattr(item, attribute, value)
        raise
