"""T0 隔离基线：环境剥离、沙箱副本、守卫与 PG 拒绝逻辑。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tests.baseline_v050._isolation import (
    BASE_DIR,
    build_isolated_env,
    contains_sensitive_key,
    copy_entry_tree,
    run_script,
)


def test_isolated_env_only_carries_allowlisted_system_vars(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    base = {
        "SYSTEMROOT": "C:\\Windows",
        "WINDIR": "C:\\Windows",
        "PATH": "C:\\Windows\\System32",
        "DATABASE_URL": "postgresql+asyncpg://user:secret@real.invalid/db",
        "CELERY_BROKER_URL": "redis://real.invalid:6379/0",
        "OPENAI_API_KEY": "sk-sentinel",
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_API_KEY": "ls-sentinel",
        "DEV_AUTO_USER_TOKEN_PATH": str(tmp_path / "real.dev-token"),
        "HTTP_PROXY": "http://127.0.0.1:10808",
        "SOME_UNLISTED_VAR": "should-not-leak",
    }
    env = build_isolated_env(sandbox, extra={"SYNTHETIC_FLAG": "1"}, base=base)

    assert contains_sensitive_key(env) == []
    assert "DATABASE_URL" not in env
    assert "PATH" not in env
    assert "SOME_UNLISTED_VAR" not in env
    assert env["SYSTEMROOT"] == "C:\\Windows"
    assert env["SYNTHETIC_FLAG"] == "1"
    assert Path(env["TEMP"]).resolve().is_relative_to(sandbox.resolve())
    assert Path(env["USERPROFILE"]).resolve().is_relative_to(sandbox.resolve())

    # 子进程实测：父进程敏感变量确实没有传入。
    result = run_script(
        sys.executable,
        BASE_DIR / "_env_dump_probe.py",
        env=env,
        cwd=sandbox,
    )
    assert result.returncode == 0, result.stderr
    keys = json.loads(result.stdout.strip().splitlines()[-1])
    assert "DATABASE_URL" not in keys
    assert "OPENAI_API_KEY" not in keys
    assert "SYNTHETIC_FLAG" in keys

    # 再次确认即便父进程环境包含泄漏值，也不会进入子进程。
    import os

    old = os.environ.get("DATABASE_URL")
    try:
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://leak.invalid/db"
        env2 = build_isolated_env(sandbox)
        assert "DATABASE_URL" not in env2
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old


def test_sandbox_copies_entries_and_guard_blocks_external_effects(
    tmp_path: Path,
) -> None:
    sandbox = tmp_path / "sandbox"
    copied = copy_entry_tree(sandbox, include_alembic=True)
    assert (sandbox / "main.py").exists()
    assert (sandbox / "app" / "config" / "__init__.py").exists()
    assert (sandbox / "app" / "celery_app.py").exists()
    assert (sandbox / "alembic" / "env.py").exists()
    assert "app" in copied
    # 沙箱副本不是真实仓库路径，也没有真实 .env 副本。
    assert (sandbox / "app" / "config" / "__init__.py").resolve() != (
        BASE_DIR.parent.parent / "app" / "config" / "__init__.py"
    ).resolve()
    assert not (sandbox / ".env").exists()

    outside_target = tmp_path / "outside" / ".dev-token"
    outside_target.parent.mkdir(parents=True, exist_ok=True)
    result_path = sandbox / "isolation_result.json"
    env = build_isolated_env(sandbox)
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_isolation.py",
        args=[
            "--allowed-root",
            str(sandbox),
            "--outside-target",
            str(outside_target),
            "--result",
            str(result_path),
        ],
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["inside_write_ok"] is True
    assert data["outside_write_blocked"] is True
    assert data["network_blocked"] is True
    assert not outside_target.exists()
    categories = {e["category"] for e in data["blocked_events"]}
    assert {"write_outside_sandbox", "network"} <= categories


def test_pg_without_dedicated_url_exits_incomplete_without_connection(
    tmp_path: Path,
) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env = build_isolated_env(sandbox)
    result_path = tmp_path / "pg_incomplete.json"
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_pg.py",
        args=["--require-pg", "--result", str(result_path)],
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode != 0
    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["status"] == "incomplete"
    assert data["connection_attempts"] == 0
    assert data["reason"] == "V050_TEST_PG_URL_missing"


def test_pg_rejects_mismatched_identity_target_with_stand_in(
    tmp_path: Path,
) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env = build_isolated_env(sandbox)
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_pg.py",
        args=["--identity-selftest"],
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["accepted_exact_match"] is True
    assert data["rejected_role"] is True
    assert data["rejected_database"] is True
    assert data["rejected_instance"] is True
    assert data["connection_attempts"] == 0
