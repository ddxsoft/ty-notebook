"""T1.5 tests: local_launcher desktop CLI subcommands (inspect, safe-upgrade, active-task)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from scripts import m5_transfer as m5

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _make_local_env(root: Path) -> tuple[Path, dict[str, str]]:
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "ty-notebook.db"
    cp_path = data_dir / "ty-notebook.checkpoints.db"
    env = os.environ.copy()
    env.update(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
            "DATABASE_CHECKPOINT_PATH": str(cp_path),
            "TASK_FILE_ROOT": str(data_dir / "files"),
            "WRITING_EXPORT_DIR": str(data_dir / "files" / "exports"),
            "SECRET_KEY": "test-secret-key-0123456789abcdef",
        }
    )
    return data_dir, env


def _run_cli(argv: list[str], env: dict[str, str]) -> tuple[int, dict | None, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "app.infrastructure.local_launcher", *argv],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    payload = None
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    if lines:
        payload = json.loads(lines[-1])
    return proc.returncode, payload, proc.stderr


def _init_and_downgrade(env: dict[str, str], target_rev: str | None = None) -> None:
    script = """
import asyncio
from alembic import command
from app.bootstrap import bootstrap
from app.infrastructure.database.local import alembic_config, init_local

settings = bootstrap(required="local")
asyncio.run(init_local(settings, rebuild=False))
"""
    if target_rev:
        script += f'\ncommand.downgrade(alembic_config(settings), "{target_rev}")\n'
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"fixture init failed: stdout={proc.stdout}\nstderr={proc.stderr}"


def test_inspect_empty_clean_and_ready_dirs(tmp_path: Path) -> None:
    data_dir, env = _make_local_env(tmp_path)

    rc, payload, err = _run_cli(["inspect", "--data-dir", str(data_dir)], env)
    assert rc == 0, err
    assert payload is not None
    assert payload["state"] == "empty_clean"
    assert payload["head_revision"] == "0006_reader_annotations"
    assert not (data_dir / "ty-notebook.db").exists()

    rc_prep, prep_payload, err_prep = _run_cli(
        ["prepare", "--data-dir", str(data_dir), "--allow-init"], env
    )
    assert rc_prep == 0, err_prep
    assert prep_payload is not None and prep_payload["created"] is True

    rc2, payload2, err2 = _run_cli(["inspect", "--data-dir", str(data_dir)], env)
    assert rc2 == 0, err2
    assert payload2 is not None
    assert payload2["state"] == "ready"
    assert payload2["current_revision"] == payload2["head_revision"]


def test_inspect_blocked_on_dirty_dir_missing_pair_and_unknown_db(tmp_path: Path) -> None:
    # 1. Dirty dir
    dirty_dir, env1 = _make_local_env(tmp_path / "case1")
    (dirty_dir / "stray.txt").write_text("oops", encoding="utf-8")
    rc, payload, err = _run_cli(["inspect", "--data-dir", str(dirty_dir)], env1)
    assert rc == 0, err
    assert payload is not None
    assert payload["state"] == "blocked"
    assert payload["reason_code"] == "dirty_dir"
    assert not (dirty_dir / "ty-notebook.db").exists()

    # 2. Missing pair
    pair_dir, env2 = _make_local_env(tmp_path / "case2")
    (pair_dir / "ty-notebook.db").write_bytes(b"")
    rc2, payload2, err2 = _run_cli(["inspect", "--data-dir", str(pair_dir)], env2)
    assert rc2 == 0, err2
    assert payload2 is not None
    assert payload2["state"] == "blocked"
    assert payload2["reason_code"] == "missing_pair"

    # 3. Unknown / invalid DB
    bad_dir, env3 = _make_local_env(tmp_path / "case3")
    (bad_dir / "ty-notebook.db").write_bytes(b"not-a-sqlite-db")
    (bad_dir / "ty-notebook.checkpoints.db").write_bytes(b"not-a-sqlite-db")
    rc3, payload3, err3 = _run_cli(["inspect", "--data-dir", str(bad_dir)], env3)
    assert rc3 == 0, err3
    assert payload3 is not None
    assert payload3["state"] == "blocked"
    assert payload3["reason_code"] == "invalid_db"


def test_inspect_and_safe_upgrade_from_0005_to_0006(tmp_path: Path) -> None:
    data_dir, env = _make_local_env(tmp_path)
    _init_and_downgrade(env, "0005_local_owner")

    rc, payload, err = _run_cli(["inspect", "--data-dir", str(data_dir)], env)
    assert rc == 0, err
    assert payload is not None
    assert payload["state"] == "needs_upgrade"
    assert payload["current_revision"] == "0005_local_owner"
    assert payload["head_revision"] == "0006_reader_annotations"

    rc_up, up_payload, err_up = _run_cli(
        ["safe-upgrade", "--data-dir", str(data_dir)], env
    )
    assert rc_up == 0, f"safe-upgrade failed: {err_up}"
    assert up_payload is not None
    assert up_payload["status"] == "ok"
    assert up_payload["from_revision"] == "0005_local_owner"
    assert up_payload["to_revision"] == "0006_reader_annotations"

    backup_dir = Path(up_payload["backup_dir"])
    assert backup_dir.is_dir()
    m5.verify_backup_snapshot(backup_dir)

    rc_after, after_payload, err_after = _run_cli(
        ["inspect", "--data-dir", str(data_dir)], env
    )
    assert rc_after == 0, err_after
    assert after_payload is not None
    assert after_payload["state"] == "ready"
    assert after_payload["current_revision"] == "0006_reader_annotations"


def test_safe_upgrade_aborts_without_modifying_db_if_backup_verify_fails(
    tmp_path: Path,
) -> None:
    data_dir, env = _make_local_env(tmp_path)
    _init_and_downgrade(env, "0005_local_owner")

    boom_script = f"""
