"""T2: versioned projections share the caller transaction and degrade visibly."""

from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from tests.m1.test_local import _env, _migrate

_PROBE_RUNTIME = Path(__file__).parents[1] / "m2" / "probe_runtime.py"


def _execute(sandbox: Path, tmp_path: Path, code: str, *, auth: str = "JWT") -> str:
    seed_data = sandbox / "seed_data.py"
    if not seed_data.exists():
        shutil.copy2(Path(__file__).parents[1] / "m2" / "seed_data.py", seed_data)
    env = _env(tmp_path, auth=auth)
    env.pop("EMBEDDING_MODEL", None)
    script = _PROBE_RUNTIME.read_text(encoding="utf8") + "\n" + code
    result = subprocess.run(
        [sys.executable, "-s", "-c", script],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _read(path: Path, sql: str, params: tuple = ()):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(sql, params).fetchall()


def _pair_ids(database: Path) -> tuple[str, str]:
    checkpoint = database.with_name("ty-notebook.checkpoints.db")
    return (
        _read(database, "SELECT instance_id FROM local_instance")[0][0],
        _read(checkpoint, "SELECT instance_id FROM local_instance")[0][0],
    )


def test_upgrade_and_atomic_projection(sandbox: Path, tmp_path: Path) -> None:
    revision = sandbox / "alembic_sqlite" / "versions" / "0003_search.py"
    for auth in ("JWT", "GOOGLE"):
        root = tmp_path / auth.lower()
        root.mkdir()
        saved = root / revision.name
        latest = revision.with_name("0004_executions.py")
        owner = revision.with_name("0005_local_owner.py")
        owner.rename(root / owner.name)
        latest.rename(root / latest.name)
        revision.rename(saved)
        try:
            init = _migrate(sandbox, root, "init", auth=auth)
            assert init.returncode == 0, init.stderr
        finally:
            saved.rename(revision)
            (root / latest.name).rename(latest)
            (root / owner.name).rename(owner)

        seed = f"""
import asyncio
from app import db
async def seed():
    async with db.async_session_maker() as session:
        user = db.User(email="legacy-{auth}@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="legacy-{auth}", user_id=user.id)
        session.add(space)
        await session.flush()
        doc = db.Document(
            search_space_id=space.id, title="旧古琴谱", document_type=db.DocumentType.FILE,
            content="旧摘要不可当完整正文", content_hash="legacy-{auth}",
            blocknote_document=[], embedding=None,
        )
        session.add(doc)
        await session.flush()
        for part in ["古琴谱原文", "尾段完整"]:
            session.add(db.Chunk(document_id=doc.id, content=part, embedding=None))
        await session.commit()
        print("LEGACY", doc.id, space.id)
asyncio.run(seed())
"""
        details = _execute(sandbox, root, seed, auth=auth)
        doc_id, _ = map(int, re.search(r"LEGACY (\d+) (\d+)", details).groups())
        database = root / "data" / "ty-notebook.db"
        checkpoint = database.with_name("ty-notebook.checkpoints.db")
        before = _pair_ids(database)
        checkpoint_before = checkpoint.read_bytes()
        assert _read(database, "SELECT version_num FROM local_alembic_version") == [
            ("0002_oauth",)
        ]
        assert not _read(
            database,
            "SELECT name FROM sqlite_master WHERE name='documents_fts'",
        )

        upgraded = _migrate(
            sandbox,
            root,
            "upgrade",
            "--backup-dir",
            str(root / "backup"),
            auth=auth,
        )
        assert upgraded.returncode == 0, upgraded.stderr
        assert _read(database, "SELECT version_num FROM local_alembic_version") == [
            ("0005_local_owner",)
        ]
        assert _pair_ids(database) == before
        assert checkpoint.read_bytes() == checkpoint_before
        assert bool(
            _read(
                database,
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='oauth_account'",
            )
        ) == (auth == "GOOGLE")

        row = _read(
            database,
            "SELECT title, body, generation, dirty FROM documents_fts_content_map WHERE document_id=?",
            (doc_id,),
        )
        assert len(row) == 1 and row[0][0] == "旧古琴谱"
        assert row[0][1] == "古琴谱原文尾段完整"
        assert row[0][2] and row[0][3] == 0
        assert _read(
            database,
            "SELECT rowid FROM documents_fts WHERE documents_fts MATCH ?",
            ('"古琴谱"',),
        ) == [(doc_id,)]
        assert (
            _read(
                database,
                "SELECT rowid FROM documents_fts WHERE documents_fts MATCH ?",
                ('"古琴"',),
            )
            == []
        )

        atomic = f"""
import asyncio
from sqlalchemy import text
from app import db
from app.infrastructure.database.local_search import probe_search, remove_projection, sync_projection

async def run():
    doc_id = {doc_id}
    async with db.async_session_maker() as session:
        doc = await session.get(db.Document, doc_id)
        original = (await session.execute(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {{"id": doc_id}})).scalar_one()
        await sync_projection(session, doc, "古琴谱原文尾段完整")
        await session.commit()
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "fts"
        repeated = (await session.execute(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {{"id": doc_id}})).scalar_one()
        assert repeated == original
        assert (await session.execute(text("SELECT count(*) FROM documents_fts_content_map"))).scalar_one() == 1
        assert (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one() == 1

        doc = await session.get(db.Document, doc_id)
        doc.title = "改名后的琴谱"
        await sync_projection(session, doc, "古琴谱更新尾段")
        await session.commit()
    async with db.async_session_maker() as session:
        changed = (await session.execute(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {{"id": doc_id}})).scalar_one()
        assert changed != original
        assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {{"q": '"更新尾"'}})).scalar_one() == 1
        assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {{"q": '"旧古琴谱"'}})).scalar_one() == 0

        doc = await session.get(db.Document, doc_id)
        await sync_projection(session, doc, "只存在于回滚")
        await session.rollback()
    async with db.async_session_maker() as session:
        row = (await session.execute(text("SELECT body, generation FROM documents_fts_content_map WHERE document_id=:id"), {{"id": doc_id}})).one()
        assert tuple(row) == ("古琴谱更新尾段", changed)
        assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {{"q": '"只存在于"'}})).scalar_one() == 0

        await remove_projection(session, doc_id)
        await session.delete(await session.get(db.Document, doc_id))
        await session.commit()
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "fts"
        assert (await session.execute(text("SELECT count(*) FROM documents_fts"))).scalar_one() == 0
        assert (await session.execute(text("SELECT count(*) FROM documents_fts_pending_delete"))).scalar_one() == 0

asyncio.run(run())
"""
        _execute(sandbox, root, atomic, auth=auth)
        # Reopen from disk after every writer has exited.
        assert _read(database, "SELECT count(*) FROM documents_fts_content_map") == [
            (0,)
        ]
        assert _read(database, "SELECT count(*) FROM documents_fts") == [(0,)]

    fresh = tmp_path / "fresh-google"
    assert _migrate(sandbox, fresh, "init", auth="GOOGLE").returncode == 0
    with closing(sqlite3.connect(fresh / "data" / "ty-notebook.db")) as conn:
        assert conn.execute(
            "SELECT version_num FROM local_alembic_version"
        ).fetchone() == ("0005_local_owner",)
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='oauth_account'"
        ).fetchone()


