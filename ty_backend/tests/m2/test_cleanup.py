def test_cleanup(probe):
    probe(
        """
from app.app import app
from app import db
from app.routes.new_chat_routes import delete_thread
from app.routes.search_spaces_routes import delete_search_space
from app.agents.new_chat.memory_store import get_memory_store
from app.agents.new_chat.checkpointer import get_checkpointer
from langgraph.checkpoint.base import empty_checkpoint

async def test():
    async with app.router.lifespan_context(app):
        ident,other=await seed()
        saver=await get_checkpointer()
        store=await get_memory_store()
        cfg={"configurable":{"thread_id":ident.saver_key,"checkpoint_ns":""}}
        await saver.aput(cfg,empty_checkpoint(),{}, {})
        ns=("spaces",str(ident.search_space_id),"users",str(ident.user_id),"memories")
        keep=("spaces",ns[1]+"0",*ns[2:])
        for key in (ns,keep,(*ns[:3],str(other),"memories")):
            await store.aput(key,"k",{"a":1})
        async with db.async_session_maker() as s:
            user=await s.get(db.User,ident.user_id)
            from app.agents.new_chat.thread_identity import hold_chat
            async with hold_chat(ident):
                task=asyncio.create_task(delete_thread(ident.chat_id,s,user))
                await asyncio.sleep(0.1)
                assert not task.done()
            await task
            assert await saver.aget_tuple(cfg) is None
            assert await store.aget(ns,"k")
            await delete_search_space(ident.search_space_id,s,await s.get(db.User,ident.user_id))
            assert not await store.asearch(ns[:2])
            assert await store.aget(keep,"k")
    async with app.router.lifespan_context(app):
        assert not await (await get_checkpointer()).aget_tuple(cfg)
asyncio.run(test())
""",
        LONG_TERM_MEMORY_ENABLED="TRUE",
    )
