"""Controlled Local launcher helper CLI.

Provides narrow, script-friendly subcommands for:
- ``prepare``: verify directory/schema/owner state (optionally initialize a brand-new dir)
- ``issue-ticket``: mint a one-use launch ticket after API startup
- ``freeze-restored``: freeze queued/interrupted paid tasks under the instance lock
- ``pending-summary``: read-only summary of unfinished tasks before upgrade/backup
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from app.bootstrap import bootstrap
from app.infrastructure.database.local import (
    LocalDatabaseError,
    check_local,
    head_revision,
    init_local,
    known_revisions,
    upgrade_local,
)
from app.infrastructure.database.settings import DatabaseSettings, DatabaseSettingsError
from app.infrastructure.tasks.namespace import (
    TaskNamespaceError,
    resolve_task_namespace,
    set_active_task_namespace,
    verify_task_target,
)

_ALLOWED_EMPTY_ROOT_FILES = {"local-secret.key", "local-settings.json"}
_ALLOWED_EMPTY_SUBDIRS = {"files", "logs", "exports"}
_TERMINAL_TRANSLATION = ("completed", "failed", "cancelled")
_TERMINAL_BOOK_JOB = ("completed", "failed", "cancelled", "succeeded", "success")
_TERMINAL_IMPORT = ("completed", "failed", "cancelled", "cleanup_failed")
_TERMINAL_EXECUTION = ("completed", "failed", "cancelled")


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _is_clean_for_init(data_dir: Path) -> bool:
    if not data_dir.exists():
        return True
    if not data_dir.is_dir():
        return False
    for entry in data_dir.iterdir():
        if entry.is_file():
            if entry.name not in _ALLOWED_EMPTY_ROOT_FILES:
                return False
            continue
        if entry.is_dir() and entry.name == "files":
            for child in entry.rglob("*"):
                if child.is_file():
                    return False
                if child.is_dir() and child.name not in _ALLOWED_EMPTY_SUBDIRS:
                    return False
            continue
        return False
    return True


def _activate_namespace(settings: DatabaseSettings):
    namespace = resolve_task_namespace(settings)
    verify_task_target(settings, namespace)
    set_active_task_namespace(namespace)
    return namespace


async def _prepare(
    settings: DatabaseSettings, *, data_dir: Path | None, allow_init: bool
) -> dict[str, Any]:
    db_path = settings.database_path.resolve()
    checkpoint_path = settings.checkpoint_path.resolve()
    if data_dir is not None and data_dir.resolve() != db_path.parent:
        raise LocalDatabaseError("配置冲突：DATABASE_URL 所在目录与 --data-dir 不一致")

    db_exists = db_path.is_file()
    cp_exists = checkpoint_path.is_file()
    if db_exists != cp_exists:
        raise LocalDatabaseError(
            "配套文件缺失：业务库与检查点文件必须成对存在，禁止默建空库"
        )

    created = False
    if not db_exists:
        if not _is_clean_for_init(db_path.parent):
            raise LocalDatabaseError(
                "目标数据目录非空且缺少有效 Local 数据库，禁止默建空库"
            )
        if not allow_init:
            raise LocalDatabaseError(
                "目标目录尚未初始化，请使用 --allow-init 初始化新库"
            )
        init_result = await init_local(settings, rebuild=False)
        created = bool(init_result.get("created"))
    else:
        await check_local(settings)

    for env_key in ("TASK_FILE_ROOT", "WRITING_EXPORT_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if not raw:
            continue
        candidate = Path(raw).resolve()
        if candidate.is_relative_to(db_path.parent):
            candidate.mkdir(parents=True, exist_ok=True)

    namespace = _activate_namespace(settings)

    from app.db import async_session_maker, engine
    from app.services.local_identity import initialize_local_owner, resolve_local_owner

    try:
        async with async_session_maker() as session:
            if created:
                owner = await initialize_local_owner(session, created=True)
            else:
                owner = await resolve_local_owner(session)
    finally:
        await engine.dispose()

    return {
        "status": "ok",
        "created": created,
        "instance_id": namespace.instance_id,
        "owner_status": "ready" if owner is not None else "owner_confirmation_required",
        "owner_user_id": str(owner.id) if owner is not None else None,
    }


def _count_pending_reconcile(db_path: Path, instance_id: str) -> int:
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_executions'"
        ).fetchone()
        if not exists:
            return 0
        row = conn.execute(
            "SELECT count(*) FROM local_executions "
            "WHERE instance_id=? AND state='pending_reconcile'",
            (instance_id,),
        ).fetchone()
        return int(row[0]) if row else 0


async def _freeze_restored(settings: DatabaseSettings) -> dict[str, Any]:
    from app.infrastructure.tasks.local_runner import instance_lock, recover

    with instance_lock():
        await check_local(settings)
        namespace = _activate_namespace(settings)
        before = _count_pending_reconcile(settings.database_path, namespace.instance_id)
        await recover(restored=True)
        after = _count_pending_reconcile(settings.database_path, namespace.instance_id)
    return {
        "status": "ok",
        "instance_id": namespace.instance_id,
        "frozen_tasks": max(0, after - before),
        "pending_reconcile_total": after,
    }


def _pending_summary(settings: DatabaseSettings) -> dict[str, Any]:
    db_path = settings.database_path.resolve()
    if not db_path.is_file():
        raise LocalDatabaseError("业务库文件不存在")

    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        schema_version = None
        if "local_alembic_version" in tables:
            row = conn.execute(
                "SELECT version_num FROM local_alembic_version LIMIT 1"
            ).fetchone()
            schema_version = str(row[0]) if row and row[0] else None

        pending: dict[str, int] = {}
        queries = (
            (
                "translation_jobs",
                "SELECT count(*) FROM translation_jobs WHERE status NOT IN (?, ?, ?)",
                _TERMINAL_TRANSLATION,
            ),
            (
                "book_jobs",
                "SELECT count(*) FROM book_jobs WHERE status NOT IN (?, ?, ?, ?, ?)",
                _TERMINAL_BOOK_JOB,
            ),
            (
                "local_import_jobs",
                "SELECT count(*) FROM local_import_jobs WHERE status NOT IN (?, ?, ?, ?)",
                _TERMINAL_IMPORT,
            ),
            (
                "local_executions",
                "SELECT count(*) FROM local_executions WHERE state NOT IN (?, ?, ?)",
                _TERMINAL_EXECUTION,
            ),
        )
        for name, sql, params in queries:
            if name in tables:
                pending[name] = int(conn.execute(sql, params).fetchone()[0])

    return {
        "status": "ok",
        "schema_version": schema_version,
        "pending": pending,
        "total_pending": sum(pending.values()),
    }


def _inspect(
    settings: DatabaseSettings, *, data_dir: Path | None = None
) -> dict[str, Any]:
    db_path = settings.database_path.resolve()
    checkpoint_path = settings.checkpoint_path.resolve()
    target_head = head_revision()

    def _result(
        state: str,
        *,
        current_revision: str | None = None,
        pending_tasks: dict[str, int] | None = None,
        reason_code: str | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        return {
            "status": "ok",
            "state": state,
            "current_revision": current_revision,
            "head_revision": target_head,
            "pending_tasks": pending_tasks or {},
            "reason_code": reason_code,
            "message": message,
        }

    if data_dir is not None and data_dir.resolve() != db_path.parent:
        return _result(
            "blocked",
            reason_code="path_mismatch",
            message="配置冲突：DATABASE_URL 所在目录与 --data-dir 不一致。",
        )

    db_exists = db_path.is_file()
    cp_exists = checkpoint_path.is_file()
    if not db_exists and not cp_exists:
        if _is_clean_for_init(db_path.parent):
            return _result(
                "empty_clean",
                message="目标目录干净，可直接初始化新数据库。",
            )
        return _result(
            "blocked",
            reason_code="dirty_dir",
            message="目标数据目录非空且缺少有效 Local 数据库，禁止默建空库。",
        )

    if db_exists != cp_exists:
        return _result(
            "blocked",
            reason_code="missing_pair",
            message="配套文件缺失：业务库与检查点文件必须成对存在。",
        )

    try:
        with closing(sqlite3.connect(checkpoint_path.as_uri() + "?mode=ro", uri=True)) as cp_conn:
            cp_conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "local_alembic_version" not in tables:
                return _result(
                    "blocked",
                    reason_code="invalid_db",
                    message="业务库缺少版本表，无法识别为有效的 Local 数据库。",
                )
            row = conn.execute(
                "SELECT version_num FROM local_alembic_version LIMIT 1"
            ).fetchone()
            current_rev = str(row[0]) if row and row[0] else None
    except sqlite3.Error as exc:
        return _result(
            "blocked",
            reason_code="invalid_db",
            message=f"无法读取本地数据库文件：{exc}",
        )

    if not current_rev:
        return _result(
            "blocked",
            reason_code="invalid_db",
            message="业务库版本记录为空，拒绝自动升级。",
        )

    pending_info = _pending_summary(settings)
    pending_map = pending_info["pending"]

    if current_rev == target_head:
        return _result(
            "ready",
            current_revision=current_rev,
            pending_tasks=pending_map,
            message="数据库版本与当前应用一致。",
        )

    if current_rev in known_revisions():
        return _result(
            "needs_upgrade",
            current_revision=current_rev,
            pending_tasks=pending_map,
            reason_code="needs_upgrade",
            message=f"数据库处于旧版本 {current_rev}，可自动备份后安全升级至 {target_head}。",
        )

    return _result(
        "blocked",
        current_revision=current_rev,
        pending_tasks=pending_map,
        reason_code="unknown_revision",
        message=f"无法识别的数据库版本 {current_rev}，请检查应用版本是否过旧。",
    )


async def _safe_upgrade(
    settings: DatabaseSettings, *, data_dir: Path | None = None
) -> dict[str, Any]:
    from scripts import m5_transfer as m5

    inspected = _inspect(settings, data_dir=data_dir)
    if inspected["state"] != "needs_upgrade":
        raise LocalDatabaseError(
            f"当前目录状态为 {inspected['state']}（{inspected.get('message') or '无需或无法升级'}），已中止安全升级。"
        )

    from_rev = str(inspected["current_revision"])
    to_rev = str(inspected["head_revision"])
    db_root = settings.database_path.resolve().parent
    backups_root = db_root / "backups"
    backups_root.mkdir(parents=True, exist_ok=True)

    prefix = f"pre-upgrade-{from_rev}-to-{to_rev}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backup_dir = backups_root / prefix
    seq = 1
    while backup_dir.exists() or backup_dir.is_symlink():
        seq += 1
        backup_dir = backups_root / f"{prefix}-{seq}"

    temp_backup = Path(tempfile.mkdtemp(prefix=".tmp-pre-upgrade-", dir=backups_root))
    try:
        layout = m5.target_layout(db_root)
        try:
            m5.write_backup_snapshot(layout, temp_backup)
            m5.verify_backup_snapshot(temp_backup)
        except (m5.M5Error, sqlite3.Error, OSError) as exc:
            raise LocalDatabaseError(
                f"升级前自动备份或校验失败，已中止且未修改原库：{exc}"
            ) from exc
        temp_backup.rename(backup_dir)
    finally:
        if temp_backup.exists():
            with contextlib.suppress(OSError):
                shutil.rmtree(temp_backup)

    upgrade_pair_tmp = Path(
        tempfile.mkdtemp(prefix=".tmp-upgrade-pair-", dir=backups_root)
    )
    try:
        await upgrade_local(settings, backup_dir=upgrade_pair_tmp)
    finally:
        if upgrade_pair_tmp.exists():
            with contextlib.suppress(OSError):
                shutil.rmtree(upgrade_pair_tmp)
    after = _inspect(settings, data_dir=data_dir)
    if after["state"] != "ready" or after["current_revision"] != to_rev:
        raise LocalDatabaseError(
            f"升级后版本核验未通过（当前：{after['current_revision']}，期望：{to_rev}）。"
        )

    return {
        "status": "ok",
        "from_revision": from_rev,
        "to_revision": to_rev,
        "backup_dir": str(backup_dir),
        "pending_tasks": after["pending_tasks"],
    }


def _active_task(
    settings: DatabaseSettings, *, data_dir: Path | None = None
) -> dict[str, Any]:
    db_path = settings.database_path.resolve()
    if data_dir is not None and data_dir.resolve() != db_path.parent:
        raise LocalDatabaseError("配置冲突：DATABASE_URL 所在目录与 --data-dir 不一致")
    if not db_path.is_file():
        return {
            "status": "ok",
            "has_active_task": False,
            "task_id": None,
            "task_name": None,
        }
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_executions'"
        ).fetchone()
        if not exists:
            return {
                "status": "ok",
                "has_active_task": False,
                "task_id": None,
                "task_name": None,
            }
        row = conn.execute(
            """
            SELECT task_id, name FROM local_executions
            WHERE instance_id=(SELECT instance_id FROM local_instance LIMIT 1)
              AND state IN ('running', 'cancelling')
            LIMIT 1
            """
        ).fetchone()
    if not row:
        return {
            "status": "ok",
            "has_active_task": False,
            "task_id": None,
            "task_name": None,
        }
    return {
        "status": "ok",
        "has_active_task": True,
        "task_id": str(row[0]),
        "task_name": str(row[1]),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.infrastructure.local_launcher",
        description="Local 启动器辅助命令：预检初始化、签发短票、盘点未决任务与恢复冻结",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="校验 Local 目录、版本与所有者状态")
    prep.add_argument("--data-dir", type=Path, default=None)
    prep.add_argument("--allow-init", action="store_true")

    inspect_cmd = sub.add_parser("inspect", help="纯只读探测 Local 数据目录与版本状态")
    inspect_cmd.add_argument("--data-dir", type=Path, default=None)

    upgrade_cmd = sub.add_parser("safe-upgrade", help="自动备份校验后执行受锁安全升级")
    upgrade_cmd.add_argument("--data-dir", type=Path, default=None)

    active_cmd = sub.add_parser("active-task", help="只读查询当前是否存在运行中任务")
    active_cmd.add_argument("--data-dir", type=Path, default=None)

    ticket = sub.add_parser("issue-ticket", help="签发一次性启动票据")
    ticket.add_argument("--ttl", type=int, default=60)

    sub.add_parser("freeze-restored", help="持锁冻结恢复快照后的未决付费任务")
    sub.add_parser("pending-summary", help="只读盘点当前库未决任务")
    return parser


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    args = build_parser().parse_args(argv)
    try:
        settings = bootstrap(required="local")
    except DatabaseSettingsError as exc:
        print(f"local launcher profile error: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "prepare":
            result = asyncio.run(
                _prepare(
                    settings,
                    data_dir=args.data_dir,
                    allow_init=bool(args.allow_init),
                )
            )
            _emit_json(result)
            return 0
        if args.command == "inspect":
            result = _inspect(settings, data_dir=args.data_dir)
            _emit_json(result)
            return 0
        if args.command == "safe-upgrade":
            result = asyncio.run(_safe_upgrade(settings, data_dir=args.data_dir))
            _emit_json(result)
            return 0
        if args.command == "active-task":
            result = _active_task(settings, data_dir=args.data_dir)
            _emit_json(result)
            return 0
        if args.command == "issue-ticket":
            _activate_namespace(settings)
            from app.routes.local_session_routes import issue_launch_ticket

            print(issue_launch_ticket(ttl=args.ttl))
            return 0
        if args.command == "freeze-restored":
            result = asyncio.run(_freeze_restored(settings))
            _emit_json(result)
            return 0
        if args.command == "pending-summary":
            result = _pending_summary(settings)
            _emit_json(result)
            return 0
        print(f"unknown command: {args.command}", file=sys.stderr)
        return 2
    except (LocalDatabaseError, TaskNamespaceError, BlockingIOError) as exc:
        print(f"local launcher blocked: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"local launcher error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
