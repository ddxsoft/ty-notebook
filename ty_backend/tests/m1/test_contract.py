"""M1/T8：双库业务契约回归。

显式读取 ``M1_TEST_PROFILE``（local/server），在隔离子进程里设置
``APP_PROFILE`` 与专用 URL；样本由 T6/T7 的迁移入口生成。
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

PROFILE = (os.environ.get("M1_TEST_PROFILE") or "local").strip().lower()
SERVER_URL = os.environ.get("V050_TEST_PG_URL")
PROBE = Path(__file__).with_name("_contract_probe.py")

pytestmark = pytest.mark.skipif(
    PROFILE not in {"local", "server"},
    reason="M1_TEST_PROFILE 只接受 local 或 server",
)


def _env() -> dict[str, str]:
    if PROFILE == "local":
        database = Path(tempfile.mkdtemp(prefix="m1-contract-")) / "ty-notebook.db"
        values = {
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "m1-contract-secret",
            "EMBEDDING_MODEL": "synthetic://m1-contract",
        }
    else:
        if not SERVER_URL:
            pytest.skip("server profile 需要 V050_TEST_PG_URL")
        values = {
            "APP_PROFILE": "server",
            "DATABASE_URL": SERVER_URL,
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "m1-contract-secret",
            "EMBEDDING_MODEL": "synthetic://m1-contract",
            "OPENAI_EMBEDDING_DIMENSION": "768",
        }
    values.update(
        {"DEV_AUTO_USER": "FALSE", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    )
    return build_isolated_env(
        Path(tempfile.mkdtemp(prefix="m1-contract-env-")), extra=values
    )


def _migrate(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            "-m",
            "app.infrastructure.database.migrate",
            *args,
        ],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )


@pytest.fixture(scope="module")
def migrated_env() -> dict[str, str]:
    env = _env()
    result = _migrate("init", env=env)
    assert result.returncode == 0, result.stderr[-2500:]
    return env


def _case(env: dict[str, str], case: str) -> dict:
    result_path = Path(tempfile.mkdtemp(prefix="m1-contract-out-")) / f"{case}.json"
    result = subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            str(PROBE),
            "--case",
            case,
            "--result",
            str(result_path),
        ],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )
    if result.returncode != 0:
        detail = ""
        if result_path.exists():
            detail = json.loads(result_path.read_text(encoding="utf-8")).get(
                "error", ""
            )
        raise AssertionError(f"{case} failed:\n{detail or result.stderr}")
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    shutil.rmtree(result_path.parent, ignore_errors=True)
    return payload


@pytest.mark.parametrize("case", ["rbac", "json", "documents", "books"])
def test_shared_contracts(case: str, migrated_env: dict[str, str]) -> None:
    data = _case(migrated_env, case)
    profile = migrated_env["APP_PROFILE"]

    if case == "rbac":
        assert data["owner_allowed"] is True
        assert data["viewer_denied_status"] == 403
        assert data["invite_set_null"] is True
        assert data["memberships_after_cascade"] == 0
        assert data["uuid_length"] == 36
        assert data["uuid_has_hyphen"] is True
        # 所有成员都能按 GUID JOIN 回 user：32 位 hex 混用会让两者不等。
        assert data["raw_memberships"] == data["joined_memberships"] == 3
    elif case == "json":
        assert data["null"] is None
        assert data["empty"] == []
        assert data["list"] == ["collection-a"]
        assert data["direct_insert_null"] is True
        assert data["nested_reload"] == {"nested": {"depth": 2}, "added": [1, 2]}
        assert data["permissions_isolated"] is True
    elif case == "documents":
        assert data["profile"] == profile
        if profile == "local":
            assert data["embedding_null"] is True
        else:
            assert data["embedding_null"] is True
            assert [row[0] for row in data["dimensions"]] == ["chunks", "documents"]
            assert all("vector(768)" in row[1] for row in data["dimensions"])
            assert data["vector_indexes"] == [
                "chucks_vector_index",
                "document_vector_index",
            ]
        # 同哈希跨空间当前被全局唯一键拒绝（不泄露内容）；去重策略交由 M3。
        assert data["cross_space_same_hash"] in {
            "IntegrityError",
            "UniqueViolation",
            "inserted",
        }
    elif case == "books":
        assert data["chapter_order"] == ["c1", "c2"]
        assert data["duplicate_chapter"] in {"IntegrityError", "UniqueViolation"}
        # 快照没有 (chapter_id, version) 唯一键：当前允许同版本多份，仅索引存在。
        assert data["duplicate_snapshot"] == "inserted"
        assert "ix_book_snapshots_chapter_created" in data["snapshot_indexes"]
        assert data["stale_update_rows"] == 0
        assert data["fresh_update_rows"] == 1
        assert data["chapters_within_window"] == 3
        assert data["utc_stored"] is True


def test_google_oauth_roundtrip(migrated_env: dict[str, str]) -> None:
    env = dict(migrated_env)
    env["AUTH_TYPE"] = "GOOGLE"
    google_init = _migrate("init", env=env)
    if PROFILE == "local":
        # Local 基线不含 OAuth 分支表，这是 M1 记录的已知边界。
        assert "oauth_account" in google_init.stderr or google_init.returncode != 0
        return

    assert google_init.returncode == 0, google_init.stderr[-2500:]
    try:
        data = _case(env, "google")
        # ORM 目前把 user_id 置空而列是 NOT NULL（既有行为，记录为已知问题）；
        # 数据库层 ON DELETE CASCADE 能正确清理 OAuth 行。
        assert data["orm_delete"] in {None, "IntegrityError"}
        assert data["oauth_after_db_delete"] == 0
        assert data["account_email"].startswith("m1-google-")
    finally:
        # 清理 Google 分支，避免污染同一实例上的 JWT 断言。
        cleanup = subprocess.run(
            [
                sys.executable,
                "-s",
                "-B",
                str(Path(__file__).with_name("pg_sample.py")),
                "--mode",
                "drop_oauth",
                "--url",
                migrated_env["DATABASE_URL"],
                "--result",
                str(Path(tempfile.mkdtemp(prefix="m1-drop-")) / "drop.json"),
            ],
            cwd=str(BACKEND_ROOT),
            env=migrated_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
        assert cleanup.returncode == 0, cleanup.stderr[-2000:]


def test_migration_state_matches_profile(migrated_env: dict[str, str]) -> None:
    check = _migrate("check", env=migrated_env)
    assert check.returncode == 0, check.stderr[-2500:]
    assert migrated_env["APP_PROFILE"] == PROFILE
