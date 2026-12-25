"""Celery tasks for instance-scoped podcast generation."""

from __future__ import annotations

import logging
from uuid import uuid4

from app.agents.podcaster.graph import graph as podcaster_graph
from app.agents.podcaster.state import State as PodcasterState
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


async def _generate_content_podcast(
    source_content: str,
    search_space_id: int,
    podcast_title: str = "Taiyi Podcast",
    user_prompt: str | None = None,
    *,
    podcast_id: int | None = None,
    instance_id: str | None = None,
    task_id: str | None = None,
    local: bool = False,
) -> dict:
    """Generate content-based podcast without allowing a superseded task to land."""
    if instance_id is None:
        from app.infrastructure.tasks.namespace import runtime_task_namespace

        instance_id = runtime_task_namespace().instance_id
    task_id = task_id or str(uuid4())

    async def owns():
        if not local:
            return podcast_activity.renew_active_podcast(
                instance_id, search_space_id, task_id
            )
        from sqlalchemy import text

        async with task_session() as check:
            return await check.scalar(
                text("""SELECT 1 FROM local_executions
                WHERE task_id=:id AND space_id=:space AND instance_id=:instance
                AND state='running'"""),
                {"id": task_id, "space": search_space_id, "instance": instance_id},
            )

    try:
        owns_slot = await owns()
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
        if local:
            from sqlalchemy import text

            linked = await session.execute(
                text("""UPDATE local_executions
                SET owner=json_set(owner,'$.podcast_id',:podcast)
                WHERE task_id=:id AND space_id=:space AND instance_id=:instance AND state='running'"""),
                {
                    "id": task_id,
                    "space": search_space_id,
                    "instance": instance_id,
                    "podcast": podcast.id,
                },
            )
            if not linked.rowcount:
                return {"status": "cancelled"}
            await session.commit()
        elif not podcast_activity.link_podcast(
            instance_id, task_id, search_space_id, int(podcast.id)
        ):
            return {"status": "cancelled", "error": "Podcast task was superseded"}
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
                still_owned = await owns()
            except Exception as exc:
                logger.warning(
                    "Podcast renewal failed for task %s (%s)",
                    task_id,
                    type(exc).__name__,
                )
                if local:
                    raise
                still_owned = False
            if not still_owned:
                await session.rollback()
                if local:
                    return {"status": "pending_reconcile"}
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
            # Preserve the linked placeholder for reconciliation and manual retry.
            return {"status": "error", "error": _GENERIC_ERROR}
