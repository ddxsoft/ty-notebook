"""Integration tests for M4 export jobs, downloads and reader publish (M4-2c/M4-3)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import config
from app.db import (
    BlockTranslation,
    Book,
    BookChapter,
    BookJob,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    get_async_session,
)
from app.infrastructure.tasks.dispatcher import get_task_dispatcher
from app.tasks.celery_tasks.writing_tasks import _execute_book_job
from app.users import current_active_user
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    make_book,
    make_chapter,
    make_job,
)
from tests.writing_m4_support import build_m4_session_maker


@pytest.fixture
async def session_maker(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WRITING_EXPORT_DIR", str(tmp_path / "exports"))
    maker, dispose = await build_m4_session_maker()
    yield maker
    await dispose()


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
    monkeypatch.setattr(config, "READER_ENABLED", True)


@pytest.fixture(autouse=True)
def check_permission_mock():
    check = AsyncMock()
    with (
        patch("app.routes.writing_routes.check_permission", new=check),
        patch("app.routes.writing_jobs_routes.check_permission", new=check),
    ):
        yield check


class RecordingDispatcher:
    def __init__(self):
        self.calls = []

    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append((name, args, dict(kwargs), task_id))
        return task_id

    async def revoke(self, task_id, *, terminate=False):
        return None

    async def state(self, task_id):
        raise AssertionError("not used")


def _app(session, dispatcher=None) -> FastAPI:
    from app.routes.writing_jobs_routes import writing_jobs_router
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.include_router(writing_jobs_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    if dispatcher is not None:
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    return app


async def _request(app: FastAPI, method: str, url: str, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


async def _seed(session, *, two_chapters: bool = True) -> None:
    session.add(make_book(language="zh-CN"))
    session.add(make_chapter(1, status="final"))
    if two_chapters:
        session.add(
            make_chapter(
                2,
                order_index=1,
                chapter_key="ch-02",
                title="第二章",
                status="final",
                content_md="第二章正文，讨论方法[citation:zk-1]。",
            )
        )
    await session.commit()


# ---------------------------------------------------------------------------
# 1. Independent WRITING_EXPORT_ENABLED switch
# ---------------------------------------------------------------------------


async def test_export_job_respects_writing_export_enabled_independently_of_ai_enabled(
    session_maker, monkeypatch
):
    async with session_maker() as session:
        await _seed(session)
        dispatcher = RecordingDispatcher()
        app = _app(session, dispatcher)
        with (
            patch(
                "app.routes.writing_jobs_routes.check_permission",
                AsyncMock(),
            ),
        ):

            monkeypatch.setattr(config, "WRITING_AI_ENABLED", False)
            monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
            export = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "export_book", "params": {"format": "markdown_zip"}},
            )
            assert export.status_code == 201, export.text
            draft = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "draft_chapter", "chapter_id": 1},
            )
            assert draft.status_code == 503, draft.text

            monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
            monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", False)
            disabled_export = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "export_book", "params": {"format": "epub"}},
            )
            assert disabled_export.status_code == 503, disabled_export.text
            download = await _request(
                app,
                "GET",
                f"/api/v1/books/1/exports/{export.json()['id']}/download",
            )
            assert download.status_code == 503, download.text
            consistency = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "consistency_check", "chapter_id": 1},
            )
            assert consistency.status_code == 201, consistency.text


# ---------------------------------------------------------------------------
# 2. Celery export + authenticated download
# ---------------------------------------------------------------------------


async def test_celery_export_job_writes_artifact_and_download_endpoint_streams_file(
    session_maker, tmp_path
):
    async with session_maker() as session:
        await _seed(session)
        jobs = [
            make_job(
                chapter_id=None,
                job_type="export_book",
                params={"format": "markdown_zip"},
            ),
            make_job(
                chapter_id=None,
                job_type="export_book",
                params={"format": "epub"},
            ),
        ]
        session.add_all(jobs)
        await session.commit()
        job_ids = [job.id for job in jobs]

    for job_id in job_ids:
        assert await _execute_book_job(job_id, session_maker=session_maker)

    async with session_maker() as session:
        for job_id, suffix, media_type in (
            (job_ids[0], ".zip", "application/zip"),
            (job_ids[1], ".epub", "application/epub+zip"),
        ):
            job = await session.get(BookJob, job_id)
            assert job.status == "completed"
            assert job.artifact_path
            assert job.result_payload["filename"].endswith(suffix)
            assert job.result_payload["size_bytes"] > 0
            assert (tmp_path / "exports" / job.artifact_path).is_file()

            app = _app(session)
            response = await _request(
                app, "GET", f"/api/v1/books/1/exports/{job_id}/download"
            )
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith(media_type)
            assert "attachment" in response.headers["content-disposition"]
            assert (
                job.result_payload["filename"]
                in response.headers["content-disposition"]
            )
            assert len(response.content) == job.result_payload["size_bytes"]

        pending = make_job(chapter_id=None, job_type="export_book")
        session.add(pending)
        await session.commit()
        app = _app(session)
        early = await _request(
            app, "GET", f"/api/v1/books/1/exports/{pending.id}/download"
        )
        assert early.status_code == 409, early.text

        tampered = await session.get(BookJob, job_ids[1])
        tampered.artifact_path = "../../secret"
        await session.commit()
        app = _app(session)
        blocked = await _request(
            app, "GET", f"/api/v1/books/1/exports/{tampered.id}/download"
        )
        assert blocked.status_code in (403, 404)


# ---------------------------------------------------------------------------
# 3. Cross-space download RBAC
# ---------------------------------------------------------------------------


async def test_export_download_enforces_cross_space_rbac(
    session_maker, check_permission_mock
):
    async with session_maker() as session:
        await _seed(session)
        job = make_job(chapter_id=None, job_type="export_book")
        session.add(job)
        await session.commit()
        job_id = job.id

    assert await _execute_book_job(job_id, session_maker=session_maker)

    async with session_maker() as session:
        check_permission_mock.side_effect = HTTPException(
            status_code=403, detail="cross-space"
        )
        app = _app(session)
        response = await _request(
            app, "GET", f"/api/v1/books/1/exports/{job_id}/download"
        )
        assert response.status_code == 403, response.text


# ---------------------------------------------------------------------------
# 4. First publish to reader
# ---------------------------------------------------------------------------


async def test_publish_to_reader_creates_reader_item_and_links_book(
    session_maker,
):
    async with session_maker() as session:
        await _seed(session)
        app = _app(session)
        response = await _request(
            app, "POST", "/api/v1/books/1/publish-to-reader", json={}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["created"] is True
        assert body["total_chapters"] == 2
        assert body["total_blocks"] >= 2
        assert body["inherited_translations"] == 0

        item = (
            await session.execute(
                select(ReaderItem).where(ReaderItem.source_type == "book_draft")
            )
        ).scalar_one()
        assert item.source_id == "1"
        assert item.search_space_id == SPACE_ID
        assert item.kind == "book"
        assert item.id == body["reader_item_id"]

        chapters = (
            (
                await session.execute(
                    select(ReaderChapter)
                    .where(ReaderChapter.reader_item_id == item.id)
                    .order_by(ReaderChapter.order_index)
                )
            )
            .scalars()
            .all()
        )
        assert len(chapters) == body["total_chapters"]
        assert chapters[0].title.startswith("第 1 章")
        assert chapters[1].title.startswith("第 2 章")

        blocks = (
            (
                await session.execute(
                    select(ReaderBlock).where(ReaderBlock.reader_item_id == item.id)
                )
            )
            .scalars()
            .all()
        )
        assert len(blocks) == body["total_blocks"]

        book = await session.get(Book, 1)
        assert book.linked_reader_item_id == item.id


# ---------------------------------------------------------------------------
# 5. Republish inherits edited translations by content hash
# ---------------------------------------------------------------------------


async def test_republish_to_reader_inherits_unchanged_bilingual_translations_by_hash(
    session_maker,
):
    async with session_maker() as session:
        await _seed(session)
        app = _app(session)
        first = await _request(
            app, "POST", "/api/v1/books/1/publish-to-reader", json={}
        )
        assert first.status_code == 200, first.text
        item_id = first.json()["reader_item_id"]

        chapter_one = (
            (
                await session.execute(
                    select(ReaderChapter)
                    .where(
                        ReaderChapter.reader_item_id == item_id,
                        ReaderChapter.title == "第 1 章",
                    )
                    .order_by(ReaderChapter.order_index)
                )
            )
            .scalars()
            .first()
        )
        assert chapter_one is not None
        block = (
            (
                await session.execute(
                    select(ReaderBlock)
                    .where(ReaderBlock.chapter_id == chapter_one.id)
                    .order_by(ReaderBlock.order_index)
                )
            )
            .scalars()
            .first()
        )
        assert block is not None
        session.add(
            BlockTranslation(
                block_id=block.id,
                reader_item_id=item_id,
                chapter_id=chapter_one.id,
                content_hash=block.content_hash,
                target_lang="en",
                style="standard",
                translated_text="Manually polished English",
                provider="manual",
                model_name="human",
                is_user_edited=True,
            )
        )
        chapter_two = await session.get(BookChapter, 2)
        chapter_two.content_md = "修订后的第二章正文，新增论据。"
        await session.commit()

        second = await _request(
            app, "POST", "/api/v1/books/1/publish-to-reader", json={}
        )
        assert second.status_code == 200, second.text
        body = second.json()
        assert body["created"] is False
        assert body["reader_item_id"] == item_id
        assert body["inherited_translations"] >= 1

        translations = (
            (
                await session.execute(
                    select(BlockTranslation).where(
                        BlockTranslation.reader_item_id == item_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any(
            row.translated_text == "Manually polished English" and row.is_user_edited
            for row in translations
        )
        texts = (
            (
                await session.execute(
                    select(ReaderBlock.source_text).where(
                        ReaderBlock.reader_item_id == item_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any("修订后的第二章正文" in text for text in texts)


# ---------------------------------------------------------------------------
# 6. Reader disabled
# ---------------------------------------------------------------------------


async def test_publish_to_reader_returns_503_when_reader_disabled(
    session_maker, monkeypatch
):
    async with session_maker() as session:
        await _seed(session)
        monkeypatch.setattr(config, "READER_ENABLED", False)
        app = _app(session)
        response = await _request(
            app, "POST", "/api/v1/books/1/publish-to-reader", json={}
        )
        assert response.status_code == 503, response.text
        items = (await session.execute(select(ReaderItem))).scalars().all()
        assert items == []


async def test_create_export_job_validates_format_before_enqueuing(session_maker):
    async with session_maker() as session:
        await _seed(session)
        dispatcher = RecordingDispatcher()
        app = _app(session, dispatcher)

        unknown = await _request(
            app,
            "POST",
            "/api/v1/books/1/jobs",
            json={"job_type": "export_book", "params": {"format": "mobi"}},
        )
        assert unknown.status_code == 400, unknown.text
        assert dispatcher.calls == []

        with (
            patch(
                "app.routes.writing_jobs_routes.list_available_export_formats",
                return_value=["markdown_zip", "epub"],
            ),
        ):
            unavailable = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "export_book", "params": {"format": "docx"}},
            )
            assert unavailable.status_code == 503, unavailable.text
            assert dispatcher.calls == []
