import asyncio

from app.celery_app import celery_app
from app.services.writing.job_handler import (
    AI_JOB_TYPES,
    EXPORT_JOB_TYPES,
    TERMINAL_STATUSES,
    _execute_book_job,
    _finish_job,
    _job_status,
    _run_book_job_with_owned_engine,
    _update_progress,
)


@celery_app.task(name="writing.run_book_job", bind=True)
def run_book_job_task(self, job_id: int) -> bool:
    """Run a book job in a fresh Celery-compatible event loop."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        request_id = getattr(self.request, "id", None)
        task_id = str(request_id) if request_id else None
        return loop.run_until_complete(
            _run_book_job_with_owned_engine(job_id, task_id=task_id)
        )
    finally:
        loop.close()


__all__ = [
    "AI_JOB_TYPES",
    "EXPORT_JOB_TYPES",
    "TERMINAL_STATUSES",
    "_execute_book_job",
    "_finish_job",
    "_job_status",
    "_update_progress",
    "run_book_job_task",
]
