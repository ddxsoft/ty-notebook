"""Profile-specific LangGraph checkpoint lifecycle."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import aiosqlite
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.bootstrap import bootstrap
from app.config import config
from app.infrastructure.database.local import LocalDatabaseError, verified_instance_id

_pool: Any = None
_instance_id = None


def bound_instance():
    return _instance_id


_resources = AsyncExitStack()
_checkpointer: BaseCheckpointSaver | None = None
_checkpointer_initialized: bool = False
_init_lock = asyncio.Lock()

DEFAULT_POOL_MAX_SIZE = int(os.getenv("CHECKPOINTER_POOL_MAX_SIZE", "20"))


def get_postgres_connection_string() -> str:
    """Convert SQLAlchemy async DATABASE_URL to a psycopg3 connection string."""
    db_url = config.DATABASE_URL

    if db_url.startswith("postgresql+asyncpg://"):
        return db_url.replace("postgresql+asyncpg://", "postgresql://")

    if "+asyncpg" in db_url:
        return db_url.replace("+asyncpg", "")

    return db_url


@asynccontextmanager
async def checkpoint_connection(*, isolation_level=""):
    settings = bootstrap("local")
    expected = await verified_instance_id(settings)
    async with aiosqlite.connect(
        settings.checkpoint_path.as_uri() + "?mode=rw",
        uri=True,
        isolation_level=isolation_level,
    ) as conn:
        rows = await conn.execute_fetchall("SELECT instance_id FROM local_instance")
        if rows != [(expected,)]:
            raise LocalDatabaseError("checkpoint binding changed")
        for pragma in ("foreign_keys=ON", "busy_timeout=5000", "synchronous=NORMAL"):
            await conn.execute("PRAGMA " + pragma)
        if await conn.execute_fetchall("PRAGMA journal_mode") != [("wal",)]:
            raise LocalDatabaseError("checkpoint requires WAL")
        yield conn


async def get_checkpointer() -> BaseCheckpointSaver:
    global _instance_id, _pool, _checkpointer, _checkpointer_initialized, _resources
    async with _init_lock:
        if _checkpointer_initialized:
            return _checkpointer
        async with AsyncExitStack() as stack:
            pool = None
            if config.is_local:
                saver = AsyncSqliteSaver(
                    await stack.enter_async_context(checkpoint_connection())
                )
            else:
                from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
                from psycopg_pool import AsyncConnectionPool

                pool = AsyncConnectionPool(
                    conninfo=get_postgres_connection_string(),
                    max_size=DEFAULT_POOL_MAX_SIZE,
                    open=False,
                    kwargs={"autocommit": True, "prepare_threshold": 0},
                )
                stack.push_async_callback(pool.close)
                await pool.open()
                saver = AsyncPostgresSaver(pool)
            await saver.setup()
            if config.is_local:
                _instance_id = (
                    await saver.conn.execute_fetchall(
                        "SELECT instance_id FROM local_instance"
                    )
                )[0][0]
            _resources = stack.pop_all()
            _pool = pool
            _checkpointer = saver
            _checkpointer_initialized = True
            return saver


async def setup_checkpointer_tables() -> None:
    await get_checkpointer()


async def close_checkpointer() -> None:
    global _instance_id, _pool, _checkpointer, _checkpointer_initialized, _init_lock
    _instance_id = None
    _pool = _checkpointer = None
    _checkpointer_initialized = False
    _init_lock = asyncio.Lock()
    await _resources.aclose()
