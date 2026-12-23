"""Unit tests verifying stream_new_chat wires ZenKBClient and two-tier scope into TaiyiContext."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage

from app.services.zenkb_client import ZenKBCollection, ZenKBStatusSnapshot
from app.tasks.chat import stream_new_chat as stream_new_chat_module
from app.tasks.chat.stream_new_chat import stream_new_chat

COL_1 = "11111111-1111-1111-1111-111111111111"
COL_2 = "22222222-2222-2222-2222-222222222222"
STALE_COL = "99999999-9999-9999-9999-999999999999"


@pytest.fixture(autouse=True)
def _stub_persist_chat_turn(monkeypatch):
    async def _noop(**_kwargs):
        return None

    monkeypatch.setattr(stream_new_chat_module, "persist_chat_turn", _noop)


@pytest.mark.asyncio
async def test_stream_new_chat_populates_zenkb_scope_when_ready():
    captured = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["context"] = context
            yield (
                "updates",
                {"model": {"messages": [AIMessage(content="ok")]}},
            )

    mock_space = MagicMock(zenkb_collection_ids=[COL_1])
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result

    mock_zenkb = AsyncMock()
    mock_zenkb.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(ZenKBCollection(id=COL_1, title="Tech Docs"),),
        reason="ok",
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
            return_value=FakeAgent(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_zenkb_client",
            return_value=mock_zenkb,
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
    ):
        _ = [
            c
            async for c in stream_new_chat(
                user_query="test",
                search_space_id=10,
                chat_id=20,
                session=fake_session,
                user_id="u1",
            )
        ]

    ctx = captured["context"]
    assert ctx.zenkb_enabled_for_space is True
    assert ctx.zenkb_allowed_collections == (COL_1,)
    assert ctx.zenkb_collection_catalog == ((COL_1, "Tech Docs"),)


@pytest.mark.asyncio
async def test_stream_new_chat_explicit_empty_binding_disables_zenkb_scope():
    captured = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["context"] = context
            yield (
                "updates",
                {"model": {"messages": [AIMessage(content="done")]}},
            )

    mock_space = MagicMock(zenkb_collection_ids=[])
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result
    mock_zenkb = AsyncMock()
    mock_zenkb.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(ZenKBCollection(id=COL_1, title="Tech Docs"),),
        reason="ok",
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
            return_value=FakeAgent(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_zenkb_client",
            return_value=mock_zenkb,
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
    ):
        _ = [
            chunk
            async for chunk in stream_new_chat(
                user_query="local only",
                search_space_id=10,
                chat_id=20,
                session=fake_session,
                user_id="u1",
            )
        ]

    ctx = captured["context"]
    assert ctx.zenkb_enabled_for_space is False
    assert ctx.zenkb_allowed_collections == ()
    assert ctx.zenkb_collection_catalog == ()
    mock_zenkb.refresh_status.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_stream_new_chat_intersects_global_defaults_with_authorized():
    captured = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["context"] = context
            yield (
                "updates",
                {"model": {"messages": [AIMessage(content="done")]}},
            )

    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = None
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result
    mock_zenkb = AsyncMock()
    mock_zenkb.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(
            ZenKBCollection(id=COL_1, title="Tech Docs"),
            ZenKBCollection(id=COL_2, title="Product Docs"),
        ),
        reason="ok",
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
            return_value=FakeAgent(),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_zenkb_client",
            return_value=mock_zenkb,
        ),
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", True),
        patch(
            "app.tasks.chat.stream_new_chat.config.ZENKB_COLLECTION_IDS",
            (COL_2.upper(), STALE_COL),
        ),
    ):
        _ = [
            chunk
            async for chunk in stream_new_chat(
                user_query="inherit global",
                search_space_id=10,
                chat_id=20,
                session=fake_session,
                user_id="u1",
            )
        ]

    ctx = captured["context"]
    assert ctx.zenkb_enabled_for_space is True
    assert ctx.zenkb_allowed_collections == (COL_2,)
    assert ctx.zenkb_collection_catalog == ((COL_2, "Product Docs"),)


@pytest.mark.asyncio
async def test_stream_new_chat_disabled_globally_skips_zenkb_lookup():
    captured = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["context"] = context
            yield (
                "updates",
                {"model": {"messages": [AIMessage(content="done")]}},
            )

    fake_session = AsyncMock()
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
        patch("app.tasks.chat.stream_new_chat.get_zenkb_client") as mock_get_client,
        patch("app.tasks.chat.stream_new_chat.config.ZENKB_ENABLED", False),
    ):
        _ = [
            chunk
            async for chunk in stream_new_chat(
                user_query="disabled",
                search_space_id=10,
                chat_id=20,
                session=fake_session,
                user_id="u1",
            )
        ]

    fake_session.execute.assert_not_awaited()
    mock_get_client.assert_not_called()
    ctx = captured["context"]
    assert ctx.zenkb_enabled_for_space is False
    assert ctx.zenkb_client is None
    assert ctx.zenkb_allowed_collections == ()


@pytest.mark.asyncio
async def test_lifespan_initializes_and_closes_zenkb_client():
    from app.app import lifespan

    events = []

    def async_marker(name, result=None):
        async def _marker(*args, **kwargs):
            events.append(name)
            return result

        return _marker

    with (
        patch(
            "app.app.verify_database_startup",
            new=async_marker("verify_database_startup"),
        ),
        patch(
            "app.app.setup_checkpointer_tables",
            new=async_marker("setup_checkpointer_tables"),
        ),
        patch("app.app.init_zenkb_client", new=async_marker("init_zenkb_client")),
        patch("app.app.close_zenkb_client", new=async_marker("close_zenkb_client")),
        patch(
            "app.app.setup_memory_store_tables",
            new=async_marker("setup_memory_store_tables"),
        ),
        patch("app.app.close_memory_store", new=async_marker("close_memory_store")),
        patch(
            "app.app.close_checkpointer",
            new=async_marker("close_checkpointer"),
        ),
        patch(
            "app.app.clear_agent_cache",
            side_effect=lambda: events.append("clear_agent_cache"),
        ),
        patch("app.app.config.DEV_AUTO_USER", False),
    ):
        async with lifespan(SimpleNamespace()):
            events.append("yield")

    assert events == [
        "verify_database_startup",
        "setup_checkpointer_tables",
        "setup_memory_store_tables",
        "init_zenkb_client",
        "yield",
        "clear_agent_cache",
        "close_zenkb_client",
        "close_memory_store",
        "close_checkpointer",
    ]
