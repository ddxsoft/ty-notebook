"""Environment-independent task execution protocol.

Business code owns authorization, job state, progress and idempotency. An
adapter only submits, cancels and reads the raw execution state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

TaskName = Literal[
    "translate_reader_item_task",
    "process_file_upload",
    "reindex_document",
    "parse_reader_item_task",
    "writing.run_book_job",
    "generate_content_podcast",
]


class DispatchUnavailable(RuntimeError):  # noqa: N818 - public contract name
    """The broker, backend or worker connection could not be reached."""


class DispatchUnconfirmed(DispatchUnavailable):
    """The sender may still deliver this execution after our wait ends."""


@dataclass(frozen=True)
class TaskSnapshot:
    """Raw execution state returned by the configured task backend.

    ``PENDING`` is not proof that a task is waiting: Celery also uses it for
    unknown or expired result IDs. Callers must consult the business record.
    """

    state: str
    result: object | None
    error: str | None


@runtime_checkable
class TaskDispatcher(Protocol):
    async def submit(
        self,
        name: TaskName,
        args: tuple,
        kwargs: dict,
        *,
        task_id: str,
    ) -> str: ...

    async def revoke(self, task_id: str, *, terminate: bool = False) -> None: ...

    async def state(self, task_id: str) -> TaskSnapshot: ...


def get_task_dispatcher() -> TaskDispatcher:
    """FastAPI dependency and application assembly entry point."""
    from app.config import config

    if config.is_local:
        from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

        return LocalTaskDispatcher()

    from app.infrastructure.tasks.celery_dispatcher import CeleryTaskDispatcher

    return CeleryTaskDispatcher()


__all__ = [
    "DispatchUnavailable",
    "TaskDispatcher",
    "TaskName",
    "TaskSnapshot",
    "get_task_dispatcher",
]