def test_missing_trigram_stays_dirty(probe) -> None:
    code = r"""
import asyncio
from sqlalchemy import text

from app import db
from app.infrastructure.database import local_search
from app.infrastructure.database.local_search import (
    probe_search,
    remove_projection,
    sync_projection,
)

real_capability = local_search._trigram_capability


async def run():
    async with db.async_session_maker() as session:
        user = db.User(email="degrade@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        a = db.SearchSpace(name="A", user_id=user.id)
        b = db.SearchSpace(name="B", user_id=user.id)
        session.add_all([a, b])
        await session.flush()
        doc = db.Document(
            search_space_id=a.id, title="离线笔记", document_type=db.DocumentType.NOTE,
            content="", content_hash="degrade-a", blocknote_document=[], embedding=None,
        )
        session.add(doc)
        await session.flush()
        await sync_projection(session, doc, "古琴谱原正文")
        await session.commit()
        doc_id, space_a, space_b = doc.id, a.id, b.id
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "fts"
        generation_before = (await session.execute(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})).scalar_one()

    local_search._trigram_capability = lambda: "缺少 trigram 分词扩展"
    try:
        async with db.async_session_maker() as session:
            doc = await session.get(db.Document, doc_id)
            await sync_projection(session, doc, "新琴曲正文")
            await session.commit()
        async with db.async_session_maker() as session:
            row = (await session.execute(text("SELECT body, generation, dirty FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})).one()
            assert row.body == "新琴曲正文" and row.dirty == 1
            assert row.generation != generation_before
            assert await probe_search(session) == "literal"
            # The old FTS row is still physically openable; it must not be ranked while dirty.
            assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {"q": '"古琴谱"'})).scalar_one() == 1
            assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {"q": '"新琴曲"'})).scalar_one() == 0
    finally:
        local_search._trigram_capability = real_capability

    async with db.async_session_maker() as session:
        assert await probe_search(session) == "literal"
        doc = await session.get(db.Document, doc_id)
        await sync_projection(session, doc, "新琴曲正文")
        await session.commit()
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "literal"
        assert (await session.execute(text("SELECT dirty FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})).scalar_one() == 1

        # Removing under degradation keeps a durable old-space note and leaves business rows alone.
        local_search._trigram_capability = lambda: "缺少 trigram 分词扩展"
        try:
            await remove_projection(session, doc_id)
            await session.commit()
        finally:
            local_search._trigram_capability = real_capability
        assert (await session.execute(text("SELECT count(*) FROM documents WHERE id=:id"), {"id": doc_id})).scalar_one() == 1
    async with db.async_session_maker() as session:
        assert (await session.execute(text("SELECT document_id, space_id FROM documents_fts_pending_delete"))).all() == [(doc_id, space_a)]
        assert (await session.execute(text("SELECT count(*) FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})).scalar_one() == 0
        old_doc = await session.get(db.Document, doc_id)
        await session.delete(old_doc)
        await session.commit()
    async with db.async_session_maker() as session:
        reused = db.Document(
            id=doc_id, search_space_id=space_b, title="B 的新文档", document_type=db.DocumentType.FILE,
            content="", content_hash="reuse-b", embedding=None,
        )
        session.add(reused)
        await session.flush()
        await sync_projection(session, reused, "跨空间新正文")
        await session.commit()
    async with db.async_session_maker() as session:
        assert await probe_search(session) == "literal"
        assert (await session.execute(text("SELECT document_id, space_id FROM documents_fts_pending_delete WHERE document_id=:id"), {"id": doc_id})).all() == [(doc_id, space_a)]
        row = (await session.execute(text("SELECT dirty FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})).scalar_one()
        assert row == 1
        assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE documents_fts MATCH :q"), {"q": '"跨空间新"'})).scalar_one() == 0

asyncio.run(run())
"""
    probe(code)
