"""Optional AsyncPostgresStore lifecycle for cross-session Taiyi memories."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from langgraph.store.base import BaseStore
from langgraph.store.sqlite.aio import AsyncSqliteStore
from app.agents.new_chat.checkpointer import checkpoint_connection
import logging
import os

from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.agents.new_chat.checkpointer import get_postgres_connection_string
from app.config import config

logger = logging.getLogger(__name__)

_local_stack = AsyncExitStack()
_store_pool: AsyncConnectionPool | None = None
_store: BaseStore | None = None
_store_initialized: bool = False
_init_lock = asyncio.Lock()

DEFAULT_STORE_POOL_MAX_SIZE = int(os.getenv("STORE_POOL_MAX_SIZE", "5"))


async def get_memory_store() -> BaseStore | None:
    """Lazily initialize the optional dict-row backed AsyncPostgresStore."""
    global _store_pool, _store, _store_initialized

    if not config.LONG_TERM_MEMORY_ENABLED:
        return None

    if _store is not None and _store_initialized:
        return _store

    async with _init_lock:
        if _store is not None and _store_initialized:
            return _store

        if config.is_local:
            global _local_stack
            async with AsyncExitStack() as stack:
                conn = await stack.enter_async_context(
                    checkpoint_connection(isolation_level=None)
                )
                store = await stack.enter_async_context(
                    AsyncSqliteStore(conn, index=None)
                )
                await store.setup()
                _local_stack = stack.pop_all()
                _store = store
                _store_initialized = True
                return store

        opened_pool_here = False
        try:
            if _store_pool is None:
                _store_pool = AsyncConnectionPool(
                    conninfo=get_postgres_connection_string(),
                    max_size=DEFAULT_STORE_POOL_MAX_SIZE,
                    open=False,
                    kwargs={
                        "autocommit": True,
                        "prepare_threshold": 0,
                        "row_factory": dict_row,
                    },
                )
                await _store_pool.open()
                opened_pool_here = True

            if _store is None:
                _store = AsyncPostgresStore(_store_pool)

            if not _store_initialized:
                await _store.setup()
                _store_initialized = True
        except BaseException:
            if opened_pool_here and _store_pool is not None:
                try:
                    await _store_pool.close()
                except Exception:
                    logger.warning(
                        "Failed to close store pool after init error", exc_info=True
                    )
            _store_pool = None
            _store = None
            _store_initialized = False
            raise

    return _store


async def setup_memory_store_tables() -> None:
    """Ensure persistent store tables exist during FastAPI lifespan startup."""
    store = await get_memory_store()
    if store is not None:
        print("[MemoryStore] long-term memory tables ready")


async def close_memory_store() -> None:
    """Close the dedicated store connection pool and reset singleton state."""
    global _store_pool, _store, _store_initialized

    global _init_lock
    _init_lock = asyncio.Lock()
    pool = _store_pool
    _store_pool = None
    _store = None
    _store_initialized = False
    await _local_stack.aclose()
    if pool is not None:
        await pool.close()
        print("[MemoryStore] PostgreSQL connection pool closed")


async def guard_space_memory(space_id: int, *, deleting=False):
    """Fail closed on namespace reuse, including when the Store is disabled."""
    from fastapi import HTTPException
    from app.agents.new_chat.checkpointer import get_checkpointer

    prefix = ("spaces", str(space_id))
    store = await get_memory_store()
    if store is not None:
        if deleting:
            return
        exists = bool(await store.asearch(prefix, limit=1))
    elif config.is_local:
        conn = (await get_checkpointer()).conn
        tables = await conn.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='store'"
        )
        if not tables:
            return
        path = ".".join(prefix)
        exists = bool(
            await conn.execute_fetchall(
                "SELECT 1 FROM store WHERE prefix=? OR prefix LIKE ? LIMIT 1",
                (path, path + ".%"),
            )
        )
    else:
        from app.db import async_session_maker
        from sqlalchemy import text

        async with async_session_maker() as session:
            if not await session.scalar(text("SELECT to_regclass('store')")):
                return
            path = ".".join(prefix)
            exists = await session.scalar(
                text(
                    "SELECT 1 FROM store WHERE prefix=:path OR prefix LIKE :child LIMIT 1"
                ),
                {"path": path, "child": path + ".%"},
            )
    if exists:
        raise HTTPException(409, "Stored memories require cleanup before space reuse")


async def cleanup_space_memory(space_id: int):
    store = await get_memory_store()
    if store is None:
        return
    prefix = ("spaces", str(space_id))
    try:
        while items := await store.asearch(prefix, limit=100):
            for item in items:
                if item.namespace[:2] != prefix:
                    raise RuntimeError("Unexpected namespace")
                await store.adelete(item.namespace, item.key)
            if await store.aget(items[0].namespace, items[0].key):
                raise RuntimeError("Deletion incomplete")
    except Exception:
        logger.error("Memory cleanup failed for space %s", space_id)
        raise RuntimeError("Memory cleanup failed") from None
