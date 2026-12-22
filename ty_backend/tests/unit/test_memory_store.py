"""Unit tests for AsyncPostgresStore lifecycle and strict (space, user) memory isolation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore

from app.agents.new_chat import memory_store as ms
from app.agents.new_chat.backends import build_taiyi_backend, taiyi_memory_namespace
from app.agents.new_chat.context import TaiyiContext
from app.tasks.chat import stream_new_chat as stream_new_chat_module


@pytest.fixture(autouse=True)
def reset_memory_store_globals():
    ms._store_pool = None
    ms._store = None
    ms._store_initialized = False
    yield
    ms._store_pool = None
    ms._store = None
    ms._store_initialized = False


def _read_content(result) -> str:
    assert result.error is None
    assert result.file_data is not None
    return result.file_data["content"]


@pytest.mark.asyncio
async def test_memory_store_noop_when_disabled():
    with (
        patch.object(ms.config, "LONG_TERM_MEMORY_ENABLED", False),
        patch("app.agents.new_chat.memory_store.AsyncConnectionPool") as mock_pool_cls,
        patch("app.agents.new_chat.memory_store.AsyncPostgresStore") as mock_store_cls,
    ):
        assert await ms.get_memory_store() is None
    mock_pool_cls.assert_not_called()
    mock_store_cls.assert_not_called()


@pytest.mark.asyncio
async def test_memory_store_uses_dict_row_pool_and_closes_cleanly():
    fake_pool = MagicMock()
    fake_pool.open = AsyncMock()
    fake_pool.close = AsyncMock()

    fake_store = MagicMock()
    fake_store.setup = AsyncMock()

    with (
        patch.object(ms.config, "LONG_TERM_MEMORY_ENABLED", True),
        patch.object(
            ms.config,
            "DATABASE_URL",
            "postgresql+asyncpg://user:pass@localhost:5432/taiyi",
        ),
        patch(
            "app.agents.new_chat.memory_store.AsyncConnectionPool",
            return_value=fake_pool,
        ) as mock_pool_cls,
        patch(
            "app.agents.new_chat.memory_store.AsyncPostgresStore",
            return_value=fake_store,
        ) as mock_store_cls,
    ):
        s1 = await ms.get_memory_store()
        s2 = await ms.get_memory_store()
        assert s1 is fake_store
        assert s2 is fake_store
        mock_pool_cls.assert_called_once()
        _, kwargs = mock_pool_cls.call_args
        assert kwargs["conninfo"] == "postgresql://user:pass@localhost:5432/taiyi"
        assert kwargs["open"] is False
        assert kwargs["kwargs"]["autocommit"] is True
        assert kwargs["kwargs"]["prepare_threshold"] == 0
        assert "row_factory" in kwargs["kwargs"]
        fake_pool.open.assert_awaited_once()
        mock_store_cls.assert_called_once_with(fake_pool)
        fake_store.setup.assert_awaited_once()

        await ms.close_memory_store()
        fake_pool.close.assert_awaited_once()
        assert ms._store is None
        assert ms._store_pool is None
        assert ms._store_initialized is False


def test_memory_namespace_strictly_isolates_spaces_and_users():
    store = InMemoryStore()
    backend = build_taiyi_backend(
        include_skills=False,
        include_memories=True,
        store=store,
    )
    rt_s1_u1 = SimpleNamespace(
        context=TaiyiContext(
            search_space_id=1, user_id="u1", thread_id="t1", session_maker=None
        )
    )
    rt_s2_u1 = SimpleNamespace(
        context=TaiyiContext(
            search_space_id=2, user_id="u1", thread_id="t2", session_maker=None
        )
    )
    rt_s1_u2 = SimpleNamespace(
        context=TaiyiContext(
            search_space_id=1, user_id="u2", thread_id="t3", session_maker=None
        )
    )

    ns_1 = taiyi_memory_namespace(rt_s1_u1)
    ns_2 = taiyi_memory_namespace(rt_s2_u1)
    ns_3 = taiyi_memory_namespace(rt_s1_u2)
    assert len({ns_1, ns_2, ns_3}) == 3
    assert ns_1 == ("spaces", "1", "users", "u1", "memories")

    # Write into Space 1 / User 1 via StoreBackend and verify Space 2 / User 2 cannot read it
    store_backend = backend.routes["/memories/"]
    with patch("deepagents.backends.store.get_runtime", return_value=rt_s1_u1):
        write_res = store_backend.write(
            "/prefs.md", "Prefer concise Chinese bullet points."
        )
        assert write_res.error is None

    with patch("deepagents.backends.store.get_runtime", return_value=rt_s1_u1):
        read_ok = store_backend.read("/prefs.md")
        assert "concise Chinese" in _read_content(read_ok)

    with patch("deepagents.backends.store.get_runtime", return_value=rt_s2_u1):
        read_other_space = store_backend.read("/prefs.md")
        assert read_other_space.error is not None

    with patch("deepagents.backends.store.get_runtime", return_value=rt_s1_u2):
        read_other_user = store_backend.read("/prefs.md")
        assert read_other_user.error is not None


def test_memory_namespace_normalizes_unsafe_values_and_requires_context():
    rt = SimpleNamespace(
        context=TaiyiContext(
            search_space_id="space/1",
            user_id="user:1@example.com",
            thread_id="t1",
            session_maker=None,
        )
    )
    assert taiyi_memory_namespace(rt) == (
        "spaces",
        "space_1",
        "users",
        "user:1@example.com",
        "memories",
    )
    with pytest.raises(ValueError, match="TaiyiContext"):
        taiyi_memory_namespace(SimpleNamespace(context=None))


@pytest.mark.asyncio
async def test_stream_new_chat_passes_memory_store_and_research_llm():
    captured: dict = {}

    class FakeAgent:
        async def astream(self, input_state, *, config, context, stream_mode):
            captured["context"] = context
            yield (
                "updates",
                {"model": {"messages": [AIMessage(content="done")]}},
            )

    fake_llm = MagicMock(name="main_llm")
    fake_checkpointer = MagicMock(name="checkpointer")
    fake_store = MagicMock(name="memory_store")
    fake_research_llm = MagicMock(name="research_llm")

    async def noop_persist(**_kwargs):
        return None

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=fake_llm),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=fake_checkpointer),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_memory_store",
            new=AsyncMock(return_value=fake_store),
        ) as mock_memory_store,
        patch(
            "app.tasks.chat.stream_new_chat.get_research_llm",
            new=AsyncMock(return_value=fake_research_llm),
        ) as mock_research_llm,
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            return_value=FakeAgent(),
        ) as mock_get_agent,
        patch(
            "app.tasks.chat.stream_new_chat.persist_chat_turn",
            side_effect=noop_persist,
        ),
        patch.object(stream_new_chat_module.config, "ZENKB_ENABLED", False),
    ):
        _ = [
            chunk
            async for chunk in stream_new_chat_module.stream_new_chat(
                user_query="remember my preference",
                search_space_id=3,
                chat_id=9,
                session=AsyncMock(),
                user_id="u1",
            )
        ]

    mock_memory_store.assert_awaited_once_with()
    mock_research_llm.assert_awaited_once_with()
    mock_get_agent.assert_called_once()
    kwargs = mock_get_agent.call_args.kwargs
    assert kwargs["llm"] is fake_llm
    assert kwargs["checkpointer"] is fake_checkpointer
    assert kwargs["store"] is fake_store
    assert kwargs["research_llm"] is fake_research_llm
    assert captured["context"].search_space_id == 3
    assert captured["context"].user_id == "u1"
