"""T2: every process resolves and verifies the same isolated task namespace."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing
from urllib.parse import urlsplit

import pytest

from tests.m1.test_local import _env, _migrate


def _install_local_binding(settings, *, instance_id: str | None = None) -> str:
    instance_id = instance_id or str(uuid.uuid4())
    assert settings.database_path is not None
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.database_path)) as connection:
        connection.execute(
            "CREATE TABLE local_instance (instance_id VARCHAR(36) NOT NULL)"
        )
        connection.execute(
            "INSERT INTO local_instance(instance_id) VALUES (?)", (instance_id,)
        )
        connection.commit()
    return instance_id


def _clear_task_environment(monkeypatch) -> None:
    for key in list(os.environ):
        if key.startswith("TASK_") or key in {
            "CELERY_BROKER_URL",
            "CELERY_RESULT_BACKEND",
            "APP_PROFILE",
            "DATABASE_URL",
        }:
            monkeypatch.delenv(key, raising=False)


def _explicit_local_namespace(tmp_path, monkeypatch):
    from app.infrastructure.database.settings import resolve_profile
    from app.infrastructure.tasks.namespace import resolve_task_namespace

    _clear_task_environment(monkeypatch)
    database = tmp_path / "data" / "local.db"
    values = {
        "APP_PROFILE": "local",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
    }
    settings = resolve_profile(values, root=tmp_path, file_values={})
    instance_id = _install_local_binding(settings)
    file_root = tmp_path / "instance-a"
    file_root.mkdir()
    monkeypatch.setenv("TASK_INSTANCE_ID", instance_id)
    monkeypatch.setenv("TASK_FILE_ROOT", str(file_root))
    monkeypatch.setenv(
        "CELERY_BROKER_URL",
        "redis://:local-broker-secret@127.0.0.1:6391/0",
    )
    monkeypatch.setenv(
        "CELERY_RESULT_BACKEND",
        "redis://:local-result-secret@127.0.0.1:6391/1",
    )
    return settings, resolve_task_namespace(settings), instance_id, file_root


def _server_namespace(tmp_path, monkeypatch, *, instance_id="server-b"):
    from app.infrastructure.database.settings import resolve_profile
    from app.infrastructure.tasks.namespace import resolve_task_namespace

    _clear_task_environment(monkeypatch)
    values = {
        "APP_PROFILE": "server",
        "DATABASE_URL": "postgresql+asyncpg://user:db-secret@db.example:5432/taiyi",
    }
    settings = resolve_profile(values, root=tmp_path, file_values={})
    file_root = tmp_path / "instance-b"
    file_root.mkdir(exist_ok=True)
    monkeypatch.setenv("TASK_INSTANCE_ID", instance_id)
    monkeypatch.setenv("TASK_FILE_ROOT", str(file_root))
    monkeypatch.setenv(
        "CELERY_BROKER_URL",
        "redis://:server-broker-secret@127.0.0.1:6392/0",
    )
    monkeypatch.setenv(
        "CELERY_RESULT_BACKEND",
        "redis://:server-result-secret@127.0.0.1:6392/1",
    )
    return settings, resolve_task_namespace(settings), instance_id, file_root


def test_namespace_mismatch_stops_before_consume(sandbox, tmp_path):
    migrated = _migrate(sandbox, tmp_path, "init")
    assert migrated.returncode == 0, migrated.stderr[-2500:]
    with closing(sqlite3.connect(tmp_path / "data" / "ty-notebook.db")) as db:
        instance_id = db.execute("SELECT instance_id FROM local_instance").fetchone()[0]
    file_root = tmp_path / "instance-a"
    file_root.mkdir()
    other_database = tmp_path / "data" / "other.db"
    env = _env(
        tmp_path,
        extra={
            "TASK_INSTANCE_ID": instance_id,
            "TASK_FILE_ROOT": str(file_root),
            "CELERY_BROKER_URL": "redis://127.0.0.1:6391/0",
            "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6391/1",
            "OTHER_DATABASE_URL": (
                f"sqlite+aiosqlite:///{other_database.as_posix()}"
            ),
            "SWAP": "none",
        },
    )
    code = """
import dataclasses
import os
from pathlib import Path
from app.bootstrap import bootstrap
from app.infrastructure.database.settings import resolve_profile
from app.infrastructure.tasks.namespace import (
    TaskNamespaceError, resolve_task_namespace, verify_task_target,
)

settings = bootstrap()
namespace = resolve_task_namespace(settings)
swap = os.environ["SWAP"]
candidate = namespace
target = settings
if swap == "database":
    values = dict(os.environ)
    values["DATABASE_URL"] = os.environ["OTHER_DATABASE_URL"]
    target = resolve_profile(values, root=Path.cwd(), file_values={})
