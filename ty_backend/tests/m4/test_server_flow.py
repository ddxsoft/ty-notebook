"""T8 Server: run the shared business scenario on an isolated PostgreSQL."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

from tests.m4 import business_flow


def test_server_business_flow(tmp_path):
    url = os.environ.get("M4_TEST_PG_URL", "").strip()
    if not url or urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("M4_TEST_PG_URL must point to a dedicated loopback PostgreSQL")
    env = os.environ.copy()
    env.update(
        APP_PROFILE="server",
        DATABASE_URL=url,
        AUTH_TYPE="JWT",
        SECRET_KEY="m4-server-flow-secret",
        DEV_AUTO_USER="FALSE",
        ZENKB_ENABLED="FALSE",
        LONG_TERM_MEMORY_ENABLED="FALSE",
        OPENAI_EMBEDDING_DIMENSION="768",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    cwd = os.path.dirname(
        os.path.dirname(os.path.dirname(business_flow.__file__))
    )
    migrated = subprocess.run(
        [sys.executable, "-m", "app.infrastructure.database.migrate", "init"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert migrated.returncode == 0, migrated.stderr[-2500:]
    code = (
        "import asyncio, json, sys\n"
        "if sys.platform == 'win32': asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from tests.m4.business_flow import exercise_business_flow\n"
        f"result = asyncio.run(exercise_business_flow({{'sample_path': {str(tmp_path / 'sample.md')!r}, 'export_dir': {str(tmp_path / 'exports')!r}}}))\n"
        "print('FLOW_RESULT=' + json.dumps(result, ensure_ascii=False))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    line = next(
        row
        for row in reversed(result.stdout.splitlines())
        if row.startswith("FLOW_RESULT=")
    )
    flow = json.loads(line.removeprefix("FLOW_RESULT="))
    assert flow["bookmark_after"] == flow["bookmark_before"]
    assert flow["published_bookmark_after"] == flow["published_bookmark_before"]
    assert flow["source_locator"] == flow["excerpt_locator"]
    assert flow["approved_version"] == flow["old_version"] + 1
    assert flow["published_count"] == 1
    assert flow["provider_calls"] == 1
    assert flow["export_files"] == 1
    assert flow["saved_translation"] == "人工改写译文"
    assert flow["unauthorized_status"] == 403
    assert flow["cross_read_status"] == 403
