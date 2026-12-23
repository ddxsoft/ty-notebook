"""M1/T7：Server PostgreSQL 原链升级、版本守卫与维度检查。

需要 ``V050_TEST_PG_*``（由 tests/baseline_v050/pg_job.py 提供的一次性实例）；
缺少这些变量时跳过，不连接任何外部数据库。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env
from tests.m1.pg_guard import markers, verify_target

SAMPLE = Path(__file__).with_name("pg_sample.py")
HEAD = "e0f1a2b3c4d5"

PG_URL = os.environ.get("V050_TEST_PG_URL")
PG_ORM_URL = os.environ.get("V050_TEST_PG_ORM_URL")
PG_STARTUP_URL = os.environ.get("V050_TEST_PG_STARTUP_URL")

pytestmark = pytest.mark.skipif(
    not PG_URL,
    reason="需要 V050_TEST_PG_*：由 pg_job.py 提供一次性 PostgreSQL 实例",
)


def _env(url: str, *, auth: str = "JWT", dimension: str = "768") -> dict[str, str]:
    verify_target(url, os.environ)
    root = Path(tempfile.mkdtemp(prefix="m1-server-env-"))
    marker = root / "empty.env"
    marker.touch()
    return build_isolated_env(
        root,
        extra={
            "TY_ENV_FILE": str(marker),
            **markers(),
            "APP_PROFILE": "server",
            "DATABASE_URL": url,
            "AUTH_TYPE": auth,
            "SECRET_KEY": "m1-server-secret",
            "EMBEDDING_MODEL": "synthetic://m1-server",
            "OPENAI_EMBEDDING_DIMENSION": dimension,
            "DEV_AUTO_USER": "FALSE",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
    )


def _run(
    module_spec: list[str], url: str, *, auth: str = "JWT", dimension: str = "768"
):
    return subprocess.run(
        [sys.executable, "-s", "-B", *module_spec],
        cwd=str(BACKEND_ROOT),
        env=_env(url, auth=auth, dimension=dimension),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )


def _migrate(url: str, *args: str, auth: str = "JWT", dimension: str = "768"):
    return _run(
        ["-m", "app.infrastructure.database.migrate", *args],
        url,
        auth=auth,
        dimension=dimension,
    )


def _sample(url: str, mode: str, revision: str = "head") -> dict:
    result_path = Path(tempfile.mkdtemp(prefix="m1-server-sample-")) / f"{mode}.json"
    result = _run(
        [
            str(SAMPLE),
            "--mode",
            mode,
            "--revision",
            revision,
            "--result",
            str(result_path),
        ],
        url,
    )
    assert result.returncode == 0, (mode, result.stderr)
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    shutil.rmtree(result_path.parent, ignore_errors=True)
    return payload


def test_wrong_password_is_refused():
    import psycopg
    from sqlalchemy.engine import make_url

    verify_target(PG_URL, os.environ)
    wrong = make_url(PG_URL).set(drivername="postgresql", password="incorrect")
    with pytest.raises(psycopg.OperationalError, match="password|认证|密码"):
        psycopg.connect(wrong.render_as_string(hide_password=False))


def test_empty_database_upgrades_along_original_chain() -> None:
    assert PG_URL
    init = _migrate(PG_URL, "init")
    assert init.returncode == 0, init.stderr[-2500:]

    state = _sample(PG_URL, "inspect")
    assert state["version"] == HEAD
    assert [row[0] for row in state["dimensions"]] == ["chunks", "documents"]
    assert all("vector(768)" in row[1] for row in state["dimensions"])
    for index in (
        "document_vector_index",
        "chucks_vector_index",
        "document_search_index",
        "chucks_search_index",
    ):
        assert index in state["indexes"]

    check = _migrate(PG_URL, "check")
    assert check.returncode == 0, check.stderr[-2500:]

    again = _migrate(PG_URL, "check")
    assert again.returncode == 0


def test_legacy_chain_with_data_survives_upgrade() -> None:
    assert PG_ORM_URL
    legacy = _sample(PG_ORM_URL, "alembic", "d9e0f1a2b3c4")
    assert legacy["revision"] == "d9e0f1a2b3c4"
    seeded = _sample(PG_ORM_URL, "seed_legacy")
    before = _sample(PG_ORM_URL, "inspect")
    for action in ("init", "upgrade"):
        conflict = _migrate(PG_ORM_URL, action, dimension="1024", auth="GOOGLE")
        assert conflict.returncode != 0 and "维度" in conflict.stderr
        assert _sample(PG_ORM_URL, "inspect") == before

    refused = _migrate(PG_ORM_URL, "upgrade", "--backup-dir", "unsupported")
    assert refused.returncode != 0 and "--backup-dir" in refused.stderr
    upgrade = _migrate(PG_ORM_URL, "upgrade")
    assert upgrade.returncode == 0, upgrade.stderr[-2500:]

    state = _sample(PG_ORM_URL, "inspect")
    assert before["version"] == "d9e0f1a2b3c4"
    assert state["version"] == HEAD
    assert before["records"]["user"][0]["id"] == seeded["user_id"]
    assert before["records"] == state["records"]
    assert state["counts"]["documents"] == 1, seeded
    assert state["counts"]["chunks"] == 1
    assert state["counts"]["searchspaces"] == 1
    assert all("vector(768)" in row[1] for row in state["dimensions"])

    check = _migrate(PG_ORM_URL, "check")
    assert check.returncode == 0, check.stderr[-2500:]


def test_unversioned_non_empty_database_is_refused() -> None:
    assert PG_STARTUP_URL
    _sample(PG_STARTUP_URL, "create_all")

    refused = _migrate(PG_STARTUP_URL, "init")
    assert refused.returncode != 0
    assert "未版本化" in refused.stderr or "stamp" in refused.stderr

    state = _sample(PG_STARTUP_URL, "inspect")
    assert state["version"] is None


def test_dimension_conflict_is_refused() -> None:
    assert PG_URL
    _sample(PG_URL, "alembic", HEAD)

    conflicted = _migrate(PG_URL, "check", dimension="1024")
    assert conflicted.returncode != 0
    assert "维度" in conflicted.stderr

    state = _sample(PG_URL, "inspect")
    assert all("vector(768)" in row[1] for row in state["dimensions"])


def test_google_init_creates_oauth_table() -> None:
    assert PG_URL
    google = _migrate(PG_URL, "init", auth="GOOGLE")
    assert google.returncode == 0, google.stderr[-2500:]

    state = _sample(PG_URL, "inspect")
    assert "oauth_account" in state["tables"]

    jwt_check = _migrate(PG_URL, "check", auth="JWT")
    assert jwt_check.returncode != 0
    assert "oauth_account" in jwt_check.stderr


@pytest.mark.skipif(
    os.environ.get("V050_TEST_PG_HAS_VECTOR") != "0",
    reason="只在 --without-vector 实例里验证扩展缺失拒绝",
)
def test_missing_extension_requires_admin() -> None:
    assert PG_URL
    for action in ("check", "init", "upgrade"):
        result = _migrate(PG_URL, action)
        assert result.returncode != 0
        assert "vector" in result.stderr
        assert "管理员" in result.stderr


def test_reject_existing_structure_drift():
    import psycopg

    assert PG_URL
    verify_target(PG_URL, os.environ)
    assert _migrate(PG_URL, "init", auth="GOOGLE").returncode == 0
    dsn = PG_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP INDEX document_vector_index")
        conn.execute("CREATE INDEX document_vector_index ON documents (id)")
    for action in ("check", "upgrade"):
        result = _migrate(PG_URL, action, auth="GOOGLE")
        assert result.returncode != 0 and "document_vector_index" in result.stderr
    with psycopg.connect(dsn) as conn:
        conn.execute("DROP INDEX document_vector_index")
        conn.execute(
            "CREATE INDEX document_vector_index ON documents USING hnsw (embedding public.vector_cosine_ops)"
        )
        conn.execute(
            "ALTER TABLE oauth_account DROP CONSTRAINT oauth_account_user_id_fkey"
        )
        conn.execute(
            'ALTER TABLE oauth_account ADD FOREIGN KEY (user_id) REFERENCES "user"(id)'
        )
    for action in ("check", "init"):
        result = _migrate(PG_URL, action, auth="GOOGLE")
        assert result.returncode != 0 and "CASCADE" in result.stderr
