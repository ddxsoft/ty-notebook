"""End-to-end M3 loop: ingest → draft → approve → audit → bible sync → RBAC."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import config
from app.db import (
    Book,
    BookChapter,
    BookChapterSnapshot,
    BookConsistencyReport,
    BookEntity,
    BookJob,
    BookProposal,
    get_async_session,
)
from app.services.writing.proposal_service import apply_proposal
from app.services.writing.source_service import create_source
from app.tasks.celery_tasks.writing_tasks import _execute_book_job
from app.users import current_active_user
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_entity,
    make_job,
)

CHAPTER_CONTENT = (
    "开篇正文。总而言之，弹性系数决定了结构响应。"
    "有效引用[citation:zk-1]与悬空引用[citation:999]。"
)


class _FakeChatModel:
    def __init__(self, content: str):
        self.content = content
        self.calls: list[object] = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=self.content)


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


def _app(session):
    from app.routes.writing_jobs_routes import writing_jobs_router
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_jobs_router, prefix="/api/v1")
    app.include_router(writing_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


async def test_writing_m3_end_to_end_loop(session_maker, monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)

    # 1. Seed one book, one chapter, one existing glossary entity.
    async with session_maker() as session:
        session.add(make_book())
        session.add(
            make_chapter(
                1,
                content_md=CHAPTER_CONTENT,
                beat_sheet=[
                    {"id": "b1", "heading": "开场", "goal": "引入", "done": True},
                    {"id": "b2", "heading": "证据", "goal": "给数据", "done": False},
                ],
            )
        )
        session.add(
            make_entity(
                1,
                entity_type="glossary",
                name="Elasticity",
                aliases=["弹性力学"],
            )
        )
        await session.commit()

    # 2. Bind a ZenKB chunk and a reader block as chapter sources.
    async with session_maker() as session:
        zenkb = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "zenkb_chunk",
                "source_ref_id": "chunk-1",
                "citation_key": "zk-1",
                "title": "ZenKB 证据",
                "excerpt": "弹性模量的定义。",
                "locator": {"page_start": 12},
            },
        )
        reader = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "reader_block",
                "source_ref_id": "blk-101",
                "title": "阅读器段落",
                "excerpt": "原文与译文。",
                "locator": {"page_start": 3},
            },
        )
        assert zenkb.citation_key == "zk-1"
        assert reader.book_id == 1

    # 3. Run a real draft job with a mocked LLM (assemble_book_context is real).
    async with session_maker() as session:
        draft_job = make_job(job_type="draft_chapter", chapter_id=1)
        session.add(draft_job)
        await session.commit()
        draft_job_id = draft_job.id

    with patch(
        "app.services.writing.chapter_draft_service.get_writing_llm",
        new=AsyncMock(return_value=_FakeChatModel("AI 起草的正文段落。")),
    ):
        assert await _execute_book_job(draft_job_id, session_maker=session_maker)

    async with session_maker() as session:
        job = await session.get(BookJob, draft_job_id)
        assert job.status == "completed"
        proposal_id = int(job.result_payload["proposal_id"])
        proposal = await session.get(BookProposal, proposal_id)
        assert proposal.proposal_type == "chapter_patch"
        assert proposal.status == "pending"
        assert "AI 起草的正文段落。" in proposal.payload["replacement_text"]

        # 4. Approve it and verify the mandatory ai_pre_apply snapshot.
        book = await session.get(Book, 1)
        chapter = await session.get(BookChapter, 1)
        before_version = chapter.version
        result = await apply_proposal(
            session,
            book,
            proposal_id,
            user_id=USER_ID,
            expected_version=before_version,
        )
        assert result["chapter"].version == before_version + 1
        assert "AI 起草的正文段落。" in result["chapter"].content_md
        snapshots = (
            (
                await session.execute(
                    select(BookChapterSnapshot).where(
                        BookChapterSnapshot.chapter_id == 1,
                        BookChapterSnapshot.trigger == "ai_pre_apply",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(snapshots) == 1
        assert "总而言之" in snapshots[0].content_md

    # 5. Run consistency audit: rules catch forbidden phrase + dangling citation,
    #    the mocked LLM adds one semantic error.
    async with session_maker() as session:
        audit_job = make_job(job_type="consistency_check", chapter_id=1)
        session.add(audit_job)
        await session.commit()
        audit_job_id = audit_job.id

    semantic_payload = json.dumps(
        {
            "issues": [
                {
                    "severity": "error",
                    "category": "timeline",
                    "chapter_id": 1,
                    "excerpt": "AI 起草的正文段落。",
                    "conflict_with": "第一章时间线",
                    "description": "时间线冲突",
                    "suggested_fix": "统一时间",
                }
            ]
        },
        ensure_ascii=False,
    )
    with patch(
        "app.services.writing.consistency_service.get_writing_llm",
        new=AsyncMock(return_value=_FakeChatModel(semantic_payload)),
    ):
        assert await _execute_book_job(audit_job_id, session_maker=session_maker)

    async with session_maker() as session:
        job = await session.get(BookJob, audit_job_id)
        assert job.status == "completed"
        report = await session.get(
            BookConsistencyReport, int(job.result_payload["report_id"])
        )
        categories = {issue["category"] for issue in report.issues}
        assert {"forbidden_phrase", "glossary", "citation", "timeline"}.issubset(
            categories
        )
        assert report.error_count >= 1
        assert report.warning_count >= 1
        report_id = report.id
        citation_issue = next(
            issue for issue in report.issues if issue["category"] == "citation"
        )
        issue_id = citation_issue["id"]

        # 6. Mark the dangling-citation issue resolved through the REST route.
        app = _app(session)
        with patch("app.routes.writing_jobs_routes.check_permission", new=AsyncMock()):
            response = await _request(
                app,
                "PATCH",
                f"/api/v1/books/1/consistency-reports/{report_id}/issues/{issue_id}",
                json={"resolved": True},
            )
        assert response.status_code == 200, response.text
        updated = {item["id"]: item for item in response.json()["issues"]}
        assert updated[issue_id]["resolved"] is True

    # 7. Run bible sync: one alias collision becomes entity_update, one new entity.
    async with session_maker() as session:
        sync_job = make_job(job_type="bible_sync", chapter_id=1)
        session.add(sync_job)
        await session.commit()
        sync_job_id = sync_job.id

    sync_payload = json.dumps(
        {
            "summary": "背景：问题。问题：弹性边界。方法：实验。结论：收敛阶。",
            "entities": [
                {
                    "entity_type": "concept",
                    "name": "弹性力学",
                    "aliases": ["弹性理论"],
                    "summary": "更新后的说明",
                    "chapter_id": 1,
                },
                {
                    "entity_type": "concept",
                    "name": "收敛阶",
                    "aliases": [],
                    "summary": "误差收敛速度",
                    "attributes": {"claim": "二阶收敛"},
                    "chapter_id": 1,
                },
            ],
        },
        ensure_ascii=False,
    )
    with patch(
        "app.services.writing.bible_sync_service.get_writing_llm",
        new=AsyncMock(return_value=_FakeChatModel(sync_payload)),
    ):
        assert await _execute_book_job(sync_job_id, session_maker=session_maker)

    async with session_maker() as session:
        job = await session.get(BookJob, sync_job_id)
        assert job.status == "completed"
        proposal_ids = list(job.result_payload["proposal_ids"])
        proposals = (
            (
                await session.execute(
                    select(BookProposal).where(BookProposal.id.in_(proposal_ids))
                )
            )
            .scalars()
            .all()
        )
        types = {proposal.proposal_type for proposal in proposals}
        assert {"summary_update", "entity_create", "entity_update"}.issubset(types)

        book = await session.get(Book, 1)
        # Apply each proposal through the service in its own transaction.
        for proposal in proposals:
            await apply_proposal(session, book, proposal.id, user_id=USER_ID)

        chapter = await session.get(BookChapter, 1)
        assert "结论" in (chapter.summary or "")
        entities = (await session.execute(select(BookEntity))).scalars().all()
        names = {entity.name for entity in entities}
        assert "收敛阶" in names
        assert "Elasticity" in names
        refreshed = next(entity for entity in entities if entity.name == "Elasticity")
        assert refreshed.aliases and "弹性力学" in refreshed.aliases

    # 8. WRITING_AI_ENABLED=FALSE blocks new AI jobs but not reports/proposals.
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", False)
    async with session_maker() as session:
        app = _app(session)
        with (
            patch("app.routes.writing_jobs_routes.check_permission", new=AsyncMock()),
            patch("app.routes.writing_routes.check_permission", new=AsyncMock()),
        ):
            blocked = await _request(
                app,
                "POST",
                "/api/v1/books/1/jobs",
                json={"job_type": "draft_chapter", "chapter_id": 1},
            )
            assert blocked.status_code == 503
            readable = await _request(app, "GET", "/api/v1/books/1/consistency-reports")
            assert readable.status_code == 200
            proposals_readable = await _request(app, "GET", "/api/v1/books/1/proposals")
            assert proposals_readable.status_code == 200

    # 9. Cross-space access is rejected by the jobs/report endpoints.
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
    async with session_maker() as session:
        app = _app(session)
        with (
            patch(
                "app.routes.writing_jobs_routes.check_permission",
                new=AsyncMock(
                    side_effect=HTTPException(status_code=403, detail="cross-space")
                ),
            ),
            patch(
                "app.routes.writing_routes.check_permission",
                new=AsyncMock(
                    side_effect=HTTPException(status_code=403, detail="cross-space")
                ),
            ),
        ):
            denied = await _request(app, "GET", "/api/v1/books/1/jobs")
        assert denied.status_code == 403

    assert SPACE_ID == 5
