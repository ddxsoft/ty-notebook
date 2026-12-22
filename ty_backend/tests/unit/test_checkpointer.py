"""Unit tests for pooled PostgreSQL checkpointer lifecycle."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.new_chat import checkpointer as cp


@pytest.fixture(autouse=True)
async def reset_checkpointer_globals():
    cp._pool = None
    cp._checkpointer = None
    cp._checkpointer_initialized = False
    yield
    cp._pool = None
    cp._checkpointer = None
    cp._checkpointer_initialized = False


def test_get_postgres_connection_string_strips_asyncpg():
    with patch.object(
        cp.config,
        "DATABASE_URL",
        "postgresql+asyncpg://user:pass@localhost:5432/taiyi",
    ):
        assert (
            cp.get_postgres_connection_string()
            == "postgresql://user:pass@localhost:5432/taiyi"
        )


@pytest.mark.asyncio
async def test_get_checkpointer_uses_async_connection_pool_and_closes_cleanly():
    fake_pool = MagicMock()
    fake_pool.open = AsyncMock()
    fake_pool.close = AsyncMock()

    fake_saver = MagicMock()
    fake_saver.setup = AsyncMock()

    with (
        patch.object(
            cp.config,
            "DATABASE_URL",
            "postgresql+asyncpg://user:pass@localhost:5432/taiyi",
        ),
        patch(
            "app.agents.new_chat.checkpointer.AsyncConnectionPool",
            return_value=fake_pool,
        ) as mock_pool_cls,
        patch(
            "app.agents.new_chat.checkpointer.AsyncPostgresSaver",
            return_value=fake_saver,
        ) as mock_saver_cls,
    ):
        saver_1 = await cp.get_checkpointer()
        saver_2 = await cp.get_checkpointer()

        assert saver_1 is fake_saver
        assert saver_2 is fake_saver
        mock_pool_cls.assert_called_once()
        _, kwargs = mock_pool_cls.call_args
        assert kwargs["open"] is False
        assert kwargs["kwargs"]["autocommit"] is True
        assert kwargs["kwargs"]["prepare_threshold"] == 0
        fake_pool.open.assert_awaited_once()
        mock_saver_cls.assert_called_once_with(fake_pool)
        fake_saver.setup.assert_awaited_once()

        await cp.close_checkpointer()
        fake_pool.close.assert_awaited_once()
        assert cp._pool is None
        assert cp._checkpointer is None
