"""Integration tests for M3 Celery writing jobs and consistency-report routes."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.celery_app import celery_app
from app.config import config
from app.db import BookConsistencyReport, BookJob, get_async_session
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    get_task_dispatcher,
)
from app.services.writing.chapter_draft_service import ChapterDraftCancelledError
from app.tasks.celery_tasks.writing_tasks import _execute_book_job
from app.users import current_active_user
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_job,
    make_report,
)


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


@pytest.fixture(autouse=True)
def check_permission_mock():
    with patch(
        "app.routes.writing_jobs_routes.check_permission", new=AsyncMock()
    ) as jobs_check:
        yield jobs_check


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)


class RecordingDispatcher:
    def __init__(self, *, fail=False):
        self.calls = []
        self.revocations = []
        self.fail = fail

    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append((name, args, dict(kwargs), task_id))
        if self.fail:
            raise DispatchUnavailable("Task execution service is unavailable")
        return task_id

    async def revoke(self, task_id, *, terminate=False):
        self.revocations.append((task_id, terminate))

    async def state(self, task_id):
        raise AssertionError("not used")


def _app(session, dispatcher=None):
    from app.routes.writing_jobs_routes import writing_jobs_router

    app = FastAPI()
    app.include_router(writing_jobs_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    if dispatcher is not None:
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


async def _seed(session):
    session.add(make_book())
    session.add(make_book(book_id=2, title="另一本书"))
    session.add(make_chapter(1))
    session.add(make_chapter(2, book_id=2, chapter_key="ch-02"))
    await session.commit()


async def test_create_job_validates_type_chapter_and_writing_ai_switch(
    session_maker, monkeypatch
):
    async with session_maker() as session:
        await _seed(session)

        monkeypatch.setattr(config, "WRITING_AI_ENABLED", False)
        app = _app(session)
        for job_type in ("draft_chapter", "consistency_check", "bible_sync"):
            response = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": job_type, "chapter_id": 1},
            )
            assert response.status_code == 503, f"{job_type}: {response.text}"

        monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
        missing = await _request(
            app,
            "POST",
            "/api/v1/books/1/jobs",
            json={"job_type": "draft_chapter"},
        )
        assert missing.status_code == 400

        foreign = await _request(
            app,
            "POST",
            "/api/v1/books/1/jobs",
            json={"job_type": "draft_chapter", "chapter_id": 2},
        )
        assert foreign.status_code == 404

        dispatcher = RecordingDispatcher()
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
        created = await _request(
            app,
            "POST",
            "/api/v1/books/1/jobs",
            json={
                "job_type": "draft_chapter",
                "chapter_id": 1,
                "params": {"note": "test"},
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["status"] == "queued"
        assert len(dispatcher.calls) == 1
        assert dispatcher.calls[0][0] == "writing.run_book_job"
        assert dispatcher.calls[0][1] == (body["id"],)
        assert body["celery_task_id"] == dispatcher.calls[0][3]

        job = await session.get(BookJob, body["id"])
        assert job is not None
        assert job.status == "queued"
        assert job.search_space_id == SPACE_ID


async def test_celery_worker_executes_draft_consistency_and_bible_sync_jobs(
    session_maker,
):
    async with session_maker() as session:
        await _seed(session)
        jobs = [
            make_job(book_id=1, chapter_id=1, job_type="draft_chapter"),
            make_job(book_id=1, chapter_id=1, job_type="consistency_check"),
            make_job(book_id=1, chapter_id=None, job_type="bible_sync"),
        ]
        session.add_all(jobs)
        await session.commit()
        job_ids = [job.id for job in jobs]

    async def fake_draft(
        session, *, book, chapter, job_id=None, progress_callback=None, **kwargs
    ):
        if progress_callback:
            await progress_callback(1, 1, "起草完成")
        return SimpleNamespace(id=55)

    async def fake_consistency(
        session, *, book, job_id=None, progress_callback=None, **kwargs
    ):
        if progress_callback:
            await progress_callback(1, 1, "体检完成")
        return SimpleNamespace(id=66)

    async def fake_bible(
        session, *, book, job_id=None, progress_callback=None, **kwargs
    ):
        if progress_callback:
            await progress_callback(1, 1, "同步完成")
        return [SimpleNamespace(id=77), SimpleNamespace(id=78)]

    with (
        patch(
            "app.tasks.celery_tasks.writing_tasks.run_chapter_draft",
            new=AsyncMock(side_effect=fake_draft),
        ),
        patch(
            "app.tasks.celery_tasks.writing_tasks.run_consistency_check",
            new=AsyncMock(side_effect=fake_consistency),
        ),
        patch(
            "app.tasks.celery_tasks.writing_tasks.run_bible_sync",
            new=AsyncMock(side_effect=fake_bible),
        ),
    ):
        for job_id in job_ids:
            assert await _execute_book_job(job_id, session_maker=session_maker)

    async with session_maker() as session:
        stored = {
            job.id: job
            for job in (
                (await session.execute(select(BookJob).where(BookJob.id.in_(job_ids))))
                .scalars()
                .all()
            )
        }
        draft = stored[job_ids[0]]
        assert draft.status == "completed"
        assert draft.progress_current == 1
        assert draft.progress_total == 1
        assert "起草完成" in draft.progress_message
        assert draft.result_payload == {"proposal_id": 55}

        consistency = stored[job_ids[1]]
        assert consistency.status == "completed"
        assert consistency.result_payload == {"report_id": 66}

        bible = stored[job_ids[2]]
        assert bible.status == "completed"
        assert bible.result_payload == {"proposal_ids": [77, 78]}


async def test_cancel_job_sets_cancelled_and_stops_worker_gracefully(session_maker):
    async with session_maker() as session:
        await _seed(session)
        running = make_job(
            book_id=1,
            chapter_id=1,
            job_type="draft_chapter",
            status="running",
            celery_task_id="celery-9",
        )
        done = make_job(
            book_id=1,
            chapter_id=1,
            job_type="draft_chapter",
            status="completed",
        )
        cancelled = make_job(
            book_id=1,
            chapter_id=1,
            job_type="draft_chapter",
            status="cancelled",
        )
        session.add_all([running, done, cancelled])
        await session.commit()
        running_id, done_id, cancelled_id = running.id, done.id, cancelled.id

    dispatcher = RecordingDispatcher()
    async with session_maker() as session:
        app = _app(session, dispatcher)
        response = await _request(
            app, "POST", f"/api/v1/books/1/jobs/{running_id}/cancel"
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "cancelled"
        assert dispatcher.revocations == [("celery-9", True)]

    async with session_maker() as session:
        app = _app(session, dispatcher)
        conflict = await _request(
            app, "POST", f"/api/v1/books/1/jobs/{done_id}/cancel"
        )
        assert conflict.status_code == 409

    async with session_maker() as session:
        stored = await session.get(BookJob, running_id)
        assert stored.status == "cancelled"

    # A job cancelled before the worker starts is never executed.
    with patch(
        "app.tasks.celery_tasks.writing_tasks.run_chapter_draft",
        new=AsyncMock(),
    ) as draft:
        assert await _execute_book_job(cancelled_id, session_maker=session_maker)
        draft.assert_not_awaited()
    async with session_maker() as session:
        stored = await session.get(BookJob, cancelled_id)
        assert stored.status == "cancelled"

    # A job cancelled between beats is marked cancelled, never completed.
    async with session_maker() as session:
        between = make_job(book_id=1, chapter_id=1, job_type="draft_chapter")
        session.add(between)
        await session.commit()
        between_id = between.id

    async def cancelled_service(session, *, book, **kwargs):
        async with session_maker() as other:
            job = await other.get(BookJob, between_id)
            job.status = "cancelled"
            await other.commit()
        raise ChapterDraftCancelledError()

    with patch(
        "app.tasks.celery_tasks.writing_tasks.run_chapter_draft",
        new=AsyncMock(side_effect=cancelled_service),
    ):
        assert await _execute_book_job(between_id, session_maker=session_maker)

    async with session_maker() as session:
        stored = await session.get(BookJob, between_id)
        assert stored.status == "cancelled"


async def test_list_consistency_reports_and_toggle_issue_resolved(session_maker):
    async with session_maker() as session:
        await _seed(session)
        first = make_report(report_id=None)
        second = make_report(summary="更晚的报告", issues=[])
        session.add(first)
        await session.commit()
        session.add(second)
        await session.commit()
        first_id, report_id = first.id, second.id

    async with session_maker() as session:
        app = _app(session)
        listed = await _request(app, "GET", "/api/v1/books/1/consistency-reports")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert len(body) == 2
        assert body[0]["id"] == report_id

        patched = await _request(
            app,
            "PATCH",
            f"/api/v1/books/1/consistency-reports/{first_id}/issues/issue-1",
            json={"resolved": True},
        )
        assert patched.status_code == 200, patched.text
        issues = {item["id"]: item for item in patched.json()["issues"]}
        assert issues["issue-1"]["resolved"] is True
        assert issues["issue-2"]["resolved"] is False
        assert issues["issue-2"]["excerpt"] == "总而言之"

    async with session_maker() as session:
        stored = await session.get(BookConsistencyReport, first_id)
        assert stored.issues[0]["resolved"] is True
        assert stored.issues[1]["resolved"] is False

        app = _app(session)
        missing = await _request(
            app,
            "PATCH",
            f"/api/v1/books/1/consistency-reports/{first_id}/issues/nope",
            json={"resolved": True},
        )
        assert missing.status_code == 404


def test_celery_app_includes_writing_tasks_module():
    assert "app.tasks.celery_tasks.writing_tasks" in celery_app.conf.include


async def test_jobs_and_reports_enforce_space_rbac_isolation(
    session_maker, check_permission_mock
):
    async with session_maker() as session:
        await _seed(session)
        job = make_job(book_id=1, chapter_id=1)
        report = make_report()
        session.add_all([job, report])
        await session.commit()
        job_id, report_id = job.id, report.id

    async with session_maker() as session:
        app = _app(session)
        check_permission_mock.side_effect = HTTPException(
            status_code=403, detail="cross-space"
        )
        for method, url, payload in (
            ("GET", "/api/v1/books/1/jobs", None),
            ("POST", f"/api/v1/books/1/jobs/{job_id}/cancel", None),
            ("GET", "/api/v1/books/1/consistency-reports", None),
            (
                "PATCH",
                f"/api/v1/books/1/consistency-reports/{report_id}/issues/issue-1",
                {"resolved": True},
            ),
        ):
            response = await _request(app, method, url, json=payload)
            assert response.status_code == 403, f"{method} {url}"

        check_permission_mock.side_effect = None
        dispatcher = RecordingDispatcher(fail=True)
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
        created = await _request(
            app,
            "POST",
            "/api/v1/books/1/jobs",
            json={"job_type": "consistency_check", "chapter_id": 1},
        )
        # A failed enqueue degrades to 503 instead of a 500.
        assert created.status_code == 503
