"""T3 独立 PG 作业：历史迁移、ORM 建库与启动补建差异。

无 V050_TEST_PG_* 专用参数时不连接数据库，整组用例跳过（不记为通过）。
真实执行必须经 pg_job.py 启动一次性 pgvector 实例。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import (
    BACKEND_ROOT,
    BASE_DIR,
    build_isolated_env,
    run_script,
)

PG_ENV_KEYS = (
    "V050_TEST_PG_URL",
    "V050_TEST_PG_ORM_URL",
    "V050_TEST_PG_STARTUP_URL",
    "V050_TEST_PG_INSTANCE_ID",
    "V050_TEST_PG_EXPECTED_ROLE",
    "V050_TEST_PG_EXPECTED_DATABASE",
    "V050_TEST_PG_SERVER_VERSION",
)


@pytest.fixture(scope="module")
def pg_result(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if not os.environ.get("V050_TEST_PG_URL"):
        pytest.skip(
            "未提供独立 V050_TEST_PG_*（须由 pg_job.py 创建一次性 pgvector 实例），T3 待验"
        )
    extra = {key: os.environ[key] for key in PG_ENV_KEYS if key in os.environ}
    if not all(
        key in extra
        for key in (
            "V050_TEST_PG_URL",
            "V050_TEST_PG_ORM_URL",
            "V050_TEST_PG_STARTUP_URL",
            "V050_TEST_PG_INSTANCE_ID",
            "V050_TEST_PG_EXPECTED_ROLE",
            "V050_TEST_PG_EXPECTED_DATABASE",
        )
    ):
        pytest.fail("V050_TEST_PG_* 专用身份参数不完整，拒绝继续")

    workdir = tmp_path_factory.mktemp("pg_probe")
    result_path = workdir / "pg_probe_result.json"
    env = build_isolated_env(workdir / "envroot", extra=extra)
    completed = run_script(
        sys.executable,
        BASE_DIR / "probe_pg.py",
        args=[
            "--backend-root",
            str(BACKEND_ROOT),
            "--result",
            str(result_path),
        ],
        env=env,
        cwd=workdir,
        timeout=240,
    )
    assert completed.returncode == 0, (
        completed.stdout[-2000:] + "\n" + completed.stderr[-4000:]
    )
    result_text = result_path.read_text(encoding="utf-8")
    copy_to = os.environ.get("V050_PG_RESULT_COPY")
    if copy_to:
        Path(copy_to).parent.mkdir(parents=True, exist_ok=True)
        Path(copy_to).write_text(result_text, encoding="utf-8")
    return json.loads(result_text)


def test_postgres_identity_and_history_migration(pg_result: dict) -> None:
    data = pg_result
    assert data["status"] == "completed"
    assert data["migration_outcome"] == "ok"
    assert data["migration_error_type"] is None
    assert data["connection_attempts"] >= 6
    for key in ("migration", "orm", "startup"):
        identity = data["identities"][key]
        assert identity["identity_ok"] is True
        assert identity["role_matches"] is True
        assert identity["database_matches"] is True
        assert identity["instance_matches"] is True
        assert identity["role_marker_matches"] is True
        assert identity["vector_version"]

    migration = data["migration_schema"]
    assert migration["alembic_version"] == "e0f1a2b3c4d5"
    assert migration["vector_extension_version"] is not None
    assert migration["vector_dims"] == {
        "documents.embedding": "vector(768)",
        "chunks.embedding": "vector(768)",
    }
    assert migration["oauth_table"] is None
    assert migration["table_count"] >= 26
    assert len(migration["foreign_keys"]) >= 1
    assert migration["index_names"]

    # 四种合成配置的 ORM 元数据对比（不请求真实 OAuth 或模型）。
    variants = data["metadata_variants"]
    assert variants["JWT_768"]["table_count"] == 26
    assert variants["JWT_1024"]["table_count"] == 26
    assert variants["JWT_768"]["oauth_table"] is None
    assert variants["JWT_768"]["embedding_dims"] == {
        "documents.embedding": 768,
        "chunks.embedding": 768,
    }
    assert variants["JWT_1024"]["embedding_dims"] == {
        "documents.embedding": 1024,
        "chunks.embedding": 1024,
    }
    assert variants["GOOGLE_768"]["oauth_table"] == "oauth_account"
    assert variants["GOOGLE_768"]["table_count"] == 27
    assert variants["GOOGLE_768"]["oauth_columns"]
    assert any("user_id" in col for col in variants["GOOGLE_768"]["oauth_columns"])
    assert variants["GOOGLE_1024"]["embedding_dims"] == {
        "documents.embedding": 1024,
        "chunks.embedding": 1024,
    }

    orm = data["orm_schema"]
    assert orm["table_count"] == 26
    assert orm["vector_dims"] == {
        "documents.embedding": "vector(768)",
        "chunks.embedding": "vector(768)",
    }
    assert orm["oauth_table"] is None
    assert orm["alembic_version"] is None
    assert orm["vector_extension_version"] is not None

    # 启动补建路径（create_db_and_tables + setup_indexes）。
    assert data["startup_outcome"] == "ok"
    assert data["startup_error_type"] is None
    startup = data["startup_schema"]
    assert startup["table_count"] == 26
    assert startup["vector_dims"] == {
        "documents.embedding": "vector(768)",
        "chunks.embedding": "vector(768)",
    }
    for index_name in (
        "document_vector_index",
        "chucks_vector_index",
        "document_search_index",
        "chucks_search_index",
    ):
        assert index_name in startup["index_names"]
        assert index_name not in orm["index_names"]
        assert index_name not in migration["index_names"]

    diffs = data["diffs"]
    assert "alembic_version" in diffs["orm_vs_migration"]["tables_only_right"]
    assert "alembic_version" in diffs["startup_vs_migration"]["tables_only_right"]
    assert "document_vector_index" in diffs["startup_vs_migration"]["indexes_only_left"]
    assert "document_vector_index" in diffs["startup_vs_orm"]["indexes_only_left"]
    # 启动补建与纯迁移的向量维度一致时仍额外创建索引；ORM 无 OAuth 差异。
    assert "oauth_account" not in migration["tables"]
    assert "oauth_account" not in orm["tables"]
