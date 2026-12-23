"""统一迁移入口。

用法::

    python -m app.infrastructure.database.migrate init   [--require-profile local]
    python -m app.infrastructure.database.migrate check  [--require-profile local]
    python -m app.infrastructure.database.migrate upgrade --backup-dir DIR

按已解析且已校验的方言路由：Local 使用独立 SQLite 基线，Server 保留原
Alembic 历史链（T7 实现）。任何一步失败都以非零码退出，且不自动换库。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from app.bootstrap import bootstrap
from app.infrastructure.database.settings import DatabaseSettingsError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.infrastructure.database.migrate",
        description="初始化、检查或升级 Taiyi 数据库（按 APP_PROFILE 路由）",
    )
    parser.add_argument("action", choices=["init", "check", "upgrade"])
    parser.add_argument(
        "--require-profile",
        choices=["local", "server"],
        default=None,
        help="专用入口要求：与解析结果不一致时立即失败",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="仅在确认恢复不了配套文件时重建（会删除现有 Local 文件）",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="仅 SQLite，停写后使用空的备份目录；PG 请先自行完成外部备份",
    )
    return parser


def _dispatch(settings, args) -> None:
    if settings.is_local:
        from app.infrastructure.database.local import (
            LocalDatabaseError,
            check_local,
            init_local,
            upgrade_local,
        )

        try:
            if args.action == "init":
                result = asyncio.run(init_local(settings, rebuild=args.rebuild))
            elif args.action == "check":
                asyncio.run(check_local(settings))
                result = {"status": "ok"}
            else:
                result = asyncio.run(
                    upgrade_local(settings, backup_dir=args.backup_dir)
                )
        except LocalDatabaseError as exc:
            print(f"local database error: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
    else:
        from app.infrastructure.database.postgres import (
            ServerDatabaseError,
            check_server,
            upgrade_server,
        )

        try:
            if args.action == "check":
                asyncio.run(check_server(settings))
                result = {"status": "ok"}
            else:
                # 原 Alembic 命令只允许 Server；init 与 upgrade 共用同一条历史链。
                result = asyncio.run(
                    upgrade_server(settings, backup_dir=args.backup_dir)
                )
        except ServerDatabaseError as exc:
            print(f"server database error: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc

    print(f"{settings.profile} {args.action} ok: {result}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = bootstrap(args.require_profile)
    except DatabaseSettingsError as exc:
        print(f"database profile error: {exc}", file=sys.stderr)
        return 2

    try:
        _dispatch(settings, args)
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
