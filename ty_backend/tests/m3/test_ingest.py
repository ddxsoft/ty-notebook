"""T5: Local parsers keep complete parsed text and never call summary/embedding models."""


def test_markdown_and_file_parsers(probe) -> None:
    probe(
        r"""
import asyncio
from sqlalchemy import select, text
from langchain_core.documents import Document as LangChainDocument

from app import db
from app.config import config
from app.infrastructure.database.local_search import probe_search
from app.services.knowledge_base_service import KnowledgeBaseService
from app.tasks.document_processors import file_processors
from app.tasks.document_processors.markdown_processor import add_received_markdown_file_document

def fail(*args, **kwargs):
    raise AssertionError("Local file import reached a model")

class Trap:
    def embed(self, *args, **kwargs):
        raise AssertionError("Local file import reached embed")

config._embedding_model_instance = Trap()
file_processors.get_document_summary_llm = fail
from app.tasks.document_processors import markdown_processor
markdown_processor.get_document_summary_llm = fail

async def run():
    async with db.async_session_maker() as session:
        user = db.User(email="ingest@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="导入空间", user_id=user.id)
        session.add(space)
        await session.commit()
        uid, sid = str(user.id), space.id

    md = "x" * 650 + "# 标题\\n\\n首段正文。\\n\\n尾段古琴谱与表格末尾\\n| A | B |\\n| --- | --- |\\n| 甲 | 乙 |"
    async with db.async_session_maker() as session:
        md_doc = await add_received_markdown_file_document(session, "完整.md", md, sid, uid)
        assert md_doc is not None and md_doc.id
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "fts"
        assert (await session.scalar(text("SELECT body FROM documents_fts_content_map WHERE document_id=:id"), {"id": md_doc.id})) == md
        assert (await session.scalar(text("SELECT embedding IS NULL FROM documents WHERE id=:id"), {"id": md_doc.id}))
        rows = (await session.execute(text("SELECT content, embedding IS NULL FROM chunks WHERE document_id=:id ORDER BY id"), {"id": md_doc.id})).all()
        assert rows and "".join(row[0] for row in rows) == md and all(row[1] for row in rows)
        hits = await KnowledgeBaseService(session).search_documents("尾段古琴谱", sid)
        assert [hit["document_id"] for hit in hits] == [md_doc.id]
        assert "尾段古琴谱与表格末尾" in hits[0]["content"]

        await session.execute(text("DELETE FROM documents_fts_content_map WHERE document_id=:id"), {"id": md_doc.id})
        for query in ("尾段古琴谱", "古琴"):
            hits = await KnowledgeBaseService(session).search_documents(query, sid)
            assert [hit["document_id"] for hit in hits] == [md_doc.id], hits
            assert not await KnowledgeBaseService(session).search_documents(query, sid + 100)
        await session.rollback()

    elements = [
        LangChainDocument(page_content="<table><tr><td>单元表格尾注</td></tr></table>", metadata={"category": "Table", "text_as_html": "<table><tr><td>单元表格尾注</td></tr></table>"}),
        LangChainDocument(page_content="尾段保留", metadata={"category": "NarrativeText"}),
    ]
    async with db.async_session_maker() as session:
        udoc = await file_processors.add_received_file_document_using_unstructured(session, "表格.pdf", elements, sid, uid)
        assert udoc is not None
    async with db.async_session_maker() as session:
        body = await session.scalar(text("SELECT body FROM documents_fts_content_map WHERE document_id=:id"), {"id": udoc.id})
        assert "单元表格尾注" in body and "尾段保留" in body
        hits = await KnowledgeBaseService(session).search_documents("单元表格", sid)
        assert hits and hits[0]["document_id"] == udoc.id

    async with db.async_session_maker() as session:
        ldoc = await file_processors.add_received_file_document_using_llamacloud(session, "云解析.docx", "云解析正文与尾段青竹", sid, uid)
        ddoc = await file_processors.add_received_file_document_using_docling(session, "本地解析.pdf", "本地解析正文与尾段松风", sid, uid)
        assert ldoc and ddoc
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "fts"
        assert (await KnowledgeBaseService(session).search_documents("尾段青竹", sid))[0]["document_id"] == ldoc.id
        assert (await KnowledgeBaseService(session).search_documents("尾段松风", sid))[0]["document_id"] == ddoc.id
        for doc_id in (udoc.id, ldoc.id, ddoc.id):
            assert await session.scalar(text("SELECT embedding IS NULL FROM documents WHERE id=:id"), {"id": doc_id})
            assert await session.scalar(text("SELECT count(*) FROM chunks WHERE document_id=:id AND embedding IS NOT NULL"), {"id": doc_id}) == 0

    async with db.async_session_maker() as session:
        empty = await add_received_markdown_file_document(session, "空.md", "", sid, uid)
        assert empty is not None
        assert await session.scalar(text("SELECT body FROM documents_fts_content_map WHERE document_id=:id"), {"id": empty.id}) == ""
        assert await session.scalar(text("SELECT count(*) FROM chunks WHERE document_id=:id"), {"id": empty.id}) == 0

asyncio.run(run())
"""
    )
