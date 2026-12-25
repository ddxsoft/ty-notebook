"""Reader translation SSE, manual proofreading, and glossary routes."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import (
    Permission,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    TranslationJob,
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
from app.schemas.translation import (
    BlockTranslationRead,
    GlossaryTermCreate,
    GlossaryTermRead,
    SaveBlockTranslationRequest,
    TranslateStreamRequest,
    TranslationJobCreateRequest,
    TranslationJobEstimate,
    TranslationJobRead,
    TranslationStatusResponse,
)
from app.services.task_recovery import (
    PENDING_RECEIPT,
    classify_task_receipt,
    settle_dispatch,
)
from app.services.translation.base import TranslationConfigError
from app.services.translation.factory import (
    get_translation_provider,
    get_translation_status,
)
from app.services.translation.service import (
    stream_translate_blocks,
    upsert_block_translation,
)
from app.services.translation_job import _collect_pending_work
from app.users import current_active_user
from app.utils.rbac import check_permission, get_user_permissions

logger = logging.getLogger(__name__)


async def _require_reader_enabled() -> None:
    if not config.READER_ENABLED:
        raise HTTPException(status_code=503, detail="Reader is disabled")


router = APIRouter(
    prefix="/reader",
    tags=["translation"],
    dependencies=[Depends(_require_reader_enabled)],
)

_READ_MESSAGE = "You don't have permission to read this reader item"
_UPDATE_MESSAGE = "You don't have permission to update this reader item"
_GLOSSARY_READ_MESSAGE = "You don't have permission to read glossary terms"
_GLOSSARY_WRITE_MESSAGE = "You don't have permission to manage glossary terms"


async def _require_translation_enabled() -> None:
    if not config.TRANSLATION_ENABLED:
        raise HTTPException(status_code=503, detail="Translation is disabled")


async def _load_item(session: AsyncSession, item_id: int) -> ReaderItem:
    result = await session.execute(select(ReaderItem).where(ReaderItem.id == item_id))
    item = result.scalars().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Reader item not found")
    return item


async def _load_item_in_space(
    session: AsyncSession, item_id: int, search_space_id: int
) -> ReaderItem:
    item = await _load_item(session, item_id)
    if item.search_space_id != search_space_id:
        raise HTTPException(
            status_code=403,
            detail="Reader item does not belong to the supplied search space",
        )
    return item


def _format_sse(event: dict[str, Any]) -> str:
    name = str(event.get("event") or "message")
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
    return f"event: {name}\ndata: {payload}\n\n"


@router.get("/translation/status", response_model=TranslationStatusResponse)
async def get_reader_translation_status(
    user: User = Depends(current_active_user),
):
    """Report the active provider/model and readiness even while disabled."""
    return TranslationStatusResponse(**get_translation_status())


@router.post("/items/{item_id}/chapters/{chapter_id}/translate-stream")
async def translate_chapter_stream(
    item_id: int,
    chapter_id: int,
    payload: TranslateStreamRequest,
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Stream viewport-priority translations as server-sent events."""
    await _require_translation_enabled()
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    if len(payload.block_ids) > config.TRANSLATION_BATCH_MAX_BLOCKS:
        raise HTTPException(
            status_code=422,
            detail=(
                "block_ids exceeds TRANSLATION_BATCH_MAX_BLOCKS "
                f"({config.TRANSLATION_BATCH_MAX_BLOCKS})"
            ),
        )
    chapter_result = await session.execute(
        select(ReaderChapter).where(
            ReaderChapter.id == chapter_id,
            ReaderChapter.reader_item_id == item_id,
        )
    )
    chapter = chapter_result.scalars().first()
    if chapter is None:
        raise HTTPException(status_code=404, detail="Reader chapter not found")

    requested_ids = list(dict.fromkeys(payload.block_ids))
    blocks_result = await session.execute(
        select(ReaderBlock).where(
            ReaderBlock.id.in_(requested_ids),
            ReaderBlock.reader_item_id == item_id,
            ReaderBlock.chapter_id == chapter_id,
        )
    )
    blocks = list(blocks_result.scalars().all())
    if len(blocks) != len(requested_ids):
        raise HTTPException(
            status_code=400,
            detail="Every block_id must belong to the requested reader chapter",
        )
    try:
        provider = get_translation_provider()
    except TranslationConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    async def event_stream():
        try:
            async for event in stream_translate_blocks(
                session,
                item,
                chapter,
                blocks,
                payload.target_lang,
                payload.style,
                payload.force,
                provider,
                request.is_disconnected,
            ):
                yield _format_sse(event)
        except asyncio.CancelledError:
            logger.info(
                "Translation stream cancelled for item=%s chapter=%s",
                item_id,
                chapter_id,
            )
            raise
        except Exception:
            logger.exception(
                "Translation stream failed unexpectedly for item=%s chapter=%s",
                item_id,
                chapter_id,
            )
            yield _format_sse(
                {
                    "event": "stream_done",
                    "error": "Translation stream terminated unexpectedly",
                }
            )
        finally:
            aclose = getattr(provider, "aclose", None)
            if callable(aclose):
                await aclose()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.put("/blocks/{block_id}/translation", response_model=BlockTranslationRead)
