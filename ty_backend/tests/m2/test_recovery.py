def test_recovery(probe):
    probe("""
from app.app import app
from app.agents.new_chat.turn_recovery import reconcile_turn, completed_checkpoint
from app.tasks.chat.stream_new_chat import persist_chat_turn
from app.agents.new_chat.checkpointer import get_checkpointer
from langgraph.graph import StateGraph, MessagesState, START
from langchain_core.messages import AIMessage,HumanMessage,ToolMessage
from uuid import uuid4

calls=[]
def tool(state):
    calls.append(1)
    return {"messages":[AIMessage(content="",tool_calls=[dict(name="count",id="1",args={})]),
                        ToolMessage(content="ok",tool_call_id="1"),AIMessage(content="answer")]}
builder=StateGraph(MessagesState)
builder.add_node("count",tool)
builder.add_edge(START,"count")

async def test():
    async with app.router.lifespan_context(app):
        ident,_=await seed()
        saver=await get_checkpointer()
        graph=builder.compile(checkpointer=saver)
        turn=str(uuid4())
        cfg={"configurable":{"thread_id":ident.saver_key},"metadata":{"turn_id":turn}}
        assert await reconcile_turn(ident,graph)==[]
        await graph.ainvoke({"messages":[HumanMessage(content="question")]},cfg)
        cp=await completed_checkpoint(ident,graph,turn)
        await persist_chat_turn(identity=ident,turn_id=turn,checkpoint_id=cp,user_query="question",
            assistant_text="answer",citations={"a":{}},zenkb_metrics=[])
        assert await reconcile_turn(ident,graph)==[]
        from app.schemas.new_chat import NewChatMessageRead
        from app import db
        from sqlalchemy import select
        async with db.async_session_maker() as session:
            msg=await session.scalar(select(db.NewChatMessage).where(db.NewChatMessage.role==db.NewChatMessageRole.ASSISTANT))
            public=NewChatMessageRead.model_validate(msg).content
            assert public["citations"]=={"a":{}} and "_ty_turn" not in public
        await graph.aupdate_state(cfg,{"messages":[HumanMessage(content="discard")]})
    async with app.router.lifespan_context(app):
        saver=await get_checkpointer()
        graph=builder.compile(checkpointer=saver)
        history=await reconcile_turn(ident,graph)
        assert [m.content for m in history]==["question","answer"]
        assert not history[-1].tool_calls and calls==[1]
        assert await saver.aget_tuple(cfg) is None
        assert len(await reconcile_turn(ident,graph))==2
        # A failed turn after the tool cannot be resumed from a pending node.
        interrupted=StateGraph(MessagesState)
        interrupted.add_node("tool",tool)
        interrupted.add_node("pending",lambda state: calls.append(999))
        interrupted.add_edge(START,"tool")
        interrupted.add_edge("tool","pending")
        partial=interrupted.compile(checkpointer=saver,interrupt_before=["pending"])
        cfg["metadata"]["turn_id"]=str(uuid4())
        await partial.ainvoke({"messages":[HumanMessage(content="uncommitted")]},cfg)
        assert (await partial.aget_state(cfg)).next
    async with app.router.lifespan_context(app):
        saver=await get_checkpointer()
        graph=builder.compile(checkpointer=saver)
        assert [m.content for m in await reconcile_turn(ident,graph)]==["question","answer"]
        assert calls==[1,1] and not await saver.aget_tuple(cfg)
asyncio.run(test())
""")
