"""Local SQLite 初始化、绑定校验与结构检查。

规则（设计 §3.4）：
- 空库只允许 ``init`` 创建；``init`` 完成后写入实例 ID 并校验版本。
- 业务库与配套检查点文件必须成对存在、写入同一实例 ID；禁止自动配对。
- 已初始化且版本正确时可重复 ``init``/``check``；已知旧版本只允许显式 ``upgrade``。
- 未知非空库、未版本化库、更高版本、不可写或损坏一律拒绝，不 stamp、不换库。
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, async_sessionmaker

from app.bootstrap import BACKEND_ROOT, current_settings
from app.infrastructure.database.engine import enable_wal, make_engine
from app.infrastructure.database.settings import DatabaseSettings

logger = logging.getLogger(__name__)

VERSION_TABLE = "local_alembic_version"
INSTANCE_TABLE = "local_instance"
INSTANCE_DDL = """
CREATE TABLE IF NOT EXISTS local_instance (
    id INTEGER NOT NULL,
    instance_id VARCHAR(36) NOT NULL,
    profile VARCHAR(16) NOT NULL,
    business_file VARCHAR(255) NOT NULL,
    checkpoint_file VARCHAR(255) NOT NULL,
    schema_version VARCHAR(64) NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (instance_id)
)
""".strip()

# 迁移与绑定表、LangGraph Saver 自管表、FTS5 内部表都不参与结构对比。
_ADMIN_TABLES = {VERSION_TABLE, INSTANCE_TABLE}
_SAVER_TABLES = {
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
    "writes",
    "store",
    "store_migrations",
}
_FTS_PREFIXES = ("documents_fts", "chunks_fts", "sqlite_")


class LocalDatabaseError(RuntimeError):
    """Local 数据库状态不允许继续启动或迁移。"""


def alembic_config(settings: DatabaseSettings):
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic_sqlite"))
    config.set_main_option("sqlalchemy.url", settings.url.replace("%", "%%"))
    return config


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config(_require_local()))
    head = script.get_current_head()
    if head is None:
        raise LocalDatabaseError("Local 迁移目录没有可用的 head")
    return head


def known_revisions() -> list[str]:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config(_require_local()))
    return [revision.revision for revision in script.walk_revisions()]


def _require_local() -> DatabaseSettings:
    settings = current_settings() or _bootstrap_local()
    if not settings.is_local:
        raise LocalDatabaseError("该命令只处理 Local 模式")
    return settings


def _bootstrap_local() -> DatabaseSettings:
    from app.bootstrap import bootstrap

    return bootstrap(required="local")


@contextmanager
def _maintenance_lock(settings: DatabaseSettings):
    # Both maintenance commands use the same OS-backed SQLite lock. Closing
    # the handle (including process exit) releases it without unlink races.
    database, checkpoint = _paths(_as_local(settings))
    _ensure_writable(database)
    with closing(sqlite3.connect(f"{checkpoint}.lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise LocalDatabaseError(
                "无法获取维护锁，请确认其他初始化或升级进程已退出"
            ) from exc
        yield


async def init_local(
    settings: DatabaseSettings, *, rebuild: bool = False
) -> dict[str, Any]:
    with _maintenance_lock(settings):
        return await _init_locked(settings, rebuild=rebuild)


async def _init_locked(
    settings: DatabaseSettings,
    *,
    rebuild: bool = False,
) -> dict[str, Any]:
    """创建或校验一套 Local 数据库；返回实例摘要。"""
    settings = _as_local(settings)
    db_path, checkpoint_path = _paths(settings)
    db_exists, checkpoint_exists = db_path.is_file(), checkpoint_path.is_file()

    if db_exists != checkpoint_exists:
        if not rebuild:
            raise LocalDatabaseError(
                "配套文件缺失：业务库与检查点文件必须成对存在；"
                "请恢复缺失文件，或确认后使用 --rebuild 重建"
            )
        _remove_pair(db_path, checkpoint_path)
        db_exists = checkpoint_exists = False

    if db_exists:
        await _verify_existing(settings)
        return _summary(settings, db_path, checkpoint_path, created=False)

    await asyncio.to_thread(_upgrade_database, settings)
    engine = make_engine(settings)
    try:
        await enable_wal(engine)
        instance_id = str(uuid.uuid4())
        await _write_business_binding(engine, settings, instance_id)
        await _backfill_local_search(engine)
    finally:
        await engine.dispose()

    _write_checkpoint_binding(checkpoint_path, settings, instance_id)
    await check_local(settings)
    return {
        **_summary(settings, db_path, checkpoint_path, created=True),
        "instance_id": instance_id,
    }


async def upgrade_local(
    settings: DatabaseSettings,
    *,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """显式升级已知旧版本；先备份两个文件再迁移。"""
    with _maintenance_lock(settings):
        result = await _upgrade_locked(settings, backup_dir=backup_dir)
        await asyncio.to_thread(_verify_live_pair, settings)
        return result


def _verify_live_pair(settings: DatabaseSettings) -> None:
    for path in _paths(settings):
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        ) as connection:
            _verify_integrity(connection, path.name)


def _verify_integrity(connection: sqlite3.Connection, name: str) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise LocalDatabaseError(f"{name} 完整性校验失败")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise LocalDatabaseError(f"{name} 外键校验失败")


async def _upgrade_locked(
    settings: DatabaseSettings, *, backup_dir: Path | None
) -> dict[str, Any]:
    settings = _as_local(settings)
    db_path, checkpoint_path = _paths(settings)
    if not db_path.is_file() or not checkpoint_path.is_file():
        raise LocalDatabaseError("升级前必须已有成对的业务库与检查点文件")

    engine = make_engine(settings)
    try:
        current = await _current_revision(engine)
        instance_id = await _read_business_instance_id(engine)
    finally:
        await engine.dispose()

    target = head_revision()
    if _read_checkpoint_binding(checkpoint_path) != instance_id:
        raise LocalDatabaseError("业务库与检查点文件的实例 ID 不一致，禁止升级")
    from app.config import config

    google = config.AUTH_TYPE == "GOOGLE"
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        has_oauth = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='oauth_account'"
            ).fetchone()
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(local_instance)")}
        if "auth_branch" in columns:
            branch = conn.execute("SELECT auth_branch FROM local_instance").fetchone()[
                0
            ]
            if branch != ("GOOGLE" if has_oauth else "LOCAL"):
                raise LocalDatabaseError(
                    "实例认证记录与 oauth_account 结构不一致，请恢复配套备份"
                )
    if has_oauth and not google:
        raise LocalDatabaseError(
            "不支持移除 Google 认证，请恢复 GOOGLE 配置或恢复切换前的备份"
        )
    enable_google = google and not has_oauth
    if current == target and not enable_google:
        await check_local(settings)
        return {**_summary(settings, db_path, checkpoint_path, created=False)}

    known = known_revisions()
    if current not in known:
        raise LocalDatabaseError(
            f"数据库版本 {current!r} 不在已知迁移历史内：拒绝升级，避免误盖版本"
        )

    if backup_dir is None:
        raise LocalDatabaseError("升级前必须提供 --backup-dir 以保存两个数据库的备份")
    await asyncio.to_thread(_backup_pair, db_path, checkpoint_path, backup_dir)

    if current != target:
        await asyncio.to_thread(_upgrade_database, settings)

    engine = make_engine(settings)
    try:
        await enable_wal(engine)
        await _write_business_binding(
            engine, settings, instance_id, enable_google=enable_google
        )
        await _backfill_local_search(engine)
    finally:
        await engine.dispose()
    # The checkpoint binding is immutable. Never recreate it during an upgrade.
    await check_local(settings)
    return {
        **_summary(settings, db_path, checkpoint_path, created=False),
        "from_revision": current,
        "to_revision": target,
    }


async def check_local(settings: DatabaseSettings) -> None:
    await verified_instance_id(settings)


async def verified_instance_id(settings: DatabaseSettings) -> str:
    """只读校验版本、绑定、认证结构与业务表结构。"""
    settings = _as_local(settings)
    db_path, checkpoint_path = _paths(settings)

    if not db_path.is_file():
        raise LocalDatabaseError("业务库不存在：请先执行 init")
    if not checkpoint_path.is_file():
        raise LocalDatabaseError("检查点文件不存在：禁止自动配对，请恢复或重建")

    engine = make_engine(_readonly_settings(settings))
    try:
        revision = await _current_revision(engine)
        if revision is None:
            raise LocalDatabaseError(
                f"业务库缺少 {VERSION_TABLE} 版本记录：拒绝启动，不自动 stamp"
            )
        target = head_revision()
        if revision != target:
            raise LocalDatabaseError(
                f"数据库版本 {revision!r} 与程序要求的 {target!r} 不一致："
                "请先备份并执行 upgrade"
            )

        binding = await _read_business_binding(engine)
        if binding is None:
            raise LocalDatabaseError("业务库缺少实例绑定记录：拒绝启动")

        checkpoint_binding = _read_checkpoint_binding(checkpoint_path)
        if checkpoint_binding is None:
            raise LocalDatabaseError("检查点文件缺少实例绑定记录：拒绝启动")
        if checkpoint_binding != binding:
            raise LocalDatabaseError(
                "业务库与检查点文件的实例 ID 不一致：禁止自动配对，请恢复正确文件"
            )

        differences = await _schema_differences(
            engine,
            include_search_tables=target
            in (
                "0003_search",
                "0004_executions",
                "0005_local_owner",
                "0006_reader_annotations",
            ),
        )
        if differences:
            preview = "；".join(differences[:10])
            raise LocalDatabaseError(f"结构差异 {len(differences)} 项：{preview}")
    finally:
        await engine.dispose()
    return binding


async def verify_local_startup(settings: DatabaseSettings) -> None:
    """启动期检查入口：只校验，不创建、不升级。"""
    await check_local(settings)


def verify_local_startup_sync(settings: DatabaseSettings) -> None:
    asyncio.run(verify_local_startup(settings))


def _as_local(settings: DatabaseSettings) -> DatabaseSettings:
    if not settings.is_local:
        raise LocalDatabaseError("该命令只处理 Local 模式")
    return settings


def _paths(settings: DatabaseSettings) -> tuple[Path, Path]:
    if settings.database_path is None or settings.checkpoint_path is None:
        raise LocalDatabaseError("Local 模式缺少业务库或检查点文件路径")
    return settings.database_path, settings.checkpoint_path


def _readonly_settings(settings: DatabaseSettings) -> DatabaseSettings:
    from dataclasses import replace

    database = settings.database_path
    assert database is not None
    uri = f"sqlite+aiosqlite:///file:{database.as_posix()}?mode=ro&uri=true"
    return replace(settings, url=uri)


def _ensure_writable(db_path: Path) -> None:
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LocalDatabaseError("数据目录不可写：拒绝创建数据库") from exc
    if not db_path.parent.is_dir():
        raise LocalDatabaseError("数据目录不是有效目录：拒绝创建数据库")


def _upgrade_database(settings: DatabaseSettings) -> None:
    from alembic import command
    from app.config import config

    cfg = alembic_config(settings)
    cfg.attributes["google"] = config.AUTH_TYPE == "GOOGLE"
    command.upgrade(cfg, "head")


def _remove_pair(db_path: Path, checkpoint_path: Path) -> None:
    for path in (db_path, checkpoint_path):
        for suffix in ("", "-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)


def _backup_pair(database: Path, checkpoint: Path, backup_dir: Path) -> None:
    """Block writers on both files while SQLite snapshots committed pages including WAL."""
    from contextlib import ExitStack

    backup_dir.mkdir(parents=True, exist_ok=True)
    if any(backup_dir.iterdir()):
        raise LocalDatabaseError("备份目录必须为空")
    with ExitStack() as stack:
        for path in (database, checkpoint):
            lock = stack.enter_context(
                closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True))
            )
            lock.execute("BEGIN IMMEDIATE")
        for path in (database, checkpoint):
            target = backup_dir / path.name
            target.touch(exist_ok=False)
            with (
                closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(target)) as dst,
            ):
                src.backup(dst)
                _verify_integrity(dst, target.name)


def _summary(
    settings: DatabaseSettings,
    db_path: Path,
    checkpoint_path: Path,
    *,
    created: bool,
) -> dict[str, Any]:
    return {
        "profile": settings.profile,
        "target": settings.target_id,
        "database": str(db_path),
        "checkpoint": str(checkpoint_path),
        "created": created,
    }


async def _current_revision(engine: AsyncEngine) -> str | None:
    async with engine.connect() as connection:
        if not await connection.run_sync(
            lambda sync_conn: inspect(sync_conn).has_table(VERSION_TABLE)
        ):
            return None
        row = (
            await connection.execute(text(f"SELECT version_num FROM {VERSION_TABLE}"))
        ).first()
        return str(row[0]) if row else None


async def _read_business_binding(engine: AsyncEngine) -> str | None:
    async with engine.connect() as connection:
        if not await connection.run_sync(
            lambda sync_conn: inspect(sync_conn).has_table(INSTANCE_TABLE)
        ):
            return None
        row = (
            await connection.execute(
                text(f"SELECT instance_id FROM {INSTANCE_TABLE} LIMIT 1")
            )
        ).first()
        return str(row[0]) if row else None


async def _read_business_instance_id(engine: AsyncEngine) -> str:
    instance_id = await _read_business_binding(engine)
    if instance_id is None:
        raise LocalDatabaseError("业务库缺少实例绑定记录")
    return instance_id


async def _write_business_binding(
    engine: AsyncEngine,
    settings: DatabaseSettings,
    instance_id: str,
    *,
    enable_google: bool = False,
) -> None:
    db_path, checkpoint_path = _paths(settings)
    from app.config import config

    async with engine.begin() as connection:
        await connection.exec_driver_sql("BEGIN IMMEDIATE")
        if enable_google:
            from app.db import OAuthAccount

            await connection.run_sync(OAuthAccount.__table__.create, checkfirst=True)
        await connection.execute(text(INSTANCE_DDL))
        columns = await connection.exec_driver_sql("PRAGMA table_info(local_instance)")
        names = {row[1] for row in columns}
        if (
            head_revision() in ("0005_local_owner", "0006_reader_annotations")
            and "owner_user_id" not in names
        ):
            await connection.exec_driver_sql(
                "ALTER TABLE local_instance ADD COLUMN owner_user_id TEXT"
            )
        if "auth_branch" not in names:
            await connection.exec_driver_sql(
                "ALTER TABLE local_instance ADD COLUMN auth_branch TEXT"
            )
        branch = "GOOGLE" if config.AUTH_TYPE == "GOOGLE" else "LOCAL"
        existing = (
            await connection.execute(
                text(f"SELECT instance_id FROM {INSTANCE_TABLE} LIMIT 1")
            )
        ).first()
        if existing is not None:
            if str(existing[0]) != instance_id:
                raise LocalDatabaseError("业务库实例 ID 与本次初始化不一致")
        else:
            await _insert_instance(
                connection,
                instance_id=instance_id,
                profile=settings.profile,
                business_file=db_path.name,
                checkpoint_file=checkpoint_path.name,
            )
        await connection.execute(
            text("UPDATE local_instance SET auth_branch=:branch WHERE instance_id=:id"),
            {"branch": branch, "id": instance_id},
        )


async def _insert_instance(
    connection: AsyncConnection,
    *,
    instance_id: str,
    profile: str,
    business_file: str,
    checkpoint_file: str,
) -> None:
    await connection.execute(
        text(
            f"INSERT INTO {INSTANCE_TABLE} "
            "(instance_id, profile, business_file, checkpoint_file, "
            "schema_version, created_at) VALUES (:instance_id, :profile, "
            ":business_file, :checkpoint_file, :schema_version, :created_at)"
        ),
        {
            "instance_id": instance_id,
            "profile": profile,
            "business_file": business_file,
            "checkpoint_file": checkpoint_file,
            "schema_version": VERSION_TABLE,
            "created_at": datetime.now(UTC).isoformat(),
        },
    )


def _read_checkpoint_binding(checkpoint_path: Path) -> str | None:
    connection = sqlite3.connect(checkpoint_path.as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute(
            f"SELECT instance_id FROM {INSTANCE_TABLE} LIMIT 1"
        ).fetchone()
        return str(row[0]) if row else None
    except sqlite3.DatabaseError as exc:
        raise LocalDatabaseError("检查点文件不可读或已损坏") from exc
    finally:
        connection.close()


async def _backfill_local_search(engine: AsyncEngine) -> None:
    """Populate missing projections after explicit init/upgrade, in small batches."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    import app.db as db
    from app.infrastructure.database.local_search import sync_projection
    from app.services.local_document_text import projection_text

    maker = async_sessionmaker(engine, expire_on_commit=False)
    last_id = 0
    while True:
        async with maker() as session:
            if not await session.scalar(
                text(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='documents_fts_content_map'"
                )
            ):
                return
            document_ids = list(
                (
                    await session.scalars(
                        text(
                            "SELECT d.id FROM documents d LEFT JOIN "
                            "documents_fts_content_map m ON m.document_id=d.id "
                            "WHERE m.document_id IS NULL AND d.id > :last "
                            "ORDER BY d.id LIMIT 100"
                        ),
                        {"last": last_id},
                    )
                ).all()
            )
            if not document_ids:
                return
            documents = (
                await session.scalars(
                    select(db.Document)
                    .options(selectinload(db.Document.chunks))
                    .where(db.Document.id.in_(document_ids))
                    .order_by(db.Document.id)
                )
            ).all()
            for document in documents:
                body = await projection_text(document, list(document.chunks))
                await sync_projection(session, document, body)
            await session.commit()
            last_id = document_ids[-1]


