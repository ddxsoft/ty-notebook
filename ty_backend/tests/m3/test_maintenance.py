"""T6: read-only checks and space-scoped rebuilds."""


def test_check_is_read_only_and_rebuild_is_scoped(probe) -> None:
    probe(
        r"""
import asyncio
import os
import sqlite3
import sys
from contextlib import closing
from sqlalchemy import select, text
from app import db
from app.bootstrap import bootstrap
from app.infrastructure.database import local_search, search_index
from app.infrastructure.database.local import LocalDatabaseError
from app.infrastructure.database.local_search import sync_projection
from app.services.knowledge_base_service import KnowledgeBaseService
from app.services.local_document_write import save_local_text

async def cli(*args, env=None):
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.infrastructure.database.search_index", *args,
        cwd=os.getcwd(), env=env or os.environ.copy(),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return process.returncode, stdout.decode("utf8", "replace"), stderr.decode("utf8", "replace")

async def run():
    settings = bootstrap()
    async with db.async_session_maker() as session:
        user = db.User(email="maint@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        a = db.SearchSpace(name="A", user_id=user.id)
        b = db.SearchSpace(name="B", user_id=user.id)
        session.add_all([a, b])
        await session.flush()
        da = db.Document(search_space_id=a.id, title="A琴谱", document_type=db.DocumentType.NOTE, content="", content_hash="maint-a", document_metadata={"_local_content_source": "editor"}, blocknote_document=[{"type":"paragraph","content":[{"type":"text","text":"古琴谱与中医 重建词","styles":{}}],"children":[]}], embedding=None)
        db_ = db.Document(search_space_id=b.id, title="B保留", document_type=db.DocumentType.NOTE, content="", content_hash="maint-b", document_metadata={"_local_content_source": "editor"}, blocknote_document=[{"type":"paragraph","content":[{"type":"text","text":"B空间保留词","styles":{}}],"children":[]}], embedding=None)
        session.add_all([da, db_])
        await session.flush()
        from app.services.local_document_text import projection_text
        for doc in (da, db_):
            await sync_projection(session, doc, await projection_text(doc, []))
        await session.commit()
        aid, bid, adoc, bdoc = a.id, b.id, da.id, db_.id

    report, code = await search_index.check_local_index(settings, aid)
    assert code == 0 and report["total"] == 1 and report["mode"] == "fts", report
    async with db.async_session_maker() as session:
        before = ((await session.execute(text("SELECT count(*) FROM documents_fts_content_map"))).scalar_one(), (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one())
    async with db.async_session_maker() as session:
        await session.execute(text("DELETE FROM documents_fts_content_map WHERE document_id=:id"), {"id": adoc})
        await session.commit()
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 1 and report["missing"] == 1, report
    async with db.async_session_maker() as session:
        after_check = ((await session.execute(text("SELECT count(*) FROM documents_fts_content_map"))).scalar_one(), (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one())
        b_before = (await session.execute(text("SELECT title, body FROM documents_fts WHERE rowid=:id"), {"id": bdoc})).one()
    assert after_check == (before[0] - 1, before[1])
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 0 and report["missing"] == 0, report
    async with db.async_session_maker() as session:
        assert (await session.execute(text("SELECT title, body FROM documents_fts WHERE rowid=:id"), {"id": adoc})).one() == ("A琴谱", "古琴谱与中医 重建词")
        assert (await session.execute(text("SELECT title, body FROM documents_fts WHERE rowid=:id"), {"id": bdoc})).one() == tuple(b_before)
        await session.execute(text("UPDATE documents_fts_content_map SET body='错误投影', dirty=1 WHERE document_id=:id"), {"id": adoc})
        await session.commit()
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 1 and report["stale"] >= 1 and report["dirty"] == 1, report
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 0 and report["dirty"] == 0 and report["stale"] == 0, report
    async with db.async_session_maker() as session:
        gen_fixed = await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": adoc})
        chunks_fixed = (await session.execute(text("SELECT id, content FROM chunks WHERE document_id=:id ORDER BY id"), {"id": adoc})).all()
        business_fixed = (await session.execute(text("SELECT title, content, updated_at FROM documents WHERE id=:id"), {"id": adoc})).one()
    # Repeating a healthy rebuild is idempotent for business rows, chunks and generation.
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 0, report
    async with db.async_session_maker() as session:
        assert await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": adoc}) == gen_fixed
        assert (await session.execute(text("SELECT id, content FROM chunks WHERE document_id=:id ORDER BY id"), {"id": adoc})).all() == chunks_fixed
        assert (await session.execute(text("SELECT title, content, updated_at FROM documents WHERE id=:id"), {"id": adoc})).one() == business_fixed

    real = local_search._trigram_capability
    local_search._trigram_capability = lambda: "缺少 trigram"
    try:
        report, code = await search_index.rebuild_local_index(settings, aid)
        assert code == 1 and report["mode"] == "literal" and "trigram" in report["reason"], report
    finally:
        local_search._trigram_capability = real
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 0 and report["mode"] == "fts" and report["dirty"] == 0, report

    # A pending deletion belonging to another space keeps the ID-protection
    # degraded until the explicit full rebuild.
    async with db.async_session_maker() as session:
        extra = db.Document(search_space_id=aid, title="跨空间复用目标", document_type=db.DocumentType.FILE, content="", content_hash="maint-extra", embedding=None)
        session.add(extra)
        await session.flush()
        await save_local_text(session, extra, "跨空间复用正文")
        extra_id = extra.id
        await session.execute(text("INSERT INTO documents_fts_pending_delete(document_id, space_id) VALUES (:id, :space)"), {"id": extra_id, "space": bid})
        await session.execute(text("UPDATE documents_fts_content_map SET dirty=1 WHERE document_id=:id"), {"id": extra_id})
        await session.commit()
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 1 and report["mode"] == "literal", report
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 1 and "--all" in (report["reason"] or ""), report
    async with db.async_session_maker() as session:
        assert (await session.execute(text("SELECT count(*) FROM documents_fts_pending_delete WHERE document_id=:id"), {"id": extra_id})).scalar_one() == 1
    report, code = await search_index.rebuild_local_index(settings, None)
    assert code == 0 and report["mode"] == "fts" and report["pending_delete"] == 0, report
    async with db.async_session_maker() as session:
        assert (await session.execute(text("SELECT count(*) FROM documents_fts_pending_delete"))).scalar_one() == 0
        assert (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one() == 3

    # Missing global FTS cannot be repaired by one space; only --all recreates it.
    async with db.async_session_maker() as session:
        await session.execute(text("DROP TABLE documents_fts"))
        await session.commit()
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 1 and report["mode"] == "literal" and "缺失" in report["reason"], report
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 1 and report["mode"] == "literal", report
    async with db.async_session_maker() as session:
        assert await session.scalar(text("SELECT count(*) FROM sqlite_master WHERE name='documents_fts'")) == 0
        assert await session.scalar(text("SELECT count(*) FROM documents_fts_content_map WHERE dirty<>0")) >= 1
    report, code = await search_index.rebuild_local_index(settings, None)
    assert code == 0 and report["mode"] == "fts" and report["dirty"] == 0 and report["stale"] == 0, report
    async with db.async_session_maker() as session:
        assert (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one() == 3
        assert [h["document_id"] for h in await KnowledgeBaseService(session).search_documents("重建词", aid)] == [adoc]

    # A partially populated replacement must never displace the old index.
    from unittest.mock import patch
    async def interrupt(session, doc, body):
        await sync_projection(session, doc, body)
        raise RuntimeError("interrupted rebuild")
    with patch.object(local_search, "sync_projection", interrupt):
        try:
            await search_index.rebuild_local_index(settings, None)
        except RuntimeError as exc:
            assert str(exc) == "interrupted rebuild"
        else:
            raise AssertionError("rebuild swallowed the failure")
    report, code = await search_index.check_local_index(settings, None)
    assert code == 0 and report["stale"] == 0, report
    async with db.async_session_maker() as session:
        assert await session.scalar(text("SELECT count(*) FROM documents_fts")) == 3
        await session.execute(text("DELETE FROM documents_fts WHERE rowid=:id"), {"id": adoc})
        await session.commit()
        assert (await local_search.search_status(session)).mode == "literal"
        assert [h["document_id"] for h in await KnowledgeBaseService(session).search_documents("重建词", aid)] == [adoc]
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 1 and report["stale"] == 1, report
    report, code = await search_index.rebuild_local_index(settings, None)
    assert code == 0 and report["mode"] == "fts", report

    # An in-progress maintenance lock is refused before any rebuild work.
    with closing(sqlite3.connect(str(settings.checkpoint_path) + ".lock")) as lock:
        lock.execute("BEGIN IMMEDIATE")
        try:
            await search_index.rebuild_local_index(settings, aid)
        except LocalDatabaseError as exc:
            assert "维护锁" in str(exc)
        else:
            raise AssertionError("concurrent rebuild ignored maintenance lock")
    assert (await search_index.check_local_index(settings, aid))[1] == 0

    # Failure midway rolls the whole rebuild back while authorized literal reads remain usable.
    async with db.async_session_maker() as session:
        last = db.Document(search_space_id=aid, title="回滚保留", document_type=db.DocumentType.FILE, content="", content_hash="maint-last", embedding=None)
        session.add(last)
        await session.flush()
        await save_local_text(session, last, "回滚前仍可读正文")
        await session.commit()
        last_id = last.id
    original_sync = local_search.sync_projection
    calls = 0
    async def fail_second(session, document, body):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic-mid-rebuild-failure")
        return await original_sync(session, document, body)
    local_search.sync_projection = fail_second
    try:
        try:
            await search_index.rebuild_local_index(settings, aid)
        except RuntimeError as exc:
            assert "synthetic-mid-rebuild-failure" in str(exc)
        else:
            raise AssertionError("mid-rebuild failure was hidden")
    finally:
        local_search.sync_projection = original_sync
    report, code = await search_index.check_local_index(settings, aid)
    assert code == 0, report
    async with db.async_session_maker() as session:
        hits = await KnowledgeBaseService(session).search_documents("回滚前仍可读", aid)
        assert [hit["document_id"] for hit in hits] == [last_id]

    for unknown in (9999, 0, -1):
        for function in (lambda: search_index.check_local_index(settings, unknown), lambda: search_index.rebuild_local_index(settings, unknown)):
            try:
                await function()
            except LocalDatabaseError:
                pass
            else:
                raise AssertionError(f"unknown space {unknown} accepted")

    # CLI exit codes: 0 consistent, 1 inconsistent, 2 argument/runtime/profile/file error.
    code, out, err = await cli("check", "--space-id", str(aid))
    assert code == 0 and '"mode": "fts"' in out, (code, out, err)
    async with db.async_session_maker() as session:
        await session.execute(text("UPDATE documents_fts_content_map SET dirty=1 WHERE document_id=:id"), {"id": adoc})
        await session.commit()
    code, out, err = await cli("check", "--space-id", str(aid))
    assert code == 1 and '"dirty": 1' in out, (code, out, err)
    code, out, err = await cli("rebuild", "--space-id", str(aid))
    assert code == 0 and '"mode": "fts"' in out, (code, out, err)
    code, out, err = await cli("check")
    assert code == 2, (code, out, err)
    code, out, err = await cli("check", "--space-id", "0")
    assert code == 2, (code, out, err)
    code, out, err = await cli("check", "--space-id", "9999")
    assert code == 2 and "未知空间" in err, (code, out, err)
    bad_env = os.environ.copy()
    bad_env["APP_PROFILE"] = "server"
    bad_env["DATABASE_URL"] = "postgresql+asyncpg://u:p@127.0.0.1:1/nope"
    code, out, err = await cli("check", "--space-id", str(aid), env=bad_env)
    assert code == 2 and "local" in err, (code, out, err)
    checkpoint = settings.checkpoint_path
    moved = checkpoint.with_name(checkpoint.name + ".temporarily-missing")
    os.replace(checkpoint, moved)
    try:
        code, out, err = await cli("check", "--space-id", str(aid))
        assert code == 2 and "检查点" in err, (code, out, err)
    finally:
        os.replace(moved, checkpoint)
    code, out, err = await cli("check", "--space-id", str(aid))
    assert code == 0, (code, out, err)

asyncio.run(run())
"""
    )
