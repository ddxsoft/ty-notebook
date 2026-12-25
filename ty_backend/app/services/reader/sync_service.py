"""ZenKB revision staleness checks and lossless Reader graph synchronization."""

from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import (
    BlockTranslation,
    ReaderAnnotation,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    ReadingProgress,
)
from app.services.reader.persistence import persist_parsed_book

logger = logging.getLogger(__name__)

_STALENESS_TTL_SECONDS = 30.0


def _monotonic_now() -> float:
    return time.monotonic()


class _StalenessCache:
    """Small in-process TTL cache keyed by document and authorized collections."""

    def __init__(self, ttl_seconds: float = _STALENESS_TTL_SECONDS) -> None:
        self._ttl_seconds = ttl_seconds
        self._entries: dict[
            tuple[str, tuple[str, ...]], tuple[float, tuple[bool, str | None]]
        ] = {}

    @staticmethod
    def _key(source_id: Any, allowed_ids: Any) -> tuple[str, tuple[str, ...]]:
        normalized_allowed = tuple(
            sorted(
                {
                    str(identifier).strip().lower()
                    for identifier in (allowed_ids or ())
                    if str(identifier).strip()
                }
            )
        )
        return str(source_id).strip().lower(), normalized_allowed

    def get(self, source_id: Any, allowed_ids: Any) -> tuple[bool, str | None] | None:
        key = self._key(source_id, allowed_ids)
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, result = entry
        if _monotonic_now() >= expires_at:
            self._entries.pop(key, None)
            return None
        return result

    def set(
        self,
        source_id: Any,
        allowed_ids: Any,
        result: tuple[bool, str | None],
    ) -> None:
        self._entries[self._key(source_id, allowed_ids)] = (
            _monotonic_now() + self._ttl_seconds,
            result,
        )

    def invalidate(self, source_id: Any) -> None:
        normalized = str(source_id).strip().lower()
        self._entries = {
            key: value for key, value in self._entries.items() if key[0] != normalized
        }

    def clear(self) -> None:
        self._entries.clear()


_STALENESS_CACHE = _StalenessCache()


def invalidate_staleness_cache(source_id: Any) -> None:
    _STALENESS_CACHE.invalidate(source_id)


def clear_staleness_cache() -> None:
    _STALENESS_CACHE.clear()


async def check_zenkb_item_staleness(
    client: Any,
    item: ReaderItem,
    allowed_ids: list[str] | tuple[str, ...],
) -> tuple[bool, str | None]:
    """Check a ZenKB item without ever surfacing upstream failures to callers."""

    if item.source_type != "zenkb" or client is None:
        return False, None
    normalized_allowed = {
        str(identifier).strip().lower()
        for identifier in (allowed_ids or ())
        if str(identifier).strip()
    }
    if not normalized_allowed:
        return False, None

    cached = _STALENESS_CACHE.get(item.source_id, normalized_allowed)
    if cached is not None:
        return cached

    try:
        snapshot = await client.refresh_status()
        if not bool(getattr(snapshot, "ready", False)) or not bool(
            getattr(snapshot, "supports_documents_list", False)
        ):
            return False, None
        raw_metadata = await client.get_document_metadata(document_id=item.source_id)
        if not isinstance(raw_metadata, dict):
            return False, None
        nested = raw_metadata.get("document")
        metadata = nested if isinstance(nested, dict) else raw_metadata
        collection_id = str(metadata.get("collection_id") or "").strip().lower()
        if collection_id not in normalized_allowed:
            return False, None
        latest_rev = (
            metadata.get("revision_id")
            or metadata.get("current_revision_id")
            or metadata.get("latest_revision_id")
        )
        if not latest_rev or not str(latest_rev).strip():
            return False, None
        result = (
            str(latest_rev).strip() != str(item.source_revision_id or "").strip(),
            str(latest_rev).strip(),
        )
        # Only cache actionable stale results. When the local item is current,
        # the next TOC probe must notice a newly published revision immediately.
        if result[0]:
            _STALENESS_CACHE.set(item.source_id, normalized_allowed, result)
        return result
    except Exception:
        logger.debug(
            "ZenKB staleness check failed for reader item %s",
            item.id,
            exc_info=True,
        )
        return False, None