def _write_checkpoint_binding(
    checkpoint_path: Path,
    settings: DatabaseSettings,
    instance_id: str,
) -> None:
    db_path, _ = _paths(settings)
    connection = sqlite3.connect(checkpoint_path)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(INSTANCE_DDL)
        row = connection.execute(
            f"SELECT instance_id FROM {INSTANCE_TABLE} LIMIT 1"
        ).fetchone()
        if row is not None and str(row[0]) != instance_id:
            raise LocalDatabaseError("检查点文件已属于其他实例：禁止自动配对")
        if row is None:
            connection.execute(
                f"INSERT INTO {INSTANCE_TABLE} "
                "(instance_id, profile, business_file, checkpoint_file, "
                "schema_version, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    instance_id,
                    settings.profile,
                    db_path.name,
                    checkpoint_path.name,
                    VERSION_TABLE,
                    datetime.now(UTC).isoformat(),
                ),
            )
        connection.commit()
    finally:
        connection.close()


async def _verify_existing(settings: DatabaseSettings) -> None:
    engine = make_engine(settings)
    try:
        revision = await _current_revision(engine)
    finally:
        await engine.dispose()

    if revision is None:
        raise LocalDatabaseError("业务库非空但未版本化：拒绝 init，禁止自动 stamp")
    target = head_revision()
    if revision != target:
        if revision in known_revisions():
            raise LocalDatabaseError(
                f"数据库处于已知旧版本 {revision!r}：请先备份两个文件，再执行 upgrade"
            )
        raise LocalDatabaseError(
            f"数据库版本 {revision!r} 不可识别或高于程序版本：拒绝启动"
        )
    await check_local(settings)


