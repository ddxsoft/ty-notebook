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
        await graph.aupdate_state(cfg,{"messages":[HumanMessage(content="discard")]})
    async with app.router.lifespan_context(app):
        saver=await get_checkpointer()
        graph=builder.compile(checkpointer=saver)
        history=await reconcile_turn(ident,graph)
        assert [m.content for m in history]==["question","answer"]
        assert not history[-1].tool_calls and calls==[1]
        assert await saver.aget_tuple(cfg) is None
        assert len(await reconcile_turn(ident,graph))==2
asyncio.run(test())
""")
