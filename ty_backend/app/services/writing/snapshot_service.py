"""不可变章节快照、行级 Diff 与安全回滚。

保留策略(见设计方案 3.1 第 3 表):
- ``manual`` / ``export`` / ``pre_rollback`` 快照永久保留;
- 仅按上限裁剪最旧的 ``autosave`` / ``ai_pre_apply`` 快照,上限取自
  ``config.WRITING_MAX_SNAPSHOTS_PER_CHAPTER``(默认 50,钳制在 10..500)。
"""

from __future__ import annotations

import difflib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import Book, BookChapter, BookChapterSnapshot
from app.services.writing.stats import recalculate_book_stats
from app.services.writing.word_count import compute_content_hash, count_book_words

PROTECTED_SNAPSHOT_TRIGGERS = frozenset({"manual", "export", "pre_rollback"})
PRUNABLE_SNAPSHOT_TRIGGERS = frozenset({"autosave", "ai_pre_apply"})
ALL_SNAPSHOT_TRIGGERS = PROTECTED_SNAPSHOT_TRIGGERS | PRUNABLE_SNAPSHOT_TRIGGERS

PRE_ROLLBACK_LABEL = "回滚前自动保护"


def build_line_diff(old_text: str | None, new_text: str | None) -> dict[str, Any]:
    """Return a structured, line-level diff between two Markdown bodies."""
    old_lines = (old_text or "").splitlines()
    new_lines = (new_text or "").splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)

    lines: list[dict[str, Any]] = []
    added_lines = 0
    removed_lines = 0

    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(old_end - old_start):
                lines.append(
                    {
                        "op": "equal",
                        "old_line": old_start + offset + 1,
                        "new_line": new_start + offset + 1,
                        "text": old_lines[old_start + offset],
                    }
                )
        elif tag == "delete":
            for offset in range(old_end - old_start):
                removed_lines += 1
                lines.append(
                    {
                        "op": "delete",
                        "old_line": old_start + offset + 1,
                        "new_line": None,
                        "text": old_lines[old_start + offset],
                    }
                )
        elif tag == "insert":
            for offset in range(new_end - new_start):
                added_lines += 1
                lines.append(
                    {
                        "op": "insert",
                        "old_line": None,
                        "new_line": new_start + offset + 1,
                        "text": new_lines[new_start + offset],
                    }
                )
        else:  # replace: emit deletions first, then insertions
            for offset in range(old_end - old_start):
                removed_lines += 1
                lines.append(
                    {
                        "op": "delete",
                        "old_line": old_start + offset + 1,
                        "new_line": None,
                        "text": old_lines[old_start + offset],
                    }
                )
            for offset in range(new_end - new_start):
                added_lines += 1
                lines.append(
                    {
                        "op": "insert",
                        "old_line": None,
                        "new_line": new_start + offset + 1,
                        "text": new_lines[new_start + offset],
                    }
                )

    old_word_count = count_book_words(old_text)
    new_word_count = count_book_words(new_text)
    return {
        "lines": lines,
        "added_lines": added_lines,
        "removed_lines": removed_lines,
        "old_word_count": old_word_count,
        "new_word_count": new_word_count,
        "word_delta": new_word_count - old_word_count,
    }


async def create_chapter_snapshot(
    session: AsyncSession,
    chapter: BookChapter,
    *,
    trigger: str,
    label: str | None = None,
    created_by_id: Any = None,
    prune: bool = True,
) -> BookChapterSnapshot:
    """Persist one immutable snapshot of the chapter's current state."""
    if trigger not in ALL_SNAPSHOT_TRIGGERS:
        raise ValueError(f"Unknown snapshot trigger: {trigger!r}")

    content_md = chapter.content_md or ""
    snapshot = BookChapterSnapshot(
        book_id=chapter.book_id,
        chapter_id=chapter.id,
        version=chapter.version or 1,
        trigger=trigger,
        label=label,
        title=chapter.title or "",
        outline_brief=chapter.outline_brief,
        content_md=content_md,
        word_count=count_book_words(content_md),
        created_by_id=created_by_id,
    )
    session.add(snapshot)
    await session.flush()
    if prune:
        await prune_old_snapshots(session, chapter.id)
    return snapshot


async def prune_old_snapshots(
    session: AsyncSession,
    chapter_id: int,
    *,
    max_keep: int | None = None,
) -> list[BookChapterSnapshot]:
    """Delete only the oldest prunable snapshots above the retention limit."""
    limit = (
        config.WRITING_MAX_SNAPSHOTS_PER_CHAPTER
        if max_keep is None
        else max(0, int(max_keep))
    )
    if limit < 0:
        limit = 0

    result = await session.execute(
        select(BookChapterSnapshot)
        .where(
            BookChapterSnapshot.chapter_id == chapter_id,
            BookChapterSnapshot.trigger.in_(sorted(PRUNABLE_SNAPSHOT_TRIGGERS)),
        )
        .order_by(
            BookChapterSnapshot.created_at.desc(),
            BookChapterSnapshot.id.desc(),
        )
    )
    prunable = list(result.scalars().all())
    overflow = prunable[limit:]
    for snapshot in overflow:
        await session.delete(snapshot)
    return overflow


async def restore_chapter_from_snapshot(
    session: AsyncSession,
    book: Book,
    chapter: BookChapter,
    snapshot_id: int,
    *,
    user_id: Any = None,
) -> BookChapter:
    """Restore a chapter from one of its own snapshots, keeping a guard snapshot."""
    result = await session.execute(
        select(BookChapterSnapshot).where(
            BookChapterSnapshot.id == snapshot_id,
            BookChapterSnapshot.chapter_id == chapter.id,
            BookChapterSnapshot.book_id == book.id,
        )
    )
    snapshot = result.scalar_one_or_none()
    if snapshot is None:
        raise LookupError(
            f"Snapshot {snapshot_id} does not belong to chapter {chapter.id}"
        )
    if snapshot.chapter_id != chapter.id or snapshot.book_id != book.id:
        raise LookupError(
            f"Snapshot {snapshot_id} is not reachable from chapter {chapter.id}"
        )

    # Protect the current body before overwriting it, so a rollback is itself undoable.
    await create_chapter_snapshot(
        session,
        chapter,
        trigger="pre_rollback",
        label=PRE_ROLLBACK_LABEL,
        created_by_id=user_id,
        prune=False,
    )

    chapter.title = snapshot.title or chapter.title
    chapter.outline_brief = snapshot.outline_brief
    chapter.content_md = snapshot.content_md or ""
    chapter.word_count = count_book_words(chapter.content_md)
    chapter.content_hash = compute_content_hash(chapter.content_md)
    chapter.version = (chapter.version or 1) + 1
    chapter.updated_at = datetime.now(UTC)

    await session.flush()
    await recalculate_book_stats(session, book)
    await session.commit()
    return chapter


__all__ = [
    "ALL_SNAPSHOT_TRIGGERS",
    "PRE_ROLLBACK_LABEL",
    "PROTECTED_SNAPSHOT_TRIGGERS",
    "PRUNABLE_SNAPSHOT_TRIGGERS",
    "build_line_diff",
    "create_chapter_snapshot",
    "prune_old_snapshots",
    "restore_chapter_from_snapshot",
]