@dataclass(frozen=True, slots=True)
class _TranslationSnapshot:
    content_hash: str
    target_lang: str
    style: str
    translated_text: str
    provider: str
    model_name: str
    is_user_edited: bool
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class _ProgressSnapshot:
    progress: ReadingProgress
    last_chapter_id: int | None
    last_block_id: int | None
    bookmarks: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _AnnotationSnapshot:
    annotation: ReaderAnnotation
    chapter_id: int | None
    block_id: int | None
    content_hash: str
    occurrence_index: int
    target_side: str
    target_lang: str | None
    translation_style: str | None
    start_offset: int | None
    end_offset: int | None
    is_orphaned: bool


def _translation_rank(snapshot: _TranslationSnapshot) -> tuple[bool, float]:
    updated_at = snapshot.updated_at
    if isinstance(updated_at, datetime):
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        timestamp = updated_at.timestamp()
    else:
        timestamp = float("-inf")
    return bool(snapshot.is_user_edited), timestamp


async def _snapshot_translations(
    session: AsyncSession, item_id: int
) -> list[_TranslationSnapshot]:
    result = await session.execute(
        select(BlockTranslation).where(BlockTranslation.reader_item_id == item_id)
    )
    best: dict[tuple[str, str, str], _TranslationSnapshot] = {}
    for translation in result.scalars().all():
        snapshot = _TranslationSnapshot(
            content_hash=str(translation.content_hash),
            target_lang=str(translation.target_lang),
            style=str(translation.style),
            translated_text=str(translation.translated_text),
            provider=str(translation.provider),
            model_name=str(translation.model_name),
            is_user_edited=bool(translation.is_user_edited),
            updated_at=getattr(translation, "updated_at", None),
        )
        key = (snapshot.content_hash, snapshot.target_lang, snapshot.style)
        existing = best.get(key)
        if existing is None or _translation_rank(snapshot) > _translation_rank(
            existing
        ):
            best[key] = snapshot
    return list(best.values())


async def _load_chapters(session: AsyncSession, item_id: int) -> list[ReaderChapter]:
    result = await session.execute(
        select(ReaderChapter)
        .where(ReaderChapter.reader_item_id == item_id)
        .order_by(ReaderChapter.order_index, ReaderChapter.id)
    )
    return list(result.scalars().all())


async def _load_blocks(session: AsyncSession, item_id: int) -> list[ReaderBlock]:
    result = await session.execute(
        select(ReaderBlock)
        .where(ReaderBlock.reader_item_id == item_id)
        .order_by(ReaderBlock.order_index, ReaderBlock.id)
    )
    return list(result.scalars().all())


def _item_state(item: ReaderItem) -> dict[str, Any]:
    return {
        "title": item.title,
        "author": item.author,
        "kind": item.kind,
        "format": item.format,
        "source_lang": item.source_lang,
        "source_revision_id": item.source_revision_id,
        "item_metadata": copy.deepcopy(item.item_metadata),
        "total_chapters": item.total_chapters,
        "total_blocks": item.total_blocks,
        "parse_status": item.parse_status,
        "parse_error": item.parse_error,
    }


def _restore_item_state(item: ReaderItem, state: dict[str, Any]) -> None:
    for attribute, value in state.items():
        setattr(item, attribute, value)


def _normalize_chapter_title(title: Any) -> str:
    return " ".join(str(title or "").strip().casefold().split())


def _restore_progress_state(snapshots: list[_ProgressSnapshot]) -> None:
    for snapshot in snapshots:
        snapshot.progress.last_chapter_id = snapshot.last_chapter_id
        snapshot.progress.last_block_id = snapshot.last_block_id
        snapshot.progress.bookmarks = copy.deepcopy(snapshot.bookmarks)