import sys
from app.infrastructure import local_launcher
from scripts import m5_transfer as m5

def _boom(_backup_dir):
    raise m5.M5Error("simulated backup verification failure")

m5.verify_backup_snapshot = _boom
sys.exit(local_launcher.main(["safe-upgrade", "--data-dir", {str(data_dir)!r}]))
"""
    proc = subprocess.run(
        [sys.executable, "-c", boom_script],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1

    rc_after, after_payload, err_after = _run_cli(
        ["inspect", "--data-dir", str(data_dir)], env
    )
    assert rc_after == 0, err_after
    assert after_payload is not None
    assert after_payload["state"] == "needs_upgrade"
    assert after_payload["current_revision"] == "0005_local_owner"


def test_active_task_reports_idle_and_running_execution(tmp_path: Path) -> None:
    data_dir, env = _make_local_env(tmp_path)
    _init_and_downgrade(env)

    rc_idle, idle_payload, err = _run_cli(
        ["active-task", "--data-dir", str(data_dir)], env
    )
    assert rc_idle == 0, err
    assert idle_payload is not None
    assert idle_payload["has_active_task"] is False
    assert idle_payload["task_id"] is None

    db_path = data_dir / "ty-notebook.db"
    with closing(sqlite3.connect(db_path)) as conn:
        instance_id = conn.execute(
            "SELECT instance_id FROM local_instance LIMIT 1"
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO local_executions (
                task_id, instance_id, name, state, payload, created_at
            ) VALUES (?, ?, ?, ?, ?, datetime('now'))
            """,
            ("task-run-1", instance_id, "generate_podcast", "running", "{}"),
        )
        conn.commit()

    rc_busy, busy_payload, err_busy = _run_cli(
        ["active-task", "--data-dir", str(data_dir)], env
    )
    assert rc_busy == 0, err_busy
    assert busy_payload is not None
    assert busy_payload["has_active_task"] is True
    assert busy_payload["task_id"] == "task-run-1"
    assert busy_payload["task_name"] == "generate_podcast"

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "UPDATE local_executions SET state='completed' WHERE task_id='task-run-1'"
        )
        conn.commit()

    rc_done, done_payload, err_done = _run_cli(
        ["active-task", "--data-dir", str(data_dir)], env
    )
    assert rc_done == 0, err_done
    assert done_payload is not None
    assert done_payload["has_active_task"] is False
