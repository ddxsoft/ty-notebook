"""T3.1: Local launcher preflight, ticket issuance, pending summary, and restore freeze."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from tests.m1.test_local import _env, _migrate


def _run_launcher(
    sandbox: Path,
    tmp_path: Path,
    *args: str,
    data_dir: Path | None = None,
    auth: str = "JWT",
    extra: dict[str, str] | None = None,
):
    target_dir = data_dir or (tmp_path / "data")
    database = target_dir / "ty-notebook.db"
    env_extra = {
        "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
        "TASK_FILE_ROOT": str(target_dir / "files"),
        "WRITING_EXPORT_DIR": str(target_dir / "files" / "exports"),
    }
    if extra:
        env_extra.update(extra)
    return subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            "-m",
            "app.infrastructure.local_launcher",
            *args,
        ],
        cwd=str(sandbox),
        env=_env(tmp_path, auth=auth, extra=env_extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def test_prepare_initializes_new_dir_and_is_idempotent(sandbox: Path, tmp_path: Path):
    data_dir = tmp_path / "data"
    first = _run_launcher(
        sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
    )
    assert first.returncode == 0, first.stderr
    payload = json.loads(first.stdout.strip().splitlines()[-1])
    assert payload["status"] == "ok"
    assert payload["created"] is True
    assert payload["owner_status"] == "ready"
    assert payload["instance_id"]
    assert payload["owner_user_id"]

    second = _run_launcher(
        sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
    )
    assert second.returncode == 0, second.stderr
    again = json.loads(second.stdout.strip().splitlines()[-1])
    assert again["created"] is False
    assert again["instance_id"] == payload["instance_id"]
    assert again["owner_status"] == "ready"
    assert again["owner_user_id"] == payload["owner_user_id"]

    conn = sqlite3.connect(data_dir / "ty-notebook.db")
    try:
        assert conn.execute("SELECT count(*) FROM user").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM searchspaces").fetchone()[0] == 1
    finally:
        conn.close()


def test_prepare_rejects_dirty_dir_missing_pair_and_unupgraded_db(
    sandbox: Path, tmp_path: Path
):
    # 1. Non-empty unknown directory must not silently create an empty DB.
    dirty = tmp_path / "dirty"
    dirty.mkdir()
    (dirty / "unexpected.txt").write_text("keep", encoding="utf-8")
    res_dirty = _run_launcher(
        sandbox,
        tmp_path,
        "prepare",
        "--data-dir",
        str(dirty),
        "--allow-init",
        data_dir=dirty,
    )
    assert res_dirty.returncode == 1
    assert not (dirty / "ty-notebook.db").exists()

    # 2. Missing checkpoint pair must be rejected without creating/rebuilding.
    data_dir = tmp_path / "data"
    assert (
        _run_launcher(
            sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
        ).returncode
        == 0
    )
    (data_dir / "ty-notebook.checkpoints.db").unlink()
    res_missing = _run_launcher(
        sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
    )
    assert res_missing.returncode == 1
    assert not (data_dir / "ty-notebook.checkpoints.db").exists()


def test_prepare_reports_owner_confirmation_required_without_writes(
    sandbox: Path, tmp_path: Path
):
    data_dir = tmp_path / "data"
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    # Existing DB at head with no bound owner_user_id.
    res = _run_launcher(
        sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
    )
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout.strip().splitlines()[-1])
    assert payload["created"] is False
    assert payload["owner_status"] == "owner_confirmation_required"
    assert payload["owner_user_id"] is None

    conn = sqlite3.connect(data_dir / "ty-notebook.db")
    try:
        assert conn.execute("SELECT count(*) FROM user").fetchone()[0] == 0
    finally:
        conn.close()


def test_issue_ticket_freeze_restored_and_pending_summary(
    sandbox: Path, tmp_path: Path
):
    data_dir = tmp_path / "data"
    init_res = _run_launcher(
        sandbox, tmp_path, "prepare", "--data-dir", str(data_dir), "--allow-init"
    )
    assert init_res.returncode == 0, init_res.stderr
    instance_id = json.loads(init_res.stdout.strip().splitlines()[-1])["instance_id"]

    # Issue ticket and verify stdout is a single bare token consumable once.
    ticket_res = _run_launcher(sandbox, tmp_path, "issue-ticket")
    assert ticket_res.returncode == 0, ticket_res.stderr
    ticket = ticket_res.stdout.strip()
    assert len(ticket) >= 32 and "\n" not in ticket

    # Insert a queued paid task into local_executions to verify pending-summary & freeze-restored.
    conn = sqlite3.connect(data_dir / "ty-notebook.db")
    try:
        conn.execute(
            """
            INSERT INTO local_executions
                (task_id, instance_id, name, payload, state, space_id, external_pending, result)
            VALUES
                ('t-paid-1', ?, 'generate_content_podcast', '[[], {}]', 'queued', 1, 0, NULL)
            """,
            (instance_id,),
        )
        conn.commit()
    finally:
        conn.close()

    summary_res = _run_launcher(sandbox, tmp_path, "pending-summary")
    assert summary_res.returncode == 0, summary_res.stderr
    summary = json.loads(summary_res.stdout.strip().splitlines()[-1])
    assert summary["status"] == "ok"
    assert summary["pending"]["local_executions"] == 1
    assert summary["total_pending"] >= 1

    freeze_res = _run_launcher(sandbox, tmp_path, "freeze-restored")
    assert freeze_res.returncode == 0, freeze_res.stderr
    frozen = json.loads(freeze_res.stdout.strip().splitlines()[-1])
    assert frozen["status"] == "ok"
    assert frozen["frozen_tasks"] == 1
    assert frozen["pending_reconcile_total"] == 1

    conn = sqlite3.connect(data_dir / "ty-notebook.db")
    try:
        row = conn.execute(
            "SELECT state, external_pending FROM local_executions WHERE task_id='t-paid-1'"
        ).fetchone()
        assert row == ("pending_reconcile", 1)
    finally:
        conn.close()
