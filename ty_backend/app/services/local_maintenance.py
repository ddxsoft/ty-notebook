"""Coordinate the Local runner, in-flight API file writes and maintenance."""

import sqlite3
import threading
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace

from fastapi import HTTPException

from app.bootstrap import current_settings
from app.infrastructure.database.local import LocalDatabaseError, _maintenance_lock
from app.infrastructure.tasks.namespace import (
    TaskNamespaceError,
    acquire_beat_lock,
    runtime_task_namespace,
)

_gate = threading.Lock()
maintenance_active = 0
_writers = 0


class MaintenanceBusyError(RuntimeError):
    pass


def assert_not_in_maintenance():
    with _gate:
        if maintenance_active:
            raise HTTPException(409, "maintenance_in_progress")


async def file_write_guard():
    global _writers
    if not current_settings().is_local:
        yield
        return
    with _gate:
        if maintenance_active:
            raise HTTPException(409, "maintenance_in_progress")
        _writers += 1
    try:
        yield
    finally:
        with _gate:
            _writers -= 1


def _current_task(settings):
    with closing(
        sqlite3.connect(settings.database_path.as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""SELECT task_id,name,state FROM local_executions
        WHERE instance_id=(SELECT instance_id FROM local_instance LIMIT 1)
        AND state IN ('running','cancelling') LIMIT 1""").fetchone()
        return dict(row) if row else None


@contextmanager
def maintenance_guard(settings, *, reject_active_tasks=True):
    global maintenance_active
    with ExitStack() as stack:
        try:
            stack.enter_context(_maintenance_lock(settings))
        except LocalDatabaseError as exc:
            raise MaintenanceBusyError from exc
        with _gate:
            if maintenance_active or _writers:
                raise MaintenanceBusyError
            maintenance_active += 1
        try:
            if reject_active_tasks and _current_task(settings):
                raise MaintenanceBusyError
            yield
        finally:
            with _gate:
                maintenance_active -= 1


def probe_runner_health(settings):
    ns = replace(
        runtime_task_namespace(),
        beat_lock_file=settings.database_path.with_suffix(".runner.lock"),
    )
    try:
        lock = acquire_beat_lock(ns)
    except TaskNamespaceError:
        task = _current_task(settings)
        return {
            "alive": True,
            "status": "busy" if task else "idle",
            "current_task": task,
        }
    lock.release()
    return {"alive": False, "status": "offline", "current_task": None}


def _size(path):
    if path.is_symlink() or path.is_junction():
        return 0
    try:
        if path.is_file():
            return path.stat().st_size
        return sum(_size(p) for p in path.iterdir())
    except OSError:
        return 0


def collect_storage_stats(settings):
    root = settings.database_path.parent
    backups = root / "backups"
    files = root / "files"
    exports = _size(files / "exports")
    return {
        "data_dir": root.name,
        "database_bytes": _size(settings.database_path),
        "checkpoint_bytes": _size(settings.checkpoint_path),
        "files_bytes": max(0, _size(files) - exports),
        "exports_bytes": exports,
        "backups_bytes": _size(backups),
        "backup_count": sum(
            1 for p in backups.glob("backup-*") if p.is_dir() and not p.is_symlink()
        )
        if not backups.is_symlink() and not backups.is_junction()
        else 0,
    }


def runtime_details(settings):
    with closing(
        sqlite3.connect(settings.database_path.as_uri() + "?mode=ro", uri=True)
    ) as db:
        instance, version = db.execute(
            "SELECT instance_id,(SELECT version_num FROM local_alembic_version) FROM local_instance LIMIT 1"
        ).fetchone()
    return {
        "instance_id": instance,
        "schema_version": version,
        "runner": probe_runner_health(settings),
        "storage": collect_storage_stats(settings),
    }
