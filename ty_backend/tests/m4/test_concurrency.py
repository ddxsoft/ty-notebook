"""T5: short SQLite writes, optimistic versions, and fenced job completion."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.infrastructure.database.write_retry import DatabaseBusyError, run_short_write


@pytest.mark.asyncio
async def test_lock_exhaustion_records_wait_rollback_and_retry(tmp_path):
    from app.infrastructure.database.engine import register_sqlite_pragmas

    db_path = tmp_path / "locks.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE writes (value TEXT NOT NULL)")
        connection.commit()

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path.as_posix()}",
        connect_args={"timeout": 5},
    )
    register_sqlite_pragmas(engine)

    class TrackingSession(AsyncSession):
        rollbacks = 0
        closes = 0

        async def rollback(self):
            type(self).rollbacks += 1
            return await super().rollback()

        async def close(self):
            type(self).closes += 1
            return await super().close()

    maker = async_sessionmaker(engine, class_=TrackingSession, expire_on_commit=False)

    async def insert(session):
        await session.execute(
            text("INSERT INTO writes(value) VALUES (:value)"), {"value": "row"}
        )
        return "inserted"

    class Holder:
        def __init__(self):
            self.ready = threading.Event()
            self.release = threading.Event()
            self.thread = threading.Thread(target=self.hold, daemon=True)

        def hold(self):
            connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                self.ready.set()
                self.release.wait(20)
                connection.execute("COMMIT")
            finally:
                connection.close()

        def start(self):
            self.thread.start()
            assert self.ready.wait(5)

        def stop(self):
            self.release.set()
            self.thread.join(timeout=5)
            assert not self.thread.is_alive()

    def row_count():
        with sqlite3.connect(db_path, timeout=5) as connection:
            return int(connection.execute("SELECT count(*) FROM writes").fetchone()[0])

    # First real timeout: release the lock, then a fresh invocation succeeds.
    first = Holder()
    first.start()
    try:
        started = time.monotonic()
        with pytest.raises(DatabaseBusyError) as exhausted:
            await run_short_write(maker, insert, max_attempts=1)
        elapsed = time.monotonic() - started
    finally:
        first.stop()
    assert elapsed >= 4.5, elapsed
    assert exhausted.value.attempts == 1
    assert len(exhausted.value.waits) == 1
    assert exhausted.value.waits[0] >= 4.5
    assert exhausted.value.retryable is True
    assert "database is locked" not in str(exhausted.value).lower()
    assert row_count() == 0
    assert TrackingSession.rollbacks == 1
    assert TrackingSession.closes == 1

    assert await run_short_write(maker, insert, max_attempts=2) == "inserted"
    assert row_count() == 1
    assert TrackingSession.closes == 2

    # Persistent holder: both bounded attempts wait, roll back, and close.
    TrackingSession.rollbacks = 0
    TrackingSession.closes = 0
    second = Holder()
    second.start()
    try:
        started = time.monotonic()
        with pytest.raises(DatabaseBusyError) as persistent:
            await run_short_write(maker, insert, max_attempts=2)
        total = time.monotonic() - started
    finally:
        second.stop()
    assert total >= 9.5, total
    assert persistent.value.attempts == 2
    assert len(persistent.value.waits) == 2
    assert all(wait >= 4.5 for wait in persistent.value.waits)
    assert TrackingSession.rollbacks == 2
    assert TrackingSession.closes == 2
    assert row_count() == 1
    await engine.dispose()


_SEED = r"""
import asyncio
from types import SimpleNamespace

from app import db
from sqlalchemy import text

async def seed_org():
    async with db.async_session_maker() as session:
        user = db.User(
            email="m5@example.com",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="M5", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(
            user_id=user.id, search_space_id=space.id, is_owner=True
        ))
        await session.commit()
        return user.id, space.id
"""


def test_save_while_provider_paused(probe):
    probe(
        _SEED
        + r"""
from app.services import translation_job
from app.services.local_document_write import save_local_text
from app.services.translation.base import TranslationResult

