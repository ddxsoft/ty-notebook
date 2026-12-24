"""T8: run the original Local M2 regression files with isolated configuration."""

from __future__ import annotations

import shutil
import subprocess
import sys

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env


def test_original_m2_local_regressions(sandbox, tmp_path) -> None:
    env = build_isolated_env(
        sandbox,
        extra={
            "M1_TEST_PROFILE": "local",
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{(tmp_path / 'regression.db').as_posix()}",
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "m3-regression",
            "DEV_AUTO_USER": "FALSE",
            "ZENKB_ENABLED": "FALSE",
        },
    )
    env["PATH"] = str(BACKEND_ROOT / ".venv" / "Scripts")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/m2",
            "-q",
            "--tb=short",
            "--ignore=tests/m2/test_server.py",
            "-p",
            "no:cacheprovider",
        ],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=480,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout and " failed" not in result.stdout


def test_original_server_profile_zenkb_regressions(sandbox, tmp_path) -> None:
    names = [
        *(
            path.name
            for path in (BACKEND_ROOT / "tests" / "unit").glob("test_zenkb_*.py")
        ),
        "test_m2_zenkb_e2e.py",
        "test_m2_stream_zenkb_events.py",
        "test_m4_deepagent_e2e.py",
        "test_zenkb_stream.py",
    ]
    paths = []
    for name in names:
        folder = (
            "integration"
            if name in {"test_m4_deepagent_e2e.py", "test_zenkb_stream.py"}
            else "unit"
        )
        shutil.copy2(BACKEND_ROOT / "tests" / folder / name, sandbox / name)
        paths.append(name)
    env = build_isolated_env(
        sandbox,
        extra={
            "M1_TEST_PROFILE": "server",
            "APP_PROFILE": "server",
            "DATABASE_URL": "postgresql+asyncpg://test:test@127.0.0.1:1/test",
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "m3-server-regression",
            "DEV_AUTO_USER": "FALSE",
            "OPENAI_EMBEDDING_DIMENSION": "768",
            "ZENKB_ENABLED": "TRUE",
        },
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            "-o",
            "asyncio_mode=auto",
            "-p",
            "no:cacheprovider",
            *paths,
        ],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=420,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout and " failed" not in result.stdout
