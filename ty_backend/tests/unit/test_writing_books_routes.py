"""Unit tests for the M1 /api/v1/books REST surface and RBAC isolation."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    BaseModel,
    Book,
    BookChapter,
    BookChapterSnapshot,
    get_async_session,
)
from app.users import current_active_user

SPACE_ID = 5
USER_1 = UUID("11111111-1111-1111-1111-111111111111")


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)

    def unique(self):
        return self


class _Result:
    def __init__(self, scalars=None, one=None, scalar=None):
        self._scalars = list(scalars or [])
        self._one = one
        self._scalar = scalar

    def scalars(self):
        return _Scalars(self._scalars)

    def one(self):
        if self._one is None:
            raise AssertionError("unexpected aggregate query")
        return self._one

    def scalar(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar

    def first(self):
        return self._scalars[0] if self._scalars else None


class FakeSession:
    next_id = 700

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.pending = []
        self.deleted = []
        self.commits = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)
        self.pending.append(obj)

    async def flush(self):
        for obj in self.pending:
            if isinstance(obj, BaseModel) and getattr(obj, "id", None) is None:
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id
        self.pending.clear()

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.pending.clear()

    async def delete(self, obj):
        self.deleted.append(obj)
        if obj in self.objects:
            self.objects.remove(obj)


def _app(session, user=None):
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: user or SimpleNamespace(
        id=USER_1
    )
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


def _book(**overrides) -> Book:
    values = {
        "id": 1,
        "search_space_id": SPACE_ID,
        "created_by_id": USER_1,
        "title": "测试书稿",
        "subtitle": "副标题",
        "author": "太一",
        "book_type": "nonfiction",
        "language": "zh-CN",
        "status": "planning",
        "description": "简介",
        "target_audience": "研究者",
        "target_word_count": 60000,
        "style_guide": {"tone": "清晰"},
        "source_scope": {},
        "cover_config": {},
        "linked_reader_item_id": None,
        "total_chapters": 2,
        "total_word_count": 12,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    values.update(overrides)
    return Book(**values)


def _chapter(chapter_id: int, **overrides) -> BookChapter:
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
        "outline_brief": "细纲",
        "beat_sheet": [
            {
                "id": "b1",
                "heading": "开场",
                "goal": "提出问题",
                "key_points": [],
                "target_words": 800,
                "required_citations": [],
                "done": False,
            }
        ],
        "content_md": "existing body",
        "summary": None,
        "summary_is_manual": False,
        "citations_json": {},
        "word_count": 2,
        "target_word_count": 3000,
        "content_hash": "hash",
        "version": 3,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    values.update(overrides)
    return BookChapter(**values)


def _snapshot(snapshot_id: int = 7, **overrides) -> BookChapterSnapshot:
    values = {
        "id": snapshot_id,
        "book_id": 1,
        "chapter_id": 1,
        "version": 2,
        "trigger": "manual",
        "label": "旧稿",
        "title": "第 1 章",
        "outline_brief": "旧细纲",
        "content_md": "old body line",
        "word_count": 3,
        "created_by_id": USER_1,
        "created_at": datetime.now(UTC),
    }
    values.update(overrides)
    return BookChapterSnapshot(**values)


@pytest.fixture
def check_permission_mock():
    with patch("app.routes.writing_routes.check_permission", new=AsyncMock()) as check:
        yield check


@pytest.fixture(autouse=True)
def _writing_enabled(monkeypatch, check_permission_mock):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
    yield check_permission_mock


async def test_writing_disabled_returns_503_except_status(monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", False)
    app = _app(FakeSession())

    status = await _request(app, "GET", "/api/v1/books/status")
    assert status.status_code == 200
    body = status.json()
    assert body["enabled"] is False
    assert body["ai_enabled"] is False
    assert body["export_enabled"] is False
    assert "writing_model" in body
    assert body["max_snapshots_per_chapter"] >= 10

    blocked = [
        ("GET", "/api/v1/books/templates", None),
        ("GET", "/api/v1/books", {"search_space_id": SPACE_ID}),
        ("POST", "/api/v1/books", {"title": "x"}),
        ("GET", "/api/v1/books/1", None),
        ("PUT", "/api/v1/books/1", {"title": "x"}),
        ("DELETE", "/api/v1/books/1", None),
        ("GET", "/api/v1/books/1/chapters", None),
        ("POST", "/api/v1/books/1/chapters", {"title": "x"}),
        ("PUT", "/api/v1/books/1/chapters/reorder", {"items": []}),
        ("GET", "/api/v1/books/1/chapters/1", None),
        ("PUT", "/api/v1/books/1/chapters/1", {"title": "x"}),
        ("DELETE", "/api/v1/books/1/chapters/1", None),
        ("GET", "/api/v1/books/1/chapters/1/snapshots", None),
        ("POST", "/api/v1/books/1/chapters/1/snapshots", {}),
        ("GET", "/api/v1/books/1/chapters/1/snapshots/7/diff", None),
        ("POST", "/api/v1/books/1/chapters/1/snapshots/7/restore", None),
    ]
    for method, url, payload in blocked:
        response = await _request(app, method, url, params=payload)
        assert response.status_code == 503, f"{method} {url} -> {response.status_code}"


async def test_list_templates_returns_four_presets():
    response = await _request(_app(FakeSession()), "GET", "/api/v1/books/templates")
    assert response.status_code == 200
    body = response.json()
    assert [template["key"] for template in body] == [
        "nonfiction",
        "technical",
        "academic",
        "fiction",
    ]
    for template in body:
        assert template["default_target_word_count"] > 0
        assert template["enabled_entity_types"]
        assert template["style_guide"]["tone"]
        assert template["initial_chapters"]


async def test_books_crud_and_space_rbac_isolation(check_permission_mock):
    session = FakeSession(results=[_Result(one=(4, 0))])
    app = _app(session)

    created = await _request(
        app,
        "POST",
        "/api/v1/books",
        json={
            "search_space_id": SPACE_ID,
            "title": "研究方法论",
            "book_type": "nonfiction",
            "target_audience": "研究生",
            "initialize_from_template": True,
        },
    )
    assert created.status_code == 201, created.text
    created_body = created.json()
    book_id = created_body["id"]
    assert created_body["total_chapters"] == 4
    assert created_body["search_space_id"] == SPACE_ID
    assert created_body["style_guide"]["citation_style"]
    book = next(obj for obj in session.objects if isinstance(obj, Book))

    listed = await _request(
        _app(FakeSession(results=[_Result(scalar=1), _Result(scalars=[book])])),
        "GET",
        "/api/v1/books",
        params={"search_space_id": SPACE_ID},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == book_id

    fetched = await _request(
        _app(FakeSession(results=[_Result(scalar=book)])),
        "GET",
        f"/api/v1/books/{book_id}",
    )
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "研究方法论"

    updated = await _request(
        _app(FakeSession(results=[_Result(scalar=book)])),
        "PUT",
        f"/api/v1/books/{book_id}",
        json={"title": "研究方法论-修订版", "status": "drafting"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "研究方法论-修订版"
    assert updated.json()["status"] == "drafting"

    delete_session = FakeSession(results=[_Result(scalar=book)])
    deleted = await _request(_app(delete_session), "DELETE", f"/api/v1/books/{book_id}")
    assert deleted.status_code == 200
    assert deleted.json()["book_id"] == book_id
    assert book in delete_session.deleted

    check_permission_mock.side_effect = HTTPException(
        status_code=403, detail="no access"
    )
    denied = await _request(
        _app(FakeSession(results=[_Result(scalar=book)])),
        "GET",
        "/api/v1/books",
        params={"search_space_id": SPACE_ID},
    )
    assert denied.status_code == 403
    check_permission_mock.side_effect = None

    async def _guard(*args, **kwargs):
        if args[2] != SPACE_ID:
            raise HTTPException(status_code=403, detail="cross-space")

    check_permission_mock.side_effect = _guard
    foreign = _book(id=9, search_space_id=99)
    cross = await _request(
        _app(FakeSession(results=[_Result(scalar=foreign)])),
        "GET",
        "/api/v1/books/9",
    )
    assert cross.status_code == 403
    check_permission_mock.side_effect = None


async def test_chapters_crud_reorder_and_version_conflict_409():
    book = _book()
    chapter_one = _chapter(1, chapter_key="ch-01", order_index=0)
    chapter_two = _chapter(2, chapter_key="ch-02", order_index=1)

    created = await _request(
        _app(
            FakeSession(
                results=[
                    _Result(scalar=book),
                    _Result(scalars=[chapter_one]),
                    _Result(one=(2, 2)),
                ]
            )
        ),
        "POST",
        f"/api/v1/books/{book.id}/chapters",
        json={"title": "新的一章", "node_kind": "chapter"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["chapter_key"] == "ch-02"

    blank_title = await _request(
        _app(FakeSession(results=[_Result(scalar=book)])),
        "POST",
        f"/api/v1/books/{book.id}/chapters",
        json={"title": "   ", "node_kind": "chapter"},
    )
    assert blank_title.status_code == 400, blank_title.text

    fetched = await _request(
        _app(FakeSession(results=[_Result(scalar=book), _Result(scalar=chapter_one)])),
        "GET",
        f"/api/v1/books/{book.id}/chapters/1",
    )
    assert fetched.status_code == 200
    assert fetched.json()["content_md"] == "existing body"
    assert fetched.json()["beat_sheet"][0]["heading"] == "开场"

    outline = await _request(
        _app(
            FakeSession(
                results=[
                    _Result(scalar=book),
                    _Result(scalars=[chapter_one, chapter_two]),
                ]
            )
        ),
        "GET",
        f"/api/v1/books/{book.id}/chapters",
    )
    assert outline.status_code == 200
    assert [node["chapter_key"] for node in outline.json()] == ["ch-01", "ch-02"]
    assert "content_md" not in outline.json()[0]

    reordered = await _request(
        _app(
            FakeSession(
                results=[
                    _Result(scalar=book),
                    _Result(scalars=[chapter_one, chapter_two]),
                ]
            )
        ),
        "PUT",
        f"/api/v1/books/{book.id}/chapters/reorder",
        json={
            "items": [
                {"id": 2, "parent_id": None},
                {"id": 1, "parent_id": 2},
            ]
        },
    )
    assert reordered.status_code == 200, reordered.text
    reordered_tree = reordered.json()
    assert len(reordered_tree) == 1
    assert reordered_tree[0]["id"] == 2
    assert reordered_tree[0]["level"] == 1
    assert [child["id"] for child in reordered_tree[0]["children"]] == [1]
    assert reordered_tree[0]["children"][0]["level"] == 2

    conflict = await _request(
        _app(FakeSession(results=[_Result(scalar=book), _Result(scalar=chapter_one)])),
        "PUT",
        f"/api/v1/books/{book.id}/chapters/1",
        json={"expected_version": chapter_one.version - 1, "content_md": "覆盖"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["current_version"] == chapter_one.version
    assert chapter_one.content_md == "existing body"

    missing = await _request(
        _app(FakeSession(results=[_Result(scalar=book), _Result(scalar=None)])),
        "GET",
        f"/api/v1/books/{book.id}/chapters/999",
    )
    assert missing.status_code == 404


async def test_snapshots_list_create_diff_and_restore():
    book = _book()
    chapter = _chapter(1, content_md="current body line")
    snapshot = _snapshot(7, chapter_id=1)

    listed = await _request(
        _app(
            FakeSession(
                results=[
                    _Result(scalar=book),
                    _Result(scalar=chapter),
                    _Result(scalars=[snapshot]),
                ]
            )
        ),
        "GET",
        "/api/v1/books/1/chapters/1/snapshots",
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["trigger"] == "manual"
    assert listed.json()[0]["word_count"] == 3

    create_session = FakeSession(
        results=[_Result(scalar=book), _Result(scalar=chapter), _Result(scalars=[])]
    )
    created = await _request(
        _app(create_session),
        "POST",
        "/api/v1/books/1/chapters/1/snapshots",
        json={"label": "手动存档"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["trigger"] == "manual"
    assert created.json()["label"] == "手动存档"
    assert [
        obj for obj in create_session.objects if isinstance(obj, BookChapterSnapshot)
    ]

    diff = await _request(
        _app(
            FakeSession(
                results=[
                    _Result(scalar=book),
                    _Result(scalar=chapter),
                    _Result(scalar=snapshot),
                ]
            )
        ),
        "GET",
        "/api/v1/books/1/chapters/1/snapshots/7/diff",
    )
    assert diff.status_code == 200, diff.text
    diff_body = diff.json()
    assert diff_body["snapshot_id"] == 7
    assert diff_body["added_lines"] >= 1
    assert diff_body["removed_lines"] >= 1
    assert (
        diff_body["word_delta"]
        == diff_body["new_word_count"] - diff_body["old_word_count"]
    )
    assert any(line["op"] == "insert" for line in diff_body["lines"])
    assert any(line["op"] == "delete" for line in diff_body["lines"])

    restore_session = FakeSession(
        results=[
            _Result(scalar=book),
            _Result(scalar=chapter),
            _Result(scalar=snapshot),
            _Result(one=(1, 3)),
        ]
    )
    version_before_restore = chapter.version
    restored = await _request(
        _app(restore_session),
        "POST",
        "/api/v1/books/1/chapters/1/snapshots/7/restore",
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["snapshot_id"] == 7
    assert body["chapter"]["content_md"] == "old body line"
    assert body["chapter"]["version"] == version_before_restore + 1
    guards = [
        obj
        for obj in restore_session.objects
        if isinstance(obj, BookChapterSnapshot) and obj.trigger == "pre_rollback"
    ]
    assert len(guards) == 1
    assert guards[0].content_md == "current body line"