elif swap == "queue":
    candidate = dataclasses.replace(namespace, queue="ty.other-instance")
elif swap == "file_root":
    candidate = dataclasses.replace(
        namespace, file_root=Path(os.environ["TASK_FILE_ROOT"]).parent / "other-root"
    )
try:
    verify_task_target(target, candidate)
except TaskNamespaceError:
    raise SystemExit(3)
print("CONSUMED=1")
"""

    def run(swap: str):
        return subprocess.run(
            [sys.executable, "-s", "-B", "-c", code],
            cwd=str(sandbox),
            env=env | {"SWAP": swap},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )

    control = run("none")
    assert control.returncode == 0, control.stderr[-2500:]
    assert "CONSUMED=1" in control.stdout
    for swap in ("database", "queue", "file_root"):
        result = run(swap)
        assert result.returncode != 0, (swap, result.stdout, result.stderr)
        assert "CONSUMED=1" not in result.stdout


def test_namespace_isolates_targets_fingerprints_and_secrets(tmp_path, monkeypatch):
    local_settings, local, local_id, local_root = _explicit_local_namespace(
        tmp_path, monkeypatch
    )
    from app.infrastructure.tasks.namespace import resolve_task_namespace

    again = resolve_task_namespace(local_settings)
    assert again == local
    assert again.fingerprint == local.fingerprint
    _, server, server_id, server_root = _server_namespace(tmp_path, monkeypatch)
    assert local.profile == local_settings.profile == "local"
    assert server.profile == "server"
    assert local.instance_id == local_id
    assert server.instance_id == server_id
    assert local.queue == f"ty.{local_id}"
    assert server.queue == f"ty.{server_id}"
    assert local.queue != server.queue
    assert local.worker_node != server.worker_node
    assert local_id in local.worker_node and server_id in server.worker_node
    assert local.file_root == local_root.resolve()
    assert server.file_root == server_root.resolve()
    assert local.beat_schedule_file.is_relative_to(local_root.resolve())
    assert server.beat_schedule_file.is_relative_to(server_root.resolve())
    assert local.beat_schedule_file != server.beat_schedule_file
    assert local.beat_lock_file != server.beat_lock_file
    assert urlsplit(local.broker_url).path == "/0"
    assert urlsplit(local.result_backend).path == "/1"
    assert urlsplit(server.broker_url).path == "/0"
    assert urlsplit(server.result_backend).path == "/1"
    assert local.broker_url != server.broker_url
    assert local.result_backend != server.result_backend
    assert len(local.fingerprint) >= 16
    assert local.fingerprint != server.fingerprint
    rendered = repr(local) + repr(server) + str(local.describe()) + str(server.describe())
    for secret in (
        "local-broker-secret",
        "local-result-secret",
        "server-broker-secret",
        "server-result-secret",
        "db-secret",
        "redis://",
    ):
        assert secret not in rendered

def test_explicit_namespace_requires_complete_and_matching_local_binding(
    tmp_path, monkeypatch
):
    from app.infrastructure.database.settings import resolve_profile
    from app.infrastructure.tasks.namespace import (
        TaskNamespaceError,
        resolve_task_namespace,
    )

    settings, namespace, _, _ = _explicit_local_namespace(tmp_path, monkeypatch)
    monkeypatch.setenv("TASK_NAMESPACE_FINGERPRINT", namespace.fingerprint)
    assert resolve_task_namespace(settings).fingerprint == namespace.fingerprint
    monkeypatch.setenv("TASK_NAMESPACE_FINGERPRINT", "not-the-fingerprint")
    with pytest.raises(TaskNamespaceError, match="fingerprint"):
        resolve_task_namespace(settings)
    monkeypatch.delenv("TASK_NAMESPACE_FINGERPRINT")
    with monkeypatch.context() as context:
        context.delenv("TASK_FILE_ROOT")
        with pytest.raises(TaskNamespaceError, match="TASK_FILE_ROOT"):
            resolve_task_namespace(settings)
    with monkeypatch.context() as context:
        context.delenv("CELERY_BROKER_URL")
        context.delenv("CELERY_RESULT_BACKEND")
        assert resolve_task_namespace(settings).instance_id == namespace.instance_id
    for missing in ("TASK_FILE_ROOT", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"):
        with monkeypatch.context() as context:
            server, _, _, _ = _server_namespace(tmp_path, context)
            context.delenv(missing)
            with pytest.raises(TaskNamespaceError, match=missing):
                resolve_task_namespace(server)
    monkeypatch.setenv("TASK_INSTANCE_ID", str(uuid.uuid4()))
    with pytest.raises(TaskNamespaceError, match="TASK_INSTANCE_ID"):
        resolve_task_namespace(settings)

    foreign = resolve_profile(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": (
                f"sqlite+aiosqlite:///{(tmp_path / 'foreign.db').as_posix()}"
            ),
        },
        root=tmp_path,
        file_values={},
    )
    with pytest.raises(TaskNamespaceError):
        resolve_task_namespace(foreign)


def test_local_overflow_and_duplicate_beat_are_rejected(tmp_path, monkeypatch):
    from app import celery_app as celery_module
    from app.infrastructure.tasks.namespace import (
        TaskNamespaceError,
        acquire_beat_lock,
        configure_task_runtime,
    )

    _, local, _, _ = _explicit_local_namespace(tmp_path, monkeypatch)
    _, server, _, _ = _server_namespace(tmp_path, monkeypatch)
    conf = celery_module.celery_app.conf
    saved = (
        conf.get("broker_url"),
        conf.get("result_backend"),
        conf.get("task_default_queue"),
        conf.get("worker_concurrency"),
        conf.get("worker_pool"),
        conf.get("beat_schedule_filename"),
    )
    try:
        conf.worker_concurrency = 8
        conf.worker_pool = "prefork"
        configure_task_runtime(local)
        assert conf.worker_concurrency == 1
        if sys.platform.startswith("win"):
            assert conf.worker_pool == "solo"
        assert conf.get("broker_url") == local.broker_url
        assert conf.get("result_backend") == local.result_backend
        assert conf.get("task_default_queue") == local.queue
        assert conf.get("beat_schedule_filename") == str(local.beat_schedule_file)

        conf.worker_concurrency = 8
        conf.worker_pool = "prefork"
        configure_task_runtime(server)
        assert conf.worker_concurrency == 8
        if not sys.platform.startswith("win"):
            assert conf.worker_pool == "prefork"
        assert conf.get("task_default_queue") == server.queue
    finally:
        conf.update(
            dict(
                zip(
                    (
                        "broker_url",
                        "result_backend",
                        "task_default_queue",
                        "worker_concurrency",
                        "worker_pool",
                        "beat_schedule_filename",
                    ),
                    saved,
                    strict=True,
                )
            )
        )

    first = acquire_beat_lock(local)
    foreign = None
    try:
        with pytest.raises(TaskNamespaceError, match="Beat"):
            acquire_beat_lock(local)
        foreign = acquire_beat_lock(server)
    finally:
        first.release()
        if foreign is not None:
            foreign.release()
    reacquired = acquire_beat_lock(local)
    reacquired.release()


def test_legacy_single_pg_url_resolves_deterministically(tmp_path, monkeypatch):
    from app.infrastructure.database.settings import resolve_profile
    from app.infrastructure.tasks.namespace import resolve_task_namespace

    _clear_task_environment(monkeypatch)
    values = {
        "DATABASE_URL": "postgresql+asyncpg://old:credential@old-db:5432/legacy"
    }
    settings = resolve_profile(values, root=tmp_path, file_values={})
    assert settings.is_server
    first = resolve_task_namespace(settings)
    second = resolve_task_namespace(settings)
    assert first == second
    assert first.profile == "server"
    assert first.instance_id.startswith("server-legacy-")
    assert first.queue == f"ty.{first.instance_id}"
    assert first.legacy_headers_allowed is True
    assert "credential" not in repr(first)


def test_local_strict_mode_rejects_unbound_or_unmigrated_database(
    tmp_path, monkeypatch
):
    from app.infrastructure.database.settings import resolve_profile
    from app.infrastructure.tasks.namespace import (
        TaskNamespaceError,
        resolve_task_namespace,
    )

    _clear_task_environment(monkeypatch)
    database = tmp_path / "data" / "missing.db"
    settings = resolve_profile(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{database.as_posix()}",
        },
        root=tmp_path,
        file_values={},
    )
    monkeypatch.setenv("TASK_INSTANCE_ID", str(uuid.uuid4()))
    monkeypatch.setenv("TASK_FILE_ROOT", str(tmp_path))
    monkeypatch.setenv("CELERY_BROKER_URL", "redis://127.0.0.1:6391/0")
    monkeypatch.setenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6391/1")
    with pytest.raises(TaskNamespaceError):
        resolve_task_namespace(settings)

    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)):
        pass
    with pytest.raises(TaskNamespaceError):
        resolve_task_namespace(settings)
