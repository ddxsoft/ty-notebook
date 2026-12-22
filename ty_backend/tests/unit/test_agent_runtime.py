"""End-to-end M1 runtime verification tests (no external LLM/DB required)."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agents.new_chat.chat_deepagent import create_taiyi_deep_agent
from app.agents.new_chat.context import TaiyiContext
from app.tasks.chat.stream_new_chat import extract_todos_from_deepagents


class ToolAwareFakeChatModel(GenericFakeChatModel):
    """Fake chat model supporting bind_tools for DeepAgent runtime tests."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.asyncio
async def test_single_compiled_agent_isolates_spaces_and_runs_parallel_tools():
    opened_sessions: list[tuple[int, object]] = []

    @asynccontextmanager
    async def make_session():
        sess = object()
        await asyncio.sleep(0.01)
        yield sess

    async def fake_search_async(*, query, search_space_id, db_session, **kwargs):
        opened_sessions.append((search_space_id, db_session))
        return f"<doc space='{search_space_id}'>{query}</doc>"

    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_knowledge_base",
                            "args": {"query": "alpha"},
                            "id": "call_1",
                        },
                        {
                            "name": "search_knowledge_base",
                            "args": {"query": "beta"},
                            "id": "call_2",
                        },
                        {
                            "name": "search_knowledge_base",
                            "args": {"query": "gamma"},
                            "id": "call_3",
                        },
                    ],
                ),
                AIMessage(content="Space 1 done."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_knowledge_base",
                            "args": {"query": "delta"},
                            "id": "call_4",
                        }
                    ],
                ),
                AIMessage(content="Space 2 done."),
            ]
        )
    )

    agent = create_taiyi_deep_agent(
        llm=fake_llm,
        checkpointer=MemorySaver(),
        enabled_tools=["search_knowledge_base"],
    )

    ctx_1 = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=make_session,
    )
    ctx_2 = TaiyiContext(
        search_space_id=2,
        user_id="u2",
        thread_id="t2",
        session_maker=make_session,
    )

    with patch(
        "app.agents.new_chat.tools.knowledge_base.search_knowledge_base_async",
        side_effect=fake_search_async,
    ):
        res_1 = await agent.ainvoke(
            {"messages": [HumanMessage(content="Search space 1")]},
            config={"configurable": {"thread_id": "t1"}},
            context=ctx_1,
        )
        res_2 = await agent.ainvoke(
            {"messages": [HumanMessage(content="Search space 2")]},
            config={"configurable": {"thread_id": "t2"}},
            context=ctx_2,
        )

    assert res_1["messages"][-1].content == "Space 1 done."
    assert res_2["messages"][-1].content == "Space 2 done."
    assert [s for s, _ in opened_sessions] == [1, 1, 1, 2]
    assert len({id(sess) for _, sess in opened_sessions}) == 4


@pytest.mark.asyncio
async def test_state_backend_never_writes_to_host_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {
                                "file_path": "/m1_isolation_probe.txt",
                                "content": "virtual only",
                            },
                            "id": "call_write",
                        }
                    ],
                ),
                AIMessage(content="Written virtually."),
            ]
        )
    )

    agent = create_taiyi_deep_agent(
        llm=fake_llm,
        checkpointer=MemorySaver(),
        enabled_tools=[],
    )
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t-fs",
        session_maker=None,
    )

    res = await agent.ainvoke(
        {"messages": [HumanMessage(content="Write a scratch file")]},
        config={"configurable": {"thread_id": "t-fs"}},
        context=ctx,
    )

    assert res["messages"][-1].content == "Written virtually."
    assert not (tmp_path / "m1_isolation_probe.txt").exists()
    assert not Path("/m1_isolation_probe.txt").exists()


@pytest.mark.asyncio
async def test_todo_list_middleware_remains_compatible_with_stream_extractor():
    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_todos",
                            "args": {
                                "todos": [
                                    {"content": "Step A", "status": "in_progress"},
                                    {"content": "Step B", "status": "pending"},
                                ]
                            },
                            "id": "call_todo",
                        }
                    ],
                ),
                AIMessage(content="Plan ready."),
            ]
        )
    )

    agent = create_taiyi_deep_agent(
        llm=fake_llm,
        checkpointer=MemorySaver(),
        enabled_tools=[],
    )
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t-todo",
        session_maker=None,
    )

    res = await agent.ainvoke(
        {"messages": [HumanMessage(content="Make a plan")]},
        config={"configurable": {"thread_id": "t-todo"}},
        context=ctx,
    )

    extracted = extract_todos_from_deepagents(res)
    assert len(extracted["todos"]) == 2
    assert extracted["todos"][0]["content"] == "Step A"
