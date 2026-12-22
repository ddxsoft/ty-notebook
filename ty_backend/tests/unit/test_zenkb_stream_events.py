"""Unit tests for custom SSE formatters and ZenKB stream_writer emission."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langgraph.prebuilt.tool_node import ToolCallRequest

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import ZenKBResilienceMiddleware
from app.agents.new_chat.tools.zenkb import create_search_zenkb_tool
from app.services.new_streaming_service import VercelStreamingService
from app.services.zenkb_client import ZenKBTimeoutError

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHK_1 = "44444444-4444-4444-4444-444444444444"


def _parse_sse(frame: str) -> dict:
    assert frame.startswith("data: ")
    return json.loads(frame[len("data: ") :].strip())


def test_streaming_service_formats_zenkb_and_citation_data_parts():
    svc = VercelStreamingService()

    metrics_frame = _parse_sse(
        svc.format_zenkb_metrics(
            {"hits": 3, "duration_ms": 215.4, "ranking_method": "model_rerank"}
        )
    )
    assert metrics_frame["type"] == "data-zenkb-metrics"
    assert metrics_frame["data"]["hits"] == 3

    cit_frame = _parse_sse(svc.format_citation_map({"zk-1": {"chunk_id": CHK_1}}))
    assert cit_frame["type"] == "data-citation-map"
    assert cit_frame["data"]["entries"]["zk-1"]["chunk_id"] == CHK_1

    sub_frame = _parse_sse(
        svc.format_subagent_status({"name": "zenkb_researcher", "status": "running"})
    )
    assert sub_frame["type"] == "data-subagent-status"


@pytest.mark.asyncio
async def test_search_zenkb_emits_metrics_and_citation_map_via_stream_writer():
    emitted: list[dict] = []
    mock_client = AsyncMock()
    mock_client.search.return_value = {
        "request_id": "req-m3-1",
        "status": "ok",
        "ranking_method": "model_rerank",
        "reranker": {
            "model_name": "Qwen3-Reranker-4B",
            "protocol": "qwen_native",
        },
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
                "chunk_id": CHK_1,
                "title": "Design.pdf",
                "text": "Verified evidence.",
                "locator": {
                    "page_start": 7,
                    "page_end": 7,
                    "start_line": 1,
                    "end_line": 5,
                },
                "citation": {"reference": "hmac-ref-1"},
                "ranking_method": "model_rerank",
                "rerank_score": 0.91,
                "truncated": False,
            }
        ],
    }

    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_enabled_for_space=True,
    )
    runtime = SimpleNamespace(context=ctx, stream_writer=emitted.append)

    tool = create_search_zenkb_tool()
    await tool.coroutine(query="evidence", top_k=5, runtime=runtime)

    event_types = [e["type"] for e in emitted]
    assert "zenkb_metrics" in event_types
    assert "citation_map" in event_types

    metrics = next(e for e in emitted if e["type"] == "zenkb_metrics")
    assert metrics["hits"] == 1
    assert metrics["reranker_model"] == "Qwen3-Reranker-4B"
    assert metrics["stage_timings_ms"]["rerank_ms"] == 210.0

    cit_map = next(e for e in emitted if e["type"] == "citation_map")
    assert "zk-1" in cit_map["entries"]
    assert cit_map["entries"]["zk-1"]["reference"] == "hmac-ref-1"


@pytest.mark.asyncio
async def test_resilience_middleware_emits_zenkb_warning_event():
    emitted: list[dict] = []
    mw = ZenKBResilienceMiddleware()
    req = ToolCallRequest(
        tool_call={"name": "search_zenkb", "args": {"query": "x"}, "id": "call_1"},
        tool=None,
        state={},
        runtime=SimpleNamespace(context=None, stream_writer=emitted.append),
    )

    async def fail(_):
        raise ZenKBTimeoutError("deadline exceeded")

    await mw.awrap_tool_call(req, fail)
    assert len(emitted) == 1
    assert emitted[0]["type"] == "zenkb_warning"
    assert emitted[0]["code"] == "timeout"
