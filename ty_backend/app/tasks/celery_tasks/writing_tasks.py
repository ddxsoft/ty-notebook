"""Celery tasks for the v0.4.0 book writing studio (M3-3b).

The worker mirrors ``translation_tasks``: a dedicated event loop, short-lived
sessions for progress/cancellation polling, and a job row that is never
overwritten from ``cancelled`` back to ``completed``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from app.celery_app import celery_app
from app.db import Book, BookChapter, BookJob
from app.services.writing.bible_sync_service import run_bible_sync
from app.services.writing.chapter_draft_service import (
    ChapterDraftCancelledError,
    run_chapter_draft,
)
from app.services.writing.consistency_service import run_consistency_check
from app.tasks.celery_tasks.document_tasks import get_celery_session_maker

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
AI_JOB_TYPES = frozenset({"draft_chapter", "consistency_check", "bible_sync"})


async def _job_status(session_maker: Any, job_id: int) -> str | None:
    async with session_maker() as session:
        result = await session.execute(
            select(BookJob.status).where(BookJob.id == job_id)
        )
        return result.scalars().first()


async def _update_progress(
    session_maker: Any,
    job_id: int,
    current: int,
    total: int,
    message: str | None,
) -> None:
    async with session_maker() as session:
        job = await session.get(BookJob, job_id)
        if job is None or job.status in TERMINAL_STATUSES:
            return
        job.progress_current = max(0, int(current))
        job.progress_total = max(0, int(total))
        job.progress_message = str(message)[:500] if message else None
        await session.commit()


async def _finish_job(
    session_maker: Any,
    job_id: int,
    status: str,
    *,
    result_payload: dict[str, Any] | None = None,
    message: str | None = None,
    error_message: str | None = None,
    progress_current: int | None = None,
    progress_total: int | None = None,
) -> None:
    async with session_maker() as session:
        job = await session.get(BookJob, job_id)
        if job is None:
            return
        # Never resurrect a job the author cancelled while it was running.
        if job.status == "cancelled" and status != "cancelled":
            return
        job.status = status
        if result_payload is not None:
            job.result_payload = result_payload
        if message is not None:
            job.progress_message = str(message)[:500]
        if error_message is not None:
            job.error_message = str(error_message)[:4000]
        if progress_current is not None:
            job.progress_current = max(0, int(progress_current))
        if progress_total is not None:
            job.progress_total = max(0, int(progress_total))
        await session.commit()


async def _execute_book_job(
    job_id: int,
    session_maker: Any | None = None,
) -> bool:
    """Run one book job to completion, cancellation or failure."""
    maker = session_maker or get_celery_session_maker()

    async with maker() as session:
        job = await session.get(BookJob, job_id)
        if job is None:
            return False
        if job.status == "cancelled":
            return True
        book = await session.get(Book, int(job.book_id))
        if book is None:
            await _finish_job(
                maker,
                job_id,
                "failed",
                error_message=f"Book {job.book_id} no longer exists",
            )
            return False
        job.status = "running"
        job.progress_current = 0
        job.progress_total = 0
        job.progress_message = "任务已开始"
        await session.commit()

        job_type = str(job.job_type)
        chapter_id = job.chapter_id
        params = job.params if isinstance(job.params, dict) else {}
        chapter: BookChapter | None = None
        if chapter_id is not None:
            chapter = await session.get(BookChapter, int(chapter_id))
            if chapter is not None and int(chapter.book_id) != int(book.id):
                chapter = None

    async def progress_callback(
        current: int, total: int, message: str | None = None
    ) -> None:
        await _update_progress(maker, job_id, current, total, message)

    async def is_cancelled() -> bool:
        return await _job_status(maker, job_id) == "cancelled"

    try:
        async with maker() as session:
            if job_type == "draft_chapter":
                if chapter is None:
                    raise ValueError("draft_chapter job has no chapter")
                proposal = await run_chapter_draft(
                    session,
                    book=book,
                    chapter=chapter,
                    beat_ids=params.get("beat_ids"),
                    job_id=job_id,
                    progress_callback=progress_callback,
                    is_cancelled=is_cancelled,
                )
                if proposal is None:
                    await _finish_job(maker, job_id, "cancelled", message="任务已取消")
                    return True
                payload = {"proposal_id": int(proposal.id)}
                await _finish_job(
                    maker,
                    job_id,
                    "completed",
                    result_payload=payload,
                    message="起草完成，已生成待审提案",
                    progress_current=1,
                    progress_total=1,
                )
                return True

            if job_type == "consistency_check":
                scope = str(params.get("scope") or "chapter")
                chapter_ids = params.get("chapter_ids")
                if not isinstance(chapter_ids, list):
                    chapter_ids = [int(chapter_id)] if chapter_id is not None else None
                report = await run_consistency_check(
                    session,
                    book=book,
                    scope=scope,
                    chapter_ids=chapter_ids,
                    job_id=job_id,
                    auto_propose_fixes=bool(params.get("auto_propose_fixes")),
                    progress_callback=progress_callback,
                    is_cancelled=is_cancelled,
                )
                if report is None:
                    await _finish_job(maker, job_id, "cancelled", message="任务已取消")
                    return True
                await _finish_job(
                    maker,
                    job_id,
                    "completed",
                    result_payload={"report_id": int(report.id)},
                    message="一致性体检完成",
                    progress_current=3,
                    progress_total=3,
                )
                return True

            if job_type == "bible_sync":
                chapter_ids = params.get("chapter_ids")
                if not isinstance(chapter_ids, list):
                    chapter_ids = [int(chapter_id)] if chapter_id is not None else None
                proposals = await run_bible_sync(
                    session,
                    book=book,
                    chapter_ids=chapter_ids,
                    job_id=job_id,
                    progress_callback=progress_callback,
                    is_cancelled=is_cancelled,
                )
                if await is_cancelled():
                    await _finish_job(maker, job_id, "cancelled", message="任务已取消")
                    return True
                await _finish_job(
                    maker,
                    job_id,
                    "completed",
                    result_payload={
                        "proposal_ids": [int(item.id) for item in proposals]
                    },
                    message="真相库同步完成",
                    progress_current=3,
                    progress_total=3,
                )
                return True

            if job_type == "export_book":
                # Reserved for M4: keep the row visible without pretending work.
                await _finish_job(
                    maker,
                    job_id,
                    "failed",
                    error_message="export_book is not available before M4",
                )
                return False

            await _finish_job(
                maker,
                job_id,
                "failed",
                error_message=f"Unknown job type: {job_type}",
            )
            return False
    except ChapterDraftCancelledError:
        await _finish_job(maker, job_id, "cancelled", message="任务已取消")
        return True
    except Exception as exc:
        logger.exception("Book job %s failed", job_id)
        if await _job_status(maker, job_id) == "cancelled":
            return True
        await _finish_job(
            maker,
            job_id,
            "failed",
            error_message=(str(exc) or type(exc).__name__),
        )
        return False


@celery_app.task(name="writing.run_book_job", bind=True)
def run_book_job_task(self, job_id: int) -> bool:
    """Run a book job in a fresh Celery-compatible event loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(_execute_book_job(job_id))
    finally:
        loop.close()


__all__ = [
    "AI_JOB_TYPES",
    "TERMINAL_STATUSES",
    "_execute_book_job",
    "_finish_job",
    "_job_status",
    "run_book_job_task",
]
