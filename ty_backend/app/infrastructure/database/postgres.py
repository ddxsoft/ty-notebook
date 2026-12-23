"""Server PostgreSQL 检查与升级守卫。

原则（设计 §3.4）：
- 连接前先解析并校验 ``DATABASE_URL``；检查失败即停，不写库。
- 扩展缺失且无权限时提示管理员预装 vector，不自动降级。
- 向量维度必须与模型配置一致；冲突时禁止写入，不改维、不删向量。
- 非空未版本化库先比较完整结构，禁止直接 stamp。
- setup_indexes 只在显式 init/upgrade 中调用，check 不补建。
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.bootstrap import BACKEND_ROOT
from app.infrastructure.database.engine import make_engine
from app.infrastructure.database.settings import DatabaseSettings

logger = logging.getLogger(__name__)

PG_DIMENSION_SQL = text(
    """
SELECT c.relname, format_type(a.atttypid, a.atttypmod)
FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
WHERE c.relnamespace = current_schema()::regnamespace
  AND c.relname IN ('documents','chunks') AND a.attname = 'embedding'
  AND NOT a.attisdropped
"""
)

REQUIRED_INDEXES = (
    "document_vector_index",
    "chucks_vector_index",
    "document_search_index",
    "chucks_search_index",
)

ADMIN_HINT = (
    "缺少 vector 扩展：请管理员在目标库执行 CREATE EXTENSION vector，"
    "应用不会自动创建或降级"
)


class ServerDatabaseError(RuntimeError):
    """Server 数据库状态不允许继续启动或迁移。"""


async def check_server(settings: DatabaseSettings) -> None:
    """只读检查扩展、向量维度与索引；不补建任何结构。"""
    engine = make_engine(settings, pooled=False)
    try:
        async with engine.connect() as connection:
            extension = (
                await connection.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname='vector'")
                )
            ).first()
            if extension is None:
                raise ServerDatabaseError(ADMIN_HINT)

            from alembic.script import ScriptDirectory
            head = ScriptDirectory(str(BACKEND_ROOT / "alembic")).get_current_head()
            if not head or await _revision(connection) != head:
                raise ServerDatabaseError("PG 版本不匹配，请先执行显式迁移")
            rows = (await connection.execute(PG_DIMENSION_SQL)).all()
            if len(rows) != 2:
                raise ServerDatabaseError(
                    "documents/chunks 缺少 embedding 列：禁止启动，请先迁移"
                )
            expected = _expected_dimension()
            for relname, formatted in rows:
                match = re.search(r"vector\((\d+)\)", str(formatted))
                if match is None:
                    raise ServerDatabaseError(
                        f"{relname}.embedding 不是 vector 类型：{formatted}"
                    )
                actual = int(match.group(1))
                if actual != expected:
                    raise ServerDatabaseError(
                        f"{relname}.embedding 维度 {actual} 与配置 {expected} 冲突："
                        "禁止写入；本版不改维、不删向量"
                    )

            index_names = {
                row[0]
                for row in (
                    await connection.execute(
                        text(
                            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
                        )
                    )
                ).all()
            }
            missing = [name for name in REQUIRED_INDEXES if name not in index_names]
            if missing:
                raise ServerDatabaseError(
                    f"缺少向量/全文索引 {missing}：请执行 init 创建（check 不补建）"
                )

            await _check_auth_structure(connection)
    finally:
        await engine.dispose()


async def upgrade_server(
    settings: DatabaseSettings,
    *,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """按原 Alembic 链升级；空库允许，非空未版本化库拒绝。"""
    engine = make_engine(settings, pooled=False)
    try:
        async with engine.connect() as connection:
            version = await _revision(connection)
            tables = await connection.run_sync(
                lambda sync_connection: sorted(
                    inspect(sync_connection).get_table_names()
                )
            )
    finally:
        await engine.dispose()

    if version is None and tables:
        raise ServerDatabaseError(
            "非空未版本化 PG 库：禁止直接 stamp；请先比较完整结构并显式确认迁移路径"
        )

    if backup_dir is not None:
        raise ServerDatabaseError("--backup-dir 仅用于 SQLite，PG 升级前请使用外部备份并验证恢复")

    await asyncio.to_thread(_run_alembic_upgrade, settings)

    engine = make_engine(settings, pooled=False)
    try:
        await _create_required_indexes(engine)
        await _ensure_oauth_structure(engine)
    finally:
        await engine.dispose()

    await check_server(settings)
    return {
        "profile": settings.profile,
        "target": settings.target_id,
        "from_revision": version,
        "tags": ["pg"],
    }


async def _create_required_indexes(engine: AsyncEngine) -> None:
    import app.db as db

    await db.setup_indexes(engine)


async def _ensure_oauth_structure(engine: AsyncEngine) -> None:
    import app.config as app_config

    if app_config.config.AUTH_TYPE != "GOOGLE":
        return
    import app.db as db

    async with engine.begin() as connection:
        tables = await connection.run_sync(
            lambda sync_connection: set(inspect(sync_connection).get_table_names())
        )
        if "oauth_account" in tables:
            return
        await connection.run_sync(
            lambda sync_connection: db.OAuthAccount.__table__.create(sync_connection)
        )
    await _verify_oauth_foreign_key(engine)


async def _verify_oauth_foreign_key(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT 1 FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid "
                    "WHERE t.relname = 'oauth_account' AND c.contype = 'f' LIMIT 1"
                )
            )
        ).first()
    if row is None:
        raise ServerDatabaseError("oauth_account 缺少指向 user.id 的外键")


async def _check_auth_structure(connection: AsyncConnection) -> None:
    import app.config as app_config

    tables = set(
        await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).get_table_names()
        )
    )
    google = app_config.config.AUTH_TYPE == "GOOGLE"
    if google and "oauth_account" not in tables:
        raise ServerDatabaseError(
            "Google 认证缺少 oauth_account 表：请显式 init 创建后重试"
        )
    if not google and "oauth_account" in tables:
        raise ServerDatabaseError(
            "非 Google 认证却存在 oauth_account 表：认证分支不一致"
        )


def _expected_dimension() -> int:
    import app.config as app_config

    dimension = int(app_config.config.embedding_dimension)
    if not dimension:
        raise ServerDatabaseError(
            "无法确定向量维度：请配置 EMBEDDING_MODEL 或 OPENAI_EMBEDDING_DIMENSION"
        )
    return dimension


async def _revision(connection: AsyncConnection) -> str | None:
    has_table = await connection.run_sync(
        lambda sync_connection: inspect(sync_connection).has_table("alembic_version")
    )
    if not has_table:
        return None
    row = (
        await connection.execute(text("SELECT version_num FROM alembic_version"))
    ).first()
    return str(row[0]) if row else None


def _run_alembic_upgrade(settings: DatabaseSettings) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", settings.url.replace("%","%%"))
    command.upgrade(config, "head")
