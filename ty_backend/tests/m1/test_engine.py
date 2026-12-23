"""M1/T5：统一的引擎工厂、SQLite 连接参数与任务连接生命周期。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import build_isolated_env, run_script

LOCAL_ENV = {
    "APP_PROFILE": "local",
    "DATABASE_URL": "sqlite+aiosqlite:///./data/ty-notebook.db",
    "AUTH_TYPE": "JWT",
    "SECRET_KEY": "m1-engine-secret",
    "EMBEDDING_MODEL": "synthetic://m1-embedding",
    "DEV_AUTO_USER": "FALSE",
}

PROBE = Path(__file__).with_name("_engine_probe.py")


def _run_probe(tmp_path: Path, mode: str, env: dict[str, str] | None = None) -> dict:
    result_path = tmp_path / f"engine_{mode}.json"
    run_env = dict(env or LOCAL_ENV)
    if run_env["APP_PROFILE"] == "local":
        data_dir = tmp_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        run_env["DATABASE_URL"] = (
            f"sqlite+aiosqlite:///{(data_dir / 'ty-notebook.db').as_posix()}"
        )
    result = run_script(
        sys.executable,
        PROBE,
        args=[
            "--mode",
            mode,
            "--root",
            str(tmp_path),
            "--result",
            str(result_path),
        ],
        env=build_isolated_env(tmp_path / "envroot", extra=run_env),
        cwd=Path(__file__).parent.parent.parent,
        timeout=180,
    )
    assert result.returncode == 0, (mode, result.stderr[-3000:])
    return json.loads(result_path.read_text(encoding="utf-8"))


def test_engine_factory_never_imports_orm(tmp_path: Path) -> None:
    data = _run_probe(tmp_path, "imports")

    assert data["orm_imported"] is False
    assert data["model_imported"] is False
    assert data["consumer_modules"] == []


def test_sqlite_connections_share_one_file_and_pragmas(tmp_path: Path) -> None:
    data = _run_probe(tmp_path, "sqlite")

    assert data["wal"] == "wal"
    assert data["pragmas"] == [
        {
            "journal_mode": "wal",
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "synchronous": 1,
        },
        {
            "journal_mode": "wal",
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "synchronous": 1,
        },
        {
            "journal_mode": "wal",
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "synchronous": 1,
        },
    ]
    assert data["database_list"] == [[data["database_path"]]] * 3
    assert data["file_exists"] is True


def test_postgres_engine_sends_no_sqlite_pragma(tmp_path: Path) -> None:
    server_env = {
        **LOCAL_ENV,
        "APP_PROFILE": "server",
        "DATABASE_URL": "postgresql+asyncpg://m1user:m1pass@m1.invalid:5432/m1db",
        "OPENAI_EMBEDDING_DIMENSION": "768",
    }
    data = _run_probe(tmp_path, "postgres", server_env)

    assert data["dialect"] == "postgresql"
    assert data["pragmas_executed"] == []
    assert data["enable_wal_touched_connection"] is False


def test_task_session_disposes_engine_even_on_failure(tmp_path: Path) -> None:
    data = _run_probe(tmp_path, "task_dispose")

    assert data["first_ok"] is True
    assert data["second_ok"] is True
    assert data["raised"] == "RuntimeError"
    assert data["database_removable"] is True


def test_two_event_loops_can_open_the_same_database(tmp_path: Path) -> None:
    data = _run_probe(tmp_path, "loops")

    assert data["runs"] == ["ok", "ok"]
    assert data["distinct_engines"] is True
    assert data["same_file"] is True


@pytest.mark.parametrize(
    "module",
    [
        "app/tasks/celery_tasks/document_tasks.py",
        "app/tasks/celery_tasks/document_reindex_tasks.py",
        "app/tasks/celery_tasks/blocknote_migration_tasks.py",
        "app/tasks/celery_tasks/podcast_tasks.py",
    ],
)
def test_task_modules_use_the_shared_engine_factory(module: str) -> None:
    source = (Path(__file__).parent.parent.parent / module).read_text(encoding="utf-8")

    assert "create_async_engine" not in source
    assert "app.infrastructure.database.engine" in source


def test_api_module_keeps_one_engine_and_session_maker() -> None:
    source = (Path(__file__).parent.parent.parent / "app" / "db.py").read_text(
        encoding="utf-8"
    )

    assert "make_engine(" in source
    assert "create_async_engine" not in source
    assert "async_session_maker = async_sessionmaker" in source
