"""T7: reuse the existing ZenKB scope/client/history suite under Local isolation."""

from __future__ import annotations

import shutil
import subprocess
import sys

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env


def test_zenkb_scope_and_history(sandbox, tmp_path) -> None:
    names = [
        "test_zenkb_config_and_space_schema.py",
        "test_zenkb_scope.py",
        "test_zenkb_client.py",
        "test_zenkb_tools.py",
        "test_zenkb_documents.py",
        "test_zenkb_routes.py",
        "test_zenkb_middleware.py",
        "test_zenkb_stream_events.py",
        "test_zenkb_subagent.py",
        "test_m2_zenkb_e2e.py",
    ]
    paths = []
    for name in names:
        src = BACKEND_ROOT / "tests" / "unit" / name
        shutil.copy2(src, sandbox / name)
        paths.append(name)
    env = build_isolated_env(
        sandbox,
        extra={
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{(tmp_path / 'unit.db').as_posix()}",
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "m3-zenkb-test",
            "DEV_AUTO_USER": "FALSE",
            "ZENKB_ENABLED": "FALSE",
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
            *paths,
        ],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert " passed" in result.stdout and " failed" not in result.stdout
