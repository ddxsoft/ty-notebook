"""T3: Local document ranking, scoped filters and response contract."""

from __future__ import annotations

SEED = r"""
import asyncio
from datetime import UTC, datetime, timedelta
from sqlalchemy import select

from app import db
from app.infrastructure.database.local_search import sync_projection
from app.services.local_document_text import projection_text

async def seed():
    now = datetime(2026, 12, 24, 12, tzinfo=UTC)
    start = now - timedelta(days=730)
    async with db.async_session_maker() as session:
        owner = db.User(email="search@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(owner)
        await session.flush()
        a = db.SearchSpace(name="A", user_id=owner.id)
        b = db.SearchSpace(name="B", user_id=owner.id)
        session.add_all([a, b])
        await session.flush()
        docs = []
        def add(key, space, title, kind, body, *, updated=None, created=None, blocknote=None, metadata=None, with_chunks=False):
            doc = db.Document(
                search_space_id=space.id, title=title, document_type=kind,
                content=body if with_chunks else "只用于展示的旧摘要",
                content_hash="m3-search-" + key,
                unique_identifier_hash="m3-search-uid-" + key,
                document_metadata=metadata, blocknote_document=blocknote,
                embedding=None, created_at=created or start, updated_at=updated,
            )
            session.add(doc)
            docs.append((key, doc, body, with_chunks))
            return doc

        body_a = "古琴谱与中医：" + "古琴谱 " * 30
        add("a", a, "古琴谱与中医", db.DocumentType.NOTE, body_a,
            updated=None, created=start, metadata={"origin": "synthetic", "tag": "A"},
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": body_a, "styles": {}}], "children": []}])
        add("high1", b, "古琴谱古琴谱古琴谱", db.DocumentType.NOTE, "古琴谱古琴谱古琴谱古琴谱",
            updated=now, blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱古琴谱古琴谱古琴谱", "styles": {}}], "children": []}])
        add("high2", b, "古琴谱古琴谱", db.DocumentType.NOTE, "古琴谱古琴谱古琴谱",
            updated=now, blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱古琴谱古琴谱", "styles": {}}], "children": []}])
        add("wrong_type", a, "古琴谱文件资料", db.DocumentType.FILE, "古琴谱 古琴谱 古琴谱", updated=now)
        add("old", a, "古琴谱旧资料", db.DocumentType.NOTE, "古琴谱 古琴谱", updated=now - timedelta(days=731),
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱 古琴谱", "styles": {}}], "children": []}])
        add("future", a, "古琴谱未来资料", db.DocumentType.NOTE, "古琴谱 古琴谱", updated=now + timedelta(seconds=1),
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱 古琴谱", "styles": {}}], "children": []}])
        add("edge_start", a, "古琴谱区间起点", db.DocumentType.NOTE, "古琴谱区间起点",
            updated=start, blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱区间起点", "styles": {}}], "children": []}])
        add("edge_end", a, "古琴谱区间终点", db.DocumentType.NOTE, "古琴谱区间终点",
            updated=now, blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "古琴谱区间终点", "styles": {}}], "children": []}])
        add("tie1", a, "同分一", db.DocumentType.NOTE, "同分正文", updated=now,
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "同分正文", "styles": {}}], "children": []}])
        add("tie2", a, "同分二", db.DocumentType.NOTE, "同分正文", updated=now,
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "同分正文", "styles": {}}], "children": []}])
        add("english", a, "English Note", db.DocumentType.NOTE, "Mixed Case Alpha and ALPHA", updated=now,
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": "Mixed Case Alpha and ALPHA", "styles": {}}], "children": []}])
        special = '原文 He said "引号" 100%_星号* OR NOT NEAR (括号) end'
        add("special", a, "符号字面笔记", db.DocumentType.NOTE, special, updated=now,
            blocknote=[{"type": "paragraph", "content": [{"type": "text", "text": special, "styles": {}}], "children": []}])
        add("chunks", a, "真实分块笔记", db.DocumentType.FILE, "首块正文。\n\n尾块独有词。", updated=now, with_chunks=True)
        await session.flush()
        for key, doc, body, with_chunks in docs:
            if with_chunks:
                session.add_all([
                    db.Chunk(document_id=doc.id, content="首块正文。", embedding=None),
                    db.Chunk(document_id=doc.id, content="尾块独有词。", embedding=None),
                ])
            await session.flush()
            persisted_chunks = list((await session.scalars(select(db.Chunk).where(db.Chunk.document_id == doc.id))).all())
            text = await projection_text(doc, persisted_chunks)
            await sync_projection(session, doc, text)
        await session.commit()
        return {
            "space_a": a.id, "space_b": b.id, "now": now.isoformat(),
            **{"doc_" + key: doc.id for key, doc, _, _ in docs},
        }
"""


