import pytest


@pytest.mark.parametrize("zen", ["TRUE", "FALSE"])
def test_lifespan(probe, zen):
    probe(
        """
from app.app import app
from app.agents.new_chat.checkpointer import get_checkpointer, close_checkpointer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.checkpoint.base import empty_checkpoint
from unittest.mock import patch
from contextlib import suppress

async def test():
    patch("app.agents.new_chat.checkpointer.AsyncConnectionPool", side_effect=AssertionError("PG")).start()
    cfg = {"configurable": {"thread_id":"test","checkpoint_ns":""}}
    with patch("app.app.setup_memory_store_tables", side_effect=RuntimeError("store")):
        with suppress(RuntimeError):
            async with app.router.lifespan_context(app):
                assert False
    with suppress(LookupError):
        async with app.router.lifespan_context(app):
            saver = await get_checkpointer()
            assert isinstance(saver, AsyncSqliteSaver)
            assert saver is await get_checkpointer()
            for name, value in dict(foreign_keys=1, busy_timeout=5000,
                                    synchronous=1,journal_mode="wal").items():
                assert (await saver.conn.execute_fetchall("pragma "+name))[0][0] == value
            await saver.aput(cfg, empty_checkpoint(), {}, {})
            raise LookupError()
    assert not saver.conn._running
    async with app.router.lifespan_context(app):
        reopened = await get_checkpointer()
        assert reopened is not saver and await reopened.aget_tuple(cfg)
    await close_checkpointer()
    assert not reopened.conn._running
    from app.infrastructure.database.local import LocalDatabaseError
    import sqlite3
    import pytest
    with sqlite3.connect(settings.checkpoint_path) as conn:
        conn.execute("UPDATE local_instance SET instance_id='swapped'")
    conn.close()
    with pytest.raises(LocalDatabaseError):
        await get_checkpointer()
    settings.checkpoint_path.unlink()
    with pytest.raises(LocalDatabaseError):
        await get_checkpointer()
    assert not settings.checkpoint_path.exists()

asyncio.run(test())
""",
        ZENKB_ENABLED=zen,
    )
