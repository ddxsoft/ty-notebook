"""Bridge custom stream events from nested subagent runs to the parent stream."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_active_stream_writer: ContextVar[Callable[[Any], Any] | None] = ContextVar(
    "taiyi_active_parent_stream_writer", default=None
)


def get_active_stream_writer() -> Callable[[Any], Any] | None:
    """Return the parent writer bound by a subagent task bridge, if any."""
    return _active_stream_writer.get()


@contextmanager
def bridged_stream_writer(writer: Callable[[Any], Any] | None) -> Iterator[None]:
    """Route nested custom events to the parent graph for the current task scope."""
    token = _active_stream_writer.set(writer if callable(writer) else None)
    try:
        yield
    finally:
        _active_stream_writer.reset(token)


def emit_custom_event(runtime: Any, payload: dict[str, Any]) -> bool:
    """Emit a custom event through the active bridge, else the local runtime writer."""
    writer = _active_stream_writer.get()
    if writer is None:
        writer = getattr(runtime, "stream_writer", None)
    if callable(writer):
        writer(payload)
        return True
    return False
