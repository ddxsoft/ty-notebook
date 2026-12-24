"""Shared background translation handler used by API workers and test doubles."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select, update

from app.config import config
from app.db import (
    BlockTranslation,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    TranslationJob,
)
from app.infrastructure.database.engine import (
    dispose_session_maker,
    make_task_session_maker,
)
from app.services.translation.base import (
    TranslationProvider,
    TranslationProviderError,
    TranslationRateLimitError,
    TranslationRequest,
)
from app.services.translation.factory import get_translation_provider
from app.services.translation.placeholder import PlaceholderProtector
from app.services.translation.service import (
    match_glossary_terms,
    upsert_block_translation,
)

logger = logging.getLogger(__name__)

# 兼容既有调用与测试注入：任务专用 session maker（自持引擎）。
get_celery_session_maker = make_task_session_maker

_PROGRESS_BATCH_SIZE = 5
_RATE_LIMIT_BACKOFF_SECONDS = 1.0


@dataclass
class PendingWork:
    pending: list[Any]
    skipped_blocks: int
    all_blocks: list[Any]
    translations: dict[int, str]

    @property
    def estimated_chars(self) -> int:
        return sum(
            len(getattr(block, "source_text", None) or "") for block in self.pending
        )


def _chapter_is_references(chapter: Any) -> bool:
    locator = getattr(chapter, "locator", None)
    return isinstance(locator, dict) and locator.get("is_references") is True


async def _collect_pending_work(
    session: Any,
    item: Any,
    chapters: list[Any],
    chapter_id: int | None,
    target_lang: str,
    style: str,
    skip_references: bool,
    skip_user_edited: bool,
) -> PendingWork:
    """Compute the ordered work queue and counts without sending any provider call."""
    if chapter_id is not None:
        selected_chapters = [
            chapter for chapter in chapters if chapter.id == chapter_id
        ]
        if not selected_chapters:
            raise LookupError("Reader chapter not found for this reader item")
    else:
        selected_chapters = list(chapters)
    chapter_ids = [chapter.id for chapter in selected_chapters]
    if not chapter_ids:
        return PendingWork(pending=[], skipped_blocks=0, all_blocks=[], translations={})

    blocks_result = await session.execute(
        select(ReaderBlock)
        .where(
            ReaderBlock.reader_item_id == item.id,
            ReaderBlock.chapter_id.in_(chapter_ids),
        )
        .order_by(ReaderBlock.chapter_id, ReaderBlock.order_index, ReaderBlock.id)
    )
    chapter_order = {
        chapter.id: getattr(chapter, "order_index", 0) or 0
        for chapter in selected_chapters
    }
    all_blocks = sorted(
        blocks_result.scalars().all(),
        key=lambda block: (
            chapter_order.get(block.chapter_id, 0),
            getattr(block, "order_index", 0) or 0,
            block.id,
        ),
    )
    if not all_blocks:
        return PendingWork(pending=[], skipped_blocks=0, all_blocks=[], translations={})

    translations_result = await session.execute(
        select(BlockTranslation).where(
            BlockTranslation.block_id.in_([block.id for block in all_blocks]),
            BlockTranslation.target_lang == target_lang,
            BlockTranslation.style == style,
        )
    )
    existing = {
        translation.block_id: translation
        for translation in translations_result.scalars().all()
    }
    reference_chapter_ids = {
        chapter.id
        for chapter in selected_chapters
        if skip_references and _chapter_is_references(chapter)
    }
    pending: list[Any] = []
    skipped = 0
    for block in all_blocks:
        if block.chapter_id in reference_chapter_ids:
            skipped += 1
            continue
        if not bool(getattr(block, "translatable", True)):
            skipped += 1
            continue
        translation = existing.get(block.id)
        if translation is not None and bool(translation.is_user_edited):
            if skip_user_edited:
                skipped += 1
                continue
            # Explicitly allowed to overwrite a human edit.
            pending.append(block)
            continue
        if (
            translation is not None
            and getattr(translation, "content_hash", None) == block.content_hash
        ):
            skipped += 1
            continue
        pending.append(block)
    translation_texts = {
        block_id: translation.translated_text
        for block_id, translation in existing.items()
        if translation.translated_text is not None
    }
    return PendingWork(
        pending=pending,
        skipped_blocks=skipped,
        all_blocks=all_blocks,
        translations=translation_texts,
    )


async def _job_is_cancelled(session: Any, job_id: int) -> bool:
    result = await session.execute(
        select(TranslationJob.status).where(TranslationJob.id == job_id)
    )
    status = result.scalars().first()
    return status == "cancelled"


async def _sleep_before_retry(attempt: int) -> None:
    await asyncio.sleep(_RATE_LIMIT_BACKOFF_SECONDS * (2**attempt))


async def _call_provider_with_rate_limit_retry(
    provider: Any, request: TranslationRequest
):
    for attempt in range(3):
        try:
            return await provider.translate_once(request)
        except TranslationRateLimitError:
            if attempt >= 2:
                raise
            logger.warning(
                "Translation provider rate limited (attempt %s/3); backing off",
                attempt + 1,
            )
            await _sleep_before_retry(attempt)
    raise TranslationRateLimitError("Translation provider rate limit retries exhausted")


def _context_pairs_for_block(
    block: Any, all_blocks: list[Any], translations: dict[int, str]
) -> list[tuple[str, str]]:
    previous = [
        candidate
        for candidate in all_blocks
        if candidate.chapter_id == block.chapter_id
        and candidate.id != block.id
        and (getattr(candidate, "order_index", 0) or 0)
        < (getattr(block, "order_index", 0) or 0)
        and candidate.id in translations
    ]
    previous.sort(
        key=lambda candidate: (
            getattr(candidate, "order_index", 0) or 0,
            candidate.id,
        )
    )
    return [
        (candidate.source_text, translations[candidate.id])
        for candidate in previous[-2:]
    ]


async def _translate_block_for_job(
    *,
    provider: Any,
    item: Any,
    block: Any,
    target_lang: str,
    style: str,
    space_terms: list[Any],
    book_terms: list[Any],
    context_pairs: list[tuple[str, str]],
):
    protector = PlaceholderProtector(provider.placeholder_mode)
    protected = protector.protect(block.source_text)
    request = TranslationRequest(
        text=protected.masked,
        source_lang=getattr(item, "source_lang", None) or "auto",
        target_lang=target_lang,
        style=style,
        glossary=match_glossary_terms(block.source_text, space_terms, book_terms),
        context_pairs=context_pairs,
    )
    result = await _call_provider_with_rate_limit_retry(provider, request)
    restored, missing = protector.restore(result.text, protected.mapping)
    if missing:
        logger.warning(
            "Background translation for block %s dropped placeholders %s; retrying once",
            block.id,
            missing,
        )
        result = await _call_provider_with_rate_limit_retry(provider, request)
        restored, missing = protector.restore(result.text, protected.mapping)
        if missing:
            raise TranslationProviderError(
                f"Placeholder protection failed for block {block.id}: {missing}"
            )
    if not restored.strip():
        raise TranslationProviderError("Translation provider returned empty text")
    return block, restored, result.model_name or provider.model_name


async def _run_translation_job(
    session: Any,
    job_id: int,
    *,
    provider: TranslationProvider | None = None,
    skip_references: bool = True,
    skip_user_edited: bool = True,
    task_id: str | None = None,
) -> bool:
    """Execute one persisted translation job on an already-open async session."""
    job_result = await session.execute(
        select(TranslationJob).where(TranslationJob.id == job_id)
    )
    job = job_result.scalars().first()
    if job is None:
        logger.warning("Translation job %s not found", job_id)
        return False
    if task_id is not None and job.celery_task_id and job.celery_task_id != task_id:
        logger.warning("Rejected stale translation execution for job %s", job_id)
        return False
    if job.status == "cancelled":
        return True
    if job.status in {"completed", "failed"}:
        return True

    async def transition(expected: str, status: str, **values) -> bool:
        previous_id = job.celery_task_id if expected == "queued" else task_id
        result = await session.execute(
            update(TranslationJob)
            .where(
                TranslationJob.id == job_id,
                TranslationJob.celery_task_id == previous_id,
                TranslationJob.status == expected,
            )
            .values(status=status, celery_task_id=task_id, **values)
            .execution_options(synchronize_session="fetch")
        )
        if result.rowcount != 1:
            await session.rollback()
            return False
        return True

    owned_provider = provider is None
    try:
        if task_id is not None:
            if not await transition("queued", "running", error_message=None):
                return False
        else:
            job.status = "running"
            job.error_message = None
        await session.commit()
        if provider is None:
            provider = get_translation_provider()

        item_result = await session.execute(
            select(ReaderItem).where(ReaderItem.id == job.reader_item_id)
        )
        item = item_result.scalars().first()
        if item is None:
            raise LookupError(f"Reader item {job.reader_item_id} not found")
        chapters_result = await session.execute(
            select(ReaderChapter)
            .where(ReaderChapter.reader_item_id == job.reader_item_id)
            .order_by(ReaderChapter.order_index, ReaderChapter.id)
        )
        chapters = list(chapters_result.scalars().all())
        work = await _collect_pending_work(
            session,
            item,
            chapters,
            job.chapter_id,
            job.target_lang,
            job.style,
            skip_references,
            skip_user_edited,
        )
        if task_id is not None and not await transition("running", "running"):
            return False
        job.total_blocks = len(work.pending)
        job.skipped_blocks = work.skipped_blocks
        if not work.pending:
            job.status = "completed"
        await session.commit()
        if not work.pending:
            return True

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

        semaphore = asyncio.Semaphore(config.TRANSLATION_MAX_CONCURRENCY)
        cancelled = False

        async def guarded_translate(block: Any):
            async with semaphore:
                return await _translate_block_for_job(
                    provider=provider,
                    item=item,
                    block=block,
                    target_lang=job.target_lang,
                    style=job.style,
                    space_terms=space_terms,
                    book_terms=book_terms,
                    context_pairs=_context_pairs_for_block(
                        block, work.all_blocks, work.translations
                    ),
                )

        for start in range(0, len(work.pending), _PROGRESS_BATCH_SIZE):
            if await _job_is_cancelled(session, job_id):
                cancelled = True
                break
            batch = work.pending[start : start + _PROGRESS_BATCH_SIZE]
            outcomes = await asyncio.gather(
                *(guarded_translate(block) for block in batch),
                return_exceptions=True,
            )
            if task_id is not None:
                # Lock the owned row only while storing this batch.
                if not await transition("running", "running"):
                    return False
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    logger.warning(
                        "Translation job %s block failed: %s", job_id, outcome
                    )
                    job.failed_blocks = (job.failed_blocks or 0) + 1
                    continue
                block, translated_text, model_name = outcome
                saved = await upsert_block_translation(
                    session,
                    block,
                    job.target_lang,
                    job.style,
                    translated_text,
                    provider.provider_name,
                    model_name,
                    is_user_edited=False,
                    overwrite_user_edited=not skip_user_edited,
                )
                job.completed_blocks = (job.completed_blocks or 0) + 1
                work.translations[block.id] = saved.translated_text
            await session.commit()

        if task_id is not None:
            if not await transition("running", "completed"):
                return False
            await session.commit()
            return True
        if not cancelled and await _job_is_cancelled(session, job_id):
            cancelled = True
        if cancelled:
            job.status = "cancelled"
            await session.commit()
            return True
        job.status = "completed"
        await session.commit()
        return True
    except Exception as exc:
        logger.exception("Translation job %s failed", job_id)
        try:
            await session.rollback()
            if task_id is not None:
                if await transition(
                    "running",
                    "failed",
                    error_message=(str(exc) or type(exc).__name__)[:4000],
                ):
                    await session.commit()
                return False
            refreshed_result = await session.execute(
                select(TranslationJob).where(TranslationJob.id == job_id)
            )
            refreshed = refreshed_result.scalars().first()
            if (
                refreshed is not None
                and refreshed.status != "cancelled"
                and (
                    task_id is None
                    or not refreshed.celery_task_id
                    or refreshed.celery_task_id == task_id
                )
            ):
                refreshed.status = "failed"
                refreshed.error_message = (str(exc) or type(exc).__name__)[:4000]
                await session.commit()
        except Exception:
            logger.exception(
                "Could not persist failed status for translation job %s", job_id
            )
        return False
    finally:
        if owned_provider and provider is not None:
            aclose = getattr(provider, "aclose", None)
            if callable(aclose):
                await aclose()


async def run_translation(
    job_id: int,
    skip_references: bool = True,
    skip_user_edited: bool = True,
    *,
    task_id: str,
) -> bool:
    """Execute one translation job in the worker's isolated event loop."""
    maker = get_celery_session_maker()
    try:
        async with maker() as session:
            return await _run_translation_job(
                session,
                job_id,
                skip_references=skip_references,
                skip_user_edited=skip_user_edited,
                task_id=task_id,
            )
    finally:
        await dispose_session_maker(maker)
