"""T1.1 tests: slim desktop core dependencies and lazy optional imports."""

from __future__ import annotations

import builtins
import io
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = BACKEND_ROOT / "pyproject.toml"

FORBIDDEN_CORE_PACKAGES = {
    "torch",
    "docling",
    "kokoro",
    "misaki",
    "faster-whisper",
    "unstructured",
    "langchain-unstructured",
    "llama-cloud-services",
    "rerankers",
    "soundfile",
    "numpy",
    "python-ffmpeg",
    "static-ffmpeg",
    "asyncpg",
    "pgvector",
    "psycopg",
    "langgraph-checkpoint-postgres",
    "celery",
    "redis",
}

REQUIRED_CORE_PACKAGES = {
    "fastapi",
    "uvicorn",
    "alembic",
    "aiosqlite",
    "langgraph",
    "langgraph-checkpoint-sqlite",
    "deepagents",
    "pypdf",
    "ebooklib",
    "playwright",
    "python-docx",
}


def _normalize_dep_name(spec: str) -> str:
    head = spec.strip()
    for sep in ("[", ">=", "<=", "==", "~=", "!=", ">", "<", ";", " "):
        if sep in head:
            head = head.split(sep, 1)[0]
    return head.strip().lower().replace("_", "-")


def test_pyproject_core_excludes_heavy_ml_and_server_packages() -> None:
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    project = data["project"]
    core_deps = {_normalize_dep_name(dep) for dep in project["dependencies"]}

    missing_core = REQUIRED_CORE_PACKAGES - core_deps
    assert not missing_core, f"Missing required core dependencies: {sorted(missing_core)}"

    leaked_heavy = FORBIDDEN_CORE_PACKAGES & core_deps
    assert not leaked_heavy, f"Heavy/Server deps still in core: {sorted(leaked_heavy)}"

    extras = project.get("optional-dependencies", {})
    for extra_name in ("server", "ml", "docx", "all"):
        assert extra_name in extras, f"Missing optional-dependencies.{extra_name}"


def test_local_app_imports_without_redis_or_ml_modules(tmp_path: Path) -> None:
    import os

    probe_code = """
import importlib.abc
import sys

BLOCKED = {
    "redis",
    "celery",
    "torch",
    "kokoro",
    "misaki",
    "docling",
    "faster_whisper",
    "unstructured",
    "langchain_unstructured",
    "llama_cloud_services",
    "rerankers",
    "soundfile",
    "ffmpeg",
    "static_ffmpeg",
    "asyncpg",
    "psycopg",
    "psycopg_pool",
    "pgvector",
}


class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        root = fullname.split(".", 1)[0]
        if root in BLOCKED or fullname.startswith(("langgraph.checkpoint.postgres", "langgraph.store.postgres")):
            raise ModuleNotFoundError(f"Blocked optional module: {fullname}", name=root)
        return None


sys.meta_path.insert(0, Blocker())

import app.app  # noqa: F401
import app.services.podcast_activity  # noqa: F401
import app.services.reranker_service  # noqa: F401
import app.agents.podcaster.nodes  # noqa: F401
import app.agents.new_chat.checkpointer  # noqa: F401
import app.agents.new_chat.memory_store  # noqa: F401
import app.infrastructure.local_launcher  # noqa: F401
import scripts.m5_transfer  # noqa: F401
print("SLIM_IMPORTS_OK")
"""
    env = os.environ.copy()
    env.update(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{(tmp_path / 'ty-notebook.db').as_posix()}",
            "DATABASE_CHECKPOINT_PATH": str(tmp_path / "ty-notebook.checkpoints.db"),
            "SECRET_KEY": "slim-import-test-secret-0123456789",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "SLIM_IMPORTS_OK" in proc.stdout


def test_ensure_ffmpeg_missing_static_ffmpeg_raises_clear_chinese_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.config as app_config_mod
    from app.services import local_tools

    monkeypatch.setattr(app_config_mod, "_ffmpeg_ready", False)
    monkeypatch.setattr(app_config_mod, "is_ffmpeg_installed", lambda: False)
    monkeypatch.setattr(local_tools, "resolve_ffmpeg_binary", lambda data_dir=None: (None, "none"))

    real_import = builtins.__import__

    def _block_static_ffmpeg(name, *args, **kwargs):
        if name == "static_ffmpeg" or name.startswith("static_ffmpeg."):
            raise ModuleNotFoundError("No module named 'static_ffmpeg'", name="static_ffmpeg")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_static_ffmpeg)

    with pytest.raises(ValueError) as exc_info:
        app_config_mod.ensure_ffmpeg()

    msg = str(exc_info.value)
    assert "FFmpeg" in msg
    assert "运行与维护" in msg


def test_build_reranker_missing_package_raises_clear_chinese_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import models as config_models

    real_import = builtins.__import__

    def _block_rerankers(name, *args, **kwargs):
        if name == "rerankers" or name.startswith("rerankers."):
            raise ModuleNotFoundError("No module named 'rerankers'", name="rerankers")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_rerankers)

    fake_cfg = SimpleNamespace(
        RERANKERS_ENABLED=True,
        RERANKERS_MODEL_NAME="ms-marco-MiniLM-L-12-v2",
        RERANKERS_MODEL_TYPE="flashrank",
    )
    with pytest.raises(RuntimeError) as exc_info:
        config_models.build_reranker(fake_cfg)

    msg = str(exc_info.value)
    assert "重排" in msg or "rerankers" in msg


@pytest.mark.asyncio
async def test_process_attachment_missing_ml_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import config as app_config
    from app.routes import new_chat_routes

    monkeypatch.setattr(app_config, "STT_SERVICE", "local/base")
    real_import = builtins.__import__

    def _block_stt(name, *args, **kwargs):
        if name in {"faster_whisper", "app.services.stt_service"}:
            raise ModuleNotFoundError("No module named 'faster_whisper'", name="faster_whisper")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_stt)

    upload = UploadFile(filename="clip.mp3", file=io.BytesIO(b"fake-audio"))
    with pytest.raises(HTTPException) as exc_info:
        await new_chat_routes.process_attachment(file=upload, session=None, user=None)

    assert exc_info.value.status_code == 503
    assert "未安装" in str(exc_info.value.detail)
