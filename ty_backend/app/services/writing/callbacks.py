"""Callback helpers shared by the M3 writing services.

Background jobs need to persist progress and poll cancellation through short
sessions, while unit tests use plain synchronous callbacks. Both are supported.
"""

from __future__ import annotations

import inspect
from typing import Any


async def maybe_await(value: Any) -> Any:
    """Await ``value`` when it is awaitable, else return it unchanged."""
    if inspect.isawaitable(value):
        return await value
    return value


__all__ = ["maybe_await"]
