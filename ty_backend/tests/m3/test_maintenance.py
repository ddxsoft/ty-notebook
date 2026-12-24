"""T6: read-only checks and space-scoped rebuilds."""


def test_check_is_read_only_and_rebuild_is_scoped(probe) -> None:
    probe(
        r"""
import asyncio
from types import SimpleNamespace
from sqlalchemy import text
from app import db
from app.bootstrap import bootstrap
from app.infrastructure.database import local_search, search_index
from app.infrastructure.database.local_search import sync_projection
from app.services.local_document_write import save_local_text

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

    real = local_search._trigram_capability
    original_check = search_index._trigram_capability
    local_search._trigram_capability = lambda: "缺少 trigram"
    search_index._trigram_capability = lambda: "缺少 trigram"
    try:
        report, code = await search_index.rebuild_local_index(settings, aid)
        assert code == 1 and report["mode"] == "literal" and "trigram" in report["reason"], report
    finally:
        local_search._trigram_capability = real
        search_index._trigram_capability = original_check
    report, code = await search_index.rebuild_local_index(settings, aid)
    assert code == 0 and report["mode"] == "fts" and report["dirty"] == 0, report

    bad_space = SimpleNamespace()
    assert await search_index.check_local_index(settings, 9999) == ({"space_id": 9999, "total": 0, "missing": 0, "stale": 0, "orphan": 0, "dirty": 0, "pending_delete": 0, "mode": "fts", "reason": None, "pending_repairs": 0}, 0)
    try:
        await search_index.rebuild_local_index(settings, 9999)
    except Exception as exc:
        assert "未知空间" in str(exc)
    else:
        raise AssertionError("unknown space accepted")

asyncio.run(run())
"""
    )
