"""M5 离线迁移、核验、备份与恢复。

设计边界（设计 §6）：
- 源 PostgreSQL 只读，所有读取发生在同一个 REPEATABLE READ 快照内。
- 目标只能是非空检查通过的新目录；实际写入发生在同盘暂存目录，核验通过后才改名。
- 不复制向量、Saver 状态、队列与派生索引；Local 侧重建 FTS。
- 报告只含计数、标识和摘要，不含连接串、令牌、正文或文件内容。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine

if TYPE_CHECKING:
    import psycopg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DB_NAME = "ty-notebook.db"
CHECKPOINT_NAME = "ty-notebook.checkpoints.db"
FILES_DIR = "files"
EXPORT_DIR = "exports"
STAGING_MARKER = ".m5-staging"
MANIFEST_NAME = "manifest.json"
FORMAT_VERSION = 1

SAVER_TABLES = {
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
    "writes",
    "store",
    "store_migrations",
}
LOCAL_ONLY_TABLES = {
    "local_instance",
    "local_alembic_version",
    "local_import_jobs",
    "documents_fts",
    "documents_fts_content_map",
    "documents_fts_pending_delete",
    "oauth_account",
}
FILE_PATH_COLUMNS = {
    "podcasts": ("file_location",),
    "book_jobs": ("artifact_path",),
}
GENERATED_COLUMNS = {"new_chat_threads": ("session_uuid",)}
TERMINAL_TRANSLATION = {"completed", "failed", "cancelled"}
TERMINAL_BOOK_JOB = {"completed", "failed", "cancelled", "succeeded", "success"}
SKIPPED_FILE_DIRS = {"logs", "celery", "temp_audio", "__pycache__"}


class M5Error(RuntimeError):
    """M5 工具的可预期失败。"""


class M5BlockedError(M5Error):
    """数据或前置条件不满足，禁止继续（退出码 1）。"""


class M5UsageError(M5Error):
    """参数或运行错误（退出码 2）。"""


# --------------------------------------------------------------------------
# 环境与设置


def local_url(database: Path) -> str:
    return f"sqlite+aiosqlite:///{database.as_posix()}"


def target_layout(target: Path) -> dict[str, Path]:
    target = target.resolve()
    files = target / FILES_DIR
    return {
        "target": target,
        "database": target / DB_NAME,
        "checkpoint": target / CHECKPOINT_NAME,
        "files": files,
        "exports": files / EXPORT_DIR,
    }


def local_process_env(layout: dict[str, Path], *, auth_branch: str) -> dict[str, str]:
    """给 Local 迁移/索引子进程的隔离环境。"""
    env = dict(os.environ)
    env.update(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": local_url(layout["database"]),
            "TASK_FILE_ROOT": str(layout["files"]),
            "WRITING_EXPORT_DIR": str(layout["exports"]),
            "AUTH_TYPE": auth_branch,
            "LONG_TERM_MEMORY_ENABLED": "FALSE",
            "ZENKB_ENABLED": "FALSE",
            "SECRET_KEY": env.get("SECRET_KEY") or "m5-offline-only",
        }
    )
    for key in (
        "TASK_INSTANCE_ID",
        "TASK_NAMESPACE_FINGERPRINT",
        "EMBEDDING_MODEL",
        "M5_SOURCE_URL",
        "M5_SOURCE_FILES",
    ):
        env.pop(key, None)
    return env


# --------------------------------------------------------------------------
# 源库只读快照


def _source_dsn(url: str) -> str:
    if not url:
        raise M5UsageError("缺少 M5_SOURCE_URL")
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    if not dsn.startswith("postgresql://"):
        raise M5UsageError("M5_SOURCE_URL 必须是 PostgreSQL 连接串")
    return dsn


@contextmanager
def source_snapshot(url: str) -> Iterator[psycopg.Connection]:
    """在同一 REPEATABLE READ 只读事务中读取源库。"""
    import psycopg
    from psycopg.rows import dict_row

    connection = psycopg.connect(
        _source_dsn(url),
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=10,
    )
    try:
        connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = connection.execute("SHOW transaction_read_only").fetchone()
        if not row or row["transaction_read_only"] != "on":
            raise M5BlockedError("源库未进入只读事务")
        yield connection
    finally:
        with contextlib.suppress(psycopg.Error):
            connection.execute("ROLLBACK")
        connection.close()


def detect_auth_branch(url: str) -> str:
    """只读判断源库认证分支；失败按运行错误处理。"""
    with source_snapshot(url) as connection:
        row = connection.execute(
            "SELECT to_regclass('public.oauth_account') AS name"
        ).fetchone()
        return "GOOGLE" if row and row["name"] else "JWT"


def server_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    if len(heads) != 1:
        raise M5UsageError(f"Server 迁移历史必须只有一个 head，实际 {len(heads)}")
    return heads[0]


def local_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic_sqlite"))
    head = ScriptDirectory.from_config(config).get_current_head()
    if head is None:
        raise M5UsageError("Local 迁移目录没有 head")
    return head


# --------------------------------------------------------------------------
# 元数据与盘点


def business_tables() -> list:
    import app.db as db

    return list(db.Base.metadata.sorted_tables)


def _table_columns(table) -> list[str]:
    return [column.name for column in table.columns]


def _pk_columns(table) -> list[str]:
    return [column.name for column in table.primary_key.columns]


def _excluded_columns(table) -> list[str]:
    excluded = {"embedding"}
    excluded.update(FILE_PATH_COLUMNS.get(table.name, ()))
    excluded.update(GENERATED_COLUMNS.get(table.name, ()))
    return [name for name in _table_columns(table) if name in excluded]


def _row_key(table, row: dict[str, Any]) -> str:
    keys = _pk_columns(table)
    return "|".join(str(row.get(name)) for name in keys)


def _normalize(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(key): _normalize(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_normalize(item) for item in value]
    if isinstance(value, float):
        return repr(value)
    return value


def _digest_rows(
    table,
    rows: list[dict[str, Any]],
    excluded: list[str],
) -> dict[str, Any]:
    keys = _pk_columns(table)
    lines = []
    for row in rows:
        cleaned = {key: value for key, value in row.items() if key not in excluded}
        lines.append(
            json.dumps(_normalize(cleaned), ensure_ascii=False, sort_keys=True)
        )
    lines.sort()
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return {
        "count": len(rows),
        "pk": keys,
        "digest": digest,
        "excluded": sorted(excluded),
    }


def _table_names(connection: psycopg.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    ).fetchall()
    return [row["tablename"] for row in rows]


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _source_count(connection: psycopg.Connection, table: str) -> int:
    return int(
        connection.execute(f"SELECT count(*) AS n FROM {_quote(table)}").fetchone()["n"]
    )


def _source_rows(connection: psycopg.Connection, table: str) -> list[dict[str, Any]]:
    return connection.execute(f"SELECT * FROM {_quote(table)}").fetchall()


def _unfinished(connection: psycopg.Connection, tables: set[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    if "translation_jobs" in tables:
        rows = connection.execute(
            "SELECT status, count(*) AS n FROM translation_jobs GROUP BY status"
        ).fetchall()
        result["translation_jobs"] = sum(
            row["n"] for row in rows if row["status"] not in TERMINAL_TRANSLATION
        )
    if "book_jobs" in tables:
        rows = connection.execute(
            "SELECT status, count(*) AS n FROM book_jobs GROUP BY status"
        ).fetchall()
        result["book_jobs"] = sum(
            row["n"] for row in rows if row["status"] not in TERMINAL_BOOK_JOB
        )
    return result


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _safe_under(base: Path, candidate: Path) -> Path:
    base = base.resolve()
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base):
        raise M5BlockedError(f"文件路径越界：{candidate.name}")
    return resolved


def _relative_file(base: Path, value: str, *, table: str, row_id: Any) -> Path:
    if not value:
        raise M5BlockedError(f"{table} 第 {row_id} 行缺少文件路径")
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = base / candidate
    return _safe_under(base, candidate)


def _discover_files(
    connection: psycopg.Connection,
    tables: set[str],
    source_files: Path,
    source_export: Path,
) -> list[dict[str, Any]]:
    """返回持久文件与临时原件清单；只记录相对路径和摘要。"""
    entries: list[dict[str, Any]] = []
    if "podcasts" in tables:
        rows = connection.execute(
            "SELECT id, file_location FROM podcasts "
            "WHERE file_location IS NOT NULL AND file_location <> '' ORDER BY id"
        ).fetchall()
        for row in rows:
            path = _relative_file(
                source_files, row["file_location"], table="podcasts", row_id=row["id"]
            )
            relative = path.relative_to(source_files.resolve()).as_posix()
            entries.append(
                {
                    "kind": "podcast",
                    "table": "podcasts",
                    "row_id": row["id"],
                    "column": "file_location",
                    "relative": relative,
                    "source": path,
                    "required": True,
                }
            )
    if "book_jobs" in tables:
        rows = connection.execute(
            "SELECT id, artifact_path FROM book_jobs "
            "WHERE artifact_path IS NOT NULL AND artifact_path <> '' ORDER BY id"
        ).fetchall()
        for row in rows:
            value = str(row["artifact_path"])
            candidate = Path(value)
            if candidate.is_absolute():
                raise M5BlockedError(f"book_jobs 第 {row['id']} 行使用绝对导出路径")
            path = _safe_under(source_export, source_export / candidate)
            relative = path.relative_to(source_export.resolve()).as_posix()
            entries.append(
                {
                    "kind": "artifact",
                    "table": "book_jobs",
                    "row_id": row["id"],
                    "column": "artifact_path",
                    "relative": relative,
                    "source": path,
                    "required": True,
                }
            )
    if "reader_items" in tables:
        rows = connection.execute(
            "SELECT id, item_metadata FROM reader_items "
            "WHERE item_metadata IS NOT NULL ORDER BY id"
        ).fetchall()
        for row in rows:
            metadata = row["item_metadata"] or {}
            staged = (metadata.get("_local_parse") or {}).get("staged_path")
            if not staged:
                continue
            candidate = Path(str(staged))
            if candidate.is_absolute():
                raise M5BlockedError(f"reader_items 第 {row['id']} 行使用绝对暂存路径")
            path = _safe_under(source_files, source_files / candidate)
            entries.append(
                {
                    "kind": "transient",
                    "table": "reader_items",
                    "row_id": row["id"],
                    "column": None,
                    "relative": path.relative_to(source_files.resolve()).as_posix(),
                    "source": path,
                    "required": False,
                }
            )
    return entries


def _database_size(connection: psycopg.Connection) -> int:
    row = connection.execute(
        "SELECT pg_database_size(current_database()) AS n"
    ).fetchone()
    return int(row["n"])


def _table_digests(
    connection: psycopg.Connection, tables: list
) -> tuple[dict[str, Any], dict[str, int]]:
    digests: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for table in tables:
        rows = _source_rows(connection, table.name)
        counts[table.name] = len(rows)
        digests[table.name] = _digest_rows(table, rows, _excluded_columns(table))
    return digests, counts


def inventory(
    connection: psycopg.Connection,
    *,
    source_files: Path,
    source_export: Path,
    memory_enabled: bool,
) -> dict[str, Any]:
    """盘点源库；返回可供预检与复制共同使用的快照描述。"""
    tables = business_tables()
    expected = [table.name for table in tables]
    actual = _table_names(connection)
    actual_set = set(actual)
    expected_set = set(expected)

    version_row = None
    if "alembic_version" in actual_set:
        version_row = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()

    unknown = sorted(actual_set - expected_set - SAVER_TABLES - {"alembic_version"})
    missing = sorted(expected_set - actual_set)
    auth_branch = "GOOGLE" if "oauth_account" in actual_set else "JWT"

    files = _discover_files(connection, actual_set, source_files, source_export)
    missing_persistent = [
        entry for entry in files if entry["required"] and not entry["source"].is_file()
    ]
    missing_transient = [
        entry
        for entry in files
        if not entry["required"] and not entry["source"].is_file()
    ]

    store_rows = 0
    if "store" in actual_set:
        store_rows = _source_count(connection, "store")

    fk_row = connection.execute(
        "SELECT count(*) AS n FROM pg_constraint "
        "WHERE contype = 'f' AND connamespace = 'public'::regnamespace"
    ).fetchone()

    return {
        "tables": tables,
        "expected": expected,
        "actual": actual,
        "unknown": unknown,
        "missing": missing,
        "revision": version_row["version_num"] if version_row else None,
        "auth_branch": auth_branch,
        "counts": {
            name: _source_count(connection, name)
            for name in expected
            if name in actual_set
        },
        "foreign_keys": int(fk_row["n"]) if fk_row else 0,
        "unfinished": _unfinished(connection, actual_set),
        "files": files,
        "missing_persistent": missing_persistent,
        "missing_transient": missing_transient,
        "store_rows": store_rows,
        "memory_enabled": memory_enabled,
        "database_size": _database_size(connection),
    }


def evaluate_preflight(
    plan: dict[str, Any],
    *,
    target: Path,
    target_files: Path,
    report: Path,
    source_files: Path,
    source_export: Path,
) -> dict[str, Any]:
    """把盘点结果转成检查项；blockers 非空时禁止复制。"""
    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def check(key: str, ok: bool, detail: str) -> None:
        checks.append({"id": key, "ok": bool(ok), "detail": detail})

    target = target.resolve()
    exists = target.exists()
    empty = (not exists) or (target.is_dir() and not any(target.iterdir()))
    check(
        "target_empty", empty, "目标不存在或为空目录" if empty else "目标非空，拒绝覆盖"
    )

    overlap = False
    for base in (source_files, source_export):
        try:
            target.relative_to(base.resolve())
            overlap = True
        except ValueError:
            pass
    check("target_not_source", not overlap, "目标与源目录不重叠")

    try:
        report.resolve().relative_to(target)
        report_inside = True
    except ValueError:
        report_inside = False
    check("report_external", not report_inside, "报告位于目标之外")

    head = server_head()
    check(
        "source_version",
        plan["revision"] == head,
        f"源版本 {plan['revision']} / 期望 {head}",
    )
    check(
        "source_tables",
        not plan["unknown"] and not plan["missing"],
        f"未知表 {len(plan['unknown'])}，缺失表 {len(plan['missing'])}",
    )
    unfinished = {k: v for k, v in plan["unfinished"].items() if v}
    check("unfinished_jobs", not unfinished, f"未结束任务 {unfinished}")
    check(
        "memory_exportable",
        not (plan["memory_enabled"] or plan["store_rows"]),
        "长期记忆未提供导出器，存在数据或已启用时阻断",
    )
    check(
        "files_persistent",
        not plan["missing_persistent"],
        f"缺失持久文件 {len(plan['missing_persistent'])} 个",
    )

    for entry in plan["missing_transient"]:
        warnings.append(
            {
                "id": "file_transient_missing",
                "table": entry["table"],
                "row_id": entry["row_id"],
                "path": entry["relative"],
                "detail": "临时原件缺失，仅告警并跳过",
            }
        )

    free = shutil.disk_usage(target.parent if target.parent.exists() else Path("."))
    required = plan["database_size"] + sum(
        _file_size(entry["source"]) for entry in plan["files"]
    )
    check(
        "space_available",
        free.free > required * 1.05,
        f"需要约 {required} 字节，可用 {free.free} 字节",
    )

    blockers = [
        item for item in checks if not item["ok"] and item["id"] != "report_external"
    ]
    return {
        "checks": checks,
        "warnings": warnings,
        "blocked": bool(blockers),
        "blockers": [item["id"] for item in blockers],
        "required_bytes": required,
        "target": {
            "exists": exists,
            "empty": empty,
            "database": str(target / DB_NAME),
            "files": str(target_files),
        },
    }


# --------------------------------------------------------------------------
# 复制


def _copy_files(
    plan: dict[str, Any],
    files_root: Path,
    exports_root: Path,
    final_files: Path,
) -> tuple[list[dict[str, Any]], dict[tuple[str, str, str], str]]:
    copied: list[dict[str, Any]] = []
    mapping: dict[tuple[str, str, str], str] = {}
    files_root.mkdir(parents=True, exist_ok=True)
    exports_root.mkdir(parents=True, exist_ok=True)
    for entry in plan["files"]:
        if not entry["source"].is_file():
            continue
        destination = files_root / entry["relative"]
        if entry["kind"] == "artifact":
            destination = exports_root / entry["relative"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry["source"], destination)
        payload = destination.read_bytes()
        copied.append(
            {
                "path": (
                    f"{EXPORT_DIR}/{entry['relative']}"
                    if entry["kind"] == "artifact"
                    else entry["relative"]
                ),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "size": len(payload),
                "kind": entry["kind"],
            }
        )
        if entry["kind"] == "podcast":
            mapping[(entry["table"], str(entry["row_id"]), entry["column"])] = str(
                final_files / entry["relative"]
            )
        elif entry["kind"] == "artifact":
            mapping[(entry["table"], str(entry["row_id"]), entry["column"])] = entry[
                "relative"
            ]
    return copied, mapping


def _shape_row(
    table,
    row: dict[str, Any],
    *,
    mapping: dict[tuple[str, str, str], str],
) -> dict[str, Any]:
    target_columns = _table_columns(table)
    source_columns = set(row)
    shaped: dict[str, Any] = {}
    row_id = _row_key(table, row)
    for column in target_columns:
        if column == "embedding":
            shaped[column] = None
            continue
        key = (table.name, row_id, column)
        if key in mapping:
            shaped[column] = mapping[key]
            continue
        if column in row:
            shaped[column] = row[column]
            continue
        if table.name in GENERATED_COLUMNS and column in GENERATED_COLUMNS[table.name]:
            shaped[column] = str(uuid.uuid4())
            continue
        if column in _pk_columns(table):
            raise M5BlockedError(f"{table.name} 缺少主键列 {column}")
        shaped[column] = None
    if source_columns - set(target_columns):
        extra = sorted(source_columns - set(target_columns))
        raise M5BlockedError(f"{table.name} 存在目标不支持的列：{extra}")
    return shaped


def _sqlite_engine(database: Path) -> Engine:
    return create_engine(f"sqlite+pysqlite:///{database.as_posix()}")


def _copy_rows(
    connection: psycopg.Connection,
    database: Path,
    tables: list,
    mapping: dict[tuple[str, str, str], str],
) -> dict[str, Any]:
    engine = _sqlite_engine(database)
    digests: dict[str, Any] = {}
    try:
        with engine.begin() as transaction:
            for table in tables:
                rows = _source_rows(connection, table.name)
                excluded = _excluded_columns(table)
                digests[table.name] = _digest_rows(table, rows, excluded)
                shaped = [_shape_row(table, row, mapping=mapping) for row in rows]
                for start in range(0, len(shaped), 500):
                    batch = shaped[start : start + 500]
                    if batch:
                        transaction.execute(table.insert(), batch)
    finally:
        engine.dispose()
    return digests


def _read_instance(database: Path) -> dict[str, str]:
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT instance_id, profile, schema_version, auth_branch "
            "FROM local_instance LIMIT 1"
        ).fetchone()
        version = connection.execute(
            "SELECT version_num FROM local_alembic_version"
        ).fetchone()
    finally:
        connection.close()
    if row is None or version is None:
        raise M5BlockedError("目标缺少实例绑定或版本记录")
    return {
        "instance_id": str(row[0]),
        "profile": str(row[1]),
        "schema_version": str(version[0]),
        "binding_version": str(row[2]),
        "auth_branch": str(row[3]) if row[3] else "",
    }


def _read_checkpoint_instance(checkpoint: Path) -> str:
    connection = sqlite3.connect(checkpoint.as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute(
            "SELECT instance_id FROM local_instance LIMIT 1"
        ).fetchone()
    except sqlite3.DatabaseError as exc:
        raise M5BlockedError("检查点文件不可读或结构不正确") from exc
    finally:
        connection.close()
    if row is None:
        raise M5BlockedError("检查点文件缺少实例绑定记录")
    return str(row[0])


def _run_local(command: list[str], layout: dict[str, Path], auth_branch: str) -> None:
    result = subprocess.run(
        [sys.executable, "-B", *command],
        cwd=str(BACKEND_ROOT),
        env=local_process_env(layout, auth_branch=auth_branch),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()[-2000:]
        raise M5BlockedError(f"{' '.join(command)} 失败（{result.returncode}）：{tail}")


def _integrity(database: Path) -> dict[str, Any]:
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchall()
        foreign = connection.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        connection.close()
    return {
        "integrity": "ok" if integrity == [("ok",)] else "failed",
        "foreign_key_rows": len(foreign),
    }


def _target_table_digests(
    database: Path, tables: list, *, allow_missing: bool = False
) -> dict[str, Any]:
    from sqlalchemy import inspect

    engine = _sqlite_engine(database)
    result: dict[str, Any] = {}
    try:
        with engine.connect() as connection:
            existing = (
                set(inspect(connection).get_table_names()) if allow_missing else None
            )
            for table in tables:
                if existing is not None and table.name not in existing:
                    continue
                rows = [
                    dict(row)
                    for row in connection.execute(select(table)).mappings().all()
                ]
                result[table.name] = _digest_rows(table, rows, _excluded_columns(table))
    finally:
        engine.dispose()
    return result


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_layout(layout: dict[str, Path], manifest: dict[str, Any]) -> dict[str, Any]:
    """按清单核验目标；返回检查结果，失败抛 M5BlockedError。"""
    database = layout["database"]
    checkpoint = layout["checkpoint"]
    if not database.is_file():
        raise M5BlockedError("目标业务库不存在")
    if not checkpoint.is_file():
        raise M5BlockedError("目标检查点文件不存在，禁止自动配对")
    tables = business_tables()
    by_name = {table.name: table for table in tables}
    expected_tables = manifest.get("tables", {})
    missing = sorted(set(expected_tables) - set(by_name))
    if missing:
        raise M5BlockedError(f"清单包含当前程序不认识的表：{missing}")

    integrity = _integrity(database)
    checkpoint_integrity = _integrity(checkpoint)
    instance = _read_instance(database)
    if integrity["integrity"] != "ok":
        raise M5BlockedError("业务库 integrity_check 失败")
    if checkpoint_integrity["integrity"] != "ok":
        raise M5BlockedError("检查点文件 integrity_check 失败")
    if integrity["foreign_key_rows"]:
        raise M5BlockedError(
            f"业务库 foreign_key_check 返回 {integrity['foreign_key_rows']} 行"
        )
    checkpoint_instance = _read_checkpoint_instance(checkpoint)
    if checkpoint_instance != instance["instance_id"]:
        raise M5BlockedError("业务库与检查点文件的实例 ID 不一致")
    if instance["instance_id"] != manifest["local"]["instance_id"]:
        raise M5BlockedError("实例 ID 与清单不一致")
    if instance["schema_version"] != manifest["local"]["schema_version"]:
        raise M5BlockedError("schema 版本与清单不一致")
    if instance["profile"] != "local":
        raise M5BlockedError("目标实例不是 Local 模式")

    actual = _target_table_digests(
        database, tables, allow_missing=(instance["schema_version"] != local_head())
    )
    differences: list[str] = []
    for name, expected in expected_tables.items():
        current = actual.get(name)
        if current is None:
            differences.append(f"{name}: 缺失")
            continue
        if current["count"] != expected["count"]:
            differences.append(
                f"{name}: 行数 {current['count']} != {expected['count']}"
            )
            continue
        if current["digest"] != expected["digest"]:
            differences.append(f"{name}: 摘要不一致")
    if differences:
        raise M5BlockedError("逐表核验失败：" + "；".join(differences[:10]))

    file_problems: list[str] = []
    for entry in manifest.get("files", []):
        path = layout["files"] / entry["path"]
        if not path.is_file():
            file_problems.append(f"{entry['path']}: 缺失")
            continue
        if _file_digest(path) != entry["sha256"]:
            file_problems.append(f"{entry['path']}: 摘要不一致")
    if file_problems:
        raise M5BlockedError("文件核验失败：" + "；".join(file_problems[:10]))

    return {
        "integrity": integrity["integrity"],
        "checkpoint_integrity": checkpoint_integrity["integrity"],
        "foreign_key_rows": integrity["foreign_key_rows"],
        "instance_pair": True,
        "tables": len(expected_tables),
        "files": len(manifest.get("files", [])),
        "instance_id": instance["instance_id"],
        "schema_version": instance["schema_version"],
    }


# --------------------------------------------------------------------------
# 公共流程


def _report(path: Path, payload: dict[str, Any]) -> None:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _staging_path(target: Path) -> Path:
    token = uuid.uuid4().hex[:12]
    return target.parent / f".{target.name}-m5-staging-{token}"


def _assert_clean_target(target: Path) -> None:
    if target.exists():
        if not target.is_dir():
            raise M5BlockedError("目标不是目录")
        if any(target.iterdir()):
            raise M5BlockedError("目标非空，拒绝覆盖")


def preflight(
    *,
    source_url: str,
    source_files: Path,
    source_export: Path,
    target: Path,
    report: Path,
    memory_enabled: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    layout = target_layout(target)
    with source_snapshot(source_url) as connection:
        plan = inventory(
            connection,
            source_files=source_files,
            source_export=source_export,
            memory_enabled=memory_enabled,
        )
    checks = evaluate_preflight(
        plan,
        target=target,
        target_files=layout["files"],
        report=report,
        source_files=source_files,
        source_export=source_export,
    )
    return plan, checks


def copy(
    *,
    source_url: str,
    source_files: Path,
    source_export: Path,
    target: Path,
    report_path: Path,
    memory_enabled: bool,
    dry_run: bool,
) -> int:
    target = target.resolve()
    if report_path.resolve().is_relative_to(target):
        raise M5UsageError("报告必须位于目标目录之外")
    layout = target_layout(target)
    plan, checks = preflight(
        source_url=source_url,
        source_files=source_files,
        source_export=source_export,
        target=target,
        report=report_path,
        memory_enabled=memory_enabled,
    )
    result: dict[str, Any] = {
        "command": "copy",
        "dry_run": dry_run,
        "created_at": _now(),
        "source": {
            "profile": "server",
            "revision": plan["revision"],
            "auth_branch": plan["auth_branch"],
            "tables": len(plan["expected"]),
            "counts": plan["counts"],
            "database_bytes": plan["database_size"],
            "store_rows": plan["store_rows"],
        },
        "target": checks["target"],
        "checks": checks["checks"],
        "warnings": checks["warnings"],
        "blockers": checks["blockers"],
        "blocked": checks["blocked"],
    }
    if dry_run:
        result["status"] = "blocked" if checks["blocked"] else "ready"
        _report(report_path, result)
        return 1 if checks["blocked"] else 0
    if checks["blocked"]:
        result["status"] = "blocked"
        _report(report_path, result)
        raise M5BlockedError("预检未通过：" + "、".join(checks["blockers"]))

    _assert_clean_target(target)
    stage = _staging_path(target)
    stage.mkdir(parents=True)
    (stage / STAGING_MARKER).write_text(
        "m5 staging; not a runnable target", encoding="utf-8"
    )
    stage_layout = target_layout(stage)
    stage_layout["files"].mkdir(parents=True, exist_ok=True)
    stage_layout["exports"].mkdir(parents=True, exist_ok=True)

    auth_branch = plan["auth_branch"]
    try:
        _run_local(
            [
                "-m",
                "app.infrastructure.database.migrate",
                "init",
                "--require-profile",
                "local",
            ],
            stage_layout,
            auth_branch,
        )
        with source_snapshot(source_url) as connection:
            current = inventory(
                connection,
                source_files=source_files,
                source_export=source_export,
                memory_enabled=memory_enabled,
            )
            current_checks = evaluate_preflight(
                current,
                target=target,
                target_files=layout["files"],
                report=report_path,
                source_files=source_files,
                source_export=source_export,
            )
            if current_checks["blocked"]:
                raise M5BlockedError(
                    "复制前复检未通过：" + "、".join(current_checks["blockers"])
                )
            files_manifest, mapping = _copy_files(
                current,
                stage_layout["files"],
                stage_layout["exports"],
                layout["files"],
            )
            digests = _copy_rows(
                connection, stage_layout["database"], business_tables(), mapping
            )
        if os.environ.get("M5_INJECT_FAILURE") == "after_rows":
            raise M5BlockedError("演练注入：业务表复制完成后中断")

        _run_local(
            [
                "-m",
                "app.infrastructure.database.search_index",
                "rebuild",
                "--all",
            ],
            stage_layout,
            auth_branch,
        )
        instance = _read_instance(stage_layout["database"])
        manifest = {
            "format": FORMAT_VERSION,
            "created_at": _now(),
            "source": {
                "profile": "server",
                "revision": current["revision"],
                "auth_branch": auth_branch,
                "counts": current["counts"],
            },
            "local": {
                "instance_id": instance["instance_id"],
                "schema_version": instance["schema_version"],
                "auth_branch": instance["auth_branch"],
                "head": local_head(),
            },
            "tables": digests,
            "files": files_manifest,
            "excluded": {
                "saver_tables": sorted(SAVER_TABLES),
                "derived_columns": ["documents.embedding", "chunks.embedding"],
                "path_columns": [
                    "podcasts.file_location",
                    "book_jobs.artifact_path",
                ],
                "generated_columns": ["new_chat_threads.session_uuid"],
                "tables": {
                    "local_import_jobs": "本地队列派生，不复制",
                    "documents_fts*": "派生检索索引，复制后重建",
                },
            },
            "warnings": checks["warnings"]
            + [
                {
                    "id": "vector_columns",
                    "detail": "PG 向量列未迁移，Local 写入 SQL NULL",
                },
                {
                    "id": "history_degraded",
                    "detail": "仅复制已确认完成的消息；PG Saver 状态不复制",
                },
            ],
        }
        (stage / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        verified = verify_layout(stage_layout, manifest)
        if os.environ.get("M5_INJECT_FAILURE") == "after_verify":
            raise M5BlockedError("演练注入：核验完成后中断")
        _assert_clean_target(target)
        if target.exists():
            target.rmdir()
        stage.rename(target)
        (target / STAGING_MARKER).unlink(missing_ok=True)
    except M5BlockedError as exc:
        result["status"] = "blocked"
        result["staging"] = {
            "path": str(stage),
            "kept": stage.exists(),
            "marker": STAGING_MARKER,
        }
        result["error"] = str(exc)
        _report(report_path, result)
        raise
    result.update(
        {
            "status": "verified",
            "verified": verified,
            "manifest": str(target / MANIFEST_NAME),
            "files": len(files_manifest),
            "tables": len(digests),
        }
    )
    _report(report_path, result)
    return 0


def verify(*, target: Path, report_path: Path) -> int:
    target = target.resolve()
    layout = target_layout(target)
    manifest_path = target / MANIFEST_NAME
    if not manifest_path.is_file():
        raise M5BlockedError("目标缺少 manifest.json，无法核验")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("kind") == "local-backup":
        verified = verify_backup_snapshot(target)
    else:
        verified = verify_layout(layout, manifest)
    _report(
        report_path,
        {
            "command": "verify",
            "created_at": _now(),
            "status": "verified",
            "target": str(target),
            "staging_marker": (target / STAGING_MARKER).exists(),
            "verified": verified,
        },
    )
    return 0


# --------------------------------------------------------------------------
# 备份与恢复


def _layout_for_existing(root: Path) -> dict[str, Path]:
    root = root.resolve()
    return {
        "target": root,
        "database": root / DB_NAME,
        "checkpoint": root / CHECKPOINT_NAME,
        "files": root / FILES_DIR,
        "exports": root / FILES_DIR / EXPORT_DIR,
    }


def _file_manifest(root: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not root.is_dir():
        return entries
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise M5BlockedError("备份文件树不能包含链接")
        if not path.is_file() or path.name.lower() in {
            "local-secret.key",
            "local-settings.json",
        }:
            continue
        relative = path.relative_to(root)
        if relative.parts and relative.parts[0] in SKIPPED_FILE_DIRS:
            continue
        entries.append(
            {
                "path": relative.as_posix(),
                "sha256": _file_digest(path),
                "size": path.stat().st_size,
            }
        )
    return entries


def _podcast_references(layout: dict[str, Path]) -> list[dict[str, Any]]:
    connection = sqlite3.connect(layout["database"].as_uri() + "?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT id, file_location FROM podcasts "
            "WHERE file_location IS NOT NULL AND file_location <> '' ORDER BY id"
        ).fetchall()
    finally:
        connection.close()
    files_root = layout["files"].resolve()
    references: list[dict[str, Any]] = []
    for row_id, value in rows:
        path = Path(str(value))
        try:
            relative = path.resolve().relative_to(files_root).as_posix()
        except ValueError:
            continue
        references.append({"id": int(row_id), "path": relative})
    return references


def _rewrite_podcast_references(database: Path, files_root: Path, references) -> None:
    if not references:
        return
    connection = sqlite3.connect(database)
    try:
        for entry in references:
            connection.execute(
                "UPDATE podcasts SET file_location=? WHERE id=?",
                (str(files_root / entry["path"]), entry["id"]),
            )
        connection.commit()
    finally:
        connection.close()


def _pending_tasks_summary(database: Path) -> dict[str, int]:
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        summary: dict[str, int] = {}
        checks = (
            (
                "translation_jobs",
                "SELECT count(*) FROM translation_jobs WHERE status NOT IN ('completed','failed','cancelled')",
            ),
            (
                "book_jobs",
                "SELECT count(*) FROM book_jobs WHERE status NOT IN ('completed','failed','cancelled','succeeded','success')",
            ),
            (
                "local_import_jobs",
                "SELECT count(*) FROM local_import_jobs WHERE status NOT IN ('completed','failed','cancelled','cleanup_failed')",
            ),
            (
                "local_executions",
                "SELECT count(*) FROM local_executions WHERE state NOT IN ('completed','failed','cancelled')",
            ),
        )
        for name, sql in checks:
            if name in tables:
                summary[name] = int(connection.execute(sql).fetchone()[0])
        return summary
    finally:
        connection.close()


def _has_local_executions(database: Path) -> bool:
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        return bool(
            connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_executions'"
            ).fetchone()
        )
    finally:
        connection.close()


def _known_local_revisions() -> set[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic_sqlite"))
    return {
        rev.revision for rev in ScriptDirectory.from_config(config).walk_revisions()
    }


def _assert_runner_stopped(layout: dict[str, Path]) -> None:
    lock_file = layout["database"].with_suffix(".runner.lock")
    if not lock_file.exists():
        return
    from types import SimpleNamespace

    from app.infrastructure.tasks.namespace import (
        TaskNamespaceError,
        acquire_beat_lock,
    )

    try:
        lock = acquire_beat_lock(SimpleNamespace(beat_lock_file=lock_file))
    except TaskNamespaceError as exc:
        raise M5BlockedError("本地任务执行器仍在运行，请先停止后再备份") from exc
    lock.release()


def _run_freeze_restored(layout: dict[str, Path], auth_branch: str) -> dict[str, int]:
    if not _has_local_executions(layout["database"]):
        return {"frozen_tasks": 0, "pending_reconcile_total": 0}
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "app.infrastructure.local_launcher",
            "freeze-restored",
        ],
        cwd=str(BACKEND_ROOT),
        env=local_process_env(layout, auth_branch=auth_branch),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()[-2000:]
        raise M5BlockedError(f"恢复后冻结未决任务失败（{result.returncode}）：{tail}")
    json_line = next(
        (
            line.strip()
            for line in reversed(result.stdout.splitlines())
            if line.strip().startswith("{")
        ),
        "",
    )
    if not json_line:
        raise M5BlockedError("恢复后冻结未决任务未返回有效 JSON 结果")
    payload = json.loads(json_line)
    return {
        "frozen_tasks": int(payload.get("frozen_tasks", 0)),
        "pending_reconcile_total": int(payload.get("pending_reconcile_total", 0)),
    }


def backup(*, source: Path, target: Path, report_path: Path) -> int:
    source = source.resolve()
    layout = _layout_for_existing(source)
    if not layout["database"].is_file() or not layout["checkpoint"].is_file():
        raise M5BlockedError("源目录必须同时包含业务库与检查点文件")
    _assert_runner_stopped(layout)
    instance = _read_instance(layout["database"])
    if instance["schema_version"] == local_head():
        _run_local(
            [
                "-m",
                "app.infrastructure.database.migrate",
                "check",
                "--require-profile",
                "local",
            ],
            layout,
            instance["auth_branch"] or "JWT",
        )
    elif instance["schema_version"] in _known_local_revisions():
        integrity = _integrity(layout["database"])
        cp_integrity = _integrity(layout["checkpoint"])
        if integrity["integrity"] != "ok" or integrity["foreign_key_rows"]:
            raise M5BlockedError("旧版业务库完整性或外键校验失败，拒绝备份")
        if cp_integrity["integrity"] != "ok":
            raise M5BlockedError("旧版检查点完整性校验失败，拒绝备份")
        if _read_checkpoint_instance(layout["checkpoint"]) != instance["instance_id"]:
            raise M5BlockedError("旧版业务库与检查点实例 ID 不一致，拒绝备份")
    else:
        raise M5BlockedError(f"未知数据库版本 {instance['schema_version']}，拒绝备份")
    target = target.resolve()
    _assert_clean_target(target)
    manifest = write_backup_snapshot(layout, target)
    pending_tasks = manifest["pending_tasks"]
    files = manifest["files"]
    _report(
        report_path,
        {
            "command": "backup",
            "created_at": _now(),
            "status": "ok",
            "source": str(source),
            "target": str(target),
            "instance_id": instance["instance_id"],
            "schema_version": instance["schema_version"],
            "pending_tasks": pending_tasks,
            "databases": sorted(manifest["databases"]),
            "files": len(files),
        },
    )
    return 0


def write_backup_snapshot(layout: dict[str, Path], target: Path) -> dict[str, Any]:
    """Caller holds the maintenance fence or has verified offline operation."""
    database_dir = target / "database"
    database_dir.mkdir(parents=True)
    from app.infrastructure.database.local import _backup_pair

    _backup_pair(layout["database"], layout["checkpoint"], database_dir)
    snapshot = dict(
        layout,
        database=database_dir / DB_NAME,
        checkpoint=database_dir / CHECKPOINT_NAME,
    )
    instance = _read_instance(snapshot["database"])
    pending_tasks = _pending_tasks_summary(snapshot["database"])
    files_target = target / FILES_DIR
    files_target.mkdir(parents=True)
    files = _file_manifest(layout["files"])
    for entry in files:
        destination = files_target / entry["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(layout["files"] / entry["path"], destination)
    manifest = {
        "format": FORMAT_VERSION,
        "kind": "local-backup",
        "created_at": _now(),
        "instance_id": instance["instance_id"],
        "schema_version": instance["schema_version"],
        "auth_branch": instance["auth_branch"],
        "pending_tasks": pending_tasks,
        "tables": _target_table_digests(
            snapshot["database"],
            business_tables(),
            allow_missing=(instance["schema_version"] != local_head()),
        ),
        "databases": {
            layout["database"].name: {
                "sha256": _file_digest(database_dir / layout["database"].name),
                "size": (database_dir / layout["database"].name).stat().st_size,
            },
            layout["checkpoint"].name: {
                "sha256": _file_digest(database_dir / layout["checkpoint"].name),
                "size": (database_dir / layout["checkpoint"].name).stat().st_size,
            },
        },
        "files": files,
        "references": {"podcasts": _podcast_references(snapshot)},
    }
    (target / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return manifest


def verify_backup_snapshot(source: Path) -> dict[str, Any]:
    manifest, payload = _check_backup(source)
    layout = target_layout(payload["database_dir"])
    layout["files"] = payload["files"]
    return verify_layout(layout, {**manifest, "local": manifest})


def _check_backup(source: Path) -> tuple[dict[str, Any], dict[str, Path]]:
    source = source.resolve()
    manifest_path = source / MANIFEST_NAME
    if not manifest_path.is_file():
        raise M5BlockedError("备份目录缺少 manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("kind") != "local-backup":
        raise M5BlockedError("不是 Local 备份目录")
    database_dir = source / "database"
    if set(manifest["databases"]) != {DB_NAME, CHECKPOINT_NAME}:
        raise M5BlockedError("备份数据库清单不完整")
    for child in (database_dir, source / FILES_DIR, manifest_path):
        if child.is_symlink() or child.is_junction():
            raise M5BlockedError("备份不允许使用目录链接")
    for name, expected in manifest["databases"].items():
        path = database_dir / name
        if path.is_symlink() or not path.is_file():
            raise M5BlockedError(f"备份缺少数据库文件 {name}")
        if _file_digest(path) != expected["sha256"]:
            raise M5BlockedError(f"备份数据库文件被篡改：{name}")
    files_root = source / FILES_DIR
    for entry in [
        *manifest["files"],
        *(manifest.get("references") or {}).get("podcasts", []),
    ]:
        relative = Path(entry["path"])
        if (
            not relative.parts
            or relative.anchor
            or ".." in relative.parts
            or ":" in str(relative)
            or not (files_root / relative)
            .resolve()
            .is_relative_to(files_root.resolve())
        ):
            raise M5BlockedError("备份文件路径无效")
    for entry in manifest["files"]:
        path = files_root / entry["path"]
        if not path.is_file():
            raise M5BlockedError(f"备份缺少文件 {entry['path']}")
        if _file_digest(path) != entry["sha256"]:
            raise M5BlockedError(f"备份文件被篡改：{entry['path']}")
    return manifest, {
        "database_dir": database_dir,
        "files": files_root,
    }


def restore(*, source: Path, target: Path, report_path: Path) -> int:
    manifest, payload = _check_backup(source)
    target = target.resolve()
    _assert_clean_target(target)
    target.mkdir(parents=True, exist_ok=False)
    names = sorted(manifest["databases"])
    for name in names:
        shutil.copy2(payload["database_dir"] / name, target / name)
    files_target = target / FILES_DIR
    files_target.mkdir(parents=True)
    for entry in manifest["files"]:
        destination = files_target / entry["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(payload["files"] / entry["path"], destination)

    layout = _layout_for_existing(target)
    _rewrite_podcast_references(
        layout["database"],
        layout["files"],
        (manifest.get("references") or {}).get("podcasts", []),
    )
    if manifest.get("schema_version") == local_head():
        _run_local(
            [
                "-m",
                "app.infrastructure.database.migrate",
                "check",
                "--require-profile",
                "local",
            ],
            layout,
            manifest.get("auth_branch") or "JWT",
        )
    elif manifest.get("schema_version") not in _known_local_revisions():
        raise M5BlockedError(
            f"备份版本 {manifest.get('schema_version')} 不在已知迁移历史内，拒绝恢复"
        )
    instance = _read_instance(layout["database"])
    if instance["instance_id"] != manifest["instance_id"]:
        raise M5BlockedError("恢复后的实例 ID 与备份不一致")
    if instance["schema_version"] != manifest["schema_version"]:
        raise M5BlockedError("恢复后的 schema 版本与备份不一致")
    target_manifest = {
        "format": FORMAT_VERSION,
        "created_at": manifest["created_at"],
        "restored_at": _now(),
        "source": {"profile": "local"},
        "local": {
            "instance_id": instance["instance_id"],
            "schema_version": instance["schema_version"],
            "auth_branch": instance["auth_branch"],
        },
        "tables": manifest.get("tables", {}),
        "files": manifest["files"],
        "excluded": manifest.get("excluded", {}),
    }
    (target / MANIFEST_NAME).write_text(
        json.dumps(target_manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    verify_layout(layout, target_manifest)
    restored_files = _file_manifest(files_target)
    if restored_files != manifest["files"]:
        raise M5BlockedError("恢复后的文件清单与备份不一致")
    integrity = _integrity(layout["database"])
    if integrity["integrity"] != "ok" or integrity["foreign_key_rows"]:
        raise M5BlockedError("恢复后的数据库完整性校验失败")
    frozen = _run_freeze_restored(layout, manifest.get("auth_branch") or "JWT")
    _report(
        report_path,
        {
            "command": "restore",
            "created_at": _now(),
            "status": "ok",
            "source": str(source.resolve()),
            "target": str(target),
            "instance_id": instance["instance_id"],
            "schema_version": instance["schema_version"],
            "databases": names,
            "files": len(restored_files),
            "integrity": integrity,
            "frozen_tasks": frozen["frozen_tasks"],
            "pending_reconcile_total": frozen["pending_reconcile_total"],
        },
    )
    return 0
