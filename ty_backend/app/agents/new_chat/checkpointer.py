"""
PostgreSQL-based checkpointer for LangGraph agents.

Uses `psycopg_pool.AsyncConnectionPool` so concurrent SSE streams safely share
pooled connections instead of contending on a single psycopg connection.
"""

import asyncio
import os

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from app.config import config

_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None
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


async def get_checkpointer() -> AsyncPostgresSaver:
    """Get or lazily initialize the pooled AsyncPostgresSaver singleton."""
    global _pool, _checkpointer, _checkpointer_initialized

    if _checkpointer is not None and _checkpointer_initialized:
        return _checkpointer

    async with _init_lock:
        if _pool is None:
            conn_string = get_postgres_connection_string()
            _pool = AsyncConnectionPool(
                conninfo=conn_string,
                max_size=DEFAULT_POOL_MAX_SIZE,
                open=False,
                kwargs={
                    "autocommit": True,
                    "prepare_threshold": 0,
                },
            )
            await _pool.open()

        if _checkpointer is None:
            _checkpointer = AsyncPostgresSaver(_pool)

        if not _checkpointer_initialized:
            await _checkpointer.setup()
            _checkpointer_initialized = True

    return _checkpointer


async def setup_checkpointer_tables() -> None:
    """Ensure checkpoint tables exist during FastAPI lifespan startup."""
    await get_checkpointer()
    print("[Checkpointer] PostgreSQL pooled checkpoint tables ready")


async def close_checkpointer() -> None:
    """Close the PostgreSQL checkpointer connection pool on shutdown."""
    global _pool, _checkpointer, _checkpointer_initialized

    if _pool is not None:
        await _pool.close()
        _pool = None
        _checkpointer = None
        _checkpointer_initialized = False
        print("[Checkpointer] PostgreSQL connection pool closed")
