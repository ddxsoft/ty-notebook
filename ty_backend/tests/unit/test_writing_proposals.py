"""Unit tests for the M3 HITL proposal queue (service + REST surface)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import config
from app.db import (
    BookChapter,
    BookChapterSnapshot,
    BookEntity,
    get_async_session,
)
from app.services.writing.proposal_service import (
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStateError,
    apply_proposal,
    list_proposals,
    reject_proposal,
)
from app.users import current_active_user
from tests.writing_m3_support import (
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_entity,
    make_proposal,
)

REVIEWER_ID = UUID("22222222-2222-2222-2222-222222222222")


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


@pytest.fixture(autouse=True)
def check_permission_mock():
    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()) as check:
        yield check


@pytest.fixture(autouse=True)
def _writing_enabled(monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)


def _app(session):
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


async def _seed_book(session):
    session.add(make_book())
    session.add(make_chapter(1))
    session.add(make_chapter(2))
    await session.commit()


async def test_apply_entity_create_and_entity_update_proposals(session_maker):
    async with session_maker() as session:
        await _seed_book(session)
        created = make_proposal(
            proposal_type="entity_create",
            title="补录术语",
            payload={
                "entity_type": "glossary",
                "name": "Elasticity",
                "aliases": ["弹性"],
                "attributes": {"target_term": "弹性模量"},
            },
            chapter_id=1,
        )
        session.add(created)
        await session.commit()

        result = await apply_proposal(
            session,
            make_book(),
            created.id,
            user_id=REVIEWER_ID,
            payload_override={"summary": "人工微调后的摘要"},
        )
        entity = result["entity"]
        assert entity.name == "Elasticity"
        assert entity.summary == "人工微调后的摘要"
        assert entity.attributes["target_term"] == "弹性模量"
        assert created.status == "approved"
        assert created.reviewed_by_id == REVIEWER_ID
        assert created.reviewed_at is not None

        existing = make_entity(
            entity_type="concept",
            name="收敛阶",
            aliases=["阶数"],
            attributes={"claim": "误差随网格加密收敛"},
        )
        session.add(existing)
        await session.commit()

        updated = make_proposal(
            proposal_type="entity_update",
            title="补全概念属性",
            target_id=existing.id,
            payload={
                "attributes": {"evidence_status": "已有多组实验"},
                "summary": "新的收敛阶说明",
            },
        )
        session.add(updated)
        await session.commit()

        result = await apply_proposal(
            session, make_book(), updated.id, user_id=REVIEWER_ID
        )
        refreshed = await session.get(BookEntity, existing.id)
        assert refreshed is not None
        # Partial merge keeps old attributes instead of wiping them.
        assert refreshed.attributes["claim"] == "误差随网格加密收敛"
        assert refreshed.attributes["evidence_status"] == "已有多组实验"
        assert refreshed.summary == "新的收敛阶说明"
        assert result["entity"].id == existing.id

        duplicate = make_proposal(
            proposal_type="entity_create",
            title="重复实体",
            payload={"entity_type": "glossary", "name": "Elasticity"},
        )
        session.add(duplicate)
        await session.commit()

        with pytest.raises(ProposalConflictError):
            await apply_proposal(
                session, make_book(), duplicate.id, user_id=REVIEWER_ID
            )
        await session.refresh(duplicate)
        assert duplicate.status == "pending"


async def test_apply_summary_update_proposal_updates_chapter_summary(session_maker):
    async with session_maker() as session:
        await _seed_book(session)
        chapter = await session.get(BookChapter, 1)
        before_content = chapter.content_md
        before_version = chapter.version
        proposal = make_proposal(
            proposal_type="summary_update",
            title="更新摘要",
            payload={"summary": "四段式新摘要 - 背景、问题、方法、结论。"},
        )
        session.add(proposal)
        await session.commit()

        result = await apply_proposal(
            session,
            make_book(),
            proposal.id,
            user_id=REVIEWER_ID,
            summary_is_manual=True,
        )
        refreshed = await session.get(BookChapter, 1)
        assert refreshed.summary == "四段式新摘要 - 背景、问题、方法、结论。"
        assert refreshed.summary_is_manual is True
        assert refreshed.content_md == before_content
        assert refreshed.version == before_version
        assert result["chapter"].id == 1
        assert proposal.status == "approved"


async def test_apply_chapter_patch_creates_ai_pre_apply_snapshot_and_checks_version(
    session_maker,
):
    async with session_maker() as session:
        await _seed_book(session)
        chapter = await session.get(BookChapter, 1)
        chapter.content_md = "第一段原文。\n\n第二段需要被替换。\n\n第三段结尾。"
        chapter.version = 3
        chapter.word_count = 20
        await session.commit()

        replace = make_proposal(
            proposal_type="chapter_patch",
            title="替换第二段",
            payload={
                "mode": "replace_excerpt",
                "original_excerpt": "第二段需要被替换。",
                "replacement_text": "第二段已由 AI 改写并保留原意。",
            },
        )
        session.add(replace)
        await session.commit()

        result = await apply_proposal(
            session, make_book(), replace.id, user_id=REVIEWER_ID, expected_version=3
        )
        refreshed = await session.get(BookChapter, 1)
        assert "第二段已由 AI 改写" in refreshed.content_md
        assert "第二段需要被替换" not in refreshed.content_md
        assert refreshed.version == 4
        assert refreshed.content_hash
        assert result["chapter"].version == 4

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
        assert "第二段需要被替换" in snapshots[0].content_md
        assert snapshots[0].version == 3

        book = await session.get(type(make_book()), 1)
        other_chapter = await session.get(BookChapter, 2)
        assert book.total_word_count == refreshed.word_count + other_chapter.word_count

        missing = make_proposal(
            proposal_type="chapter_patch",
            title="片段不存在",
            payload={
                "mode": "replace_excerpt",
                "original_excerpt": "根本不存在的片段",
                "replacement_text": "x",
            },
        )
        session.add(missing)
        await session.commit()
        with pytest.raises(ProposalConflictError):
            await apply_proposal(session, book, missing.id, user_id=REVIEWER_ID)
        await session.refresh(missing)
        assert missing.status == "pending"
        await session.refresh(refreshed)
        before = refreshed.content_md

        stale = make_proposal(
            proposal_type="chapter_patch",
            title="过期版本",
            payload={"mode": "append", "replacement_text": "\n\n追加段落。"},
        )
        session.add(stale)
        await session.commit()
        with pytest.raises(ProposalConflictError):
            await apply_proposal(
                session, book, stale.id, user_id=REVIEWER_ID, expected_version=2
            )
        await session.refresh(stale)
        assert stale.status == "pending"
        await session.refresh(refreshed)
        assert refreshed.content_md == before

        append = make_proposal(
            proposal_type="chapter_patch",
            title="追加",
            payload={"mode": "append", "replacement_text": "追加的第四段。"},
        )
        session.add(append)
        await session.commit()
        await apply_proposal(session, book, append.id, user_id=REVIEWER_ID)
        refreshed = await session.get(BookChapter, 1)
        assert refreshed.content_md.endswith("追加的第四段。")

        replace_all = make_proposal(
            proposal_type="chapter_patch",
            title="整章替换",
            payload={
                "mode": "replace_all",
                "content_md": "全新整章正文。",
                "citations": {"zk-2": {"source": "zenkb", "chunk_id": "c2"}},
            },
        )
        session.add(replace_all)
        await session.commit()
        await apply_proposal(session, book, replace_all.id, user_id=REVIEWER_ID)
        refreshed = await session.get(BookChapter, 1)
        assert refreshed.content_md == "全新整章正文。"
        assert refreshed.citations_json["zk-2"]["chunk_id"] == "c2"
        assert refreshed.citations_json["zk-1"]["chunk_id"] == "c1"


async def test_apply_outline_update_proposal_updates_existing_or_creates_chapters(
    session_maker,
):
    async with session_maker() as session:
        await _seed_book(session)
        proposal = make_proposal(
            proposal_type="outline_update",
            title="补全大纲",
            payload={
                "chapters": [
                    {
                        "chapter_key": "ch-01",
                        "outline_brief": "更新后的第一章细纲",
                        "beat_sheet": [
                            {"heading": "新节拍", "goal": "验证更新", "done": False}
                        ],
                    },
                    {
                        "chapter_key": "ch-03",
                        "title": "第三章 新增",
                        "node_kind": "chapter",
                        "outline_brief": "自动追加的新章",
                    },
                ]
            },
        )
        session.add(proposal)
        await session.commit()

        result = await apply_proposal(
            session, make_book(), proposal.id, user_id=USER_ID
        )
        chapter_one = await session.get(BookChapter, 1)
        assert chapter_one.outline_brief == "更新后的第一章细纲"
        assert chapter_one.beat_sheet[0]["heading"] == "新节拍"

        created = (
            (
                await session.execute(
                    select(BookChapter).where(BookChapter.chapter_key == "ch-03")
                )
            )
            .scalars()
            .all()
        )
        assert len(created) == 1
        assert created[0].title == "第三章 新增"
        assert result["created_chapter_ids"] == [created[0].id]

        book = await session.get(type(make_book()), 1)
        assert book.total_chapters == 3


async def test_reject_proposal_marks_rejected_without_mutating_book_state(
    session_maker,
):
    async with session_maker() as session:
        await _seed_book(session)
        chapter = await session.get(BookChapter, 1)
        before_content = chapter.content_md
        proposal = make_proposal(
            proposal_type="chapter_patch",
            title="拒绝的改写",
            payload={"mode": "replace_all", "content_md": "不应落盘"},
        )
        session.add(proposal)
        await session.commit()

        result = await reject_proposal(
            session, make_book(), proposal.id, user_id=REVIEWER_ID
        )
        assert result.status == "rejected"
        assert result.reviewed_by_id == REVIEWER_ID
        assert result.reviewed_at is not None
        refreshed = await session.get(BookChapter, 1)
        assert refreshed.content_md == before_content
        assert (
            await session.execute(select(BookEntity).where(BookEntity.book_id == 1))
        ).scalars().all() == []


async def test_reapplying_or_rejecting_non_pending_proposal_returns_409(
    session_maker,
):
    async with session_maker() as session:
        await _seed_book(session)
        proposal = make_proposal(
            proposal_type="summary_update",
            payload={"summary": "摘要"},
            status="approved",
        )
        session.add(proposal)
        await session.commit()

        with pytest.raises(ProposalStateError):
            await apply_proposal(session, make_book(), proposal.id, user_id=USER_ID)
        with pytest.raises(ProposalStateError):
            await reject_proposal(session, make_book(), proposal.id, user_id=USER_ID)

        missing = make_proposal(proposal_type="summary_update", payload={})
        session.add(missing)
        await session.commit()
        await reject_proposal(session, make_book(), missing.id, user_id=USER_ID)
        with pytest.raises(ProposalStateError):
            await apply_proposal(session, make_book(), missing.id, user_id=USER_ID)


async def test_proposal_routes_enforce_book_scope_and_rbac(
    session_maker, check_permission_mock
):
    async with session_maker() as session:
        await _seed_book(session)
        session.add(
            make_proposal(
                proposal_id=11,
                proposal_type="summary_update",
                payload={"summary": "待审摘要"},
                chapter_id=1,
            )
        )
        await session.commit()
        pending, count = await list_proposals(session, 1)
        assert count == 1
        assert pending[0].id == 11

        app = _app(session)
        listed = await _request(app, "GET", "/api/v1/books/1/proposals")
        assert listed.status_code == 200, listed.text
        assert listed.json()["pending_count"] == 1
        assert listed.json()["items"][0]["proposal_type"] == "summary_update"

        applied = await _request(
            app,
            "POST",
            "/api/v1/books/1/proposals/11/apply",
            json={"payload_override": {"summary": "路由采纳摘要"}},
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["proposal"]["status"] == "approved"
        chapter = await session.get(BookChapter, 1)
        assert chapter.summary == "路由采纳摘要"

        reapplied = await _request(
            app, "POST", "/api/v1/books/1/proposals/11/apply", json={}
        )
        assert reapplied.status_code == 409

        missing = await _request(
            app, "POST", "/api/v1/books/1/proposals/999/apply", json={}
        )
        assert missing.status_code == 404

        other_book = make_book(book_id=2, title="另一本书")
        session.add(other_book)
        session.add(
            make_proposal(proposal_id=22, book_id=2, proposal_type="summary_update")
        )
        await session.commit()
        cross = await _request(
            app, "POST", "/api/v1/books/1/proposals/22/apply", json={}
        )
        assert cross.status_code == 404
        with pytest.raises(ProposalNotFoundError):
            await apply_proposal(session, make_book(), 22, user_id=USER_ID)

        check_permission_mock.side_effect = HTTPException(
            status_code=403, detail="no write"
        )
        denied = await _request(
            app, "POST", "/api/v1/books/1/proposals/999/reject", json={}
        )
        assert denied.status_code == 403


async def test_apply_chapter_patch_respects_mode_override(session_maker):
    async with session_maker() as session:
        await _seed_book(session)
        proposal = make_proposal(
            proposal_type="chapter_patch",
            payload={"mode": "append", "replacement_text": "全新整章正文"},
            chapter_id=1,
        )
        session.add(proposal)
        await session.commit()

        result = await apply_proposal(
            session,
            make_book(),
            proposal.id,
            user_id=USER_ID,
            payload_override={"mode": "replace_all"},
        )
        assert result["chapter"].content_md == "全新整章正文"
