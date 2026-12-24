"""M5 测试共用工具：隔离环境、子进程入口与只读指纹。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env

DB_NAME = "ty-notebook.db"


def server_env(url: str, sandbox: Path, **extra: str) -> dict[str, str]:
    values = {
        "APP_PROFILE": "server",
        "DATABASE_URL": url,
        "AUTH_TYPE": "JWT",
        "SECRET_KEY": "m5-server-seed",
        "DEV_AUTO_USER": "FALSE",
        "ZENKB_ENABLED": "FALSE",
        "LONG_TERM_MEMORY_ENABLED": "FALSE",
        "OPENAI_EMBEDDING_DIMENSION": "768",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    values.update(extra)
    return build_isolated_env(sandbox, extra=values)


def run_m5(
    args: list[str],
    *,
    env: dict[str, str],
    sandbox: Path,
    inject: str | None = None,
) -> subprocess.CompletedProcess[str]:
    values = dict(env)
    if inject:
        values["M5_INJECT_FAILURE"] = inject
    return subprocess.run(
        [sys.executable, "-B", "-m", "scripts.m5", *args],
        cwd=str(BACKEND_ROOT),
        env=values,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )


def copy_env(source: dict) -> dict[str, str]:
    return {
        **source["env"],
        "M5_SOURCE_URL": source["url"],
        "M5_SOURCE_FILES": str(source["files"]),
        "M5_SOURCE_EXPORT_DIR": str(source["exports"]),
    }


def local_env(target: Path, sandbox: Path, **extra: str) -> dict[str, str]:
    target = Path(target)
    database = target / DB_NAME
    values = {
        "APP_PROFILE": "local",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
        "TASK_FILE_ROOT": str(target / "files"),
        "AUTH_TYPE": "JWT",
        "SECRET_KEY": "m5-local-check",
        "LONG_TERM_MEMORY_ENABLED": "FALSE",
        "ZENKB_ENABLED": "FALSE",
    }
    values.update(extra)
    return build_isolated_env(sandbox, extra=values)


def report_of(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def source_fingerprint(url: str) -> dict[str, str]:
    """所有源表的内容摘要，用于证明只读预检没有写库。"""
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    fingerprint: dict[str, str] = {}
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as connection:
        connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        tables = [
            row["table_name"]
            for row in connection.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' ORDER BY table_name"
            ).fetchall()
        ]
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            columns = {
                row["column_name"]
                for row in connection.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=%s",
                    (table,),
                ).fetchall()
            }
            if "id" in columns:
                row = connection.execute(
                    f"SELECT count(*) AS n, md5(coalesce(string_agg(t::text, '' "
                    f"ORDER BY t.id), '')) AS digest FROM {quoted} t"
                ).fetchone()
                fingerprint[table] = f"{row['n']}:{row['digest']}"
            else:
                row = connection.execute(
                    f"SELECT count(*) AS n FROM {quoted}"
                ).fetchone()
                fingerprint[table] = f"{row['n']}:"
        connection.execute("ROLLBACK")
    return fingerprint


def source_exec(url: str, sql: str, params: tuple = ()) -> list[tuple]:
    from psycopg.rows import tuple_row

    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    with psycopg.connect(dsn, autocommit=True, row_factory=tuple_row) as connection:
        cursor = connection.execute(sql, params)
        if cursor.description is None:
            return []
        return cursor.fetchall()


def source_scalar(url: str, sql: str, params: tuple = ()):
    rows = source_exec(url, sql, params)
    return rows[0][0] if rows else None


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def database_path(target: Path) -> Path:
    return Path(target) / DB_NAME


def sqlite_rows(target: Path, sql: str, params: tuple = ()) -> list[tuple]:
    import sqlite3

    connection = sqlite3.connect(database_path(target).as_uri() + "?mode=ro", uri=True)
    try:
        return connection.execute(sql, params).fetchall()
    finally:
        connection.close()


def env_without(values: dict[str, str], *keys: str) -> dict[str, str]:
    result = dict(values)
    for key in keys:
        result.pop(key, None)
    return result


def os_name() -> str:
    return os.name