async def save_block_translation(
    block_id: int,
    payload: SaveBlockTranslationRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Save human proofreading and lock the paragraph against automatic overrides."""
    await _require_translation_enabled()
    block_result = await session.execute(
        select(ReaderBlock).where(ReaderBlock.id == block_id)
    )
    block = block_result.scalars().first()
    if block is None:
        raise HTTPException(status_code=404, detail="Reader block not found")
    item = await _load_item(session, block.reader_item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _UPDATE_MESSAGE,
    )
    saved = await upsert_block_translation(
        session,
        block,
        payload.target_lang,
        payload.style,
        payload.translated_text,
        "user",
        "manual",
        is_user_edited=True,
        overwrite_user_edited=False,
    )
    await session.commit()
    return BlockTranslationRead.model_validate(saved)


@router.post(
    "/items/{item_id}/translate-jobs",
    response_model=TranslationJobRead | TranslationJobEstimate,
)
async def create_translation_job(
    item_id: int,
    payload: TranslationJobCreateRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    """Estimate or enqueue a background chapter/book pre-translation job."""
    await _require_translation_enabled()
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _UPDATE_MESSAGE,
    )
    chapters_result = await session.execute(
        select(ReaderChapter)
        .where(ReaderChapter.reader_item_id == item_id)
        .order_by(ReaderChapter.order_index, ReaderChapter.id)
    )
    chapters = list(chapters_result.scalars().all())
    if payload.chapter_id is not None and not any(
        chapter.id == payload.chapter_id for chapter in chapters
    ):
        raise HTTPException(status_code=404, detail="Reader chapter not found")

    if not payload.dry_run:
        active_states = ("queued", "running")
        if config.is_local:
            active_states += ("pending_reconcile",)
        active_statement = select(TranslationJob).where(
            TranslationJob.reader_item_id == item_id,
            TranslationJob.target_lang == payload.target_lang,
            TranslationJob.style == payload.style,
            TranslationJob.status.in_(active_states),
        )
        if payload.chapter_id is None:
            active_statement = active_statement.where(
                TranslationJob.chapter_id.is_(None)
            )
        else:
            active_statement = active_statement.where(
                TranslationJob.chapter_id == payload.chapter_id
            )
        active_result = await session.execute(active_statement)
        active_job = active_result.scalars().first()
        if active_job is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": (
                        "Verify the interrupted translation before retrying"
                        if active_job.status == "pending_reconcile"
                        else "An equivalent pre-translation job is already active"
                    ),
                    "job_id": active_job.id,
                },
            )

    work = await _collect_pending_work(
        session,
        item,
        chapters,
        payload.chapter_id,
        payload.target_lang,
        payload.style,
        payload.skip_references,
        payload.skip_user_edited,
    )
    if payload.dry_run:
        return TranslationJobEstimate(
            total_blocks=len(work.pending),
            estimated_chars=work.estimated_chars,
        )

    task_id = str(uuid4())
    job = TranslationJob(
        search_space_id=item.search_space_id,
        reader_item_id=item_id,
        chapter_id=payload.chapter_id,
        target_lang=payload.target_lang,
        style=payload.style,
        status="queued",
        total_blocks=len(work.pending),
        completed_blocks=0,
        skipped_blocks=work.skipped_blocks,
        failed_blocks=0,
        created_by_id=getattr(user, "id", None),
        celery_task_id=task_id,
        error_message=PENDING_RECEIPT,
    )
    session.add(job)
    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    local = isinstance(dispatcher, LocalTaskDispatcher)
    if local:
        await session.flush()
    else:
        await session.commit()
    dispatch_kwargs = {}
    if not (payload.skip_references and payload.skip_user_edited):
        dispatch_kwargs = {
            "skip_references": payload.skip_references,
            "skip_user_edited": payload.skip_user_edited,
        }
    if local:
        job.error_message = None
        await dispatcher.enqueue(
            session,
            "translate_reader_item_task",
            (job.id,),
            dispatch_kwargs,
            task_id=task_id,
        )
        await session.commit()
        await session.refresh(job)
        response = TranslationJobRead.model_validate(job)
        response.estimated_chars = work.estimated_chars
        return response
    try:
        execution_id = await dispatcher.submit(
            "translate_reader_item_task",
            (job.id,),
            dispatch_kwargs,
            task_id=task_id,
        )
        if execution_id != task_id:
            raise DispatchUnconfirmed("Unexpected task execution ID")
    except (DispatchUnconfirmed, TimeoutError):
        # The worker may already have claimed the job. Never issue a new ID here.
        await session.refresh(job)
    except Exception as exc:
        logger.warning("Dispatch failed for job %s (%s)", job.id, type(exc).__name__)
        if await settle_dispatch(
            session, job, failure="Could not enqueue translation job"
        ):
            raise HTTPException(
                status_code=503, detail="Could not enqueue translation job"
            ) from None
    else:
        await settle_dispatch(session, job)
    response = TranslationJobRead.model_validate(job)
    response.estimated_chars = work.estimated_chars
    return response


@router.get("/items/{item_id}/translate-jobs", response_model=list[TranslationJobRead])
async def list_translation_jobs(
    item_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await _require_translation_enabled()
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    result = await session.execute(
        select(TranslationJob)
        .where(TranslationJob.reader_item_id == item_id)
        .order_by(TranslationJob.created_at.desc(), TranslationJob.id.desc())
        .limit(limit)
    )
    now = datetime.now(UTC)
    can_update = config.is_local and has_permission(
        await get_user_permissions(session, user.id, item.search_space_id),
        Permission.DOCUMENTS_UPDATE.value,
    )
    responses: list[TranslationJobRead] = []
    for job in result.scalars().all():
        response = TranslationJobRead.model_validate(job)
        response.can_retry_paid = (
            can_update
            and job.status == "pending_reconcile"
            and bool(job.celery_task_id)
        )
        created = job.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        age = max(0.0, (now - created).total_seconds()) if created is not None else 0.0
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
        )
        if decision.state == "pending_reconcile":
            response.status = decision.state
        responses.append(response)
    return responses


@router.post("/translate-jobs/{job_id}/retry", response_model=TranslationJobRead)
async def retry_local_translation(
    job_id: int,
    confirm_duplicate_cost: bool = False,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    await _require_translation_enabled()
    if not isinstance(dispatcher, LocalTaskDispatcher):
        raise HTTPException(status_code=404, detail="Not available")
    job = await session.get(TranslationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Translation job not found")
    await check_permission(
        session,
        user,
        job.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _UPDATE_MESSAGE,
    )
    if not confirm_duplicate_cost or not await dispatcher.retry_job(
        session, job, "translate_reader_item_task"
    ):
        raise HTTPException(
            status_code=409, detail="Verify task and confirm possible duplicate charges"
        )
    return TranslationJobRead.model_validate(job)


@router.post("/translate-jobs/{job_id}/cancel", response_model=TranslationJobRead)
async def cancel_translation_job(
    job_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    await _require_translation_enabled()
    result = await session.execute(
        select(TranslationJob).where(TranslationJob.id == job_id)
    )
    job = result.scalars().first()
    if job is None:
        raise HTTPException(status_code=404, detail="Translation job not found")
    await check_permission(
        session,
        user,
        job.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _UPDATE_MESSAGE,
    )
    if job.status in {"queued", "running", "paused"}:
        job.status = "cancelled"
        await session.commit()
        if job.celery_task_id:
            try:
                await dispatcher.revoke(job.celery_task_id, terminate=True)
            except DispatchUnavailable:
                logger.warning(
                    "Translation job %s cancelled; execution service unavailable",
                    job.id,
                )
    elif job.status != "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel a translation job in status '{job.status}'",
        )
    return TranslationJobRead.model_validate(job)


@router.get("/glossary", response_model=list[GlossaryTermRead])
async def list_glossary_terms(
    search_space_id: int = Query(...),
    reader_item_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.DOCUMENTS_READ.value,
        _GLOSSARY_READ_MESSAGE,
    )
    if reader_item_id is not None:
        await _load_item_in_space(session, reader_item_id, search_space_id)
    statement = select(ReaderGlossaryTerm).where(
        ReaderGlossaryTerm.search_space_id == search_space_id
    )
    if reader_item_id is not None:
        statement = statement.where(ReaderGlossaryTerm.reader_item_id == reader_item_id)
    statement = statement.order_by(ReaderGlossaryTerm.id)
    result = await session.execute(statement)
    return [GlossaryTermRead.model_validate(term) for term in result.scalars().all()]


@router.post("/glossary", response_model=GlossaryTermRead)
async def create_glossary_term(
    payload: GlossaryTermCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _GLOSSARY_WRITE_MESSAGE,
    )
    if payload.reader_item_id is not None:
        await _load_item_in_space(
            session, payload.reader_item_id, payload.search_space_id
        )
    scope_condition = (
        ReaderGlossaryTerm.reader_item_id.is_(None)
        if payload.reader_item_id is None
        else ReaderGlossaryTerm.reader_item_id == payload.reader_item_id
    )
    duplicate_result = await session.execute(
        select(ReaderGlossaryTerm).where(
            ReaderGlossaryTerm.search_space_id == payload.search_space_id,
            scope_condition,
            func.lower(ReaderGlossaryTerm.source_term)
            == payload.source_term.casefold(),
        )
    )
    if duplicate_result.scalars().first() is not None:
        raise HTTPException(
            status_code=409,
            detail="A glossary term with this source_term already exists in this scope",
        )
    term = ReaderGlossaryTerm(
        search_space_id=payload.search_space_id,
        reader_item_id=payload.reader_item_id,
        source_term=payload.source_term,
        target_term=payload.target_term,
        notes=payload.notes,
    )
    session.add(term)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="A glossary term with this source_term already exists in this scope",
        ) from exc
    return GlossaryTermRead.model_validate(term)


@router.delete("/glossary/{term_id}")
async def delete_glossary_term(
    term_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    result = await session.execute(
        select(ReaderGlossaryTerm).where(ReaderGlossaryTerm.id == term_id)
    )
    term = result.scalars().first()
    if term is None:
        raise HTTPException(status_code=404, detail="Glossary term not found")
    await check_permission(
        session,
        user,
        term.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _GLOSSARY_WRITE_MESSAGE,
    )
    await session.delete(term)
    await session.commit()
    return {"message": "Glossary term deleted", "term_id": term_id}
