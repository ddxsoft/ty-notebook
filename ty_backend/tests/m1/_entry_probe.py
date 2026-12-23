"""M1/T3 入口探针：拦截模型、分块器、FFmpeg、引擎、DDL 与网络。"""

from __future__ import annotations

import argparse
import importlib
import json
import runpy
import sys
import traceback
import types
from pathlib import Path
from typing import Any


def _install_model_doubles(events: list[dict[str, Any]]) -> None:
    chonkie = types.ModuleType("chonkie")

    class DummyEmbeddings:
        dimension = 768
        max_seq_length = 512

    class AutoEmbeddings:
        @staticmethod
        def get_embeddings(model: Any, **kwargs: Any) -> DummyEmbeddings:
            events.append({"kind": "external_side_effect", "name": "model_init"})
            return DummyEmbeddings()

    class RecursiveChunker:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            events.append(
                {
                    "kind": "external_side_effect",
                    "name": "recursive_chunker_init",
                    "detail": f"chunk_size={kwargs.get('chunk_size')}",
                }
            )

    class CodeChunker(RecursiveChunker):
        pass

    chonkie.AutoEmbeddings = AutoEmbeddings
    chonkie.RecursiveChunker = RecursiveChunker
    chonkie.CodeChunker = CodeChunker

    rerankers = types.ModuleType("rerankers")

    class Reranker:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            events.append({"kind": "external_side_effect", "name": "reranker_init"})

    rerankers.Reranker = Reranker

    static_ffmpeg = types.ModuleType("static_ffmpeg")

    def add_paths() -> None:
        events.append({"kind": "external_side_effect", "name": "ffmpeg_add_paths"})

    static_ffmpeg.add_paths = add_paths

    sys.modules["chonkie"] = chonkie
    sys.modules["rerankers"] = rerankers
    sys.modules["static_ffmpeg"] = static_ffmpeg


def _instrument_env_reads(events: list[dict[str, Any]]) -> None:
    """记录唯一解析器读取环境文件的次数与路径。"""
    from app.infrastructure.database import settings as db_settings

    original = db_settings.read_env_file

    def instrumented(path: Path) -> dict[str, str]:
        events.append({"kind": "config_read", "path": Path(path).name})
        return original(path)

    db_settings.read_env_file = instrumented  # type: ignore[assignment]


def _sanitize_engine_target(url: Any) -> str:
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(str(url))
    except Exception:
        return "unparsable"
    return f"{parsed.drivername}:{parsed.host or ''}:{parsed.database or ''}"


def _instrument_engine(events: list[dict[str, Any]]) -> None:
    import sqlalchemy.ext.asyncio as sa_async
    from sqlalchemy.ext.asyncio import AsyncEngine

    original_create = sa_async.create_async_engine

    def instrumented_create(url: Any, *args: Any, **kwargs: Any) -> Any:
        events.append(
            {
                "kind": "engine_created",
                "target": _sanitize_engine_target(url),
            }
        )
        return original_create(url, *args, **kwargs)

    sa_async.create_async_engine = instrumented_create

    async def blocked_connect(self: Any, *args: Any, **kwargs: Any) -> Any:
        events.append({"kind": "db_connect_blocked", "name": "connect"})
        raise RuntimeError("database connection blocked by M1 probe")

    def blocked_begin(self: Any, *args: Any, **kwargs: Any) -> Any:
        events.append({"kind": "db_connect_blocked", "name": "begin"})
        raise RuntimeError("database transaction blocked by M1 probe")

    AsyncEngine.connect = blocked_connect  # type: ignore[method-assign]
    AsyncEngine.begin = blocked_begin  # type: ignore[method-assign]

    import asyncpg

    async def blocked_asyncpg_connect(*args: Any, **kwargs: Any) -> Any:
        events.append({"kind": "db_connect_blocked", "name": "asyncpg.connect"})
        raise RuntimeError("asyncpg connection blocked by M1 probe")

    asyncpg.connect = blocked_asyncpg_connect  # type: ignore[assignment]


