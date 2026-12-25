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
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from app.bootstrap import bootstrap
from app.infrastructure.database.local import (
    LocalDatabaseError,
    check_local,
    init_local,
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.infrastructure.local_launcher",
        description="Local 启动器辅助命令：预检初始化、签发短票、盘点未决任务与恢复冻结",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="校验 Local 目录、版本与所有者状态")
    prep.add_argument("--data-dir", type=Path, default=None)
    prep.add_argument("--allow-init", action="store_true")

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
