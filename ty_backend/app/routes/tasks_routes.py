import json

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import select, text, update

from app.config import config
from app.db import BookJob, Document, ReaderItem, TranslationJob, get_async_session
from app.infrastructure.tasks.dispatcher import get_task_dispatcher
from app.infrastructure.tasks.local_dispatcher import dismiss_pending_reconcile
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.services.task_center_service import ACCESS, NAMES, list_unified_tasks
from app.users import current_active_user
from app.utils.rbac import check_permission

router = APIRouter(prefix="/tasks")


@router.get("")
async def list_tasks(
    search_space_id: int | None = None,
    domain: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    session=Depends(get_async_session),
    user=Depends(current_active_user),
):
    return await list_unified_tasks(
        session,
        user,
        search_space_id=search_space_id,
        domain=domain,
        status=status,
        limit=limit,
    )


async def _authorized_target(session, user, domain, ref_id):
    if domain not in NAMES:
        raise HTTPException(404)
    job = None
    if domain in ("translation", "writing"):
        if not ref_id.isascii() or not ref_id.isdigit() or len(ref_id) > 18:
            raise HTTPException(404)
        job = await session.get(
            TranslationJob if domain == "translation" else BookJob, int(ref_id)
        )
        if not job:
            raise HTTPException(404)
        sid = job.search_space_id
        task_id = job.celery_task_id
    else:
        if not config.is_local:
            raise HTTPException(400, "unsupported_task_action")
        row = (
            await session.execute(
                text("""SELECT payload,space_id FROM local_executions
            WHERE instance_id=:instance AND task_id=:task AND name=:name"""),
                {
                    "instance": runtime_task_namespace().instance_id,
                    "task": ref_id,
                    "name": NAMES[domain],
                },
            )
        ).first()
        if not row or not row.payload:
            raise HTTPException(404)
        args, kwargs = json.loads(row.payload)
        task_id = ref_id
        if domain == "podcast":
            sid = row.space_id
        elif domain == "document_import":
            sid = args[2]
            registered = await session.scalar(
                text("""SELECT search_space_id FROM local_import_jobs
                WHERE instance_id=:instance AND request_id=:request"""),
                {
                    "instance": runtime_task_namespace().instance_id,
                    "request": kwargs.get("request_id"),
                },
            )
            if registered is not None and registered != sid:
                raise HTTPException(409)
        else:
            model = ReaderItem if domain == "reader_parse" else Document
            sid = await session.scalar(
                select(model.search_space_id).where(model.id == args[0])
            )
        if sid is None:
            raise HTTPException(404)
    await check_permission(session, user, sid, ACCESS[domain][1].value)
    return task_id, job


@router.post("/{domain}/{ref_id}/cancel")
async def cancel(
    domain: str,
    ref_id: str,
    session=Depends(get_async_session),
    user=Depends(current_active_user),
):
    task_id, job = await _authorized_target(session, user, domain, ref_id)
    dispatcher = get_task_dispatcher()
    if job:
        if domain == "translation":
            from app.routes.translation_routes import cancel_translation_job

            await cancel_translation_job(job.id, session, user, dispatcher)
        else:
            from app.routes.writing_jobs_routes import cancel_book_job

            await cancel_book_job(job.book_id, job.id, session, user, dispatcher)
        state = "cancelled"
    else:
        await session.rollback()
        await dispatcher.revoke(task_id)
        state = (await dispatcher.state(task_id)).state.lower()
        if state not in ("cancelled", "cancelling"):
            raise HTTPException(409, "task_not_cancellable")
    return {"status": state, "cancelled": state == "cancelled", "detail": state}


@router.post("/{domain}/{ref_id}/dismiss")
async def dismiss(
    domain: str,
    ref_id: str,
    body: dict | None = Body(None),
    session=Depends(get_async_session),
    user=Depends(current_active_user),
):
    if not config.is_local or domain not in ("translation", "writing", "podcast"):
        raise HTTPException(400, "unsupported_task_action")
    if not body or body.get("confirm_abandon") is not True:
        raise HTTPException(400, "confirm_abandon_required")
    task_id, job = await _authorized_target(session, user, domain, ref_id)
    if not await dismiss_pending_reconcile(
        session, task_id=task_id, expected_name=NAMES[domain]
    ):
        raise HTTPException(409, "not_pending_reconcile")
    if job:
        model = type(job)
        result = await session.execute(
            update(model)
            .where(
                model.id == job.id,
                model.celery_task_id == task_id,
                model.status == "pending_reconcile",
            )
            .values(status="cancelled", error_message=None)
        )
        if result.rowcount != 1:
            await session.rollback()
            raise HTTPException(409, "job_changed")
    await session.commit()
    return {"status": "cancelled", "dismissed": True}
