"""M1/T6：Local 冻结点、实例绑定与 init/check/upgrade 命令。

复用 ``sandbox`` 夹具与 M0 的隔离环境工具；每项只写入最小必要数据。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env

PROBE = Path(__file__).with_name("_local_probe.py")


def _env(tmp_path: Path, *, auth: str = "JWT", extra: dict[str, str] | None = None):
    database = tmp_path / "data" / "ty-notebook.db"
    values = {
        "APP_PROFILE": "local",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
        "AUTH_TYPE": auth,
        "SECRET_KEY": "m1-local-secret",
        "EMBEDDING_MODEL": "synthetic://m1-local",
        "DEV_AUTO_USER": "FALSE",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    values.update(extra or {})
    return build_isolated_env(tmp_path / "envroot", extra=values)


def _migrate(sandbox: Path, tmp_path: Path, *args: str, auth: str = "JWT"):
    return subprocess.run(
        [
            sys.executable,
            "-s",
            "-B",
            "-m",
            "app.infrastructure.database.migrate",
            *args,
        ],
        cwd=str(sandbox),
        env=_env(tmp_path, auth=auth),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )


def _probe(
    sandbox: Path,
    tmp_path: Path,
    mode: str,
    *,
    value: str | None = None,
    auth: str = "JWT",
) -> dict:
    database = tmp_path / "data" / "ty-notebook.db"
    checkpoint = tmp_path / "data" / "ty-notebook.checkpoints.db"
    result_path = tmp_path / f"probe_{mode}.json"
    command = [
        sys.executable,
        "-s",
        "-B",
        str(PROBE),
        "--mode",
        mode,
        "--database",
        str(database),
        "--checkpoint",
        str(checkpoint),
        "--result",
        str(result_path),
    ]
    if value is not None:
        command.extend(["--value", value])
    result = subprocess.run(
        command,
        cwd=str(sandbox),
        env=_env(tmp_path, auth=auth),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, (mode, result.stderr[-2500:])
    return json.loads(result_path.read_text(encoding="utf-8"))


def test_init_creates_paired_files_and_binding(sandbox: Path, tmp_path: Path) -> None:
    result = _migrate(sandbox, tmp_path, "init")

    assert result.returncode == 0, result.stderr[-2500:]
    data = _probe(sandbox, tmp_path, "inspect")
    assert data["version"] == "0005_local_owner"
    assert data["journal_mode"].lower() == "wal"
    assert data["instance_bound"] is True
    assert "local_instance" in data["tables"]
    assert "local_alembic_version" in data["tables"]
    assert "local_import_jobs" in data["tables"]
    assert (
        len(data["tables"]) == 38
    )  # local_executions + 26 业务 + 3 管理 + 2 绑定/版本 + 6 FTS5
    assert "local_instance" in data["checkpoint_tables"]


def test_repeated_init_check_and_reopen_keep_identity(
    sandbox: Path, tmp_path: Path
) -> None:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    first = _probe(sandbox, tmp_path, "inspect")
    assert _probe(sandbox, tmp_path, "seed")["space_id"] == 1

    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    assert _migrate(sandbox, tmp_path, "check").returncode == 0

    second = _probe(sandbox, tmp_path, "inspect")
    assert second["business_instance"] == first["business_instance"]
    assert second["checkpoint_instance"] == first["checkpoint_instance"]
    assert _probe(sandbox, tmp_path, "count")["spaces"] == 1


def test_missing_checkpoint_blocks_init_and_check(
    sandbox: Path, tmp_path: Path
) -> None:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    checkpoint = tmp_path / "data" / "ty-notebook.checkpoints.db"
    checkpoint.unlink()

    init_result = _migrate(sandbox, tmp_path, "init")
    assert init_result.returncode != 0
    assert "配套文件" in init_result.stderr
    assert (tmp_path / "data" / "ty-notebook.db").exists()

    check_result = _migrate(sandbox, tmp_path, "check")
    assert check_result.returncode != 0
    assert "检查点" in check_result.stderr


def test_binding_mismatch_is_refused(sandbox: Path, tmp_path: Path) -> None:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    _probe(sandbox, tmp_path, "corrupt-binding")

    assert _migrate(sandbox, tmp_path, "upgrade").returncode != 0
    check_result = _migrate(sandbox, tmp_path, "check")
    assert check_result.returncode != 0
    assert "实例 ID 不一致" in check_result.stderr

    init_result = _migrate(sandbox, tmp_path, "init")
    assert init_result.returncode != 0


def test_unversioned_database_is_refused_without_stamp(
    sandbox: Path, tmp_path: Path
) -> None:
    _probe(sandbox, tmp_path, "unknown-schema")
    _probe(sandbox, tmp_path, "empty-checkpoint")

    init_result = _migrate(sandbox, tmp_path, "init")
    assert init_result.returncode != 0
    assert "未版本化" in init_result.stderr or "非空" in init_result.stderr
    data = _probe(sandbox, tmp_path, "inspect")
    assert "local_alembic_version" not in data["tables"]


def test_newer_revision_is_refused(sandbox: Path, tmp_path: Path) -> None:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    _probe(sandbox, tmp_path, "set-version", value="9999_future")

    check_result = _migrate(sandbox, tmp_path, "check")
    assert check_result.returncode != 0
    assert "不一致" in check_result.stderr or "不可识别" in check_result.stderr

    assert _migrate(sandbox, tmp_path, "init").returncode != 0


def test_corrupt_database_is_refused(sandbox: Path, tmp_path: Path) -> None:
    _probe(sandbox, tmp_path, "corrupt-file")

    result = _migrate(sandbox, tmp_path, "check")
    assert result.returncode != 0


def test_google_profile_requires_oauth_structure(sandbox: Path, tmp_path: Path) -> None:
    assert _migrate(sandbox, tmp_path, "init", auth="JWT").returncode == 0

    result = _migrate(sandbox, tmp_path, "check", auth="GOOGLE")
    assert result.returncode != 0
    assert "oauth_account" in result.stderr


def test_upgrade_requires_backup_and_is_noop_at_head(
    sandbox: Path, tmp_path: Path
) -> None:
    assert _migrate(sandbox, tmp_path, "init").returncode == 0

    without_backup = _migrate(sandbox, tmp_path, "upgrade")
    assert without_backup.returncode == 0

    with_backup = _migrate(
        sandbox, tmp_path, "upgrade", "--backup-dir", str(tmp_path / "backup")
    )
    assert with_backup.returncode == 0
    assert (tmp_path / "data" / "ty-notebook.db").exists()


@pytest.mark.parametrize(
    "path",
    ["scripts/docker/entrypoint.sh", "app/app.py", "app/celery_app.py"],
)
def test_startup_performs_check_before_serving(sandbox: Path, path: str) -> None:
    root = sandbox if (sandbox / path).exists() else BACKEND_ROOT
    source = (root / path).read_text(encoding="utf-8")

    if path.endswith("entrypoint.sh"):
        assert "migrate init" in source
        assert source.index("migrate init") < source.index("main.py")
    elif path.endswith("app.py"):
        assert "verify_local_startup" in source
    else:
        assert "celeryd_init" in source
        assert "verify_local_startup_sync" in source


def test_relative_database_url_is_resolved_against_backend_root(
    sandbox: Path, tmp_path: Path
) -> None:
    env = _env(tmp_path)
    env["DATABASE_URL"] = "sqlite+aiosqlite:///./data/ty-notebook.db"
    result = subprocess.run(
        [
            sys.executable,
            "-E",
            "-s",
            "-B",
            "-m",
            "app.infrastructure.database.migrate",
            "init",
        ],
        cwd=str(sandbox),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2500:]
    assert (sandbox / "data" / "ty-notebook.db").exists()
    assert not (tmp_path / "data" / "ty-notebook.db").exists()


@pytest.mark.parametrize("signal", ["celeryd_init", "beat_init"])
def test_celery_refuses_missing_database(sandbox, tmp_path, signal):
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            f"import app.celery_app; from celery.signals import {signal}; {signal}.send(sender='test')",
        ],
        env=_env(tmp_path),
        cwd=sandbox,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 2, result.stderr
    assert not (tmp_path / "data" / "ty-notebook.db").exists()


@pytest.mark.parametrize("baseline", ["0001_local", "0003_search"])
def test_upgrade_from_frozen_baseline(sandbox, tmp_path, baseline):
    import sqlite3
    from contextlib import closing

    revisions = [
        sandbox / "alembic_sqlite" / "versions" / name
        for name in (
            "0002_oauth.py",
            "0003_search.py",
            "0004_executions.py",
            "0005_local_owner.py",
        )
        if name > baseline + ".py"
    ]
    saved = [revision.rename(tmp_path / revision.name) for revision in revisions]
    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    for backup, revision in zip(saved, revisions, strict=True):
        backup.rename(revision)
    db = tmp_path / "data" / "ty-notebook.db"
    checkpoint = db.with_name("ty-notebook.checkpoints.db")
    with closing(sqlite3.connect(checkpoint)) as conn:
        conn.execute("CREATE TABLE sentinel(id INTEGER)")
        conn.execute("INSERT INTO sentinel VALUES (42)")
        conn.commit()
    assert _migrate(sandbox, tmp_path, "upgrade").returncode != 0
    backup = tmp_path / "backup"
    result = _migrate(
        sandbox, tmp_path, "upgrade", "--backup-dir", str(backup), auth="GOOGLE"
    )
    assert result.returncode == 0, result.stderr
    assert _migrate(sandbox, tmp_path, "check", auth="GOOGLE").returncode == 0
    for file in (db, checkpoint):
        with (
            closing(sqlite3.connect(backup / file.name)) as saved_db,
            closing(sqlite3.connect(file)) as live,
        ):
            assert saved_db.execute("pragma integrity_check").fetchone() == ("ok",)
            q = "select instance_id from local_instance"
            assert saved_db.execute(q).fetchone() == live.execute(q).fetchone()
            if file == db:
                assert saved_db.execute(
                    "select version_num from local_alembic_version"
                ).fetchone() == (baseline,)
            else:
                assert live.execute("select id from sentinel").fetchone() == (42,)


def test_check_rejects_missing_expression_index(sandbox, tmp_path):
    import sqlite3
    from contextlib import closing

    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    with closing(sqlite3.connect(tmp_path / "data" / "ty-notebook.db")) as db:
        db.execute("DROP INDEX uq_reader_glossary_term")
    assert _migrate(sandbox, tmp_path, "check").returncode != 0


def test_google_transition_at_head_requires_backup(sandbox, tmp_path):
    import sqlite3
    from contextlib import closing

    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    assert _migrate(sandbox, tmp_path, "upgrade", auth="GOOGLE").returncode != 0
    backup = tmp_path / "before-google"
    result = _migrate(
        sandbox, tmp_path, "upgrade", "--backup-dir", str(backup), auth="GOOGLE"
    )
    assert result.returncode == 0, result.stderr
    assert _migrate(sandbox, tmp_path, "check", auth="GOOGLE").returncode == 0
    with closing(sqlite3.connect(backup / "ty-notebook.db")) as old:
        assert not old.execute(
            "SELECT 1 FROM sqlite_master WHERE name='oauth_account'"
        ).fetchone()
    reverse = _migrate(
        sandbox, tmp_path, "upgrade", "--backup-dir", str(tmp_path / "reverse")
    )
    assert reverse.returncode != 0
    assert _migrate(sandbox, tmp_path, "check", auth="GOOGLE").returncode == 0


def test_concurrent_maintenance_refused_before_init(sandbox, tmp_path):
    import sqlite3
    from contextlib import closing

    data = tmp_path / "data"
    data.mkdir()
    with closing(sqlite3.connect(data / "ty-notebook.checkpoints.db.lock")) as lock:
        lock.execute("BEGIN IMMEDIATE")
        result = _migrate(sandbox, tmp_path, "init")
        assert result.returncode != 0 and "维护" in result.stderr
        assert not (data / "ty-notebook.db").exists()
    assert _migrate(sandbox, tmp_path, "init").returncode == 0


def test_upgrade_checks_live_checkpoint_foreign_keys(sandbox, tmp_path):
    import sqlite3
    from contextlib import closing

    assert _migrate(sandbox, tmp_path, "init").returncode == 0
    with closing(
        sqlite3.connect(tmp_path / "data" / "ty-notebook.checkpoints.db")
    ) as db:
        db.executescript("""
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE child(id INTEGER REFERENCES parent(id));
            INSERT INTO child VALUES (42);
        """)
    result = _migrate(sandbox, tmp_path, "upgrade")
    assert result.returncode != 0 and "外键" in result.stderr


def test_google_table_loss_is_not_a_branch_switch(sandbox, tmp_path):
    import sqlite3
    from contextlib import closing

    assert _migrate(sandbox, tmp_path, "init", auth="GOOGLE").returncode == 0
    with closing(sqlite3.connect(tmp_path / "data" / "ty-notebook.db")) as db:
        db.execute("DROP TABLE oauth_account")
    result = _migrate(
        sandbox,
        tmp_path,
        "upgrade",
        "--backup-dir",
        str(tmp_path / "backup"),
        auth="GOOGLE",
    )
    assert result.returncode != 0 and "oauth_account" in result.stderr
    assert not (tmp_path / "backup").exists()
