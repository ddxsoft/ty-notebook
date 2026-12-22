"""Unit tests for multi-mode LangGraph astream, cancellation propagation, and message persistence."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.agents.new_chat.context import CitationEntry
from app.db import NewChatMessageRole
from app.tasks.chat.stream_new_chat import (
    format_zenkb_metrics_summary,
    persist_chat_turn,
    stream_new_chat,
)


def _parse_frames(chunks: list[str]) -> list[dict]:
    parsed = []
    for chunk in chunks:
        if chunk.startswith("data: "):
            raw = chunk[len("data: ") :].strip()
            if raw != "[DONE]":
                parsed.append(json.loads(raw))
    return parsed


def test_format_zenkb_metrics_summary_includes_rerank_and_degraded_info():
    summary = format_zenkb_metrics_summary(
        {
            "hits": 6,
            "status": "ok",
            "ranking_method": "model_rerank",
            "reranker_model": "Qwen3-Reranker-4B",
            "duration_ms": 310.4,
            "stage_timings_ms": {"rerank_ms": 180.2},
        }
    )
    assert "6" in summary
    assert "Qwen3-Reranker-4B" in summary
    assert "180" in summary
    assert "310" in summary

    degraded = format_zenkb_metrics_summary(
        {"hits": 3, "status": "degraded", "ranking_method": "rrf", "duration_ms": 95.0}
    )
    assert "RRF" in degraded


@pytest.mark.asyncio
async def test_stream_new_chat_consumes_messages_updates_and_custom_modes():
    class FakeMultiModeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            assert set(stream_mode) == {"messages", "updates", "custom"}
            # 1. Tool call update
            yield (
                "updates",
                {
                    "model": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "search_zenkb",
                                        "args": {"query": "RAG"},
                                        "id": "tc_1",
                                    }
                                ],
                            )
                        ]
                    }
                },
            )
            # 2. Custom events from tool
            entry = CitationEntry(
                source="zenkb",
                chunk_id="44444444-4444-4444-4444-444444444444",
                document_id="22222222-2222-2222-2222-222222222222",
                title="RAG.pdf",
                reference="signed-ref-1",
                locator={"page_start": 2, "page_end": 2},
            )
            key = context.citation_registry.register(entry)
            yield (
                "custom",
                {
                    "type": "zenkb_metrics",
                    "hits": 1,
                    "status": "ok",
                    "ranking_method": "model_rerank",
                    "reranker_model": "Qwen3-Reranker-4B",
                    "duration_ms": 220.0,
                    "stage_timings_ms": {"rerank_ms": 140.0},
                    "warnings": [],
                },
            )
            yield (
                "custom",
                {"type": "citation_map", "entries": {key: entry.to_dict()}},
            )
            # 3. Tool output update
            yield (
                "updates",
                {
                    "tools": {
                        "messages": [
                            ToolMessage(
                                content="<zenkb_results/>",
                                tool_call_id="tc_1",
                                name="search_zenkb",
                            )
                        ]
                    }
                },
            )
            # 4. Token streaming
            yield (
                "messages",
                (AIMessageChunk(content="Answer "), {"langgraph_node": "model"}),
            )
            yield (
                "messages",
                (
                    AIMessageChunk(content="[citation:zk-1]."),
                    {"langgraph_node": "model"},
                ),
            )

    persisted_calls = []

    async def fake_persist(**kwargs):
        persisted_calls.append(kwargs)

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=FakeMultiModeAgent(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.persist_chat_turn",
            side_effect=fake_persist,
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        chunks = [
            c
            async for c in stream_new_chat(
                user_query="Explain RAG",
                search_space_id=1,
                chat_id=42,
                session=AsyncMock(),
                user_id="u1",
            )
        ]

    frames = _parse_frames(chunks)
    types = [f["type"] for f in frames]
    assert "data-zenkb-metrics" in types
    assert "data-citation-map" in types
    assert "text-delta" in types
    assert len(persisted_calls) == 1
    assert persisted_calls[0]["assistant_text"] == "Answer [citation:zk-1]."
    assert "zk-1" in persisted_calls[0]["citations"]
    assert len(persisted_calls[0]["zenkb_metrics"]) == 1


@pytest.mark.asyncio
async def test_stream_cancellation_closes_underlying_astream_generator():
    closed = asyncio.Event()

    class SlowAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            try:
                yield (
                    "messages",
                    (AIMessageChunk(content="Part 1"), {"langgraph_node": "model"}),
                )
                await asyncio.sleep(30)
            finally:
                closed.set()

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=SlowAgent(),
        ),
        patch("app.tasks.chat.stream_new_chat.persist_chat_turn", new=AsyncMock()),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        gen = stream_new_chat(
            user_query="Slow query",
            search_space_id=1,
            chat_id=42,
            session=AsyncMock(),
            user_id="u1",
        )
        # Consume until first text-delta then abort (simulating client disconnect)
        async for chunk in gen:
            if "Part 1" in chunk:
                await gen.aclose()
                break

    assert closed.is_set()


class _FakeScalars:
    def __init__(self, thread):
        self.thread = thread

    def first(self):
        return self.thread


class _FakeResult:
    def __init__(self, thread):
        self.thread = thread

    def scalars(self):
        return _FakeScalars(self.thread)


class _FakeSession:
    def __init__(self, thread):
        self.thread = thread
        self.added = []
        self.committed = 0

    async def execute(self, _statement):
        return _FakeResult(self.thread)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.committed += 1


class _FakeSessionMaker:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_persist_chat_turn_writes_rich_content_and_updates_default_title():
    thread = SimpleNamespace(title="New Chat", updated_at=None)
    session = _FakeSession(thread)
    citations = {"zk-1": {"chunk_id": "chunk-1", "reference": "signed"}}
    metrics = [{"hits": 1, "duration_ms": 12.3}]

    await persist_chat_turn(
        chat_id=7,
        user_query="Q" * 120,
        assistant_text="Answer [citation:zk-1].",
        citations=citations,
        zenkb_metrics=metrics,
        session_maker=_FakeSessionMaker(session),
    )

    assert session.committed == 1
    user_message, assistant_message = session.added
    assert user_message.role == NewChatMessageRole.USER
    assert user_message.content == "Q" * 120
    assert assistant_message.role == NewChatMessageRole.ASSISTANT
    assert assistant_message.content == {
        "text": "Answer [citation:zk-1].",
        "citations": citations,
        "zenkb_metrics": metrics,
    }
    assert thread.title == "Q" * 100
    assert thread.updated_at is not None


@pytest.mark.asyncio
async def test_persist_chat_turn_keeps_plain_text_and_existing_title():
    thread = SimpleNamespace(title="Existing title", updated_at=None)
    session = _FakeSession(thread)

    await persist_chat_turn(
        chat_id=7,
        user_query="hello",
        assistant_text="plain answer",
        citations={},
        zenkb_metrics=[],
        session_maker=_FakeSessionMaker(session),
    )

    assert session.added[1].content == "plain answer"
    assert thread.title == "Existing title"
    assert thread.updated_at is not None


@pytest.mark.asyncio
async def test_persist_chat_turn_swallows_database_errors():
    def broken_session_maker():
        raise RuntimeError("database down")

    await persist_chat_turn(
        chat_id=7,
        user_query="hello",
        assistant_text="answer",
        citations={},
        zenkb_metrics=[],
        session_maker=broken_session_maker,
    )


@pytest.mark.asyncio
async def test_parallel_tool_calls_preserve_isolated_step_items_and_suppress_task_step():
    class ParallelToolsAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            # Start two tools + a subagent task concurrently in one model turn
            yield (
                "updates",
                {
                    "model": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "search_knowledge_base",
                                        "args": {"query": "local notes query"},
                                        "id": "call_local",
                                    },
                                    {
                                        "name": "search_zenkb",
                                        "args": {"query": "zenkb org query"},
                                        "id": "call_zenkb",
                                    },
                                    {
                                        "name": "task",
                                        "args": {
                                            "subagent_type": "zenkb_researcher",
                                            "description": "deep dive",
                                        },
                                        "id": "call_subagent",
                                    },
                                ],
                            )
                        ]
                    }
                },
            )
            # Complete them out of order
            yield (
                "updates",
                {
                    "tools": {
                        "messages": [
                            ToolMessage(
                                content="zenkb xml",
                                tool_call_id="call_zenkb",
                                name="search_zenkb",
                            ),
                            ToolMessage(
                                content="local doc",
                                tool_call_id="call_local",
                                name="search_knowledge_base",
                            ),
                            ToolMessage(
                                content="brief",
                                tool_call_id="call_subagent",
                                name="task",
                            ),
                        ]
                    }
                },
            )
            yield (
                "messages",
                (AIMessageChunk(content="Done."), {"langgraph_node": "model"}),
            )

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=ParallelToolsAgent(),
        ),
        patch("app.tasks.chat.stream_new_chat.persist_chat_turn", new=AsyncMock()),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        chunks = [
            c
            async for c in stream_new_chat(
                user_query="Compare local and ZenKB",
                search_space_id=1,
                chat_id=99,
                session=None,
                user_id="u1",
            )
        ]

    frames = _parse_frames(chunks)
    steps = [f["data"] for f in frames if f.get("type") == "data-thinking-step"]

    # Generic "Using task" step must be suppressed (subagent_status handles UI)
    assert not any(step["title"] == "Using task" for step in steps)

    local_completed = next(
        s
        for s in steps
        if s["title"] == "Searching knowledge base" and s["status"] == "completed"
    )
    zenkb_completed = next(
        s
        for s in steps
        if s["title"] == "Searching ZenKB" and s["status"] == "completed"
    )
    assert any("local notes query" in item for item in local_completed["items"])
    assert not any("zenkb org query" in item for item in local_completed["items"])
    assert any("zenkb org query" in item for item in zenkb_completed["items"])
    assert not any("local notes query" in item for item in zenkb_completed["items"])


@pytest.mark.asyncio
async def test_stream_new_chat_releases_pre_stream_db_session_before_astream():
    session_state = {"open": False, "closed_before_astream": False}

    class TrackingSession:
        async def execute(self, _stmt):
            result = MagicMock()
            result.scalars.return_value.first.return_value = SimpleNamespace(
                id=1, zenkb_collection_ids=None
            )
            result.scalars.return_value.all.return_value = []
            return result

    class TrackingSessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            session_state["open"] = True
            return TrackingSession()

        async def __aexit__(self, *exc):
            session_state["open"] = False
            return False

    class CheckingAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            session_state["closed_before_astream"] = not session_state["open"]
            yield (
                "messages",
                (AIMessageChunk(content="OK"), {"langgraph_node": "model"}),
            )

    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = SimpleNamespace(
        ready=False, collections=()
    )

    with (
        patch(
            "app.tasks.chat.stream_new_chat.async_session_maker",
            TrackingSessionMaker(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_zenkb_client",
            return_value=mock_client,
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=CheckingAgent(),
        ),
        patch("app.tasks.chat.stream_new_chat.persist_chat_turn", new=AsyncMock()),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
    ):
        _ = [
            c
            async for c in stream_new_chat(
                user_query="Test DB release",
                search_space_id=1,
                chat_id=101,
                session=None,
                user_id="u1",
            )
        ]

    assert session_state["closed_before_astream"] is True
