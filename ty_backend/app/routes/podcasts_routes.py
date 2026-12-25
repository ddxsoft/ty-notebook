"""
Podcast routes for task status polling and audio retrieval.

These routes support the podcast generation feature in new-chat.
Note: The old Chat-based podcast generation has been removed.
"""

import os
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import (
    Permission,
    Podcast,
    SearchSpace,
    SearchSpaceMembership,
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
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.schemas import PodcastRead
from app.services.podcast_activity import (
    acquire_active_podcast,
    clear_podcast_task_owner,
    get_podcast_task_owner,
    record_podcast_task_owner,
    release_active_podcast,
)
from app.services.task_recovery import classify_podcast_receipt
from app.users import current_active_user
from app.utils.rbac import check_permission, get_user_permissions

router = APIRouter()

_FAILED_TEXT = "Podcast generation failed"
_NOT_READABLE_TEXT = "Podcast task status is temporarily unavailable"


@router.get("/podcasts", response_model=list[PodcastRead])
async def read_podcasts(
    skip: int = 0,
    limit: int = 100,
    search_space_id: int | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    List podcasts the user has access to.
    Requires PODCASTS_READ permission for the search space(s).
    """
    if skip < 0 or limit < 1:
        raise HTTPException(status_code=400, detail="Invalid pagination parameters")
    try:
        if search_space_id is not None:
            # Check permission for specific search space
            await check_permission(
                session,
                user,
                search_space_id,
                Permission.PODCASTS_READ.value,
                "You don't have permission to read podcasts in this search space",
            )
            result = await session.execute(
                select(Podcast)
                .filter(Podcast.search_space_id == search_space_id)
                .offset(skip)
                .limit(limit)
            )
        else:
            # Get podcasts from all search spaces user has membership in
            result = await session.execute(
                select(Podcast)
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
                .offset(skip)
                .limit(limit)
            )
        return result.scalars().all()
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise HTTPException(
            status_code=500, detail="Database error occurred while fetching podcasts"
        ) from None


@router.get("/podcasts/active-task")
async def active_podcast_task(
    search_space_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    await check_permission(
        session, user, search_space_id, Permission.PODCASTS_READ.value
    )
    if not isinstance(dispatcher, LocalTaskDispatcher):
        return None
    task_id = await dispatcher.active_podcast(search_space_id)
    if not task_id:
        return None
    status = await get_podcast_task_status(task_id, session, user, dispatcher)
    return {
        "task_id": task_id,
        "status": status["status"],
        "can_retry_paid": status.get("can_retry_paid", False),
    }


@router.get("/podcasts/{podcast_id}", response_model=PodcastRead)
async def read_podcast(
    podcast_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Get a specific podcast by ID.
    Requires PODCASTS_READ permission for the search space.
    """
    try:
        result = await session.execute(select(Podcast).filter(Podcast.id == podcast_id))
        podcast = result.scalars().first()

        if not podcast:
            raise HTTPException(
                status_code=404,
                detail="Podcast not found",
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            podcast.search_space_id,
            Permission.PODCASTS_READ.value,
            "You don't have permission to read podcasts in this search space",
        )

        return podcast
    except HTTPException as he:
        raise he
    except SQLAlchemyError:
        raise HTTPException(
            status_code=500, detail="Database error occurred while fetching podcast"
        ) from None


@router.delete("/podcasts/{podcast_id}", response_model=dict)
async def delete_podcast(
    podcast_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Delete a podcast.
    Requires PODCASTS_DELETE permission for the search space.
    """
    try:
        result = await session.execute(select(Podcast).filter(Podcast.id == podcast_id))
        db_podcast = result.scalars().first()

        if not db_podcast:
            raise HTTPException(status_code=404, detail="Podcast not found")

        # Check permission for the search space
        await check_permission(
            session,
            user,
            db_podcast.search_space_id,
            Permission.PODCASTS_DELETE.value,
            "You don't have permission to delete podcasts in this search space",
        )

        await session.delete(db_podcast)
        await session.commit()
        return {"message": "Podcast deleted successfully"}
    except HTTPException as he:
        raise he
    except SQLAlchemyError:
        await session.rollback()
        raise HTTPException(
            status_code=500, detail="Database error occurred while deleting podcast"
        ) from None


@router.get("/podcasts/{podcast_id}/stream")
@router.get("/podcasts/{podcast_id}/audio")
async def stream_podcast(
    podcast_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Stream a podcast audio file.
    Requires PODCASTS_READ permission for the search space.

    Note: Both /stream and /audio endpoints are supported for compatibility.
    """
    try:
        result = await session.execute(select(Podcast).filter(Podcast.id == podcast_id))
        podcast = result.scalars().first()

        if not podcast:
            raise HTTPException(
                status_code=404,
                detail="Podcast not found",
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            podcast.search_space_id,
            Permission.PODCASTS_READ.value,
            "You don't have permission to access podcasts in this search space",
        )

        # Get the file path
        file_path = podcast.file_location

        # Check if the file exists
        if not file_path or not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="Podcast audio file not found")

        # FileResponse natively supports HTTP Range requests (206 Partial Content),
        # Content-Length, Accept-Ranges: bytes, and ETag/Last-Modified.
        suffix = Path(file_path).suffix.lower()
        media_type = "audio/wav" if suffix == ".wav" else "audio/mpeg"
        return FileResponse(
            path=file_path,
            media_type=media_type,
            filename=Path(file_path).name,
            content_disposition_type="inline",
        )

    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Error streaming podcast: {e!s}"
        ) from e


@router.get("/podcasts/task/{task_id}/status")
async def get_podcast_task_status(
    task_id: str,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    """
    Get the status of a podcast generation task.
    Used by new-chat frontend to poll for completion.

    Returns:
    - status: "processing" | "success" | "error"
    - podcast_id: (only if status == "success")
    - title: (only if status == "success")
    - error: (only if status == "error")
    """
    namespace = runtime_task_namespace()
    try:
        owner = (
            await dispatcher.podcast_owner(session, task_id)
            if isinstance(dispatcher, LocalTaskDispatcher)
            else get_podcast_task_owner(namespace.instance_id, task_id)
        )
    except Exception:
        raise HTTPException(
            status_code=503, detail="Podcast task ownership is unavailable"
        ) from None
    if owner is None or owner.get("instance_id") != namespace.instance_id:
        raise HTTPException(status_code=404, detail="Podcast task not found")
    search_space_id = int(owner["search_space_id"])
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.PODCASTS_READ.value,
        "You don't have permission to read podcasts in this search space",
    )
    podcast = await _load_linked_podcast(session, owner)
    business_complete = podcast is not None and bool(podcast.file_location)
    try:
        snapshot = await dispatcher.state(task_id)
    except DispatchUnavailable:
        # The broker/result backend can fail while the business record survives.
        if business_complete:
            return _business_success_payload(podcast)
        if podcast is not None:
            return {"status": "processing", "state": "unconfirmed"}
        raise HTTPException(status_code=503, detail=_NOT_READABLE_TEXT) from None

    if snapshot.state == "SUCCESS":
        payload = snapshot.result
        if not isinstance(payload, dict) or payload.get("status") != "success":
            return {"status": "error", "error": _FAILED_TEXT}
        try:
            podcast_id = int(payload.get("podcast_id"))
        except (TypeError, ValueError):
            return {"status": "error", "error": _FAILED_TEXT}
        result = await session.execute(
            select(Podcast).where(
                Podcast.id == podcast_id,
                Podcast.search_space_id == search_space_id,
            )
        )
        stored = result.scalars().first()
        if stored is None:
            return {"status": "error", "error": _FAILED_TEXT}
        return {
            "status": "success",
            "podcast_id": int(stored.id),
            "title": stored.title,
            "transcript_entries": len(stored.podcast_transcript or []),
        }

    decision = classify_podcast_receipt(
        snapshot.state,
        has_business_record=podcast is not None,
        business_complete=business_complete,
        age_seconds=_owner_age(owner),
    )
    if decision.state == "completed":
        return _business_success_payload(podcast)
    if decision.state == "cancelled":
        return {"status": "cancelled"}
    if decision.state == "failed":
        return {"status": "error", "error": _FAILED_TEXT}
    if (
        isinstance(dispatcher, LocalTaskDispatcher)
        and snapshot.state == "PENDING_RECONCILE"
    ):
        allowed = has_permission(
            await get_user_permissions(session, user.id, search_space_id),
            Permission.PODCASTS_CREATE.value,
        )
        return {
            "status": "pending_reconcile",
            "retryable": allowed,
            "can_retry_paid": allowed,
        }
    if decision.state in {"pending_reconcile", "retryable"}:
        return {"status": "pending_reconcile", "retryable": True}
    return {"status": "processing", "state": snapshot.state}


@router.post("/podcasts/task/{task_id}/retry")
async def retry_podcast_task(
    task_id: str,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
    confirm_duplicate_cost: bool = False,
):
    """Re-deliver an unsettled podcast task with a fresh execution ID.

    The original dispatch payload is kept in the owner record, so a lost
    delivery can be retried without asking the user to regenerate the script.
    A task that is still processing or already completed is refused, and the
    linked placeholder row is reused so the podcast list stays duplicate-free.
    """
    namespace = runtime_task_namespace()
    try:
        owner = (
            await dispatcher.podcast_owner(session, task_id)
            if isinstance(dispatcher, LocalTaskDispatcher)
            else get_podcast_task_owner(namespace.instance_id, task_id)
        )
    except Exception:
        raise HTTPException(
            status_code=503, detail="Podcast task ownership is unavailable"
        ) from None
    if owner is None or owner.get("instance_id") != namespace.instance_id:
        raise HTTPException(status_code=404, detail="Podcast task not found")
    search_space_id = int(owner["search_space_id"])
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.PODCASTS_CREATE.value,
        "You don't have permission to create podcasts in this search space",
    )
    payload = owner.get("payload")
    if not isinstance(payload, dict) or not payload.get("source_content"):
        raise HTTPException(
            status_code=409, detail="Podcast task cannot be retried automatically"
        )

    podcast = await _load_linked_podcast(session, owner)
    if podcast is not None and podcast.file_location:
        raise HTTPException(status_code=409, detail="Podcast task already completed")
    try:
        snapshot = await dispatcher.state(task_id)
    except DispatchUnavailable:
        # No positive evidence of failure. Do not replay a paid generation.
        raise HTTPException(status_code=503, detail=_NOT_READABLE_TEXT) from None
    decision = classify_podcast_receipt(
        snapshot.state,
        has_business_record=podcast is not None,
        business_complete=False,
        age_seconds=_owner_age(owner),
    )
    if decision.state in {"processing", "completed"}:
        raise HTTPException(
            status_code=409, detail="Podcast task is active or completed"
        )

    new_task_id = str(uuid4())
    if isinstance(dispatcher, LocalTaskDispatcher):
        if snapshot.state == "PENDING_RECONCILE" and not confirm_duplicate_cost:
            raise HTTPException(
                status_code=409, detail="Confirm possible duplicate charges"
            )
        try:
            await dispatcher.retry_podcast(session, owner, new_task_id)
        except DispatchUnavailable:
            await session.rollback()
            raise HTTPException(
                status_code=409, detail="Podcast cannot be retried"
            ) from None
        return {"status": "processing", "task_id": new_task_id}

    try:
        acquired = acquire_active_podcast(
            namespace.instance_id, search_space_id, new_task_id
        )
    except Exception:
        raise HTTPException(
            status_code=503, detail="Podcast task occupancy is unavailable"
        ) from None
    if not acquired:
        raise HTTPException(
            status_code=409, detail="Another podcast is still being generated"
        )

    podcast_id = owner.get("podcast_id")
    try:
        record_podcast_task_owner(
            namespace.instance_id,
            new_task_id,
            search_space_id,
            payload=payload,
            podcast_id=podcast_id,
        )
        execution_id = await dispatcher.submit(
            "generate_content_podcast",
            (),
            {
                "source_content": payload["source_content"],
                "search_space_id": search_space_id,
                "podcast_title": payload.get("podcast_title") or "Taiyi Podcast",
                "user_prompt": payload.get("user_prompt"),
                "podcast_id": podcast_id,
            },
            task_id=new_task_id,
        )
        if execution_id != new_task_id:
            raise DispatchUnconfirmed("task adapter changed execution ID")
    except (DispatchUnconfirmed, TimeoutError):
        pass  # Keep the reservation for a possibly delivered message.
    except Exception:
        with suppress(Exception):
            release_active_podcast(namespace.instance_id, search_space_id, new_task_id)
            clear_podcast_task_owner(namespace.instance_id, new_task_id)
        raise HTTPException(status_code=503, detail=_NOT_READABLE_TEXT) from None

    return {"status": "processing", "task_id": new_task_id}


def _owner_age(owner: dict) -> float:
    created_at = float(owner.get("created_at") or 0)
    if created_at <= 0:
        return 0.0
    return max(0.0, time.time() - created_at)


async def _load_linked_podcast(session: AsyncSession, owner: dict) -> Podcast | None:
    podcast_id = owner.get("podcast_id")
    if not podcast_id:
        return None
    result = await session.execute(
        select(Podcast).where(
            Podcast.id == int(podcast_id),
            Podcast.search_space_id == int(owner["search_space_id"]),
        )
    )
    return result.scalars().first()


def _business_success_payload(podcast: Podcast | None) -> dict:
    if podcast is None:
        return {"status": "error", "error": _FAILED_TEXT}
    return {
        "status": "success",
        "podcast_id": int(podcast.id),
        "title": podcast.title,
        "transcript_entries": len(podcast.podcast_transcript or []),
    }
