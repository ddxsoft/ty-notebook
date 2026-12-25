"""T3.4: Legacy Local backup/upgrade drill and snapshot restore paid-task freeze."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from tests.baseline_v050._isolation import BACKEND_ROOT
from tests.m1.test_local import _env, _migrate


def _run_module(
    cwd: Path,
    tmp_path: Path,
    module: str,
    *args: str,
    data_dir: Path | None = None,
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
        [sys.executable, "-s", "-B", "-m", module, *args],
        cwd=str(cwd),
        env=_env(tmp_path, extra=env_extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def _create_legacy_0003_instance(sandbox: Path, tmp_path: Path) -> Path:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    downgrade_script = (
        "from alembic import command; "
        "from app.bootstrap import bootstrap; "
        "from app.infrastructure.database import local; "
        "s = bootstrap('local'); "
        "command.downgrade(local.alembic_config(s), '0003_search')"
    )
    env = _env(tmp_path)
    down = subprocess.run(
        [sys.executable, "-s", "-B", "-c", downgrade_script],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert down.returncode == 0, down.stderr

    data_dir = tmp_path / "data"
    files_dir = data_dir / "files"
    (files_dir / "attachments").mkdir(parents=True, exist_ok=True)
    (files_dir / "attachments" / "legacy.txt").write_text(
        "legacy attachment body", encoding="utf-8"
    )
    # Ephemeral runtime artifacts at root must not enter backup/files.
    (data_dir / "ty-notebook.launch").write_text("ephemeral", encoding="utf-8")
    (data_dir / "local-secret.key").write_text("secret", encoding="utf-8")

    with closing(sqlite3.connect(data_dir / "ty-notebook.db")) as conn:
        instance_id = conn.execute(
            "SELECT instance_id FROM local_instance LIMIT 1"
        ).fetchone()[0]
        user_id = "11111111-1111-1111-1111-111111111111"
        conn.execute(
            """
            INSERT INTO user (id, email, hashed_password, is_active, is_superuser, is_verified, pages_limit, pages_used)
            VALUES (?, 'legacy@example.com', 'hash', 1, 0, 1, 500, 0)
            """,
            (user_id,),
        )
        conn.execute(
            """
            INSERT INTO searchspaces (id, name, description, user_id, citations_enabled, qna_custom_instructions, created_at)
            VALUES (1, '旧空间', '', ?, 1, '', '2026-12-25 00:00:00')
            """,
            (user_id,),
        )
        conn.execute(
            """
            INSERT INTO documents (id, title, document_type, content, content_hash, search_space_id, created_at)
            VALUES (1, '旧版笔记', 'NOTE', '旧版正文', 'legacy-note-hash', 1, '2026-12-25 00:00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO local_import_jobs
                (request_id, instance_id, search_space_id, user_id, source_key, staged_path, status, created_at)
            VALUES
                ('req-legacy-1', ?, 1, ?, 'src-key', 'attachments/legacy.txt', 'pending', '2026-12-25 00:00:00')
            """,
            (instance_id, user_id),
        )
        conn.commit()
    return data_dir


def test_legacy_0003_backup_upgrade_and_owner_confirmation(
    sandbox: Path, tmp_path: Path
):
    data_dir = _create_legacy_0003_instance(sandbox, tmp_path)
    backup_dir = tmp_path / "pre_upgrade_backup"
    backup_report = tmp_path / "backup_report.json"

    bak = _run_module(
        BACKEND_ROOT,
        tmp_path,
        "scripts.m5",
        "backup",
        "--source",
        str(data_dir),
        "--target",
        str(backup_dir),
        "--report",
        str(backup_report),
    )
    assert bak.returncode == 0, bak.stderr
    report = json.loads(backup_report.read_text(encoding="utf-8"))
    assert report["status"] == "ok"
    assert report["schema_version"] == "0003_search"
    assert report["pending_tasks"]["local_import_jobs"] == 1
    assert not (backup_dir / "files" / "ty-notebook.launch").exists()

    upg_bak = tmp_path / "upgrade_db_backup"
    upg = _migrate(sandbox, tmp_path, "upgrade", "--backup-dir", str(upg_bak))
    assert upg.returncode == 0, upg.stderr

    prep = _run_module(
        sandbox,
        tmp_path,
        "app.infrastructure.local_launcher",
        "prepare",
        "--data-dir",
        str(data_dir),
        "--allow-init",
    )
    assert prep.returncode == 0, prep.stderr
    prep_data = json.loads(prep.stdout.strip().splitlines()[-1])
    assert prep_data["owner_status"] == "owner_confirmation_required"
    assert prep_data["owner_user_id"] is None

    with closing(sqlite3.connect(data_dir / "ty-notebook.db")) as conn:
        assert conn.execute(
            "SELECT version_num FROM local_alembic_version"
        ).fetchone() == ("0006_reader_annotations",)
        assert conn.execute(
            "SELECT title, content FROM documents WHERE id=1"
        ).fetchone() == ("旧版笔记", "旧版正文")
        assert conn.execute("SELECT count(*) FROM user").fetchone() == (1,)
    assert (data_dir / "files" / "attachments" / "legacy.txt").read_text(
        encoding="utf-8"
    ) == "legacy attachment body"


def test_restore_freezes_queued_paid_tasks_with_zero_auto_resend(
    sandbox: Path, tmp_path: Path
):
    data_dir = tmp_path / "data"
    prep = _run_module(
        sandbox,
        tmp_path,
        "app.infrastructure.local_launcher",
        "prepare",
        "--data-dir",
        str(data_dir),
        "--allow-init",
    )
    assert prep.returncode == 0, prep.stderr
    instance_id = json.loads(prep.stdout.strip().splitlines()[-1])["instance_id"]

    (data_dir / "files" / "doc.txt").write_text("keep me", encoding="utf-8")
    with closing(sqlite3.connect(data_dir / "ty-notebook.db")) as conn:
        conn.execute(
            """
            INSERT INTO local_executions
                (task_id, instance_id, name, payload, state, space_id, external_pending, result)
            VALUES
                ('paid-task-1', ?, 'generate_content_podcast', '[[], {}]', 'queued', 1, 0, NULL)
            """,
            (instance_id,),
        )
        conn.commit()

    backup_dir = tmp_path / "backup"
    bak = _run_module(
        BACKEND_ROOT,
        tmp_path,
        "scripts.m5",
        "backup",
        "--source",
        str(data_dir),
        "--target",
        str(backup_dir),
        "--report",
        str(tmp_path / "bak.json"),
    )
    assert bak.returncode == 0, bak.stderr

    restored_dir = tmp_path / "restored"
    res_report = tmp_path / "res.json"
    restored = _run_module(
        BACKEND_ROOT,
        tmp_path,
        "scripts.m5",
        "restore",
        "--source",
        str(backup_dir),
        "--target",
        str(restored_dir),
        "--report",
        str(res_report),
    )
    assert restored.returncode == 0, restored.stderr
    report = json.loads(res_report.read_text(encoding="utf-8"))
    assert report["status"] == "ok"
    assert report["frozen_tasks"] == 1
    assert report["pending_reconcile_total"] == 1

    # Verify restored DB froze the paid task while original directory stays untouched.
    with closing(sqlite3.connect(restored_dir / "ty-notebook.db")) as conn:
        assert conn.execute(
            "SELECT state, external_pending FROM local_executions WHERE task_id='paid-task-1'"
        ).fetchone() == ("pending_reconcile", 1)
    with closing(sqlite3.connect(data_dir / "ty-notebook.db")) as conn:
        assert conn.execute(
            "SELECT state FROM local_executions WHERE task_id='paid-task-1'"
        ).fetchone() == ("queued",)

    # Start local_runner.run_once() against restored dir with counting fake provider: 0 calls.
    probe_code = """
import asyncio
from app.bootstrap import bootstrap
from app.infrastructure.tasks import local_runner
from app.infrastructure.tasks.namespace import resolve_task_namespace, set_active_task_namespace, verify_task_target

settings = bootstrap(required="local")
ns = resolve_task_namespace(settings)
verify_task_target(settings, ns)
set_active_task_namespace(ns)

calls = 0
orig = local_runner.execute
async def counting_execute(*a, **kw):
    global calls
    calls += 1
    return await orig(*a, **kw)
local_runner.execute = counting_execute

async def main():
    with local_runner.instance_lock():
        await local_runner.recover()
        ran = await local_runner.run_once()
        assert ran is False, f"unexpected task executed: {ran}"
        assert calls == 0, f"expected 0 auto-resends, got {calls}"

asyncio.run(main())
"""
    probe = subprocess.run(
        [sys.executable, "-s", "-B", "-c", probe_code],
        cwd=str(sandbox),
        env=_env(
            tmp_path,
            extra={
                "DATABASE_URL": f"sqlite+aiosqlite:///{(restored_dir / 'ty-notebook.db').as_posix()}",
                "TASK_FILE_ROOT": str(restored_dir / "files"),
                "WRITING_EXPORT_DIR": str(restored_dir / "files" / "exports"),
            },
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr


def test_restore_blocks_tampered_backup_and_non_empty_target(
    sandbox: Path, tmp_path: Path
):
    data_dir = tmp_path / "data"
    assert (
        _run_module(
            sandbox,
            tmp_path,
            "app.infrastructure.local_launcher",
            "prepare",
            "--data-dir",
            str(data_dir),
            "--allow-init",
        ).returncode
        == 0
    )
    (data_dir / "files" / "sample.txt").write_text("hello", encoding="utf-8")
    backup_dir = tmp_path / "backup"
    assert (
        _run_module(
            BACKEND_ROOT,
            tmp_path,
            "scripts.m5",
            "backup",
            "--source",
            str(data_dir),
            "--target",
            str(backup_dir),
            "--report",
            str(tmp_path / "bak.json"),
        ).returncode
        == 0
    )

    non_empty = tmp_path / "non_empty"
    non_empty.mkdir()
    (non_empty / "existing.txt").write_text("x", encoding="utf-8")
    res1 = _run_module(
        BACKEND_ROOT,
        tmp_path,
        "scripts.m5",
        "restore",
        "--source",
        str(backup_dir),
        "--target",
        str(non_empty),
        "--report",
        str(tmp_path / "r1.json"),
    )
    assert res1.returncode == 1

    tampered = tmp_path / "tampered"
    shutil.copytree(backup_dir, tampered)
    (tampered / "files" / "sample.txt").write_text("corrupted", encoding="utf-8")
    res2 = _run_module(
        BACKEND_ROOT,
        tmp_path,
        "scripts.m5",
        "restore",
        "--source",
        str(tampered),
        "--target",
        str(tmp_path / "restored2"),
        "--report",
        str(tmp_path / "r2.json"),
    )
    assert res2.returncode == 1
    assert (
        "篡改"
        in json.loads((tmp_path / "r2.json").read_text(encoding="utf-8"))["error"]
    )
