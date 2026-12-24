"""Celery adapter for the task protocol; the only place business calls Celery."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    TaskName,
    TaskSnapshot,
)

logger = logging.getLogger(__name__)

DEFAULT_DISPATCH_TIMEOUT_SECONDS = 5.0
_UNAVAILABLE_MESSAGE = "Task execution service is unavailable"


class CeleryTaskDispatcher:
    """Run blocking Celery/Redis client calls off the API event loop."""

    def __init__(
        self,
        *,
        app: Any | None = None,
        timeout: float = DEFAULT_DISPATCH_TIMEOUT_SECONDS,
    ) -> None:
        if app is None:
            from app.celery_app import celery_app

            app = celery_app
        self._app = app
        self._timeout = timeout

    async def _call(self, operation, *args, **kwargs):
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(operation, *args, **kwargs), self._timeout
            )
        except Exception as exc:
            # Exception messages from Redis/Celery can contain connection URLs.
            logger.warning(
                "Task backend operation failed (%s)", type(exc).__name__
            )
            raise DispatchUnavailable(_UNAVAILABLE_MESSAGE) from None

    async def submit(
        self,
        name: TaskName,
        args: tuple,
        kwargs: dict,
        *,
        task_id: str,
    ) -> str:
        result = await self._call(
            self._app.send_task,
            name,
            args=list(args),
            kwargs=dict(kwargs),
            task_id=task_id,
        )
        execution_id = getattr(result, "id", None)
        if not isinstance(execution_id, str) or not execution_id.strip():
            logger.warning("Task backend returned no execution ID")
            raise DispatchUnavailable("Task execution ID was not returned")
        return execution_id

    async def revoke(self, task_id: str, *, terminate: bool = False) -> None:
        if not task_id:
            return
        await self._call(
            self._app.AsyncResult(task_id).revoke,
            terminate=terminate,
        )

    async def state(self, task_id: str) -> TaskSnapshot:
        def read_snapshot() -> TaskSnapshot:
            result = self._app.AsyncResult(task_id)
            state = str(getattr(result, "state", None) or "PENDING")
            if state == "SUCCESS":
                return TaskSnapshot(
                    state=state,
                    result=getattr(result, "result", None),
                    error=None,
                )
            if state == "FAILURE":
                failure = getattr(result, "result", None)
                kind = (
                    type(failure).__name__
                    if isinstance(failure, BaseException)
                    else "TaskFailure"
                )
                # Never forward raw worker/broker exception text to API clients.
                return TaskSnapshot(
                    state=state,
                    result=None,
                    error=f"Task failed ({kind})",
                )
            return TaskSnapshot(state=state, result=None, error=None)

        return await self._call(read_snapshot)


__all__ = ["DEFAULT_DISPATCH_TIMEOUT_SECONDS", "CeleryTaskDispatcher"]
