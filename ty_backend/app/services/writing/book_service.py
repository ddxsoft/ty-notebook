"""书目、多级大纲树与章节编辑的核心业务规则(M1-2b)。

关键不变量:
- 所有章节必须属于同一本书,父级层级最大 3 级且不允许成环;
- 章节更新使用 ``version`` 乐观锁,冲突抛 ``VersionConflictError`` 交给路由转 409;
- ``order_index`` 始终是全书连续扁平序号(0..N-1);
- 正文显著变更或距上次快照超过 10 分钟时自动写入 ``autosave`` 快照。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookChapterSnapshot
from app.services.writing.exporter.templates import normalize_export_preset
from app.services.writing.snapshot_service import create_chapter_snapshot
from app.services.writing.stats import recalculate_book_stats
from app.services.writing.templates import (
    BookTemplateSpec,
    get_book_template,
    merge_style_guide,
)
from app.services.writing.word_count import compute_content_hash, count_book_words

MAX_CHAPTER_LEVEL = 3
BOOK_STATUSES = frozenset({"planning", "drafting", "revising", "completed", "archived"})
CHAPTER_STATUSES = frozenset({"idea", "outlined", "drafting", "reviewing", "final"})
NODE_KINDS = frozenset({"frontmatter", "part", "chapter", "section", "appendix"})
KEY_PREFIXES = {
    "frontmatter": "front",
    "part": "part",
    "chapter": "ch",
    "section": "sec",
    "appendix": "app",
}

AUTOSAVE_MIN_CHANGED_WORDS = 200
AUTOSAVE_MIN_SMALL_DELTA = 30
AUTOSAVE_MIN_CHANGED_RATIO = 0.25
AUTOSAVE_STALE_AFTER = timedelta(minutes=10)

_UPDATABLE_FIELDS = frozenset(
    {
        "expected_version",
        "title",
        "outline_brief",
        "status",
        "content_md",
        "target_word_count",
        "beat_sheet",
        "citations_json",
        "summary",
        "summary_is_manual",
        "create_snapshot",
        "snapshot_trigger",
        "snapshot_label",
    }
)


class VersionConflictError(Exception):
    """Raised when ``expected_version`` no longer matches the stored version."""

    def __init__(self, *, current_version: int, current_updated_at: Any = None):
        self.current_version = current_version
        self.current_updated_at = current_updated_at
        super().__init__(
            f"Chapter is at version {current_version}; reload before saving again"
        )


class OutlineValidationError(ValueError):
    """Raised when an outline operation would break tree invariants."""


def _now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _clean_title(value: Any) -> str:
    title = str(value or "").strip()
    if not title:
        raise ValueError("Chapter title must not be empty")
    return title


def _chapter_prefix(node_kind: str) -> str:
    return KEY_PREFIXES.get(node_kind, "ch")


def _next_chapter_key(node_kind: str, existing_keys: set[str]) -> str:
    """Generate ``ch-01`` / ``part-01`` / ``sec-01`` style keys, stable and unique."""
    prefix = _chapter_prefix(node_kind)
    highest = 0
    for key in existing_keys:
        if not key.startswith(f"{prefix}-"):
            continue
        suffix = key[len(prefix) + 1 :].split("-", 1)[0]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{prefix}-{highest + 1:02d}"


def _ensure_unique_key(candidate: str, existing_keys: set[str]) -> str:
    if candidate not in existing_keys:
        return candidate
    index = 2
    while f"{candidate}-{index}" in existing_keys:
        index += 1
    return f"{candidate}-{index}"


async def _load_chapters(session: AsyncSession, book_id: int) -> list[BookChapter]:
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    return list(result.scalars().all())


async def _seed_template_chapters(
    session: AsyncSession,
    book: Book,
    spec: BookTemplateSpec,
) -> list[BookChapter]:
    """Materialize a template's nested outline, preserving parent/level/order."""
    created: list[BookChapter] = []
    counter = [0]

    async def _walk(nodes: tuple[dict[str, Any], ...], parent: BookChapter | None):
        for node in nodes:
            level = int(node.get("level") or ((parent.level + 1) if parent else 1))
            if level > MAX_CHAPTER_LEVEL:
                raise OutlineValidationError(
                    f"Template node {node.get('chapter_key')!r} exceeds level 3"
                )
            chapter = BookChapter(
                book_id=book.id,
                parent_id=parent.id if parent else None,
                chapter_key=str(node["chapter_key"]),
                node_kind=str(node.get("node_kind") or "chapter"),
                order_index=counter[0],
                level=level,
                title=_clean_title(node.get("title")),
                status="idea",
                outline_brief=node.get("outline_brief"),
                beat_sheet=[],
                content_md="",
                summary=None,
                summary_is_manual=False,
                citations_json={},
                word_count=0,
                target_word_count=None,
                content_hash="",
                version=1,
            )
            counter[0] += 1
            session.add(chapter)
            await session.flush()
            created.append(chapter)
            children = node.get("children") or ()
            if children:
                await _walk(tuple(children), chapter)

    await _walk(spec.initial_chapters, None)
    return created


