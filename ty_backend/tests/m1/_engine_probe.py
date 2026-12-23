"""M1/T5 引擎探针：连接参数、WAL、任务生命周期与事件循环隔离。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


def _engine_module():
    from app.infrastructure.database import engine as engine_module

    return engine_module


def _settings():
    from app.bootstrap import bootstrap

    return bootstrap()


def _imports() -> dict:
    import importlib

    importlib.import_module("app.infrastructure.database.engine")
    consumer_modules = [
        name
        for name in ("app.db", "app.tasks.celery_tasks.document_tasks")
        if name in sys.modules
    ]
    return {
        "orm_imported": "app.db" in sys.modules,
        "model_imported": "app.config" in sys.modules,
        "consumer_modules": consumer_modules,
    }


async def _pragmas(engine) -> dict:
    from sqlalchemy import text

    async with engine.connect() as connection:
        row = (
            (
                await connection.execute(
                    text(
                        "SELECT (SELECT * FROM pragma_journal_mode) AS journal_mode, "
                        "(SELECT * FROM pragma_foreign_keys) AS foreign_keys, "
                        "(SELECT * FROM pragma_busy_timeout) AS busy_timeout, "
                        "(SELECT * FROM pragma_synchronous) AS synchronous"
                    )
                )
            )
            .mappings()
            .one()
        )
        database_list = [
            row[2]
            for row in (await connection.execute(text("PRAGMA database_list"))).all()
            if row[1] == "main"
        ]
    return {**dict(row), "database_list": database_list}


def _sqlite(root: Path) -> dict:
    engine_mod = _engine_module()
    settings = _settings()
    engine = engine_mod.make_engine(settings)
    engine_mod.register_sqlite_pragmas(engine)
    asyncio.run(engine_mod.enable_wal(engine))

    async def collect() -> list[dict]:
        first = await _pragmas(engine)
        second = await _pragmas(engine)
        await engine.dispose()
        reopened = engine_mod.make_engine(settings)
        third = await _pragmas(reopened)
        await reopened.dispose()
        return [first, second, third]

    rows = asyncio.run(collect())
    database_path = str(settings.database_path)
    return {
        "wal": rows[0]["journal_mode"],
        "pragmas": [
            {
                "journal_mode": row["journal_mode"],
                "foreign_keys": row["foreign_keys"],
                "busy_timeout": row["busy_timeout"],
                "synchronous": row["synchronous"],
            }
            for row in rows
        ],
        "database_list": [row["database_list"] for row in rows],
        "database_path": database_path,
        "file_exists": Path(database_path).exists(),
    }


def _postgres(root: Path) -> dict:
    from sqlalchemy.ext.asyncio import AsyncEngine

    engine_mod = _engine_module()
    settings = _settings()
    engine = engine_mod.make_engine(settings)
    executed: list[str] = []
    original_connect = AsyncEngine.connect

    async def fake_connect(*args, **kwargs):
        executed.append("connect")
        raise AssertionError("PG 引擎不得执行 SQLite PRAGMA")

    AsyncEngine.connect = fake_connect  # type: ignore[method-assign]
    try:
        asyncio.run(engine_mod.enable_wal(engine))
    finally:
        AsyncEngine.connect = original_connect  # type: ignore[method-assign]
    asyncio.run(engine.dispose())
    return {
        "dialect": engine.dialect.name,
        "pragmas_executed": executed,
        "enable_wal_touched_connection": bool(executed),
    }


def _task_dispose(root: Path) -> dict:
    engine_mod = _engine_module()
    settings = _settings()
    database_path = settings.database_path

    async def ok_run() -> bool:
        from sqlalchemy import text

        async with engine_mod.task_session(settings) as session:
            await session.execute(text("SELECT 1"))
        return True

    async def failing_run() -> str:
        from sqlalchemy import text

        async with engine_mod.task_session(settings) as session:
            await session.execute(text("SELECT 1"))
            raise RuntimeError("injected task failure")

    first = asyncio.run(ok_run())
    second = asyncio.run(ok_run())
    raised = ""
    try:
        asyncio.run(failing_run())
    except RuntimeError as exc:
        raised = type(exc).__name__

    removable = False
    try:
        for suffix in ("", "-wal", "-shm"):
            Path(str(database_path) + suffix).unlink(missing_ok=True)
        removable = not Path(database_path).exists()
    except PermissionError:
        removable = False

    return {
        "first_ok": first,
        "second_ok": second,
        "raised": raised,
        "database_removable": removable,
    }


def _loops(root: Path) -> dict:
    engine_mod = _engine_module()
    settings = _settings()
    engine_ids: list[int] = []
    paths: list[str] = []

    async def run_once() -> str:
        from sqlalchemy import text

        engine = engine_mod.make_engine(settings, pooled=False)
        engine_ids.append(id(engine))
        try:
            async with engine.connect() as connection:
                row = (await connection.execute(text("PRAGMA database_list"))).first()
                paths.append(str(row[2]))
                await connection.execute(text("SELECT 1"))
        finally:
            await engine.dispose()
        return "ok"

    runs = [asyncio.run(run_once()), asyncio.run(run_once())]
    return {
        "runs": runs,
        "distinct_engines": len(set(engine_ids)) == 2,
        "same_file": len(set(paths)) == 1,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["imports", "sqlite", "postgres", "task_dispose", "loops"],
        required=True,
    )
    parser.add_argument("--root", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    mode = opts.mode
    if mode == "imports":
        payload = _imports()
    elif mode == "sqlite":
        payload = _sqlite(Path(opts.root))
    elif mode == "postgres":
        payload = _postgres(Path(opts.root))
    elif mode == "task_dispose":
        payload = _task_dispose(Path(opts.root))
    else:
        payload = _loops(Path(opts.root))

    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
