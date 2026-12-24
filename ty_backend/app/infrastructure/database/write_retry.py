"""Bounded retry for replayable short SQLite write transactions."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.exc import OperationalError

logger = logging.getLogger(__name__)

RETRY_DELAY_SECONDS = 0.1


class DatabaseBusyError(RuntimeError):
    """A bounded, replayable write could not obtain SQLite's write lock."""

    retryable = True

    def __init__(self, *, attempts: int, waits: tuple[float, ...]) -> None:
        self.attempts = attempts
        self.waits = waits
        super().__init__("Database is busy; retry the operation")


def is_sqlite_busy(exc: BaseException) -> bool:
    if not isinstance(exc, OperationalError):
        return False
    original = getattr(exc, "orig", None)
    if not isinstance(original, sqlite3.OperationalError):
        return False
    message = str(original).lower()
    return "locked" in message or "busy" in message


async def run_short_write[T](
    session_factory: Callable[[], Any],
    operation: Callable[[Any], Awaitable[T]],
    *,
    max_attempts: int = 2,
    retry_delay: float = RETRY_DELAY_SECONDS,
) -> T:
    """Commit one short operation, retrying only SQLite BUSY/LOCKED failures.

    The operation must contain only replayable database work. Model calls,
    streaming, audio generation and file writes belong outside this boundary.
    Every failed attempt is rolled back and its session closed before waiting.
    PostgreSQL errors and all other failures propagate without translation.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    waits: list[float] = []
    for attempt in range(max_attempts):
        session = session_factory()
        started = time.monotonic()
        try:
            result = await operation(session)
            await session.commit()
            return result
        except Exception as exc:
            busy = is_sqlite_busy(exc)
            try:
                await session.rollback()
            except Exception:
                logger.exception("Short write rollback failed")
            waits.append(max(0.0, time.monotonic() - started))
            if not busy:
                raise
            if attempt + 1 >= max_attempts:
                raise DatabaseBusyError(
                    attempts=attempt + 1, waits=tuple(waits)
                ) from None
            await asyncio.sleep(retry_delay)
        finally:
            try:
                await session.close()
            except Exception:
                logger.exception("Short write session close failed")
    raise AssertionError("unreachable")


__all__ = [
    "RETRY_DELAY_SECONDS",
    "DatabaseBusyError",
    "is_sqlite_busy",
    "run_short_write",
]
