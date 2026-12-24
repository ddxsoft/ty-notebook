"""Single API process admission and graceful shutdown."""

import asyncio
from contextlib import asynccontextmanager

_active = set()
_accepting = False


@asynccontextmanager
async def stream_lifetime():
    global _accepting
    _accepting = True
    try:
        yield
    finally:
        _accepting = False
        for task in tuple(_active):
            task.cancel()
        await asyncio.gather(*_active, return_exceptions=True)
        _active.clear()


@asynccontextmanager
async def active_stream():
    if not _accepting:
        raise RuntimeError("Chat is shutting down")
    task = asyncio.current_task()
    _active.add(task)
    try:
        yield
    finally:
        _active.discard(task)
