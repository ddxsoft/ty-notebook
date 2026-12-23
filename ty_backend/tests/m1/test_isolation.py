"""M1/T1：正式 SQLite 依赖与隔离测试边界。"""

from __future__ import annotations

import importlib.metadata as metadata
import json
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement

from tests.baseline_v050._isolation import (
    BACKEND_ROOT,
    BASE_DIR,
    build_isolated_env,
    run_script,
)


def _locked_versions() -> dict[str, str]:
    lock = tomllib.loads((BACKEND_ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {item["name"]: item["version"] for item in lock["package"]}


def test_sqlite_dependencies_are_directly_declared() -> None:
    project = tomllib.loads(
        (BACKEND_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    requirements = {
        Requirement(raw).name.lower(): Requirement(raw)
        for raw in project["project"]["dependencies"]
    }

    assert "aiosqlite" in requirements
    assert "langgraph-checkpoint-sqlite" in requirements
    assert requirements["aiosqlite"].specifier.contains("0.20")
    assert requirements["langgraph-checkpoint-sqlite"].specifier.contains("3.2.0")


def test_sqlite_lock_keeps_the_verified_dependency_set() -> None:
    versions = _locked_versions()

    assert versions["aiosqlite"] == "0.21.0"
    assert versions["langgraph-checkpoint-sqlite"] == "3.2.0"
    assert versions["sqlite-vec"] == "0.1.9"
    assert versions["langgraph"] == "1.3.5"
    assert versions["deepagents"] == "0.7.54"
    installed = {
        dist.metadata["Name"].lower(): dist.version for dist in metadata.distributions()
    }
    for name in ("aiosqlite", "langgraph-checkpoint-sqlite", "sqlite-vec"):
        assert installed.get(name) == versions[name]


def test_sandbox_copies_runtime_sources_without_real_configuration_or_data(
    sandbox: Path, tmp_path: Path
) -> None:
    assert sandbox.resolve().is_relative_to(tmp_path.resolve())
    for relative in (
        "app",
        "main.py",
        "celery_worker.py",
        "alembic",
        "alembic.ini",
    ):
        assert (sandbox / relative).exists()
    assert not (sandbox / ".env").exists()
    assert not (sandbox / ".dev-token").exists()
    assert not (sandbox / "data").exists()
    assert not (sandbox / ".venv").exists()
    assert not (sandbox / "tests").exists()


def test_sandbox_child_receives_only_allowlisted_environment(
    sandbox: Path, monkeypatch
) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://leak:secret@real.invalid/prod"
    )
    monkeypatch.setenv("OPENAI_API_KEY", "sk-m1-parent-sentinel")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    env = build_isolated_env(sandbox, extra={"M1_SYNTHETIC_FLAG": "1"})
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
    assert "M1_SYNTHETIC_FLAG" in keys
    assert env["LANGSMITH_TRACING"] == "false"
    assert env["LANGCHAIN_TRACING_V2"] == "false"
    for key in ("TEMP", "TMP", "HOME", "USERPROFILE"):
        assert Path(env[key]).resolve().is_relative_to(sandbox.resolve())


def test_sandbox_guard_blocks_external_write_and_network(
    sandbox: Path, tmp_path: Path
) -> None:
    outside_target = tmp_path / "outside" / "must-not-exist.txt"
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
    assert {"network", "write_outside_sandbox"} <= {
        event["category"] for event in data["blocked_events"]
    }
