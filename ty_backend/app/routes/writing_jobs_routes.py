"""M3 REST surface for background book jobs and consistency reports."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import config
from app.db import (
    Book,
    BookChapter,
    BookConsistencyReport,
    BookJob,
    Permission,
    User,
    get_async_session,
    has_permission,
)
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    DispatchUnconfirmed,
    TaskDispatcher,
    get_task_dispatcher,
)
from app.schemas.writing import (
    BookJobCreate,
    BookJobRead,
    ConsistencyIssueUpdate,
    ConsistencyReportRead,
)
from app.services.task_recovery import (
    PENDING_RECEIPT,
    classify_task_receipt,
    settle_dispatch,
)
from app.services.writing.exporter.export_service import (
    list_available_export_formats,
    resolve_safe_export_path,
)
from app.services.writing.exporter.models import EXPORT_FORMATS
from app.services.writing.exporter.templates import normalize_export_preset
from app.users import current_active_user
from app.utils.rbac import check_permission, get_user_permissions

_READ_MESSAGE = "You don't have permission to read this book"
_UPDATE_MESSAGE = "You don't have permission to edit this book"
logger = logging.getLogger(__name__)

JOB_TYPES = frozenset(
    {"draft_chapter", "consistency_check", "bible_sync", "export_book"}
)
JOB_STATUSES = frozenset({"queued", "running", "completed", "failed", "cancelled"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
CHAPTER_REQUIRED_TYPES = frozenset({"draft_chapter"})
AI_JOB_TYPES = frozenset({"draft_chapter", "consistency_check", "bible_sync"})
EXPORT_MEDIA_TYPES = {
    "markdown_zip": "application/zip",
    "epub": "application/epub+zip",
    "pdf": "application/pdf",
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
}


async def _require_writing_enabled() -> None:
    if not config.WRITING_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing is disabled")


async def _require_writing_ai_enabled() -> None:
    if not config.WRITING_AI_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing AI is disabled")


async def _require_writing_export_enabled() -> None:
    if not config.WRITING_EXPORT_ENABLED:
        raise HTTPException(status_code=503, detail="Book export is disabled")


router = APIRouter(prefix="/books", tags=["book-jobs"])
writing_jobs_router = router


async def _load_book(session: AsyncSession, book_id: int) -> Book:
    result = await session.execute(select(Book).where(Book.id == book_id))
    book = result.scalar_one_or_none()
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


async def _load_book_with_permission(
    session: AsyncSession,
    user: User,
    book_id: int,
    permission: Permission,
    message: str,
) -> Book:
    book = await _load_book(session, book_id)
    await check_permission(
        session,
        user,
        book.search_space_id,
        permission.value,
        message,
    )
    return book


async def _load_chapter(
    session: AsyncSession, book: Book, chapter_id: int
) -> BookChapter:
    chapter = await session.get(BookChapter, int(chapter_id))
    if chapter is None or int(chapter.book_id) != int(book.id):
        raise HTTPException(status_code=404, detail="Chapter not found")
    return chapter


async def _load_job(session: AsyncSession, book: Book, job_id: int) -> BookJob:
    result = await session.execute(
        select(BookJob).where(
            BookJob.id == job_id,
            BookJob.book_id == book.id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def _load_report(
    session: AsyncSession, book: Book, report_id: int
) -> BookConsistencyReport:
    result = await session.execute(
        select(BookConsistencyReport).where(
            BookConsistencyReport.id == report_id,
            BookConsistencyReport.book_id == book.id,
        )
    )
    report = result.scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return report


@router.post(
    "/{book_id}/jobs",
    response_model=BookJobRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_book_job(
    book_id: int,
    payload: BookJobCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    job_type = payload.job_type
    if job_type not in JOB_TYPES:
        raise HTTPException(status_code=400, detail="Unknown job type")
    # Export-only installs keep working with the AI switch off, and vice versa.
    if job_type == "export_book":
        await _require_writing_export_enabled()
        params = dict(payload.params or {})
        export_format = str(
            params.get("format") or params.get("export_format") or "markdown_zip"
        ).lower()
        if export_format not in EXPORT_FORMATS:
            raise HTTPException(
                status_code=400, detail=f"Unknown export format: {export_format}"
            )
        if export_format not in list_available_export_formats():
            raise HTTPException(
                status_code=503,
                detail=f"Export format {export_format!r} is not available on this host",
            )
        preset_keys = {
            "template_id",
            "font_family",
            "font_size_pt",
            "line_height",
            "header_text",
            "footer_style",
            "chapter_heading_style",
        }
        preset_overrides = {
            k: params[k] for k in preset_keys if k in params and params[k] is not None
        }
        if preset_overrides:
            try:
                normalize_export_preset(preset_overrides, strict=True)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    elif job_type in AI_JOB_TYPES:
        await _require_writing_ai_enabled()

    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )

    chapter_id = payload.chapter_id
    if job_type in CHAPTER_REQUIRED_TYPES and chapter_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"{job_type} requires chapter_id",
        )
    if chapter_id is not None:
        await _load_chapter(session, book, chapter_id)

    execution_id = str(uuid4())
    job = BookJob(
        search_space_id=book.search_space_id,
        book_id=book.id,
        chapter_id=chapter_id,
        job_type=job_type,
        status="queued",
        params=dict(payload.params or {}),
        progress_current=0,
        progress_total=0,
        progress_message="等待后台执行",
        created_by_id=user.id,
        celery_task_id=execution_id,
        error_message=PENDING_RECEIPT,
    )
    session.add(job)

    return await _dispatch_book_job(session, job, dispatcher)


@router.post(
    "/{book_id}/jobs/{job_id}/retry",
    response_model=BookJobRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def retry_book_job(
    book_id: int,
    job_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
    confirm_duplicate_cost: bool = False,
):
    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    job = await _load_job(session, book, job_id)
    reconcile = (
        isinstance(dispatcher, LocalTaskDispatcher)
        and job.status == "pending_reconcile"
    )
    if not reconcile and (
        job.status != "failed" or job.error_message != "Failed to enqueue job"
    ):
        raise HTTPException(status_code=409, detail="Job is not safe to retry")
    if job.job_type == "export_book":
        await _require_writing_export_enabled()
    else:
        await _require_writing_ai_enabled()
    if job.chapter_id is not None:
        await _load_chapter(session, book, job.chapter_id)
    if reconcile:
        if not confirm_duplicate_cost or not await dispatcher.retry_job(
            session, job, "writing.run_book_job"
        ):
            raise HTTPException(
                status_code=409,
                detail="Verify task and confirm possible duplicate charges",
            )
        return BookJobRead.model_validate(job)
    result = await session.execute(
        update(BookJob)
        .where(
            BookJob.id == job.id,
            BookJob.book_id == book.id,
            BookJob.celery_task_id == job.celery_task_id,
            BookJob.status == "failed",
            BookJob.error_message == "Failed to enqueue job",
        )
        .values(
            status="queued",
            celery_task_id=str(uuid4()),
            error_message=PENDING_RECEIPT,
            progress_message="等待后台执行",
        )
        .execution_options(synchronize_session="fetch")
    )
    if result.rowcount != 1:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Job already retried")
    return await _dispatch_book_job(session, job, dispatcher)


async def _dispatch_book_job(session, job, dispatcher):
    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    if isinstance(dispatcher, LocalTaskDispatcher):
        await session.flush()
        job.error_message = None
        await dispatcher.enqueue(
            session, "writing.run_book_job", (job.id,), {}, task_id=job.celery_task_id
        )
        await session.commit()
        await session.refresh(job)
        return BookJobRead.model_validate(job)
    await session.commit()
    await session.refresh(job)
    execution_id = job.celery_task_id
    try:
        submitted_id = await dispatcher.submit(
            "writing.run_book_job", (job.id,), {}, task_id=execution_id
        )
        if submitted_id != execution_id:
            raise DispatchUnconfirmed("Unexpected task execution ID")
    except (DispatchUnconfirmed, TimeoutError):
        # The worker may already have claimed the job. Never issue a new ID here.
        await session.refresh(job)
    except Exception as exc:
        logger.warning("Dispatch failed for job %s (%s)", job.id, type(exc).__name__)
        if await settle_dispatch(session, job, failure="Failed to enqueue job"):
            raise HTTPException(
                status_code=503, detail="Failed to enqueue job"
            ) from None
    else:
        await settle_dispatch(session, job)
    return BookJobRead.model_validate(job)


@router.get(
    "/{book_id}/exports/{job_id}/download",
    dependencies=[
        Depends(_require_writing_enabled),
        Depends(_require_writing_export_enabled),
    ],
)
async def download_book_export(
    book_id: int,
    job_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    job = await _load_job(session, book, job_id)
    if job.job_type != "export_book":
        raise HTTPException(status_code=404, detail="Export job not found")
    if job.status != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Export job is {job.status}, not completed",
        )
    if not job.artifact_path:
        raise HTTPException(status_code=404, detail="Export artifact not found")
    try:
        artifact = resolve_safe_export_path(
            job.artifact_path,
            space_id=int(book.search_space_id),
            book_id=int(book.id),
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(
            status_code=403, detail="Invalid export artifact path"
        ) from exc

    payload = job.result_payload if isinstance(job.result_payload, dict) else {}
    filename = str(payload.get("filename") or Path(artifact).name)
    media_type = EXPORT_MEDIA_TYPES.get(
        str(payload.get("format") or ""), "application/octet-stream"
    )
    return FileResponse(
        path=artifact,
        media_type=media_type,
        filename=filename,
    )


@router.get(
    "/{book_id}/jobs",
    response_model=list[BookJobRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_book_jobs(
    book_id: int,
    status: str | None = Query(default=None),
    job_type: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    filters = [BookJob.book_id == book.id]
    if status is not None:
        if status not in JOB_STATUSES:
            raise HTTPException(status_code=400, detail="Unknown job status")
        filters.append(BookJob.status == status)
    if job_type is not None:
        if job_type not in JOB_TYPES:
            raise HTTPException(status_code=400, detail="Unknown job type")
        filters.append(BookJob.job_type == job_type)

    result = await session.execute(
        select(BookJob)
        .where(*filters)
        .order_by(BookJob.created_at.desc(), BookJob.id.desc())
        .limit(limit)
    )
    now = datetime.now(UTC)
    can_update = config.is_local and has_permission(
        await get_user_permissions(session, user.id, book.search_space_id),
        Permission.DOCUMENTS_UPDATE.value,
    )
    responses: list[BookJobRead] = []
    for job in result.scalars().all():
        response = BookJobRead.model_validate(job)
        response.can_retry_paid = (
            can_update
            and job.status == "pending_reconcile"
            and bool(job.celery_task_id)
        )
        created = job.updated_at or job.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        age = max(0.0, (now - created).total_seconds()) if created is not None else 0.0
        error = str(job.error_message or "").lower()
        decision = classify_task_receipt(
            job.status,
            execution_id=job.celery_task_id,
            confirmed=job.error_message != PENDING_RECEIPT,
            business_status=(
                job.status
                if job.status in {"completed", "running", "cancelled"}
                else None
            ),
            age_seconds=age,
            retryable_error=error == "failed to enqueue job",
        )
        if decision.state in {"pending_reconcile", "retryable"}:
            response.status = decision.state
        responses.append(response)
    return responses


@router.post(
    "/{book_id}/jobs/{job_id}/cancel",
    response_model=BookJobRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def cancel_book_job(
    book_id: int,
    job_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    job = await _load_job(session, book, job_id)
    if job.status in TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Job is already {job.status}",
        )
    result = await session.execute(
        update(BookJob)
        .where(
            BookJob.id == job.id,
            BookJob.celery_task_id == job.celery_task_id,
            BookJob.status.in_(("queued", "running")),
        )
        .values(status="cancelled", progress_message="已取消")
        .execution_options(synchronize_session="fetch")
    )
    if result.rowcount != 1:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Job changed before cancellation")
    await session.commit()

    if job.celery_task_id:
        try:
            # The worker may already be gone; the DB status is authoritative.
            await dispatcher.revoke(job.celery_task_id, terminate=True)
        except DispatchUnavailable:
            logger.warning(
                "Book job %s cancelled; execution service unavailable", job.id
            )
    return BookJobRead.model_validate(job)


@router.get(
    "/{book_id}/consistency-reports",
    response_model=list[ConsistencyReportRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_consistency_reports(
    book_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    result = await session.execute(
        select(BookConsistencyReport)
        .where(BookConsistencyReport.book_id == book.id)
        .order_by(
            BookConsistencyReport.created_at.desc(),
            BookConsistencyReport.id.desc(),
        )
        .limit(limit)
    )
    return [
        ConsistencyReportRead.model_validate(report)
        for report in result.scalars().all()
    ]


@router.patch(
    "/{book_id}/consistency-reports/{report_id}/issues/{issue_id}",
    response_model=ConsistencyReportRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def update_consistency_issue(
    book_id: int,
    report_id: int,
    issue_id: str,
    payload: ConsistencyIssueUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    report = await _load_report(session, book, report_id)
    issues = list(report.issues or [])
    found = False
    updated_issues = []
    for issue in issues:
        if isinstance(issue, dict) and str(issue.get("id")) == str(issue_id):
            changed = dict(issue)
            changed["resolved"] = bool(payload.resolved)
            updated_issues.append(changed)
            found = True
        else:
            updated_issues.append(issue)
    if not found:
        raise HTTPException(status_code=404, detail="Issue not found")

    # JSONB needs an explicit new list/flag to be marked dirty and written back.
    report.issues = updated_issues
    flag_modified(report, "issues")
    await session.commit()
    return ConsistencyReportRead.model_validate(report)
