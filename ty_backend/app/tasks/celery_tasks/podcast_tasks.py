"""Celery tasks for instance-scoped podcast generation."""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import suppress
from uuid import uuid4

from app.agents.podcaster.graph import graph as podcaster_graph
from app.agents.podcaster.state import State as PodcasterState
from app.celery_app import celery_app
from app.db import Podcast
from app.infrastructure.database.engine import task_session
from app.services import podcast_activity

logger = logging.getLogger(__name__)
_GENERIC_ERROR = "Podcast generation failed"


async def _placeholder_podcast(
    session,
    *,
    search_space_id: int,
    title: str,
    podcast_id: int | None,
) -> Podcast:
    """Reuse a linked placeholder on retry, otherwise create a fresh one."""
    if podcast_id is not None:
        linked = await session.get(Podcast, int(podcast_id))
        if linked is not None and int(linked.search_space_id) == int(search_space_id):
            return linked
    podcast = Podcast(
        title=title,
        podcast_transcript=[],
        file_location="",
        search_space_id=search_space_id,
    )
    session.add(podcast)
    await session.commit()
    await session.refresh(podcast)
    return podcast


def _link_owner_podcast(
    instance_id: str, task_id: str, search_space_id: int, podcast_id: int
) -> None:
    """Attach the row to the owner record without losing the retry payload."""
    with suppress(Exception):
        existing = podcast_activity.get_podcast_task_owner(instance_id, task_id) or {}
        podcast_activity.record_podcast_task_owner(
            instance_id,
            task_id,
            search_space_id,
            payload=existing.get("payload"),
            podcast_id=podcast_id,
        )


@celery_app.task(
    name="generate_content_podcast",
    bind=True,
    soft_time_limit=600,
    time_limit=660,
)
def generate_content_podcast_task(
    self,
    source_content: str,
    search_space_id: int,
    podcast_title: str = "Taiyi Podcast",
    user_prompt: str | None = None,
    podcast_id: int | None = None,
) -> dict:
    """Generate a podcast while comparing cleanup against this request ID."""
    loop = (
        asyncio.ProactorEventLoop()
        if sys.platform == "win32"
        else asyncio.new_event_loop()
    )
    asyncio.set_event_loop(loop)
    instance_id = None
    task_id = None
    try:
        from app.infrastructure.tasks.namespace import runtime_task_namespace

        namespace = runtime_task_namespace()
        instance_id = namespace.instance_id
        request_id = getattr(self.request, "id", None)
        task_id = str(request_id) if request_id else str(uuid4())
        result = loop.run_until_complete(
            _generate_content_podcast(
                source_content,
                search_space_id,
                podcast_title,
                user_prompt,
                podcast_id=podcast_id,
                instance_id=instance_id,
                task_id=task_id,
            )
        )
        loop.run_until_complete(loop.shutdown_asyncgens())
        return result
    except Exception as exc:
        logger.error("Podcast task failed (%s)", type(exc).__name__)
        return {"status": "error", "error": _GENERIC_ERROR}
    finally:
        if instance_id is not None and task_id is not None:
            with suppress(Exception):
                podcast_activity.release_active_podcast(
                    instance_id, search_space_id, task_id
                )
        asyncio.set_event_loop(None)
        loop.close()


async def _generate_content_podcast(
    source_content: str,
    search_space_id: int,
    podcast_title: str = "Taiyi Podcast",
    user_prompt: str | None = None,
    *,
    podcast_id: int | None = None,
    instance_id: str | None = None,
    task_id: str | None = None,
) -> dict:
    """Generate content-based podcast without allowing a superseded task to land."""
    if instance_id is None:
        from app.infrastructure.tasks.namespace import runtime_task_namespace

        instance_id = runtime_task_namespace().instance_id
    task_id = task_id or str(uuid4())
    try:
        owns_slot = podcast_activity.renew_active_podcast(
            instance_id, search_space_id, task_id
        )
    except Exception as exc:
        logger.warning(
            "Podcast occupancy check failed for task %s (%s)",
            task_id,
            type(exc).__name__,
        )
        return {"status": "error", "error": _GENERIC_ERROR}
    if not owns_slot:
        logger.warning("Podcast task %s no longer owns its active slot", task_id)
        return {"status": "cancelled", "error": "Podcast task is no longer active"}

    async with task_session() as session:
        # Insert placeholder record immediately so the Podcasts page shows it
        # under "处理中" while generation is running in the background. A retry
        # reuses the row it linked earlier instead of duplicating the list entry.
        podcast = await _placeholder_podcast(
            session,
            search_space_id=search_space_id,
            title=podcast_title,
            podcast_id=podcast_id,
        )
        _link_owner_podcast(instance_id, task_id, search_space_id, int(podcast.id))
        if podcast.file_location:
            return {
                "status": "success",
                "podcast_id": podcast.id,
                "title": podcast.title,
                "transcript_entries": len(podcast.podcast_transcript or []),
            }

        try:
            graph_config = {
                "configurable": {
                    "podcast_title": podcast_title,
                    "search_space_id": search_space_id,
                    "user_prompt": user_prompt,
                }
            }
            initial_state = PodcasterState(
                source_content=source_content,
                db_session=session,
            )
            result = await podcaster_graph.ainvoke(initial_state, config=graph_config)
            podcast_transcript = result.get("podcast_transcript", [])
            file_path = result.get("final_podcast_file_path", "")
            serializable_transcript = []
            for entry in podcast_transcript:
                if hasattr(entry, "speaker_id"):
                    serializable_transcript.append(
                        {"speaker_id": entry.speaker_id, "dialog": entry.dialog}
                    )
                else:
                    serializable_transcript.append(
                        {
                            "speaker_id": entry.get("speaker_id", 0),
                            "dialog": entry.get("dialog", ""),
                        }
                    )

            try:
                still_owned = podcast_activity.renew_active_podcast(
                    instance_id, search_space_id, task_id
                )
            except Exception as exc:
                logger.warning(
                    "Podcast renewal failed for task %s (%s)",
                    task_id,
                    type(exc).__name__,
                )
                still_owned = False
            if not still_owned:
                await session.rollback()
                stale = await session.get(Podcast, podcast.id)
                if stale is not None and not stale.file_location:
                    await session.delete(stale)
                    await session.commit()
                return {
                    "status": "cancelled",
                    "error": "Podcast task was superseded",
                }

            podcast.podcast_transcript = serializable_transcript
            podcast.file_location = file_path
            await session.commit()
            await session.refresh(podcast)
            logger.info(
                "Successfully generated podcast %s for task %s", podcast.id, task_id
            )
            return {
                "status": "success",
                "podcast_id": podcast.id,
                "title": podcast_title,
                "transcript_entries": len(serializable_transcript),
            }
        except Exception as exc:
            logger.error(
                "Podcast generation failed for task %s (%s)",
                task_id,
                type(exc).__name__,
            )
            await session.rollback()
            try:
                stale_placeholder = await session.get(Podcast, podcast.id)
                if (
                    stale_placeholder is not None
                    and not stale_placeholder.file_location
                ):
                    await session.delete(stale_placeholder)
                    await session.commit()
            except Exception as cleanup_error:
                logger.warning(
                    "Failed to clean up placeholder podcast %s (%s)",
                    podcast.id,
                    type(cleanup_error).__name__,
                )
                await session.rollback()
            return {"status": "error", "error": _GENERIC_ERROR}


__all__ = ["_generate_content_podcast", "generate_content_podcast_task"]
