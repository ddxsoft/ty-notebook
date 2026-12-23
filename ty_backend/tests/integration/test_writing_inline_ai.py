"""Integration tests for M2 inline AI (SSE), outline suggest and book-aware chat."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agents.new_chat.context import TaiyiContext
from app.config import config
from app.db import (
    Book,
    BookChapter,
    Permission,
    get_async_session,
)
from app.users import current_active_user

SPACE_ID = 5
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
    async with maker() as session:
        session.add(
            Book(
                id=1,
                search_space_id=SPACE_ID,
                created_by_id=USER_ID,
                title="写作上下文测试",
                subtitle=None,
                author="太一",
                book_type="nonfiction",
                language="zh-CN",
                status="drafting",
                description=None,
                target_audience="研究者",
                target_word_count=60000,
                style_guide={"tone": "克制", "forbidden_phrases": ["总而言之"]},
                source_scope={},
                cover_config={},
                linked_reader_item_id=None,
                total_chapters=1,
                total_word_count=20,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        session.add(
            Book(
                id=2,
                search_space_id=99,
                created_by_id=USER_ID,
                title="别家的书",
                subtitle=None,
                author=None,
                book_type="nonfiction",
                language="zh-CN",
                status="planning",
                description=None,
                target_audience=None,
                target_word_count=10000,
                style_guide={},
                source_scope={},
                cover_config={},
                linked_reader_item_id=None,
                total_chapters=0,
                total_word_count=0,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        session.add(
            BookChapter(
                id=2,
                book_id=1,
                parent_id=None,
                chapter_key="ch-01",
                node_kind="chapter",
                order_index=0,
                level=1,
                title="第一章 引言",
                status="drafting",
                outline_brief="交代问题背景",
                beat_sheet=[],
                content_md="总而言之,这是一个双刃剑。",
                summary=None,
                summary_is_manual=False,
                citations_json={},
                word_count=13,
                target_word_count=2000,
                content_hash="h",
                version=4,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        await session.commit()
    yield maker
    await engine.dispose()


def _app(
    session,
    permissions=(Permission.DOCUMENTS_UPDATE, Permission.DOCUMENTS_READ),
):
    from app.routes.writing_ai_routes import writing_ai_router
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_ai_router, prefix="/api/v1")
    app.include_router(writing_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)

    async def fake_check_permission(sess, user, space_id, permission, message):
        if permission not in {p.value for p in permissions}:
            raise HTTPException(status_code=403, detail=message)

    patchers = [
        patch("app.routes.writing_ai_routes.check_permission", fake_check_permission),
        patch("app.routes.writing_routes.check_permission", fake_check_permission),
    ]
    for patcher in patchers:
        patcher.start()
    app.state.permission_patch = _MultiPatch(patchers)
    return app


class _MultiPatch:
    """Stop several active patchers with a single context-manager body."""

    def __init__(self, patchers) -> None:
        self._patchers = patchers

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        for patcher in self._patchers:
            patcher.stop()
        return False


async def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class _FakeStreamLLM:
    """Minimal chat model double that streams the configured chunks."""

    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks
        self.closed = False
        self.seen_messages = None

    async def astream(self, messages):
        self.seen_messages = messages
        try:
            for chunk in self._chunks:
                await asyncio.sleep(0)
                yield SimpleNamespace(content=chunk)
        finally:
            self.closed = True


def _sse_events(body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    name = None
    for line in body.splitlines():
        if line.startswith("event: "):
            name = line[len("event: ") :].strip()
        elif line.startswith("data: "):
            events.append((name or "message", json.loads(line[len("data: ") :])))
    return events


@pytest.mark.asyncio
async def test_writing_ai_disabled_returns_503_while_crud_stays_200(session_maker):
    async with session_maker() as session:
        app = _app(session)
        patch_cm = app.state.permission_patch
        with (
            patch.object(config, "WRITING_ENABLED", True),
            patch.object(config, "WRITING_AI_ENABLED", False),
            patch_cm,
        ):
            async with await _client(app) as client:
                inline = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={"selected_text": "原文", "action": "de_ai"},
                )
                outline = await client.post(
                    "/api/v1/books/1/ai/outline-suggest",
                    json={"topic": "证据写作"},
                )
                entities = await client.get("/api/v1/books/1/entities")
    assert inline.status_code == 503
    assert outline.status_code == 503
    assert entities.status_code == 200


@pytest.mark.asyncio
async def test_inline_edit_streams_sse_deltas_and_validates_actions(session_maker):
    class _Session:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    from app.services.writing import inline_ai_service

    async with session_maker() as session:
        app = _app(session)
        patch_cm = app.state.permission_patch
        llm = _FakeStreamLLM(["更克制", "的表达。"])
        with (
            patch.object(config, "WRITING_ENABLED", True),
            patch.object(config, "WRITING_AI_ENABLED", True),
            patch_cm,
            patch.object(inline_ai_service, "get_writing_llm", return_value=llm),
        ):
            async with await _client(app) as client:
                ok = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={
                        "selected_text": "总而言之,这是一个双刃剑。",
                        "action": "de_ai",
                    },
                )
                academic = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={
                        "selected_text": "这段话需要更严谨。",
                        "action": "rewrite_academic",
                    },
                )
                invalid = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={"selected_text": "x", "action": "explode"},
                )
                missing_instruction = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={"selected_text": "x", "action": "custom"},
                )
        assert ok.status_code == 200
        assert ok.headers["content-type"].startswith("text/event-stream")
        events = _sse_events(ok.text)
        names = [name for name, _ in events]
        assert names[0] == "start"
        assert names[-1] == "done"
        assert names.count("delta") == 2
        assert "".join(
            payload["text"] for name, payload in events if name == "delta"
        ) == ("更克制的表达。")
        done = events[-1][1]
        assert done["replacement_text"] == "更克制的表达。"
        assert done["diff"]["added_lines"] == 1
        assert done["diff"]["removed_lines"] == 1

        assert academic.status_code == 200
        assert next(n for n, _ in _sse_events(academic.text)) == "start"
        assert invalid.status_code in (400, 422)
        assert missing_instruction.status_code in (400, 422)


@pytest.mark.asyncio
async def test_inline_edit_add_evidence_retrieves_kb_and_emits_citation_map(
    session_maker,
):
    from app.services.writing import inline_ai_service

    llm = _FakeStreamLLM(["补充论据[citation:11]。"])
    retrieved: list[str] = []

    async def fake_search(query, search_space_id, db_session, **kwargs):
        retrieved.append(query)
        return (
            "<documents><document><id>11</id><title>证据来源</title>"
            "<content>实验数据支持该论断。</content></document></documents>"
        )

    async with session_maker() as session:
        app = _app(session)
        patch_cm = app.state.permission_patch
        with (
            patch.object(config, "WRITING_ENABLED", True),
            patch.object(config, "WRITING_AI_ENABLED", True),
            patch_cm,
            patch.object(inline_ai_service, "get_writing_llm", return_value=llm),
            patch.object(inline_ai_service, "search_knowledge_base_async", fake_search),
        ):
            async with await _client(app) as client:
                response = await client.post(
                    "/api/v1/books/1/chapters/2/ai/inline-edit",
                    json={
                        "selected_text": "这个结论需要证据支撑。",
                        "action": "add_evidence",
                    },
                )
        assert response.status_code == 200
        events = _sse_events(response.text)
        names = [name for name, _ in events]
        assert "citation_map" in names
        citation_map = next(
            payload for name, payload in events if name == "citation_map"
        )
        assert citation_map["citations"]
        assert retrieved, "add_evidence must query the local knowledge base"


@pytest.mark.asyncio
async def test_inline_edit_propagates_client_disconnect_cancellation(session_maker):
    from app.services.writing import inline_ai_service

    llm = _FakeStreamLLM(["a", "b", "c"])
    async with session_maker() as session:
        book = await session.get(Book, 1)
        chapter = await session.get(BookChapter, 2)
        with patch.object(inline_ai_service, "get_writing_llm", return_value=llm):
            stream = inline_ai_service.stream_inline_edit(
                session,
                book=book,
                chapter=chapter,
                selected_text="总而言之",
                action="de_ai",
                custom_instruction=None,
            )
            first = await stream.__anext__()
            assert first[0] == "start"
            second = await stream.__anext__()
            assert second[0] == "delta"
            assert llm.closed is False
            await stream.aclose()

    assert llm.closed is True


@pytest.mark.asyncio
async def test_outline_suggest_streams_two_structured_directions(session_maker):
    from app.services.writing import inline_ai_service

    llm = _FakeStreamLLM(
        ["方案 A 问题驱动:从痛点切入。\n", "方案 B 体系递进:从概念依赖切入。"]
    )
    async with session_maker() as session:
        app = _app(session)
        patch_cm = app.state.permission_patch
        with (
            patch.object(config, "WRITING_ENABLED", True),
            patch.object(config, "WRITING_AI_ENABLED", True),
            patch_cm,
            patch.object(inline_ai_service, "get_writing_llm", return_value=llm),
        ):
            async with await _client(app) as client:
                response = await client.post(
                    "/api/v1/books/1/ai/outline-suggest",
                    json={"topic": "如何写好一本证据驱动的书"},
                )
        assert response.status_code == 200
        events = _sse_events(response.text)
        names = [name for name, _ in events]
        assert names[0] == "start"
        assert names[-1] == "done"
        text = "".join(payload["text"] for name, payload in events if name == "delta")
        assert "方案 A" in text and "方案 B" in text
        assert events[-1][1]["outline_text"].startswith("方案 A")


def test_new_chat_request_accepts_optional_book_binding():
    from app.schemas.new_chat import NewChatRequest

    payload = NewChatRequest(
        chat_id=1,
        user_query="继续写第二节",
        search_space_id=5,
        book_id=3,
        chapter_id=9,
    )
    assert payload.book_id == 3
    assert payload.chapter_id == 9
    default = NewChatRequest(chat_id=1, user_query="q", search_space_id=5)
    assert default.book_id is None and default.chapter_id is None


@pytest.mark.asyncio
async def test_new_chat_with_book_id_activates_writing_mode_and_blocks_cross_space(
    session_maker,
):
    from app.tasks.chat import stream_new_chat as stream_module

    captured: dict[str, TaiyiContext] = {}

    class _StopError(Exception):
        pass

    def fake_agent(*args, **kwargs):
        class _Agent:
            async def astream(self, input_state, config=None, context=None, **kw):
                captured["context"] = context
                raise _StopError
                yield  # pragma: no cover

        return _Agent()

    async def fake_assemble(session, *, book, chapter=None, max_tokens=None, **kw):
        return SimpleNamespace(
            prompt_text="<book_context>写作上下文</book_context>",
            estimated_tokens=12,
            budget_tokens=1200,
        )

    with (
        patch.object(config, "WRITING_ENABLED", True),
        patch.object(config, "WRITING_AI_ENABLED", True),
        patch.object(config, "ZENKB_ENABLED", False),
        patch.object(stream_module, "get_agent_llm", return_value=SimpleNamespace()),
        patch.object(
            stream_module, "get_or_create_taiyi_deep_agent", side_effect=fake_agent
        ),
        patch.object(stream_module, "get_checkpointer", return_value=SimpleNamespace()),
        patch.object(stream_module, "get_memory_store", return_value=None),
        patch.object(stream_module, "get_research_llm", return_value=None),
        patch.object(stream_module, "async_session_maker", session_maker),
        patch.object(stream_module, "assemble_book_context", fake_assemble),
    ):
        chunks = []
        try:
            async for chunk in stream_module.stream_new_chat(
                user_query="继续写",
                search_space_id=SPACE_ID,
                chat_id=1,
                book_id=1,
                chapter_id=2,
            ):
                chunks.append(chunk)
        except Exception:
            pass

    context = captured.get("context")
    assert context is not None
    assert context.writing_mode is True
    assert context.book_id == 1
    assert context.chapter_id == 2
    assert "写作上下文" in context.writing_context_prompt

    # Cross-space book binding must be refused before any agent work starts.
    async with session_maker() as session:
        with patch.object(
            stream_module, "async_session_maker", lambda: _SessionContext(session)
        ):
            replies = []
            async for chunk in stream_module.stream_new_chat(
                user_query="越权",
                search_space_id=SPACE_ID,
                chat_id=1,
                book_id=2,
            ):
                replies.append(chunk)
            joined = "".join(replies)
            assert "403" in joined or "不属于" in joined or "无权" in joined


class _SessionContext:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_inline_edit_add_evidence_keeps_local_citation_keys_consistent(
    session_maker,
):
    from app.services.writing import inline_ai_service

    class _FakeLLM:
        async def astream(self, messages):
            yield SimpleNamespace(content="据实验表明性能提升 15%[citation:42]。")

    fake_xml = (
        "<document><id>42</id><title>实验报告</title>"
        "<content>测试环境下吞吐提升 15%。</content></document>"
    )

    async with session_maker() as session:
        book = await session.get(Book, 1)
        chapter = await session.get(BookChapter, 1)
        with (
            patch.object(config, "ZENKB_ENABLED", False),
            patch.object(inline_ai_service, "get_writing_llm", return_value=_FakeLLM()),
            patch.object(
                inline_ai_service,
                "search_knowledge_base_async",
                return_value=fake_xml,
            ),
        ):
            events = [
                event
                async for event in inline_ai_service.stream_inline_edit(
                    session,
                    book=book,
                    chapter=chapter,
                    selected_text="性能有所提升。",
                    action="add_evidence",
                )
            ]

    cmap = dict(events).get("citation_map") or {}
    done = dict(events).get("done") or {}
    assert "42" in (cmap.get("citations") or {})
    assert "42" in (done.get("citations") or {})
    assert "zk-1" not in (done.get("citations") or {})
