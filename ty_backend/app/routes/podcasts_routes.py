"""
Podcast routes for task status polling and audio retrieval.

These routes support the podcast generation feature in new-chat.
Note: The old Chat-based podcast generation has been removed.
"""

import os
from pathlib import Path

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
)
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    TaskDispatcher,
    get_task_dispatcher,
)
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.schemas import PodcastRead
from app.services.podcast_activity import get_podcast_task_owner
from app.users import current_active_user
from app.utils.rbac import check_permission

router = APIRouter()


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
        return FileResponse(
            path=file_path,
            media_type="audio/mpeg",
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
        owner = get_podcast_task_owner(namespace.instance_id, task_id)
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
    try:
        snapshot = await dispatcher.state(task_id)
    except DispatchUnavailable:
        raise HTTPException(
            status_code=503, detail="Podcast task status is temporarily unavailable"
        ) from None

    if snapshot.state == "SUCCESS":
        payload = snapshot.result
        if not isinstance(payload, dict) or payload.get("status") != "success":
            return {"status": "error", "error": "Podcast generation failed"}
        try:
            podcast_id = int(payload.get("podcast_id"))
        except (TypeError, ValueError):
            return {"status": "error", "error": "Podcast generation failed"}
        result = await session.execute(
            select(Podcast).where(
                Podcast.id == podcast_id,
                Podcast.search_space_id == search_space_id,
            )
        )
        podcast = result.scalars().first()
        if podcast is None:
            return {"status": "error", "error": "Podcast generation failed"}
        return {
            "status": "success",
            "podcast_id": int(podcast.id),
            "title": podcast.title,
            "transcript_entries": len(podcast.podcast_transcript or []),
        }
    if snapshot.state == "FAILURE":
        return {"status": "error", "error": "Podcast generation failed"}
    return {"status": "processing", "state": snapshot.state}
