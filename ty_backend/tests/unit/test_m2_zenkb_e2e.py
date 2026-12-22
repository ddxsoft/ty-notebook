"""End-to-end M2 verification through the compiled agent and simulated ZenKB v3.1."""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agents.new_chat.chat_deepagent import create_taiyi_deep_agent
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.tools.zenkb import ZENKB_TOOL_NAMES
from app.services.zenkb_client import ZenKBClient

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHUNK_1 = "44444444-4444-4444-4444-444444444444"
NEIGHBOR_1 = "55555555-5555-5555-5555-555555555555"
ZENKB_URL = "http://127.0.0.1:8768"
LOCATOR = {"page_start": 4, "page_end": 4, "start_line": 10, "end_line": 14}


class ToolAwareFakeChatModel(GenericFakeChatModel):
    """Fake chat model that accepts bind_tools for compiled-agent runtime tests."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.asyncio
async def test_zenkb_search_expand_and_short_handle_citation_flow():
    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "SQLite FTS5"},
                            "id": "call_search_zenkb",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "expand_zenkb_chunk",
                            "args": {"citation_key": "zk-1", "before": 1, "after": 1},
                            "id": "call_expand_zenkb",
                        }
                    ],
                ),
                AIMessage(
                    content=(
                        "ZenKB combines SQLite FTS5 with sqlite-vec [citation:zk-1]."
                    )
                ),
            ]
        )
    )
    agent = create_taiyi_deep_agent(llm=fake_llm, checkpointer=MemorySaver())

    with respx.mock(base_url=ZENKB_URL) as mock:
        search_route = mock.post("/api/v1/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "request_id": "req-e2e-search",
                    "status": "ok",
                    "duration_ms": 42.5,
                    "ranking_method": "model_rerank",
                    "warnings": [],
                    "truncated": False,
                    "hits": [
                        {
                            "collection_id": COL_1,
                            "document_id": DOC_1,
                            "revision_id": REV_1,
                            "chunk_id": CHUNK_1,
                            "title": "Architecture.pdf",
                            "text": "ZenKB uses SQLite FTS5 and sqlite-vec.",
                            "locator": LOCATOR,
                            "citation": {"reference": "signed-hmac-ref-e2e"},
                            "ranking_method": "model_rerank",
                            "fusion_score": 0.91,
                            "truncated": False,
                        }
                    ],
                },
            )
        )
        chunk_route = mock.get(f"/api/v1/chunks/{CHUNK_1}").mock(
            return_value=httpx.Response(
                200,
                json={
                    "request_id": "req-e2e-chunk",
                    "chunk_id": CHUNK_1,
                    "collection_id": COL_1,
                    "text": "ZenKB uses SQLite FTS5 and sqlite-vec.",
                    "locator": LOCATOR,
                    "superseded": False,
                    "neighbors": [
                        {
                            "chunk_id": NEIGHBOR_1,
                            "text": "Adjacent context from the same section.",
                            "locator": {
                                "page_start": 4,
                                "page_end": 5,
                                "start_line": 15,
                                "end_line": 22,
                            },
                        }
                    ],
                },
            )
        )

        client = ZenKBClient(base_url=ZENKB_URL, api_token="tok_e2e_reader")
        try:
            ctx = TaiyiContext(
                search_space_id=7,
                user_id="u-e2e",
                thread_id="e2e-online",
                session_maker=None,
                zenkb_client=client,
                zenkb_enabled_for_space=True,
                zenkb_allowed_collections=(COL_1,),
                zenkb_collection_catalog=((COL_1, "Engineering KB"),),
            )
            result = await agent.ainvoke(
                {"messages": [HumanMessage(content="How does ZenKB index text?")]},
                config={"configurable": {"thread_id": "e2e-online"}},
                context=ctx,
            )
        finally:
            await client.aclose()

    messages = result["messages"]
    tool_messages = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolMessage)
    }
    search_result = tool_messages["call_search_zenkb"]
    expand_result = tool_messages["call_expand_zenkb"]
    assert "<chunk id='zk-1' page='4' lines='10-14'>" in str(search_result.content)
    assert "Architecture.pdf" in str(search_result.content)
    assert "Adjacent context from the same section." in str(expand_result.content)
    assert "page='4-5'" in str(expand_result.content)

    entry = ctx.citation_registry.get("zk-1")
    assert entry is not None
    assert entry.reference == "signed-hmac-ref-e2e"
    assert entry.locator == LOCATOR
    assert entry.chunk_id == CHUNK_1
    assert entry.document_id == DOC_1
    assert entry.revision_id == REV_1
    assert entry.collection_id == COL_1
    assert messages[-1].content == (
        "ZenKB combines SQLite FTS5 with sqlite-vec [citation:zk-1]."
    )

    assert search_route.call_count == 1
    search_body = json.loads(search_route.calls[0].request.content)
    assert search_body["query"] == "SQLite FTS5"
    assert search_body["collection_ids"] == [COL_1]
    assert chunk_route.call_count == 1
    assert chunk_route.calls[0].request.url.params["before"] == "1"
    assert chunk_route.calls[0].request.url.params["after"] == "1"


@pytest.mark.asyncio
async def test_zenkb_503_degrades_to_resilience_message_and_local_search_fallback():
    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "remote-only query"},
                            "id": "call_zenkb_unavailable",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_knowledge_base",
                            "args": {"query": "local fallback query"},
                            "id": "call_local_fallback",
                        }
                    ],
                ),
                AIMessage(content="Local fallback evidence is available [citation:1]."),
            ]
        )
    )
    agent = create_taiyi_deep_agent(llm=fake_llm, checkpointer=MemorySaver())

    @asynccontextmanager
    async def fake_session_maker():
        yield object()

    local_search = AsyncMock(
        return_value=(
            "<document><document_content>"
            "<chunk id='1'>Local fallback evidence.</chunk>"
            "</document_content></document>"
        )
    )
    with respx.mock(base_url=ZENKB_URL) as mock:
        search_route = mock.post("/api/v1/search").mock(
            return_value=httpx.Response(503, json={"error": "service unavailable"})
        )
        client = ZenKBClient(base_url=ZENKB_URL, api_token="tok_e2e_fallback")
        try:
            ctx = TaiyiContext(
                search_space_id=8,
                user_id="u-e2e",
                thread_id="e2e-degraded",
                session_maker=fake_session_maker,
                zenkb_client=client,
                zenkb_enabled_for_space=True,
                zenkb_allowed_collections=(COL_1,),
                zenkb_collection_catalog=((COL_1, "Engineering KB"),),
            )
            with patch(
                "app.agents.new_chat.tools.knowledge_base.search_knowledge_base_async",
                new=local_search,
            ):
                result = await agent.ainvoke(
                    {"messages": [HumanMessage(content="What is available locally?")]},
                    config={"configurable": {"thread_id": "e2e-degraded"}},
                    context=ctx,
                )
        finally:
            await client.aclose()

    messages = result["messages"]
    tool_messages = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolMessage)
    }
    fallback_message = tool_messages["call_zenkb_unavailable"]
    fallback_text = str(fallback_message.content).lower()
    assert "unavailable" in fallback_text
    assert "search_knowledge_base" in fallback_text
    assert "fall back" in fallback_text or "fallback" in fallback_text
    assert "Local fallback evidence." in str(
        tool_messages["call_local_fallback"].content
    )
    assert messages[-1].content == (
        "Local fallback evidence is available [citation:1]."
    )
    assert search_route.call_count == 1
    local_search.assert_awaited_once()
    assert local_search.call_args.kwargs["query"] == "local fallback query"
    assert local_search.call_args.kwargs["search_space_id"] == 8


@pytest.mark.asyncio
async def test_disabled_space_hides_zenkb_tools_from_model_binding():
    bound_tool_names: list[list[str]] = []

    class InspectingFakeChatModel(ToolAwareFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            names = []
            for tool_obj in tools:
                if isinstance(tool_obj, dict):
                    names.append(
                        str(
                            tool_obj.get("name")
                            or tool_obj.get("function", {}).get("name")
                            or ""
                        )
                    )
                else:
                    names.append(str(getattr(tool_obj, "name", "")))
            bound_tool_names.append(names)
            return self

    fake_llm = InspectingFakeChatModel(
        messages=iter([AIMessage(content="Local-only answer.")])
    )
    agent = create_taiyi_deep_agent(llm=fake_llm, checkpointer=MemorySaver())
    ctx = TaiyiContext(
        search_space_id=9,
        user_id="u-e2e",
        thread_id="e2e-disabled",
        session_maker=None,
        zenkb_enabled_for_space=False,
    )

    result = await agent.ainvoke(
        {"messages": [HumanMessage(content="Search only my local documents.")]},
        config={"configurable": {"thread_id": "e2e-disabled"}},
        context=ctx,
    )

    assert result["messages"][-1].content == "Local-only answer."
    assert bound_tool_names
    assert "search_knowledge_base" in bound_tool_names[-1]
    for names in bound_tool_names:
        assert set(names).isdisjoint(ZENKB_TOOL_NAMES)
