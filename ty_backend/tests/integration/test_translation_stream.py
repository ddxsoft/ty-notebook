"""Integration-style route tests for SSE translation, hydration, and glossary API."""

from __future__ import annotations

import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.config import config
from app.db import (
    BlockTranslation,
    Permission,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    get_async_session,
)
from app.users import current_active_user

USER_1 = UUID("11111111-1111-1111-1111-111111111111")
SPACE_ID = 5


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)


class _Result:
    def __init__(self, scalars=None, rows=None):
        self._scalars = list(scalars or [])
        self._rows = list(rows or [])

    def scalars(self):
        return _Scalars(self._scalars)

    def all(self):
        return list(self._rows)


class FakeSession:
    next_id = 1000

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.deleted = []
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)

    async def flush(self):
        self.flushes += 1
        for obj in self.objects:
            if getattr(obj, "id", None) is None and isinstance(
                obj, ReaderGlossaryTerm | BlockTranslation
            ):
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def delete(self, obj):
        self.deleted.append(obj)


class FakeProvider:
    provider_name = "openai_compatible"
    model_name = "qwen2.5:14b"
    placeholder_mode = "llm"

    def __init__(self, chunks=("机器", "译文。")):
        self.chunks = list(chunks)
        self.stream_calls = 0
        self.once_calls = 0
        self.closed = False
        self.yielded = 0

    async def translate_stream(self, req):
        self.stream_calls += 1
        try:
            for chunk in self.chunks:
                self.yielded += 1
                yield chunk
        finally:
            self.closed = True

    async def translate_once(self, req):
        self.once_calls += 1
        return SimpleNamespace(
            text="".join(self.chunks),
            provider=self.provider_name,
            model_name=self.model_name,
        )


def _app(session):
    from app.routes.reader_routes import reader_router
    from app.routes.translation_routes import router as translation_router

    app = FastAPI()
    app.include_router(reader_router, prefix="/api/v1")
    app.include_router(translation_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_1)
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


def _item(item_id=10, space_id=SPACE_ID):
    return ReaderItem(
        id=item_id,
        search_space_id=space_id,
        source_type="uploaded_book",
        source_id=f"src-{item_id}",
        title="Reader Item",
        kind="book",
        format="epub",
        source_lang="en",
        parse_status="ready",
    )


def _chapter(chapter_id=20, item_id=10, order_index=0, title="Chapter"):
    return ReaderChapter(
        id=chapter_id,
        reader_item_id=item_id,
        chapter_key=f"ch-{chapter_id}",
        order_index=order_index,
        level=1,
        title=title,
        block_count=1,
        char_count=10,
    )


def _block(
    block_id=101,
    *,
    item_id=10,
    chapter_id=20,
    order_index=0,
    text="Energy is conserved.",
    content_hash="hash-101",
    translatable=True,
):
    return ReaderBlock(
        id=block_id,
        reader_item_id=item_id,
        chapter_id=chapter_id,
        order_index=order_index,
        block_type="paragraph" if translatable else "code",
        source_text=text,
        content_hash=content_hash,
        translatable=translatable,
    )


def _translation(
    block_id=101,
    *,
    item_id=10,
    chapter_id=20,
    text="缓存译文。",
    content_hash="hash-101",
    target_lang="zh-CN",
    style="standard",
    is_user_edited=False,
):
    return BlockTranslation(
        id=5000 + block_id,
        block_id=block_id,
        reader_item_id=item_id,
        chapter_id=chapter_id,
        content_hash=content_hash,
        target_lang=target_lang,
        style=style,
        translated_text=text,
        provider="openai_compatible",
        model_name="qwen2.5:14b",
        is_user_edited=is_user_edited,
    )


def _term(term_id=1, *, source="energy", target="能量", item_id=None, space_id=5):
    return ReaderGlossaryTerm(
        id=term_id,
        search_space_id=space_id,
        reader_item_id=item_id,
        source_term=source,
        target_term=target,
        notes="physics",
    )


def _parse_sse(body: str):
    frames = []
    event = None
    data = None
    for line in body.splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = json.loads(line.split(":", 1)[1].strip())
        elif not line.strip() and data is not None:
            frames.append((event, data))
            event = None
            data = None
    if data is not None:
        frames.append((event, data))
    return frames


