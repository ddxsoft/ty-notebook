"""M1/T4：共享模型的方言类型适配与本地会话身份。"""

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
    "SECRET_KEY": "m1-types-secret",
    "EMBEDDING_MODEL": "synthetic://m1-embedding",
    "DEV_AUTO_USER": "FALSE",
}

SERVER_ENV = {
    "APP_PROFILE": "server",
    "DATABASE_URL": "postgresql+asyncpg://m1user:m1pass@m1.invalid:5432/m1db",
    "AUTH_TYPE": "JWT",
    "SECRET_KEY": "m1-types-secret",
    "EMBEDDING_MODEL": "synthetic://m1-embedding",
    "OPENAI_EMBEDDING_DIMENSION": "768",
    "DEV_AUTO_USER": "FALSE",
}


def _run_probe(
    tmp_path: Path,
    *,
    mode: str,
    env: dict[str, str],
    database: Path | None = None,
) -> dict:
    result_path = (
        tmp_path / f"types_{mode}_{env['APP_PROFILE']}_{env['AUTH_TYPE']}.json"
    )
    target = database or (tmp_path / f"types_{mode}.db")
    run_env = build_isolated_env(tmp_path / f"envroot_{mode}", extra=env)
    result = run_script(
        sys.executable,
        Path(__file__).with_name("_types_probe.py"),
        args=[
            "--mode",
            mode,
            "--database",
            str(target),
            "--result",
            str(result_path),
        ],
        env=run_env,
        cwd=Path(__file__).parent.parent.parent,
        timeout=180,
    )
    assert result.returncode == 0, (mode, result.stderr[-3000:])
    return json.loads(result_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("auth", ["JWT", "GOOGLE"])
def test_local_metadata_compiles_for_sqlite(tmp_path: Path, auth: str) -> None:
    data = _run_probe(tmp_path, mode="compile", env={**LOCAL_ENV, "AUTH_TYPE": auth})

    assert data["profile"] == "local"
    assert data["sqlite_errors"] == {}
    assert data["pg_errors"] == {}
    assert len(data["table_names"]) == (26 if auth == "JWT" else 27)
    assert "JSONB" not in data["sqlite_ddl"]
    assert "ARRAY" not in data["sqlite_ddl"]
    assert "vector(" not in data["sqlite_ddl"].lower()
    # Local 使用可空占位列，不生成向量维度。
    assert "embedding TEXT" in data["sqlite_ddl"]


@pytest.mark.parametrize("auth", ["JWT", "GOOGLE"])
def test_server_metadata_keeps_postgres_types(tmp_path: Path, auth: str) -> None:
    data = _run_probe(tmp_path, mode="compile", env={**SERVER_ENV, "AUTH_TYPE": auth})

    assert data["profile"] == "server"
    assert data["pg_errors"] == {}
    assert len(data["table_names"]) == (26 if auth == "JWT" else 27)
    assert data["pg_ddl"].count("JSONB") >= 24
    assert (
        "permissions VARCHAR[]" in data["pg_ddl"]
        or "permissions ARRAY" in data["pg_ddl"]
    )
    assert data["pg_ddl"].lower().count("vector(768)") == 2
    # 时间戳仍编译为带时区的类型，保持与历史迁移一致。
    assert "TIMESTAMP WITH TIME ZONE" in data["pg_ddl"]
    # Local 专用会话列不得出现在 Server 模型里。
    assert "session_uuid" not in data["pg_ddl"]
    assert data["has_session_uuid"] is False


def test_local_roundtrip_contract(tmp_path: Path) -> None:
    data = _run_probe(tmp_path, mode="roundtrip", env=LOCAL_ENV)

    assert data["zenkb"] == {"null": None, "empty": [], "list": ["a", "b"]}
    assert data["permissions"] == {
        "a": ["*"],
        "b": [],
        "shared_object": False,
    }
    assert data["datetime"]["created_at_utc"] is True
    assert data["datetime"]["enum_level"] == "WARNING"
    assert data["datetime"]["enum_status"] == "SUCCESS"
    assert data["booleans"]["citations_enabled"] is True
    assert data["embedding"]["is_sql_null"] is True
    assert data["user"] == {
        "id_length": 36,
        "has_hyphen": True,
        "space_user_id_equal": True,
    }
    assert data["join_rows"] == 3


def test_local_session_uuid_is_not_reused_across_spaces(tmp_path: Path) -> None:
    data = _run_probe(
        tmp_path,
        mode="session",
        env=LOCAL_ENV,
        database=tmp_path / "session.db",
    )

    assert data["has_session_uuid_column"] is True
    assert data["reused_integer_id"] is True
    assert data["uuid_changed"] is True
    assert data["old_uuid"] and data["new_uuid"]
    assert data["old_uuid"] != data["new_uuid"]
    assert data["reopened_id"] == data["old_id"]
    assert data["reopened_uuid"] == data["new_uuid"]
    assert data["thread_rows_after_reopen"] == 1
