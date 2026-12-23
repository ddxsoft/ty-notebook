"""Unit tests for M2 writing tools, writing-mode middleware and read-only skills."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import SystemMessage
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents.new_chat.backends import SKILLS_DIR, ReadOnlySkillsBackend
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import TaiyiDynamicPromptMiddleware
from app.agents.new_chat.tools.registry import build_tools
from app.agents.new_chat.tools.writing import (
    WRITING_TOOL_NAMES,
    create_get_book_overview_tool,
    create_list_chapter_sources_tool,
    create_propose_book_update_tool,
    create_read_book_chapter_tool,
    create_search_book_entities_tool,
)
from app.agents.new_chat.tools.zenkb import ZENKB_TOOL_NAMES
from app.db import (
    Book,
    BookChapter,
    BookChapterSource,
    BookEntity,
    BookProposal,
)

SPACE_ID = 5
OTHER_SPACE_ID = 99
USER_ID = UUID("11111111-1111-1111-1111-111111111111")

_SCHEMA_DDL = (
    """
    CREATE TABLE books (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        created_by_id CHAR(32),
        title VARCHAR(500) NOT NULL,
        subtitle VARCHAR(500),
        author VARCHAR(300),
        book_type VARCHAR(32) NOT NULL,
        language VARCHAR(16) NOT NULL,
        status VARCHAR(32) NOT NULL,
        description TEXT,
        target_audience VARCHAR(500),
        target_word_count INTEGER NOT NULL,
        style_guide JSON NOT NULL,
        source_scope JSON NOT NULL,
        cover_config JSON NOT NULL,
        linked_reader_item_id INTEGER,
        total_chapters INTEGER NOT NULL,
        total_word_count INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_chapters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        parent_id INTEGER,
        chapter_key VARCHAR(128) NOT NULL,
        node_kind VARCHAR(16) NOT NULL,
        order_index INTEGER NOT NULL,
        level INTEGER NOT NULL,
        title VARCHAR(500) NOT NULL,
        status VARCHAR(32) NOT NULL,
        outline_brief TEXT,
        beat_sheet JSON NOT NULL,
        content_md TEXT NOT NULL,
        summary TEXT,
        summary_is_manual BOOLEAN NOT NULL,
        citations_json JSON NOT NULL,
        word_count INTEGER NOT NULL,
        target_word_count INTEGER,
        content_hash VARCHAR(64) NOT NULL,
        version INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_entities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        entity_type VARCHAR(32) NOT NULL,
        name VARCHAR(300) NOT NULL,
        aliases JSON NOT NULL,
        summary TEXT NOT NULL,
        attributes JSON NOT NULL,
        chapter_ids JSON NOT NULL,
        is_always_inject BOOLEAN NOT NULL,
        sort_order INTEGER NOT NULL,
        source_refs JSON NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE (book_id, entity_type, name)
    )
    """,
    """
    CREATE TABLE book_chapter_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        source_type VARCHAR(32) NOT NULL,
        source_ref_id VARCHAR(255),
        citation_key VARCHAR(64),
        title VARCHAR(500) NOT NULL,
        excerpt TEXT NOT NULL,
        locator JSON,
        usage_role VARCHAR(32) NOT NULL,
        author_note TEXT
    )
    """,
    """
    CREATE TABLE book_proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        proposal_type VARCHAR(32) NOT NULL,
        target_id INTEGER,
        title VARCHAR(300) NOT NULL,
        rationale TEXT NOT NULL,
        payload JSON NOT NULL,
        status VARCHAR(32) NOT NULL,
        source_job_id INTEGER,
        reviewed_by_id CHAR(32),
        reviewed_at DATETIME
    )
    """,
    """
    CREATE TABLE reader_glossary_terms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        reader_item_id INTEGER,
        source_term VARCHAR(500) NOT NULL,
        target_term VARCHAR(500) NOT NULL,
        notes TEXT
    )
    """,
)


@pytest.fixture
async def session_maker():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in _SCHEMA_DDL:
            await conn.execute(text(ddl))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    await engine.dispose()


def _book(book_id: int = 1, **overrides) -> Book:
    now = datetime.now(UTC)
    values = {
        "id": book_id,
        "search_space_id": SPACE_ID,
        "created_by_id": USER_ID,
        "title": "证据驱动的写作",
        "subtitle": "从材料到论证",
        "author": "太一",
        "book_type": "nonfiction",
        "language": "zh-CN",
        "status": "drafting",
        "description": None,
        "target_audience": "研究生",
        "target_word_count": 60000,
        "style_guide": {"tone": "克制", "forbidden_phrases": ["总而言之"]},
        "source_scope": {},
        "cover_config": {},
        "linked_reader_item_id": None,
        "total_chapters": 1,
        "total_word_count": 120,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return Book(**values)


def _chapter(chapter_id: int = 2, **overrides) -> BookChapter:
    now = datetime.now(UTC)
    values = {
        "id": chapter_id,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": "ch-01",
        "node_kind": "chapter",
        "order_index": 0,
        "level": 1,
        "title": "第一章 研究背景",
        "status": "drafting",
        "outline_brief": "交代研究背景与问题边界",
        "beat_sheet": [{"title": "问题提出", "detail": "从数据缺口切入"}],
        "content_md": "开篇正文内容。",
        "summary": "本章交代背景。",
        "summary_is_manual": False,
        "citations_json": {},
        "word_count": 8,
        "target_word_count": 2000,
        "content_hash": "hash",
        "version": 3,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookChapter(**values)


def _entity(**overrides) -> BookEntity:
    now = datetime.now(UTC)
    values = {
        "book_id": 1,
        "entity_type": "argument",
        "name": "结构决定性质",
        "aliases": ["结构命题"],
        "summary": "全书核心论点",
        "attributes": {"claim": "结构决定性质"},
        "chapter_ids": [],
        "is_always_inject": True,
        "sort_order": 0,
        "source_refs": [],
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookEntity(**values)


def _source(**overrides) -> BookChapterSource:
    now = datetime.now(UTC)
    values = {
        "book_id": 1,
        "chapter_id": 2,
        "source_type": "reader_block",
        "source_ref_id": "blk-1",
        "citation_key": "zk-12",
        "title": "弹性力学导论 3.2",
        "excerpt": "原文与译文摘录",
        "locator": {"page_start": 12},
        "usage_role": "evidence",
        "author_note": "用于论据",
        "created_at": now,
    }
    values.update(overrides)
    return BookChapterSource(**values)


async def _seed(maker, *, include_other_space_book: bool = True):
    async with maker() as session:
        session.add(_book())
        session.add(_chapter())
        session.add(_entity())
        session.add(
            _entity(
                entity_type="glossary",
                name="Elasticity",
                aliases=["弹性"],
                attributes={"target_term": "弹性理论"},
                is_always_inject=False,
            )
        )
        session.add(_source())
        if include_other_space_book:
            session.add(
                _book(book_id=7, search_space_id=OTHER_SPACE_ID, title="他人书稿")
            )
            session.add(
                _chapter(
                    chapter_id=70, book_id=7, title="他人章节", content_md="机密正文"
                )
            )
        await session.commit()


def _ctx(maker, **overrides) -> TaiyiContext:
    values = {
        "search_space_id": SPACE_ID,
        "user_id": str(USER_ID),
        "thread_id": "thread-1",
        "session_maker": maker,
        "book_id": 1,
        "chapter_id": 2,
        "writing_mode": True,
        "writing_context_prompt": "<book_context>精简上下文</book_context>",
    }
    values.update(overrides)
    return TaiyiContext(**values)


def _request(tools, ctx, *, prompt: str = "BASE_PROMPT") -> ModelRequest:
    return ModelRequest(
        model=SimpleNamespace(),
        messages=[],
        system_message=SystemMessage(content=prompt),
        tools=[*tools, SimpleNamespace(name="task")],
        runtime=SimpleNamespace(context=ctx),
    )


async def _apply(mw: TaiyiDynamicPromptMiddleware, request: ModelRequest):
    seen: dict[str, ModelRequest] = {}

    async def handler(r):
        seen["request"] = r
        return "ok"

    await mw.awrap_model_call(request, handler)
    return seen["request"]


@pytest.mark.asyncio
async def test_middleware_hides_writing_tools_in_normal_chat_mode():
    mw = TaiyiDynamicPromptMiddleware()
    tools = build_tools()
    ctx = _ctx(
        None,
        book_id=None,
        chapter_id=None,
        writing_mode=False,
        writing_context_prompt="",
    )

    updated = await _apply(mw, _request(tools, ctx))
    names = {getattr(t, "name", "") for t in updated.tools}

    assert WRITING_TOOL_NAMES.isdisjoint(names)
    assert "search_knowledge_base" in names
    assert "search_zenkb" not in names
    assert "task" not in names
    prompt = updated.system_prompt or ""
    assert "<writing_workspace_context>" not in prompt


@pytest.mark.asyncio
async def test_middleware_exposes_writing_tools_and_keeps_task_when_non_zenkb_subagent_exists():
    mw = TaiyiDynamicPromptMiddleware(has_non_zenkb_subagents=True)
    tools = build_tools()
    ctx = _ctx(None, zenkb_enabled_for_space=False)
    ctx.writing_mode = True

    updated = await _apply(mw, _request(tools, ctx))
    names = {getattr(t, "name", "") for t in updated.tools}

    assert WRITING_TOOL_NAMES.issubset(names)
    assert ZENKB_TOOL_NAMES.isdisjoint(names)
    assert "task" in names
    prompt = updated.system_prompt or ""
    assert "<writing_workspace_context>" in prompt
    assert "propose_book_update" in prompt
    assert "<book_context>精简上下文</book_context>" in prompt
    assert "BASE_PROMPT" in prompt

    # Without any non-ZenKB subagent the v0.2.0 behaviour stays: hide "task".
    legacy = TaiyiDynamicPromptMiddleware()
    legacy_updated = await _apply(legacy, _request(tools, ctx))
    legacy_names = {getattr(t, "name", "") for t in legacy_updated.tools}
    assert "task" not in legacy_names
    assert WRITING_TOOL_NAMES.issubset(legacy_names)


@pytest.mark.asyncio
async def test_writing_tools_are_strictly_scoped_to_context_book_and_space(
    session_maker,
):
    await _seed(session_maker)
    ctx = _ctx(session_maker)
    runtime = SimpleNamespace(context=ctx, stream_writer=lambda payload: None)

    overview = await create_get_book_overview_tool().coroutine(runtime=runtime)
    assert "证据驱动的写作" in overview
    assert "他人书稿" not in overview

    chapter = await create_read_book_chapter_tool().coroutine(
        offset=0, limit=200, runtime=runtime
    )
    assert "第一章 研究背景" in chapter
    assert "开篇正文内容" in chapter
    assert "他人章节" not in chapter

    # Verify canonical style_guide keys (pov/sample_prose/custom_instructions) and
    # BeatItem keys (heading/goal/done) are faithfully surfaced to the agent.
    async with session_maker() as db:
        book = await db.get(Book, ctx.book_id)
        book.style_guide = {
            "pov": "第三人称客观",
            "tone": "克制",
            "sample_prose": "先给判断,再给反例。",
            "custom_instructions": "每节不超过 1200 字。",
        }
        ch = await db.get(BookChapter, ctx.chapter_id)
        ch.beat_sheet = [
            {"heading": "引出矛盾", "goal": "界定核心问题", "done": True},
            {"heading": "数据反例", "goal": "", "target_words": 800, "done": False},
        ]
        await db.commit()

    overview_with_style = await create_get_book_overview_tool().coroutine(
        runtime=runtime
    )
    assert "第三人称客观" in overview_with_style
    assert "先给判断,再给反例。" in overview_with_style
    assert "每节不超过 1200 字。" in overview_with_style

    chapter_with_beats = await create_read_book_chapter_tool().coroutine(
        offset=0, limit=200, runtime=runtime
    )
    assert "[已完成] 引出矛盾: 界定核心问题" in chapter_with_beats
    assert "[待写] 数据反例 (800字)" in chapter_with_beats

    entities = await create_search_book_entities_tool().coroutine(runtime=runtime)
    assert "结构决定性质" in entities
    assert "Elasticity" in entities
    assert "弹性理论" in entities

    sources = await create_list_chapter_sources_tool().coroutine(runtime=runtime)
    assert "弹性力学导论 3.2" in sources
    assert "zk-12" in sources

    # Cross-space context must refuse instead of leaking another space's book.
    leaked = _ctx(session_maker, search_space_id=OTHER_SPACE_ID)
    leaked_runtime = SimpleNamespace(context=leaked, stream_writer=lambda payload: None)
    refused = await create_get_book_overview_tool().coroutine(runtime=leaked_runtime)
    assert "证据驱动的写作" not in refused
    assert "不可用" in refused or "无权" in refused

    # No book bound to the context: safe message, no exception.
    unbound = _ctx(session_maker, book_id=None, chapter_id=None, writing_mode=False)
    unbound_runtime = SimpleNamespace(context=unbound, stream_writer=lambda _: None)
    message = await create_read_book_chapter_tool().coroutine(runtime=unbound_runtime)
    assert isinstance(message, str) and message
    assert "不可用" in message or "未绑定" in message


@pytest.mark.asyncio
async def test_propose_book_update_writes_only_to_proposals_queue(session_maker):
    await _seed(session_maker)
    ctx = _ctx(session_maker)
    events: list[dict] = []
    runtime = SimpleNamespace(context=ctx, stream_writer=events.append)

    emitted: list[tuple] = []

    with patch(
        "app.agents.new_chat.tools.writing.emit_custom_event",
        side_effect=lambda rt, payload: emitted.append((rt, payload)) or True,
    ):
        tool = create_propose_book_update_tool()
        created = await tool.coroutine(
            proposal_type="entity_create",
            title="补录术语:弹性模量",
            rationale="第 1 章第 2 段出现新术语",
            payload={"name": "Young Modulus", "entity_type": "glossary"},
            chapter_id=2,
            runtime=runtime,
        )
        updated = await tool.coroutine(
            proposal_type="entity_update",
            title="补录人物状态",
            rationale="主角状态变化",
            payload={"attributes": {"motivation": "转向怀疑"}},
            chapter_id=2,
            target_id=1,
            runtime=runtime,
        )
        summary = await tool.coroutine(
            proposal_type="summary_update",
            title="更新第 1 章摘要",
            rationale="正文已改写",
            payload={"summary": "新的章节摘要"},
            chapter_id=2,
            runtime=runtime,
        )
        patch_proposal = await tool.coroutine(
            proposal_type="chapter_patch",
            title="润色开篇段",
            rationale="去 AI 味",
            payload={"patch": "-旧句\n+新句"},
            chapter_id=2,
            runtime=runtime,
        )

    assert all(
        "已提交" in message or "proposal" in message.lower()
        for message in (
            created,
            updated,
            summary,
            patch_proposal,
        )
    )

    async with session_maker() as session:
        proposals = (
            (await session.execute(select(BookProposal).order_by(BookProposal.id)))
            .scalars()
            .all()
        )
        assert [p.proposal_type for p in proposals] == [
            "entity_create",
            "entity_update",
            "summary_update",
            "chapter_patch",
        ]
        assert all(p.status == "pending" for p in proposals)
        assert all(p.book_id == 1 for p in proposals)
        assert proposals[0].chapter_id == 2

        chapters = (await session.execute(select(BookChapter))).scalars().all()
        assert [c.content_md for c in chapters if c.book_id == 1] == ["开篇正文内容。"]

        entities = (await session.execute(select(BookEntity))).scalars().all()
        book_entities = [e for e in entities if e.book_id == 1]
        assert {e.name for e in book_entities} == {"结构决定性质", "Elasticity"}
        assert next(
            e for e in book_entities if e.name == "结构决定性质"
        ).attributes == {"claim": "结构决定性质"}

    assert len(emitted) == 4
    for _runtime, payload in emitted:
        assert payload["type"] == "book_proposal_created"
        assert payload["title"]
        assert isinstance(payload["proposal_id"], int)


@pytest.mark.asyncio
async def test_propose_book_update_rejects_invalid_targets_and_types(session_maker):
    await _seed(session_maker, include_other_space_book=False)
    ctx = _ctx(session_maker)
    runtime = SimpleNamespace(context=ctx, stream_writer=lambda payload: None)
    tool = create_propose_book_update_tool()

    bad_type = await tool.coroutine(
        proposal_type="drop_table",
        title="非法类型",
        rationale="",
        payload={},
        runtime=runtime,
    )
    assert "不支持" in bad_type or "非法" in bad_type

    foreign_chapter = await tool.coroutine(
        proposal_type="chapter_patch",
        title="越界章节",
        rationale="",
        payload={"patch": "x"},
        chapter_id=9999,
        runtime=runtime,
    )
    assert "章节" in foreign_chapter

    unknown_entity = await tool.coroutine(
        proposal_type="entity_update",
        title="越界实体",
        rationale="",
        payload={},
        target_id=4242,
        runtime=runtime,
    )
    assert "实体" in unknown_entity

    async with session_maker() as session:
        assert (await session.execute(select(BookProposal))).scalars().all() == []


def test_four_writing_skills_are_mounted_readonly_under_skills():
    backend = ReadOnlySkillsBackend(SKILLS_DIR)
    expected = (
        "book-outline-architect",
        "book-chapter-drafter",
        "book-continuity-editor",
        "book-bible-sync",
    )
    for name in expected:
        listed = backend.ls(f"/{name}/")
        assert listed.error is None
        assert listed.entries
        read = backend.read(f"/{name}/SKILL.md")
        assert read.error is None
        content = read.file_data["content"]
        assert f"name: {name}" in content
        assert "description:" in content
        assert content.startswith("---")

    target = "/book-chapter-drafter/SKILL.md"
    assert backend.write(target, "hacked").error is not None
    assert backend.edit(target, "name:", "hacked:").error is not None
    assert backend.delete(target).error is not None


def test_writing_tool_names_registered_and_existing_tools_untouched():
    names = {tool.name for tool in build_tools()}
    assert WRITING_TOOL_NAMES.issubset(names)
    # v0.2.0 tool surface must remain intact.
    for legacy in (
        "search_knowledge_base",
        "generate_podcast",
        "link_preview",
        "display_image",
        "scrape_webpage",
        "search_zenkb",
        "expand_zenkb_chunk",
        "read_zenkb_document",
    ):
        assert legacy in names
