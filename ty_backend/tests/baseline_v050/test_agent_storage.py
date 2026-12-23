"""T4 SQLite Saver / 可选记忆探针：独立虚拟环境与真实状态恢复。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.baseline_v050._isolation import (
    BACKEND_ROOT,
    BASE_DIR,
    REPO_ROOT,
    build_isolated_env,
    run_script,
)

PINNED_PACKAGES = [
    "langgraph==1.3.5",
    "langgraph-checkpoint==4.4.1",
    "langgraph-checkpoint-sqlite==3.2.0",
    "aiosqlite==0.21.0",
    "deepagents==0.7.54",
    "langchain-core==1.9.6",
]


def _saver_python(tmp_path_factory: pytest.TempPathFactory) -> Path:
    env_python = os.environ.get("V050_SAVER_PYTHON")
    if env_python and Path(env_python).exists():
        return Path(env_python)
    # 本地 M0 运行准备的临时独立环境（不写入仓库，最后由验证记录说明路径）。
    prepared = (
        REPO_ROOT / ".tmp-baseline-v050" / "saver-venv" / "Scripts" / "python.exe"
    )
    if prepared.exists():
        return prepared
    prepared_posix = REPO_ROOT / ".tmp-baseline-v050" / "saver-venv" / "bin" / "python"
    if prepared_posix.exists():
        return prepared_posix
    # 无预置环境时在 pytest 临时目录真正创建独立 venv 并安装固定版本。
    base_python = getattr(sys, "_base_executable", None) or str(
        Path(sys.base_prefix) / ("python.exe" if os.name == "nt" else "bin/python")
    )
    venv_dir = tmp_path_factory.mktemp("saver_venv")
    venv_python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    try:
        subprocess.run(
            [base_python, "-m", "venv", str(venv_dir)],
            check=True,
            timeout=120,
            capture_output=True,
        )
        install_env = dict(os.environ)
        # 仅依赖解析子进程继承代理/索引设置；探测脚本本身仍使用隔离环境。
        subprocess.run(
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "-q",
                "--disable-pip-version-check",
                "--index-url",
                os.environ.get(
                    "V050_PIP_INDEX_URL", "https://pypi.tuna.tsinghua.edu.cn/simple"
                ),
                *PINNED_PACKAGES,
            ],
            check=True,
            timeout=300,
            capture_output=True,
            env=install_env,
        )
    except Exception as exc:  # pragma: no cover - 环境依赖路径
        pytest.skip(f"独立 SQLite Saver 依赖求解未完成（T4 待定）: {exc}")
    return venv_python


@pytest.fixture(scope="module")
def storage_result(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict:
    python_exe = _saver_python(tmp_path_factory)
    # 说明：当前 Windows 沙箱拒绝独立 saver-venv 子进程写入系统 pytest tmp_path；
    # T4 探针使用仓库根下未跟踪的 .tmp-baseline-v050 临时目录，测试结束立即删除。
    # 这不是业务数据目录，也不读取真实配置；PG/SQLite 业务探针仍使用 tmp_path。
    base_tmp = REPO_ROOT / ".tmp-baseline-v050"
    base_tmp.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="storage_probe_", dir=str(base_tmp)))
    try:
        result_path = workdir / "storage_result.json"
        env = build_isolated_env(workdir / "envroot")
        completed = run_script(
            python_exe,
            BASE_DIR / "probe_storage.py",
            args=[
                "--workdir",
                str(workdir),
                "--allowed-root",
                str(workdir),
                "--backends-path",
                str(BACKEND_ROOT / "app" / "agents" / "new_chat" / "backends.py"),
                "--result",
                str(result_path),
            ],
            env=env,
            cwd=workdir,
            timeout=180,
        )
        assert completed.returncode == 0, (
            completed.stdout[-3000:] + "\n" + completed.stderr[-6000:]
        )
        return json.loads(result_path.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_sqlite_saver_versions_and_real_state_restore(storage_result: dict) -> None:
    data = storage_result
    versions = data["versions"]
    assert versions["langgraph"] == "1.3.5"
    assert versions["langgraph-checkpoint"] == "4.4.1"
    assert versions["langgraph-checkpoint-sqlite"] == "3.2.0"
    assert versions["aiosqlite"] == "0.21.0"
    assert versions["deepagents"] == "0.7.54"
    assert versions["langchain-core"] == "1.9.6"
    assert versions["sqlite-vec"] == "0.1.9"
    assert versions["meteorjson"] == "3.13.0"

    saver = data["saver"]
    assert saver["db_exists_after_close"] is True
    assert saver["db_size_after_close"] > 0
    assert saver["reopened_has_checkpoint_a"] is True
    assert saver["reopened_has_checkpoint_b"] is True
    assert saver["reopened_missing_has_checkpoint"] is False
    assert saver["reopened_values_a"] == {"value": 42, "note": " saved"}
    assert saver["reopened_values_b"] == {"value": 6, "note": "second saved"}
    assert saver["reopened_a_matches_first_run"] is True
    assert saver["reopened_b_matches_first_run"] is True
    assert saver["threads_isolated"] is True

    # 与现有 uv.lock 对比（只读，不修改锁文件）。
    lock_text = (BACKEND_ROOT / "uv.lock").read_text(encoding="utf-8")
    lock_packages = {}
    for block in lock_text.split("[[package]]"):
        name_match = re.search(r'^name = "([^"]+)"', block, re.M)
        version_match = re.search(r'^version = "([^"]+)"', block, re.M)
        if name_match and version_match:
            lock_packages[name_match.group(1)] = version_match.group(1)
    assert "langgraph" in lock_packages
    for name in (
        "langgraph",
        "langgraph-checkpoint",
        "aiosqlite",
        "deepagents",
        "langchain-core",
        "meteorjson",
    ):
        assert name in lock_packages
        assert versions[name] == lock_packages[name], (
            name,
            versions[name],
            lock_packages[name],
        )
    assert "langgraph-checkpoint-sqlite" not in lock_packages
    assert "sqlite-vec" not in lock_packages


def test_store_backend_real_sqlite_store_isolation_and_restart(
    storage_result: dict,
) -> None:
    store = storage_result["store"]
    checks = store["checks"]
    for key in (
        "write_ok",
        "read_ok",
        "search_grep_ok",
        "list_ok",
        "space_isolation_before_write",
        "user_isolation",
        "grep_space_isolation",
        "list_user_isolation",
        "same_path_space_b_write_ok",
        "space_a_keeps_own_value_after_b_write",
        "space_b_reads_own_value",
    ):
        assert checks[key] is True, (key, checks)
    restart = store["restart_and_delete_checks"]
    for key in (
        "restart_a_persisted",
        "restart_b_persisted",
        "restart_a2_isolated",
        "delete_ok",
        "deleted_a_hidden",
        "other_space_survives_delete",
        "list_empty_after_delete",
    ):
        assert restart[key] is True, (key, restart)

    calls = store["store_calls"]
    assert calls["awrite"] == ["aget", "aput"]
    assert calls["aread"] == ["aget"]
    assert "search" in calls["agrep"]
    assert "search" in calls["als"]
    assert calls["adelete"] == ["asearch", "abatch"]
    used = {name for names in calls.values() for name in names}
    # StoreBackend 实际调用到的同步/异步 BaseStore 接口都能由 AsyncSqliteStore 实现。
    assert {"aget", "aput", "asearch", "abatch", "search"} <= used
    assert storage_result["guard_events"] == []


def test_message_commit_failure_and_history_only_migration(
    storage_result: dict,
) -> None:
    consistency = storage_result["consistency"]
    assert consistency["commit_failure_injected"] is True
    assert consistency["business_messages_persisted_after_failure"] == 0
    assert consistency["tool_double_calls_after_first_run"] == 1
    assert consistency["tool_double_calls_after_naive_retry"] == 2
    assert consistency["naive_retry_duplicated_tool_effect"] is True
    assert consistency["checkpoint_text_present"] is True
    assert (
        consistency["reopened_checkpoint_text"] == "Recoverable answer from checkpoint"
    )
    capabilities = consistency["commit_failure_capabilities"]
    assert capabilities["viewable_from_business_messages"] is False
    assert capabilities["recoverable_text_from_checkpoint"] is True
    assert capabilities["recoverable_execution_without_duplicate"] is False

    history = consistency["history_only_migration"]
    assert history["history_viewable"] is True
    assert history["history_text_recoverable"] is True
    assert history["checkpoint_exists"] is False
    assert history["execution_recoverable"] is False
    assert history["tool_calls_triggered_by_history_read"] == 0

    # 当前生产代码仍把提交失败吞成 warning，且直接用字符串 chat_id 作 Saver 键。
    source = (BACKEND_ROOT / "app" / "tasks" / "chat" / "stream_new_chat.py").read_text(
        encoding="utf-8"
    )
    start = source.index("async def persist_chat_turn")
    end = source.index("async def stream_new_chat", start)
    snippet = source[start:end]
    assert "except Exception:" in snippet
    assert "logger.warning(" in snippet
    assert "raise" not in snippet
    assert '"thread_id": str(chat_id)' in source
    assert "thread_id=str(chat_id)" in source

    routes_source = (BACKEND_ROOT / "app" / "routes" / "new_chat_routes.py").read_text(
        encoding="utf-8"
    )
    delete_start = routes_source.index("async def delete_thread")
    delete_end = routes_source.index("async def append_message", delete_start)
    delete_snippet = routes_source[delete_start:delete_end]
    assert "await session.delete(db_thread)" in delete_snippet
    # 删除业务行处没有清理 Saver checkpoint 的调用（M1/M2 修复项）。
    assert "checkpoint" not in delete_snippet.lower()
