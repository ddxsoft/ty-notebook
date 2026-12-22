"""Unit tests for CompiledSubAgent zenkb_researcher context sharing and progress events."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agents.new_chat.chat_deepagent import create_taiyi_deep_agent
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.subagents import (
    SubagentProgressMiddleware,
    build_taiyi_subagents,
    build_zenkb_researcher_subagent,
)

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHK_1 = "44444444-4444-4444-4444-444444444444"


class ToolAwareFakeChatModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.mark.asyncio
async def test_zenkb_researcher_shares_citation_registry_and_emits_status():
    mock_client = AsyncMock()
    mock_client.search.return_value = {
        "request_id": "req-sub-1",
        "status": "ok",
        "ranking_method": "model_rerank",
        "duration_ms": 150.0,
        "warnings": [],
        "truncated": False,
        "hits": [
            {
                "collection_id": COL_1,
                "document_id": DOC_1,
                "revision_id": REV_1,
                "chunk_id": CHK_1,
                "title": "DeepResearch.pdf",
                "text": "Key architecture fact.",
                "locator": {
                    "page_start": 9,
                    "page_end": 9,
                    "start_line": 1,
                    "end_line": 8,
                },
                "citation": {"reference": "hmac-sub-ref-1"},
                "ranking_method": "model_rerank",
                "rerank_score": 0.95,
                "truncated": False,
            }
        ],
    }

    sub_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "architecture"},
                            "id": "sub_c1",
                        }
                    ],
                ),
                AIMessage(
                    content="Research brief: Key architecture fact [citation:zk-1]."
                ),
            ]
        )
    )
    main_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "task",
                            "args": {
                                "subagent_type": "zenkb_researcher",
                                "description": "Find architecture facts in ZenKB",
                            },
                            "id": "main_t1",
                        }
                    ],
                ),
                AIMessage(
                    content="Final answer: Key architecture fact [citation:zk-1]."
                ),
            ]
        )
    )

    spec = build_zenkb_researcher_subagent(model=sub_llm)
    agent = create_taiyi_deep_agent(
        llm=main_llm,
        checkpointer=MemorySaver(),
        subagents=[spec],
        enable_skills=False,
    )

    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t-sub",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_collection_catalog=((COL_1, "Engineering"),),
        zenkb_enabled_for_space=True,
    )

    custom_events = []
    final_messages = None
    async for mode, payload in agent.astream(
        {"messages": [HumanMessage(content="Summarize architecture")]},
        config={"configurable": {"thread_id": "t-sub"}},
        context=ctx,
        stream_mode=["values", "custom"],
    ):
        if mode == "custom":
            custom_events.append(payload)
        elif mode == "values":
            final_messages = payload.get("messages")

    assert final_messages is not None
    assert "[citation:zk-1]" in final_messages[-1].content
    # Citation registered inside subagent MUST be present in parent's shared registry!
    assert ctx.citation_registry.get("zk-1") is not None
    assert ctx.citation_registry.get("zk-1").reference == "hmac-sub-ref-1"

    status_events = [
        e
        for e in custom_events
        if isinstance(e, dict) and e.get("type") == "subagent_status"
    ]
    statuses = [e.get("status") for e in status_events]
    assert "running" in statuses
    assert "completed" in statuses
    completed_event = next(e for e in status_events if e.get("status") == "completed")
    assert completed_event["name"] == "zenkb_researcher"
    assert completed_event.get("call_id") == "main_t1"
    assert "Key architecture fact" in completed_event.get("summary", "")


def test_build_taiyi_subagents_respects_enabled_and_uses_research_model():
    main_llm = MagicMock(name="main_llm")
    research_llm = MagicMock(name="research_llm")
    assert build_taiyi_subagents(main_llm=main_llm, enabled=False) == []

    with patch(
        "app.agents.new_chat.subagents.build_zenkb_researcher_subagent",
        side_effect=lambda *, model: {"name": "zenkb_researcher", "model": model},
    ) as builder:
        preferred = build_taiyi_subagents(
            main_llm=main_llm,
            research_llm=research_llm,
            enabled=True,
        )
        fallback = build_taiyi_subagents(main_llm=main_llm, enabled=True)

    assert preferred[0]["model"] is research_llm
    assert fallback[0]["model"] is main_llm
    assert builder.call_count == 2


@pytest.mark.asyncio
async def test_progress_middleware_emits_running_and_completed_with_summary():
    mw = SubagentProgressMiddleware("zenkb_researcher")
    events = []
    runtime = MagicMock()
    runtime.stream_writer = lambda payload: events.append(payload)

    await mw.abefore_agent({}, runtime)
    await mw.aafter_agent(
        {"messages": [AIMessage(content="Brief [citation:zk-1]")]}, runtime
    )

    assert events[0]["type"] == "subagent_status"
    assert events[0]["name"] == "zenkb_researcher"
    assert events[0]["status"] == "running"
    assert events[-1]["status"] == "completed"
    assert "Brief [citation:zk-1]" in events[-1]["summary"]
