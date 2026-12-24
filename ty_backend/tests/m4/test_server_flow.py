"""T8 Server: run the shared business scenario on an isolated PostgreSQL."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

from tests.m4 import business_flow


def test_server_business_flow(tmp_path):
    url = os.environ.get("M4_TEST_PG_URL", "").strip()
    if not url or urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        pytest.fail("M4_TEST_PG_URL must point to a dedicated loopback PostgreSQL")
    env = os.environ.copy()
    env.update(
        APP_PROFILE="server",
        DATABASE_URL=url,
        AUTH_TYPE="JWT",
        SECRET_KEY="m4-server-flow-secret",
        DEV_AUTO_USER="FALSE",
        ZENKB_ENABLED="FALSE",
        LONG_TERM_MEMORY_ENABLED="FALSE",
        OPENAI_EMBEDDING_DIMENSION="768",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    cwd = os.path.dirname(
        os.path.dirname(os.path.dirname(business_flow.__file__))
    )
    migrated = subprocess.run(
        [sys.executable, "-m", "app.infrastructure.database.migrate", "init"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert migrated.returncode == 0, migrated.stderr[-2500:]
    code = (
        "import asyncio, json, sys\n"
        "if sys.platform == 'win32': asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from tests.m4.business_flow import exercise_business_flow\n"
        f"result = asyncio.run(exercise_business_flow({{'sample_path': {str(tmp_path / 'sample.md')!r}, 'export_dir': {str(tmp_path / 'exports')!r}}}))\n"
        "print('FLOW_RESULT=' + json.dumps(result, ensure_ascii=False))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    line = next(
        row
        for row in reversed(result.stdout.splitlines())
        if row.startswith("FLOW_RESULT=")
    )
    flow = json.loads(line.removeprefix("FLOW_RESULT="))
    assert flow["bookmark_after"] == flow["bookmark_before"]
    assert flow["published_bookmark_after"] == flow["published_bookmark_before"]
    assert flow["source_locator"] == flow["excerpt_locator"]
    assert flow["approved_version"] == flow["old_version"] + 1
    assert flow["published_count"] == 1
    assert flow["provider_calls"] == 1
    assert flow["export_files"] == 1
    assert flow["saved_translation"] == "人工改写译文"
    assert flow["unauthorized_status"] == 403
    assert flow["cross_read_status"] == 403

    vector_code = (
        "import asyncio, json, sys\n"
        "if sys.platform == 'win32': asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
        "from sqlalchemy import select, text\n"
        "from app import db\n"
        "from app.config import config\n"
        "class Emb:\n"
        "    dimension = 768\n"
        "    max_seq_length = 512\n"
        "    def embed(self, value):\n"
        "        vector = [0.0] * 768\n"
        "        vector[0 if ('阴阳五行' in value or '经络穴位' in value) else 1] = 1.0\n"
        "        return vector\n"
        "emb = Emb(); config._embedding_model_instance = emb\n"
        "sentinel = object()\n"
        "async def summary_llm(*a, **k): return sentinel\n"
        "async def fake_summary(content, llm, metadata=None):\n"
        "    assert llm is sentinel\n"
        "    return content[:200], emb.embed(content)\n"
        "from app.tasks.document_processors import markdown_processor as mp\n"
        "mp.get_document_summary_llm = summary_llm; mp.generate_document_summary = fake_summary\n"
        "async def main():\n"
        "    from app.services.knowledge_base_service import KnowledgeBaseService\n"
        "    async with db.async_session_maker() as session:\n"
        "        user = await session.scalar(select(db.User).where(db.User.email == 'm4-flow@example.com'))\n"
        "        space = await session.scalar(select(db.SearchSpace).where(db.SearchSpace.user_id == user.id))\n"
        "        doc = await mp.add_received_markdown_file_document(session, 'server-vector.md', '阴阳五行是古代哲学框架，用于描述木火土金水的生克关系。', space.id, str(user.id))\n"
        "        doc_id = doc.id\n"
        "        assert doc_id\n"
        "    async with db.async_session_maker() as session:\n"
        "        doc_dims = await session.scalar(text('SELECT vector_dims(embedding) FROM documents WHERE id=:id'), {'id': doc_id})\n"
        "        chunks = list((await session.scalars(select(db.Chunk).where(db.Chunk.document_id == doc_id).order_by(db.Chunk.id))).all())\n"
        "        chunk_dims = [await session.scalar(text('SELECT vector_dims(embedding) FROM chunks WHERE id=:id'), {'id': c.id}) for c in chunks]\n"
        "        hits = await KnowledgeBaseService(session).search_documents('经络穴位', space.id, top_k=5, document_type='FILE')\n"
        "        assert doc_dims == 768 and chunk_dims and all(dim == 768 for dim in chunk_dims)\n"
        "        assert len(hits) == 1 and hits[0]['document_id'] == doc_id and hits[0]['source'] == 'FILE'\n"
        "        assert hits[0]['chunks'] and hits[0]['score'] > 0\n"
        "        print('VECTOR_RESULT=' + json.dumps({'doc_dims': doc_dims, 'chunk_count': len(chunks), 'hit_ids': [h['document_id'] for h in hits], 'source': hits[0]['source']}))\n"
        "asyncio.run(main())\n"
    )
    vector_result = subprocess.run(
        [sys.executable, "-c", vector_code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert vector_result.returncode == 0, (vector_result.stdout + vector_result.stderr)[-4000:]
    vector_line = next(
        row
        for row in reversed(vector_result.stdout.splitlines())
        if row.startswith("VECTOR_RESULT=")
    )
    vector = json.loads(vector_line.removeprefix("VECTOR_RESULT="))
    assert vector["doc_dims"] == 768
    assert vector["chunk_count"] >= 1
    assert vector["hit_ids"] and vector["source"] == "FILE"
