"""T1 入口与配置探针：在临时副本沙箱中拦截副作用并记录导入顺序。"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import runpy
import sys
import traceback
import types
from pathlib import Path
from typing import Any

from _guard import install_guard


def _relative_path(path: str | None, root: Path) -> str:
    if not path:
        return "<none>"
    try:
        resolved = Path(path).resolve()
        return str(resolved.relative_to(root))
    except (OSError, ValueError):
        return "<outside-sandbox>"


def _install_doubles(events: list[dict[str, Any]]) -> None:
    """替换模型/分块器/重排器/ffmpeg 边界，阻止模型下载与重排探测。"""

    chonkie = types.ModuleType("chonkie")

    class DummyEmbeddings:
        dimension = 768
        max_seq_length = 512

    class AutoEmbeddings:
        @staticmethod
        def get_embeddings(model: Any, **kwargs: Any) -> DummyEmbeddings:
            events.append(
                {
                    "kind": "external_side_effect",
                    "name": "model_init",
                    "detail": "AutoEmbeddings.get_embeddings intercepted",
                }
            )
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
            events.append(
                {
                    "kind": "external_side_effect",
                    "name": "reranker_init",
                    "detail": "Reranker intercepted",
                }
            )

    rerankers.Reranker = Reranker

    static_ffmpeg = types.ModuleType("static_ffmpeg")

    def add_paths() -> None:
        events.append(
            {
                "kind": "external_side_effect",
                "name": "ffmpeg_add_paths",
                "detail": "static_ffmpeg.add_paths intercepted",
            }
        )

    static_ffmpeg.add_paths = add_paths

    sys.modules["chonkie"] = chonkie
    sys.modules["rerankers"] = rerankers
    sys.modules["static_ffmpeg"] = static_ffmpeg


def _instrument_dotenv(events: list[dict[str, Any]], sandbox_root: Path) -> None:
    import dotenv.main as dotenv_main

    original_init = dotenv_main.DotEnv.__init__
    original_set = dotenv_main.DotEnv.set_as_environment_variables

    def patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        dotenv_path = kwargs.get("dotenv_path")
        if dotenv_path is None and args:
            dotenv_path = args[0]
        self._probe_dotenv_path = str(dotenv_path) if dotenv_path else None
        original_init(self, *args, **kwargs)

    def patched_set(self: Any) -> bool:
        loaded = original_set(self)
        events.append(
            {
                "kind": "config_read",
                "source": "dotenv",
                "path": _relative_path(self._probe_dotenv_path, sandbox_root),
                "loaded": bool(loaded),
            }
        )
        return loaded

    dotenv_main.DotEnv.__init__ = patched_init
    dotenv_main.DotEnv.set_as_environment_variables = patched_set


def _probe_api(events: list[dict[str, Any]], sandbox_root: Path) -> str:
    import uvicorn

    def fake_run(self: Any, sockets: Any = None) -> None:
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "server_run",
                "detail": f"host={self.config.host} port={self.config.port}",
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
    return "ok"


def _probe_worker(events: list[dict[str, Any]]) -> str:
    from celery.apps.worker import Worker
    from celery.loaders.base import BaseLoader

    module = importlib.import_module("app.celery_app")
    loader = module.celery_app.loader

    def fake_import_default_modules(self: Any) -> list[Any]:
        names = list(getattr(self, "default_modules", []))
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "task_module_import",
                "detail": f"modules={names}",
            }
        )
        return []

    BaseLoader.import_default_modules = fake_import_default_modules  # type: ignore[method-assign]

    def fake_start(self: Any) -> None:
        conf = self.app.conf
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "worker_start",
                "detail": (
                    f"pool={conf.worker_pool} concurrency={conf.worker_concurrency} "
                    f"default_queue={conf.task_default_queue}"
                ),
            }
        )

    Worker.start = fake_start  # type: ignore[method-assign]
    _ = loader
    try:
        module.celery_app.worker_main(["worker", "--loglevel=info"])
    except SystemExit as exc:
        return f"SystemExit({exc.code})"
    except Exception as exc:  # pragma: no cover - 诊断入口差异
        return f"error:{type(exc).__name__}"
    return "ok"


def _probe_beat(events: list[dict[str, Any]]) -> str:
    from celery.apps.beat import Beat

    module = importlib.import_module("app.celery_app")

    def fake_run(self: Any) -> None:
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "beat_start",
                "detail": f"beat_schedule_keys={sorted((self.app.conf.beat_schedule or {}).keys())}",
            }
        )

    Beat.run = fake_run  # type: ignore[method-assign]
    try:
        result = module.celery_app.start(["beat", "--loglevel=info"])
        return f"ok:{result}"
    except SystemExit as exc:
        return f"SystemExit({exc.code})"
    except Exception as exc:  # pragma: no cover - 诊断入口差异
        return f"error:{type(exc).__name__}"


def _probe_alembic(events: list[dict[str, Any]], sandbox_root: Path) -> str:
    import asyncpg

    async def fake_connect(*args: Any, **kwargs: Any) -> Any:
        events.append(
            {
                "kind": "boundary_intercepted",
                "name": "database_connect",
                "detail": "asyncpg.connect intercepted",
            }
        )
        raise RuntimeError("database connection blocked by baseline probe")

    asyncpg.connect = fake_connect  # type: ignore[assignment]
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


def _snapshot_config(
    entry: str,
    manifest: dict[str, str],
    sandbox_root: Path,
) -> dict[str, Any]:
    from _isolation import label_for_value

    result: dict[str, Any] = {
        "config_value_labels": {},
        "env_value_labels": {},
        "config_attrs": {},
        "celery_conf": {},
    }
    config_module = sys.modules.get("app.config")
    config_obj = getattr(config_module, "config", None) if config_module else None
    keys = [
        "DATABASE_URL",
        "CELERY_BROKER_URL",
        "CELERY_RESULT_BACKEND",
        "APP_PROFILE",
        "AUTH_TYPE",
        "EMBEDDING_MODEL",
        "DEV_AUTO_USER",
        "DEV_AUTO_USER_TOKEN_PATH",
        "DEV_AUTO_WRITE_FRONTEND_ENV",
        "DEV_FRONTEND_ENV_PATH",
        "WRITING_EXPORT_DIR",
    ]
    if config_obj is not None:
        for key in keys:
            value = getattr(config_obj, key, "<missing>")
            result["config_value_labels"][key] = (
                "<missing>"
                if value == "<missing>"
                else label_for_value(value, manifest)
            )
            if value != "<missing>":
                result["config_attrs"][key] = True
    for key in keys:
        raw = os.environ.get(key)
        result["env_value_labels"][key] = (
            label_for_value(raw, manifest) if raw is not None else "<unset>"
        )

    celery_module = sys.modules.get("app.celery_app")
    celery_app = getattr(celery_module, "celery_app", None) if celery_module else None
    if celery_app is not None:
        conf = celery_app.conf
        result["celery_conf"] = {
            "broker_url": label_for_value(str(conf.broker_url), manifest),
            "result_backend": label_for_value(str(conf.result_backend), manifest),
            "task_default_queue": conf.task_default_queue,
            "task_routes": (
                dict(conf.task_routes) if conf.task_routes is not None else None
            ),
            "task_queues": list(conf.task_queues) if conf.task_queues else [],
            "beat_schedule": dict(conf.beat_schedule or {}),
            "worker_pool": conf.worker_pool,
            "worker_concurrency": conf.worker_concurrency,
            "task_always_eager": bool(conf.task_always_eager),
            "broker_connection_retry_on_startup": bool(
                conf.broker_connection_retry_on_startup
            ),
        }
        if celery_module is not None:
            result["module_attrs"] = {
                "CELERY_BROKER_URL": label_for_value(
                    getattr(celery_module, "CELERY_BROKER_URL", None), manifest
                ),
                "CELERY_RESULT_BACKEND": label_for_value(
                    getattr(celery_module, "CELERY_RESULT_BACKEND", None), manifest
                ),
            }
    result["sandbox_root_relative"] = str(sandbox_root)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--entry", choices=["api", "worker", "beat", "alembic"], required=True
    )
    parser.add_argument("--sandbox-root", required=True)
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sandbox_root = Path(opts.sandbox_root).resolve()
    allowed_root = Path(opts.allowed_root).resolve()
    events: list[dict[str, Any]] = []
    install_guard(allowed_root, events)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(sandbox_root))

    manifest = json.loads(Path(opts.manifest).read_text(encoding="utf-8"))
    _install_doubles(events)
    _instrument_dotenv(events, sandbox_root)

    outcome = "not-run"
    error_type: str | None = None
    try:
        if opts.entry == "api":
            outcome = _probe_api(events, sandbox_root)
        elif opts.entry == "worker":
            outcome = _probe_worker(events)
        elif opts.entry == "beat":
            outcome = _probe_beat(events)
        else:
            outcome = _probe_alembic(events, sandbox_root)
    except Exception as exc:  # pragma: no cover - 诊断入口差异
        error_type = type(exc).__name__
        outcome = f"error:{error_type}"
        traceback.print_exc()

    snapshot = _snapshot_config(opts.entry, manifest, sandbox_root)
    config_reads = [e for e in events if e.get("kind") == "config_read"]
    external_effects = [
        e
        for e in events
        if e.get("kind") in {"external_side_effect", "boundary_intercepted"}
    ]
    result = {
        "entry": opts.entry,
        "outcome": outcome,
        "error_type": error_type,
        "events": events,
        "first_config_read": config_reads[0] if config_reads else None,
        "all_config_reads": config_reads,
        "first_external_side_effect": next(
            (e for e in events if e.get("kind") == "external_side_effect"), None
        ),
        "first_boundary_attempt": next(
            (e for e in events if e.get("kind") == "boundary_intercepted"), None
        ),
        "external_effects_and_boundaries": external_effects,
        "snapshot": snapshot,
    }
    Path(opts.result).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
