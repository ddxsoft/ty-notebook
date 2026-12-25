"""Verify that a fresh chat process can cite a Local note saved before restart."""


def test_chat_retrieves_persisted_chunks_after_restart(probe):
    setup = """
import httpx
from sqlalchemy import select
from app import db
from app.app import app
from app.users import get_jwt_strategy

async def credentials():
    async with db.async_session_maker() as session:
        user = await session.scalar(select(db.User).where(db.User.email == "owner@example.invalid"))
        thread = await session.scalar(select(db.NewChatThread))
        token = await get_jwt_strategy().write_token(user)
        return thread, {"Authorization": "Bearer " + token}
"""
    probe(
        setup
        + """
from seed_data import seed

async def save():
    async with app.router.lifespan_context(app):
        await seed()
        thread, headers = await credentials()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                f"/api/v1/search-spaces/{thread.search_space_id}/notes", headers=headers,
                json={"title":"琴谱记录", "blocknote_document":[{"type":"paragraph",
                    "content":[{"type":"text","text":"古琴谱的代号为青竹松风","styles":{}}],"children":[]}]},
            )
            assert response.status_code == 200, response.text

asyncio.run(save())
"""
    )
    probe(
        setup
        + """
import json
from unittest.mock import patch
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk

seen = []
class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        results = [m.content for m in messages if isinstance(m, ToolMessage)]
        if not results:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[{
                "name":"search_knowledge_base", "args":json.dumps({"query":"古琴谱"}),
                "id":"lookup-note", "index":0, "type":"tool_call_chunk",
            }]))
        else:
            seen.extend(results)
            yield ChatGenerationChunk(message=AIMessageChunk(content="检索完成"))

async def ask():
    async with app.router.lifespan_context(app):
        thread, headers = await credentials()
        async with db.async_session_maker() as session:
            chunk_id = (await session.scalars(select(db.Chunk.id))).one()
        model = Model(messages=iter([]))
        with patch("app.tasks.chat.stream_new_chat.get_agent_llm", return_value=model), patch(
            "app.tasks.chat.stream_new_chat.get_research_llm", return_value=None
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/api/v1/new_chat", headers=headers, json={
                    "chat_id":thread.id, "search_space_id":thread.search_space_id,
                    "user_query":"古琴谱的代号是什么\uff1f",
                })
        assert response.status_code == 200, response.text
        lines = [line for line in response.text.splitlines() if line.startswith("data: ")]
        assert lines[-1] == "data: [DONE]", lines
        events = [json.loads(line[6:])["type"] for line in lines[:-1]]
        assert events.count("finish") == 1 and "error" not in events, lines
        assert any("青竹松风" in item and f"id='{chunk_id}'" in item for item in seen), (seen, events)

asyncio.run(ask())
"""
    )
