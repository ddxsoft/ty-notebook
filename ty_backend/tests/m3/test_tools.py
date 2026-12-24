"""T7: agent search requires DOCUMENTS_READ and keeps distinct sources."""


def test_tool_requires_document_read(probe) -> None:
    probe(
        r"""
import asyncio
from fastapi import HTTPException
from app import db
from app.agents.new_chat.tools.knowledge_base import search_knowledge_base_async
from app.services.knowledge_base_service import KnowledgeBaseService

async def run():
    async with db.async_session_maker() as session:
        owner = db.User(email="tool-owner@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        denied = db.User(email="tool-denied@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add_all([owner, denied])
        await session.flush()
        space = db.SearchSpace(name="工具权限", user_id=owner.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(user_id=owner.id, search_space_id=space.id, is_owner=True))
        await session.commit()
        sid, denied_id = space.id, denied.id

    calls = 0
    original = KnowledgeBaseService.search_documents
    async def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return []
    KnowledgeBaseService.search_documents = counted
    try:
        async with db.async_session_maker() as session:
            try:
                await search_knowledge_base_async("古琴谱", sid, session, user_id=denied_id)
            except HTTPException as exc:
                assert exc.status_code == 403
            else:
                raise AssertionError("search without DOCUMENTS_READ was allowed")
        assert calls == 0, calls

        async def same_text_different_sources(*args, **kwargs):
            return [
                {"document_id": 101, "content": "相同正文", "score": 1.0,
                 "chunks": [{"chunk_id": 1001, "content": "相同正文"}],
                 "document": {"id": 101, "title": "来源甲", "document_type": "NOTE", "metadata": {"origin": "甲"}},
                 "source": "NOTE"},
                {"document_id": 202, "content": "相同正文", "score": 1.0,
                 "chunks": [{"chunk_id": 2002, "content": "相同正文"}],
                 "document": {"id": 202, "title": "来源乙", "document_type": "NOTE", "metadata": {"origin": "乙"}},
                 "source": "NOTE"},
            ]
        KnowledgeBaseService.search_documents = same_text_different_sources
        async with db.async_session_maker() as session:
            output = await search_knowledge_base_async(
                "相同正文", sid, session, document_types=["NOTE"], top_k=5
            )
        assert output.count("<document>") == 2
        assert "<document_id>101</document_id>" in output
        assert "<document_id>202</document_id>" in output
        assert "id='1001'" in output and "id='2002'" in output
    finally:
        KnowledgeBaseService.search_documents = original

asyncio.run(run())
"""
    )
