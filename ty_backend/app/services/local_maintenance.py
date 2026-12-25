"""Coordinate the Local runner, in-flight API file writes and maintenance."""

import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path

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


_backup_lock = threading.Lock()
_NAME = re.compile(r"backup-[0-9]{8}-[0-9]{6}(?:-[0-9]+)?")


def resolve_safe_backup_dir(backups_root, name):
    if (
        not _NAME.fullmatch(name)
        or backups_root.is_symlink()
        or backups_root.is_junction()
    ):
        raise HTTPException(400, "无效的备份目录")
    folder = backups_root / name
    if (
        folder.is_symlink()
        or folder.is_junction()
        or folder.resolve().parent != backups_root.resolve()
    ):
        raise HTTPException(400, "无效的备份路径")
    if not folder.is_dir():
        raise HTTPException(404, "备份不存在")
    return folder


def _summary(folder, manifest):
    name = folder.name
    data_dir = str(folder.parent.parent).replace("'", "''")
    desktop_mode = os.getenv("TY_DESKTOP_MODE", "").strip() == "1"
    return {
        "name": name,
        "created_at": manifest["created_at"],
        "total_bytes": _size(folder),
        "file_count": len(manifest["files"]),
        "schema_version": manifest["schema_version"],
        "pending_tasks": manifest.get("pending_tasks", {}),
        "restore_command": f".\\deploy\\local\\restore.ps1 -DataDir '{data_dir}' -BackupDir '{data_dir}\\backups\\{name}'",
        "desktop_restore_hint": (
            "可在桌面托盘菜单点击「从备份恢复…」，并选择此备份目录完成一键恢复。"
            if desktop_mode
            else None
        ),
    }


def create_online_backup(settings):
    from scripts import m5_transfer as m5

    source = settings.database_path.parent
    layout = m5.target_layout(source)
    root = source / "backups"
    with maintenance_guard(settings), _backup_lock:
        if (
            settings.database_path != layout["database"]
            or settings.checkpoint_path != layout["checkpoint"]
        ):
            raise HTTPException(400, "数据目录与标准备份布局不一致")
        if any(p.is_symlink() or p.is_junction() for p in (root, layout["files"])):
            raise HTTPException(400, "备份路径不能使用链接")
        root.mkdir(exist_ok=True)
        prefix = datetime.now().strftime("backup-%Y%m%d-%H%M%S")
        target = root / prefix
        seq = 1
        while target.exists() or target.is_symlink():
            seq += 1
            target = root / f"{prefix}-{seq}"
        temp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=root))
        try:
            try:
                manifest = m5.write_backup_snapshot(layout, temp)
                m5.verify_backup_snapshot(temp)
            except (m5.M5Error, sqlite3.Error):
                raise HTTPException(
                    409, "快照校验失败，请检查数据目录与数据库。"
                ) from None
            temp.rename(target)
        finally:
            if temp.exists():
                shutil.rmtree(temp)
        return {**_summary(target, manifest), "verified": True}


def _manifest(folder):
    path = folder / "manifest.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("kind") != "local-backup":
        raise ValueError
    return manifest


def list_backups(settings):
    root = settings.database_path.parent / "backups"
    result = []
    if root.is_symlink() or root.is_junction():
        raise HTTPException(400, "无效的备份目录")
    with _backup_lock:
        for path in sorted(root.glob("backup-*"), reverse=True):
            try:
                folder = resolve_safe_backup_dir(root, path.name)
                result.append(_summary(folder, _manifest(folder)))
            except (HTTPException, ValueError, KeyError, TypeError, OSError):
                continue
    return {"backups": result}


def verify_backup(settings, name):
    from scripts import m5_transfer as m5

    with _backup_lock:
        folder = resolve_safe_backup_dir(
            settings.database_path.parent / "backups", name
        )
        try:
            _manifest(folder)
            checks = m5.verify_backup_snapshot(folder)
        except (m5.M5Error, OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return {
                "name": name,
                "ok": False,
                "checks": {"integrity": False},
                "detail": "文件清单或数据库校验失败，请勿恢复。",
            }
        return {"name": name, "ok": True, "checks": checks, "detail": "备份校验通过"}


def delete_backup(settings, name):
    with _backup_lock:
        folder = resolve_safe_backup_dir(
            settings.database_path.parent / "backups", name
        )
        try:
            _manifest(folder)
        except (OSError, ValueError):
            raise HTTPException(400, "无法识别备份目录") from None
        shutil.rmtree(folder)
    return {"name": name, "deleted": True}