async def main():
    user_id, space_id = await seed_org()
    async with db.async_session_maker() as session:
        note = db.Document(
            search_space_id=space_id, title="Foreground", document_type=db.DocumentType.NOTE,
            content="", content_hash="", embedding=None, blocknote_document=[],
        )
        session.add(note)
        item = db.ReaderItem(
            search_space_id=space_id, source_type="uploaded_book", source_id="paused-reader",
            title="Paused", kind="book", format="epub", source_lang="en", parse_status="ready",
            total_chapters=1, total_blocks=1,
        )
        session.add(item)
        await session.flush()
        chapter = db.ReaderChapter(
            reader_item_id=item.id, chapter_key="ch", order_index=0, level=1,
            title="Chapter", block_count=1, char_count=25,
        )
        session.add(chapter)
        await session.flush()
        block = db.ReaderBlock(
            reader_item_id=item.id, chapter_id=chapter.id, order_index=0,
            block_type="paragraph", source_text="Paused provider paragraph.", content_hash="paused-hash",
            translatable=True,
        )
        session.add(block)
        job = db.TranslationJob(
            search_space_id=space_id, reader_item_id=item.id, target_lang="zh-CN",
            style="standard", status="queued", total_blocks=1, completed_blocks=0,
            skipped_blocks=0, failed_blocks=0, celery_task_id="exec-paused", created_by_id=user_id, error_message="Dispatch confirmation pending",
        )
        session.add(job)
        await session.commit()
        note_id, job_id = note.id, job.id

    started = asyncio.Event()
    release = asyncio.Event()
    save_done = asyncio.Event()

    class PausedProvider:
        provider_name = "test"
        model_name = "paused"
        placeholder_mode = "llm"
        async def translate_once(self, request):
            started.set()
            await release.wait()
            return TranslationResult(text="translated", provider=self.provider_name, model_name=self.model_name)

    async def run_job():
        async with db.async_session_maker() as session:
            return await translation_job._run_translation_job(
                session, job_id, provider=PausedProvider(), task_id="exec-paused"
            )

    async def foreground_save():
        async with db.async_session_maker() as independent:
            document = await independent.get(db.Document, note_id)
            await save_local_text(independent, document, "Foreground save while provider is paused.")
            await independent.commit()
        save_done.set()

    worker = asyncio.create_task(run_job())
    await asyncio.wait_for(started.wait(), timeout=5)
    # A late producer error cannot downgrade work already claimed by the worker.
    from app.services.task_recovery import settle_dispatch
    async with db.async_session_maker() as producer:
        job = await producer.get(db.TranslationJob, job_id)
        assert not await settle_dispatch(producer, job, failure="Lost acknowledgement")
        assert job.status == "running"
    # A second delivery while the first model request is suspended must exit.
    assert await asyncio.wait_for(run_job(), timeout=2) is False
    await asyncio.wait_for(foreground_save(), timeout=3)
    assert save_done.is_set() and not release.is_set()
    release.set()
    assert await asyncio.wait_for(worker, timeout=10) is True
    async with db.async_session_maker() as session:
        document = await session.get(db.Document, note_id)
        assert "Foreground save" in document.content
        finished = await session.get(db.TranslationJob, job_id)
        assert finished.status == "completed"

asyncio.run(main())
"""
    )


def test_stale_chapter(probe):
    probe(
        _SEED
        + r"""
from fastapi import HTTPException
from unittest.mock import AsyncMock
from app.routes import writing_routes
from app.schemas.writing import ChapterUpdate
from app.services.writing.book_service import update_chapter

