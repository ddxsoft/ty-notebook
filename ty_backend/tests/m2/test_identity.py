def test_identity(probe):
    probe("""
from app.agents.new_chat.thread_identity import saver_key,hold_thread,_locks
from app.agents.new_chat.checkpointer import get_checkpointer, close_checkpointer
from langgraph.checkpoint.base import empty_checkpoint
from uuid import uuid4
import pytest

async def test():
    a,b,c=map(str,[uuid4(),uuid4(),uuid4()])
    key=saver_key(1,a,b)
    assert saver_key(1,None,None)=="1"
    with pytest.raises(ValueError): saver_key(1,a,None)
    saver=await get_checkpointer()
    def cfg(k): return {"configurable":{"thread_id":k,"checkpoint_ns":""}}
    try:
        await saver.aput(cfg(key),empty_checkpoint(),{}, {})
        for other in [saver_key(1,c,b),saver_key(1,a,c)]:
            assert await saver.aget_tuple(cfg(other)) is None
    finally:
        await close_checkpointer()
    entered=asyncio.Event()
    async def wait(k):
        async with hold_thread(k):
            entered.set()
    async with hold_thread(key):
        waiter=asyncio.create_task(wait(key))
        cancelled=asyncio.create_task(wait(key))
        await asyncio.sleep(0)
        assert not entered.is_set()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError): await cancelled
        await asyncio.wait_for(wait("other"),2)
        assert not waiter.done()
    await waiter
    assert not _locks
asyncio.run(test())
""")
