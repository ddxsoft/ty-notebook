"""Unit tests verifying ToolRuntime injection and concurrent DB session isolation."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.tools.knowledge_base import create_search_knowledge_base_tool
from app.agents.new_chat.tools.podcast import create_generate_podcast_tool
from app.agents.new_chat.tools.registry import build_tools


def test_build_tools_requires_no_per_request_dependencies():
    tools = build_tools()
    tool_names = {t.name for t in tools}
    assert {
        "search_knowledge_base",
        "generate_podcast",
        "link_preview",
        "display_image",
        "scrape_webpage",
    }.issubset(tool_names)


def test_runtime_parameter_hidden_from_tool_schema():
    kb_tool = create_search_knowledge_base_tool()
    podcast_tool = create_generate_podcast_tool()

    kb_props = kb_tool.args_schema.model_json_schema()["properties"]
    podcast_props = podcast_tool.args_schema.model_json_schema()["properties"]

    assert "runtime" not in kb_props
    assert "query" in kb_props
    assert "runtime" not in podcast_props
    assert "source_content" in podcast_props


@pytest.mark.asyncio
async def test_parallel_search_knowledge_base_uses_independent_sessions():
    opened_sessions: list[object] = []

    @asynccontextmanager
    async def fake_session_maker():
        session = object()
        opened_sessions.append(session)
        await asyncio.sleep(0.01)
        yield session

    ctx = TaiyiContext(
        search_space_id=99,
        user_id="user-1",
        thread_id="thread-1",
        session_maker=fake_session_maker,
    )
    fake_runtime = SimpleNamespace(context=ctx)
    kb_tool = create_search_knowledge_base_tool()

    seen_calls: list[tuple[int, object]] = []

    async def fake_search_async(*, query, search_space_id, db_session, **kwargs):
        seen_calls.append((search_space_id, db_session))
        return f"result-for-{query}"

    with patch(
        "app.agents.new_chat.tools.knowledge_base.search_knowledge_base_async",
        side_effect=fake_search_async,
    ):
        results = await asyncio.gather(
            kb_tool.coroutine(query="q1", runtime=fake_runtime),
            kb_tool.coroutine(query="q2", runtime=fake_runtime),
            kb_tool.coroutine(query="q3", runtime=fake_runtime),
        )

    assert results == ["result-for-q1", "result-for-q2", "result-for-q3"]
    assert len(opened_sessions) == 3
    assert len({id(s) for _, s in seen_calls}) == 3
    assert all(space_id == 99 for space_id, _ in seen_calls)


@pytest.mark.asyncio
async def test_generate_podcast_reads_search_space_from_runtime():
    ctx = TaiyiContext(
        search_space_id=123,
        user_id="user-1",
        thread_id="thread-1",
        session_maker=AsyncMock(),
    )
    fake_runtime = SimpleNamespace(context=ctx)
    podcast_tool = create_generate_podcast_tool()

    fake_namespace = SimpleNamespace(instance_id="instance-123")

    async def submit(name, args, kwargs, *, task_id):
        return task_id

    dispatcher = SimpleNamespace(
        submit=AsyncMock(side_effect=submit), revoke=AsyncMock()
    )
    from app.agents.new_chat.tools import podcast as podcast_tool_module

    with (
        patch.object(
            podcast_tool_module.task_namespace,
            "runtime_task_namespace",
            return_value=fake_namespace,
        ),
        patch.object(
            podcast_tool_module.podcast_activity,
            "acquire_active_podcast",
            return_value=True,
        ) as mock_acquire,
        patch.object(
            podcast_tool_module.podcast_activity,
            "record_podcast_task_owner",
        ) as mock_record,
        patch.object(
            podcast_tool_module, "get_task_dispatcher", return_value=dispatcher
        ),
    ):
        result = await podcast_tool.coroutine(
            source_content="Detailed notes content",
            podcast_title="Weekly Review",
            runtime=fake_runtime,
        )

    assert result["status"] == "processing"
    task_id = result["task_id"]
    mock_acquire.assert_called_once_with("instance-123", 123, task_id)
    dispatcher.submit.assert_awaited_once_with(
        "generate_content_podcast",
        (),
        {
            "source_content": "Detailed notes content",
            "search_space_id": 123,
            "podcast_title": "Weekly Review",
            "user_prompt": None,
        },
        task_id=task_id,
    )
    mock_record.assert_called_once_with(
        "instance-123",
        task_id,
        123,
        payload={
            "source_content": "Detailed notes content",
            "podcast_title": "Weekly Review",
            "user_prompt": None,
        },
    )
