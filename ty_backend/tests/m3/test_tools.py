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


def test_real_chunk_links_and_no_external_egress(probe) -> None:
    probe(
        r"""
import asyncio
import httpx
from sqlalchemy import select, text
from app import db
from app.agents.new_chat.tools.knowledge_base import search_knowledge_base_async
from app.infrastructure.database.local_search import sync_projection
from app.services.local_document_write import save_local_text

def forbidden_send(*args, **kwargs):
    raise AssertionError("local search attempted external HTTP egress")

httpx.Client.send = forbidden_send
httpx.AsyncClient.send = forbidden_send

async def run():
    async with db.async_session_maker() as session:
        user = db.User(email="tool-chunks@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="真实引用", user_id=user.id)
        session.add(space)
        await session.flush()
        doc = db.Document(search_space_id=space.id, title="同正文不同来源甲", document_type=db.DocumentType.NOTE, content="", content_hash="real-block-a", embedding=None)
        second = db.Document(search_space_id=space.id, title="同正文不同来源乙", document_type=db.DocumentType.NOTE, content="", content_hash="real-block-b", embedding=None)
        session.add_all([doc, second])
        await session.flush()
        # Same body, two real documents/chunks must keep their own chunk IDs.
        await save_local_text(session, doc, "共享正文含唯一检索词古琴谱")
        await save_local_text(session, second, "共享正文含唯一检索词古琴谱")
        await session.commit()
        doc_id, second_id, space_id = doc.id, second.id, space.id
    async with db.async_session_maker() as session:
        rows = (await session.execute(text("SELECT document_id, id, content FROM chunks WHERE document_id IN (:a, :b) ORDER BY document_id, id"), {"a": doc_id, "b": second_id})).all()
        assert len(rows) == 2 and rows[0][0] == doc_id and rows[1][0] == second_id
        first_chunk, second_chunk = rows[0][1], rows[1][1]
        output = await search_knowledge_base_async("古琴谱", space_id, session, document_types=["NOTE"], top_k=2)
        assert output.count("<document>") == 2
        assert f"id='{first_chunk}'" in output and f"id='{second_chunk}'" in output
    # Literal short query must also stay local and external-free.
    async with db.async_session_maker() as session:
        short = await search_knowledge_base_async("琴", space_id, session, document_types=["NOTE"], top_k=2)
        assert short.count("<document>") == 2
        assert await session.scalar(text("SELECT count(*) FROM documents_fts")) == 2

asyncio.run(run())
"""
    )
