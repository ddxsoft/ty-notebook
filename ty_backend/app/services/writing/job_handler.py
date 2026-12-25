"""Celery tasks for the v0.4.0 book writing studio (M3-3b).

The worker mirrors ``translation_tasks``: a dedicated event loop, short-lived
sessions for progress/cancellation polling, and a job row that is never
overwritten from ``cancelled`` back to ``completed``.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import update

from app.db import Book, BookChapter, BookJob
from app.infrastructure.database.engine import (
    dispose_session_maker,
    make_task_session_maker,
)
from app.infrastructure.database.write_retry import run_short_write
from app.services.writing.bible_sync_service import run_bible_sync
from app.services.writing.chapter_draft_service import (
    ChapterDraftCancelledError,
    run_chapter_draft,
)
from app.services.writing.consistency_service import run_consistency_check
from app.services.writing.exporter.export_service import (
    ExportCancelledError,
    run_book_export,
)
from app.services.writing.exporter.models import PDF_PAGE_SIZES, ExportOptions
from app.services.writing.exporter.templates import options_from_preset

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
AI_JOB_TYPES = frozenset({"draft_chapter", "consistency_check", "bible_sync"})
EXPORT_JOB_TYPES = frozenset({"export_book"})
_CITATION_MODES = frozenset({"endnotes", "chapter_notes", "inline"})


def _export_options_from_params(
    params: dict[str, Any],
    *,
    book_cover_config: dict[str, Any] | None = None,
    book_type: str | None = None,
) -> ExportOptions:
    """Translate a queued job's JSON params into validated export options."""
    raw_statuses = params.get("include_statuses")
    include_statuses = (
        tuple(str(item) for item in raw_statuses)
        if isinstance(raw_statuses, list) and raw_statuses
        else None
    )
    citation_mode = str(params.get("citation_mode") or "endnotes").lower()
    if citation_mode not in _CITATION_MODES:
        citation_mode = "endnotes"
    page_size = str(params.get("pdf_page_size") or "A4")
    if page_size not in PDF_PAGE_SIZES:
        page_size = "A4"
    base = ExportOptions(
        include_statuses=include_statuses,
        auto_number_chapters=bool(params.get("auto_number_chapters", True)),
        normalize_typography=bool(params.get("normalize_typography", True)),
        normalize_punctuation=bool(params.get("normalize_punctuation", False)),
        citation_mode=citation_mode,  # type: ignore[arg-type]
        pdf_page_size=page_size,  # type: ignore[arg-type]
        include_cover=bool(params.get("include_cover", True)),
        include_toc=bool(params.get("include_toc", True)),
        create_export_snapshot=bool(params.get("create_export_snapshot", False)),
    )
    saved_preset = (
        book_cover_config.get("export_preset")
        if isinstance(book_cover_config, dict)
        and isinstance(book_cover_config.get("export_preset"), dict)
        else {}
    )
    merged_preset = dict(saved_preset)
    for key in (
        "template_id",
        "font_family",
        "font_size_pt",
        "line_height",
        "header_text",
        "footer_style",
        "chapter_heading_style",
    ):
        if key in params and params[key] is not None:
            merged_preset[key] = params[key]
    return options_from_preset(merged_preset, base=base, book_type=book_type)


async def _job_status(
    session_maker: Any, job_id: int, *, task_id: str | None = None
) -> str | None:
    async with session_maker() as session:
        job = await session.get(BookJob, job_id)
        if job is None:
            return None
        if task_id is not None and job.celery_task_id != task_id:
            return "superseded"
        return job.status


def _running_job(job_id: int, task_id: str | None):
    return update(BookJob).where(
        BookJob.id == job_id,
        BookJob.celery_task_id == task_id,
        BookJob.status == "running",
    )


async def _update_progress(
    session_maker: Any,
    job_id: int,
    current: int,
    total: int,
    message: str | None,
    task_id: str | None = None,
) -> None:
    async def operation(session) -> None:
        await session.execute(
            _running_job(job_id, task_id).values(
                progress_current=max(0, int(current)),
                progress_total=max(0, int(total)),
                progress_message=str(message)[:500] if message else None,
            )
        )

    await run_short_write(session_maker, operation, max_attempts=2)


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
    artifact_path: str | None = None,
    task_id: str | None = None,
) -> None:
    values = {
        "result_payload": result_payload,
        "progress_message": str(message)[:500] if message is not None else None,
        "error_message": str(error_message)[:4000]
        if error_message is not None
        else None,
        "progress_current": max(0, int(progress_current))
        if progress_current is not None
        else None,
        "progress_total": max(0, int(progress_total))
        if progress_total is not None
        else None,
        "artifact_path": str(artifact_path)[:500]
        if artifact_path is not None
        else None,
    }

    async def operation(session) -> None:
        await session.execute(
            _running_job(job_id, task_id).values(
                status=status,
                **{key: value for key, value in values.items() if value is not None},
            )
        )

    await run_short_write(session_maker, operation, max_attempts=2)


