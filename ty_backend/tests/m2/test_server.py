import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.m1.pg_guard import verify_target
from tests.m1.test_contract import _env, _migrate


def test_server(sandbox):
    assert os.environ.get("M1_TEST_PROFILE") == "server"
    env = _env()
    verify_target(env["DATABASE_URL"], env)
    result = _migrate("init", env=env)
    assert result.returncode == 0, result.stderr
    root = Path(__file__).parent
    shutil.copy2(root / "seed_data.py", sandbox)
    code = """import asyncio
import sys
if sys.platform=="win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from app.bootstrap import bootstrap
bootstrap("server")
""" + (root / "chat_probe.py").read_text(encoding="utf8")
    for turn in ("1", "2"):
        result = subprocess.run(
            [sys.executable, "-s", "-c", code],
            cwd=sandbox,
            env=env
            | {
                "TURN": turn,
                "LONG_TERM_MEMORY_ENABLED": "FALSE" if turn == "1" else "TRUE",
            },
            capture_output=True,
            text=True,
            encoding="utf8",
            timeout=240,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        print(result.stdout)
