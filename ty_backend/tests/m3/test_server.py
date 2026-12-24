"""T8: Server import/hybrid retrieval keeps real pgvector semantics."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tests.baseline_v050._isolation import BACKEND_ROOT
from tests.m1.pg_guard import verify_target
from tests.m1.test_contract import _env, _migrate

pytestmark = pytest.mark.skipif(
    not os.environ.get("V050_TEST_PG_URL"),
    reason="需要 tests/baseline_v050/pg_job.py 创建的一次性 pgvector 实例",
)


def test_server_import_vectors_and_hybrid_contract() -> None:
    env = _env()
    assert env["APP_PROFILE"] == "server"
    verify_target(env["DATABASE_URL"], env)
    initialized = _migrate("init", env=env)
    assert initialized.returncode == 0, initialized.stderr[-2500:]
    code = r"""
import asyncio
import sys
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from datetime import UTC, datetime, timedelta
from app.bootstrap import bootstrap
bootstrap("server")
from sqlalchemy import select, text
from app import db
from app.config import config

class DeterministicEmbedding:
    dimension = 768
    max_seq_length = 512
    def embed(self, text):
        vector = [0.0] * 768
        vector[0 if ("阴阳五行" in text or "经络穴位" in text) else 1] = 1.0
        return vector

embedding = DeterministicEmbedding()
config._embedding_model_instance = embedding
sentinel_llm = object()
async def summary_llm(*args, **kwargs):
    return sentinel_llm
async def fake_summary(content, user_llm, metadata=None):
    assert user_llm is sentinel_llm
    return content[:200], embedding.embed(content)

from app.tasks.document_processors import markdown_processor as mp
mp.get_document_summary_llm = summary_llm
mp.generate_document_summary = fake_summary

async def run():
    from app.services.knowledge_base_service import KnowledgeBaseService
    from app.agents.new_chat.tools.knowledge_base import search_knowledge_base_async
    from app.retriever import sqlite_documents
    async def forbidden(*args, **kwargs):
        raise AssertionError("Server retrieval called SQLite implementation")
    sqlite_documents.SQLiteDocumentRetriever.hybrid_search = forbidden

    async with db.async_session_maker() as session:
        pg_version = await session.scalar(text("SELECT version()"))
        print("PG_SERVER_VERSION", str(pg_version).split(",", 1)[0])
        user = db.User(email="server-m3@example.com", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="Server向量空间", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(user_id=user.id, search_space_id=space.id, is_owner=True))
        await session.commit()
        space_id, user_id = space.id, user.id

    body = "阴阳五行是古代哲学框架，用于描述木火土金水的生克关系。"
    async with db.async_session_maker() as session:
        doc = await mp.add_received_markdown_file_document(session, "server-vector.md", body, space_id, str(user_id))
        assert doc is not None
        doc_id = doc.id
    async with db.async_session_maker() as session:
        doc_vec = (await session.execute(text("SELECT vector_dims(embedding), embedding IS NOT NULL FROM documents WHERE id=:id"), {"id": doc_id})).one()
        assert tuple(doc_vec) == (768, True), doc_vec
        chunks = list((await session.scalars(select(db.Chunk).where(db.Chunk.document_id == doc_id).order_by(db.Chunk.id))).all())
        assert chunks
        for chunk in chunks:
            dim = await session.scalar(text("SELECT vector_dims(embedding) FROM chunks WHERE id=:id"), {"id": chunk.id})
            assert dim == 768 and chunk.embedding is not None

        service = KnowledgeBaseService(session)
        hits = await service.search_documents("经络穴位", space_id, top_k=5, document_type="FILE")
        assert len(hits) == 1, hits
        hit = hits[0]
        assert hit["document_id"] == doc_id
        assert hit["document"]["title"] == "server-vector.md"
        assert hit["source"] == "FILE"
        assert hit["chunks"] and [c["chunk_id"] for c in hit["chunks"]] == [c.id for c in chunks]
        assert all(isinstance(c["chunk_id"], int) for c in hit["chunks"])
        assert "阴阳五行" in hit["content"] and hit["score"] > 0
        output = await search_knowledge_base_async("经络穴位", space_id, session, document_types=["FILE"], top_k=3, user_id=user_id)
        assert f"id='{chunks[0].id}'" in output
        assert await service.search_documents("经络穴位", space_id, top_k=5, document_type="NOTE") == []
        future = datetime.now(UTC) + timedelta(days=30)
        assert await service.search_documents("经络穴位", space_id, top_k=5, start_date=future) == []
        old = datetime.now(UTC) - timedelta(days=30)
        assert await service.search_documents("经络穴位", space_id, top_k=5, end_date=old) == []
        recent = await service.search_documents("经络穴位", space_id, top_k=5, start_date=old, end_date=datetime.now(UTC) + timedelta(days=1))
        assert [h["document_id"] for h in recent] == [doc_id]

asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-s", "-c", code],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout)
