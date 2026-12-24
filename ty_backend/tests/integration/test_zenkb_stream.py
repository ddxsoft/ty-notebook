"""End-to-end M3 verification through the compiled agent and simulated ZenKB v3.1."""

import asyncio
import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import MemorySaver

from app.agents.new_chat.chat_deepagent import clear_agent_cache
from app.agents.new_chat.streams import stream_lifetime
from app.agents.new_chat.thread_identity import ThreadIdentity
from app.db import get_async_session
from app.routes.zenkb_routes import router as zenkb_router
from app.services.zenkb_client import ZenKBClient
from app.tasks.chat.stream_new_chat import persist_chat_turn, stream_new_chat
from app.users import current_active_user

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHUNK_1 = "44444444-4444-4444-4444-444444444444"
NEIGHBOR_1 = "55555555-5555-5555-5555-555555555555"
ZENKB_URL = "http://127.0.0.1:8768"
LOCATOR = {"page_start": 4, "page_end": 4, "start_line": 10, "end_line": 14}
SIGNED_REFERENCE = "signed-hmac-ref-m3-e2e"
ANSWER_TEXT = "ZenKB combines FTS5 and sqlite-vec [citation:zk-1]."

SEARCH_RESULT = {
    "request_id": "req-m3-search",
    "status": "ok",
    "ranking_method": "model_rerank",
    "reranker": {"model_name": "Qwen3-Reranker-4B", "protocol": "qwen_native"},
    "duration_ms": 312.5,
    "stage_timings_ms": {
        "encode_ms": 18.0,
        "recall_ms": 42.5,
        "passage_read_ms": 21.0,
        "rerank_ms": 210.0,
        "finalize_ms": 21.0,
    },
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
            "citation": {"reference": SIGNED_REFERENCE},
            "ranking_method": "model_rerank",
            "rerank_score": 0.91,
            "truncated": False,
        }
    ],
}

RESOLVE_RESULT = {
    "request_id": "req-m3-resolve",
    "collection_id": COL_1,
    "document_id": DOC_1,
    "revision_id": REV_1,
    "chunk_id": CHUNK_1,
    "text": "ZenKB uses SQLite FTS5 and sqlite-vec. Verified passage text.",
    "locator": LOCATOR,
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
    "superseded": True,
    "current_revision_id": "99999999-9999-9999-9999-999999999999",
    "truncated": False,
}


