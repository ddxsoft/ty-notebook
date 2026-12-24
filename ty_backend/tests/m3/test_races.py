"""T5: stale deliveries and duplicate imports cannot overwrite current content."""


def test_stale_result_cannot_restore_text(probe) -> None:
    probe(
        r"""
import asyncio
from sqlalchemy import text
from app import db
from app.infrastructure.database.local_search import probe_search
from app.services.local_document_text import projection_text
from app.services.local_document_write import (
    apply_if_current,
    current_generation,
    persist_local_import,
)
from app.services.knowledge_base_service import KnowledgeBaseService
from app.utils.document_converters import generate_content_hash, generate_unique_identifier_hash
from app.db import DocumentType

async def run():
    async with db.async_session_maker() as session:
        user = db.User(email="race@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        a = db.SearchSpace(name="A", user_id=user.id)
        b = db.SearchSpace(name="B", user_id=user.id)
        session.add_all([a, b])
        await session.commit()
        uid, space_a, space_b = str(user.id), a.id, b.id

    async def persist(session, name, body):
        return await persist_local_import(
            session, title=name, body=body, search_space_id=space_a,
            metadata={"FILE_NAME": name},
            content_hash=generate_content_hash(body, space_a),
            unique_identifier_hash=generate_unique_identifier_hash(DocumentType.FILE, name, space_a),
        )

    async with db.async_session_maker() as session:
        original = await persist(session, "同名.md", "古琴谱旧版正文")
        doc_id = original.id
        generation_1 = await current_generation(session, doc_id)
        assert generation_1
        duplicate = await persist(session, "同名.md", "古琴谱旧版正文")
        assert duplicate.id == doc_id
    async with db.async_session_maker() as session:
        assert await session.scalar(text("SELECT count(*) FROM documents WHERE unique_identifier_hash IS NOT NULL")) == 1
        assert await apply_if_current(session, doc_id, space_a, generation_1, "新琴曲正文")
        await session.commit()
    async with db.async_session_maker() as session:
        generation_2 = await current_generation(session, doc_id)
        assert generation_2 != generation_1
        # The old task arrives after the edit: rejected without replacing chunks or projection.
        assert not await apply_if_current(session, doc_id, space_a, generation_1, "古琴谱旧词复活")
        await session.commit()
    async with db.async_session_maker() as session:
        assert await KnowledgeBaseService(session).search_documents("新琴曲", space_a)
        assert not await KnowledgeBaseService(session).search_documents("旧词复活", space_a)
        assert await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id}) == generation_2
        # Wrong authorization space cannot be updated even with the current version.
        assert not await apply_if_current(session, doc_id, space_b, generation_2, "越权覆盖")
        await session.commit()
    async with db.async_session_maker() as session:
        # Deleted ID is reused: old-generation work must not touch the new document.
        await session.execute(text("DELETE FROM documents WHERE id=:id"), {"id": doc_id})
        await session.commit()
    async with db.async_session_maker() as session:
        reused = db.Document(
            id=doc_id, search_space_id=space_a, title="复用ID的新文档",
            document_type=DocumentType.NOTE, content="", content_hash="reuse-new",
            blocknote_document=[], embedding=None,
        )
        session.add(reused)
        await session.flush()
        from app.infrastructure.database.local_search import sync_projection
        await sync_projection(session, reused, "新文档专属正文")
        await session.commit()
        new_generation = await current_generation(session, doc_id)
        assert new_generation and new_generation != generation_2
    async with db.async_session_maker() as session:
        assert not await apply_if_current(session, doc_id, space_a, generation_2, "迟到旧任务")
        await session.commit()
    async with db.async_session_maker() as session:
        hits = await KnowledgeBaseService(session).search_documents("新文档专属", space_a)
        assert [hit["document_id"] for hit in hits] == [doc_id]
        assert not await KnowledgeBaseService(session).search_documents("迟到旧任务", space_a)

asyncio.run(run())
"""
    )
