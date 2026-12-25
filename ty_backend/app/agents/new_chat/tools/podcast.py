"""Podcast generation tool backed by the shared dispatcher and occupancy service."""

from __future__ import annotations

import logging
from contextlib import suppress
from typing import Any
from uuid import uuid4

from langchain.tools import ToolRuntime, tool

from app.agents.new_chat.context import TaiyiContext
from app.infrastructure.tasks import namespace as task_namespace
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    DispatchUnconfirmed,
    get_task_dispatcher,
)
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.services import podcast_activity

logger = logging.getLogger(__name__)
_QUEUE_ERROR = "Podcast generation could not be queued"


def create_generate_podcast_tool():
    """Create the runtime-injected generate_podcast tool."""

    @tool
    async def generate_podcast(
        source_content: str,
        runtime: ToolRuntime[TaiyiContext],
        podcast_title: str = "Taiyi Podcast",
        user_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Generate a podcast from the provided content.

        Use this tool when the user asks to create, generate, or make a podcast.
        Only one podcast can be generated at a time per instance and search space.

        Args:
            source_content: The text content to convert into a podcast.
            podcast_title: Title for the podcast (default: "Taiyi Podcast").
            user_prompt: Optional instructions for podcast style, tone, or format.

        Returns:
            A dictionary with processing, already_generating, or error status.
        """
        try:
            search_space_id = int(runtime.context.search_space_id)
            namespace = task_namespace.runtime_task_namespace()
            instance_id = namespace.instance_id
            task_id = str(uuid4())
            dispatcher = get_task_dispatcher()
            if isinstance(dispatcher, LocalTaskDispatcher):
                try:
                    await dispatcher.submit(
                        "generate_content_podcast",
                        (),
                        {
                            "source_content": source_content,
                            "search_space_id": search_space_id,
                            "podcast_title": podcast_title,
                            "user_prompt": user_prompt,
                        },
                        task_id=task_id,
                    )
                except DispatchUnavailable:
                    active = await dispatcher.active_podcast(search_space_id)
                    if active is None:
                        raise
                    return {
                        "status": "already_generating",
                        "task_id": active,
                        "title": podcast_title,
                    }
                return {
                    "status": "processing",
                    "task_id": task_id,
                    "title": podcast_title,
                }
            try:
                occupied = podcast_activity.acquire_active_podcast(
                    instance_id, search_space_id, task_id
                )
            except Exception as exc:
                logger.warning("Podcast occupancy unavailable (%s)", type(exc).__name__)
                return {"status": "error", "error": _QUEUE_ERROR, "task_id": None}
            if not occupied:
                with suppress(Exception):
                    task_id = (
                        podcast_activity.get_active_podcast_task(
                            instance_id, search_space_id
                        )
                        or task_id
                    )
                return {
                    "status": "already_generating",
                    "task_id": task_id,
                    "title": podcast_title,
                    "message": "A podcast is already being generated. Please wait.",
                }

            try:
                podcast_activity.record_podcast_task_owner(
                    instance_id,
                    task_id,
                    search_space_id,
                    payload={
                        "source_content": source_content,
                        "podcast_title": podcast_title,
                        "user_prompt": user_prompt,
                    },
                )
                execution_id = await dispatcher.submit(
                    "generate_content_podcast",
                    (),
                    {
                        "source_content": source_content,
                        "search_space_id": search_space_id,
                        "podcast_title": podcast_title,
                        "user_prompt": user_prompt,
                    },
                    task_id=task_id,
                )
                if (
                    not isinstance(execution_id, str)
                    or not execution_id.strip()
                    or execution_id != task_id
                ):
                    raise DispatchUnconfirmed("task adapter changed execution ID")
            except (DispatchUnconfirmed, TimeoutError):
                pass  # Keep the reservation for a possibly delivered message.
            except Exception as exc:
                logger.warning(
                    "Podcast dispatch failed for task %s (%s)",
                    task_id,
                    type(exc).__name__,
                )
                with suppress(Exception):
                    podcast_activity.clear_podcast_task_owner(instance_id, task_id)
                with suppress(Exception):
                    podcast_activity.release_active_podcast(
                        instance_id, search_space_id, task_id
                    )
                return {"status": "error", "error": _QUEUE_ERROR, "task_id": None}

            logger.info("Submitted podcast task %s", task_id)
            return {
                "status": "processing",
                "task_id": task_id,
                "title": podcast_title,
                "message": "Podcast generation started. This may take a few minutes.",
            }
        except Exception as exc:
            logger.warning("Podcast tool failed (%s)", type(exc).__name__)
            return {"status": "error", "error": _QUEUE_ERROR, "task_id": None}

    # LangChain 1.7 keeps injected runtime args on ``args_schema``; expose only
    # model-facing fields so Pydantic can serialize the tool schema.
    generate_podcast.args_schema = generate_podcast.tool_call_schema
    return generate_podcast


__all__ = ["create_generate_podcast_tool"]
