"""Celery tasks for instance-scoped podcast generation."""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import suppress
from uuid import uuid4

from app.celery_app import celery_app
from app.services import podcast_activity
from app.services.podcast_handler import (
    _GENERIC_ERROR,
    _generate_content_podcast,
    _placeholder_podcast,
)

logger = logging.getLogger(__name__)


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
    claimed = False
    instance_id = None
    task_id = None
    try:
        from app.infrastructure.tasks.namespace import runtime_task_namespace

        namespace = runtime_task_namespace()
        instance_id = namespace.instance_id
        request_id = getattr(self.request, "id", None)
        task_id = str(request_id) if request_id else str(uuid4())
        claimed = podcast_activity.claim_podcast(instance_id, search_space_id, task_id)
        if not claimed:
            return {"status": "cancelled", "error": "Duplicate or superseded task"}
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
        if claimed and instance_id is not None and task_id is not None:
            with suppress(Exception):
                podcast_activity.release_active_podcast(
                    instance_id, search_space_id, task_id
                )
        asyncio.set_event_loop(None)
        loop.close()


__all__ = [
    "_generate_content_podcast",
    "_placeholder_podcast",
    "generate_content_podcast_task",
]
