"""Compatibility wrapper for the registered translation task."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.celery_app import celery_app
from app.services.translation_job import run_translation

__all__ = ["translate_reader_item_task"]


@celery_app.task(name="translate_reader_item_task", bind=True)
def translate_reader_item_task(
    self,
    job_id: int,
    skip_references: bool = True,
    skip_user_edited: bool = True,
) -> bool:
    """Keep the historical request signature and read the execution ID from Celery."""
    request_id = getattr(self.request, "id", None)
    task_id = str(request_id) if request_id else str(uuid4())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            run_translation(
                job_id,
                skip_references=skip_references,
                skip_user_edited=skip_user_edited,
                task_id=task_id,
            )
        )
    finally:
        loop.close()