def _probe_api(events: list[dict[str, Any]], sandbox_root: Path) -> str:
    import uvicorn

    def fake_run(self: Any, sockets: Any = None) -> None:
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "server_run",
                "detail": f"port={self.config.port}",
            }
        )

    uvicorn.Server.run = fake_run  # type: ignore[method-assign]
    original_argv = sys.argv[:]
    sys.argv = ["main.py"]
    try:
        runpy.run_path(str(sandbox_root / "main.py"), run_name="__main__")
    except SystemExit as exc:
        return f"SystemExit({exc.code})"
    finally:
        sys.argv = original_argv

    # uvicorn 在 config.load() 中导入 ASGI 应用；server.run 被拦截后显式重放
    # 这次导入，以便观察应用导入链的副作用。
    importlib.import_module("app.app")
    return "ok"


def _probe_worker(events: list[dict[str, Any]]) -> str:
    from celery.apps.worker import Worker
    from celery.loaders.base import BaseLoader

    module = importlib.import_module("app.celery_app")

    def fake_import_default_modules(self: Any) -> list[Any]:
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "task_module_import",
            }
        )
        return []

    BaseLoader.import_default_modules = fake_import_default_modules  # type: ignore[method-assign]

    def fake_start(self: Any) -> None:
        events.append({"kind": "boundary_intercepted", "name": "worker_start"})

    Worker.start = fake_start  # type: ignore[method-assign]
    try:
        module.celery_app.worker_main(["worker", "--loglevel=info"])
    except SystemExit as exc:
        return f"SystemExit({exc.code})"
    return "ok"


def _probe_beat(events: list[dict[str, Any]]) -> str:
    from celery.apps.beat import Beat

    module = importlib.import_module("app.celery_app")

    def fake_run(self: Any) -> None:
        events.append({"kind": "boundary_intercepted", "name": "beat_start"})

    Beat.run = fake_run  # type: ignore[method-assign]
    try:
        result = module.celery_app.start(["beat", "--loglevel=info"])
        return f"ok:{result}"
    except SystemExit as exc:
        return f"SystemExit({exc.code})"


def _probe_alembic(sandbox_root: Path) -> str:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(sandbox_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(sandbox_root / "alembic"))
    try:
        command.upgrade(cfg, "head")
    except SystemExit as exc:
        return f"SystemExit({exc.code})"
    except Exception as exc:
        return f"blocked_or_error:{type(exc).__name__}"
    return "ok"


def _probe_config() -> str:
    importlib.import_module("app.config")
    return "ok"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--entry",
        choices=["api", "worker", "beat", "alembic", "config"],
        required=True,
    )
    parser.add_argument("--sandbox-root", required=True)
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--tools-path", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sys.path.insert(0, opts.tools_path)
    from _guard import install_guard

    sandbox_root = Path(opts.sandbox_root).resolve()
    events: list[dict[str, Any]] = []
    install_guard(Path(opts.allowed_root).resolve(), events)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(sandbox_root))

    _install_model_doubles(events)
    _instrument_env_reads(events)
    _instrument_engine(events)

    outcome = "not-run"
    error_type: str | None = None
    try:
        if opts.entry == "api":
            outcome = _probe_api(events, sandbox_root)
        elif opts.entry == "worker":
            outcome = _probe_worker(events)
        elif opts.entry == "beat":
            outcome = _probe_beat(events)
        elif opts.entry == "alembic":
            outcome = _probe_alembic(sandbox_root)
        else:
            outcome = _probe_config()
    except Exception as exc:
        error_type = type(exc).__name__
        outcome = f"error:{error_type}"
        traceback.print_exc()

    target = None
    profile = None
    try:
        from app.bootstrap import current_settings

        resolved = current_settings()
        if resolved is not None:
            target = resolved.target_id
            profile = resolved.profile
    except Exception:
        pass

    payload = {
        "entry": opts.entry,
        "outcome": outcome,
        "error_type": error_type,
        "profile": profile,
        "target": target,
        "events": events,
        "config_reads": [e for e in events if e.get("kind") == "config_read"],
        "external_side_effects": [
            e for e in events if e.get("kind") == "external_side_effect"
        ],
        "engines": [e for e in events if e.get("kind") == "engine_created"],
        "connect_attempts": [
            e for e in events if e.get("kind") == "db_connect_blocked"
        ],
        "boundaries": [e for e in events if e.get("kind") == "boundary_intercepted"],
        "guard_blocks": [e for e in events if e.get("kind") == "guard_blocked"],
        "sandbox_root": str(sandbox_root),
    }
    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