async def _execute_book_job(
    job_id: int,
    session_maker: Any | None = None,
    *,
    task_id: str | None = None,
) -> bool:
    """Run one book job to completion, cancellation or failure."""
    maker = session_maker or make_task_session_maker()

    async with maker() as session:
        job = await session.get(BookJob, job_id)
        if job is None:
            return False
        if task_id is not None and job.celery_task_id != task_id:
            logger.warning("Rejected book job %s for stale execution ID", job_id)
            return False
        if job.status == "cancelled":
            return True
        if task_id is not None:
            claimed = await session.execute(
                update(BookJob)
                .where(
                    BookJob.id == job_id,
                    BookJob.celery_task_id == task_id,
                    BookJob.status == "queued",
                )
                .values(
                    status="running",
                    error_message=None,
                    progress_current=0,
                    progress_total=0,
                    progress_message="任务已开始",
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            if claimed.rowcount != 1:
                await session.refresh(job)
                if job.status == "cancelled":
                    return True
                logger.warning("Rejected duplicate or superseded book job %s", job_id)
                return False
            await session.refresh(job)
        book = await session.get(Book, int(job.book_id))
        if book is None:
            await _finish_job(
                maker,
                job_id,
                "failed",
                error_message=f"Book {job.book_id} no longer exists",
                task_id=task_id,
            )
            return False
        if task_id is None:
            job.status = "running"
            job.progress_current = 0
            job.progress_total = 0
            job.progress_message = "任务已开始"
            await session.commit()

        job_type = str(job.job_type)
        chapter_id = job.chapter_id
        params = job.params if isinstance(job.params, dict) else {}
        created_by_id = job.created_by_id
        chapter: BookChapter | None = None
        if chapter_id is not None:
            chapter = await session.get(BookChapter, int(chapter_id))
            if chapter is not None and int(chapter.book_id) != int(book.id):
                chapter = None

    async def finish(*args, **kwargs):
        return await _finish_job(*args, task_id=task_id, **kwargs)

    async def progress_callback(
        current: int, total: int, message: str | None = None
    ) -> None:
        await _update_progress(maker, job_id, current, total, message, task_id=task_id)

    async def is_cancelled() -> bool:
        return await _job_status(maker, job_id, task_id=task_id) == "cancelled"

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
                    await finish(maker, job_id, "cancelled", message="任务已取消")
                    return True
                payload = {"proposal_id": int(proposal.id)}
                await finish(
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
                    await finish(maker, job_id, "cancelled", message="任务已取消")
                    return True
                await finish(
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
                    await finish(maker, job_id, "cancelled", message="任务已取消")
                    return True
                await finish(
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
                export_format = str(
                    params.get("format")
                    or params.get("export_format")
                    or "markdown_zip"
                ).lower()
                artifact = await run_book_export(
                    session,
                    book=book,
                    export_format=export_format,
                    options=_export_options_from_params(
                        params,
                        book_cover_config=book.cover_config,
                        book_type=book.book_type,
                    ),
                    user_id=created_by_id,
                    progress_callback=progress_callback,
                    is_cancelled=is_cancelled,
                )
                await finish(
                    maker,
                    job_id,
                    "completed",
                    result_payload={
                        "filename": artifact.filename,
                        "size_bytes": artifact.size_bytes,
                        "format": artifact.export_format,
                        "path": artifact.relative_path,
                    },
                    message="导出完成",
                    progress_current=3,
                    progress_total=3,
                    artifact_path=artifact.relative_path,
                )
                return True

            await finish(
                maker,
                job_id,
                "failed",
                error_message=f"Unknown job type: {job_type}",
            )
            return False
    except ChapterDraftCancelledError:
        await finish(maker, job_id, "cancelled", message="任务已取消")
        return True
    except ExportCancelledError:
        await finish(maker, job_id, "cancelled", message="任务已取消")
        return True
    except Exception as exc:
        logger.exception("Book job %s failed", job_id)
        if await _job_status(maker, job_id, task_id=task_id) == "cancelled":
            return True
        await finish(
            maker,
            job_id,
            "failed",
            error_message=(str(exc) or type(exc).__name__),
        )
        return False


async def _run_book_job_with_owned_engine(
    job_id: int, *, task_id: str | None = None
) -> bool:
    """任务入口自建引擎，并保证退出时释放。"""
    maker = make_task_session_maker()
    try:
        return await _execute_book_job(job_id, session_maker=maker, task_id=task_id)
    finally:
        await dispose_session_maker(maker)
