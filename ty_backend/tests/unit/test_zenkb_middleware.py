"""Unit tests for dynamic prompt/tool filtering and ZenKB resilience middleware."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import (
    TaiyiDynamicPromptMiddleware,
    ZenKBResilienceMiddleware,
)
from app.agents.new_chat.tools.registry import build_tools
from app.services.zenkb_client import ZenKBTimeoutError, ZenKBUnavailableError


@pytest.mark.asyncio
async def test_dynamic_prompt_hides_zenkb_tools_and_prompt_when_disabled():
    mw = TaiyiDynamicPromptMiddleware()
    all_tools = build_tools()
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_enabled_for_space=False,
    )
    req = ModelRequest(
        model=SimpleNamespace(),
        messages=[],
        system_message=SystemMessage(content="BASE_PROMPT"),
        tools=[*all_tools, SimpleNamespace(name="task")],
        runtime=SimpleNamespace(context=ctx),
    )

    seen_req = {}

    async def handler(r):
        seen_req["request"] = r
        return "ok"

    await mw.awrap_model_call(req, handler)
    updated: ModelRequest = seen_req["request"]
    tool_names = {t.name for t in updated.tools}
    assert "search_knowledge_base" in tool_names
    assert "search_zenkb" not in tool_names
    assert "expand_zenkb_chunk" not in tool_names
    assert "read_zenkb_document" not in tool_names
    assert "task" not in tool_names
    assert "search_zenkb" not in (updated.system_prompt or "")


@pytest.mark.asyncio
async def test_dynamic_prompt_injects_collections_and_keeps_zenkb_tools_when_enabled():
    mw = TaiyiDynamicPromptMiddleware()
    all_tools = build_tools()
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_enabled_for_space=True,
        zenkb_allowed_collections=("11111111-1111-1111-1111-111111111111",),
        zenkb_collection_catalog=(
            ("11111111-1111-1111-1111-111111111111", "Engineering KB"),
        ),
    )
    req = ModelRequest(
        model=SimpleNamespace(),
        messages=[],
        system_message=SystemMessage(content="BASE_PROMPT"),
        tools=[*all_tools, SimpleNamespace(name="task")],
        runtime=SimpleNamespace(context=ctx),
    )

    seen_req = {}

    async def handler(r):
        seen_req["request"] = r
        return "ok"

    await mw.awrap_model_call(req, handler)
    updated: ModelRequest = seen_req["request"]
    tool_names = {t.name for t in updated.tools}
    assert "search_zenkb" in tool_names
    assert "task" in tool_names
    assert "Engineering KB" in (updated.system_prompt or "")
    assert "zk-" in (updated.system_prompt or "")


@pytest.mark.asyncio
async def test_resilience_middleware_converts_zenkb_errors_to_fallback_tool_message():
    mw = ZenKBResilienceMiddleware()
    req = ToolCallRequest(
        tool_call={"name": "search_zenkb", "args": {"query": "hello"}, "id": "call_z1"},
        tool=None,
        state={},
        runtime=SimpleNamespace(context=None),
    )

    async def failing_handler(_):
        raise ZenKBTimeoutError("ZenKB search deadline exceeded")

    result = await mw.awrap_tool_call(req, failing_handler)
    assert isinstance(result, ToolMessage)
    assert result.tool_call_id == "call_z1"
    assert "search_knowledge_base" in result.content

    async def unavailable_handler(_):
        raise ZenKBUnavailableError("ZenKB circuit breaker is open")

    result2 = await mw.awrap_tool_call(req, unavailable_handler)
    assert isinstance(result2, ToolMessage)
    assert (
        "unavailable" in result2.content.lower()
        or "fallback" in result2.content.lower()
    )


@pytest.mark.asyncio
async def test_dynamic_prompt_injects_memory_guidance_only_when_enabled():
    mw = TaiyiDynamicPromptMiddleware()
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_enabled_for_space=False,
    )
    req = ModelRequest(
        model=SimpleNamespace(),
        messages=[],
        system_message=SystemMessage(content="BASE_PROMPT"),
        tools=[],
        runtime=SimpleNamespace(context=ctx),
    )
    seen_req = {}

    async def handler(r):
        seen_req["request"] = r
        return "ok"

    with patch("app.agents.new_chat.middleware.config.LONG_TERM_MEMORY_ENABLED", True):
        await mw.awrap_model_call(req, handler)
    updated: ModelRequest = seen_req["request"]
    prompt = updated.system_prompt or ""
    assert "/memories/" in prompt
    assert "Never store passwords" in prompt

    with patch("app.agents.new_chat.middleware.config.LONG_TERM_MEMORY_ENABLED", False):
        await mw.awrap_model_call(req, handler)
    without_memory: ModelRequest = seen_req["request"]
    assert "/memories/" not in (without_memory.system_prompt or "")

    # Explicit include_memory_prompt=False (used by read-only subagents or when
    # no store is attached) must suppress /memories/ even if global flag is True.
    subagent_mw = TaiyiDynamicPromptMiddleware(include_memory_prompt=False)
    with patch("app.agents.new_chat.middleware.config.LONG_TERM_MEMORY_ENABLED", True):
        await subagent_mw.awrap_model_call(req, handler)
    subagent_req: ModelRequest = seen_req["request"]
    assert "/memories/" not in (subagent_req.system_prompt or "")
