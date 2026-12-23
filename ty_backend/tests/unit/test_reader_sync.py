"""Behavioral tests for ZenKB revision detection and lossless reader sync."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    BlockTranslation,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    ReadingProgress,
    SearchSpace,
    TranslationJob,
    get_async_session,
)
from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter
from app.services.zenkb_client import (
    ZenKBCollection,
    ZenKBStatusSnapshot,
    ZenKBTimeoutError,
    ZenKBUnavailableError,
)
from app.users import current_active_user

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
SPACE_ID = 5
COL_1 = "33333333-3333-3333-3333-333333333333"
COL_2 = "44444444-4444-4444-4444-444444444444"
DOC_1 = "55555555-5555-5555-5555-555555555555"


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)

    def first(self):
        return self._values[0] if self._values else None


class _Result:
    def __init__(self, values):
        self._values = list(values)

    def scalars(self):
        return _Scalars(self._values)


class InMemoryReaderSession:
    """Small transaction-aware session for real persistence/sync code paths."""

    def __init__(
        self,
        *,
        items=None,
        chapters=None,
        blocks=None,
        translations=None,
        progresses=None,
        spaces=None,
        jobs=None,
    ):
        self._items = list(items or [])
        self._chapters = list(chapters or [])
        self._blocks = list(blocks or [])
        self._translations = list(translations or [])
        self._progresses = list(progresses or [])
        self._spaces = list(spaces or [])
        self._jobs = list(jobs or [])
        known_ids = [
            obj.id
            for collection in (
                self._items,
                self._chapters,
                self._blocks,
                self._translations,
                self._progresses,
                self._spaces,
                self._jobs,
            )
            for obj in collection
            if getattr(obj, "id", None) is not None
        ]
        self._next_id = max(known_ids, default=1000) + 1
        self.commits = 0
        self.rollbacks = 0
        self._committed = self._state()

    @property
    def items(self):
        return list(self._items)

    @property
    def chapters(self):
        return list(self._chapters)

    @property
    def blocks(self):
        return list(self._blocks)

    @property
    def translations(self):
        return list(self._translations)

    @property
    def progresses(self):
        return list(self._progresses)

    def _state(self):
        return (
            list(self._items),
            list(self._chapters),
            list(self._blocks),
            list(self._translations),
            list(self._progresses),
            list(self._spaces),
            list(self._jobs),
        )

    def _restore(self, state):
        (
            self._items,
            self._chapters,
            self._blocks,
            self._translations,
            self._progresses,
            self._spaces,
            self._jobs,
        ) = (list(values) for values in state)

    @staticmethod
    def _param(params, name):
        for key, value in params.items():
            if key == name or key.startswith(f"{name}_"):
                return value
            if "." in key and key.rsplit(".", 1)[-1] == name:
                return value
        return None

    def _collection_for(self, name, params):
        reader_item_id = self._param(params, "reader_item_id")
        if name == "reader_items":
            values = self._items
        elif name == "reader_chapters":
            values = self._chapters
        elif name == "reader_blocks":
            values = self._blocks
        elif name == "block_translations":
            values = self._translations
        elif name == "reading_progress":
            values = self._progresses
        elif name == "searchspaces":
            values = self._spaces
        elif name == "translation_jobs":
            values = self._jobs
            statuses = self._param(params, "status")
            if isinstance(statuses, list | tuple | set):
                values = [job for job in values if job.status in statuses]
        else:
            raise AssertionError(f"unsupported table: {name}")
        if reader_item_id is not None:
            values = [obj for obj in values if obj.reader_item_id == reader_item_id]
        return values

    async def execute(self, statement):
        params = statement.compile().params
        if statement.is_delete:
            table = statement.table.name
            if table == "reader_blocks":
                removed_blocks = self._collection_for(table, params)
                removed_ids = {block.id for block in removed_blocks}
                self._blocks = [
                    block for block in self._blocks if block.id not in removed_ids
                ]
                self._translations = [
                    translation
                    for translation in self._translations
                    if translation.block_id not in removed_ids
                ]
            elif table == "reader_chapters":
                removed_chapters = self._collection_for(table, params)
                removed_ids = {chapter.id for chapter in removed_chapters}
                self._chapters = [
                    chapter
                    for chapter in self._chapters
                    if chapter.id not in removed_ids
                ]
            else:
                raise AssertionError(f"unsupported delete table: {table}")
            return _Result([])

        entity = statement.column_descriptions[0]["entity"]
        if entity is ReaderItem:
            item_id = self._param(params, "id")
            return _Result(
                [item for item in self._items if item.id == item_id]
                if item_id is not None
                else self._items
            )
        if entity is SearchSpace:
            space_id = self._param(params, "id")
            return _Result(
                [space for space in self._spaces if space.id == space_id]
                if space_id is not None
                else self._spaces
            )
        name = {
            ReaderChapter: "reader_chapters",
            ReaderBlock: "reader_blocks",
            BlockTranslation: "block_translations",
            ReadingProgress: "reading_progress",
            TranslationJob: "translation_jobs",
        }.get(entity)
        if name is None:
            raise AssertionError(f"unsupported select entity: {entity!r}")
        values = self._collection_for(name, params)
        if entity in (ReaderChapter, ReaderBlock):
            values = sorted(
                values,
                key=lambda obj: (
                    getattr(obj, "order_index", 0) or 0,
                    getattr(obj, "id", 0) or 0,
                ),
            )
        return _Result(values)

    def add(self, obj):
        if isinstance(obj, ReaderItem):
            self._items = [*self._items, obj]
        elif isinstance(obj, ReaderChapter):
            self._chapters = [*self._chapters, obj]
        elif isinstance(obj, ReaderBlock):
            self._blocks = [*self._blocks, obj]
        elif isinstance(obj, BlockTranslation):
            self._translations = [*self._translations, obj]
        elif isinstance(obj, ReadingProgress):
            self._progresses = [*self._progresses, obj]
        elif isinstance(obj, SearchSpace):
            self._spaces = [*self._spaces, obj]
        else:
            raise AssertionError(f"unsupported add type: {type(obj)!r}")

    def add_all(self, objects):
        for obj in objects:
            self.add(obj)

    async def flush(self):
        for collection in (
            self._items,
            self._chapters,
            self._blocks,
            self._translations,
            self._progresses,
        ):
            for obj in collection:
                if getattr(obj, "id", None) is None:
                    obj.id = self._next_id
                    self._next_id += 1

    async def commit(self):
        await self.flush()
        self._committed = self._state()
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1
        self._restore(self._committed)


def _item(**overrides):
    values = {
        "id": 10,
        "search_space_id": SPACE_ID,
        "source_type": "zenkb",
        "source_id": DOC_1,
        "source_collection_id": COL_1,
        "source_revision_id": "rev-1",
        "title": "Original Title",
        "author": "Original Author",
        "kind": "book",
        "format": "zenkb_text",
        "source_lang": "en",
        "parse_status": "ready",
        "parse_error": None,
        "total_chapters": 1,
        "total_blocks": 1,
        "item_metadata": {"document_id": DOC_1, "collection_id": COL_1},
    }
    values.update(overrides)
    return ReaderItem(**values)


def _chapter(chapter_id, *, key="ch-1", title="Chapter One", order_index=0):
    return ReaderChapter(
        id=chapter_id,
        reader_item_id=10,
        parent_id=None,
        chapter_key=key,
        order_index=order_index,
        level=1,
        title=title,
        locator={"page_start": 1, "page_end": 2},
        block_count=1,
        char_count=20,
    )


def _block(block_id, chapter_id, text, *, order_index=0):
    return ReaderBlock(
        id=block_id,
        reader_item_id=10,
        chapter_id=chapter_id,
        order_index=order_index,
        block_type="paragraph",
        source_text=text,
        content_hash=_hash(text),
        locator={"page_start": 1, "page_end": 1},
        translatable=True,
    )


def _translation(
    block,
    text,
    *,
    provider="openai_compatible",
    model_name="qwen2.5:14b",
    is_user_edited=False,
    updated_at=None,
    target_lang="zh-CN",
    style="standard",
):
    return BlockTranslation(
        block_id=block.id,
        reader_item_id=block.reader_item_id,
        chapter_id=block.chapter_id,
        content_hash=block.content_hash,
        target_lang=target_lang,
        style=style,
        translated_text=text,
        provider=provider,
        model_name=model_name,
        is_user_edited=is_user_edited,
        updated_at=updated_at,
    )


def _parsed_book(
    texts,
    *,
    chapter_key="ch-1",
    title="Updated Title",
    revision_id="rev-2",
):
    blocks = [
        ParsedBlock(
            "paragraph",
            text,
            {"page_start": 1, "page_end": 1},
            True,
        )
        for text in texts
    ]
    chapter = ParsedChapter(
        chapter_key=chapter_key,
        title="Chapter One",
        level=1,
        locator={"page_start": 1, "page_end": 2},
        blocks=blocks,
    )
    return ParsedBook(
        title=title,
        kind="book",
        format="zenkb_text",
        source_lang="en",
        author="Updated Author",
        metadata={"document_id": DOC_1, "source_revision_id": revision_id},
        chapters=[chapter],
    )


def _snapshot(*, ready=True, supports=True, collections=()):
    return ZenKBStatusSnapshot(
        ready=ready,
        contract_version="3.2" if supports else "3.1",
        collections=tuple(collections),
        reason="ok" if ready else "unavailable",
        supports_documents_list=supports,
    )


@pytest.fixture(autouse=True)
def _clear_staleness_cache():
    from app.services.reader.sync_service import clear_staleness_cache

    clear_staleness_cache()
    yield
    clear_staleness_cache()


@pytest.mark.asyncio
async def test_check_staleness_detects_newer_revision_and_caches_30s(monkeypatch):
    import app.services.reader.sync_service as sync_service

    clock = [100.0]
    monkeypatch.setattr(sync_service, "_monotonic_now", lambda: clock[0])
    client = MagicMock()
    client.refresh_status = AsyncMock(return_value=_snapshot())
    client.get_document_metadata = AsyncMock(
        return_value={
            "document_id": DOC_1,
            "revision_id": "rev-2",
            "collection_id": COL_1.upper(),
        }
    )
    item = _item()

    first = await sync_service.check_zenkb_item_staleness(client, item, [COL_1])
    assert first == (True, "rev-2")
    assert client.get_document_metadata.await_count == 1
    assert client.refresh_status.await_count == 1

    clock[0] += 29.0
    cached = await sync_service.check_zenkb_item_staleness(client, item, [COL_1])
    assert cached == (True, "rev-2")
    assert client.get_document_metadata.await_count == 1
    assert client.refresh_status.await_count == 1

    clock[0] += 2.0
    refreshed = await sync_service.check_zenkb_item_staleness(client, item, [COL_1])
    assert refreshed == (True, "rev-2")
    assert client.get_document_metadata.await_count == 2
    assert client.refresh_status.await_count == 2

    sync_service.invalidate_staleness_cache(DOC_1)
    clock[0] += 1.0
    await sync_service.check_zenkb_item_staleness(client, item, [COL_1])
    assert client.get_document_metadata.await_count == 3


@pytest.mark.asyncio
async def test_check_staleness_is_non_fatal_when_zenkb_offline_or_contract_31(
    monkeypatch,
):
    import app.services.reader.sync_service as sync_service

    clock = [500.0]
    monkeypatch.setattr(sync_service, "_monotonic_now", lambda: clock[0])
    item = _item()

    contract_31 = MagicMock()
    contract_31.refresh_status = AsyncMock(return_value=_snapshot(supports=False))
    contract_31.get_document_metadata = AsyncMock()
    assert await sync_service.check_zenkb_item_staleness(
        contract_31, item, [COL_1]
    ) == (False, None)
    contract_31.get_document_metadata.assert_not_awaited()

    not_ready = MagicMock()
    not_ready.refresh_status = AsyncMock(return_value=_snapshot(ready=False))
    not_ready.get_document_metadata = AsyncMock()
    assert await sync_service.check_zenkb_item_staleness(not_ready, item, [COL_1]) == (
        False,
        None,
    )
    not_ready.get_document_metadata.assert_not_awaited()

    unavailable = MagicMock()
    unavailable.refresh_status = AsyncMock(return_value=_snapshot())
    unavailable.get_document_metadata = AsyncMock(
        side_effect=ZenKBUnavailableError("offline")
    )
    assert await sync_service.check_zenkb_item_staleness(
        unavailable, item, [COL_1]
    ) == (False, None)

    timeout = MagicMock()
    timeout.refresh_status = AsyncMock(return_value=_snapshot())
    timeout.get_document_metadata = AsyncMock(side_effect=ZenKBTimeoutError())
    assert await sync_service.check_zenkb_item_staleness(timeout, item, [COL_1]) == (
        False,
        None,
    )

    status_failure = MagicMock()
    status_failure.refresh_status = AsyncMock(
        side_effect=ZenKBUnavailableError("status unavailable")
    )
    status_failure.get_document_metadata = AsyncMock()
    assert await sync_service.check_zenkb_item_staleness(
        status_failure, item, [COL_1]
    ) == (False, None)
    status_failure.get_document_metadata.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_preserves_unchanged_translations_and_user_edits():
    from app.services.reader.sync_service import sync_reader_item_revision

    text_a = "Alpha unchanged."
    text_b_old = "Beta before revision."
    text_c = "Gamma unchanged."
    text_b_new = "Beta after revision."
    old_chapter = _chapter(21)
    old_a = _block(101, 21, text_a, order_index=0)
    old_b = _block(102, 21, text_b_old, order_index=1)
    old_c = _block(103, 21, text_c, order_index=2)
    updated_a = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    updated_c = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
    item = _item(total_blocks=3)
    session = InMemoryReaderSession(
        items=[item],
        chapters=[old_chapter],
        blocks=[old_a, old_b, old_c],
        translations=[
            _translation(old_a, "旧译A", updated_at=updated_a),
            _translation(old_b, "旧译B", updated_at=updated_a + timedelta(hours=1)),
            _translation(
                old_c,
                "人工校对译C",
                provider="user",
                model_name="manual",
                is_user_edited=True,
                updated_at=updated_c,
            ),
        ],
    )

    stats = await sync_reader_item_revision(
        session,
        item,
        _parsed_book([text_a, text_b_new, text_c]),
        "rev-2",
    )

    assert session.commits == 1
    assert item.source_revision_id == "rev-2"
    assert item.title == "Updated Title"
    assert item.total_chapters == 1
    assert item.total_blocks == 3
    assert stats["inherited_translations"] == 2
    assert stats["preserved_user_edits"] == 1
    assert stats["total_chapters"] == 1
    assert stats["total_blocks"] == 3

    new_blocks = {block.source_text: block for block in session.blocks}
    assert set(new_blocks) == {text_a, text_b_new, text_c}
    assert {block.chapter_id for block in new_blocks.values()} == {
        session.chapters[0].id
    }
    assert all(block.id not in {101, 102, 103} for block in new_blocks.values())
    inherited = {
        translation.content_hash: translation for translation in session.translations
    }
    assert set(inherited) == {_hash(text_a), _hash(text_c)}
    assert _hash(text_b_old) not in inherited
    preserved_a = inherited[_hash(text_a)]
    assert preserved_a.block_id == new_blocks[text_a].id
    assert preserved_a.translated_text == "旧译A"
    assert preserved_a.provider == "openai_compatible"
    assert preserved_a.model_name == "qwen2.5:14b"
    assert preserved_a.is_user_edited is False
    assert preserved_a.updated_at == updated_a
    preserved_c = inherited[_hash(text_c)]
    assert preserved_c.block_id == new_blocks[text_c].id
    assert preserved_c.translated_text == "人工校对译C"
    assert preserved_c.provider == "user"
    assert preserved_c.model_name == "manual"
    assert preserved_c.is_user_edited is True
    assert preserved_c.updated_at == updated_c


@pytest.mark.asyncio
async def test_sync_remaps_reading_progress_and_bookmarks():
    from app.services.reader.sync_service import sync_reader_item_revision

    text_first = "A paragraph whose position must survive."
    text_second = "Another paragraph stays unchanged."
    old_first = _chapter(201, key="chapter-one")
    old_second = _chapter(202, key="chapter-two", order_index=1)
    old_block_first = _block(301, 201, text_first)
    old_block_second = _block(302, 202, text_second)
    progress = ReadingProgress(
        id=901,
        user_id=USER_ID,
        reader_item_id=10,
        last_chapter_id=202,
        last_block_id=302,
        progress_percent=63.0,
        bookmarks=[
            {
                "chapter_id": 201,
                "block_id": 301,
                "label": "Key passage",
                "note": "Keep this note",
                "created_at": "2026-12-21T10:00:00Z",
            },
            {
                "chapter_id": 202,
                "block_id": 302,
                "label": "Second bookmark",
                "note": "",
                "created_at": "2026-12-21T11:00:00Z",
            },
        ],
        view_prefs={"mode": "interleaved"},
    )
    item = _item(total_chapters=2, total_blocks=2)
    session = InMemoryReaderSession(
        items=[item],
        chapters=[old_first, old_second],
        blocks=[old_block_first, old_block_second],
        progresses=[progress],
    )
    parsed = ParsedBook(
        title="Updated Title",
        kind="book",
        format="zenkb_text",
        source_lang="en",
        chapters=[
            ParsedChapter(
                "chapter-one",
                "Chapter One",
                1,
                blocks=[ParsedBlock("paragraph", text_first)],
            ),
            ParsedChapter(
                "chapter-two",
                "Chapter Two",
                1,
                blocks=[ParsedBlock("paragraph", text_second)],
            ),
        ],
    )

    await sync_reader_item_revision(session, item, parsed, "rev-2")

    new_by_key = {chapter.chapter_key: chapter for chapter in session.chapters}
    new_by_text = {block.source_text: block for block in session.blocks}
    assert new_by_key["chapter-one"].id not in {201, 202}
    assert new_by_key["chapter-two"].id not in {201, 202}
    assert new_by_text[text_first].id not in {301, 302}
    assert new_by_text[text_second].id != new_by_text[text_first].id
    remapped = session.progresses[0]
    assert remapped.last_chapter_id == new_by_key["chapter-two"].id
    assert remapped.last_block_id == new_by_text[text_second].id
    assert remapped.progress_percent == 63.0
    assert remapped.view_prefs == {"mode": "interleaved"}
    assert remapped.bookmarks[0]["chapter_id"] == new_by_key["chapter-one"].id
    assert remapped.bookmarks[0]["block_id"] == new_by_text[text_first].id
    assert remapped.bookmarks[0]["label"] == "Key passage"
    assert remapped.bookmarks[0]["note"] == "Keep this note"
    assert remapped.bookmarks[1]["chapter_id"] == new_by_key["chapter-two"].id
    assert remapped.bookmarks[1]["block_id"] == new_by_text[text_second].id


@pytest.mark.asyncio
async def test_sync_remaps_progress_and_bookmarks_when_chapter_inserted_at_start():
    from app.services.reader.sync_service import sync_reader_item_revision

    text_intro = "Introduction paragraph unchanged."
    text_methods = "Methods paragraph unchanged."
    old_intro = _chapter(201, key="ch-1", title="Introduction", order_index=0)
    old_methods = _chapter(202, key="ch-2", title="Methods", order_index=1)
    old_block_intro = _block(301, 201, text_intro, order_index=0)
    old_block_methods = _block(302, 202, text_methods, order_index=0)
    progress = ReadingProgress(
        id=401,
        user_id=USER_ID,
        reader_item_id=10,
        last_chapter_id=202,
        last_block_id=302,
        progress_percent=70.0,
        bookmarks=[
            {
                "chapter_id": 201,
                "block_id": 301,
                "label": "Intro note",
                "note": "",
                "created_at": "2026-12-21T10:00:00Z",
            }
        ],
        view_prefs={},
    )
    item = _item(total_chapters=2, total_blocks=2)
    session = InMemoryReaderSession(
        items=[item],
        chapters=[old_intro, old_methods],
        blocks=[old_block_intro, old_block_methods],
        progresses=[progress],
    )
    # New revision inserts a Preface at ch-1, shifting all chapter_keys by +1.
    parsed = ParsedBook(
        title="Updated Title",
        kind="book",
        format="zenkb_text",
        source_lang="en",
        chapters=[
            ParsedChapter(
                "ch-1",
                "Preface",
                1,
                blocks=[ParsedBlock("paragraph", "Brand new preface.")],
            ),
            ParsedChapter(
                "ch-2",
                "Introduction",
                1,
                blocks=[ParsedBlock("paragraph", text_intro)],
            ),
            ParsedChapter(
                "ch-3",
                "Methods",
                1,
                blocks=[ParsedBlock("paragraph", text_methods)],
            ),
        ],
    )

    await sync_reader_item_revision(session, item, parsed, "rev-2")

    new_by_title = {chapter.title: chapter for chapter in session.chapters}
    new_by_text = {block.source_text: block for block in session.blocks}
    remapped = session.progresses[0]
    assert remapped.last_chapter_id == new_by_title["Methods"].id
    assert remapped.last_block_id == new_by_text[text_methods].id
    assert remapped.bookmarks[0]["chapter_id"] == new_by_title["Introduction"].id
    assert remapped.bookmarks[0]["block_id"] == new_by_text[text_intro].id


def _reader_app(session, check_permission):
    from app.routes.reader_routes import reader_router

    app = FastAPI()
    app.include_router(reader_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    check_permission.return_value = None
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


@pytest.mark.asyncio
async def test_sync_route_enforces_zenkb_space_scope_and_rejects_local_items(
    monkeypatch,
):
    from unittest.mock import patch

    monkeypatch.setattr(config, "READER_ENABLED", True)
    monkeypatch.setattr(config, "ZENKB_ENABLED", True)
    check_permission = AsyncMock()
    collection = ZenKBCollection(id=COL_1, title="Allowed")
    snapshot = _snapshot(collections=(collection,))
    client = MagicMock()
    client.refresh_status = AsyncMock(return_value=snapshot)
    client.get_document_metadata = AsyncMock(
        return_value={
            "document_id": DOC_1,
            "collection_id": COL_1,
            "revision_id": "rev-1",
            "title": "Original Title",
        }
    )
    space = SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])
    parse = AsyncMock()
    with (
        patch("app.routes.reader_routes.check_permission", new=check_permission),
        patch("app.routes.reader_routes.get_zenkb_client", lambda: client),
        patch("app.routes.reader_routes.parse_zenkb_document", parse),
        patch("app.routes.reader_routes.config.ZENKB_ENABLED", True),
    ):
        local_item = _item(id=31, source_type="uploaded_book", source_id="src-31")
        local_session = InMemoryReaderSession(items=[local_item])
        local_response = await _request(
            _reader_app(local_session, check_permission),
            "POST",
            "/api/v1/reader/items/31/sync",
        )
        assert local_response.status_code == 400
        assert check_permission.await_count == 1
        client.get_document_metadata.assert_not_awaited()

        forbidden_item = _item(id=32, source_collection_id=COL_2)
        forbidden_session = InMemoryReaderSession(
            items=[forbidden_item], spaces=[space]
        )
        forbidden_response = await _request(
            _reader_app(forbidden_session, check_permission),
            "POST",
            "/api/v1/reader/items/32/sync",
        )
        assert forbidden_response.status_code == 403
        client.get_document_metadata.assert_not_awaited()

        unchanged_item = _item(id=10, total_chapters=1, total_blocks=1)
        old_chapter = _chapter(211)
        old_block = _block(2111, 211, "Alpha unchanged.")
        unchanged_session = InMemoryReaderSession(
            items=[unchanged_item],
            chapters=[old_chapter],
            blocks=[old_block],
            spaces=[space],
        )
        unchanged_app = _reader_app(unchanged_session, check_permission)
        unchanged_response = await _request(
            unchanged_app, "POST", "/api/v1/reader/items/10/sync"
        )
        assert unchanged_response.status_code == 200, unchanged_response.text
        unchanged_body = unchanged_response.json()
        assert unchanged_body["synced"] is False
        assert unchanged_body["source_revision_id"] == "rev-1"
        parse.assert_not_awaited()
        assert [chapter.id for chapter in unchanged_session.chapters] == [211]

        parsed = _parsed_book(["Alpha unchanged."], revision_id="rev-1")
        parse.return_value = parsed
        forced_response = await _request(
            unchanged_app,
            "POST",
            "/api/v1/reader/items/10/sync",
            params={"force": "true"},
        )
        assert forced_response.status_code == 200, forced_response.text
        forced_body = forced_response.json()
        assert forced_body["synced"] is True
        assert forced_body["source_revision_id"] == "rev-1"
        assert forced_body["total_blocks"] == 1
        parse.assert_awaited_once()
        assert unchanged_session.commits == 1
        assert unchanged_session.chapters[0].id != 211

        active_job = TranslationJob(
            id=801,
            search_space_id=SPACE_ID,
            reader_item_id=10,
            chapter_id=211,
            target_lang="zh-CN",
            style="standard",
            status="running",
            total_blocks=10,
            completed_blocks=2,
            skipped_blocks=0,
            failed_blocks=0,
        )
        busy_session = InMemoryReaderSession(
            items=[_item(id=10, total_chapters=1, total_blocks=1)],
            chapters=[old_chapter],
            blocks=[old_block],
            spaces=[space],
            jobs=[active_job],
        )
        busy_response = await _request(
            _reader_app(busy_session, check_permission),
            "POST",
            "/api/v1/reader/items/10/sync",
            params={"force": "true"},
        )
        assert busy_response.status_code == 409, busy_response.text
        assert busy_response.json()["detail"]["job_id"] == 801
        assert [chapter.id for chapter in busy_session.chapters] == [211]


@pytest.mark.asyncio
async def test_sync_rolls_back_cleanly_on_persistence_error():
    from app.services.reader.sync_service import sync_reader_item_revision

    old_chapter = _chapter(21)
    old_block = _block(101, 21, "Original paragraph.")
    old_translation = _translation(
        old_block,
        "原始译文。",
        updated_at=datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
    )
    item = _item(total_blocks=1)
    session = InMemoryReaderSession(
        items=[item],
        chapters=[old_chapter],
        blocks=[old_block],
        translations=[old_translation],
    )
    broken_book = _parsed_book(["New paragraph."])
    broken_book.chapters[0].level = "not-an-integer"

    with pytest.raises(ValueError):
        await sync_reader_item_revision(session, item, broken_book, "rev-2")

    assert session.commits == 0
    assert session.rollbacks >= 1
    assert [chapter.id for chapter in session.chapters] == [21]
    assert [chapter.chapter_key for chapter in session.chapters] == ["ch-1"]
    assert [block.id for block in session.blocks] == [101]
    assert [block.source_text for block in session.blocks] == ["Original paragraph."]
    assert [translation.translated_text for translation in session.translations] == [
        "原始译文。"
    ]
    assert session.translations[0].block_id == 101
    assert item.source_revision_id == "rev-1"
    assert item.title == "Original Title"
    assert item.author == "Original Author"
    assert item.parse_status == "ready"
    assert item.parse_error is None
    assert item.total_chapters == 1
    assert item.total_blocks == 1
