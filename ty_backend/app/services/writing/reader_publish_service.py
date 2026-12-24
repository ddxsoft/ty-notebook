"""Publish a compiled book draft into the Reader Layer (v0.4.0 M4-3).

The first publish creates ``ReaderItem(source_type="book_draft")``; every later
publish reuses :func:`sync_reader_item_revision`, so unchanged paragraphs keep
their bilingual translations (including manual edits) and reading bookmarks by
``content_hash`` instead of being deleted and regenerated.
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import Book, ReaderItem
from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import (
    ParsedBlock,
    ParsedBook,
    ParsedChapter,
    detect_source_lang,
)
from app.services.reader.persistence import persist_parsed_book
from app.services.reader.sync_service import sync_reader_item_revision
from app.services.writing.exporter.models import CompiledBook, ExportOptions
from app.services.writing.exporter.preprocessor import compile_book

BOOK_DRAFT_SOURCE = "book_draft"


class ReaderDisabledError(RuntimeError):
    """Raised when ``READER_ENABLED=FALSE`` blocks the publish."""


def _chapter_blocks(markdown: str) -> list[ParsedBlock]:
    parsed = parse_markdown(markdown)
    blocks: list[ParsedBlock] = []
    for chapter in parsed.chapters:
        blocks.extend(chapter.blocks)
    return blocks


def build_parsed_book(compiled: CompiledBook) -> ParsedBook:
    """Map every compiled chapter onto one Reader chapter with parsed blocks."""
    chapters: list[ParsedChapter] = []
    for chapter in compiled.chapters:
        chapters.append(
            ParsedChapter(
                chapter_key=chapter.chapter_key,
                title=chapter.display_title,
                level=chapter.level,
                parent_key=chapter.parent_key,
                blocks=_chapter_blocks(chapter.content_md),
            )
        )
    full_text = "\n".join(chapter.content_md for chapter in compiled.chapters)
    return ParsedBook(
        title=compiled.title,
        kind="book",
        format="markdown",
        source_lang=detect_source_lang(full_text),
        author=compiled.author,
        metadata={
            "book_id": compiled.book_id,
            "book_type": compiled.book_type,
            "language": compiled.language,
            "total_word_count": compiled.total_word_count,
        },
        chapters=chapters,
    )


def book_revision_id(parsed: ParsedBook) -> str:
    """Stable SHA-256 over the full book content (used for staleness checks)."""
    hasher = hashlib.sha256()
    hasher.update(str(parsed.title).encode("utf-8"))
    for chapter in parsed.chapters:
        hasher.update(str(chapter.chapter_key).encode("utf-8"))
        hasher.update(str(chapter.title).encode("utf-8"))
        for block in chapter.blocks:
            hasher.update(block.content_hash.encode("utf-8"))
    return hasher.hexdigest()


async def _find_linked_item(session: AsyncSession, book: Book) -> ReaderItem | None:
    if book.linked_reader_item_id is not None:
        item = await session.get(ReaderItem, int(book.linked_reader_item_id))
        if (
            item is not None
            and int(item.search_space_id) == int(book.search_space_id)
            and item.source_type == BOOK_DRAFT_SOURCE
        ):
            return item
    result = await session.execute(
        select(ReaderItem).where(
            ReaderItem.search_space_id == int(book.search_space_id),
            ReaderItem.source_type == BOOK_DRAFT_SOURCE,
            ReaderItem.source_id == str(book.id),
        )
    )
    return result.scalar_one_or_none()


async def publish_book_to_reader(
    session: AsyncSession,
    book: Book,
    *,
    options: ExportOptions | None = None,
) -> dict[str, Any]:
    """Create or losslessly sync the Reader copy of ``book``."""
    if not config.READER_ENABLED:
        raise ReaderDisabledError("Reader is disabled")

    compiled = await compile_book(
        session,
        book,
        options or ExportOptions(citation_mode="inline"),
    )
    parsed = build_parsed_book(compiled)
    revision_id = book_revision_id(parsed)

    item = await _find_linked_item(session, book)
    if item is not None:
        if (
            item.parse_status == "ready"
            and item.source_revision_id == revision_id
            and int(item.search_space_id) == int(book.search_space_id)
        ):
            if book.linked_reader_item_id != item.id:
                book.linked_reader_item_id = item.id
                await session.commit()
            return {
                "reader_item_id": int(item.id),
                "created": False,
                "total_chapters": int(item.total_chapters),
                "total_blocks": int(item.total_blocks),
                "inherited_translations": 0,
            }
        result = await sync_reader_item_revision(session, item, parsed, revision_id)
        book.linked_reader_item_id = item.id
        await session.commit()
        return {
            "reader_item_id": int(item.id),
            "created": False,
            "total_chapters": int(result.get("total_chapters", item.total_chapters)),
            "total_blocks": int(result.get("total_blocks", item.total_blocks)),
            "inherited_translations": int(result.get("inherited_translations", 0)),
        }

    item = ReaderItem(
        search_space_id=int(book.search_space_id),
        source_type=BOOK_DRAFT_SOURCE,
        source_id=str(book.id),
        title=compiled.title,
        author=compiled.author,
        kind="book",
        format="markdown",
        source_lang=parsed.source_lang,
        parse_status="pending",
        total_chapters=0,
        total_blocks=0,
        item_metadata=dict(parsed.metadata),
    )
    session.add(item)
    await session.flush()
    await persist_parsed_book(session, item, parsed, commit=False)
    item.source_revision_id = revision_id
    book.linked_reader_item_id = item.id
    await session.commit()
    return {
        "reader_item_id": int(item.id),
        "created": True,
        "total_chapters": int(item.total_chapters),
        "total_blocks": int(item.total_blocks),
        "inherited_translations": 0,
    }


__all__ = [
    "BOOK_DRAFT_SOURCE",
    "ReaderDisabledError",
    "book_revision_id",
    "build_parsed_book",
    "publish_book_to_reader",
]