async def create_book_with_optional_template(
    session: AsyncSession,
    *,
    search_space_id: int,
    user_id: UUID | None,
    payload: dict[str, Any],
) -> Book:
    """Create a book, optionally seeding the preset outline in the same transaction."""
    book_type = str(payload.get("book_type") or "nonfiction").strip().lower()
    spec = get_book_template(book_type)

    status = str(payload.get("status") or "planning").strip().lower()
    if status not in BOOK_STATUSES:
        raise ValueError(f"Unknown book status: {status!r}")

    target_word_count = payload.get("target_word_count")
    if target_word_count is None:
        target_word_count = spec.default_target_word_count
    target_word_count = int(target_word_count)
    if target_word_count <= 0:
        raise ValueError("target_word_count must be positive")

    cover_config = dict(payload.get("cover_config") or {})
    if "export_preset" in cover_config and cover_config["export_preset"] is not None:
        cover_config["export_preset"] = normalize_export_preset(
            cover_config["export_preset"], strict=True, book_type=spec.key
        )

    book = Book(
        search_space_id=search_space_id,
        created_by_id=user_id,
        title=_clean_title(payload.get("title")),
        subtitle=payload.get("subtitle"),
        author=payload.get("author"),
        book_type=spec.key,
        language=str(payload.get("language") or "zh-CN"),
        status=status,
        description=payload.get("description"),
        target_audience=payload.get("target_audience"),
        target_word_count=target_word_count,
        style_guide=merge_style_guide(spec.key, payload.get("style_guide")),
        source_scope=dict(payload.get("source_scope") or {}),
        cover_config=cover_config,
        total_chapters=0,
        total_word_count=0,
    )
    session.add(book)
    await session.flush()

    if payload.get("initialize_from_template", True):
        await _seed_template_chapters(session, book, spec)

    await recalculate_book_stats(session, book)
    await session.commit()
    return book


async def create_chapter(
    session: AsyncSession,
    book: Book,
    payload: dict[str, Any],
) -> BookChapter:
    """Append one outline node, generating a unique stable key and flat order."""
    node_kind = str(payload.get("node_kind") or "chapter").strip().lower()
    if node_kind not in NODE_KINDS:
        raise ValueError(f"Unknown node kind: {node_kind!r}")
    title = _clean_title(payload.get("title"))
    status = str(payload.get("status") or "idea").strip().lower()
    if status not in CHAPTER_STATUSES:
        raise ValueError(f"Unknown chapter status: {status!r}")

    existing = await _load_chapters(session, book.id)
    existing_keys = {chapter.chapter_key for chapter in existing}

    parent: BookChapter | None = None
    parent_id = payload.get("parent_id")
    level = 1
    if parent_id is not None:
        parent_id = int(parent_id)
        parent = next(
            (chapter for chapter in existing if chapter.id == parent_id), None
        )
        if parent is None or parent.book_id != book.id:
            raise OutlineValidationError("Parent chapter does not belong to this book")
        if int(parent.level or 1) >= MAX_CHAPTER_LEVEL:
            raise OutlineValidationError("Outline supports at most 3 levels")
        level = int(parent.level or 1) + 1

    requested_key = payload.get("chapter_key")
    if requested_key:
        chapter_key = _ensure_unique_key(str(requested_key), existing_keys)
    else:
        chapter_key = _next_chapter_key(node_kind, existing_keys)

    content_md = payload.get("content_md") or ""
    word_count = count_book_words(content_md)
    content_hash = compute_content_hash(content_md) if content_md else ""

    if parent is None:
        insert_at = len(existing)
    else:
        children_by_parent: dict[int, list[int]] = {}
        for item in existing:
            if item.parent_id is not None:
                children_by_parent.setdefault(item.parent_id, []).append(item.id)
        subtree: set[int] = set()
        stack = [parent.id]
        while stack:
            current_id = stack.pop()
            if current_id in subtree:
                continue
            subtree.add(current_id)
            stack.extend(children_by_parent.get(current_id, []))
        insert_at = (
            max(idx for idx, item in enumerate(existing) if item.id in subtree) + 1
        )

    for idx, item in enumerate(existing):
        item.order_index = idx if idx < insert_at else idx + 1

    chapter = BookChapter(
        book_id=book.id,
        parent_id=parent.id if parent else None,
        chapter_key=chapter_key,
        node_kind=node_kind,
        order_index=insert_at,
        level=level,
        title=title,
        status=status,
        outline_brief=payload.get("outline_brief"),
        beat_sheet=list(payload.get("beat_sheet") or []),
        content_md=content_md,
        summary=payload.get("summary"),
        summary_is_manual=bool(payload.get("summary_is_manual", False)),
        citations_json=dict(payload.get("citations_json") or {}),
        word_count=word_count,
        target_word_count=payload.get("target_word_count"),
        content_hash=content_hash,
        version=1,
    )
    session.add(chapter)
    await session.flush()

    await recalculate_book_stats(session, book)
    await session.commit()
    return chapter


