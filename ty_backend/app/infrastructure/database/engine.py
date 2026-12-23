"""引擎工厂：统一 API 与任务的连接策略。

本模块不得反向导入 ORM（``app.db``）：API、任务与迁移入口都只依赖
解析后的 :class:`DatabaseSettings`，避免导入期构造表结构或模型。

SQLite 约定（每条连接）：
- ``foreign_keys=ON``
- ``busy_timeout=5000``
- ``synchronous=NORMAL``
- 仅初始化器把 ``journal_mode`` 切换到 WAL 并检查返回值
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.bootstrap import bootstrap
from app.infrastructure.database.settings import DatabaseSettings

logger = logging.getLogger(__name__)

SQLITE_BUSY_TIMEOUT_MS = 5000
SQLITE_SYNCHRONOUS = "NORMAL"

_TASK_ENGINE_ATTR = "taiyi_engine"
_PRAGMA_LISTENER_ATTR = "_taiyi_sqlite_pragmas"


def make_engine(
    settings: DatabaseSettings | None = None,
    *,
    pooled: bool = True,
) -> AsyncEngine:
    """按解析结果创建引擎；Local 立即注册逐连接参数。"""
    resolved = settings or bootstrap()
    kwargs: dict[str, object] = {"echo": False}
    if not pooled:
        # 任务在自己的事件循环里创建并销毁引擎，不跨循环复用连接。
        kwargs["poolclass"] = NullPool

    if resolved.is_local:
        kwargs["connect_args"] = {"timeout": SQLITE_BUSY_TIMEOUT_MS / 1000}

    engine = create_async_engine(resolved.url, **kwargs)
    if resolved.is_local:
        register_sqlite_pragmas(engine)
    return engine


def register_sqlite_pragmas(engine: AsyncEngine) -> None:
    """在 ``sync_engine`` 的 connect 事件上逐连接设置参数；可重复调用。"""
    if engine.dialect.name != "sqlite":
        return
    if getattr(engine.sync_engine, _PRAGMA_LISTENER_ATTR, False):
        return

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
            cursor.execute(f"PRAGMA synchronous={SQLITE_SYNCHRONOUS}")
        finally:
            cursor.close()

    setattr(engine.sync_engine, _PRAGMA_LISTENER_ATTR, True)


async def enable_wal(engine: AsyncEngine) -> None:
    """把 SQLite 业务库切换到 WAL 并检查返回值；PG 不做任何事。"""
    if engine.dialect.name != "sqlite":
        return

    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        result = await connection.execute(text("PRAGMA journal_mode=WAL"))
        mode = result.scalar_one()

    if str(mode).lower() != "wal":
        raise RuntimeError(f"SQLite WAL 未启用：journal_mode={mode!r}")
    logger.info("sqlite journal_mode=wal enabled")


def make_task_session_maker(
    settings: DatabaseSettings | None = None,
) -> async_sessionmaker[AsyncSession]:
    """创建任务专用 session maker，并把引擎挂在其上以便统一释放。"""
    engine = make_engine(settings, pooled=False)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    setattr(maker, _TASK_ENGINE_ATTR, engine)
    return maker


async def dispose_session_maker(maker: async_sessionmaker[AsyncSession]) -> None:
    """释放 session maker 持有的任务引擎。"""
    engine = getattr(maker, _TASK_ENGINE_ATTR, None)
    if engine is not None:
        await engine.dispose()
        setattr(maker, _TASK_ENGINE_ATTR, None)


@asynccontextmanager
async def task_session(
    settings: DatabaseSettings | None = None,
) -> AsyncIterator[AsyncSession]:
    """任务会话上下文：退出时关闭会话并释放引擎。"""
    maker = make_task_session_maker(settings)
    try:
        async with maker() as session:
            yield session
    finally:
        await dispose_session_maker(maker)
