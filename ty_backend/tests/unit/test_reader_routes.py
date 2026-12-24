"""Unit tests for Reader REST API, async parsing and ZenKB progress hydration."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    ReadingProgress,
    get_async_session,
)
from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter
from app.users import current_active_user

SPACE_ID = 5
USER_1 = UUID("11111111-1111-1111-1111-111111111111")
USER_2 = UUID("22222222-2222-2222-2222-222222222222")
COL_1 = "33333333-3333-3333-3333-333333333333"
COL_2 = "44444444-4444-4444-4444-444444444444"
DOC_1 = "55555555-5555-5555-5555-555555555555"
REV_1 = "66666666-6666-6666-6666-666666666666"


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)

    def unique(self):
        return self

    def scalar_one_or_none(self):
        return self.first()


class _Result:
    def __init__(self, scalars=None, rows=None, scalar=None):
        self._scalars = list(scalars or [])
        self._rows = list(rows or [])
        self._scalar = scalar

    def scalars(self):
        return _Scalars(self._scalars)

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar


class FakeSession:
    next_id = 1000

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.pending = []
        self.commits = 0
        self.rollbacks = 0
        self.deleted = []

    async def execute(self, statement):
        self.statements.append(statement)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)
        self.pending.append(obj)

    def add_all(self, objs):
        for obj in objs:
            self.objects.append(obj)
            self.pending.append(obj)

    async def flush(self):
        for obj in self.pending:
            if getattr(obj, "id", None) is None and isinstance(
                obj, ReaderItem | ReaderChapter | ReaderBlock | ReadingProgress
            ):
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id
        self.pending.clear()

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.pending.clear()
        self.rollbacks += 1

    async def delete(self, obj):
        self.deleted.append(obj)


def _book(
    *,
    title="Test Book",
    kind="article",
    format="markdown",
    chapters=None,
):
    if chapters is None:
        chapters = [
            ParsedChapter(
                "ch-1",
                "Chapter One",
                1,
                None,
                {"start_line": 1},
                [ParsedBlock("paragraph", "Hello reader.", {"start_line": 2})],
            )
        ]
    return ParsedBook(
        title=title,
        kind=kind,
        format=format,
        source_lang="en",
        author="Author",
        chapters=chapters,
    )


def _reader_app(session, user=None, dispatcher=None):
    from app.infrastructure.tasks.dispatcher import get_task_dispatcher
    from app.routes.reader_routes import reader_router

    app = FastAPI()
    app.include_router(reader_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: user or SimpleNamespace(
        id=USER_1
    )
    if dispatcher is not None:
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    return app


def _item(**overrides):
    values = {
        "id": 10,
        "search_space_id": SPACE_ID,
        "source_type": "uploaded_book",
        "source_id": "src-10",
        "title": "Reader Item",
        "author": "Author",
        "kind": "book",
        "format": "epub",
        "source_lang": "en",
        "parse_status": "ready",
        "parse_error": None,
        "total_chapters": 2,
        "total_blocks": 2,
        "item_metadata": {},
        "source_revision_id": REV_1,
        "created_at": None,
        "updated_at": None,
    }
    values.update(overrides)
    return ReaderItem(**values)


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


@pytest.fixture(autouse=True)
def _reader_enabled(monkeypatch):
    monkeypatch.setattr(config, "READER_ENABLED", True)
    with patch("app.routes.reader_routes.check_permission", new=AsyncMock()) as check:
        yield check


async def test_reader_disabled_returns_503(monkeypatch):
    monkeypatch.setattr(config, "READER_ENABLED", False)
    session = FakeSession()
    app = _reader_app(session)
    response = await _request(
        app, "GET", "/api/v1/reader/items", params={"search_space_id": SPACE_ID}
    )
    assert response.status_code == 503


async def test_open_local_document_creates_ready_item_then_is_idempotent(monkeypatch):
    doc = SimpleNamespace(
        id=12, title="Local Full Doc", content_hash="local-hash", chunks=[]
    )
    session = FakeSession(results=[_Result(scalars=[None]), _Result(scalars=[doc])])
    app = _reader_app(session)
    parsed = _book(title="Local Full Doc")
    parse = MagicMock(return_value=parsed)
    monkeypatch.setattr("app.routes.reader_routes.parse_local_document", parse)

    response = await _request(
        app,
        "POST",
        "/api/v1/reader/open",
        json={
            "search_space_id": SPACE_ID,
            "source_type": "local",
            "source_id": "12",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["parse_status"] == "ready"
    item_id = body["item_id"]
    item = next(obj for obj in session.objects if isinstance(obj, ReaderItem))
    assert item.source_type == "local_document"
    assert item.parse_status == "ready"
    assert item.total_chapters == 1
    parse.assert_called_once_with(doc)

    second_session = FakeSession(results=[_Result(scalars=[item])])
    second_app = _reader_app(second_session)
    second = await _request(
        second_app,
        "POST",
        "/api/v1/reader/open",
        json={
            "search_space_id": SPACE_ID,
            "source_type": "local",
            "source_id": "12",
        },
    )
    assert second.status_code == 200
    assert second.json()["item_id"] == item_id
    assert second.json()["parse_status"] == "ready"
    assert parse.call_count == 1


async def test_open_zenkb_checks_scope_parses_and_resolves_page(monkeypatch):
    from app.services.zenkb_client import ZenKBStatusSnapshot

    snapshot = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.2",
        collections=(),
        reason="ok",
        supports_documents_list=True,
    )
    fake_client = MagicMock()
    fake_client.refresh_status = AsyncMock(return_value=snapshot)
    fake_client.get_document_metadata = AsyncMock(
        return_value={
            "document_id": DOC_1,
            "revision_id": REV_1,
            "collection_id": COL_1,
            "title": "ZenKB Book",
            "source_kind": "book",
            "page_count": 30,
        }
    )
    space = SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])
    session = FakeSession(results=[_Result(scalars=[None]), _Result(scalars=[space])])
    app = _reader_app(session)
    parsed = _book(
        title="ZenKB Book",
        kind="book",
        format="zenkb_text",
        chapters=[
            ParsedChapter(
                "ch-1",
                "First",
                1,
                None,
                {"page_start": 1, "page_end": 5},
                [ParsedBlock("paragraph", "Start", {"page_start": 1, "page_end": 1})],
            ),
            ParsedChapter(
                "ch-2",
                "Target",
                1,
                None,
                {"page_start": 12, "page_end": 15},
                [
                    ParsedBlock(
                        "paragraph", "At page 12", {"page_start": 12, "page_end": 12}
                    )
                ],
            ),
        ],
    )
    parse = AsyncMock(return_value=parsed)
    monkeypatch.setattr("app.routes.reader_routes.parse_zenkb_document", parse)
    scope = SimpleNamespace(
        enabled=True,
        allowed_ids=[COL_1],
        allowed_collections=snapshot.collections,
    )
    monkeypatch.setattr(config, "ZENKB_ENABLED", True)
    monkeypatch.setattr(
        "app.routes.reader_routes.get_zenkb_client", lambda: fake_client
    )
    monkeypatch.setattr(
        "app.routes.reader_routes.resolve_space_zenkb_scope", lambda **kwargs: scope
    )
    resolve_position = AsyncMock(return_value=(2, 20))
    monkeypatch.setattr(
        "app.routes.reader_routes.resolve_reader_position", resolve_position
    )

    response = await _request(
        app,
        "POST",
        "/api/v1/reader/open",
        json={
            "search_space_id": SPACE_ID,
            "source_type": "zenkb",
            "source_id": DOC_1,
            "revision_id": REV_1,
            "page": 12,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["parse_status"] == "ready"
    assert body["initial_chapter_id"] == 2
    assert body["initial_block_id"] == 20
    parse.assert_awaited_once()
    assert parse.await_args.kwargs["document_id"] == DOC_1
    assert parse.await_args.kwargs["revision_id"] == REV_1
    resolve_position.assert_awaited_once()
    assert resolve_position.await_args.kwargs["page"] == 12
    item = next(obj for obj in session.objects if isinstance(obj, ReaderItem))
    assert item.source_collection_id == COL_1
    assert item.source_revision_id == REV_1
    assert item.kind == "book"


async def test_open_zenkb_rejects_out_of_scope_collection(monkeypatch):
    from app.services.zenkb_client import ZenKBStatusSnapshot

    snapshot = ZenKBStatusSnapshot(ready=True, contract_version="3.2", collections=())
    fake_client = MagicMock()
    fake_client.refresh_status = AsyncMock(return_value=snapshot)
    fake_client.get_document_metadata = AsyncMock(
        return_value={
            "document_id": DOC_1,
            "revision_id": REV_1,
            "collection_id": COL_2,
            "title": "Forbidden",
        }
    )
    space = SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])
    session = FakeSession(results=[_Result(scalars=[None]), _Result(scalars=[space])])
    app = _reader_app(session)
    parse = AsyncMock()
    monkeypatch.setattr("app.routes.reader_routes.parse_zenkb_document", parse)
    monkeypatch.setattr(config, "ZENKB_ENABLED", True)
    monkeypatch.setattr(
        "app.routes.reader_routes.get_zenkb_client", lambda: fake_client
    )
    monkeypatch.setattr(
        "app.routes.reader_routes.resolve_space_zenkb_scope",
        lambda **kwargs: SimpleNamespace(
            enabled=True, allowed_ids=[COL_1], allowed_collections=()
        ),
    )
    response = await _request(
        app,
        "POST",
        "/api/v1/reader/open",
        json={
            "search_space_id": SPACE_ID,
            "source_type": "zenkb",
            "source_id": DOC_1,
            "revision_id": REV_1,
        },
    )
    assert response.status_code == 403
    parse.assert_not_awaited()


async def test_import_file_validates_extension_size_sync_and_async(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(config, "READER_MAX_UPLOAD_MB", 1)
    monkeypatch.setattr(config, "READER_ASYNC_PARSE_THRESHOLD_BYTES", 100_000)
    monkeypatch.setattr(config, "APP_PROFILE", "local")
    app = _reader_app(FakeSession())

    bad = await _request(
        app,
        "POST",
        "/api/v1/reader/import/file",
        files={"file": ("malware.exe", b"MZ-not-allowed", "application/octet-stream")},
        data={"search_space_id": str(SPACE_ID)},
    )
    assert bad.status_code == 400

    too_big = await _request(
        app,
        "POST",
        "/api/v1/reader/import/file",
        files={"file": ("huge.md", b"a" * (1024 * 1024 + 1), "text/markdown")},
        data={"search_space_id": str(SPACE_ID)},
    )
    assert too_big.status_code == 413

    parse_upload = MagicMock(return_value=_book(title="Small Markdown"))
    monkeypatch.setattr("app.routes.reader_routes.parse_uploaded_file", parse_upload)
    for filename, content, parsed in [
        ("small.md", b"# Small\n\nHello", _book(title="Small Markdown")),
        (
            "small.epub",
            b"PK-epub-placeholder",
            _book(title="Small EPUB", kind="book", format="epub"),
        ),
    ]:
        parse_upload.return_value = parsed
        session = FakeSession(results=[_Result(scalars=[None])])
        response = await _request(
            _reader_app(session),
            "POST",
            "/api/v1/reader/import/file",
            files={"file": (filename, content, "application/octet-stream")},
            data={"search_space_id": str(SPACE_ID)},
        )
        assert response.status_code == 200, response.text
        assert response.json()["parse_status"] == "ready"
        assert any(isinstance(obj, ReaderItem) for obj in session.objects)

    monkeypatch.setattr(
        "app.infrastructure.tasks.namespace.runtime_task_namespace",
        lambda: SimpleNamespace(file_root=tmp_path, instance_id="unit-local"),
    )
    monkeypatch.setattr(
        "app.services.local_document_write.current_instance_id",
        AsyncMock(return_value="unit-local"),
    )
    dispatcher = SimpleNamespace(
        submit=AsyncMock(return_value="unit-task-id"), revoke=AsyncMock()
    )
    large_session = FakeSession(results=[_Result(scalars=[None])])
    large = await _request(
        _reader_app(large_session, dispatcher=dispatcher),
        "POST",
        "/api/v1/reader/import/file",
        files={"file": ("large.pdf", b"x" * 100_001, "application/pdf")},
        data={"search_space_id": str(SPACE_ID)},
    )
    assert large.status_code == 200, large.text
    assert large.json()["parse_status"] == "parsing"
    dispatcher.submit.assert_awaited_once()
    name, task_args, task_kwargs = dispatcher.submit.await_args.args
    task_id = dispatcher.submit.await_args.kwargs["task_id"]
    assert name == "parse_reader_item_task"
    assert task_args[0] == large.json()["item_id"]
    assert task_args[2] == "pdf"
    assert task_args[1].startswith("reader-imports/")
    assert task_kwargs["instance_id"] == "unit-local"
    assert task_kwargs["request_id"]
    assert task_id
    temp_path = tmp_path / task_args[1]
    assert temp_path.exists()
    temp_path.unlink(missing_ok=True)


async def test_import_url_success_and_ssrf_rejection(monkeypatch):
    url = "https://example.com/public/article"
    validate = MagicMock(return_value=url)
    parse_web = AsyncMock(return_value=_book(title="Web Article", format="html"))
    monkeypatch.setattr("app.routes.reader_routes._validate_public_http_url", validate)
    monkeypatch.setattr("app.routes.reader_routes.parse_web_article", parse_web)
    session = FakeSession(results=[_Result(scalars=[None])])
    response = await _request(
        _reader_app(session),
        "POST",
        "/api/v1/reader/import/url",
        json={"search_space_id": SPACE_ID, "url": url},
    )
    assert response.status_code == 200, response.text
    assert response.json()["parse_status"] == "ready"
    parse_web.assert_awaited_once_with(url)
    item = next(obj for obj in session.objects if isinstance(obj, ReaderItem))
    assert item.kind == "article"
    assert item.format == "html"
    assert item.source_type == "web_url"

    blocked_parse = AsyncMock()
    monkeypatch.setattr(
        "app.routes.reader_routes._validate_public_http_url",
        MagicMock(side_effect=ValueError("private address")),
    )
    monkeypatch.setattr("app.routes.reader_routes.parse_web_article", blocked_parse)
    blocked = await _request(
        _reader_app(FakeSession()),
        "POST",
        "/api/v1/reader/import/url",
        json={"search_space_id": SPACE_ID, "url": "http://127.0.0.1:8000"},
    )
    assert blocked.status_code == 400
    blocked_parse.assert_not_awaited()


async def test_toc_and_chapter_blocks_return_nested_tree_order_and_navigation():
    item = _item()
    root_one = ReaderChapter(
        id=1,
        reader_item_id=10,
        parent_id=None,
        chapter_key="ch-1",
        order_index=0,
        level=1,
        title="Chapter One",
        block_count=1,
        char_count=10,
    )
    child = ReaderChapter(
        id=2,
        reader_item_id=10,
        parent_id=1,
        chapter_key="ch-2",
        order_index=1,
        level=2,
        title="Section 1.1",
        block_count=2,
        char_count=25,
    )
    root_two = ReaderChapter(
        id=3,
        reader_item_id=10,
        parent_id=None,
        chapter_key="ch-3",
        order_index=2,
        level=1,
        title="Chapter Two",
        block_count=0,
        char_count=0,
    )
    chapters = [root_one, child, root_two]
    toc_session = FakeSession(
        results=[_Result(scalars=[item]), _Result(scalars=chapters)]
    )
    toc_response = await _request(
        _reader_app(toc_session), "GET", "/api/v1/reader/items/10/toc"
    )
    assert toc_response.status_code == 200, toc_response.text
    toc = toc_response.json()
    assert toc["item_id"] == 10
    assert len(toc["chapters"]) == 2
    assert toc["chapters"][0]["title"] == "Chapter One"
    assert toc["chapters"][0]["children"][0]["title"] == "Section 1.1"
    assert toc["chapters"][1]["title"] == "Chapter Two"

    block_one = ReaderBlock(
        id=20,
        reader_item_id=10,
        chapter_id=2,
        order_index=0,
        block_type="paragraph",
        source_text="First ordered block.",
        content_hash="a" * 64,
        locator={"page_start": 2, "page_end": 2},
        translatable=True,
    )
    block_two = ReaderBlock(
        id=21,
        reader_item_id=10,
        chapter_id=2,
        order_index=1,
        block_type="math",
        source_text="$$x^2$$",
        content_hash="b" * 64,
        locator={"page_start": 2, "page_end": 2},
        translatable=False,
    )
    blocks_session = FakeSession(
        results=[
            _Result(scalars=[item]),
            _Result(scalars=chapters),
            _Result(scalars=[block_one, block_two]),
        ]
    )
    blocks_response = await _request(
        _reader_app(blocks_session),
        "GET",
        "/api/v1/reader/items/10/chapters/2/blocks",
    )
    assert blocks_response.status_code == 200, blocks_response.text
    payload = blocks_response.json()
    assert [block["id"] for block in payload["blocks"]] == [20, 21]
    assert payload["blocks"][1]["translatable"] is False
    assert payload["prev_chapter_id"] == 1
    assert payload["next_chapter_id"] == 3


async def test_progress_get_put_is_persisted_per_user():
    item = _item()
    get_session = FakeSession(
        results=[_Result(scalars=[item]), _Result(scalars=[None])]
    )
    initial = await _request(
        _reader_app(get_session, user=SimpleNamespace(id=USER_1)),
        "GET",
        "/api/v1/reader/items/10/progress",
    )
    assert initial.status_code == 200, initial.text
    assert initial.json()["progress_percent"] == 0.0
    assert initial.json()["bookmarks"] == []

    put_chapter = ReaderChapter(
        id=2,
        reader_item_id=10,
        parent_id=None,
        chapter_key="ch-2",
        order_index=1,
        level=1,
        title="Chapter Two",
        locator=None,
        block_count=1,
        char_count=10,
    )
    put_block = ReaderBlock(
        id=20,
        reader_item_id=10,
        chapter_id=2,
        order_index=0,
        block_type="paragraph",
        source_text="Body",
        content_hash="h" * 64,
        locator=None,
        translatable=True,
    )
    put_session = FakeSession(
        results=[
            _Result(scalars=[item]),
            _Result(scalars=[None]),
            _Result(scalars=[put_chapter]),
            _Result(scalars=[put_block]),
        ]
    )
    update = await _request(
        _reader_app(put_session, user=SimpleNamespace(id=USER_1)),
        "PUT",
        "/api/v1/reader/items/10/progress",
        json={
            "last_chapter_id": 2,
            "last_block_id": 20,
            "progress_percent": 37.5,
            "bookmarks": [
                {
                    "chapter_id": 2,
                    "block_id": 20,
                    "label": "Important",
                    "note": "",
                    "created_at": "2026-12-22T10:00:00Z",
                }
            ],
            "view_prefs": {"font_size": "L", "mode": "original"},
        },
    )
    assert update.status_code == 200, update.text
    updated = update.json()
    assert updated["last_chapter_id"] == 2
    assert updated["last_block_id"] == 20
    assert updated["progress_percent"] == 37.5
    assert updated["bookmarks"][0]["label"] == "Important"
    assert updated["view_prefs"]["font_size"] == "L"
    progress = next(
        obj for obj in put_session.objects if isinstance(obj, ReadingProgress)
    )
    assert progress.user_id == USER_1
    assert progress.reader_item_id == 10
    assert put_session.commits == 1

    other_user_progress = ReadingProgress(
        id=900,
        user_id=USER_2,
        reader_item_id=10,
        last_chapter_id=1,
        last_block_id=5,
        progress_percent=12.0,
        bookmarks=[],
        view_prefs={},
        last_read_at=None,
    )
    other_session = FakeSession(
        results=[_Result(scalars=[item]), _Result(scalars=[other_user_progress])]
    )
    other = await _request(
        _reader_app(other_session, user=SimpleNamespace(id=USER_2)),
        "GET",
        "/api/v1/reader/items/10/progress",
    )
    assert other.status_code == 200
    assert other.json()["progress_percent"] == 12.0


async def test_progress_put_rejects_foreign_chapter_or_block():
    item = _item()
    bad_chapter_session = FakeSession(
        results=[
            _Result(scalars=[item]),
            _Result(scalars=[None]),
            _Result(scalars=[None]),
        ]
    )
    bad_chapter = await _request(
        _reader_app(bad_chapter_session, user=SimpleNamespace(id=USER_1)),
        "PUT",
        "/api/v1/reader/items/10/progress",
        json={"last_chapter_id": 999},
    )
    assert bad_chapter.status_code == 400
    assert bad_chapter_session.commits == 0

    chapter = ReaderChapter(
        id=2,
        reader_item_id=10,
        parent_id=None,
        chapter_key="ch-2",
        order_index=1,
        level=1,
        title="Chapter Two",
        locator=None,
        block_count=1,
        char_count=10,
    )
    mismatched_block = ReaderBlock(
        id=20,
        reader_item_id=10,
        chapter_id=3,
        order_index=0,
        block_type="paragraph",
        source_text="Body",
        content_hash="h" * 64,
        locator=None,
        translatable=True,
    )
    mismatch_session = FakeSession(
        results=[
            _Result(scalars=[item]),
            _Result(scalars=[None]),
            _Result(scalars=[chapter]),
            _Result(scalars=[mismatched_block]),
        ]
    )
    mismatch = await _request(
        _reader_app(mismatch_session, user=SimpleNamespace(id=USER_1)),
        "PUT",
        "/api/v1/reader/items/10/progress",
        json={"last_chapter_id": 2, "last_block_id": 20},
    )
    assert mismatch.status_code == 400
    assert mismatch_session.commits == 0


async def test_chapter_blocks_ignores_stale_content_hash_translation():
    from app.db import BlockTranslation

    item = _item()
    chapter = ReaderChapter(
        id=2,
        reader_item_id=10,
        parent_id=None,
        chapter_key="ch-2",
        order_index=0,
        level=1,
        title="Chapter Two",
        locator=None,
        block_count=1,
        char_count=10,
    )
    block = ReaderBlock(
        id=20,
        reader_item_id=10,
        chapter_id=2,
        order_index=0,
        block_type="paragraph",
        source_text="Updated body",
        content_hash="b" * 64,
        locator=None,
        translatable=True,
    )
    stale_translation = BlockTranslation(
        id=501,
        block_id=20,
        reader_item_id=10,
        chapter_id=2,
        content_hash="a" * 64,
        target_lang="zh-CN",
        style="standard",
        translated_text="旧译文",
        provider="openai_compatible",
        model_name="qwen",
        is_user_edited=False,
    )
    session = FakeSession(
        results=[
            _Result(scalars=[item]),
            _Result(scalars=[chapter]),
            _Result(scalars=[block]),
            _Result(scalars=[stale_translation]),
        ]
    )
    response = await _request(
        _reader_app(session),
        "GET",
        "/api/v1/reader/items/10/chapters/2/blocks",
        params={"target_lang": "zh-CN", "style": "standard"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["blocks"][0]["translation"] is None


async def test_import_url_schedules_kb_indexing_when_requested(monkeypatch):
    monkeypatch.setattr(config, "APP_PROFILE", "server")
    session = FakeSession(results=[_Result(scalars=[None])])
    parsed = _book(title="Web Article", format="html")
    dispatcher = SimpleNamespace(
        submit=AsyncMock(return_value="index-task"), revoke=AsyncMock()
    )
    with (
        patch(
            "app.routes.reader_routes._validate_public_http_url",
            return_value="https://example.com/post",
        ),
        patch(
            "app.routes.reader_routes.parse_web_article",
            new=AsyncMock(return_value=parsed),
        ),
    ):
        response = await _request(
            _reader_app(session, dispatcher=dispatcher),
            "POST",
            "/api/v1/reader/import/url",
            json={
                "search_space_id": SPACE_ID,
                "url": "https://example.com/post",
                "also_index_to_kb": True,
            },
        )
    assert response.status_code == 200, response.text
    dispatcher.submit.assert_awaited_once()
    name, task_args, task_kwargs = dispatcher.submit.await_args.args
    task_id = dispatcher.submit.await_args.kwargs["task_id"]
    assert name == "process_file_upload"
    assert task_kwargs == {}
    assert task_id
    queued_path = Path(task_args[0])
    assert queued_path.exists()
    assert queued_path.suffix == ".md"
    queued_path.unlink(missing_ok=True)


async def test_list_reader_items_pushes_count_offset_limit_to_sql():
    item = _item(id=42, title="Paginated Book")
    session = FakeSession(
        results=[
            _Result(scalar=15),
            _Result(scalars=[item]),
            _Result(scalars=[]),
        ]
    )
    response = await _request(
        _reader_app(session),
        "GET",
        "/api/v1/reader/items",
        params={"search_space_id": SPACE_ID, "offset": 5, "limit": 10},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 15
    assert [entry["id"] for entry in body["items"]] == [42]
    count_sql = str(session.statements[0]).lower()
    page_sql = str(session.statements[1]).lower()
    assert "count(" in count_sql
    assert "limit" in page_sql and "offset" in page_sql


async def test_zenkb_documents_hydrates_reader_id_and_progress_in_real_time(
    monkeypatch,
):
    from app.routes.zenkb_routes import (
        clear_zenkb_documents_cache,
        router as zenkb_router,
    )
    from app.services.zenkb_client import (
        ZenKBCollection,
        ZenKBStatusSnapshot,
    )

    clear_zenkb_documents_cache()
    snapshot = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.2",
        collections=(ZenKBCollection(id=COL_1, title="Engineering"),),
        reason="ok",
        supports_documents_list=True,
    )
    fake_client = AsyncMock()
    fake_client.refresh_status.return_value = snapshot
    fake_client.list_documents.return_value = {
        "items": [
            {
                "document_id": DOC_1,
                "revision_id": REV_1,
                "collection_id": COL_1,
                "title": "Opened ZenKB Book",
                "media_type": "application/pdf",
                "page_count": 40,
                "tags": [],
            }
        ],
        "next_cursor": None,
        "total": 1,
    }
    space = SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])
    first_session = FakeSession(
        results=[
            _Result(scalars=[space]),
            _Result(rows=[(77, DOC_1, 42.5)]),
        ]
    )
    second_session = FakeSession(
        results=[
            _Result(scalars=[space]),
            _Result(rows=[(77, DOC_1, 58.0)]),
        ]
    )
    app = FastAPI()
    app.include_router(zenkb_router, prefix="/api/v1")
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_1)
    app.dependency_overrides[get_async_session] = lambda: first_session
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=fake_client),
    ):
        first = await _request(
            app,
            "GET",
            "/api/v1/zenkb/documents",
            params={"search_space_id": SPACE_ID},
        )
        assert first.status_code == 200, first.text
        row = first.json()["items"][0]
        assert row["reader_item_id"] == 77
        assert row["reading_progress_percent"] == 42.5

        # Raw upstream list remains cached; progress hydration runs again.
        app.dependency_overrides[get_async_session] = lambda: second_session
        second = await _request(
            app,
            "GET",
            "/api/v1/zenkb/documents",
            params={"search_space_id": SPACE_ID},
        )
        assert second.status_code == 200, second.text
        assert second.json()["items"][0]["reader_item_id"] == 77
        assert second.json()["items"][0]["reading_progress_percent"] == 58.0
        assert fake_client.list_documents.await_count == 1
    clear_zenkb_documents_cache()


async def test_delete_reader_item_checks_permission_and_deletes(_reader_enabled):
    item = _item(id=55)
    session = FakeSession(results=[_Result(scalars=[item])])
    response = await _request(_reader_app(session), "DELETE", "/api/v1/reader/items/55")
    assert response.status_code == 200, response.text
    assert response.json()["item_id"] == 55
    assert session.deleted == [item]
    assert session.commits == 1
    assert _reader_enabled.await_count == 1


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback):
        return False


async def test_reader_celery_task_persists_success_failure_and_deletes_file(
    tmp_path, monkeypatch
):
    from app.tasks.celery_tasks import reader_tasks

    monkeypatch.setattr(config, "APP_PROFILE", "server")
    success_path = tmp_path / "large.md"
    success_path.write_text("# Large\n\ncontent", encoding="utf-8")
    item = _item(id=88, title="Large Book", parse_status="parsing", parse_error="old")
    session = FakeSession(results=[_Result(scalars=[item])])
    monkeypatch.setattr(
        reader_tasks,
        "get_celery_session_maker",
        lambda: (lambda: _SessionContext(session)),
    )
    parse = MagicMock(return_value=_book(title="Parsed Large Book"))
    monkeypatch.setattr(reader_tasks, "parse_uploaded_file", parse)

    ok = await reader_tasks._parse_reader_item_async(88, str(success_path), "markdown")
    assert ok is True
    assert item.parse_status == "ready"
    assert item.parse_error is None
    assert item.total_chapters == 1
    assert not success_path.exists()
    parse.assert_called_once()

    failure_path = tmp_path / "broken.pdf"
    failure_path.write_bytes(b"not a real pdf")
    failed_item = _item(id=89, title="Broken", parse_status="parsing")
    failed_session = FakeSession(results=[_Result(scalars=[failed_item])])
    monkeypatch.setattr(
        reader_tasks,
        "get_celery_session_maker",
        lambda: (lambda: _SessionContext(failed_session)),
    )
    monkeypatch.setattr(
        reader_tasks,
        "parse_uploaded_file",
        MagicMock(side_effect=RuntimeError("bad pdf")),
    )
    ok = await reader_tasks._parse_reader_item_async(89, str(failure_path), "pdf")
    assert ok is False
    assert failed_item.parse_status == "failed"
    assert failed_item.parse_error == "bad pdf"
    assert not failure_path.exists()
