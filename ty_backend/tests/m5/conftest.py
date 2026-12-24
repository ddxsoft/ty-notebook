"""M5 测试夹具：一次性 PostgreSQL + 共享迁移样本。"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT
from tests.m5.support import server_env


def _run(command: list[str], env: dict[str, str], timeout: int = 300) -> str:
    result = subprocess.run(
        command,
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"{' '.join(command[:4])} failed ({result.returncode})\n"
            f"{result.stdout[-2000:]}\n{result.stderr[-3000:]}"
        )
    return result.stdout


@pytest.fixture(scope="session")
def m5_source(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """启动一次性 pgvector PostgreSQL，迁移到当前 head 并写入共享样本。"""
    from tests.m4.live_stack import postgres_container

    root = tmp_path_factory.mktemp("m5-source")
    files = root / "files"
    files.mkdir()
    sandbox = root / "process-env"
    with postgres_container(root) as url:
        env = server_env(url, sandbox)
        _run(
            [
                sys.executable,
                "-B",
                "-m",
                "app.infrastructure.database.migrate",
                "init",
            ],
            env,
        )
        output = _run(
            [
                sys.executable,
                "-B",
                "-c",
                f"from tests.m5._seed import main\nmain({str(files)!r})\n",
            ],
            env,
        )
        line = next(
            (
                row
                for row in reversed(output.splitlines())
                if row.startswith("M5_SEED=")
            ),
            None,
        )
        if line is None:
            raise AssertionError(f"种子脚本没有返回标识：{output[-2000:]}")
        seed = json.loads(line.removeprefix("M5_SEED="))
        yield {
            "url": url,
            "root": root,
            "files": files,
            "exports": files / "exports",
            "sandbox": sandbox,
            "env": env,
            "ids": seed,
        }