class ToolAwareFakeChatModel(GenericFakeChatModel):
    """Fake chat model with tool-call-aware streaming for compiled-agent tests."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        result = self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        message = result.generations[0].message
        if isinstance(message, AIMessage) and isinstance(message.content, str):
            for token in re.split(r"(\s)", message.content):
                if not token:
                    continue
                chunk = ChatGenerationChunk(
                    message=AIMessageChunk(content=token, id=message.id)
                )
                if run_manager:
                    run_manager.on_llm_new_token(token, chunk=chunk)
                yield chunk
        if isinstance(message, AIMessage) and message.tool_calls:
            tool_call_chunks = []
            for index, tool_call in enumerate(message.tool_calls):
                tool_call_chunks.append(
                    {
                        "name": tool_call["name"],
                        "args": json.dumps(tool_call["args"]),
                        "id": tool_call["id"],
                        "index": index,
                        "type": "tool_call_chunk",
                    }
                )
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    id=message.id,
                    tool_call_chunks=tool_call_chunks,
                )
            )


class _PersistSession:
    def __init__(self, thread):
        self.thread = thread
        self.added = []
        self.committed = 0

    async def execute(self, _statement):
        result = MagicMock()
        result.scalars.return_value.first.return_value = self.thread
        return result

    def add(self, obj):
        self.added.append(obj)

    def add_all(self, objects):
        self.added.extend(objects)

    async def commit(self):
        self.committed += 1


class _PersistSessionMaker:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc_info):
        return False


def _space_session():
    space = MagicMock(id=5, zenkb_collection_ids=[COL_1])
    result = MagicMock()
    result.scalars.return_value.first.return_value = space
    session = AsyncMock()
    session.execute.return_value = result
    return session


def _question_llm():
    return ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "How does ZenKB index text?"},
                            "id": "call_search_m3",
                        }
                    ],
                ),
                AIMessage(content=ANSWER_TEXT),
            ]
        )
    )


def _register_readiness_routes(mock):
    mock.get("/health/ready").mock(
        return_value=httpx.Response(200, json={"ready": True})
    )
    mock.get("/api/v1/capabilities").mock(
        return_value=httpx.Response(200, json={"contract_version": "3.1"})
    )
    mock.get("/api/v1/collections").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [{"id": COL_1, "title": "Engineering", "state": "active"}],
                "next_cursor": None,
            },
        )
    )


def _parse_sse(chunks: list[str]):
    frames = []
    for chunk in chunks:
        payload = chunk.removeprefix("data: ").strip()
        if payload == "[DONE]":
            continue
        frames.append(json.loads(payload))
    return frames


@pytest.fixture(autouse=True)
def _clear_agent_cache():
    clear_agent_cache()
    yield
    clear_agent_cache()


@pytest.mark.asyncio
async def test_stream_new_chat_emits_full_sse_evidence_sequence():
    fake_llm = _question_llm()
    checkpointer = MemorySaver()
    persist_session = _PersistSession(
        SimpleNamespace(title="New Chat", updated_at=None)
    )
    persisted_calls = []

    async def capture_persist(**kwargs):
        persisted_calls.append(kwargs)
        await persist_chat_turn(
            **kwargs, session_maker=_PersistSessionMaker(persist_session)
        )

    client = ZenKBClient(base_url=ZENKB_URL, api_token="tok_m3_e2e_reader")
    identity = ThreadIdentity(
        chat_id=42, search_space_id=5, user_id="u1", instance_id=None, session_uuid=None
    )
    try:
        with respx.mock(base_url=ZENKB_URL) as mock:
            _register_readiness_routes(mock)
            mock.post("/api/v1/search").mock(
                return_value=httpx.Response(200, json=SEARCH_RESULT)
            )
            with (
                patch(
                    "app.tasks.chat.stream_new_chat.get_agent_llm",
                    new=AsyncMock(return_value=fake_llm),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_checkpointer",
                    new=AsyncMock(return_value=checkpointer),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_zenkb_client",
                    return_value=client,
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.persist_chat_turn",
                    side_effect=capture_persist,
                ),
                patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
                patch(
                    "app.tasks.chat.stream_new_chat.async_session_maker",
                    _PersistSessionMaker(persist_session),
                ),
                patch.object(ThreadIdentity, "authorize", new=AsyncMock()),
                patch.object(ThreadIdentity, "claim", new=AsyncMock()),
                patch(
                    "app.tasks.chat.stream_new_chat.reconcile_turn",
                    new=AsyncMock(return_value=[]),
                ),
            ):
                async with stream_lifetime():
                    chunks = [
                        chunk
                        async for chunk in stream_new_chat(
                            identity=identity,
                            user_query="How does ZenKB index text?",
                            session=_space_session(),
                        )
                    ]
    finally:
        await client.aclose()

    assert chunks[-1].strip() == "data: [DONE]"
    frames = _parse_sse(chunks)
    types = [frame["type"] for frame in frames]
    assert types[0] == "start"
    assert "finish" in types

    def first_index(frame_type: str) -> int:
        return types.index(frame_type)

    assert first_index("start") < first_index("data-thinking-step")
    assert first_index("data-thinking-step") < first_index("data-zenkb-metrics")
    assert first_index("data-zenkb-metrics") < first_index("data-citation-map")
    assert first_index("data-citation-map") < first_index("text-delta")
    assert first_index("text-delta") < first_index("finish")

    metrics = next(frame for frame in frames if frame["type"] == "data-zenkb-metrics")[
        "data"
    ]
    assert metrics["hits"] == 1
    assert metrics["reranker_model"] == "Qwen3-Reranker-4B"
    assert metrics["stage_timings_ms"]["rerank_ms"] == 210.0
    assert metrics["duration_ms"] == 312.5

    citation_map = next(
        frame for frame in frames if frame["type"] == "data-citation-map"
    )["data"]["entries"]
    assert citation_map["zk-1"]["reference"] == SIGNED_REFERENCE
    assert citation_map["zk-1"]["chunk_id"] == CHUNK_1

    text = "".join(frame["delta"] for frame in frames if frame["type"] == "text-delta")
    assert text == ANSWER_TEXT
    assert "[citation:zk-1]" in text

    assert len(persisted_calls) == 1
    persisted = persisted_calls[0]
    assert persisted["assistant_text"] == ANSWER_TEXT
    assert persisted["citations"]["zk-1"]["reference"] == SIGNED_REFERENCE
    assert len(persisted["zenkb_metrics"]) == 1
    assert persist_session.committed == 1
    assert len(persist_session.added) == 2
    assistant_message = persist_session.added[1]
    assert assistant_message.content["text"] == ANSWER_TEXT
    assert assistant_message.content["citations"]["zk-1"]["chunk_id"] == CHUNK_1


@pytest.mark.asyncio
async def test_stream_cancellation_propagates_to_inflight_zenkb_request():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hanging_search(_request):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "slow request"},
                            "id": "call_slow_m3",
                        }
                    ],
                ),
                AIMessage(content="never reached"),
            ]
        )
    )
    persisted = []
    client = ZenKBClient(base_url=ZENKB_URL, api_token="tok_m3_e2e_reader")
    received: list[str] = []

    async def consume():
        async for chunk in stream_new_chat(
            user_query="Please wait for ZenKB",
            search_space_id=5,
            chat_id=42,
            session=_space_session(),
            user_id="u1",
        ):
            received.append(chunk)

    try:
        with respx.mock(base_url=ZENKB_URL, assert_all_called=False) as mock:
            _register_readiness_routes(mock)
            mock.post("/api/v1/search").mock(side_effect=hanging_search)
            with (
                patch(
                    "app.tasks.chat.stream_new_chat.get_agent_llm",
                    new=AsyncMock(return_value=fake_llm),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_checkpointer",
                    new=AsyncMock(return_value=MemorySaver()),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_zenkb_client",
                    return_value=client,
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.persist_chat_turn",
                    new=AsyncMock(side_effect=lambda **kw: persisted.append(kw)),
                ),
                patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
            ):
                task = asyncio.create_task(consume())
                await asyncio.wait_for(started.wait(), timeout=10)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                await asyncio.wait_for(cancelled.wait(), timeout=2)
    finally:
        await client.aclose()

    assert cancelled.is_set()
    assert persisted == []
    assert "data: [DONE]" not in received


@pytest.mark.asyncio
async def test_persisted_citation_can_be_resolved_and_feedback_submitted():
    fake_llm = _question_llm()
    persist_session = _PersistSession(
        SimpleNamespace(title="New Chat", updated_at=None)
    )
    persisted_calls = []

    async def capture_persist(**kwargs):
        persisted_calls.append(kwargs)
        await persist_chat_turn(
            **kwargs, session_maker=_PersistSessionMaker(persist_session)
        )

    client = ZenKBClient(base_url=ZENKB_URL, api_token="tok_m3_e2e_reader")
    identity = ThreadIdentity(
        chat_id=42, search_space_id=5, user_id="u1", instance_id=None, session_uuid=None
    )
    try:
        with respx.mock(base_url=ZENKB_URL) as mock:
            _register_readiness_routes(mock)
            search_route = mock.post("/api/v1/search").mock(
                return_value=httpx.Response(200, json=SEARCH_RESULT)
            )
            resolve_route = mock.post("/api/v1/citations/resolve").mock(
                return_value=httpx.Response(200, json=RESOLVE_RESULT)
            )
            feedback_route = mock.post("/api/v1/feedback").mock(
                return_value=httpx.Response(
                    200, json={"feedback_id": "fb-m3-e2e", "accepted": True}
                )
            )
            with (
                patch(
                    "app.tasks.chat.stream_new_chat.get_agent_llm",
                    new=AsyncMock(return_value=fake_llm),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_checkpointer",
                    new=AsyncMock(return_value=MemorySaver()),
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.get_zenkb_client",
                    return_value=client,
                ),
                patch(
                    "app.tasks.chat.stream_new_chat.persist_chat_turn",
                    side_effect=capture_persist,
                ),
                patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
                patch(
                    "app.tasks.chat.stream_new_chat.async_session_maker",
                    _PersistSessionMaker(persist_session),
                ),
                patch.object(ThreadIdentity, "authorize", new=AsyncMock()),
                patch.object(ThreadIdentity, "claim", new=AsyncMock()),
                patch(
                    "app.tasks.chat.stream_new_chat.reconcile_turn",
                    new=AsyncMock(return_value=[]),
                ),
            ):
                async with stream_lifetime():
                    _ = [
                        chunk
                        async for chunk in stream_new_chat(
                            identity=identity,
                            user_query="How does ZenKB index text?",
                            session=_space_session(),
                        )
                    ]

            assert search_route.call_count == 1
            assert len(persist_session.added) == 2
            assistant_content = persist_session.added[1].content
            citation = assistant_content["citations"]["zk-1"]
            assert citation["reference"] == SIGNED_REFERENCE

            app = FastAPI()
            app.include_router(zenkb_router, prefix="/api/v1")
            route_session = _space_session()
            app.dependency_overrides[get_async_session] = lambda: route_session
            app.dependency_overrides[current_active_user] = lambda: MagicMock(id="u1")
            with (
                patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
                patch(
                    "app.routes.zenkb_routes.get_zenkb_client",
                    return_value=client,
                ),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app),
                    base_url="http://test",
                ) as ac:
                    resolve_resp = await ac.post(
                        "/api/v1/zenkb/citations/resolve",
                        json={
                            "search_space_id": 5,
                            "reference": citation["reference"],
                            "before": 1,
                            "after": 1,
                        },
                    )
                    assert resolve_resp.status_code == 200
                    resolved = resolve_resp.json()
                    assert resolved["superseded"] is True
                    assert resolved["locator"]["page_start"] == 4
                    assert "Verified passage text." in resolved["text"]
                    assert resolve_route.call_count == 1

                    feedback_resp = await ac.post(
                        "/api/v1/zenkb/feedback",
                        json={
                            "search_space_id": 5,
                            "request_id": resolved["request_id"],
                            "chunk_id": resolved["chunk_id"],
                            "relevance": "relevant",
                        },
                    )
                    assert feedback_resp.status_code == 200
                    assert feedback_resp.json()["accepted"] is True
                    assert feedback_route.call_count == 1
    finally:
        await client.aclose()