def _is_internal(table: str) -> bool:
    if table in _ADMIN_TABLES or table in _SAVER_TABLES:
        return True
    return table.startswith(_FTS_PREFIXES)


async def _schema_differences(
    engine: AsyncEngine, *, include_search_tables: bool = True
) -> list[str]:
    def collect(sync_connection) -> list[str]:
        import app.db as db
        from app.infrastructure.database.local_search import LOCAL_SEARCH_TABLES

        expected = dict(db.Base.metadata.tables)
        if include_search_tables:
            expected.update(LOCAL_SEARCH_TABLES)
        if head_revision() in (
            "0004_executions",
            "0005_local_owner",
            "0006_reader_annotations",
        ):
            from app.infrastructure.database.executions_v1 import executions

            expected[executions.name] = executions
        inspector = inspect(sync_connection)
        actual_tables = set(inspector.get_table_names())
        differences: list[str] = []

        for name in sorted(set(expected) - actual_tables):
            differences.append(f"缺表 {name}")
        for name in sorted(actual_tables - set(expected)):
            if not _is_internal(name):
                differences.append(f"多余表 {name}")

        for name in sorted(set(expected) & actual_tables):
            differences.extend(_compare_table(inspector, expected[name], name))

        differences.extend(_compare_auth(inspector, actual_tables))
        if head_revision() in (
            "0005_local_owner",
            "0006_reader_annotations",
        ) and "owner_user_id" not in {
            col["name"] for col in inspector.get_columns(INSTANCE_TABLE)
        }:
            differences.append("缺列 local_instance.owner_user_id")
        if "auth_branch" in {
            col["name"] for col in inspector.get_columns(INSTANCE_TABLE)
        }:
            branch = sync_connection.exec_driver_sql(
                "SELECT auth_branch FROM local_instance"
            ).scalar_one()
            if branch != ("GOOGLE" if "oauth_account" in actual_tables else "LOCAL"):
                differences.append("实例认证记录与 oauth_account 结构不一致")
        return differences

    async with engine.connect() as connection:
        return await connection.run_sync(collect)


