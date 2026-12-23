"""Aggregated book statistics shared by the book and snapshot services."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter


async def recalculate_book_stats(session: AsyncSession, book: Book) -> Book:
    """Refresh ``total_chapters`` / ``total_word_count`` from the chapter table."""
    result = await session.execute(
        select(
            func.count(BookChapter.id),
            func.coalesce(func.sum(BookChapter.word_count), 0),
        ).where(BookChapter.book_id == book.id)
    )
    row = result.one()
    book.total_chapters = int(row[0] or 0)
    book.total_word_count = int(row[1] or 0)
    book.updated_at = datetime.now(UTC)
    return book


__all__ = ["recalculate_book_stats"]
