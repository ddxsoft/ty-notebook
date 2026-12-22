"""Unit tests verifying stream_new_chat passes TaiyiContext via runtime context."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessageChunk

from app.agents.new_chat.context import TaiyiContext
from app.tasks.chat.stream_new_chat import stream_new_chat


@pytest.mark.asyncio
async def test_stream_new_chat_passes_taiyi_context_and_reuses_cached_agent():
    captured: dict = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["input_state"] = input_state
            captured["config"] = config
            captured["context"] = context
            captured["stream_mode"] = stream_mode
            yield (
                "messages",
                (AIMessageChunk(content="Hello!"), {"langgraph_node": "model"}),
            )

    fake_agent = FakeAgent()
    fake_llm = MagicMock()
    fake_cp = MagicMock()
    fake_session = AsyncMock()

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=fake_llm),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=fake_cp),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_memory_store",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_research_llm",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=fake_agent,
        ) as mock_get_agent,
        patch(
            "app.tasks.chat.stream_new_chat.persist_chat_turn",
            new=AsyncMock(),
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        chunks = [
            chunk
            async for chunk in stream_new_chat(
                user_query="Hi",
                search_space_id=15,
                chat_id=88,
                session=fake_session,
                user_id="user-xyz",
            )
        ]

    assert any("Hello!" in c for c in chunks)
    mock_get_agent.assert_called_once_with(
        llm=fake_llm,
        checkpointer=fake_cp,
        store=None,
        research_llm=None,
    )
    assert "search_space_id" not in captured["input_state"]
    assert captured["config"]["configurable"]["thread_id"] == "88"
    assert set(captured["stream_mode"]) == {"messages", "updates", "custom"}

    ctx = captured["context"]
    assert isinstance(ctx, TaiyiContext)
    assert ctx.search_space_id == 15
    assert ctx.user_id == "user-xyz"
    assert ctx.thread_id == "88"
    assert ctx.session_maker is not None
