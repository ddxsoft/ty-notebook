"""T1/T2: 只读预检、离线复制与逐表核验。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.baseline_v050._isolation import BACKEND_ROOT
from tests.m5.support import (
    copy_env,
    database_path,
    local_env,
    report_of,
    run_m5,
    source_exec,
    source_fingerprint,
    source_scalar,
    sqlite_rows,
)

STAGING_GLOB = ".*-m5-staging-*"


def _dry_run(source: dict, tmp_path: Path, *, inject_env: dict[str, str] | None = None):
    target = tmp_path / "target"
    report = tmp_path / "report.json"
    env = copy_env(source)
    if inject_env:
        env.update(inject_env)
    result = run_m5(
        [
            "copy",
            "--dry-run",
            "--target",
            str(target),
            "--report",
            str(report),
        ],
        env=env,
        sandbox=source["sandbox"],
    )
    return result, report_of(report) if report.exists() else None, target


def test_preflight_is_read_only(m5_source, tmp_path):
    before = source_fingerprint(m5_source["url"])
    result, report, target = _dry_run(m5_source, tmp_path)
    assert result.returncode == 0, result.stderr[-3000:]
    assert report["status"] == "ready"
    assert report["blocked"] is False
    assert not target.exists()
    assert source_fingerprint(m5_source["url"]) == before


def test_preflight_blocks_non_empty_target_and_overlap(m5_source, tmp_path):
    target = tmp_path / "non-empty"
    target.mkdir()
    (target / "keep.txt").write_text("x", encoding="utf-8")
    report = tmp_path / "report.json"
    result = run_m5(
        ["copy", "--dry-run", "--target", str(target), "--report", str(report)],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 1
    assert "target_empty" in report_of(report)["blockers"]

    nested = m5_source["files"] / "nested-target"
    report2 = tmp_path / "report2.json"
    result2 = run_m5(
        ["copy", "--dry-run", "--target", str(nested), "--report", str(report2)],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert result2.returncode == 1
    assert "target_not_source" in report_of(report2)["blockers"]
    assert not nested.exists()


def test_preflight_blocks_unknown_table(m5_source, tmp_path):
    source_exec(m5_source["url"], "CREATE TABLE m5_unknown_table (id integer)")
    try:
        result, report, _ = _dry_run(m5_source, tmp_path)
        assert result.returncode == 1
        assert "source_tables" in report["blockers"]
    finally:
        source_exec(m5_source["url"], "DROP TABLE IF EXISTS m5_unknown_table")


def test_preflight_blocks_unfinished_job(m5_source, tmp_path):
    ids = m5_source["ids"]
    job_id = source_scalar(
        m5_source["url"],
        "INSERT INTO book_jobs (search_space_id, book_id, job_type, status, "
        "params, progress_current, progress_total, updated_at, created_at) "
        "VALUES (%s, %s, 'export', 'queued', '{}'::jsonb, 0, 0, now(), now()) "
        "RETURNING id",
        (ids["space_id"], ids["book_id"]),
    )
    try:
        result, report, _ = _dry_run(m5_source, tmp_path)
        assert result.returncode == 1
        assert "unfinished_jobs" in report["blockers"]
    finally:
        source_exec(m5_source["url"], "DELETE FROM book_jobs WHERE id=%s", (job_id,))


def test_preflight_blocks_missing_persistent_file(m5_source, tmp_path):
    podcast = Path(m5_source["ids"]["podcast_file"])
    backup = podcast.with_suffix(".bak")
    podcast.rename(backup)
    try:
        result, report, _ = _dry_run(m5_source, tmp_path)
        assert result.returncode == 1
        assert "files_persistent" in report["blockers"]
    finally:
        backup.rename(podcast)


def test_preflight_blocks_version_mismatch(m5_source, tmp_path):
    original = source_scalar(
        m5_source["url"], "SELECT version_num FROM alembic_version"
    )
    source_exec(
        m5_source["url"],
        "UPDATE alembic_version SET version_num='m5_unknown_revision'",
    )
    try:
        result, report, _ = _dry_run(m5_source, tmp_path)
        assert result.returncode == 1
        assert "source_version" in report["blockers"]
    finally:
        source_exec(
            m5_source["url"],
            "UPDATE alembic_version SET version_num=%s",
            (original,),
        )


def test_preflight_blocks_memory_without_exporter(m5_source, tmp_path):
    result, report, _ = _dry_run(
        m5_source, tmp_path, inject_env={"M5_SOURCE_MEMORY": "1"}
    )
    assert result.returncode == 1
    assert "memory_exportable" in report["blockers"]


def test_preflight_warns_missing_transient_file(m5_source, tmp_path):
    result, report, _ = _dry_run(m5_source, tmp_path)
    assert result.returncode == 0
    ids = [warning["id"] for warning in report["warnings"]]
    assert "file_transient_missing" in ids
    transient = [
        warning
        for warning in report["warnings"]
        if warning["id"] == "file_transient_missing"
    ]
    assert transient[0]["table"] == "reader_items"


def test_preflight_uses_default_export_dir(m5_source, tmp_path):
    env = copy_env(m5_source)
    env.pop("M5_SOURCE_EXPORT_DIR", None)
    target = tmp_path / "target"
    report = tmp_path / "report.json"
    result = run_m5(
        ["copy", "--dry-run", "--target", str(target), "--report", str(report)],
        env=env,
        sandbox=m5_source["sandbox"],
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert report_of(report)["status"] == "ready"


def _copy(source: dict, target: Path, report: Path, *, inject: str | None = None):
    return run_m5(
        ["copy", "--target", str(target), "--report", str(report)],
        env=copy_env(source),
        sandbox=source["sandbox"],
        inject=inject,
    )


def test_copy_and_verify(m5_source, tmp_path):
    target = tmp_path / "local"
    report_path = tmp_path / "copy.json"
    result = _copy(m5_source, target, report_path)
    assert result.returncode == 0, result.stderr[-4000:]
    report = report_of(report_path)
    assert report["status"] == "verified"
    assert report["verified"]["instance_pair"] is True

    verify_report = tmp_path / "verify.json"
    verified = run_m5(
        ["verify", "--target", str(target), "--report", str(verify_report)],
        env=copy_env(m5_source),
        sandbox=m5_source["sandbox"],
    )
    assert verified.returncode == 0, verified.stderr[-3000:]
    assert report_of(verify_report)["status"] == "verified"

    for table, count in report["source"]["counts"].items():
        actual = sqlite_rows(target, f'SELECT count(*) FROM "{table}"')[0][0]
        assert actual == count, table

    ids = m5_source["ids"]
    tri_state = {
        row[0]: row[1]
        for row in sqlite_rows(
            target, "SELECT id, zenkb_collection_ids FROM searchspaces"
        )
    }
    assert tri_state[ids["space_id"]] is None
    assert json.loads(tri_state[ids["other_space_id"]]) == ["kb-m5-beta"]
    assert json.loads(tri_state[ids["disabled_space_id"]]) == []

    assert sqlite_rows(
        target,
        "SELECT embedding, content FROM documents WHERE id=?",
        (ids["document_id"],),
    ) == [(None, ids["document_content"])]

    translation = sqlite_rows(
        target,
        "SELECT translated_text, is_user_edited FROM block_translations LIMIT 1",
    )
    assert translation == [("人工改写译文", 1)]

    parent = sqlite_rows(
        target,
        "SELECT id, parent_id FROM book_chapters WHERE chapter_key='m5-parent'",
    )
    child = sqlite_rows(
        target,
        "SELECT id, parent_id FROM book_chapters WHERE chapter_key='m5-child'",
    )
    assert parent == [(ids["parent_chapter_id"], None)]
    assert child == [(ids["child_chapter_id"], ids["parent_chapter_id"])]

    podcast_path = Path(
        sqlite_rows(
            target,
            "SELECT file_location FROM podcasts WHERE id=?",
            (ids["podcast_id"],),
        )[0][0]
    )
    assert podcast_path.is_file()
    assert target.resolve() in podcast_path.parents
    assert podcast_path.name == "m5-sample.mp3"

    artifact = sqlite_rows(
        target, "SELECT artifact_path FROM book_jobs WHERE job_type='export'"
    )[0][0]
    artifact_file = target / "files" / "exports" / artifact
    assert artifact_file.is_file()
    assert artifact == ids["artifact_path"]

    matched = sqlite_rows(
        target,
        "SELECT count(*) FROM documents_fts WHERE documents_fts MATCH '青竹与'",
    )[0][0]
    assert matched >= 1

    code = (
        "import asyncio, json\n"
        "import sys\n"
        "if sys.platform == 'win32':\n"
        "    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from fastapi import HTTPException\n"
        "from sqlalchemy import func, select\n"
        "from app import db\n"
        "from app.db import Permission\n"
        "from app.utils.rbac import check_permission\n"
        "async def main():\n"
        "    async with db.async_session_maker() as session:\n"
        "        before = await session.scalar(select(func.max(db.Document.id)))\n"
        "        doc = db.Document(title='迁移后新增', document_type=db.DocumentType.NOTE, "
        "content='新增正文', content_hash='m5-after-copy-hash', "
        f"search_space_id={ids['space_id']})\n"
        "        session.add(doc)\n"
        "        await session.commit()\n"
        "        new_id = doc.id\n"
        "    async with db.async_session_maker() as session:\n"
        "        outsider = await session.scalar(select(db.User).where("
        "db.User.email == 'm4-outsider@example.com'))\n"
        "        try:\n"
        "            await check_permission(session, outsider, "
        f"{ids['space_id']}, Permission.DOCUMENTS_READ.value, 'cross-user')\n"
        "            status = 200\n"
        "        except HTTPException as exc:\n"
        "            status = exc.status_code\n"
        "    print(json.dumps({'before': before, 'new_id': new_id, 'cross': status}))\n"
        "asyncio.run(main())\n"
    )
    check = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=str(BACKEND_ROOT),
        env=local_env(target, m5_source["sandbox"]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    assert check.returncode == 0, (check.stdout + check.stderr)[-4000:]
    outcome = json.loads(check.stdout.strip().splitlines()[-1])
    assert outcome["new_id"] == outcome["before"] + 1
    assert outcome["cross"] == 403

    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"]
    for entry in manifest["files"]:
        assert (target / "files" / entry["path"]).is_file()


def test_interrupted_copy_keeps_target_unusable(m5_source, tmp_path):
    target = tmp_path / "interrupted"
    report_path = tmp_path / "interrupted.json"
    result = _copy(m5_source, target, report_path, inject="after_rows")
    assert result.returncode == 1
    assert not target.exists()
    staging = list(tmp_path.glob(STAGING_GLOB))
    assert staging and (staging[0] / ".m5-staging").is_file()

    retry = _copy(m5_source, target, report_path)
    assert retry.returncode == 0, retry.stderr[-3000:]
    assert database_path(target).is_file()

    overwrite = _copy(m5_source, target, report_path)
    assert overwrite.returncode == 1
    assert "target_empty" in report_of(report_path)["blockers"]
    assert not (target / ".m5-staging").exists()
