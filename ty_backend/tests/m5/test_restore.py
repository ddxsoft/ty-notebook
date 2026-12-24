"""T3: Local 备份、恢复、篡改与错误配对。"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from tests.baseline_v050._isolation import BACKEND_ROOT
from tests.m5.support import (
    copy_env,
    local_env,
    report_of,
    run_m5,
    source_scalar,
    sqlite_rows,
)


def _copy(source: dict, target: Path, report: Path):
    return run_m5(
        ["copy", "--target", str(target), "--report", str(report)],
        env=copy_env(source),
        sandbox=source["sandbox"],
    )


def _add_local_note(source: dict, target: Path) -> int:
    code = (
        "import asyncio, json\n"
        "import sys\n"
        "if sys.platform == 'win32':\n"
        "    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from app import db\n"
        "async def main():\n"
        "    async with db.async_session_maker() as session:\n"
        "        note = db.Document(title='仅本地可见笔记', "
        "document_type=db.DocumentType.NOTE, content='本地新增内容', "
        "content_hash='m5-local-only-note', "
        f"search_space_id={source['ids']['space_id']})\n"
        "        session.add(note)\n"
        "        await session.commit()\n"
        "        print(json.dumps({'note_id': note.id}))\n"
        "asyncio.run(main())\n"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=str(BACKEND_ROOT),
        env=local_env(target, source["sandbox"]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    return json.loads(result.stdout.strip().splitlines()[-1])["note_id"]


def _instance_id(target: Path) -> str:
    return sqlite_rows(target, "SELECT instance_id FROM local_instance")[0][0]


def test_backup_restore_roundtrip(m5_source, tmp_path):
    source = tmp_path / "source"
    copied = _copy(m5_source, source, tmp_path / "copy.json")
    assert copied.returncode == 0, copied.stderr[-4000:]
    note_id = _add_local_note(m5_source, source)
    instance = _instance_id(source)

    backup_dir = tmp_path / "backup"
    backup_report = tmp_path / "backup.json"
    backed = run_m5(
        [
            "backup",
            "--source",
            str(source),
            "--target",
            str(backup_dir),
            "--report",
            str(backup_report),
        ],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert backed.returncode == 0, backed.stderr[-4000:]
    backup = report_of(backup_report)
    assert backup["status"] == "ok"
    assert backup["instance_id"] == instance
    assert sorted(backup["databases"]) == [
        "ty-notebook.checkpoints.db",
        "ty-notebook.db",
    ]
    manifest = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"]

    restored = tmp_path / "restored"
    restore_report = tmp_path / "restore.json"
    result = run_m5(
        [
            "restore",
            "--source",
            str(backup_dir),
            "--target",
            str(restored),
            "--report",
            str(restore_report),
        ],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 0, result.stderr[-4000:]
    restored_report = report_of(restore_report)
    assert restored_report["status"] == "ok"
    assert restored_report["instance_id"] == instance
    assert restored_report["integrity"]["foreign_key_rows"] == 0
    assert _instance_id(restored) == instance
    assert sqlite_rows(
        restored, "SELECT title, content FROM documents WHERE id=?", (note_id,)
    ) == [("仅本地可见笔记", "本地新增内容")]
    assert (
        source_scalar(
            m5_source["url"],
            "SELECT count(*) FROM documents WHERE content_hash=%s",
            ("m5-local-only-note",),
        )
        == 0
    )
    assert len(sqlite_rows(restored, "SELECT id FROM new_chat_messages")) == 2
    assert (
        sqlite_rows(
            restored,
            "SELECT count(*) FROM documents_fts WHERE documents_fts MATCH '青竹与'",
        )[0][0]
        >= 1
    )

    verified = run_m5(
        [
            "verify",
            "--target",
            str(restored),
            "--report",
            str(tmp_path / "verify.json"),
        ],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert verified.returncode == 0, verified.stderr[-3000:]


def test_restore_rejects_tampered_backup(m5_source, tmp_path):
    source = tmp_path / "source"
    assert _copy(m5_source, source, tmp_path / "copy.json").returncode == 0
    backup_dir = tmp_path / "backup"
    assert (
        run_m5(
            [
                "backup",
                "--source",
                str(source),
                "--target",
                str(backup_dir),
                "--report",
                str(tmp_path / "backup.json"),
            ],
            env=copy_env(m5_source),
            sandbox=m5_source["sandbox"],
        ).returncode
        == 0
    )
    tampered = tmp_path / "tampered"
    shutil.copytree(backup_dir, tampered)
    manifest = json.loads((tampered / "manifest.json").read_text(encoding="utf-8"))
    victim = tampered / "files" / manifest["files"][0]["path"]
    victim.write_bytes(victim.read_bytes() + b"tampered")
    result = run_m5(
        [
            "restore",
            "--source",
            str(tampered),
            "--target",
            str(tmp_path / "restored"),
            "--report",
            str(tmp_path / "restore.json"),
        ],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 1
    assert "篡改" in report_of(tmp_path / "restore.json")["error"]


def test_verify_rejects_wrong_checkpoint(m5_source, tmp_path):
    source = tmp_path / "source"
    assert _copy(m5_source, source, tmp_path / "copy.json").returncode == 0
    checkpoint = source / "ty-notebook.checkpoints.db"
    checkpoint.unlink()
    connection = sqlite3.connect(checkpoint)
    try:
        connection.execute(
            "CREATE TABLE local_instance (instance_id VARCHAR(36) NOT NULL)"
        )
        connection.execute(
            "INSERT INTO local_instance VALUES ('00000000-0000-0000-0000-000000000000')"
        )
        connection.commit()
    finally:
        connection.close()
    result = run_m5(
        ["verify", "--target", str(source), "--report", str(tmp_path / "verify.json")],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 1
    assert "实例 ID" in report_of(tmp_path / "verify.json")["error"]


def test_restore_rejects_non_empty_target(m5_source, tmp_path):
    source = tmp_path / "source"
    assert _copy(m5_source, source, tmp_path / "copy.json").returncode == 0
    backup_dir = tmp_path / "backup"
    assert (
        run_m5(
            [
                "backup",
                "--source",
                str(source),
                "--target",
                str(backup_dir),
                "--report",
                str(tmp_path / "backup.json"),
            ],
            env=copy_env(m5_source),
            sandbox=m5_source["sandbox"],
        ).returncode
        == 0
    )
    target = tmp_path / "restored"
    target.mkdir()
    (target / "keep.txt").write_text("x", encoding="utf-8")
    result = run_m5(
        [
            "restore",
            "--source",
            str(backup_dir),
            "--target",
            str(target),
            "--report",
            str(tmp_path / "restore.json"),
        ],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 1
    assert "目标非空" in report_of(tmp_path / "restore.json")["error"]
