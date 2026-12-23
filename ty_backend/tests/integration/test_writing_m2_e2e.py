"""M2 end-to-end: truth library -> merged glossary -> context -> ai_pre_apply -> AI switch.

The flow is exercised over the real ASGI stack and the real writing services
against an isolated SQLite database, so the module crossings (routes -> services
-> assembler -> snapshot) are covered rather than mocked.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import config
from app.db import (
    Book,
    BookChapter,
    BookChapterSnapshot,
    BookEntity,
    BookProposal,
    Permission,
    ReaderGlossaryTerm,
    get_async_session,
)
from app.services.writing.context_assembler import assemble_book_context
from app.services.writing.templates import get_book_template
from app.users import current_active_user

SPACE_ID = 5
USER_ID = UUID("22222222-2222-2222-2222-222222222222")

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
    CREATE TABLE book_chapter_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER NOT NULL,
        version INTEGER NOT NULL,
        trigger VARCHAR(32) NOT NULL,
        label VARCHAR(200),
        title VARCHAR(500) NOT NULL,
        outline_brief TEXT,
        content_md TEXT NOT NULL,
        word_count INTEGER NOT NULL,
        created_by_id CHAR(32)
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

SPACE_TERMS = (
    ("Elasticity", "弹性力学", None),
    ("Finite Element", "有限元", None),
)


@pytest.fixture
async def maker():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in _SCHEMA_DDL:
            await conn.execute(text(ddl))
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    async with session_maker() as session:
        now = datetime.now(UTC)
        session.add(
            Book(
                id=1,
                search_space_id=SPACE_ID,
                created_by_id=USER_ID,
                title="证据写作",
                subtitle=None,
                author="太一",
                book_type="nonfiction",
                language="zh-CN",
                status="drafting",
                description=None,
                target_audience="研究者",
                target_word_count=60000,
                style_guide={
                    "tone": "克制",
                    "forbidden_phrases": ["总而言之"],
                },
                source_scope={},
                cover_config={},
                linked_reader_item_id=None,
                total_chapters=1,
                total_word_count=12,
                created_at=now,
                updated_at=now,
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
                title="第一章 弹性与有限元",
                status="drafting",
                outline_brief="介绍 Elasticity 与 Finite Element 的基本概念",
                beat_sheet=[{"heading": "概念", "goal": "从材料刚度切入"}],
                content_md="总而言之,先看 Elasticity 与 FEM 的关系。",
                summary=None,
                summary_is_manual=False,
                citations_json={},
                word_count=12,
                target_word_count=2000,
                content_hash="h",
                version=1,
                created_at=now,
                updated_at=now,
            )
        )
        for source_term, target_term, notes in SPACE_TERMS:
            session.add(
                ReaderGlossaryTerm(
                    search_space_id=SPACE_ID,
                    reader_item_id=None,
                    source_term=source_term,
                    target_term=target_term,
                    notes=notes,
                    created_at=now,
                )
            )
        await session.commit()
    yield session_maker
    await engine.dispose()


def _app(session):
    from app.routes.writing_ai_routes import writing_ai_router
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.include_router(writing_ai_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)

    async def allow(sess, user, space_id, permission, message):
        if permission not in {
            Permission.DOCUMENTS_READ.value,
            Permission.DOCUMENTS_UPDATE.value,
        }:
            raise HTTPException(status_code=403, detail=message)

    patchers = [
        patch("app.routes.writing_routes.check_permission", allow),
        patch("app.routes.writing_ai_routes.check_permission", allow),
    ]
    return app, patchers


@pytest.mark.asyncio
async def test_m2_truth_library_context_and_ai_pre_apply_flow(maker):
    async with maker() as session:
        app, patchers = _app(session)
        for patcher in patchers:
            patcher.start()
        try:
            with (
                patch.object(config, "WRITING_ENABLED", True),
                patch.object(config, "WRITING_AI_ENABLED", True),
            ):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    # 1) book style guide falls back to the book-type template
                    book = (await client.get("/api/v1/books/1")).json()
                    template = get_book_template("nonfiction")
                    expected_defaults = list(template.enabled_entity_types)
                    assert sorted(book["enabled_entity_types"]) == sorted(
                        expected_defaults
                    )

                    # 2) book glossary overrides the space term; space-only term stays
                    created = await client.post(
                        "/api/v1/books/1/entities",
                        json={
                            "entity_type": "glossary",
                            "name": "elasticity",
                            "attributes": {"target_term": "弹性理论"},
                            "summary": "本书统一译法",
                        },
                    )
                    assert created.status_code == 201
                    argument = await client.post(
                        "/api/v1/books/1/entities",
                        json={
                            "entity_type": "argument",
                            "name": "结构决定性质",
                            "aliases": ["结构命题"],
                            "attributes": {"claim": "结构决定性质"},
                            "is_always_inject": True,
                        },
                    )
                    assert argument.status_code == 201

                    glossary = (await client.get("/api/v1/books/1/glossary")).json()
                    by_source = {term["source_term"].lower(): term for term in glossary}
                    assert by_source["elasticity"]["target_term"] == "弹性理论"
                    assert by_source["elasticity"]["scope"] == "book"
                    assert by_source["elasticity"]["overrides_space"] is True
                    assert by_source["finite element"]["scope"] == "space"
                    assert by_source["finite element"]["overrides_space"] is False

                    # 3) custom dimensions persist through style_guide
                    updated = await client.put(
                        "/api/v1/books/1",
                        json={
                            "style_guide": {
                                **book["style_guide"],
                                "enabled_entity_types": [
                                    "glossary",
                                    "argument",
                                    "character",
                                    "timeline",
                                ],
                            }
                        },
                    )
                    assert updated.status_code == 200
                    refreshed = (await client.get("/api/v1/books/1")).json()
                    assert refreshed["enabled_entity_types"] == [
                        "glossary",
                        "argument",
                        "character",
                        "timeline",
                    ]

                    # 4) assembled context merges both glossary levels and injects
                    #    the always-inject argument card.
                    chapter = (await client.get("/api/v1/books/1/chapters/2")).json()
                    entity = (await session.execute(select(BookEntity))).scalars().all()
                    assert {item.entity_type for item in entity} == {
                        "glossary",
                        "argument",
                    }
                    assembled = await assemble_book_context(
                        session,
                        book=await session.get(Book, 1),
                        chapter=await session.get(BookChapter, 2),
                        max_tokens=4000,
                    )
                    prompt = assembled.prompt_text
                    assert "证据写作" in prompt
                    assert "总而言之" in prompt  # forbidden phrase from style guide
                    assert "弹性理论" in prompt  # book override wins
                    assert "结构决定性质" in prompt
                    assert assembled.estimated_tokens <= assembled.budget_tokens
                    assert chapter["version"] == 1

                    # 5) AI adoption writes an ai_pre_apply snapshot of the OLD body
                    original = chapter["content_md"]
                    adopted = await client.put(
                        "/api/v1/books/1/chapters/2",
                        json={
                            "expected_version": 1,
                            "content_md": "先看弹性理论,再看有限元。",
                            "snapshot_trigger": "ai_pre_apply",
                            "snapshot_label": "AI 去 AI 味前",
                        },
                    )
                    assert adopted.status_code == 200
                    assert adopted.json()["version"] == 2

                    snapshots = (
                        (
                            await session.execute(
                                select(BookChapterSnapshot).order_by(
                                    BookChapterSnapshot.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    ai_snapshots = [
                        item for item in snapshots if item.trigger == "ai_pre_apply"
                    ]
                    assert len(ai_snapshots) == 1
                    assert ai_snapshots[0].content_md == original
                    assert ai_snapshots[0].version == 1
                    assert ai_snapshots[0].label == "AI 去 AI 味前"

                    # 6) stale version is rejected and never overwrites
                    stale = await client.put(
                        "/api/v1/books/1/chapters/2",
                        json={"expected_version": 1, "content_md": "越权覆盖"},
                    )
                    assert stale.status_code == 409
                    current = (await client.get("/api/v1/books/1/chapters/2")).json()
                    assert current["content_md"] == "先看弹性理论,再看有限元。"

                    # 7) turning writing AI off keeps CRUD alive but stops AI routes
                    with patch.object(config, "WRITING_AI_ENABLED", False):
                        disabled = await client.post(
                            "/api/v1/books/1/chapters/2/ai/inline-edit",
                            json={"selected_text": "x", "action": "de_ai"},
                        )
                        entities = await client.get("/api/v1/books/1/entities")
                    assert disabled.status_code == 503
                    assert entities.status_code == 200
        finally:
            for patcher in patchers:
                patcher.stop()

    async with maker() as session:
        proposals = (await session.execute(select(BookProposal))).scalars().all()
        assert proposals == []
