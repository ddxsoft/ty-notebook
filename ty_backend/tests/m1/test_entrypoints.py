"""M1/T3：入口统一引导，导入期不得初始化模型、建目录或连接数据库。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env, run_script

BASELINE_TOOLS = Path(__file__).parent.parent / "baseline_v050"

LOCAL_ENV = """APP_PROFILE=local
DATABASE_URL=sqlite+aiosqlite:///./data/ty-notebook.db
AUTH_TYPE=JWT
SECRET_KEY=m1-synthetic-secret
EMBEDDING_MODEL=synthetic://m1-local-embedding
DEV_AUTO_USER=FALSE
"""

SERVER_ENV = """APP_PROFILE=server
DATABASE_URL=postgresql+asyncpg://m1user:m1pass@m1.invalid:5432/m1db
AUTH_TYPE=JWT
SECRET_KEY=m1-synthetic-secret
EMBEDDING_MODEL=synthetic://m1-server-embedding
DEV_AUTO_USER=FALSE
"""

LOCAL_NO_MODEL_ENV = """APP_PROFILE=local
DATABASE_URL=sqlite+aiosqlite:///./data/ty-notebook.db
AUTH_TYPE=JWT
SECRET_KEY=m1-synthetic-secret
DEV_AUTO_USER=FALSE
"""


def _env_for(sandbox: Path, tmp_path: Path) -> dict[str, str]:
    fake_bin = sandbox / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    (fake_bin / "ffmpeg.exe").write_bytes(b"")
    path = os.pathsep.join(
        [
            str(fake_bin),
            str(Path(os.environ.get("SYSTEMROOT", "C:\\Windows")) / "System32"),
        ]
    )
    return build_isolated_env(tmp_path / "envroot", extra={"PATH": path})


def _run_entry(
    sandbox: Path,
    tmp_path: Path,
    *,
    entry: str,
    cwd: Path | None = None,
) -> dict:
    result_path = tmp_path / f"result_{entry}_{(cwd or sandbox).name}.json"
    result = run_script(
        sys.executable,
        Path(__file__).with_name("_entry_probe.py"),
        args=[
            "--entry",
            entry,
            "--sandbox-root",
            str(sandbox),
            "--allowed-root",
            str(tmp_path),
            "--tools-path",
            str(BASELINE_TOOLS),
            "--result",
            str(result_path),
        ],
        env=_env_for(sandbox, tmp_path),
        cwd=cwd or sandbox,
        timeout=180,
    )
    assert result.returncode == 0, (entry, result.stderr[-3000:])
    return json.loads(result_path.read_text(encoding="utf-8"))


def _sandbox_with(sandbox: Path, content: str) -> Path:
    (sandbox / ".env").write_text(content, encoding="utf-8")
    return sandbox


@pytest.mark.parametrize("entry", ["api", "config"])
def test_local_entry_loads_no_models_and_reads_one_env_file(
    sandbox: Path, tmp_path: Path, entry: str
) -> None:
    _sandbox_with(sandbox, LOCAL_ENV)

    data = _run_entry(sandbox, tmp_path, entry=entry)

    assert data["error_type"] is None, data
    assert data["outcome"] == "ok", data
    assert data["profile"] == "local"
    assert data["target"].startswith("local:ty-notebook.db")
    assert [item["path"] for item in data["config_reads"]] == [".env"]
    assert data["external_side_effects"] == []
    assert not (sandbox / "data").exists()

    if entry == "api":
        assert [e["name"] for e in data["boundaries"]] == ["server_run"]
        assert len(data["engines"]) == 1
        assert data["engines"][0]["target"].startswith("sqlite+aiosqlite:")
        assert data["connect_attempts"] == []


@pytest.mark.parametrize("mode", ["root", "nested"])
def test_all_entries_agree_on_one_target(
    sandbox: Path, tmp_path: Path, mode: str
) -> None:
    _sandbox_with(sandbox, SERVER_ENV)
    nested = tmp_path / "nested 目录"
    nested.mkdir()
    cwd = sandbox if mode == "root" else nested

    results = {
        entry: _run_entry(sandbox, tmp_path, entry=entry, cwd=cwd)
        for entry in ("api", "worker", "beat", "alembic", "config")
    }

    targets = {entry: data["target"] for entry, data in results.items()}
    assert len(set(targets.values())) == 1, targets
    assert targets["api"].startswith("server:m1.invalid:5432/m1db")
    for entry, data in results.items():
        names = {effect["name"] for effect in data["external_side_effects"]}
        # Server 的两列向量维度仍来自嵌入配置；目前只有导入 app.db 的入口
        # 会求值维度（T4 改为配置维度后应降为零）。分块器、重排器与
        # FFmpeg 一律不得在导入期初始化。
        assert names <= {"model_init"}, (entry, names)
        if entry not in {"api", "alembic"}:
            assert names == set(), (entry, names)
        assert [item["path"] for item in data["config_reads"]] == [".env"], entry

    # Alembic 使用解析后的 URL，而不是 alembic.ini 里的默认连接串。
    alembic = results["alembic"]
    assert alembic["outcome"].startswith(("blocked_or_error", "error")), alembic
    assert len(alembic["engines"]) == 1
    assert alembic["engines"][0]["target"].startswith("postgresql+asyncpg:")
    # 连接在真正触达数据库之前被拦截（事件钩子或审计守卫）。
    assert alembic["connect_attempts"] or alembic["guard_blocks"], alembic


def test_conflicting_profile_exits_nonzero_before_side_effects(
    sandbox: Path, tmp_path: Path
) -> None:
    _sandbox_with(
        sandbox,
        "APP_PROFILE=local\n"
        "DATABASE_URL=postgresql+asyncpg://m1user:m1pass@m1.invalid:5432/m1db\n"
        "AUTH_TYPE=JWT\n"
        "SECRET_KEY=m1-synthetic-secret\n",
    )

    result = run_script(
        sys.executable,
        sandbox / "main.py",
        env=_env_for(sandbox, tmp_path),
        cwd=sandbox,
        timeout=120,
    )

    assert result.returncode != 0
    assert "APP_PROFILE" in result.stderr or "DATABASE_URL" in result.stderr
    assert "m1pass" not in result.stderr
    assert not (sandbox / "data").exists()
    assert list(sandbox.glob("**/*.db")) == []
    assert "model" not in result.stderr.lower()


def test_local_import_without_embedding_model_succeeds(
    sandbox: Path, tmp_path: Path
) -> None:
    _sandbox_with(sandbox, LOCAL_NO_MODEL_ENV)
    probe = sandbox / "local_import.py"
    probe.write_text(
        "import json\n"
        "from app.config import config\n"
        "result = {\n"
        "    'profile': config.APP_PROFILE,\n"
        "    'model_error': None,\n"
        "}\n"
        "try:\n"
        "    config.embedding_model_instance\n"
        "except Exception as exc:\n"
        "    result['model_error'] = type(exc).__name__\n"
        "print(json.dumps(result))\n",
        encoding="utf-8",
    )

    result = run_script(
        sys.executable,
        probe,
        env=_env_for(sandbox, tmp_path),
        cwd=sandbox,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["profile"] == "local"
    assert payload["model_error"] == "ValueError"


def test_selected_env_file_is_the_only_configuration_source(
    sandbox: Path, tmp_path: Path
) -> None:
    _sandbox_with(sandbox, LOCAL_ENV)
    (sandbox / ".env.server.example").write_text(SERVER_ENV, encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / ".env").write_text(SERVER_ENV, encoding="utf-8")

    data = _run_entry(sandbox, tmp_path, entry="config", cwd=nested)

    assert data["profile"] == "local"
    assert [item["path"] for item in data["config_reads"]] == [".env"]
    assert data["target"].startswith("local:")


def test_bootstrap_is_reused_and_revalidates_required(
    sandbox: Path, tmp_path: Path
) -> None:
    _sandbox_with(sandbox, LOCAL_ENV)
    probe = sandbox / "bootstrap_reuse.py"
    probe.write_text(
        "import json\n"
        "from app.bootstrap import bootstrap, current_settings\n"
        "first = bootstrap()\n"
        "second = bootstrap()\n"
        "server_error = None\n"
        "try:\n"
        "    bootstrap(required='server')\n"
        "except Exception as exc:\n"
        "    server_error = type(exc).__name__\n"
        "print(json.dumps({\n"
        "    'same_object': first is second,\n"
        "    'cached': current_settings() is first,\n"
        "    'server_error': server_error,\n"
        "    'profile': first.profile,\n"
        "}))\n",
        encoding="utf-8",
    )

    result = run_script(
        sys.executable,
        probe,
        env=_env_for(sandbox, tmp_path),
        cwd=sandbox,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["same_object"] is True
    assert payload["cached"] is True
    assert payload["server_error"] == "DatabaseSettingsError"
    assert payload["profile"] == "local"


def test_worker_and_beat_do_not_create_engines_at_import(
    sandbox: Path, tmp_path: Path
) -> None:
    _sandbox_with(sandbox, LOCAL_ENV)

    worker = _run_entry(sandbox, tmp_path, entry="worker")
    beat = _run_entry(sandbox, tmp_path, entry="beat")

    for name, data in (("worker", worker), ("beat", beat)):
        assert data["error_type"] is None, (name, data)
        assert data["external_side_effects"] == [], name
        assert data["target"].startswith("local:"), name
        assert data["engines"] == [], name
    assert not (sandbox / "data").exists()
    assert BACKEND_ROOT.name == "ty_backend"


def _install_chonkie(monkeypatch: pytest.MonkeyPatch, *, code_import_error: bool):
    import types

    calls: list[tuple[str, int]] = []

    class RecursiveChunker:
        def __init__(self, *args, **kwargs) -> None:
            calls.append(("recursive", kwargs["chunk_size"]))

    class CodeChunker:
        def __init__(self, *args, **kwargs) -> None:
            if code_import_error:
                raise ImportError("code chunker dependency missing")
            calls.append(("code", kwargs["chunk_size"]))

    module = types.ModuleType("chonkie")
    module.RecursiveChunker = RecursiveChunker
    module.CodeChunker = CodeChunker
    monkeypatch.setitem(sys.modules, "chonkie", module)
    return calls


def test_local_chunkers_independently_default_to_512(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import models

    calls = _install_chonkie(monkeypatch, code_import_error=False)

    chunker, code_chunker = models.build_chunkers(None)

    assert calls == [("recursive", 512), ("code", 512)]
    assert isinstance(chunker, __import__("chonkie").RecursiveChunker)
    assert isinstance(code_chunker, __import__("chonkie").CodeChunker)


def test_chunkers_follow_model_limit_and_keep_code_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import models

    calls = _install_chonkie(monkeypatch, code_import_error=True)

    class Model:
        max_seq_length = 1024

    with pytest.warns(UserWarning, match="CodeChunker"):
        chunker, code_chunker = models.build_chunkers(Model())

    assert calls == [("recursive", 1024), ("recursive", 1024)]
    assert isinstance(chunker, type(code_chunker))
