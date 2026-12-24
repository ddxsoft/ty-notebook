import shutil
import subprocess
import sys

from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env


def test_agent_units(sandbox):
    names = [
        "checkpointer",
        "memory_store",
        "skills_and_backends",
        "deepagent_factory",
        "agent_runtime",
    ]
    paths = []
    for name in names:
        src = BACKEND_ROOT / "tests" / "unit" / f"test_{name}.py"
        shutil.copy2(src, sandbox / src.name)
        paths.append(src.name)
    env = build_isolated_env(
        sandbox,
        extra={
            "APP_PROFILE": "server",
            "DATABASE_URL": "postgresql+asyncpg://test:test@127.0.0.1:1/test",
            "AUTH_TYPE": "JWT",
            "SECRET_KEY": "test-only",
            "EMBEDDING_MODEL": "synthetic://m2",
            "OPENAI_EMBEDDING_DIMENSION": "768",
            "DEV_AUTO_USER": "FALSE",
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
        timeout=240,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout)
