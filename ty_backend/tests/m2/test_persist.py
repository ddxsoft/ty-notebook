def test_persist(probe):
    probe("""
from app import db
from app.app import app
from app.tasks.chat.stream_new_chat import persist_chat_turn, StaleThreadError
from sqlalchemy import delete,select
from unittest.mock import patch
from uuid import uuid4
import pytest

async def test():
    async with app.router.lifespan_context(app):
        ident,_=await seed()
        async def save():
            await persist_chat_turn(identity=ident,turn_id=str(uuid4()),checkpoint_id="cp",
                user_query="hello",assistant_text="hi",citations={},zenkb_metrics=[])
        with patch.object(db.AsyncSession,"commit",side_effect=RuntimeError("fail")):
            with pytest.raises(RuntimeError,match="fail"): await save()
        await save()
        async with db.async_session_maker() as s:
            assert len((await s.scalars(select(db.NewChatMessage))).all())==2
            await s.execute(delete(db.NewChatThread))
            s.add(db.NewChatThread(id=ident.chat_id,search_space_id=ident.search_space_id))
            await s.commit()
        with pytest.raises(StaleThreadError): await save()
        async with db.async_session_maker() as s:
            assert (await s.get(db.NewChatThread,ident.chat_id)).title=="New Chat"
            assert not (await s.scalars(select(db.NewChatMessage))).all()
asyncio.run(test())
""")
