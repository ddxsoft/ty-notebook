import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.m1.conftest import sandbox as sandbox
from tests.m1.test_local import _env


@pytest.fixture
def probe(sandbox, tmp_path):  # noqa: F811
    shutil.copy2(Path(__file__).with_name("seed_data.py"), sandbox)
    env = _env(tmp_path)
    env.pop("EMBEDDING_MODEL")
    env.pop("PYTHONDONTWRITEBYTECODE")
    env.update(
        LONG_TERM_MEMORY_ENABLED="FALSE",
        ZENKB_ENABLED="FALSE",
        ZENKB_BASE_URL="http://127.0.0.1:1",
        ZENKB_API_TOKEN="synthetic",
    )

    def run(*args, **extra):
        result = subprocess.run(
            [sys.executable, "-s", *args],
            cwd=sandbox,
            env=env | extra,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run("-m", "app.infrastructure.database.migrate", "init")

    def execute(code, *, new_pair=False, **extra):
        if new_pair:
            second = tmp_path / "second" / "chat.db"
            extra["DATABASE_URL"] = f"sqlite+aiosqlite:///{second.as_posix()}"
            run("-m", "app.infrastructure.database.migrate", "init", **extra)
        return run(
            "-c",
            Path(__file__).with_name("probe_runtime.py").read_text(encoding="utf8")
            + "\n"
            + "import asyncio\n"
            + code,
            **extra,
        )

    return execute
