"""SSE acceptance tests for ZenKB tool progress events in stream_new_chat."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.tasks.chat.stream_new_chat import stream_new_chat

SENTINEL = "SIGNED-HMAC-REF-DO-NOT-LEAK-TO-SSE"
RAW_XML = (
    f"<zenkb_search request_id='SECRET-XML-SENTINEL'><document><document_content>"
    f"<chunk id='zk-1' reference='{SENTINEL}'><![CDATA[private snippet body]]></chunk>"
    "</document_content></document></zenkb_search>"
)


@pytest.mark.asyncio
async def test_stream_new_chat_emits_friendly_zenkb_steps_without_raw_xml():
    tool_calls = [
        ("search_zenkb", {"query": "ZenKB acceptance query"}, "run-search"),
        (
            "expand_zenkb_chunk",
            {"citation_key": "zk-1", "before": 1, "after": 1},
            "run-expand",
        ),
        ("read_zenkb_document", {"citation_key": "zk-1"}, "run-read"),
    ]
    events = []
    for tool_name, tool_input, run_id in tool_calls:
        events.append(
            (
                "updates",
                {
                    "model": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": tool_name,
                                        "args": tool_input,
                                        "id": run_id,
                                    }
                                ],
                            )
                        ]
                    }
                },
            )
        )
        events.append(
            (
                "updates",
                {
                    "tools": {
                        "messages": [
                            ToolMessage(
                                content=RAW_XML,
                                tool_call_id=run_id,
                                name=tool_name,
                            )
                        ]
                    }
                },
            )
        )

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            for event in events:
                yield event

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
            return_value=FakeAgent(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.persist_chat_turn",
            new=AsyncMock(),
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        chunks = [
            chunk
            async for chunk in stream_new_chat(
                user_query="How does ZenKB work?",
                search_space_id=1,
                chat_id=2,
                session=AsyncMock(),
                user_id="u1",
            )
        ]

    joined = "\n".join(chunks)
    assert SENTINEL not in joined
    assert "SECRET-XML-SENTINEL" not in joined
    assert "private snippet body" not in joined

    decoded = []
    for chunk in chunks:
        assert chunk.startswith("data: ")
        payload = chunk[len("data: ") :].strip()
        if payload == "[DONE]":
            continue
        decoded.append(json.loads(payload))

    thinking_steps = [
        event["data"] for event in decoded if event.get("type") == "data-thinking-step"
    ]
    expected_titles = (
        "Searching ZenKB",
        "Expanding ZenKB context",
        "Reading ZenKB document",
    )
    for title in expected_titles:
        statuses = {step["status"] for step in thinking_steps if step["title"] == title}
        assert statuses == {"in_progress", "completed"}

    tool_outputs = [
        event
        for event in decoded
        if event.get("type") == "tool-output-available"
        and event.get("toolCallId")
        in {f"call_{run_id[:32]}" for _, _, run_id in tool_calls}
    ]
    assert len(tool_outputs) == 3
    for event in tool_outputs:
        assert set(event["output"]) == {"status", "result_length"}
        assert event["output"]["status"] == "completed"
        assert isinstance(event["output"]["result_length"], int)