def _restore_annotation_state(snapshots: list[_AnnotationSnapshot]) -> None:
    for snapshot in snapshots:
        snapshot.annotation.chapter_id = snapshot.chapter_id
        snapshot.annotation.block_id = snapshot.block_id
        snapshot.annotation.start_offset = snapshot.start_offset
        snapshot.annotation.end_offset = snapshot.end_offset
        snapshot.annotation.is_orphaned = snapshot.is_orphaned


async def sync_reader_item_revision(
    session: AsyncSession,
    item: ReaderItem,
    parsed_book: Any,
    new_revision_id: str,
) -> dict[str, Any]:
    """Atomically rebuild an item while inheriting unchanged translation work."""

    item_state = _item_state(item)
    translation_snapshots = await _snapshot_translations(session, item.id)
    progress_result = await session.execute(
        select(ReadingProgress).where(ReadingProgress.reader_item_id == item.id)
    )
    progress_rows = list(progress_result.scalars().all())
    progress_snapshots = [
        _ProgressSnapshot(
            progress=progress,
            last_chapter_id=progress.last_chapter_id,
            last_block_id=progress.last_block_id,
            bookmarks=copy.deepcopy(list(progress.bookmarks or [])),
        )
        for progress in progress_rows
    ]
    old_chapters = await _load_chapters(session, item.id)
    old_blocks = await _load_blocks(session, item.id)
    old_chapter_keys = {
        chapter.id: str(chapter.chapter_key) for chapter in old_chapters
    }
    old_chapter_titles = {
        chapter.id: _normalize_chapter_title(chapter.title) for chapter in old_chapters
    }
    old_chapter_hashes: dict[int, set[str]] = {}
    for block in old_blocks:
        old_chapter_hashes.setdefault(block.chapter_id, set()).add(
            str(block.content_hash)
        )
    old_block_hashes = {block.id: str(block.content_hash) for block in old_blocks}
    old_block_occurrence: dict[int, int] = {}
    old_hash_counts: dict[str, int] = {}
    for block in old_blocks:
        c_hash = str(block.content_hash)
        occ = old_hash_counts.get(c_hash, 0)
        old_block_occurrence[int(block.id)] = occ
        old_hash_counts[c_hash] = occ + 1

    annotation_rows = list(
        (
            await session.execute(
                select(ReaderAnnotation)
                .where(ReaderAnnotation.reader_item_id == item.id)
                .order_by(ReaderAnnotation.id.asc())
            )
        )
        .scalars()
        .all()
    )
    annotation_snapshots = [
        _AnnotationSnapshot(
            annotation=ann,
            chapter_id=ann.chapter_id,
            block_id=ann.block_id,
            content_hash=str(ann.content_hash),
            occurrence_index=old_block_occurrence.get(int(ann.block_id), 0)
            if ann.block_id is not None
            else 0,
            target_side=str(ann.target_side),
            target_lang=ann.target_lang,
            translation_style=ann.translation_style,
            start_offset=ann.start_offset,
            end_offset=ann.end_offset,
            is_orphaned=bool(ann.is_orphaned),
        )
        for ann in annotation_rows
    ]

    try:
        await persist_parsed_book(session, item, parsed_book, commit=False)
        item.source_revision_id = str(new_revision_id)[:128]
        await session.flush()

        new_chapters = await _load_chapters(session, item.id)
        new_blocks = await _load_blocks(session, item.id)
        new_chapter_by_key: dict[str, ReaderChapter] = {}
        new_chapter_by_title: dict[str, list[ReaderChapter]] = {}
        new_chapter_hashes: dict[int, set[str]] = {}
        for chapter in new_chapters:
            chapter_key = str(chapter.chapter_key)
            new_chapter_by_key.setdefault(chapter_key, chapter)
            normalized_title = _normalize_chapter_title(chapter.title)
            if normalized_title:
                new_chapter_by_title.setdefault(normalized_title, []).append(chapter)

        new_chapter_block_by_hash: dict[tuple[int, str], int] = {}
        new_hash_to_block_id: dict[str, int] = {}
        new_hash_to_blocks: dict[str, list[ReaderBlock]] = {}
        new_block_chapter_by_id: dict[int, int] = {}
        for block in new_blocks:
            content_hash = str(block.content_hash)
            new_hash_to_block_id.setdefault(content_hash, block.id)
            new_hash_to_blocks.setdefault(content_hash, []).append(block)
            new_block_chapter_by_id[block.id] = block.chapter_id
            new_chapter_block_by_hash.setdefault(
                (block.chapter_id, content_hash), block.id
            )
            new_chapter_hashes.setdefault(block.chapter_id, set()).add(content_hash)

        translations_by_hash: dict[str, list[_TranslationSnapshot]] = {}
        for snapshot in translation_snapshots:
            translations_by_hash.setdefault(snapshot.content_hash, []).append(snapshot)
        inherited_rows: list[BlockTranslation] = []
        for block in new_blocks:
            for snapshot in translations_by_hash.get(str(block.content_hash), []):
                inherited_rows.append(
                    BlockTranslation(
                        block_id=block.id,
                        reader_item_id=item.id,
                        chapter_id=block.chapter_id,
                        content_hash=snapshot.content_hash,
                        target_lang=snapshot.target_lang,
                        style=snapshot.style,
                        translated_text=snapshot.translated_text,
                        provider=snapshot.provider,
                        model_name=snapshot.model_name,
                        is_user_edited=snapshot.is_user_edited,
                        updated_at=snapshot.updated_at,
                    )
                )
        if inherited_rows:
            session.add_all(inherited_rows)
            await session.flush()

        chapter_id_map: dict[int, int | None] = {}

        def remap_chapter_id(old_chapter_id: Any) -> int | None:
            if old_chapter_id is None:
                return None
            if old_chapter_id in chapter_id_map:
                return chapter_id_map[old_chapter_id]
            old_key = old_chapter_keys.get(old_chapter_id)
            old_title = old_chapter_titles.get(old_chapter_id, "")
            old_hashes = old_chapter_hashes.get(old_chapter_id, set())

            mapped: int | None = None
            if old_hashes:
                best_chapter: ReaderChapter | None = None
                best_rank: tuple[int, int, int, int] = (0, 0, 0, 0)
                for candidate in new_chapters:
                    overlap = len(
                        old_hashes & new_chapter_hashes.get(candidate.id, set())
                    )
                    if overlap <= 0:
                        continue
                    title_match = int(
                        bool(old_title)
                        and _normalize_chapter_title(candidate.title) == old_title
                    )
                    key_match = int(
                        old_key is not None and str(candidate.chapter_key) == old_key
                    )
                    rank = (overlap, title_match, key_match, -candidate.order_index)
                    if best_chapter is None or rank > best_rank:
                        best_chapter = candidate
                        best_rank = rank
                if best_chapter is not None:
                    mapped = best_chapter.id

            if mapped is None and old_title:
                title_matches = new_chapter_by_title.get(old_title, [])
                if title_matches:
                    chosen = next(
                        (
                            chapter
                            for chapter in title_matches
                            if old_key is not None
                            and str(chapter.chapter_key) == old_key
                        ),
                        title_matches[0],
                    )
                    mapped = chosen.id

            if mapped is None and old_key is not None:
                chapter = new_chapter_by_key.get(old_key)
                mapped = chapter.id if chapter is not None else None

            chapter_id_map[old_chapter_id] = mapped
            return mapped

        def remap_block_id(
            old_block_id: Any, mapped_chapter_id: int | None
        ) -> int | None:
            if old_block_id is None:
                return None
            content_hash = old_block_hashes.get(old_block_id)
            if content_hash is None:
                return None
            if mapped_chapter_id is not None:
                paired = new_chapter_block_by_hash.get(
                    (mapped_chapter_id, content_hash)
                )
                if paired is not None:
                    return paired
            return new_hash_to_block_id.get(content_hash)

        for progress in progress_rows:
            candidate_chapter_id = remap_chapter_id(progress.last_chapter_id)
            mapped_block_id = remap_block_id(
                progress.last_block_id, candidate_chapter_id
            )
            mapped_chapter_id = (
                new_block_chapter_by_id.get(mapped_block_id, candidate_chapter_id)
                if mapped_block_id is not None
                else candidate_chapter_id
            )
            progress.last_chapter_id = mapped_chapter_id
            progress.last_block_id = mapped_block_id
            remapped_bookmarks: list[dict[str, Any]] = []
            for raw_bookmark in progress.bookmarks or []:
                if not isinstance(raw_bookmark, dict):
                    continue
                bookmark = copy.deepcopy(raw_bookmark)
                has_chapter = "chapter_id" in bookmark
                has_block = "block_id" in bookmark
                candidate_bookmark_chapter = (
                    remap_chapter_id(bookmark.get("chapter_id"))
                    if has_chapter
                    else mapped_chapter_id
                )
                mapped_bookmark_block = (
                    remap_block_id(bookmark.get("block_id"), candidate_bookmark_chapter)
                    if has_block
                    else None
                )
                if has_block and mapped_bookmark_block is None:
                    continue
                resolved_bookmark_chapter = (
                    new_block_chapter_by_id.get(
                        mapped_bookmark_block, candidate_bookmark_chapter
                    )
                    if mapped_bookmark_block is not None
                    else candidate_bookmark_chapter
                )
                if has_chapter:
                    if resolved_bookmark_chapter is None:
                        continue
                    bookmark["chapter_id"] = resolved_bookmark_chapter
                if has_block:
                    bookmark["block_id"] = mapped_bookmark_block
                remapped_bookmarks.append(bookmark)
            progress.bookmarks = remapped_bookmarks

        inherited_trans_by_key: dict[tuple[int, str, str], BlockTranslation] = {
            (int(row.block_id), str(row.target_lang), str(row.style)): row
            for row in inherited_rows
        }
        preserved_annotations = 0
        orphaned_annotations = 0
        for snap in annotation_snapshots:
            candidates = new_hash_to_blocks.get(snap.content_hash, [])
            if candidates:
                idx = (
                    snap.occurrence_index
                    if snap.occurrence_index < len(candidates)
                    else 0
                )
                target_block = candidates[idx]
                snap.annotation.chapter_id = int(target_block.chapter_id)
                snap.annotation.block_id = int(target_block.id)
                snap.annotation.is_orphaned = False
                if snap.target_side == "translation":
                    matched_trans = None
                    if snap.target_lang and snap.translation_style:
                        matched_trans = inherited_trans_by_key.get(
                            (
                                int(target_block.id),
                                snap.target_lang,
                                snap.translation_style,
                            )
                        )
                    elif snap.target_lang:
                        for (
                            b_id,
                            t_lang,
                            _style,
                        ), row in inherited_trans_by_key.items():
                            if (
                                b_id == int(target_block.id)
                                and t_lang == snap.target_lang
                            ):
                                matched_trans = row
                                break
                    if matched_trans is None:
                        snap.annotation.start_offset = None
                        snap.annotation.end_offset = None
                    elif snap.end_offset is not None and snap.end_offset > len(
                        matched_trans.translated_text or ""
                    ):
                        snap.annotation.start_offset = None
                        snap.annotation.end_offset = None
                preserved_annotations += 1
            else:
                snap.annotation.chapter_id = None
                snap.annotation.block_id = None
                snap.annotation.is_orphaned = True
                orphaned_annotations += 1

        await session.commit()
    except Exception:
        try:
            await session.rollback()
        except Exception:
            logger.exception("Reader sync rollback failed for reader item %s", item.id)
        _restore_item_state(item, item_state)
        _restore_progress_state(progress_snapshots)
        _restore_annotation_state(annotation_snapshots)
        raise

    invalidate_staleness_cache(item.source_id)
    return {
        "inherited_translations": len(inherited_rows),
        "preserved_user_edits": sum(
            1 for translation in inherited_rows if translation.is_user_edited
        ),
        "preserved_annotations": preserved_annotations,
        "orphaned_annotations": orphaned_annotations,
        "total_chapters": item.total_chapters,
        "total_blocks": item.total_blocks,
    }