@pytest.fixture(autouse=True)
def _permissions_and_provider(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_BATCH_MAX_BLOCKS", 8)
    with (
        patch("app.routes.translation_routes.check_permission", new=AsyncMock()) as tr,
        patch("app.routes.reader_routes.check_permission", new=AsyncMock()) as rd,
        patch("app.routes.reader_routes._require_reader_enabled", new=AsyncMock()),
    ):
        yield SimpleNamespace(translation=tr, reader=rd)


@pytest.mark.asyncio
async def test_translation_status_and_disabled_write_endpoints_return_503(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config, "LLM_TRANSLATION_MODEL", "qwen2.5:14b")
    monkeypatch.setattr(config, "TRANSLATION_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(config, "TRANSLATION_API_KEY", "ollama")
    app = _app(FakeSession())
    status = await _request(app, "GET", "/api/v1/reader/translation/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["ready"] is True
    assert body["provider"] == "openai_compatible"
    assert body["model_name"] == "qwen2.5:14b"
    assert body["reason"] == "ok"

    monkeypatch.setattr(config, "TRANSLATION_ENABLED", False)
    disabled = await _request(app, "GET", "/api/v1/reader/translation/status")
    assert disabled.status_code == 200
    assert disabled.json()["ready"] is False
    assert "disabled" in disabled.json()["reason"].lower()

    stream = await _request(
        app,
        "POST",
        "/api/v1/reader/items/10/chapters/20/translate-stream",
        json={"block_ids": [101], "target_lang": "zh-CN", "style": "standard"},
    )
    save = await _request(
        app,
        "PUT",
        "/api/v1/reader/blocks/101/translation",
        json={"translated_text": "人工译文。", "target_lang": "zh-CN"},
    )
    assert stream.status_code == 503
    assert save.status_code == 503


@pytest.mark.asyncio
async def test_translate_stream_returns_sse_protocol_and_persists_translation():
    cached = _translation(100, text="已有缓存。", content_hash="hash-100")
    first = _block(100, text="Cached.", content_hash="hash-100")
    second = _block(101, text="New paragraph.", content_hash="hash-101")
    provider = FakeProvider()
    session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter()]),
            _Result(scalars=[first, second]),
            _Result(scalars=[cached]),
            _Result(scalars=[]),  # hash reuse lookup
            _Result(scalars=[]),  # glossary
            _Result(rows=[]),  # context
            _Result(scalars=[]),  # upsert lookup
        ]
    )
    app = _app(session)
    with patch(
        "app.routes.translation_routes.get_translation_provider", return_value=provider
    ):
        response = await _request(
            app,
            "POST",
            "/api/v1/reader/items/10/chapters/20/translate-stream",
            json={
                "block_ids": [100, 101],
                "target_lang": "zh-CN",
                "style": "standard",
                "force": False,
            },
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    frames = _parse_sse(response.text)
    events = [data for _, data in frames]
    names = [item["event"] for item in events]
    assert names == [
        "block_cached",
        "block_start",
        "block_delta",
        "block_delta",
        "block_done",
        "stream_done",
    ]
    assert all(event_name == data["event"] for event_name, data in frames)
    assert events[0]["block_id"] == 100
    assert events[0]["translated_text"] == "已有缓存。"
    assert events[2]["delta"] == "机器"
    done = events[4]
    assert done["block_id"] == 101
    assert done["translated_text"] == "机器译文。"
    assert done["translation"]["provider"] == "openai_compatible"
    assert session.commits >= 1
    assert provider.stream_calls == 1


@pytest.mark.asyncio
async def test_translate_stream_rejects_out_of_chapter_block_and_oversized_batch(
    monkeypatch, _permissions_and_provider
):
    provider = FakeProvider()
    app = _app(
        FakeSession(
            [
                _Result(scalars=[_item()]),
                _Result(scalars=[_chapter()]),
                _Result(scalars=[_block(101)]),
            ]
        )
    )
    with patch(
        "app.routes.translation_routes.get_translation_provider", return_value=provider
    ):
        bad_block = await _request(
            app,
            "POST",
            "/api/v1/reader/items/10/chapters/20/translate-stream",
            json={"block_ids": [101, 999], "target_lang": "zh-CN"},
        )
    assert bad_block.status_code in {400, 422}
    assert provider.stream_calls == 0

    monkeypatch.setattr(config, "TRANSLATION_BATCH_MAX_BLOCKS", 1)
    too_many = await _request(
        _app(FakeSession([_Result(scalars=[_item()])])),
        "POST",
        "/api/v1/reader/items/10/chapters/20/translate-stream",
        json={"block_ids": [101, 102], "target_lang": "zh-CN"},
    )
    assert too_many.status_code in {400, 422}
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_translate_stream_disconnect_closes_upstream_provider(monkeypatch):
    provider = FakeProvider(chunks=("第一段", "第二段", "第三段"))
    session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter()]),
            _Result(scalars=[_block(101)]),
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(rows=[]),
        ]
    )
    app = _app(session)
    calls = 0

    async def fake_is_disconnected(self):
        nonlocal calls
        calls += 1
        return calls >= 3

    monkeypatch.setattr(Request, "is_disconnected", fake_is_disconnected)
    with patch(
        "app.routes.translation_routes.get_translation_provider", return_value=provider
    ):
        response = await _request(
            app,
            "POST",
            "/api/v1/reader/items/10/chapters/20/translate-stream",
            json={"block_ids": [101], "target_lang": "zh-CN"},
        )
    assert response.status_code == 200
    frames = _parse_sse(response.text)
    names = [data["event"] for _, data in frames]
    assert names[0] == "block_start"
    assert names.count("block_delta") <= 1
    assert "block_done" not in names
    assert provider.closed is True
    assert provider.yielded < 3
    assert session.commits == 0
    assert not any(isinstance(obj, BlockTranslation) for obj in session.objects)


