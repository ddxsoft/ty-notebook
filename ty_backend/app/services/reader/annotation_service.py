"""Reader highlight & annotation service (v0.7.0 M1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db import (
    BlockTranslation,
    Permission,
    ReaderAnnotation,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    SearchSpaceMembership,
    User,
)

ANNOTATION_COLORS: tuple[str, ...] = ("amber", "emerald", "sky", "rose", "violet")
ANNOTATION_KINDS: tuple[str, ...] = (
    "note",
    "evidence",
    "claim",
    "counterpoint",
    "question",
    "lore",
    "foreshadow",
    "quote",
)
ANNOTATION_SIDES: tuple[str, ...] = ("source", "translation")

_COLOR_SET = frozenset(ANNOTATION_COLORS)
_KIND_SET = frozenset(ANNOTATION_KINDS)
_SIDE_SET = frozenset(ANNOTATION_SIDES)

MAX_QUOTE_LEN = 4000
MAX_NOTE_LEN = 8000
MAX_TAGS = 12
MAX_TAG_LEN = 48


class AnnotationValidationError(ValueError):
    """Raised when an annotation payload violates field constraints."""


class AnnotationNotFoundError(LookupError):
    """Raised when an annotation or target block cannot be found."""


class AnnotationPermissionError(PermissionError):
    """Raised when a user cannot mutate another user's annotation."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_tags(raw_tags: Any) -> list[str]:
    if raw_tags is None:
        return []
    if not isinstance(raw_tags, list):
        raise AnnotationValidationError("tags must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        text = str(item or "").strip()
        if not text:
            continue
        if len(text) > MAX_TAG_LEN:
            raise AnnotationValidationError(
                f"Tag must be at most {MAX_TAG_LEN} characters"
            )
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
        if len(result) > MAX_TAGS:
            raise AnnotationValidationError(f"At most {MAX_TAGS} tags are allowed")
    return result


def _clean_color(value: Any) -> str:
    color = str(value or "amber").strip().lower()
    if color not in _COLOR_SET:
        raise AnnotationValidationError(f"Unsupported highlight color: {value!r}")
    return color


def _clean_kind(value: Any) -> str:
    kind = str(value or "note").strip().lower()
    if kind not in _KIND_SET:
        raise AnnotationValidationError(f"Unsupported annotation kind: {value!r}")
    return kind


def _clean_side(value: Any) -> str:
    side = str(value or "source").strip().lower()
    if side not in _SIDE_SET:
        raise AnnotationValidationError(f"Unsupported target_side: {value!r}")
    return side


def _clean_offsets(
    start_offset: int | None, end_offset: int | None
) -> tuple[int | None, int | None]:
    if start_offset is None and end_offset is None:
        return None, None
    if start_offset is None or end_offset is None:
        raise AnnotationValidationError(
            "start_offset and end_offset must both be set or both be null"
        )
    start = int(start_offset)
    end = int(end_offset)
    if start < 0 or end <= start:
        raise AnnotationValidationError(
            "Offsets must satisfy 0 <= start_offset < end_offset"
        )
    return start, end


def _clean_quote(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise AnnotationValidationError("quote_text must not be empty")
    if len(text) > MAX_QUOTE_LEN:
        raise AnnotationValidationError(
            f"quote_text must be at most {MAX_QUOTE_LEN} characters"
        )
    return text


def _clean_note(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_NOTE_LEN:
        raise AnnotationValidationError(
            f"note_text must be at most {MAX_NOTE_LEN} characters"
        )
    return text


def _clean_optional_short(value: Any, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > max_len:
        raise AnnotationValidationError(f"{field} must be at most {max_len} characters")
    return text


async def can_manage_annotation(
    session: AsyncSession,
    user: User,
    annotation: ReaderAnnotation,
) -> bool:
    """Only the creator, superuser, space owner, or space manager may mutate/delete."""
    if getattr(user, "is_superuser", False):
        return True
    if annotation.created_by_id is not None and str(annotation.created_by_id) == str(
        user.id
    ):
        return True
    result = await session.execute(
        select(SearchSpaceMembership)
        .options(selectinload(SearchSpaceMembership.role))
        .where(
            SearchSpaceMembership.search_space_id == annotation.search_space_id,
            SearchSpaceMembership.user_id == user.id,
        )
    )
    membership = result.scalar_one_or_none()
    if membership is None:
        return False
    if membership.is_owner:
        return True
    if membership.role is not None:
        perms = set(membership.role.permissions or [])
        if Permission.SETTINGS_UPDATE.value in perms or "*" in perms:
            return True
    return False


async def create_annotation(
    session: AsyncSession,
    *,
    item: ReaderItem,
    user_id: UUID | None,
    block_id: int,
    target_side: str = "source",
    target_lang: str | None = None,
    translation_style: str | None = None,
    quote_text: str,
    start_offset: int | None = None,
    end_offset: int | None = None,
    color: str = "amber",
    kind: str = "note",
    note_text: str = "",
    tags: list[str] | None = None,
) -> ReaderAnnotation:
    block = await session.get(ReaderBlock, int(block_id))
    if block is None or int(block.reader_item_id) != int(item.id):
        raise AnnotationValidationError(
            f"Block {block_id} does not belong to reader item {item.id}"
        )

    side = _clean_side(target_side)
    cleaned_lang = (
        _clean_optional_short(target_lang, field="target_lang", max_len=16)
        if side == "translation"
        else None
    )
    cleaned_style = (
        _clean_optional_short(
            translation_style, field="translation_style", max_len=32
        )
        if side == "translation"
        else None
    )
    start, end = _clean_offsets(start_offset, end_offset)
    now = _utcnow()
    annotation = ReaderAnnotation(
        search_space_id=int(item.search_space_id),
        reader_item_id=int(item.id),
        chapter_id=int(block.chapter_id),
        block_id=int(block.id),
        created_by_id=user_id,
        target_side=side,
        target_lang=cleaned_lang,
        translation_style=cleaned_style,
        quote_text=_clean_quote(quote_text),
        content_hash=str(block.content_hash),
        start_offset=start,
        end_offset=end,
        color=_clean_color(color),
        kind=_clean_kind(kind),
        note_text=_clean_note(note_text),
        tags=normalize_tags(tags),
        is_orphaned=False,
        created_at=now,
        updated_at=now,
    )
    session.add(annotation)
    await session.commit()
    await session.refresh(annotation)
    return annotation


def _matches_filters(
    annotation: ReaderAnnotation,
    *,
    kind: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    include_orphaned: bool = True,
) -> bool:
    if not include_orphaned and annotation.is_orphaned:
        return False
    if kind:
        if annotation.kind != kind.strip().lower():
            return False
    if tag:
        needle_tag = tag.strip().casefold()
        if not any(
            str(t).strip().casefold() == needle_tag for t in (annotation.tags or [])
        ):
            return False
    if q:
        needle = q.strip().casefold()
        haystacks = [
            annotation.quote_text or "",
            annotation.note_text or "",
            " ".join(str(t) for t in (annotation.tags or [])),
        ]
        if not any(needle in h.casefold() for h in haystacks):
            return False
    return True


async def hydrate_annotation_dicts(
    session: AsyncSession, annotations: list[ReaderAnnotation]
) -> list[dict[str, Any]]:
    if not annotations:
        return []
    item_ids = sorted({int(a.reader_item_id) for a in annotations})
    chapter_ids = sorted(
        {int(a.chapter_id) for a in annotations if a.chapter_id is not None}
    )
    block_ids = sorted({int(a.block_id) for a in annotations if a.block_id is not None})

    items_map: dict[int, ReaderItem] = {}
    if item_ids:
        res = await session.execute(
            select(ReaderItem).where(ReaderItem.id.in_(item_ids))
        )
        items_map = {int(row.id): row for row in res.scalars().all()}

    chapters_map: dict[int, ReaderChapter] = {}
    if chapter_ids:
        res = await session.execute(
            select(ReaderChapter).where(ReaderChapter.id.in_(chapter_ids))
        )
        chapters_map = {int(row.id): row for row in res.scalars().all()}

    blocks_map: dict[int, ReaderBlock] = {}
    if block_ids:
        res = await session.execute(
            select(ReaderBlock).where(ReaderBlock.id.in_(block_ids))
        )
        blocks_map = {int(row.id): row for row in res.scalars().all()}

    output: list[dict[str, Any]] = []
    for ann in annotations:
        item = items_map.get(int(ann.reader_item_id))
        chapter = (
            chapters_map.get(int(ann.chapter_id))
            if ann.chapter_id is not None
            else None
        )
        block = blocks_map.get(int(ann.block_id)) if ann.block_id is not None else None
        locator: dict[str, Any] = {
            "reader_item_id": int(ann.reader_item_id),
            "chapter_id": ann.chapter_id,
            "chapter_title": chapter.title if chapter is not None else None,
            "block_id": ann.block_id,
            "annotation_id": int(ann.id),
        }
        if block is not None and isinstance(block.locator, dict):
            locator.update(block.locator)
        output.append(
            {
                "id": int(ann.id),
                "search_space_id": int(ann.search_space_id),
                "reader_item_id": int(ann.reader_item_id),
                "chapter_id": ann.chapter_id,
                "block_id": ann.block_id,
                "created_by_id": str(ann.created_by_id)
                if ann.created_by_id is not None
                else None,
                "target_side": ann.target_side,
                "target_lang": ann.target_lang,
                "translation_style": ann.translation_style,
                "quote_text": ann.quote_text,
                "content_hash": ann.content_hash,
                "start_offset": ann.start_offset,
                "end_offset": ann.end_offset,
                "color": ann.color,
                "kind": ann.kind,
                "note_text": ann.note_text,
                "tags": list(ann.tags or []),
                "is_orphaned": bool(ann.is_orphaned),
                "created_at": ann.created_at,
                "updated_at": ann.updated_at,
                "item_title": item.title if item is not None else None,
                "item_source_type": item.source_type if item is not None else None,
                "chapter_title": chapter.title if chapter is not None else None,
                "locator": locator,
            }
        )
    return output


async def list_item_annotations(
    session: AsyncSession,
    *,
    item_id: int,
    chapter_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    include_orphaned: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(ReaderAnnotation).where(
        ReaderAnnotation.reader_item_id == int(item_id)
    )
    if chapter_id is not None:
        stmt = stmt.where(ReaderAnnotation.chapter_id == int(chapter_id))
    stmt = stmt.order_by(ReaderAnnotation.created_at.desc(), ReaderAnnotation.id.desc())
    rows = list((await session.execute(stmt)).scalars().all())
    filtered = [
        row
        for row in rows
        if _matches_filters(
            row, kind=kind, tag=tag, q=q, include_orphaned=include_orphaned
        )
    ]
    hydrated = await hydrate_annotation_dicts(session, filtered)
    return hydrated, len(hydrated)


async def list_space_annotations(
    session: AsyncSession,
    *,
    search_space_id: int,
    reader_item_id: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    include_orphaned: bool = True,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    stmt = select(ReaderAnnotation).where(
        ReaderAnnotation.search_space_id == int(search_space_id)
    )
    if reader_item_id is not None:
        stmt = stmt.where(ReaderAnnotation.reader_item_id == int(reader_item_id))
    stmt = stmt.order_by(ReaderAnnotation.updated_at.desc(), ReaderAnnotation.id.desc())
    rows = list((await session.execute(stmt)).scalars().all())
    filtered = [
        row
        for row in rows
        if _matches_filters(
            row, kind=kind, tag=tag, q=q, include_orphaned=include_orphaned
        )
    ]
    total = len(filtered)
    sliced = filtered[offset : offset + limit]
    hydrated = await hydrate_annotation_dicts(session, sliced)
    return hydrated, total


async def update_annotation(
    session: AsyncSession,
    *,
    annotation: ReaderAnnotation,
    color: str | None = None,
    kind: str | None = None,
    note_text: str | None = None,
    tags: list[str] | None = None,
    quote_text: str | None = None,
) -> ReaderAnnotation:
    if color is not None:
        annotation.color = _clean_color(color)
    if kind is not None:
        annotation.kind = _clean_kind(kind)
    if note_text is not None:
        annotation.note_text = _clean_note(note_text)
    if tags is not None:
        annotation.tags = normalize_tags(tags)
    if quote_text is not None:
        annotation.quote_text = _clean_quote(quote_text)
    annotation.updated_at = _utcnow()
    await session.commit()
    await session.refresh(annotation)
    return annotation


async def delete_annotation(
    session: AsyncSession, annotation: ReaderAnnotation
) -> None:
    await session.delete(annotation)
    await session.commit()


async def resolve_reader_citation(
    session: AsyncSession,
    *,
    search_space_id: int,
    reader_item_id: int,
    block_id: int | None = None,
    annotation_id: int | None = None,
    target_lang: str | None = None,
    translation_style: str | None = None,
) -> dict[str, Any]:
    item = await session.get(ReaderItem, int(reader_item_id))
    if item is None or int(item.search_space_id) != int(search_space_id):
        raise AnnotationNotFoundError("Reader item not found in this search space")

    target_annotation: ReaderAnnotation | None = None
    if annotation_id is not None:
        target_annotation = await session.get(ReaderAnnotation, int(annotation_id))
        if (
            target_annotation is None
            or int(target_annotation.reader_item_id) != int(item.id)
            or int(target_annotation.search_space_id) != int(search_space_id)
        ):
            raise AnnotationNotFoundError(
                "Reader annotation not found for this reader item"
            )
        if block_id is None and target_annotation.block_id is not None:
            block_id = int(target_annotation.block_id)
        if target_lang is None and target_annotation.target_lang:
            target_lang = target_annotation.target_lang
        if translation_style is None and target_annotation.translation_style:
            translation_style = target_annotation.translation_style

    block: ReaderBlock | None = None
    if block_id is not None:
        block = await session.get(ReaderBlock, int(block_id))
        if block is None or int(block.reader_item_id) != int(item.id):
            raise AnnotationNotFoundError("Reader block not found for this reader item")
    elif target_annotation is None:
        raise AnnotationValidationError(
            "Either block_id or annotation_id must be provided"
        )

    chapter: ReaderChapter | None = None
    if block is not None:
        chapter = await session.get(ReaderChapter, int(block.chapter_id))
    elif target_annotation is not None and target_annotation.chapter_id is not None:
        chapter = await session.get(ReaderChapter, int(target_annotation.chapter_id))

    translation_dict: dict[str, Any] | None = None
    neighbors: list[dict[str, Any]] = []
    annotations_list: list[dict[str, Any]] = []

    if block is not None:
        trans_rows = list(
            (
                await session.execute(
                    select(BlockTranslation)
                    .where(BlockTranslation.block_id == int(block.id))
                    .order_by(
                        BlockTranslation.is_user_edited.desc(),
                        BlockTranslation.updated_at.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        chosen: BlockTranslation | None = None
        if target_lang:
            for row in trans_rows:
                if row.target_lang == target_lang and (
                    not translation_style or row.style == translation_style
                ):
                    chosen = row
                    break
        if chosen is None and trans_rows:
            chosen = trans_rows[0]
        if chosen is not None:
            translation_dict = {
                "id": int(chosen.id),
                "block_id": int(chosen.block_id),
                "target_lang": chosen.target_lang,
                "style": chosen.style,
                "translated_text": chosen.translated_text,
                "provider": chosen.provider,
                "model_name": chosen.model_name,
                "is_user_edited": bool(chosen.is_user_edited),
                "updated_at": chosen.updated_at,
            }

        neighbor_rows = list(
            (
                await session.execute(
                    select(ReaderBlock)
                    .where(
                        ReaderBlock.chapter_id == int(block.chapter_id),
                        ReaderBlock.order_index >= int(block.order_index) - 1,
                        ReaderBlock.order_index <= int(block.order_index) + 1,
                        ReaderBlock.id != int(block.id),
                    )
                    .order_by(ReaderBlock.order_index.asc())
                )
            )
            .scalars()
            .all()
        )
        neighbors = [
            {
                "block_id": int(nb.id),
                "order_index": int(nb.order_index),
                "source_text": nb.source_text,
            }
            for nb in neighbor_rows
        ]

        block_anns = list(
            (
                await session.execute(
                    select(ReaderAnnotation)
                    .where(ReaderAnnotation.block_id == int(block.id))
                    .order_by(ReaderAnnotation.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        annotations_list = await hydrate_annotation_dicts(session, block_anns)
    elif target_annotation is not None:
        annotations_list = await hydrate_annotation_dicts(session, [target_annotation])

    locator: dict[str, Any] = {
        "reader_item_id": int(item.id),
        "chapter_id": int(chapter.id) if chapter is not None else None,
        "chapter_title": chapter.title if chapter is not None else None,
        "block_id": int(block.id) if block is not None else None,
        "annotation_id": int(target_annotation.id)
        if target_annotation is not None
        else None,
    }
    if block is not None and isinstance(block.locator, dict):
        locator.update(block.locator)

    return {
        "reader_item_id": int(item.id),
        "item_title": item.title,
        "item_author": item.author,
        "source_type": item.source_type,
        "format": item.format,
        "chapter_id": int(chapter.id) if chapter is not None else None,
        "chapter_title": chapter.title if chapter is not None else None,
        "block_id": int(block.id) if block is not None else None,
        "order_index": int(block.order_index) if block is not None else None,
        "source_text": block.source_text
        if block is not None
        else (target_annotation.quote_text if target_annotation is not None else ""),
        "translation": translation_dict,
        "neighbors": neighbors,
        "annotations": annotations_list,
        "locator": locator,
        "is_orphaned": bool(target_annotation.is_orphaned)
        if target_annotation is not None and block is None
        else False,
    }
