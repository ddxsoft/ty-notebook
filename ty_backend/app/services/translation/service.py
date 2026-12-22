"""Glossary matching, cache reuse, and viewport streaming orchestration."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import (
    BlockTranslation,
    ReaderBlock,
    ReaderGlossaryTerm,
)
from app.services.translation.base import (
    GlossaryEntry,
    TranslationProvider,
    TranslationRequest,
)
from app.services.translation.placeholder import PlaceholderProtector

logger = logging.getLogger(__name__)


def _term_value(term: Any, key: str) -> Any:
    if isinstance(term, dict):
        return term.get(key)
    return getattr(term, key, None)


def _as_entry(term: Any) -> GlossaryEntry | None:
    source = str(_term_value(term, "source_term") or "").strip()
    target = str(_term_value(term, "target_term") or "").strip()
    if not source or not target:
        return None
    notes = _term_value(term, "notes")
    return GlossaryEntry(
        source_term=source,
        target_term=target,
        notes=str(notes) if notes else None,
    )


def match_glossary_terms(
    source_text: str,
    space_terms: list[Any] | None,
    book_terms: list[Any] | None,
    limit: int = 30,
) -> list[GlossaryEntry]:
    """Select matched terms; book definitions override space definitions."""
    merged: dict[str, GlossaryEntry] = {}
    for term in space_terms or []:
        entry = _as_entry(term)
        if entry is not None:
            merged.setdefault(entry.source_term.casefold(), entry)
    for term in book_terms or []:
        entry = _as_entry(term)
        if entry is not None:
            merged[entry.source_term.casefold()] = entry
    if not source_text or not merged or limit <= 0:
        return []

    matched: list[tuple[int, str, GlossaryEntry]] = []
    for entry in merged.values():
        escaped = re.escape(entry.source_term).replace(r"\ ", r"\s+")
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        found = pattern.search(source_text)
        if found is not None:
            matched.append((found.start(), entry.source_term.casefold(), entry))
    matched.sort(key=lambda item: (item[0], item[1]))
    return [entry for _, _, entry in matched[: min(limit, 30)]]


def translation_to_dict(translation: BlockTranslation) -> dict[str, Any]:
    updated_at = getattr(translation, "updated_at", None)
    if isinstance(updated_at, datetime):
        updated_at_value: str | None = updated_at.isoformat()
    elif updated_at is not None:
        updated_at_value = str(updated_at)
    else:
        updated_at_value = None
    return {
        "translated_text": translation.translated_text,
        "target_lang": translation.target_lang,
        "style": translation.style,
        "provider": translation.provider,
        "model_name": translation.model_name,
        "is_user_edited": bool(translation.is_user_edited),
        "updated_at": updated_at_value,
    }


async def lookup_or_reuse_translation(
    session: AsyncSession,
    block: Any,
    target_lang: str,
    style: str,
    provider_name: str,
) -> BlockTranslation | None:
    """Hit the exact block cache, then clone a hash match within the same book."""
    exact_result = await session.execute(
        select(BlockTranslation).where(
            BlockTranslation.block_id == block.id,
            BlockTranslation.target_lang == target_lang,
            BlockTranslation.style == style,
        )
    )
    exact = exact_result.scalars().first()
    if exact is not None:
        return exact

    reuse_result = await session.execute(
        select(BlockTranslation)
        .where(
            BlockTranslation.reader_item_id == block.reader_item_id,
            BlockTranslation.content_hash == block.content_hash,
            BlockTranslation.target_lang == target_lang,
            BlockTranslation.style == style,
            BlockTranslation.provider == provider_name,
        )
        .order_by(BlockTranslation.updated_at.desc(), BlockTranslation.id.desc())
        .limit(1)
    )
    source = reuse_result.scalars().first()
    if source is None:
        return None
    cloned = BlockTranslation(
        block_id=block.id,
        reader_item_id=block.reader_item_id,
        chapter_id=block.chapter_id,
        content_hash=block.content_hash,
        target_lang=target_lang,
        style=style,
        translated_text=source.translated_text,
        provider=provider_name,
        model_name=source.model_name,
        is_user_edited=bool(source.is_user_edited),
    )
    session.add(cloned)
    await session.flush()
    return cloned


async def upsert_block_translation(
    session: AsyncSession,
    block: Any,
    target_lang: str,
    style: str,
    translated_text: str,
    provider: str,
    model_name: str,
    is_user_edited: bool = False,
    overwrite_user_edited: bool = False,
) -> BlockTranslation:
    """Insert/update a translation while preserving manual proofreading by default."""
    result = await session.execute(
        select(BlockTranslation).where(
            BlockTranslation.block_id == block.id,
            BlockTranslation.target_lang == target_lang,
            BlockTranslation.style == style,
        )
    )
    existing = result.scalars().first()
    if existing is not None:
        if existing.is_user_edited and not overwrite_user_edited and not is_user_edited:
            return existing
        existing.reader_item_id = block.reader_item_id
        existing.chapter_id = block.chapter_id
        existing.content_hash = block.content_hash
        existing.translated_text = translated_text
        existing.provider = provider
        existing.model_name = model_name
        existing.is_user_edited = bool(is_user_edited)
        await session.flush()
        return existing

    created = BlockTranslation(
        block_id=block.id,
        reader_item_id=block.reader_item_id,
        chapter_id=block.chapter_id,
        content_hash=block.content_hash,
        target_lang=target_lang,
        style=style,
        translated_text=translated_text,
        provider=provider,
        model_name=model_name,
        is_user_edited=bool(is_user_edited),
    )
    session.add(created)
    await session.flush()
    return created


def _row_pair(row: Any) -> tuple[str, str] | None:
    source = getattr(row, "source_text", None)
    translated = getattr(row, "translated_text", None)
    if source is None or translated is None:
        try:
            source, translated = row[0], row[1]
        except (IndexError, KeyError, TypeError):
            return None
    if source is None or translated is None:
        return None
    return str(source), str(translated)


def _remember_context(
    context_pairs: list[tuple[str, str]], source_text: str, translated_text: str
) -> None:
    context_pairs.append((source_text, translated_text))
    if len(context_pairs) > 2:
        del context_pairs[:-2]


async def _check_disconnected(
    is_disconnected: Callable[[], Awaitable[bool] | bool] | None,
) -> bool:
    if is_disconnected is None:
        return False
    try:
        result = is_disconnected()
        if hasattr(result, "__await__"):
            result = await result
        return bool(result)
    except Exception:
        logger.debug("Reader disconnect probe failed", exc_info=True)
        return False


def _cached_event(block: Any, translation: BlockTranslation) -> dict[str, Any]:
    payload = translation_to_dict(translation)
    return {
        "event": "block_cached",
        "block_id": block.id,
        "translated_text": translation.translated_text,
        "text": translation.translated_text,
        "is_user_edited": bool(translation.is_user_edited),
        "translation": payload,
    }


def _skipped_event(block: Any) -> dict[str, Any]:
    return {
        "event": "block_cached",
        "block_id": block.id,
        "status": "skipped",
        "skipped": True,
        "translated_text": None,
        "text": None,
        "is_user_edited": False,
        "translation": None,
    }


async def stream_translate_blocks(
    session: AsyncSession,
    item: Any,
    chapter: Any,
    blocks: list[Any],
    target_lang: str,
    style: str,
    force: bool,
    provider: TranslationProvider,
    is_disconnected: Callable[[], Awaitable[bool] | bool] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Translate blocks in reading order, persisting each successful paragraph."""
    ordered = sorted(
        blocks, key=lambda block: (getattr(block, "order_index", 0) or 0, block.id)
    )
    if not ordered:
        yield {"event": "stream_done"}
        return

    exact: dict[int, BlockTranslation] = {}
    exact_result = await session.execute(
        select(BlockTranslation).where(
            BlockTranslation.block_id.in_([block.id for block in ordered]),
            BlockTranslation.target_lang == target_lang,
            BlockTranslation.style == style,
        )
    )
    for translation in exact_result.scalars().all():
        exact[translation.block_id] = translation

    needs_provider = any(
        bool(getattr(block, "translatable", True)) and (force or block.id not in exact)
        for block in ordered
    )
    reused_ids: set[int] = set()
    if needs_provider and not force:
        missing_hashes = {
            block.content_hash
            for block in ordered
            if bool(getattr(block, "translatable", True))
            and block.id not in exact
            and getattr(block, "content_hash", None)
        }
        if missing_hashes:
            reuse_result = await session.execute(
                select(BlockTranslation)
                .where(
                    BlockTranslation.reader_item_id == item.id,
                    BlockTranslation.content_hash.in_(missing_hashes),
                    BlockTranslation.target_lang == target_lang,
                    BlockTranslation.style == style,
                    BlockTranslation.provider == provider.provider_name,
                )
                .order_by(
                    BlockTranslation.updated_at.desc(), BlockTranslation.id.desc()
                )
            )
            reuse_by_hash: dict[str, BlockTranslation] = {}
            for source in reuse_result.scalars().all():
                reuse_by_hash.setdefault(source.content_hash, source)
            for block in ordered:
                if not bool(getattr(block, "translatable", True)):
                    continue
                if block.id in exact:
                    continue
                source = reuse_by_hash.get(block.content_hash)
                if source is None or source.block_id == block.id:
                    continue
                cloned = BlockTranslation(
                    block_id=block.id,
                    reader_item_id=block.reader_item_id,
                    chapter_id=block.chapter_id,
                    content_hash=block.content_hash,
                    target_lang=target_lang,
                    style=style,
                    translated_text=source.translated_text,
                    provider=provider.provider_name,
                    model_name=source.model_name,
                    is_user_edited=bool(source.is_user_edited),
                )
                session.add(cloned)
                exact[block.id] = cloned
                reused_ids.add(block.id)

    glossary_terms: list[Any] = []
    space_terms: list[Any] = []
    book_terms: list[Any] = []
    context_pairs: list[tuple[str, str]] = []
    if needs_provider:
        glossary_result = await session.execute(
            select(ReaderGlossaryTerm).where(
                ReaderGlossaryTerm.search_space_id == item.search_space_id,
                or_(
                    ReaderGlossaryTerm.reader_item_id.is_(None),
                    ReaderGlossaryTerm.reader_item_id == item.id,
                ),
            )
        )
        glossary_terms = list(glossary_result.scalars().all())
        space_terms = [
            term
            for term in glossary_terms
            if getattr(term, "reader_item_id", None) is None
        ]
        book_terms = [
            term
            for term in glossary_terms
            if getattr(term, "reader_item_id", None) == item.id
        ]
        first_order = min(getattr(block, "order_index", 0) or 0 for block in ordered)
        context_result = await session.execute(
            select(ReaderBlock.source_text, BlockTranslation.translated_text)
            .join(BlockTranslation, BlockTranslation.block_id == ReaderBlock.id)
            .where(
                ReaderBlock.chapter_id == chapter.id,
                ReaderBlock.order_index < first_order,
                BlockTranslation.target_lang == target_lang,
                BlockTranslation.style == style,
            )
            .order_by(ReaderBlock.order_index.desc(), ReaderBlock.id.desc())
            .limit(2)
        )
        context_rows = list(context_result.all() or [])
        for row in reversed(context_rows):
            pair = _row_pair(row)
            if pair is not None:
                _remember_context(context_pairs, pair[0], pair[1])

    protector = PlaceholderProtector(provider.placeholder_mode)
    for block in ordered:
        if not bool(getattr(block, "translatable", True)):
            yield _skipped_event(block)
            continue
        if await _check_disconnected(is_disconnected):
            return

        existing = exact.get(block.id)
        if existing is not None and not force:
            if block.id in reused_ids:
                try:
                    await session.commit()
                except Exception as exc:
                    await session.rollback()
                    logger.warning(
                        "Could not persist reused translation for block %s: %s",
                        block.id,
                        exc,
                    )
                    yield {
                        "event": "block_error",
                        "block_id": block.id,
                        "error": f"Could not reuse cached translation: {exc}",
                    }
                    continue
            yield _cached_event(block, existing)
            _remember_context(
                context_pairs, block.source_text, existing.translated_text
            )
            continue

        yield {"event": "block_start", "block_id": block.id}
        protected = protector.protect(block.source_text)
        matched_glossary = match_glossary_terms(
            block.source_text, space_terms, book_terms, limit=30
        )
        request = TranslationRequest(
            text=protected.masked,
            source_lang=getattr(item, "source_lang", None) or "auto",
            target_lang=target_lang,
            style=style,
            glossary=matched_glossary,
            context_pairs=list(context_pairs[-2:]),
        )

        chunks: list[str] = []
        disconnected = False
        try:
            stream = provider.translate_stream(request)
            async with aclosing(stream):
                async for delta in stream:
                    if await _check_disconnected(is_disconnected):
                        disconnected = True
                        break
                    if isinstance(delta, str) and delta:
                        chunks.append(delta)
                        yield {
                            "event": "block_delta",
                            "block_id": block.id,
                            "delta": delta,
                            "text": delta,
                        }
        except Exception as exc:
            logger.warning(
                "Translation failed for block %s: %s", block.id, exc, exc_info=True
            )
            yield {
                "event": "block_error",
                "block_id": block.id,
                "error": (str(exc) or type(exc).__name__)[:500],
            }
            continue
        if disconnected:
            return

        streamed = "".join(chunks)
        restored, missing = protector.restore(streamed, protected.mapping)
        used_model = provider.model_name
        retried = False
        if missing:
            retried = True
            logger.warning(
                "Translation for block %s dropped placeholders %s; retrying once",
                block.id,
                missing,
            )
            if await _check_disconnected(is_disconnected):
                return
            try:
                retry_result = await provider.translate_once(request)
                used_model = retry_result.model_name or provider.model_name
                restored, missing = protector.restore(
                    retry_result.text, protected.mapping
                )
            except Exception as exc:
                logger.warning(
                    "Translation retry failed for block %s: %s", block.id, exc
                )
                yield {
                    "event": "block_error",
                    "block_id": block.id,
                    "error": (str(exc) or type(exc).__name__)[:500],
                }
                continue
            if missing:
                logger.warning(
                    "Translation for block %s still missing placeholders %s after "
                    "retry; falling back to original source text",
                    block.id,
                    missing,
                )
                yield {
                    "event": "block_error",
                    "block_id": block.id,
                    "error": "Placeholder protection failed after retry; source text kept",
                    "fallback_text": block.source_text,
                    "fallback": True,
                }
                continue

        if not restored.strip():
            logger.warning(
                "Translation for block %s was empty; source text kept", block.id
            )
            yield {
                "event": "block_error",
                "block_id": block.id,
                "error": "Translation provider returned empty text",
                "fallback_text": block.source_text,
                "fallback": True,
            }
            continue

        if await _check_disconnected(is_disconnected):
            return
        try:
            saved = await upsert_block_translation(
                session,
                block,
                target_lang,
                style,
                restored,
                provider.provider_name,
                used_model,
                is_user_edited=False,
                overwrite_user_edited=force,
            )
            await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.exception("Could not persist translation for block %s", block.id)
            yield {
                "event": "block_error",
                "block_id": block.id,
                "error": (str(exc) or type(exc).__name__)[:500],
            }
            continue

        payload = translation_to_dict(saved)
        yield {
            "event": "block_done",
            "block_id": block.id,
            "translated_text": saved.translated_text,
            "text": saved.translated_text,
            "translation": payload,
            "retried": retried,
            "fallback": False,
        }
        _remember_context(context_pairs, block.source_text, saved.translated_text)

    yield {"event": "stream_done"}