@pytest.mark.asyncio
async def test_save_block_translation_locks_manual_edit_and_subsequent_stream_uses_cache(
    _permissions_and_provider,
):
    block = _block(101)
    item = _item()
    provider = FakeProvider()
    session = FakeSession(
        [_Result(scalars=[block]), _Result(scalars=[item]), _Result(scalars=[])]
    )
    app = _app(session)
    response = await _request(
        app,
        "PUT",
        "/api/v1/reader/blocks/101/translation",
        json={
            "translated_text": "人工校对译文。",
            "target_lang": "zh-CN",
            "style": "standard",
        },
    )
    assert response.status_code == 200, response.text
    saved_body = response.json()
    assert saved_body["translated_text"] == "人工校对译文。"
    assert saved_body["is_user_edited"] is True
    saved = next(obj for obj in session.objects if isinstance(obj, BlockTranslation))
    assert saved.is_user_edited is True
    assert session.commits == 1
    assert any(
        call.args[3] == Permission.DOCUMENTS_UPDATE.value
        for call in _permissions_and_provider.translation.await_args_list
    )

    cached_session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter()]),
            _Result(scalars=[block]),
            _Result(scalars=[saved]),
        ]
    )
    with patch(
        "app.routes.translation_routes.get_translation_provider", return_value=provider
    ):
        cached_response = await _request(
            _app(cached_session),
            "POST",
            "/api/v1/reader/items/10/chapters/20/translate-stream",
            json={"block_ids": [101], "target_lang": "zh-CN", "style": "standard"},
        )
    assert cached_response.status_code == 200, cached_response.text
    events = [data for _, data in _parse_sse(cached_response.text)]
    assert events[0]["event"] == "block_cached"
    assert events[0]["translated_text"] == "人工校对译文。"
    assert events[0]["is_user_edited"] is True
    assert events[-1]["event"] == "stream_done"
    assert provider.stream_calls == 0


@pytest.mark.asyncio
async def test_get_chapter_blocks_hydrates_cached_translations():
    block1 = _block(101, text="First.", content_hash="h1")
    block2 = _block(102, text="Second.", content_hash="h2", order_index=1)
    translation = _translation(101, text="第一段译文。", content_hash="h1")
    session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter()]),
            _Result(scalars=[block1, block2]),
            _Result(scalars=[translation]),
        ]
    )
    response = await _request(
        _app(session),
        "GET",
        "/api/v1/reader/items/10/chapters/20/blocks",
        params={"target_lang": "zh-CN", "style": "standard"},
    )
    assert response.status_code == 200, response.text
    blocks = response.json()["blocks"]
    assert len(blocks) == 2
    assert blocks[0]["translation"]["translated_text"] == "第一段译文。"
    assert blocks[0]["translation"]["provider"] == "openai_compatible"
    assert blocks[0]["translation"]["model_name"] == "qwen2.5:14b"
    assert blocks[0]["translation"]["is_user_edited"] is False
    assert blocks[1]["translation"] is None
    assert len(session.statements) == 4