def _compare_table(inspector, table, name: str) -> list[str]:
    from sqlalchemy.schema import CreateIndex

    dialect = inspector.bind.dialect
    compiler = dialect.ddl_compiler(dialect, None)
    differences: list[str] = []
    expected_columns = {column.name: column for column in table.columns}
    actual_columns = {column["name"]: column for column in inspector.get_columns(name)}

    for column in sorted(set(expected_columns) - set(actual_columns)):
        differences.append(f"{name}.{column}: 缺列")
    for column in sorted(set(actual_columns) - set(expected_columns)):
        differences.append(f"{name}.{column}: 额外列")

    for column in sorted(set(expected_columns) & set(actual_columns)):
        expected = expected_columns[column]
        actual = actual_columns[column]
        if bool(expected.nullable) != bool(actual.get("nullable", True)):
            differences.append(f"{name}.{column}: 可空性不一致")
        if bool(expected.primary_key) != bool(actual.get("primary_key", False)):
            differences.append(f"{name}.{column}: 主键标记不一致")

        if expected.type.compile(dialect=dialect) != actual["type"].compile(
            dialect=dialect
        ):
            differences.append(f"{name}.{column}: 类型不一致")
        if compiler.get_column_default_string(expected) != actual["default"]:
            differences.append(f"{name}.{column}: 数据库默认值不一致")

    expected_fks = {
        (
            tuple(e.parent.name for e in fk.elements),
            tuple(e.target_fullname for e in fk.elements),
            (fk.ondelete or "").upper(),
        )
        for fk in table.foreign_key_constraints
    }
    actual_fks = {
        (
            tuple(fk["constrained_columns"]),
            tuple(f"{fk['referred_table']}.{c}" for c in fk["referred_columns"]),
            (fk["options"].get("ondelete") or "").upper(),
        )
        for fk in inspector.get_foreign_keys(name)
    }
    if expected_fks != actual_fks:
        differences.append(f"{name}: 外键不一致 {expected_fks} {actual_fks}")

    expected_uniques = {
        tuple(sorted(constraint.columns.keys()))
        for constraint in table.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    actual_uniques = {
        tuple(sorted(item.get("column_names") or []))
        for item in inspector.get_unique_constraints(name)
    }
    if expected_uniques != actual_uniques:
        differences.append(f"{name}: 唯一键不一致")

    # sqlite_master retains expression indexes that Inspector cannot reflect.
    expected_indexes = {
        idx.name: str(CreateIndex(idx).compile(dialect=dialect))
        for idx in table.indexes
    }
    actual_indexes = dict(
        inspector.bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (name,),
        ).all()
    )
    for key in sorted(expected_indexes.keys() | actual_indexes.keys()):
        if expected_indexes.get(key) != actual_indexes.get(key):
            differences.append(f"{name}.{key}: 索引不一致")
    return differences


def _compare_auth(inspector, actual_tables: set[str]) -> list[str]:
    import app.config as app_config

    expectations = app_config.config
    has_oauth = "oauth_account" in actual_tables
    if expectations.AUTH_TYPE == "GOOGLE" and not has_oauth:
        return ["认证结构缺少 oauth_account 表（Google 分支需显式迁移）"]
    if expectations.AUTH_TYPE != "GOOGLE" and has_oauth:
        return ["非 Google 认证却存在 oauth_account 表：认证分支不一致"]
    return []
