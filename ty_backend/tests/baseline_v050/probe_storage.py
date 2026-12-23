"""T4 独立虚拟环境探针：真实 SQLite Saver/StoreBackend 与一致性样本。"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import importlib.util
import json
import sqlite3
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypedDict
from unittest.mock import patch

from _guard import install_guard


def _versions() -> dict[str, str | None]:
    names = [
        "langgraph",
        "langgraph-checkpoint",
        "langgraph-checkpoint-postgres",
        "langgraph-checkpoint-sqlite",
        "langgraph-prebuilt",
        "langgraph-sdk",
        "aiosqlite",
        "deepagents",
        "langchain-core",
        "sqlite-vec",
        "meteorjson",
    ]
    out: dict[str, str | None] = {}
    for name in names:
        try:
            out[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            out[name] = None
    return out


async def _saver_probe(workdir: Path) -> dict[str, Any]:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict):
        value: int
        note: str

    def bump(state: State) -> dict[str, Any]:
        return {"value": state["value"] + 1, "note": state.get("note", "") + " saved"}

    builder = StateGraph(State)
    builder.add_node("bump", bump)
    builder.add_edge(START, "bump")
    builder.add_edge("bump", END)

    db_path = workdir / "checkpoints.db"
    cfg_a = {"configurable": {"thread_id": "thread-a"}}
    cfg_b = {"configurable": {"thread_id": "thread-b"}}
    cfg_missing = {"configurable": {"thread_id": "thread-missing"}}
    result: dict[str, Any] = {"db_filename": db_path.name}

    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver:
        await saver.setup()
        graph = builder.compile(checkpointer=saver)
        out_a = await graph.ainvoke({"value": 41, "note": ""}, cfg_a)
        out_b = await graph.ainvoke({"value": 5, "note": "second"}, cfg_b)
        result["run_a"] = out_a
        result["run_b"] = out_b

    result["db_exists_after_close"] = db_path.exists()
    result["db_size_after_close"] = db_path.stat().st_size if db_path.exists() else 0

    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as reopened:
        await reopened.setup()
        graph2 = builder.compile(checkpointer=reopened)
        state_a = await graph2.aget_state(cfg_a)
        state_b = await graph2.aget_state(cfg_b)
        state_missing = await graph2.aget_state(cfg_missing)
        result["reopened_values_a"] = dict(state_a.values)
        result["reopened_values_b"] = dict(state_b.values)
        result["reopened_missing_values"] = dict(state_missing.values)
        result["reopened_has_checkpoint_a"] = bool(state_a.values)
        result["reopened_has_checkpoint_b"] = bool(state_b.values)
        result["reopened_missing_has_checkpoint"] = bool(state_missing.values)
        result["reopened_a_matches_first_run"] = dict(state_a.values) == out_a
        result["reopened_b_matches_first_run"] = dict(state_b.values) == out_b
        result["threads_isolated"] = (
            dict(state_a.values) != dict(state_b.values) and not state_missing.values
        )
    return result


class _RecordingStore:
    """只记录 StoreBackend 实际调用到的 BaseStore 方法名并透传。"""

    _RECORDED = {
        "aget",
        "aput",
        "asearch",
        "abatch",
        "get",
        "put",
        "search",
        "batch",
    }

    def __init__(self, inner: Any, log: list[str]) -> None:
        self._inner = inner
        self._log = log

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name in self._RECORDED:
            import inspect

            if inspect.iscoroutinefunction(attr):

                async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                    self._log.append(name)
                    return await attr(*args, **kwargs)

                return async_wrapper

            def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
                self._log.append(name)
                return attr(*args, **kwargs)

            return sync_wrapper
        return attr


async def _store_probe(workdir: Path, backends_path: Path) -> dict[str, Any]:
    from langgraph.store.sqlite.aio import AsyncSqliteStore

    spec = importlib.util.spec_from_file_location("_v050_ty_backends", backends_path)
    assert spec and spec.loader
    backends = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backends)

    rt_a1 = SimpleNamespace(
        context=SimpleNamespace(search_space_id=101, user_id="user-a")
    )
    rt_b1 = SimpleNamespace(
        context=SimpleNamespace(search_space_id=202, user_id="user-a")
    )
    rt_a2 = SimpleNamespace(
        context=SimpleNamespace(search_space_id=101, user_id="user-b")
    )

    async def op(runtime: Any, coroutine_factory: Any) -> Any:
        with patch("deepagents.backends.store.get_runtime", return_value=runtime):
            return await coroutine_factory()

    db_path = workdir / "memory_store.db"
    calls: dict[str, list[str]] = {}
    log: list[str] = []
    result: dict[str, Any] = {"db_filename": db_path.name}

    async with AsyncSqliteStore.from_conn_string(str(db_path)) as inner:
        await inner.setup()
        recording = _RecordingStore(inner, log)
        backend = backends.build_taiyi_backend(
            include_skills=False, include_memories=True, store=recording
        )
        sb = backend.routes["/memories/"]

        log.clear()
        write_a = await op(
            rt_a1,
            lambda: sb.awrite("/prefs.md", "Prefer concise Chinese bullet points."),
        )
        calls["awrite"] = list(log)
        log.clear()
        read_a = await op(rt_a1, lambda: sb.aread("/prefs.md"))
        calls["aread"] = list(log)
        log.clear()
        grep_a = await op(rt_a1, lambda: sb.agrep("concise"))
        calls["agrep"] = list(log)
        log.clear()
        list_a = await op(rt_a1, lambda: sb.als("/"))
        calls["als"] = list(log)
        read_b_before_write = await op(rt_b1, lambda: sb.aread("/prefs.md"))
        read_a2 = await op(rt_a2, lambda: sb.aread("/prefs.md"))
        grep_b = await op(rt_b1, lambda: sb.agrep("concise"))
        list_a2 = await op(rt_a2, lambda: sb.als("/"))

        write_b = await op(rt_b1, lambda: sb.awrite("/prefs.md", "Space B content"))
        read_a_after_b = await op(rt_a1, lambda: sb.aread("/prefs.md"))
        read_b_after_b = await op(rt_b1, lambda: sb.aread("/prefs.md"))

        def content(res: Any) -> str:
            if getattr(res, "file_data", None):
                return res.file_data.get("content", "")
            return ""

        result["checks"] = {
            "write_ok": write_a.error is None,
            "read_ok": read_a.error is None and "concise Chinese" in content(read_a),
            "edit_not_tested": True,
            "search_grep_ok": grep_a.error is None
            and len(grep_a.matches) == 1
            and "concise" in grep_a.matches[0]["text"],
            "list_ok": list_a.error is None
            and any(e["path"] == "/prefs.md" for e in list_a.entries),
            "space_isolation_before_write": read_b_before_write.error is not None,
            "user_isolation": read_a2.error is not None,
            "grep_space_isolation": grep_b.error is None and not grep_b.matches,
            "list_user_isolation": list_a2.error is None and not list_a2.entries,
            "same_path_space_b_write_ok": write_b.error is None,
            "space_a_keeps_own_value_after_b_write": content(read_a_after_b)
            == "Prefer concise Chinese bullet points.",
            "space_b_reads_own_value": content(read_b_after_b) == "Space B content",
        }
        result["store_calls"] = calls

    async with AsyncSqliteStore.from_conn_string(str(db_path)) as reopened:
        await reopened.setup()
        recording2 = _RecordingStore(reopened, log)
        backend2 = backends.build_taiyi_backend(
            include_skills=False, include_memories=True, store=recording2
        )
        sb2 = backend2.routes["/memories/"]
        read_a_restart = await op(rt_a1, lambda: sb2.aread("/prefs.md"))
        read_b_restart = await op(rt_b1, lambda: sb2.aread("/prefs.md"))
        read_a2_restart = await op(rt_a2, lambda: sb2.aread("/prefs.md"))
        log.clear()
        delete_a = await op(rt_a1, lambda: sb2.adelete("/prefs.md"))
        calls["adelete"] = list(log)
        read_a_deleted = await op(rt_a1, lambda: sb2.aread("/prefs.md"))
        read_b_after_delete = await op(rt_b1, lambda: sb2.aread("/prefs.md"))
        list_a_deleted = await op(rt_a1, lambda: sb2.als("/"))
        result["restart_and_delete_checks"] = {
            "restart_a_persisted": read_a_restart.error is None
            and "concise Chinese" in content(read_a_restart),
            "restart_b_persisted": content(read_b_restart) == "Space B content",
            "restart_a2_isolated": read_a2_restart.error is not None,
            "delete_ok": delete_a.error is None,
            "deleted_a_hidden": read_a_deleted.error is not None,
            "other_space_survives_delete": read_b_after_delete.error is None
            and content(read_b_after_delete) == "Space B content",
            "list_empty_after_delete": list_a_deleted.error is None
            and not list_a_deleted.entries,
        }
    return result


async def _consistency_probe(workdir: Path) -> dict[str, Any]:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.graph import END, START, StateGraph

    class Turn(TypedDict, total=False):
        user_text: str
        tool_result: str
        assistant_text: str

    counter = {"tool_calls": 0}

    def tool_node(state: Turn) -> dict[str, Any]:
        counter["tool_calls"] += 1
        return {
            "tool_result": f"side-effect-double-called-{counter['tool_calls']}",
            "assistant_text": "Recoverable answer from checkpoint",
        }

    builder = StateGraph(Turn)
    builder.add_node("tool", tool_node)
    builder.add_edge(START, "tool")
    builder.add_edge("tool", END)

    saver_db = workdir / "consistency_checkpoints.db"
    business_db = workdir / "business_messages.db"
    cfg = {"configurable": {"thread_id": "chat-42"}}

    async with AsyncSqliteSaver.from_conn_string(str(saver_db)) as saver:
        await saver.setup()
        graph = builder.compile(checkpointer=saver)
        await graph.ainvoke({"user_text": "run tool once"}, cfg)
        snapshot = await graph.aget_state(cfg)
        checkpoint_text = snapshot.values.get("assistant_text")

        # 模拟 persist_chat_turn 的写入事务并在 commit 前注入失败；事务回滚。
        con = sqlite3.connect(str(business_db))
        con.execute(
            "CREATE TABLE IF NOT EXISTS business_messages ("
            "id INTEGER PRIMARY KEY, thread_id INTEGER, role TEXT, content TEXT)"
        )
        commit_failed = False
        try:
            con.execute("BEGIN")
            con.execute(
                "INSERT INTO business_messages(thread_id, role, content) VALUES (?,?,?)",
                (42, "user", "run tool once"),
            )
            con.execute(
                "INSERT INTO business_messages(thread_id, role, content) VALUES (?,?,?)",
                (42, "assistant", checkpoint_text or ""),
            )
            raise RuntimeError("injected message commit failure")
        except RuntimeError:
            commit_failed = True
            con.rollback()
        persisted = con.execute("SELECT count(*) FROM business_messages").fetchone()[0]
        con.close()

        first_tool_count = counter["tool_calls"]
        # 无提示重试会再次执行同一工具节点；这里只使用计数替身，不触达真实副作用。
        await graph.ainvoke({"user_text": "run tool once"}, cfg)
        retry_tool_count = counter["tool_calls"]

    async with AsyncSqliteSaver.from_conn_string(str(saver_db)) as reopened:
        await reopened.setup()
        graph2 = builder.compile(checkpointer=reopened)
        restored = await graph2.aget_state(cfg)
        restored_text = restored.values.get("assistant_text")

    # 仅有历史业务消息、没有任何 checkpoint 的迁移样本。
    history_db = workdir / "history_messages.db"
    history_con = sqlite3.connect(str(history_db))
    history_con.execute(
        "CREATE TABLE IF NOT EXISTS business_messages ("
        "id INTEGER PRIMARY KEY, thread_id INTEGER, role TEXT, content TEXT)"
    )
    history_con.execute(
        "INSERT INTO business_messages(thread_id, role, content) VALUES (7,'user','旧问题')"
    )
    history_con.execute(
        "INSERT INTO business_messages(thread_id, role, content) VALUES (7,'assistant','旧回答文本')"
    )
    history_con.commit()
    history_rows = history_con.execute(
        "SELECT role, content FROM business_messages WHERE thread_id=7 ORDER BY id"
    ).fetchall()
    history_con.close()

    migrated_saver_db = workdir / "history_only_checkpoints.db"
    async with AsyncSqliteSaver.from_conn_string(str(migrated_saver_db)) as saver3:
        await saver3.setup()
        graph3 = builder.compile(checkpointer=saver3)
        history_state = await graph3.aget_state({"configurable": {"thread_id": "7"}})
        history_has_checkpoint = bool(history_state.values)
    before_history_probe = counter["tool_calls"]

    return {
        "commit_failure_injected": commit_failed,
        "business_messages_persisted_after_failure": persisted,
        "tool_double_calls_after_first_run": first_tool_count,
        "tool_double_calls_after_naive_retry": retry_tool_count,
        "naive_retry_duplicated_tool_effect": retry_tool_count > first_tool_count,
        "checkpoint_text_present": bool(checkpoint_text),
        "checkpoint_text": checkpoint_text,
        "reopened_checkpoint_text": restored_text,
        "commit_failure_capabilities": {
            "viewable_from_business_messages": persisted > 0,
            "recoverable_text_from_checkpoint": bool(restored_text),
            "recoverable_execution_without_duplicate": False,
            "note": "业务消息提交失败被当前 persist_chat_turn 吞掉；恢复文本可从 Saver 读取，但禁止无提示续跑/重试。",
        },
        "history_only_migration": {
            "history_rows": [{"role": r, "content": c} for r, c in history_rows],
            "history_viewable": len(history_rows) == 2,
            "history_text_recoverable": any(
                r == "assistant" and c == "旧回答文本" for r, c in history_rows
            ),
            "checkpoint_exists": history_has_checkpoint,
            "execution_recoverable": history_has_checkpoint,
            "tool_calls_triggered_by_history_read": counter["tool_calls"]
            - before_history_probe,
        },
    }


async def _main_async(opts: argparse.Namespace) -> dict[str, Any]:
    workdir = Path(opts.workdir).resolve()
    result: dict[str, Any] = {
        "versions": _versions(),
        "python_version": sys.version.split()[0],
    }
    result["saver"] = await _saver_probe(workdir)
    result["store"] = await _store_probe(workdir, Path(opts.backends_path).resolve())
    result["consistency"] = await _consistency_probe(workdir)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--backends-path", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    events: list[dict[str, Any]] = []
    sys.dont_write_bytecode = True
    # Windows asyncio event loop 在创建时会内部 socketpair 自连；先建立事件循环
    # 再安装审计守卫，确保守卫只拦截探测代码自己的网络访问。
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    install_guard(Path(opts.allowed_root).resolve(), events)
    try:
        result = loop.run_until_complete(_main_async(opts))
    except Exception:
        print(
            "guard_events=" + json.dumps(events, ensure_ascii=False),
            file=sys.stderr,
        )
        raise
    finally:
        loop.close()
        asyncio.set_event_loop(None)
    result["guard_events"] = [e for e in events if e.get("kind") == "guard_blocked"]
    Path(opts.result).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "versions": result["versions"],
                "saver_reopened_a": result["saver"].get("reopened_values_a"),
                "threads_isolated": result["saver"].get("threads_isolated"),
                "store_checks": result["store"].get("checks"),
                "startup_store_calls": result["store"].get("store_calls"),
                "consistency": result["consistency"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