@pytest.mark.asyncio
async def test_get_reader_toc_computes_done_partial_none_translation_statuses():
    chapters = [
        _chapter(21, order_index=0, title="Done"),
        _chapter(22, order_index=1, title="Partial"),
        _chapter(23, order_index=2, title="None"),
    ]
    session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=chapters),
            _Result(rows=[(21, 2, 2), (22, 2, 1), (23, 2, 0)]),
        ]
    )
    response = await _request(
        _app(session),
        "GET",
        "/api/v1/reader/items/10/toc",
        params={"target_lang": "zh-CN", "style": "standard"},
    )
    assert response.status_code == 200, response.text
    nodes = response.json()["chapters"]
    assert [node["translation_status"] for node in nodes] == [
        "done",
        "partial",
        "none",
    ]
    assert len(session.statements) == 3
    assert "group by" in str(session.statements[-1]).lower()


@pytest.mark.asyncio
async def test_glossary_crud_space_and_book_scope_with_duplicate_and_cross_space_guard(
    _permissions_and_provider,
):
    # Create a space-level term.
    create_session = FakeSession([_Result(scalars=[])])
    response = await _request(
        _app(create_session),
        "POST",
        "/api/v1/reader/glossary",
        json={
            "search_space_id": SPACE_ID,
            "reader_item_id": None,
            "source_term": "energy",
            "target_term": "能量",
            "notes": "physics",
        },
    )
    assert response.status_code == 200, response.text
    space_body = response.json()
    assert space_body["reader_item_id"] is None
    assert space_body["source_term"] == "energy"
    created_space = next(
        obj for obj in create_session.objects if isinstance(obj, ReaderGlossaryTerm)
    )

    # Duplicate (case-insensitive) in the same scope is rejected with 409.
    duplicate_response = await _request(
        _app(FakeSession([_Result(scalars=[created_space])])),
        "POST",
        "/api/v1/reader/glossary",
        json={
            "search_space_id": SPACE_ID,
            "source_term": "Energy",
            "target_term": "别的译法",
        },
    )
    assert duplicate_response.status_code == 409

    # Create a book-level term; item must belong to the supplied space.
    book_session = FakeSession([_Result(scalars=[_item()]), _Result(scalars=[])])
    book_response = await _request(
        _app(book_session),
        "POST",
        "/api/v1/reader/glossary",
        json={
            "search_space_id": SPACE_ID,
            "reader_item_id": 10,
            "source_term": "energy",
            "target_term": "能量(本书)",
        },
    )
    assert book_response.status_code == 200, book_response.text
    created_book = next(
        obj for obj in book_session.objects if isinstance(obj, ReaderGlossaryTerm)
    )
    assert created_book.reader_item_id == 10

    # GET runs list both levels for the space.
    list_session = FakeSession([_Result(scalars=[created_space, created_book])])
    listed = await _request(
        _app(list_session),
        "GET",
        "/api/v1/reader/glossary",
        params={"search_space_id": SPACE_ID},
    )
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 2
    assert {item["reader_item_id"] for item in listed.json()} == {None, 10}

    # GET filtered to a book validates space membership.
    book_list = await _request(
        _app(
            FakeSession([_Result(scalars=[_item()]), _Result(scalars=[created_book])])
        ),
        "GET",
        "/api/v1/reader/glossary",
        params={"search_space_id": SPACE_ID, "reader_item_id": 10},
    )
    assert book_list.status_code == 200, book_list.text
    assert [term["target_term"] for term in book_list.json()] == ["能量(本书)"]

    # DELETE runs only within the caller-authorized space.
    delete_session = FakeSession([_Result(scalars=[created_book])])
    deleted = await _request(
        _app(delete_session), "DELETE", f"/api/v1/reader/glossary/{created_book.id}"
    )
    assert deleted.status_code == 200, deleted.text
    assert delete_session.deleted == [created_book]
    assert delete_session.commits == 1

    # Cross-space item reference is explicitly rejected.
    foreign_item = _item(item_id=11, space_id=99)
    cross_item = await _request(
        _app(FakeSession([_Result(scalars=[foreign_item])])),
        "POST",
        "/api/v1/reader/glossary",
        json={
            "search_space_id": SPACE_ID,
            "reader_item_id": 11,
            "source_term": "mass",
            "target_term": "质量",
        },
    )
    assert cross_item.status_code == 403

    # A denied permission on a term's owning space also yields 403.
    foreign_term = _term(term_id=88, item_id=11, space_id=99)
    check_mock = _permissions_and_provider.translation
    check_mock.side_effect = HTTPException(status_code=403, detail="denied")
    try:
        denied_session = FakeSession([_Result(scalars=[foreign_term])])
        denied = await _request(
            _app(denied_session), "DELETE", "/api/v1/reader/glossary/88"
        )
    finally:
        check_mock.side_effect = None
    assert denied.status_code == 403
    assert denied_session.deleted == []
