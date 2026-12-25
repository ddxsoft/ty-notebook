"""Chapter source library service for the v0.4.0 book writing studio (M3-1a).

Sources are durable research material: reader excerpts, notes, ZenKB chunks and
manual snippets bound either to one chapter or to the whole book. Every source
gets a stable ``citation_key`` so the editor can insert ``[citation:key]``
handles that stay verifiable across sessions.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import BookChapter, BookChapterSource

SOURCE_TYPES = frozenset(
    {
        "local_document",
        "local_note",
        "zenkb_chunk",
        "reader_block",
        "reader_annotation",
        "chat_synthesis",
        "manual_snippet",
    }
)
USAGE_ROLES = frozenset({"evidence", "quote", "background", "counterpoint"})

_REFERENCE_TYPES = frozenset({"local_document", "local_note"})


class SourceValidationError(ValueError):
    """Raised when a source payload breaks book/chapter/type invariants."""


class SourceNotFoundError(LookupError):
    """Raised when a source is not reachable from the supplied book."""


def _clean_text(value: Any, *, field: str, max_length: int | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        raise SourceValidationError(f"{field} must not be empty")
    if max_length is not None and len(text) > max_length:
        raise SourceValidationError(f"{field} must be at most {max_length} characters")
    return text


def _clean_optional_text(value: Any, *, field: str, max_length: int | None = None):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if max_length is not None and len(text) > max_length:
        raise SourceValidationError(f"{field} must be at most {max_length} characters")
    return text


def _clean_source_type(value: Any) -> str:
    source_type = str(value or "").strip().lower()
    if source_type not in SOURCE_TYPES:
        raise SourceValidationError(f"Unknown source type: {value!r}")
    return source_type


def _clean_usage_role(value: Any) -> str:
    usage_role = str(value or "evidence").strip().lower()
    if usage_role not in USAGE_ROLES:
        raise SourceValidationError(f"Unknown source usage role: {value!r}")
    return usage_role


def _source_citation_key(*, source_type: str, source_ref_id: str | None) -> str | None:
    """Prefer a caller-stable reference for document/note/reader sources."""
    if source_ref_id and source_type in _REFERENCE_TYPES:
        return source_ref_id
    if source_ref_id and source_type == "reader_annotation":
        cleaned = source_ref_id.strip()
        if cleaned.startswith("ra-"):
            return cleaned
        return f"ra-{cleaned}"
    if source_ref_id and source_type == "reader_block":
        cleaned = source_ref_id.strip()
        if cleaned.startswith("rd-"):
            return cleaned
        return f"rd-{cleaned}"
    return None


async def _load_chapter(
    session: AsyncSession, book_id: int, chapter_id: int
) -> BookChapter:
    result = await session.execute(
        select(BookChapter).where(
            BookChapter.id == chapter_id,
            BookChapter.book_id == book_id,
        )
    )
    chapter = result.scalar_one_or_none()
    if chapter is None:
        raise SourceValidationError(
            f"Chapter {chapter_id} does not belong to book {book_id}"
        )
    return chapter


async def _find_duplicate(
    session: AsyncSession,
    book_id: int,
    *,
    chapter_id: int | None,
    source_type: str,
    source_ref_id: str | None,
) -> BookChapterSource | None:
    if not source_ref_id:
        return None
    filters = [
        BookChapterSource.book_id == book_id,
        BookChapterSource.source_type == source_type,
        BookChapterSource.source_ref_id == source_ref_id,
    ]
    if chapter_id is None:
        filters.append(BookChapterSource.chapter_id.is_(None))
    else:
        filters.append(BookChapterSource.chapter_id == chapter_id)
    result = await session.execute(select(BookChapterSource).where(*filters))
    return result.scalar_one_or_none()


def _matches_query(source: BookChapterSource, needle: str) -> bool:
    haystacks = (
        source.title or "",
        source.excerpt or "",
        source.author_note or "",
        source.citation_key or "",
    )
    return any(needle in text.casefold() for text in haystacks)


async def list_sources(
    session: AsyncSession,
    book_id: int,
    *,
    chapter_id: int | None = None,
    include_book_wide: bool = True,
    usage_role: str | None = None,
    query: str | None = None,
) -> list[BookChapterSource]:
    """List a book's sources, chapter-bound material first.

    With ``chapter_id`` set, ``include_book_wide`` decides whether book-wide
    material joins the result. Ordering is deterministic: chapter-scoped rows
    (by ``order_index`` of their chapter, then id) precede book-wide rows.
    """
    filters = [BookChapterSource.book_id == book_id]
    if chapter_id is not None:
        if include_book_wide:
            filters.append(
                (BookChapterSource.chapter_id == int(chapter_id))
                | (BookChapterSource.chapter_id.is_(None))
            )
        else:
            filters.append(BookChapterSource.chapter_id == int(chapter_id))

    normalized_role = None
    if usage_role is not None:
        normalized_role = _clean_usage_role(usage_role)

    result = await session.execute(
        select(BookChapterSource).where(*filters).order_by(BookChapterSource.id.asc())
    )
    sources = list(result.scalars().all())
    if normalized_role is not None:
        sources = [source for source in sources if source.usage_role == normalized_role]

    needle = (query or "").strip().casefold()
    if needle:
        sources = [source for source in sources if _matches_query(source, needle)]

    chapter_orders: dict[int, int] = {}
    chapter_ids = {
        int(source.chapter_id) for source in sources if source.chapter_id is not None
    }
    if chapter_ids:
        chapter_result = await session.execute(
            select(BookChapter.id, BookChapter.order_index).where(
                BookChapter.book_id == book_id,
                BookChapter.id.in_(sorted(chapter_ids)),
            )
        )
        chapter_orders = {int(row[0]): int(row[1] or 0) for row in chapter_result.all()}

    return sorted(
        sources,
        key=lambda source: (
            1 if source.chapter_id is None else 0,
            chapter_orders.get(int(source.chapter_id), 0)
            if source.chapter_id is not None
            else 0,
            int(source.id or 0),
        ),
    )


async def create_source(
    session: AsyncSession,
    book_id: int,
    payload: dict[str, Any],
) -> BookChapterSource:
    """Create (or idempotently return) one source bound to the book."""
    source_type = _clean_source_type(payload.get("source_type"))
    usage_role = _clean_usage_role(payload.get("usage_role", "evidence"))
    title = _clean_text(payload.get("title"), field="title", max_length=500)
    excerpt = str(payload.get("excerpt") or "")
    author_note = _clean_optional_text(payload.get("author_note"), field="author_note")
    locator = payload.get("locator")
    if locator is not None and not isinstance(locator, dict):
        raise SourceValidationError("locator must be an object")

    chapter_id = payload.get("chapter_id")
    if chapter_id is not None:
        chapter_id = int(chapter_id)
        await _load_chapter(session, book_id, chapter_id)

    source_ref_id = _clean_optional_text(
        payload.get("source_ref_id"), field="source_ref_id", max_length=255
    )

    duplicate = await _find_duplicate(
        session,
        book_id,
        chapter_id=chapter_id,
        source_type=source_type,
        source_ref_id=source_ref_id,
    )
    if duplicate is not None:
        return duplicate

    citation_key = _clean_optional_text(
        payload.get("citation_key"), field="citation_key", max_length=64
    ) or _source_citation_key(source_type=source_type, source_ref_id=source_ref_id)

    source = BookChapterSource(
        book_id=book_id,
        chapter_id=chapter_id,
        source_type=source_type,
        source_ref_id=source_ref_id,
        citation_key=citation_key,
        title=title,
        excerpt=excerpt,
        locator=locator,
        usage_role=usage_role,
        author_note=author_note,
    )
    session.add(source)
    await session.flush()
    if not source.citation_key:
        source.citation_key = f"src-{source.id}"
    await session.commit()
    return source


async def update_source(
    session: AsyncSession,
    book_id: int,
    source_id: int,
    payload: dict[str, Any],
) -> BookChapterSource:
    """Update mutable metadata (title, excerpt, usage_role, author_note, chapter_id, locator)."""
    result = await session.execute(
        select(BookChapterSource).where(
            BookChapterSource.id == int(source_id),
            BookChapterSource.book_id == int(book_id),
        )
    )
    source = result.scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError(
            f"Source {source_id} does not belong to book {book_id}"
        )

    if "title" in payload and payload["title"] is not None:
        source.title = _clean_text(payload["title"], field="title", max_length=500)
    if "excerpt" in payload and payload["excerpt"] is not None:
        source.excerpt = str(payload["excerpt"])
    if "usage_role" in payload and payload["usage_role"] is not None:
        source.usage_role = _clean_usage_role(payload["usage_role"])
    if "author_note" in payload:
        source.author_note = _clean_optional_text(
            payload["author_note"], field="author_note"
        )
    if "chapter_id" in payload:
        ch_id = payload["chapter_id"]
        if ch_id is not None:
            ch_id = int(ch_id)
            await _load_chapter(session, book_id, ch_id)
        source.chapter_id = ch_id
    if "locator" in payload:
        loc = payload["locator"]
        if loc is not None and not isinstance(loc, dict):
            raise SourceValidationError("locator must be an object")
        source.locator = loc

    await session.commit()
    await session.refresh(source)
    return source


async def delete_source(
    session: AsyncSession,
    book_id: int,
    source_id: int,
) -> BookChapterSource:
    """Delete one source only when it belongs to ``book_id``."""
    result = await session.execute(
        select(BookChapterSource).where(
            BookChapterSource.id == source_id,
            BookChapterSource.book_id == book_id,
        )
    )
    source = result.scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError(
            f"Source {source_id} does not belong to book {book_id}"
        )
    await session.delete(source)
    await session.commit()
    return source


__all__ = [
    "SOURCE_TYPES",
    "USAGE_ROLES",
    "SourceNotFoundError",
    "SourceValidationError",
    "create_source",
    "delete_source",
    "list_sources",
]
