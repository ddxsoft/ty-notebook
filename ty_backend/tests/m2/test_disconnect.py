def test_disconnect_and_revocation(probe):
    probe("""
import pytest
from unittest.mock import patch
from fastapi import HTTPException
from sqlalchemy import delete
from app.app import app
from app import db
from app.routes.new_chat_routes import handle_new_chat
from app.schemas.new_chat import NewChatRequest
from app.agents.new_chat.thread_identity import _locks
from app.tasks.chat.stream_new_chat import persist_chat_turn
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

class Model(GenericFakeChatModel):
    def bind_tools(self,*args,**kwargs):
        return self

async def test():
    async with app.router.lifespan_context(app):
        ident,_=await seed()
        async with db.async_session_maker() as s:
            user=await s.get(db.User,ident.user_id)
            response=await handle_new_chat(NewChatRequest(chat_id=ident.chat_id,
                search_space_id=ident.search_space_id,user_query="stop"),s,user)
            async def disconnect(event):
                if event["type"]=="http.response.body":
                    raise OSError("disconnected")
            with patch("app.tasks.chat.stream_new_chat.get_agent_llm",return_value=Model(messages=iter(["x"]))),patch("app.tasks.chat.stream_new_chat.get_research_llm",return_value=None):
                with pytest.raises(OSError):
                    await response.stream_response(disconnect)
            leaked=bool(_locks)
            await response.body_iterator.aclose()
            assert not leaked
            await s.execute(delete(db.SearchSpaceMembership))
            await s.commit()
        with pytest.raises(HTTPException) as denied:
            await persist_chat_turn(identity=ident,turn_id="t",checkpoint_id="cp",
                user_query="x",assistant_text="y",citations={},zenkb_metrics=[])
        assert denied.value.status_code==403
asyncio.run(test())
""")
