def test_memory(probe):
    probe("""
from app.agents.new_chat.memory_store import get_memory_store, close_memory_store
from app.agents.new_chat.backends import build_taiyi_backend, taiyi_memory_namespace
from langgraph.store.sqlite.aio import AsyncSqliteStore
from langgraph.store.base import PutOp, GetOp
from types import SimpleNamespace
from unittest.mock import patch
from app.config import config

async def test():
    with patch("aiosqlite.connect",side_effect=AssertionError):
        assert await get_memory_store() is None
    backend = build_taiyi_backend()
    assert "/memories/" not in backend.routes
    assert (await backend.awrite("/memories/x","x")).error
    for path in ["/skills/x", "//skills/x", "/a/../skills/x"]:
        assert (await backend.awrite(path,"x")).error
        assert (await backend.adelete(path)).error
    config.LONG_TERM_MEMORY_ENABLED = True
    try:
        store = await get_memory_store()
        assert isinstance(store, AsyncSqliteStore)
        backend = build_taiyi_backend(include_memories=True,store=store)
        for space,user,value in [(7,"u1","first"),(8,"u1","second"),(7,"u2","third")]:
            runtime = SimpleNamespace(context=SimpleNamespace(search_space_id=space,user_id=user),store=store)
            with patch("deepagents.backends.store.get_runtime",return_value=runtime):
                assert not (await backend.awrite("/memories/x",value)).error
                assert not (await backend.aread("/memories/x")).error
                assert (await backend.als("/memories/")).entries
                assert (await backend.agrep(value,path="/memories/")).matches
                assert not (await backend.aedit("/memories/x",value,"edited")).error
                if space==8:
                    assert not (await backend.adelete("/memories/x")).error
        ns=("spaces","7","users","u1","memories")
        await store.abatch([PutOp(ns,"k",{"v":1})])
        assert (await store.abatch([GetOp(ns,"k")]))[0].value == {"v":1}
        await close_memory_store()
        store=await get_memory_store()
        assert await store.aget(ns,"k")
        assert not await store.asearch(("spaces","8"))
        assert len(await store.asearch(ns))==2
    finally:
        await close_memory_store()

asyncio.run(test())
""")