async def main():
    user_id, space_id = await seed_org()
    async with db.async_session_maker() as session:
        book = db.Book(
            search_space_id=space_id, created_by_id=user_id, title="Versioned",
            book_type="nonfiction", language="zh-CN", status="drafting",
            style_guide={}, source_scope={}, cover_config={},
        )
        session.add(book)
        await session.flush()
        chapter = db.BookChapter(
            book_id=book.id, chapter_key="ch-version", node_kind="chapter", order_index=0,
            level=1, title="Chapter", status="drafting", beat_sheet=[], content_md="Original.",
            citations_json={}, word_count=2, content_hash="", version=1,
        )
        session.add(chapter)
        await session.commit()
        book_id, chapter_id = book.id, chapter.id

    async with db.async_session_maker() as first, db.async_session_maker() as stale:
        first_book = await first.get(db.Book, book_id)
        first_chapter = await first.get(db.BookChapter, chapter_id)
        stale_book = await stale.get(db.Book, book_id)
        stale_chapter = await stale.get(db.BookChapter, chapter_id)
        # Finish the stale reader's read transaction while retaining version=1.
        await stale.commit()
        updated = await update_chapter(
            first, first_book, first_chapter,
            {"content_md": "First writer wins.", "expected_version": 1},
        )
        assert updated.version == 2
        writing_routes.check_permission = AsyncMock()
        try:
            await writing_routes.update_book_chapter(
                book_id,
                chapter_id,
                ChapterUpdate(content_md="Stale writer must lose.", expected_version=1),
                session=stale,
                user=SimpleNamespace(id=user_id),
            )
        except HTTPException as exc:
            assert exc.status_code == 409, exc.detail
            response_status = exc.status_code
        else:
            response_status = 200
        assert response_status == 409, response_status
        await stale.rollback()
    async with db.async_session_maker() as session:
        final = await session.get(db.BookChapter, chapter_id)
        assert final.version == 2
        assert final.content_md == "First writer wins."

asyncio.run(main())
"""
    )


def test_duplicate_publish(probe):
    probe(
        _SEED
        + r"""
from app.services.writing import reader_publish_service

async def main():
    user_id, space_id = await seed_org()
    async with db.async_session_maker() as session:
        book = db.Book(
            search_space_id=space_id, created_by_id=user_id, title="Publish Once",
            book_type="nonfiction", language="zh-CN", status="drafting",
            style_guide={}, source_scope={}, cover_config={},
        )
        session.add(book)
        await session.flush()
        session.add(db.BookChapter(
            book_id=book.id, chapter_key="publish-1", node_kind="chapter", order_index=0,
            level=1, title="Published Chapter", status="final", beat_sheet=[],
            content_md="A single published paragraph with stable text.", citations_json={},
            word_count=7, content_hash="", version=1,
        ))
        await session.commit()
        book_id = book.id

    provider_calls = 0
    original_sync = reader_publish_service.sync_reader_item_revision
    original_persist = reader_publish_service.persist_parsed_book
    async def counted_sync(*args, **kwargs):
        nonlocal provider_calls
        provider_calls += 1
        return await original_sync(*args, **kwargs)
    async def counted_persist(*args, **kwargs):
        nonlocal provider_calls
        provider_calls += 1
        return await original_persist(*args, **kwargs)
    reader_publish_service.sync_reader_item_revision = counted_sync
    reader_publish_service.persist_parsed_book = counted_persist

    async with db.async_session_maker() as session:
        book = await session.get(db.Book, book_id)
        first = await reader_publish_service.publish_book_to_reader(session, book)
    assert first["created"] is True
    async with db.async_session_maker() as refreshed_session:
        refreshed = await refreshed_session.get(db.Book, book_id)
        second = await reader_publish_service.publish_book_to_reader(refreshed_session, refreshed)
    assert second["created"] is False
    assert second["reader_item_id"] == first["reader_item_id"]
    async with db.async_session_maker() as session:
        published_items = int(await session.scalar(text(
            "SELECT count(*) FROM reader_items WHERE source_type='book_draft' AND source_id=:book"
        ), {"book": str(book_id)}))
        published_chapters = int(await session.scalar(text(
            "SELECT count(*) FROM reader_chapters WHERE reader_item_id=:item"
        ), {"item": first["reader_item_id"]}))
        assert published_items == 1
        assert published_chapters == 1
    assert provider_calls == published_items == 1, (provider_calls, published_items)

asyncio.run(main())
"""
    )


def test_cancel_and_late_finish(probe):
    probe(
        _SEED
        + r"""