async def _should_autosave(
    session: AsyncSession,
    chapter: BookChapter,
    *,
    before_word_count: int,
    now: datetime,
) -> bool:
    delta = abs(int(chapter.word_count or 0) - before_word_count)
    if delta <= 0:
        return False
    if delta >= AUTOSAVE_MIN_CHANGED_WORDS:
        return True
    ratio = delta / max(before_word_count, 1)
    if delta >= AUTOSAVE_MIN_SMALL_DELTA and ratio >= AUTOSAVE_MIN_CHANGED_RATIO:
        return True

    result = await session.execute(
        select(BookChapterSnapshot.created_at)
        .where(BookChapterSnapshot.chapter_id == chapter.id)
        .order_by(BookChapterSnapshot.created_at.desc())
        .limit(1)
    )
    last_created = result.scalars().first()
    if last_created is None:
        return True
    return (now - _as_utc(last_created)) >= AUTOSAVE_STALE_AFTER


async def update_chapter(
    session: AsyncSession,
    book: Book,
    chapter: BookChapter,
    payload: dict[str, Any],
    *,
    user_id: UUID | None = None,
) -> BookChapter:
    """Apply one chapter edit behind an optimistic conditional UPDATE."""
    unknown = set(payload) - _UPDATABLE_FIELDS
    if unknown:
        raise ValueError(f"Unsupported chapter fields: {sorted(unknown)}")

    status = payload.get("status")
    if status is not None:
        status = str(status).strip().lower()
        if status not in CHAPTER_STATUSES:
            raise ValueError(f"Unknown chapter status: {status!r}")

    chapter_id = int(chapter.id)
    current_version = int(chapter.version or 1)
    expected_version = payload.get("expected_version")
    if expected_version is not None and int(expected_version) != current_version:
        raise VersionConflictError(
            current_version=current_version,
            current_updated_at=chapter.updated_at,
        )

    now = _now()
    before_word_count = int(chapter.word_count or 0)
    before_hash = chapter.content_hash or compute_content_hash(chapter.content_md or "")

    new_title = _clean_title(payload.get("title")) if "title" in payload else None
    target_word_count: int | None = None
    if "target_word_count" in payload:
        target = payload.get("target_word_count")
        target_word_count = int(target) if target is not None else None

    new_content: str | None = None
    new_hash: str | None = None
    content_changed = False
    if "content_md" in payload:
        new_content = payload.get("content_md") or ""
        new_hash = compute_content_hash(new_content)
        content_changed = new_hash != before_hash

    # HITL iron rule: snapshot the ORIGINAL body/version before AI overwrites it.
    ai_snapshot_created = False
    if payload.get("snapshot_trigger") == "ai_pre_apply" and content_changed:
        snapshot_label = (
            str(payload.get("snapshot_label") or "").strip() or "AI 改写前保护"
        )
        await create_chapter_snapshot(
            session,
            chapter,
            trigger="ai_pre_apply",
            label=snapshot_label,
            created_by_id=user_id,
        )
        ai_snapshot_created = True

    values: dict[str, Any] = {
        "version": current_version + 1,
        "updated_at": now,
    }
    if "title" in payload:
        values["title"] = new_title
    if "outline_brief" in payload:
        values["outline_brief"] = payload.get("outline_brief")
    if status is not None:
        values["status"] = status
    if "beat_sheet" in payload:
        values["beat_sheet"] = list(payload.get("beat_sheet") or [])
    if "citations_json" in payload:
        values["citations_json"] = dict(payload.get("citations_json") or {})
    if "summary" in payload:
        values["summary"] = payload.get("summary")
    if "summary_is_manual" in payload:
        values["summary_is_manual"] = bool(payload.get("summary_is_manual"))
    if "target_word_count" in payload:
        values["target_word_count"] = target_word_count
    if "content_md" in payload:
        values["content_md"] = new_content or ""
        values["content_hash"] = new_hash or ""
        values["word_count"] = count_book_words(new_content or "")

    result = await session.execute(
        update(BookChapter)
        .where(
            BookChapter.id == chapter_id,
            BookChapter.version == current_version,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await session.rollback()
        current = await session.get(BookChapter, chapter_id)
        raise VersionConflictError(
            current_version=(
                int(current.version or 1)
                if current is not None
                else current_version + 1
            ),
            current_updated_at=current.updated_at if current is not None else None,
        )
    await session.refresh(chapter)

    if (
        content_changed
        and not ai_snapshot_created
        and bool(payload.get("create_snapshot", True))
        and await _should_autosave(
            session,
            chapter,
            before_word_count=before_word_count,
            now=now,
        )
    ):
        await create_chapter_snapshot(
            session,
            chapter,
            trigger="autosave",
            label="自动归档",
            created_by_id=user_id,
        )

    await recalculate_book_stats(session, book)
    await session.commit()
    return chapter


async def reorder_chapters(
    session: AsyncSession,
    book: Book,
    items: list[dict[str, Any]],
) -> list[BookChapter]:
    """Atomically apply a full outline reorder after validating the whole tree."""
    existing = await _load_chapters(session, book.id)
    by_id = {chapter.id: chapter for chapter in existing}
    if not items:
        raise OutlineValidationError("Reorder payload must not be empty")

    ids: list[int] = []
    for item in items:
        try:
            ids.append(int(item["id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise OutlineValidationError(
                "Every reorder item needs an integer id"
            ) from exc

    if len(set(ids)) != len(ids):
        raise OutlineValidationError("Reorder payload contains duplicate chapter ids")
    if set(ids) != set(by_id):
        raise OutlineValidationError(
            "Reorder payload must cover exactly the book's chapters"
        )

    parent_of: dict[int, int | None] = {}
    for item in items:
        chapter_id = int(item["id"])
        raw_parent = item.get("parent_id")
        parent_of[chapter_id] = int(raw_parent) if raw_parent is not None else None

    for chapter_id, parent_id in parent_of.items():
        if parent_id is None:
            continue
        if parent_id == chapter_id:
            raise OutlineValidationError("A chapter cannot be its own parent")
        if parent_id not in by_id:
            raise OutlineValidationError("Parent chapter does not belong to this book")

    def _resolve_level(chapter_id: int, seen: frozenset[int]) -> int:
        parent_id = parent_of[chapter_id]
        if parent_id is None:
            return 1
        if parent_id in seen:
            raise OutlineValidationError("Outline hierarchy contains a cycle")
        return 1 + _resolve_level(parent_id, seen | {chapter_id})

    levels: dict[int, int] = {}
    for chapter_id in ids:
        level = _resolve_level(chapter_id, frozenset())
        if level > MAX_CHAPTER_LEVEL:
            raise OutlineValidationError("Outline supports at most 3 levels")
        levels[chapter_id] = level

    now = _now()
    for position, chapter_id in enumerate(ids):
        chapter = by_id[chapter_id]
        chapter.parent_id = parent_of[chapter_id]
        chapter.level = levels[chapter_id]
        chapter.order_index = position
        chapter.updated_at = now

    await session.flush()
    await session.commit()
    return [by_id[chapter_id] for chapter_id in ids]


async def delete_chapter(
    session: AsyncSession,
    book: Book,
    chapter: BookChapter,
) -> list[BookChapter]:
    """Delete a chapter subtree, resequence siblings and refresh book totals."""
    existing = await _load_chapters(session, book.id)
    by_id = {item.id: item for item in existing}
    if chapter.id not in by_id:
        raise LookupError(f"Chapter {chapter.id} does not belong to this book")

    children: dict[int, list[int]] = {}
    for item in existing:
        if item.parent_id is not None:
            children.setdefault(item.parent_id, []).append(item.id)

    doomed: set[int] = set()
    stack = [chapter.id]
    while stack:
        current = stack.pop()
        if current in doomed:
            continue
        doomed.add(current)
        stack.extend(children.get(current, []))

    deleted: list[BookChapter] = []
    for item in sorted(
        (by_id[chapter_id] for chapter_id in doomed),
        key=lambda node: (node.level or 1, node.order_index or 0),
        reverse=True,
    ):
        await session.delete(item)
        deleted.append(item)

    remaining = sorted(
        (item for item in existing if item.id not in doomed),
        key=lambda node: (node.order_index or 0, node.id),
    )
    for position, item in enumerate(remaining):
        item.order_index = position

    await session.flush()
    await recalculate_book_stats(session, book)
    await session.commit()
    return deleted


__all__ = [
    "BOOK_STATUSES",
    "CHAPTER_STATUSES",
    "MAX_CHAPTER_LEVEL",
    "NODE_KINDS",
    "OutlineValidationError",
    "VersionConflictError",
    "create_book_with_optional_template",
    "create_chapter",
    "delete_chapter",
    "recalculate_book_stats",
    "reorder_chapters",
    "update_chapter",
]
