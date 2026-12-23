"""Unit tests for the M3 chapter source library (service + REST surface)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import BookChapterSource, get_async_session
from app.services.writing.source_service import (
    SOURCE_TYPES,
    USAGE_ROLES,
    SourceNotFoundError,
    SourceValidationError,
    create_source,
    delete_source,
    list_sources,
)
from app.users import current_active_user
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    seed_book_bundle,
)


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


async def test_create_sources_supports_all_five_source_types_and_scopes(
    session_maker,
):
    assert {
        "local_document",
        "local_note",
        "zenkb_chunk",
        "reader_block",
        "manual_snippet",
    } == SOURCE_TYPES
    assert {"evidence", "quote", "background", "counterpoint"} == USAGE_ROLES
    await seed_book_bundle(session_maker)

    async with session_maker() as session:
        created: list[BookChapterSource] = []
        for index, source_type in enumerate(sorted(SOURCE_TYPES)):
            payload = {
                "chapter_id": 1,
                "source_type": source_type,
                "source_ref_id": f"ref-{index}",
                "title": f"素材 {source_type}",
                "excerpt": f"{source_type} 的摘录内容",
                "locator": {"page_start": index + 1},
                "usage_role": "evidence",
                "author_note": "作者批注",
            }
            created.append(await create_source(session, 1, payload))

        book_wide = await create_source(
            session,
            1,
            {
                "chapter_id": None,
                "source_type": "manual_snippet",
                "source_ref_id": "book-wide-1",
                "title": "全书公共素材",
                "excerpt": "适用于全书的引文",
                "usage_role": "background",
            },
        )
        quote = await create_source(
            session,
            1,
            {
                "chapter_id": 2,
                "source_type": "local_note",
                "source_ref_id": "note-2",
                "title": "第二章素材",
                "excerpt": "第二章专用素材",
                "usage_role": "quote",
            },
        )

    assert {item.source_type for item in created} == SOURCE_TYPES
    assert all(item.chapter_id == 1 for item in created)
    assert book_wide.chapter_id is None
    assert quote.chapter_id == 2

    async with session_maker() as session:
        chapter_one = await list_sources(
            session, 1, chapter_id=1, include_book_wide=True
        )
        assert {item.chapter_id for item in chapter_one} == {1, None}
        # Chapter-bound sources must sort before book-wide material.
        chapter_ids = [item.chapter_id for item in chapter_one]
        assert chapter_ids == sorted(
            chapter_ids, key=lambda value: (value is None, value or 0)
        )
        assert chapter_one[-1].id == book_wide.id

        only_chapter = await list_sources(
            session, 1, chapter_id=1, include_book_wide=False
        )
        assert {item.chapter_id for item in only_chapter} == {1}

        quotes = await list_sources(session, 1, chapter_id=2, usage_role="quote")
        assert [item.id for item in quotes] == [quote.id]

        searched = await list_sources(session, 1, chapter_id=1, query="摘录内容")
        assert len(searched) == len(created)

        all_sources = await list_sources(session, 1)
        assert len(all_sources) == len(created) + 2


async def test_create_source_generates_or_preserves_stable_citation_key(
    session_maker,
):
    await seed_book_bundle(session_maker, two_chapters=False)

    async with session_maker() as session:
        explicit = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "zenkb_chunk",
                "source_ref_id": "chunk-1",
                "citation_key": "zk-3",
                "title": "ZenKB 证据",
                "excerpt": "证据原文",
            },
        )
        assert explicit.citation_key == "zk-3"

        document = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "local_document",
                "source_ref_id": "doc-42",
                "title": "本地文档",
                "excerpt": "文档摘录",
            },
        )
        assert document.citation_key == "doc-42"

        note = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "local_note",
                "source_ref_id": "note-7",
                "title": "本地笔记",
                "excerpt": "笔记摘录",
            },
        )
        assert note.citation_key == "note-7"

        snippet = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "manual_snippet",
                "title": "手动片段",
                "excerpt": "手动录入",
            },
        )
        assert snippet.citation_key == f"src-{snippet.id}"

        duplicate = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "zenkb_chunk",
                "source_ref_id": "chunk-1",
                "citation_key": "ignored",
                "title": "重复绑定",
                "excerpt": "重复",
            },
        )
        assert duplicate.id == explicit.id
        assert duplicate.citation_key == "zk-3"


async def test_create_source_rejects_foreign_chapter_and_invalid_usage_role(
    session_maker,
):
    async with session_maker() as session:
        session.add(make_book())
        session.add(make_book(book_id=2, title="另一本书"))
        session.add(make_chapter(1))
        session.add(make_chapter(20, book_id=2, chapter_key="ch-20"))
        await session.commit()

    async with session_maker() as session:
        with pytest.raises(SourceValidationError):
            await create_source(
                session,
                1,
                {
                    "chapter_id": 20,
                    "source_type": "reader_block",
                    "title": "越界素材",
                    "excerpt": "x",
                },
            )
        with pytest.raises(ValueError):
            await create_source(
                session,
                1,
                {
                    "chapter_id": 1,
                    "source_type": "not_a_type",
                    "title": "非法类型",
                    "excerpt": "x",
                },
            )
        with pytest.raises(ValueError):
            await create_source(
                session,
                1,
                {
                    "chapter_id": 1,
                    "source_type": "manual_snippet",
                    "title": "非法用途",
                    "excerpt": "x",
                    "usage_role": "not_a_role",
                },
            )
        with pytest.raises(ValueError):
            await create_source(
                session,
                1,
                {
                    "chapter_id": 1,
                    "source_type": "manual_snippet",
                    "title": "   ",
                    "excerpt": "x",
                },
            )


async def test_delete_source_is_scoped_to_book_and_returns_404_otherwise(
    session_maker,
):
    await seed_book_bundle(session_maker)

    async with session_maker() as session:
        source = await create_source(
            session,
            1,
            {
                "chapter_id": 1,
                "source_type": "reader_block",
                "source_ref_id": "blk-1",
                "title": "阅读器摘录",
                "excerpt": "原文",
            },
        )
        with pytest.raises(SourceNotFoundError):
            await delete_source(session, 2, source.id)
        assert (await session.get(BookChapterSource, source.id)) is not None

        await delete_source(session, 1, source.id)
        assert (await session.get(BookChapterSource, source.id)) is None


async def test_source_routes_enforce_rbac_and_writing_enabled_flag(
    session_maker, check_permission_mock, monkeypatch
):
    await seed_book_bundle(session_maker)

    monkeypatch.setattr(config, "WRITING_ENABLED", False)
    async with session_maker() as session:
        app = _app(session)
        for method, url, payload in (
            ("GET", "/api/v1/books/1/sources", None),
            (
                "POST",
                "/api/v1/books/1/sources",
                {"source_type": "manual_snippet", "title": "x", "excerpt": "y"},
            ),
            ("DELETE", "/api/v1/books/1/sources/1", None),
        ):
            response = await _request(app, method, url, json=payload)
            assert response.status_code == 503, f"{method} {url}"

    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    async with session_maker() as session:
        app = _app(session)
        created = await _request(
            app,
            "POST",
            "/api/v1/books/1/sources",
            json={
                "chapter_id": 1,
                "source_type": "reader_block",
                "source_ref_id": "blk-9",
                "title": "阅读器段落",
                "excerpt": "原文与译文",
                "locator": {"page_start": 9},
                "usage_role": "quote",
                "author_note": "用作引文",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["source_type"] == "reader_block"
        assert body["usage_role"] == "quote"
        assert body["book_id"] == 1
        source_id = body["id"]

        listed = await _request(
            app,
            "GET",
            "/api/v1/books/1/sources",
            params={"chapter_id": 1, "include_book_wide": "false"},
        )
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()] == [source_id]

        invalid = await _request(
            app,
            "POST",
            "/api/v1/books/1/sources",
            json={
                "chapter_id": 1,
                "source_type": "manual_snippet",
                "title": "x",
                "excerpt": "y",
                "usage_role": "not_a_role",
            },
        )
        assert invalid.status_code in (400, 422)

        from fastapi import HTTPException

        check_permission_mock.side_effect = HTTPException(
            status_code=403, detail="read-only role"
        )
        denied = await _request(
            app,
            "POST",
            "/api/v1/books/1/sources",
            json={
                "chapter_id": 1,
                "source_type": "manual_snippet",
                "title": "无权限",
                "excerpt": "y",
            },
        )
        assert denied.status_code == 403

        check_permission_mock.side_effect = None
        foreign = make_book(book_id=9, search_space_id=99)
        async with session_maker() as other_session:
            other_session.add(foreign)
            await other_session.commit()

        app = _app(session)

        async def _space_guard(*args, **kwargs):
            if args[2] != SPACE_ID:
                raise HTTPException(status_code=403, detail="cross-space")

        check_permission_mock.side_effect = _space_guard
        cross = await _request(app, "GET", "/api/v1/books/9/sources")
        assert cross.status_code == 403

        check_permission_mock.side_effect = None
        deleted = await _request(app, "DELETE", f"/api/v1/books/1/sources/{source_id}")
        assert deleted.status_code == 200, deleted.text
        missing = await _request(app, "DELETE", f"/api/v1/books/1/sources/{source_id}")
        assert missing.status_code == 404
