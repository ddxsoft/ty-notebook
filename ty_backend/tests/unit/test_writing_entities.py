"""Unit tests for M2 dual-mode entities, merged glossary and ai_pre_apply."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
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
    Permission,
    ReaderGlossaryTerm,
    get_async_session,
)
from app.users import current_active_user

SPACE_ID = 5
OTHER_SPACE_ID = 99
USER_ID = UUID("11111111-1111-1111-1111-111111111111")

ALL_TEN_ENTITY_TYPES = (
    "glossary",
    "concept",
    "argument",
    "case",
    "figure_formula",
    "character",
    "world_rule",
    "location",
    "faction",
    "timeline",
)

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
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in _SCHEMA_DDL:
            await conn.execute(text(ddl))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


def _book(book_id: int = 1, **overrides) -> Book:
    now = datetime.now(UTC)
    values = {
        "id": book_id,
        "search_space_id": SPACE_ID,
        "created_by_id": USER_ID,
        "title": "测试书稿",
        "subtitle": None,
        "author": "太一",
        "book_type": "nonfiction",
        "language": "zh-CN",
        "status": "planning",
        "description": None,
        "target_audience": None,
        "target_word_count": 60000,
        "style_guide": {"tone": "清晰"},
        "source_scope": {},
        "cover_config": {},
        "linked_reader_item_id": None,
        "total_chapters": 0,
        "total_word_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return Book(**values)


def _chapter(chapter_id: int, **overrides) -> BookChapter:
    now = datetime.now(UTC)
    values = {
        "id": chapter_id,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": f"ch-{chapter_id:02d}",
        "node_kind": "chapter",
        "order_index": chapter_id - 1,
        "level": 1,
        "title": f"第 {chapter_id} 章",
        "status": "drafting",
        "outline_brief": "",
        "beat_sheet": [],
        "content_md": "",
        "summary": None,
        "summary_is_manual": False,
        "citations_json": {},
        "word_count": 0,
        "target_word_count": None,
        "content_hash": "",
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookChapter(**values)


def _entity(**overrides) -> BookEntity:
    now = datetime.now(UTC)
    values = {
        "book_id": 1,
        "entity_type": "glossary",
        "name": "Elasticity",
        "aliases": [],
        "summary": "",
        "attributes": {"target_term": "弹性理论"},
        "chapter_ids": [],
        "is_always_inject": False,
        "sort_order": 0,
        "source_refs": [],
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookEntity(**values)


def _app(session, user=None):
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: user or SimpleNamespace(
        id=USER_ID
    )
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


def _entity_payload(entity_type: str, index: int) -> dict:
    attributes_by_type = {
        "glossary": {
            "target_term": "弹性理论",
            "definition": "材料抵抗变形的能力",
            "preferred_usage": "弹性模量",
            "forbidden_translations": ["弹性率"],
        },
        "concept": {"definition": "可复用的核心概念", "custom_extension": True},
        "argument": {
            "claim": "结构决定性质",
            "counter_arguments": ["反例一"],
            "evidence_status": "supported",
            "chapter_anchor": "ch-01",
        },
        "case": {
            "subject": "梁的弯曲实验",
            "year_or_period": "2020",
            "key_data": {"load": 12},
            "takeaway": "挠度与跨度相关",
        },
        "figure_formula": {
            "ref_label": "式 1-1",
            "latex_or_caption": "E = mc^2",
            "first_chapter_key": "ch-01",
        },
        "character": {
            "role": "主角",
            "appearance": "短发",
            "personality": "克制",
            "motivation": "寻找真相",
            "flaw": "多疑",
            "voice_notes": "语速慢",
            "arc_stages": [{"chapter_key": "ch-01", "state": "启程"}],
            "relations": [{"target_entity_id": 9, "relation_type": "导师", "note": ""}],
        },
        "world_rule": {
            "domain": "能量",
            "constraint": "不可逆转",
            "cost_or_limit": "每次消耗一年寿命",
            "exceptions": ["月圆之夜"],
        },
        "location": {"atmosphere": "潮湿", "description": "港城旧码头"},
        "faction": {"goal": "维持秩序", "leader": "无名者"},
        "timeline": {
            "story_time": "第三年冬",
            "timeline_order": 3,
            "participants": ["主角", "导师"],
            "consequences": "封印松动",
            "chapter_key": "ch-01",
        },
    }
    payload = {
        "entity_type": entity_type,
        "name": f"实体{index}-{entity_type}",
        "aliases": [],
        "summary": f"摘要{index}-{entity_type}",
        "attributes": attributes_by_type[entity_type],
        "chapter_ids": [],
        "is_always_inject": entity_type == "argument",
        "sort_order": index,
        "source_refs": [{"kind": "manual", "ref": f"ref-{index}"}],
    }
    if entity_type == "glossary":
        payload.update(
            {
                "name": "Elasticity",
                "aliases": [
                    " Young Modulus ",
                    "Young Modulus",
                    "",
                    "   ",
                    "弹性模量",
                ],
                "summary": "材料刚度",
                "chapter_ids": [1],
            }
        )
    if entity_type == "character":
        payload["chapter_ids"] = [1]
    return payload


@pytest.mark.asyncio
async def test_entity_crud_supports_all_ten_dual_mode_types_and_validates_attributes(
    db_session,
):
    from app.services.writing.entity_service import (
        ALL_ENTITY_TYPES,
        FICTION_ENTITY_TYPES,
        NONFICTION_ENTITY_TYPES,
    )

    assert NONFICTION_ENTITY_TYPES == (
        "glossary",
        "concept",
        "argument",
        "case",
        "figure_formula",
    )
    assert FICTION_ENTITY_TYPES == (
        "character",
        "world_rule",
        "location",
        "faction",
        "timeline",
    )
    assert tuple(ALL_ENTITY_TYPES) == ALL_TEN_ENTITY_TYPES

    session = db_session
    session.add_all([_book(), _chapter(1), _chapter(2)])
    await session.commit()
    app = _app(session)
    base = "/api/v1/books/1/entities"

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        created: dict[str, dict] = {}
        for index, entity_type in enumerate(ALL_TEN_ENTITY_TYPES):
            response = await _request(
                app,
                "POST",
                base,
                json=_entity_payload(entity_type, index),
            )
            assert response.status_code == 201, response.text
            body = response.json()
            assert body["entity_type"] == entity_type
            assert body["book_id"] == 1
            assert (
                body["attributes"] == _entity_payload(entity_type, index)["attributes"]
            )
            created[entity_type] = body

        glossary = created["glossary"]
        assert glossary["name"] == "Elasticity"
        assert glossary["aliases"] == ["Young Modulus", "弹性模量"]
        assert glossary["chapter_ids"] == [1]
        assert glossary["is_always_inject"] is False

        listed = await _request(app, "GET", base)
        assert listed.status_code == 200, listed.text
        assert len(listed.json()) == 10

        for entity_type in ALL_TEN_ENTITY_TYPES:
            filtered = await _request(
                app, "GET", base, params={"entity_type": entity_type}
            )
            assert filtered.status_code == 200, filtered.text
            assert [item["id"] for item in filtered.json()] == [
                created[entity_type]["id"]
            ]

        by_name = await _request(app, "GET", base, params={"query": "ELASTICITY"})
        assert [item["id"] for item in by_name.json()] == [glossary["id"]]
        by_alias = await _request(app, "GET", base, params={"query": "young modulus"})
        assert [item["id"] for item in by_alias.json()] == [glossary["id"]]
        by_summary = await _request(app, "GET", base, params={"query": "材料刚度"})
        assert [item["id"] for item in by_summary.json()] == [glossary["id"]]

        by_chapter = await _request(app, "GET", base, params={"chapter_id": 1})
        assert {item["entity_type"] for item in by_chapter.json()} == {
            "glossary",
            "character",
        }

        invalid_type = await _request(
            app,
            "POST",
            base,
            json={"entity_type": "alien", "name": "未知类型"},
        )
        assert invalid_type.status_code == 400, invalid_type.text

        invalid_attributes = await _request(
            app,
            "POST",
            base,
            json={
                "entity_type": "glossary",
                "name": "坏属性术语",
                "attributes": {"target_term": 123},
            },
        )
        assert invalid_attributes.status_code == 400, invalid_attributes.text

        duplicate = await _request(
            app,
            "POST",
            base,
            json={
                "entity_type": "glossary",
                "name": "Elasticity",
                "attributes": {"target_term": "重复"},
            },
        )
        assert duplicate.status_code == 409, duplicate.text

        after_rejections = await _request(app, "GET", base)
        assert len(after_rejections.json()) == 10

        for entity_type in ALL_TEN_ENTITY_TYPES:
            entity_id = created[entity_type]["id"]
            update_payload = {
                "summary": f"更新后的摘要-{entity_type}",
                "aliases": [" 别名A ", "别名A", "", "别名B"],
                "is_always_inject": True,
                "sort_order": 10,
                "chapter_ids": [2],
            }
            if entity_type == "glossary":
                update_payload["attributes"] = {
                    "target_term": "弹性理论-修订",
                    "definition": "更新后的定义",
                }
            updated = await _request(
                app,
                "PUT",
                f"{base}/{entity_id}",
                json=update_payload,
            )
            assert updated.status_code == 200, updated.text
            updated_body = updated.json()
            assert updated_body["summary"] == f"更新后的摘要-{entity_type}"
            assert updated_body["aliases"] == ["别名A", "别名B"]
            assert updated_body["is_always_inject"] is True
            assert updated_body["sort_order"] == 10
            assert updated_body["chapter_ids"] == [2]
            if entity_type == "glossary":
                assert updated_body["attributes"]["target_term"] == "弹性理论-修订"

        updated_chapter_filter = await _request(
            app, "GET", base, params={"chapter_id": 2}
        )
        assert len(updated_chapter_filter.json()) == 10

        for entity_type in ALL_TEN_ENTITY_TYPES:
            entity_id = created[entity_type]["id"]
            deleted = await _request(app, "DELETE", f"{base}/{entity_id}")
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["entity_id"] == entity_id

        empty = await _request(app, "GET", base)
        assert empty.status_code == 200
        assert empty.json() == []

        missing = await _request(
            app,
            "DELETE",
            f"{base}/{created['glossary']['id']}",
        )
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_entity_validates_chapter_ids_belong_to_same_book(db_session):
    session = db_session
    session.add_all(
        [
            _book(),
            _chapter(1),
            _chapter(9, book_id=2, chapter_key="ch-09"),
        ]
    )
    await session.commit()
    app = _app(session)
    base = "/api/v1/books/1/entities"

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        for chapter_ids, name in (
            ([9], "绑定他书章节"),
            ([1, 9], "混合绑定"),
            ([999], "绑定不存在章节"),
        ):
            response = await _request(
                app,
                "POST",
                base,
                json={
                    "entity_type": "concept",
                    "name": name,
                    "chapter_ids": chapter_ids,
                },
            )
            assert response.status_code == 400, response.text

        listed = await _request(app, "GET", base)
        assert listed.status_code == 200
        assert listed.json() == []

        accepted = await _request(
            app,
            "POST",
            base,
            json={
                "entity_type": "concept",
                "name": "同书章节绑定",
                "chapter_ids": [1],
            },
        )
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["chapter_ids"] == [1]


@pytest.mark.asyncio
async def test_merged_glossary_book_overrides_space_terms_case_insensitively(
    db_session,
):
    from app.services.writing.entity_service import list_merged_glossary

    session = db_session
    session.add(_book())
    session.add_all(
        [
            ReaderGlossaryTerm(
                search_space_id=SPACE_ID,
                reader_item_id=None,
                source_term="Elasticity",
                target_term="弹性力学",
                notes="空间力学术语",
            ),
            ReaderGlossaryTerm(
                search_space_id=SPACE_ID,
                reader_item_id=None,
                source_term="Finite Element",
                target_term="有限元",
                notes="空间工程术语",
            ),
            ReaderGlossaryTerm(
                search_space_id=OTHER_SPACE_ID,
                reader_item_id=None,
                source_term="Elasticity",
                target_term="其他空间的值",
                notes=None,
            ),
            ReaderGlossaryTerm(
                search_space_id=SPACE_ID,
                reader_item_id=42,
                source_term="Elasticity",
                target_term="阅读器专属值",
                notes=None,
            ),
        ]
    )
    entity = _entity(
        name="elasticity",
        aliases=["E"],
        summary="本书术语",
        attributes={
            "target_term": "弹性理论",
            "definition": "材料抵抗变形的能力",
        },
    )
    session.add(entity)
    await session.commit()

    merged = await list_merged_glossary(session, search_space_id=SPACE_ID, book_id=1)
    assert len(merged) == 2
    by_key = {item["source_term"].lower(): item for item in merged}
    assert set(by_key) == {"elasticity", "finite element"}

    elasticity = by_key["elasticity"]
    assert set(elasticity) == {
        "source_term",
        "target_term",
        "notes",
        "scope",
        "entity_id",
        "overrides_space",
    }
    assert elasticity["source_term"] == "elasticity"
    assert elasticity["target_term"] == "弹性理论"
    assert elasticity["notes"] == "材料抵抗变形的能力"
    assert elasticity["scope"] == "book"
    assert elasticity["entity_id"] == entity.id
    assert elasticity["overrides_space"] is True

    finite_element = by_key["finite element"]
    assert finite_element["source_term"] == "Finite Element"
    assert finite_element["target_term"] == "有限元"
    assert finite_element["notes"] == "空间工程术语"
    assert finite_element["scope"] == "space"
    assert finite_element["entity_id"] is None
    assert finite_element["overrides_space"] is False

    app = _app(session)
    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        response = await _request(app, "GET", "/api/v1/books/1/glossary")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 2
    route_elasticity = next(
        item for item in body if item["source_term"].lower() == "elasticity"
    )
    assert route_elasticity["target_term"] == "弹性理论"
    assert route_elasticity["scope"] == "book"
    assert route_elasticity["overrides_space"] is True


@pytest.mark.asyncio
async def test_update_chapter_with_ai_pre_apply_creates_pre_overwrite_snapshot(
    db_session,
):
    from app.services.writing.book_service import update_chapter
    from app.services.writing.word_count import (
        compute_content_hash,
        count_book_words,
    )

    session = db_session
    original = "## 原始正文\n\n这是 AI 改写前的原文。"
    book = _book()
    chapter = _chapter(
        1,
        title="原始标题",
        outline_brief="原始细纲",
        content_md=original,
        word_count=count_book_words(original),
        content_hash=compute_content_hash(original),
        version=3,
    )
    session.add_all([book, chapter])
    await session.commit()

    rewritten = "## 学术化正文\n\n这是 AI 改写后的新文本。"
    updated = await update_chapter(
        session,
        book,
        chapter,
        {
            "expected_version": 3,
            "title": "改写后的标题",
            "content_md": rewritten,
            "snapshot_trigger": "ai_pre_apply",
            "snapshot_label": "划词学术化改写前",
            "create_snapshot": False,
        },
        user_id=USER_ID,
    )
    assert updated.content_md == rewritten
    assert updated.title == "改写后的标题"
    assert updated.version == 4
    assert updated.word_count == count_book_words(rewritten)
    assert updated.content_hash == compute_content_hash(rewritten)

    snapshots = list(
        (
            await session.execute(
                select(BookChapterSnapshot)
                .where(BookChapterSnapshot.chapter_id == chapter.id)
                .order_by(BookChapterSnapshot.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(snapshots) == 1
    snapshot = snapshots[0]
    assert snapshot.trigger == "ai_pre_apply"
    assert snapshot.label == "划词学术化改写前"
    assert snapshot.content_md == original
    assert snapshot.title == "原始标题"
    assert snapshot.outline_brief == "原始细纲"
    assert snapshot.version == 3
    assert snapshot.created_by_id == USER_ID
    assert snapshot.word_count == count_book_words(original)
    assert not [item for item in snapshots if item.trigger == "autosave"]

    # Re-saving identical content is not an overwrite and adds no snapshot.
    unchanged = await update_chapter(
        session,
        book,
        updated,
        {
            "expected_version": 4,
            "content_md": rewritten,
            "snapshot_trigger": "ai_pre_apply",
        },
        user_id=USER_ID,
    )
    assert unchanged.version == 5

    second_rewrite = "## 第二版\n\n再次改写后的正文。"
    await update_chapter(
        session,
        book,
        unchanged,
        {
            "expected_version": 5,
            "content_md": second_rewrite,
            "snapshot_trigger": "ai_pre_apply",
        },
        user_id=USER_ID,
    )
    snapshots = list(
        (
            await session.execute(
                select(BookChapterSnapshot)
                .where(BookChapterSnapshot.chapter_id == chapter.id)
                .order_by(BookChapterSnapshot.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(snapshots) == 2
    assert snapshots[-1].label == "AI 改写前保护"
    assert snapshots[-1].content_md == rewritten
    assert snapshots[-1].version == 5
    assert all(item.trigger == "ai_pre_apply" for item in snapshots)


@pytest.mark.asyncio
async def test_entity_routes_enforce_rbac_and_writing_enabled_flag(
    db_session, monkeypatch
):
    session = db_session
    book = _book()
    entity = _entity()
    session.add_all(
        [
            book,
            entity,
            ReaderGlossaryTerm(
                search_space_id=SPACE_ID,
                reader_item_id=None,
                source_term="Finite Element",
                target_term="有限元",
                notes=None,
            ),
        ]
    )
    await session.commit()
    app = _app(session)
    entities_url = "/api/v1/books/1/entities"
    entity_url = f"{entities_url}/{entity.id}"
    glossary_url = "/api/v1/books/1/glossary"
    create_payload = {
        "entity_type": "concept",
        "name": "权限测试新实体",
        "attributes": {"definition": "测试"},
    }
    update_payload = {"summary": "不应写入"}
    calls = (
        ("GET", entities_url, None),
        ("POST", entities_url, create_payload),
        ("PUT", entity_url, update_payload),
        ("DELETE", entity_url, None),
        ("GET", glossary_url, None),
    )

    monkeypatch.setattr(config, "WRITING_ENABLED", False)
    for method, url, payload in calls:
        kwargs = {"json": payload} if payload is not None else {}
        response = await _request(app, method, url, **kwargs)
        assert response.status_code == 503, f"{method} {url} -> {response.status_code}"

    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    with patch(
        "app.routes.writing_routes.check_permission", new=AsyncMock()
    ) as check_permission:
        read_entities = await _request(app, "GET", entities_url)
        assert read_entities.status_code == 200, read_entities.text
        read_glossary = await _request(app, "GET", glossary_url)
        assert read_glossary.status_code == 200, read_glossary.text

        async def _cross_space_guard(_session, _user, space_id, _permission, _message):
            if space_id != OTHER_SPACE_ID:
                raise HTTPException(status_code=403, detail="cross-space")

        check_permission.side_effect = _cross_space_guard
        for method, url, payload in calls:
            kwargs = {"json": payload} if payload is not None else {}
            response = await _request(app, method, url, **kwargs)
            assert response.status_code == 403, (
                f"cross-space {method} {url} -> {response.status_code}"
            )

        async def _read_only_guard(_session, _user, _space_id, permission, _message):
            if permission == Permission.DOCUMENTS_UPDATE.value:
                raise HTTPException(status_code=403, detail="read only")

        check_permission.side_effect = _read_only_guard
        read_entities = await _request(app, "GET", entities_url)
        assert read_entities.status_code == 200, read_entities.text
        read_glossary = await _request(app, "GET", glossary_url)
        assert read_glossary.status_code == 200, read_glossary.text
        for method, url, payload in calls[1:4]:
            kwargs = {"json": payload} if payload is not None else {}
            response = await _request(app, method, url, **kwargs)
            assert response.status_code == 403, (
                f"read-only {method} {url} -> {response.status_code}"
            )

        check_permission.side_effect = None
        after_denied_writes = await _request(app, "GET", entities_url)
        assert after_denied_writes.status_code == 200
        names = [item["name"] for item in after_denied_writes.json()]
        assert names == ["Elasticity"]


@pytest.mark.asyncio
async def test_book_style_guide_enabled_entity_types_fallback_and_override(
    db_session,
):
    from app.services.writing.templates import get_book_template

    session = db_session
    session.add(_book(style_guide={"tone": "清晰"}))
    await session.commit()
    app = _app(session)

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        fallback = await _request(app, "GET", "/api/v1/books/1")
        assert fallback.status_code == 200, fallback.text
        fallback_body = fallback.json()
        expected_default = list(get_book_template("nonfiction").enabled_entity_types)
        assert fallback_body["enabled_entity_types"] == expected_default
        assert set(fallback_body["enabled_entity_types"]) == {
            "glossary",
            "argument",
            "concept",
            "case",
        }

        custom = ["glossary", "concept", "argument", "case", "character", "timeline"]
        merged_guide = {
            **fallback_body["style_guide"],
            "enabled_entity_types": custom,
        }
        updated = await _request(
            app,
            "PUT",
            "/api/v1/books/1",
            json={"style_guide": merged_guide},
        )
        assert updated.status_code == 200, updated.text
        updated_body = updated.json()
        assert updated_body["style_guide"]["enabled_entity_types"] == custom
        assert updated_body["style_guide"]["tone"] == "清晰"
        assert updated_body["enabled_entity_types"] == custom

        session.expire_all()
        persisted = await _request(app, "GET", "/api/v1/books/1")
        assert persisted.status_code == 200, persisted.text
        persisted_body = persisted.json()
        assert persisted_body["style_guide"]["enabled_entity_types"] == custom
        assert persisted_body["enabled_entity_types"] == custom


@pytest.mark.parametrize(
    ("entity_type", "attributes"),
    [
        ("case", {"year_or_period": ["2020"]}),
        ("case", {"key_data": True}),
        ("world_rule", {"exceptions": [123]}),
        ("timeline", {"story_time": {"year": 2020}}),
        ("timeline", {"consequences": 42}),
        (
            "character",
            {"arc_stages": [{"chapter_key": 123, "state": "启程"}]},
        ),
        (
            "character",
            {"arc_stages": [{"chapter_key": "ch-01", "state": ["错误"]}]},
        ),
        (
            "character",
            {
                "relations": [
                    {
                        "target_entity_id": "abc",
                        "relation_type": "导师",
                        "note": "",
                    }
                ]
            },
        ),
        (
            "character",
            {
                "relations": [
                    {
                        "target_entity_id": 1,
                        "relation_type": "导师",
                        "note": 123,
                    }
                ]
            },
        ),
    ],
    ids=[
        "case-year_or_period-list",
        "case-key_data-bool",
        "world_rule-exceptions-mixed-list",
        "timeline-story_time-object",
        "timeline-consequences-int",
        "character-arc_stages-chapter_key-int",
        "character-arc_stages-state-list",
        "character-relations-target_entity_id-str",
        "character-relations-note-int",
    ],
)
@pytest.mark.asyncio
async def test_entity_attributes_reject_invalid_complex_shapes(
    db_session, entity_type, attributes
):
    session = db_session
    session.add(_book())
    await session.commit()
    app = _app(session)

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        response = await _request(
            app,
            "POST",
            "/api/v1/books/1/entities",
            json={
                "entity_type": entity_type,
                "name": f"坏属性-{entity_type}",
                "attributes": attributes,
            },
        )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_entity_attributes_accept_flexible_json_shapes(db_session):
    session = db_session
    session.add(_book())
    await session.commit()
    app = _app(session)
    accepted = [
        (
            "case",
            {
                "subject": "实验",
                "year_or_period": 2020,
                "key_data": [{"load": 12}, {"load": 24}],
                "takeaway": "线性增长",
            },
        ),
        (
            "world_rule",
            {
                "domain": "魔法",
                "constraint": "等价交换",
                "cost_or_limit": "寿命",
                "exceptions": "月圆之夜",
            },
        ),
        (
            "world_rule",
            {
                "domain": "魔法",
                "constraint": "等价交换",
                "exceptions": ["月圆之夜", "神迹"],
            },
        ),
        (
            "timeline",
            {
                "story_time": 2020,
                "timeline_order": 1,
                "participants": ["主角"],
                "consequences": ["封印松动", "旧城陷落"],
                "chapter_key": "ch-01",
            },
        ),
        (
            "character",
            {
                "role": "主角",
                "arc_stages": [{"chapter_key": "ch-01", "state": "启程"}],
                "relations": [{"target_entity_id": 9, "relation_type": "导师"}],
            },
        ),
    ]
    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        for index, (entity_type, attributes) in enumerate(accepted):
            response = await _request(
                app,
                "POST",
                "/api/v1/books/1/entities",
                json={
                    "entity_type": entity_type,
                    "name": f"合法属性-{index}",
                    "attributes": attributes,
                },
            )
            assert response.status_code == 201, response.text


@pytest.mark.asyncio
async def test_merged_glossary_overrides_space_only_for_space_keys(db_session):
    from app.services.writing.entity_service import list_merged_glossary

    session = db_session
    session.add(_book())
    session.add_all(
        [
            _entity(name="Foo", sort_order=0),
            _entity(name="foo", sort_order=1),
        ]
    )
    await session.commit()

    merged = await list_merged_glossary(session, search_space_id=SPACE_ID, book_id=1)
    assert len(merged) == 1
    assert merged[0]["source_term"] == "foo"
    assert merged[0]["scope"] == "book"
    assert merged[0]["overrides_space"] is False

    session.add(
        ReaderGlossaryTerm(
            search_space_id=SPACE_ID,
            reader_item_id=None,
            source_term="FOO",
            target_term="空间 Foo",
            notes=None,
        )
    )
    await session.commit()
    merged_with_space = await list_merged_glossary(
        session, search_space_id=SPACE_ID, book_id=1
    )
    assert len(merged_with_space) == 1
    assert merged_with_space[0]["source_term"] == "foo"
    assert merged_with_space[0]["scope"] == "book"
    assert merged_with_space[0]["overrides_space"] is True


@pytest.mark.asyncio
async def test_entity_routes_return_400_for_invalid_entity_type_values(db_session):
    session = db_session
    session.add_all([_book(), _entity()])
    await session.commit()
    app = _app(session)
    entities_url = "/api/v1/books/1/entities"

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        for index, invalid_type in enumerate(("", "x" * 33, "   ")):
            created = await _request(
                app,
                "POST",
                entities_url,
                json={
                    "entity_type": invalid_type,
                    "name": f"非法类型-{index}",
                },
            )
            assert created.status_code == 400, created.text

            updated = await _request(
                app,
                "PUT",
                f"{entities_url}/1",
                json={"entity_type": invalid_type},
            )
            assert updated.status_code == 400, updated.text

            filtered = await _request(
                app,
                "GET",
                entities_url,
                params={"entity_type": invalid_type},
            )
            assert filtered.status_code == 400, filtered.text

        for non_string_type in (None, 123, ["glossary"]):
            created = await _request(
                app,
                "POST",
                entities_url,
                json={
                    "entity_type": non_string_type,
                    "name": "非字符串类型",
                },
            )
            assert created.status_code == 400, created.text

            updated = await _request(
                app,
                "PUT",
                f"{entities_url}/1",
                json={"entity_type": non_string_type},
            )
            assert updated.status_code == 400, updated.text

        after_rejections = await _request(app, "GET", entities_url)
        assert after_rejections.status_code == 200
        assert [item["name"] for item in after_rejections.json()] == ["Elasticity"]

        valid = await _request(
            app,
            "POST",
            entities_url,
            json={"entity_type": "concept", "name": "仍然可创建"},
        )
        assert valid.status_code == 201, valid.text


@pytest.mark.asyncio
async def test_entity_update_and_delete_are_scoped_to_book(db_session):
    session = db_session
    foreign_entity = _entity(book_id=2, name="第二本书的实体")
    session.add_all(
        [
            _book(1),
            _book(2, title="第二本书"),
            foreign_entity,
        ]
    )
    await session.commit()
    app = _app(session)
    foreign_url = f"/api/v1/books/1/entities/{foreign_entity.id}"

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        updated = await _request(app, "PUT", foreign_url, json={"summary": "不应修改"})
        assert updated.status_code == 404, updated.text

        deleted = await _request(app, "DELETE", foreign_url)
        assert deleted.status_code == 404, deleted.text

        still_present = await _request(app, "GET", "/api/v1/books/2/entities")
        assert still_present.status_code == 200
        assert [item["name"] for item in still_present.json()] == ["第二本书的实体"]


@pytest.mark.asyncio
async def test_entity_update_duplicate_name_returns_409(db_session):
    session = db_session
    session.add_all(
        [
            _book(),
            _entity(name="Elasticity"),
            _entity(name="Tensor", attributes={"target_term": "张量"}),
        ]
    )
    await session.commit()
    app = _app(session)
    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        listed = await _request(app, "GET", "/api/v1/books/1/entities")
        assert listed.status_code == 200
        tensor_id = next(
            item["id"] for item in listed.json() if item["name"] == "Tensor"
        )
        updated = await _request(
            app,
            "PUT",
            f"/api/v1/books/1/entities/{tensor_id}",
            json={"name": "Elasticity"},
        )
        assert updated.status_code == 409, updated.text

        after = await _request(app, "GET", "/api/v1/books/1/entities")
        assert after.status_code == 200
        assert {item["name"] for item in after.json()} == {
            "Elasticity",
            "Tensor",
        }


@pytest.mark.asyncio
async def test_entity_update_rejects_chapter_ids_from_another_book(db_session):
    session = db_session
    session.add_all(
        [
            _book(),
            _chapter(1),
            _chapter(9, book_id=2, chapter_key="ch-09"),
            _entity(name="Elasticity", chapter_ids=[1]),
        ]
    )
    await session.commit()
    app = _app(session)
    entity_url = "/api/v1/books/1/entities/1"

    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()):
        for chapter_ids in ([9], [1, 9]):
            response = await _request(
                app,
                "PUT",
                entity_url,
                json={"chapter_ids": chapter_ids},
            )
            assert response.status_code == 400, response.text

        after = await _request(app, "GET", "/api/v1/books/1/entities")
        assert after.status_code == 200
        assert after.json()[0]["chapter_ids"] == [1]