def _code(assertions: str) -> str:
    return (
        SEED
        + "\n"
        + r"""
import json
ids = asyncio.run(seed())
from app.services.knowledge_base_service import KnowledgeBaseService
from app.retriever import documents_hybrid_search, chunks_hybrid_search

def no_local_pg(*args, **kwargs):
    raise AssertionError("PostgreSQL retriever was constructed in Local mode")

documents_hybrid_search.DocumentHybridSearchRetriever.__init__ = no_local_pg
chunks_hybrid_search.ChucksHybridSearchRetriever.__init__ = no_local_pg
async def searches():
    async with db.async_session_maker() as session:
        service = KnowledgeBaseService(session)
        space_a, space_b, doc_a = ids["space_a"], ids["space_b"], ids["doc_a"]
        assert documents_hybrid_search.DocumentHybridSearchRetriever.__name__ == "DocumentHybridSearchRetriever"
"""
        + assertions
        + "\n\nasyncio.run(searches())\n"
    )


def test_literal_and_rank(probe) -> None:
    probe(
        _code(
            r"""
        for query in ("琴", "古琴", "古琴谱"):
            hits = await service.search_documents(query, space_a, top_k=1)
            assert [hit["document_id"] for hit in hits] == [doc_a], (query, hits)
        for query in ("mixed case", "MIXED CASE", "alpha"):
            hits = await service.search_documents(query, space_a, top_k=5)
            assert ids["doc_english"] in [hit["document_id"] for hit in hits], (query, hits)
        for query in ('"引号"', "100%", "%_", "_", "*", "OR", "NOT", "NEAR", "(括号)", "星号*"):
            hits = await service.search_documents(query, space_a, top_k=20)
            assert ids["doc_special"] in [hit["document_id"] for hit in hits], (query, [h["document_id"] for h in hits])
        assert await service.search_documents("   ", space_a) == []
        assert await service.search_documents("古琴谱", space_a, top_k=0) == []
        tie = await service.search_documents("同分", space_a, top_k=5)
        assert [hit["document_id"] for hit in tie] == [ids["doc_tie1"], ids["doc_tie2"]]
        assert tie[0]["score"] == tie[1]["score"]
        long_hits = await service.search_documents("古琴谱", space_a, top_k=1)
        assert long_hits[0]["score"] > 0
"""
        )
    )


def test_scope_before_limit(probe) -> None:
    probe(
        _code(
            r"""
        from app.agents.new_chat.utils import resolve_date_range
        from datetime import timedelta
        start, end = resolve_date_range(None, datetime.fromisoformat(ids["now"]))
        assert end - start == timedelta(days=730)
        # B has several stronger documents; A's last scoped row must survive top_k=1.
        only_a = await service.search_documents("古琴谱", space_a, top_k=1)
        assert [hit["document_id"] for hit in only_a] == [doc_a], only_a
        assert ids["doc_high1"] not in [hit["document_id"] for hit in only_a]
        filtered = await service.search_documents(
            "古琴谱", space_a, top_k=20, document_type="NOTE",
            start_date=start, end_date=end,
        )
        found = [hit["document_id"] for hit in filtered]
        assert doc_a in found and ids["doc_edge_start"] in found and ids["doc_edge_end"] in found
        for excluded in ("old", "future", "wrong_type", "high1", "high2", "chunks"):
            assert ids["doc_" + excluded] not in found, (excluded, found)
        assert await service.search_documents("古琴谱", space_a, top_k=10, document_type="INVALID") == []
        assert await service.search_documents("古琴谱", space_a, top_k=10, document_type="FILE", start_date=end, end_date=start) == []
        # Invalid filter values never widen the authorized scope.
        assert all(hit["document_id"] != ids["doc_high1"] for hit in await service.search_documents("古琴谱", space_a, top_k=50))
"""
        )
    )


def test_contract_without_chunks(probe) -> None:
    probe(
        _code(
            r"""
        hits = await service.search_documents("古琴谱", space_a, top_k=1)
        hit = hits[0]
        assert set(hit) == {"document_id", "content", "score", "chunks", "document", "source"}
        assert hit["document_id"] == doc_a
        assert hit["document"]["id"] == doc_a
        assert hit["document"]["title"] == "古琴谱与中医"
        assert hit["document"]["document_type"] == "NOTE"
        assert hit["document"]["metadata"] == {"origin": "synthetic", "tag": "A"}
        assert hit["source"] == "NOTE"
        assert hit["chunks"] == []
        assert "古琴谱与中医：" in hit["content"] and "只用于展示的旧摘要" not in hit["content"]
        for term in ("琴", "古琴", "古琴谱"):
            again = await service.search_documents(term, space_a, top_k=1)
            assert again[0]["document_id"] == doc_a
            assert again[0]["chunks"] == []
        with_chunks = await service.search_documents("尾块独有", space_a, top_k=5)
        chunk_hit = next(item for item in with_chunks if item["document_id"] == ids["doc_chunks"])
        assert [chunk["content"] for chunk in chunk_hit["chunks"]] == ["首块正文。", "尾块独有词。"]
        assert all(isinstance(chunk["chunk_id"], int) for chunk in chunk_hit["chunks"])
        assert chunk_hit["chunks"][0]["chunk_id"] < chunk_hit["chunks"][1]["chunk_id"]
        assert "尾块独有词。" in chunk_hit["content"]
"""
        )
    )
