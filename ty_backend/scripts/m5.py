"""M5 离线迁移命令入口。

用法::

    python -m scripts.m5 copy --dry-run --target DIR --report FILE
    python -m scripts.m5 copy --target DIR --report FILE
    python -m scripts.m5 verify --target DIR --report FILE
    python -m scripts.m5 backup --source DIR --target DIR --report FILE
    python -m scripts.m5 restore --source DIR --target DIR --report FILE

源库信息只从隔离环境读取：``M5_SOURCE_URL``、``M5_SOURCE_FILES``，
可选 ``M5_SOURCE_EXPORT_DIR`` 与 ``M5_SOURCE_MEMORY``。退出码统一为
0 通过、1 数据或前置条件不符、2 参数或运行错误。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

DB_NAME = "ty-notebook.db"
CHECKPOINT_NAME = "ty-notebook.checkpoints.db"
FILES_DIR = "files"
EXPORT_DIR = "exports"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.m5",
        description="M5 离线迁移、核验、备份与恢复（只读源库）",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    copy = commands.add_parser("copy", help="盘点并复制 PG 数据到新的 Local 目录")
    copy.add_argument("--target", type=Path, required=True)
    copy.add_argument("--report", type=Path, required=True)
    copy.add_argument("--dry-run", action="store_true")

    verify = commands.add_parser("verify", help="按清单核验 Local 目标")
    verify.add_argument("--target", type=Path, required=True)
    verify.add_argument("--report", type=Path, required=True)

    backup = commands.add_parser("backup", help="备份成对的 Local 数据库与持久文件")
    backup.add_argument("--source", type=Path, required=True)
    backup.add_argument("--target", type=Path, required=True)
    backup.add_argument("--report", type=Path, required=True)

    restore = commands.add_parser("restore", help="恢复备份到新的 Local 目录")
    restore.add_argument("--source", type=Path, required=True)
    restore.add_argument("--target", type=Path, required=True)
    restore.add_argument("--report", type=Path, required=True)
    return parser


def _env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _sqlite_branch(database: Path) -> str:
    if not database.is_file():
        return "JWT"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(local_instance)")
        }
        if "auth_branch" not in columns:
            return "JWT"
        row = connection.execute(
            "SELECT auth_branch FROM local_instance LIMIT 1"
        ).fetchone()
    except sqlite3.DatabaseError:
        return "JWT"
    finally:
        connection.close()
    return str(row[0]) if row and row[0] else "JWT"


def _layout(target: Path) -> dict[str, Path]:
    target = target.resolve()
    files = target / FILES_DIR
    return {
        "target": target,
        "database": target / DB_NAME,
        "checkpoint": target / CHECKPOINT_NAME,
        "files": files,
        "exports": files / EXPORT_DIR,
    }


def _prepare_local_env(database: Path, files: Path, auth_branch: str) -> None:
    os.environ["APP_PROFILE"] = "local"
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{database.as_posix()}"
    os.environ["TASK_FILE_ROOT"] = str(files)
    os.environ["WRITING_EXPORT_DIR"] = str(files / EXPORT_DIR)
    os.environ["AUTH_TYPE"] = auth_branch
    os.environ.setdefault("SECRET_KEY", "m5-offline-only")
    os.environ["LONG_TERM_MEMORY_ENABLED"] = "FALSE"
    os.environ["ZENKB_ENABLED"] = "FALSE"
    for key in (
        "TASK_INSTANCE_ID",
        "TASK_NAMESPACE_FINGERPRINT",
        "EMBEDDING_MODEL",
    ):
        os.environ.pop(key, None)
    # 目标目录不允许被应用自动选中：调用方必须显式传 --target。
    if os.environ.get("TY_ENV_FILE"):
        os.environ.pop("TY_ENV_FILE", None)


def _write_failure(report: Path, command: str, error: str) -> None:
    report = report.resolve()
    if report.is_file():
        try:
            existing = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
        if isinstance(existing, dict) and existing.get("command") == command:
            # copy/verify 已经写入带检查项的失败报告，不要覆盖成单行错误。
            return
    payload = {
        "command": command,
        "status": "blocked",
        "created_at": datetime.now(UTC).isoformat(),
        "error": error,
    }
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _source_files() -> Path:
    raw = os.environ.get("M5_SOURCE_FILES", "").strip()
    if not raw:
        raise _usage_error("缺少 M5_SOURCE_FILES")
    path = Path(raw).resolve()
    if not path.is_dir():
        raise _usage_error("M5_SOURCE_FILES 不是目录")
    return path


def _source_export(files: Path) -> Path:
    raw = os.environ.get("M5_SOURCE_EXPORT_DIR", "").strip()
    path = Path(raw).resolve() if raw else files / EXPORT_DIR
    if not path.is_dir():
        raise _usage_error("M5_SOURCE_EXPORT_DIR 不是目录")
    return path


class _UsageError(Exception):
    pass


def _usage_error(message: str) -> _UsageError:
    return _UsageError(message)


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = Path(args.report)
    command = args.command

    source_url = ""
    try:
        if command == "copy":
            from scripts.m5_transfer import detect_auth_branch

            source_url = os.environ.get("M5_SOURCE_URL", "").strip()
            if not source_url:
                raise _usage_error("缺少 M5_SOURCE_URL")
            auth_branch = detect_auth_branch(source_url)
            files = _source_files()
            export = _source_export(files)
            layout = _layout(args.target)
            _prepare_local_env(layout["database"], layout["files"], auth_branch)
        elif command == "verify":
            layout = _layout(args.target)
            _prepare_local_env(
                layout["database"],
                layout["files"],
                _sqlite_branch(layout["database"]),
            )
        elif command == "backup":
            source = Path(args.source).resolve()
            database = source / DB_NAME
            _prepare_local_env(
                database,
                source / FILES_DIR,
                _sqlite_branch(database),
            )
        else:
            source = Path(args.source).resolve()
            manifest_path = source / "manifest.json"
            branch = "JWT"
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                branch = manifest.get("auth_branch") or "JWT"
            layout = _layout(args.target)
            _prepare_local_env(layout["database"], layout["files"], branch)
    except _UsageError as exc:
        print(f"m5 usage error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"m5 error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    from app.bootstrap import bootstrap
    from app.infrastructure.database.settings import DatabaseSettingsError

    try:
        bootstrap(required="local")
    except DatabaseSettingsError as exc:
        print(f"m5 profile error: {exc}", file=sys.stderr)
        return 2

    from scripts import m5_transfer

    try:
        if command == "copy":
            return m5_transfer.copy(
                source_url=source_url,
                source_files=files,
                source_export=export,
                target=args.target,
                report_path=report,
                memory_enabled=_env_bool("M5_SOURCE_MEMORY"),
                dry_run=bool(args.dry_run),
            )
        if command == "verify":
            return m5_transfer.verify(target=args.target, report_path=report)
        if command == "backup":
            return m5_transfer.backup(
                source=Path(args.source),
                target=Path(args.target),
                report_path=report,
            )
        if command == "restore":
            return m5_transfer.restore(
                source=Path(args.source),
                target=Path(args.target),
                report_path=report,
            )
        raise m5_transfer.M5UsageError(f"未知命令 {command}")
    except m5_transfer.M5BlockedError as exc:
        _write_failure(report, command, str(exc))
        print(f"m5 blocked: {exc}", file=sys.stderr)
        return 1
    except m5_transfer.M5UsageError as exc:
        _write_failure(report, command, str(exc))
        print(f"m5 usage error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        _write_failure(report, command, f"{type(exc).__name__}: {exc}")
        print(f"m5 error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def main() -> int:
    return run()


if __name__ == "__main__":
    sys.exit(main())