from app.services import translation_job
from app.services.translation.base import TranslationResult

async def main():
    user_id, space_id = await seed_org()
    async with db.async_session_maker() as session:
        item = db.ReaderItem(
            search_space_id=space_id, source_type="uploaded_book", source_id="cancel-reader",
            title="Cancel", kind="book", format="epub", source_lang="en", parse_status="ready",
            total_chapters=1, total_blocks=1,
        )
        session.add(item)
        await session.flush()
        chapter = db.ReaderChapter(
            reader_item_id=item.id, chapter_key="ch", order_index=0, level=1,
            title="Chapter", block_count=1, char_count=25,
        )
        session.add(chapter)
        await session.flush()
        session.add(db.ReaderBlock(
            reader_item_id=item.id, chapter_id=chapter.id, order_index=0,
            block_type="paragraph", source_text="Cancelled provider paragraph.", content_hash="cancel-hash",
            translatable=True,
        ))
        job = db.TranslationJob(
            search_space_id=space_id, reader_item_id=item.id, target_lang="zh-CN",
            style="standard", status="queued", total_blocks=1, completed_blocks=0,
            skipped_blocks=0, failed_blocks=0, celery_task_id="exec-cancelled", created_by_id=user_id,
        )
        session.add(job)
        await session.commit()
        job_id = job.id

    started = asyncio.Event()
    release = asyncio.Event()
    class PausedProvider:
        provider_name = "test"
        model_name = "paused"
        placeholder_mode = "llm"
        async def translate_once(self, request):
            started.set()
            await release.wait()
            return TranslationResult(text="late translation", provider=self.provider_name, model_name=self.model_name)

    async def run_job():
        async with db.async_session_maker() as session:
            return await translation_job._run_translation_job(
                session, job_id, provider=PausedProvider(), task_id="exec-cancelled"
            )

    worker = asyncio.create_task(run_job())
    await asyncio.wait_for(started.wait(), timeout=5)
    async with db.async_session_maker() as other:
        cancelled = await other.get(db.TranslationJob, job_id)
        cancelled.status = "cancelled"
        await other.commit()
    release.set()
    await asyncio.wait_for(worker, timeout=10)
    async with db.async_session_maker() as session:
        final = await session.get(db.TranslationJob, job_id)
        assert final.status == "cancelled"
        assert final.celery_task_id == "exec-cancelled"
        translations = int(await session.scalar(text("SELECT count(*) FROM block_translations")))
        assert translations == 0, "late provider output must not land after cancellation"

asyncio.run(main())
"""
    )


def test_book_worker_cannot_overwrite_concurrent_cancellation(probe):
    probe(
        _SEED
        + r"""
from app.tasks.celery_tasks.writing_tasks import _finish_job, _update_progress

async def main():
    uid, sid = await seed_org()
    async with db.async_session_maker() as session:
        book = db.Book(search_space_id=sid, created_by_id=uid, title="Race",
                       book_type="nonfiction", language="en", status="drafting",
                       style_guide={}, source_scope={}, cover_config={})
        session.add(book)
        await session.flush()
        job = db.BookJob(search_space_id=sid, book_id=book.id, created_by_id=uid,
                         job_type="export_book", status="running", celery_task_id="mine")
        session.add(job)
        await session.commit()
        jid = job.id
    for finish in (True, False):
        stale = db.async_session_maker()
        cached = await stale.get(db.BookJob, jid)
        assert cached.status == "running"
        async with db.async_session_maker() as other:
            row = await other.get(db.BookJob, jid)
            row.status = "cancelled"
            await other.commit()
        if finish:
            await _finish_job(lambda: stale, jid, "completed", task_id="mine", artifact_path="late")
        else:
            await _update_progress(lambda: stale, jid, 2, 3, "late", task_id="mine")
        async with db.async_session_maker() as check:
            row = await check.get(db.BookJob, jid)
            assert row.status == "cancelled" and not row.artifact_path and row.progress_current == 0
            row.status = "running"
            await check.commit()

asyncio.run(main())
"""
    )
