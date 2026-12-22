# ruff: noqa: RUF001
"""End-to-end v0.3.0 reading loop: locate, translate, proofread, sync and degrade."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    Chunk,
    Document,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
)
from app.services.reader.sync_service import clear_staleness_cache
from app.services.translation.base import TranslationResult
from app.users import current_active_user
from tests.integration.reader_flow_support import (
    MutableZenKBClient,
    ReaderFlowSession,
    ZenKBStatusSnapshotFactory,
)

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
USER_B_ID = UUID("22222222-2222-2222-2222-222222222222")
SPACE_ID = 5
SPACE_B_ID = 6
COL_1 = "33333333-3333-3333-3333-333333333333"
COL_B = "44444444-4444-4444-4444-444444444444"
DOC_1 = "55555555-5555-5555-5555-555555555555"
DOC_B = "66666666-6666-6666-6666-666666666666"

PARAGRAPH_CHANGED = "Energy is conserved in a closed system."
PARAGRAPH_CHANGED_NEW = "Energy is conserved in an isolated system."
FORMULA_PARAGRAPH = (
    r"The balance equation $$ \sigma = E \varepsilon $$ governs elastic response."
)
RELATION_PARAGRAPH = (
    "The constitutive relation links stress and strain in elastic media "
    "and completes the framework."
)
FORMULA_EXPRESSION = r"$$ \sigma = E \varepsilon $$"
MANUAL_FORMULA_TRANSLATION = (
    r"人工校对：平衡方程 $$ \sigma = E \varepsilon $$ 支配弹性响应。"
)


@pytest.fixture(autouse=True)
def _m4_flags_and_cache(monkeypatch):
    monkeypatch.setattr(config, "READER_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    monkeypatch.setattr(config, "ZENKB_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_BATCH_MAX_BLOCKS", 32)
    clear_staleness_cache()
    yield
    clear_staleness_cache()


def _user(user_id=USER_ID):
    return SimpleNamespace(id=user_id)


def _make_app(session, *, user=None, user_getter=None):
    from app.routes.reader_routes import reader_router
    from app.routes.translation_routes import router as translation_router
    from app.routes.zenkb_routes import router as zenkb_router

    app = FastAPI()
    app.include_router(reader_router, prefix="/api/v1")
    app.include_router(translation_router, prefix="/api/v1")
    app.include_router(zenkb_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session_dependency()] = lambda: session
    app.dependency_overrides[current_active_user] = (
        user_getter if user_getter is not None else lambda: user
    )
    return app


def get_async_session_dependency():
    from app.db import get_async_session

    return get_async_session


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


@contextmanager
def _permissions(check_permission=None):
    async def allow(*args, **kwargs):
        return None

    checker = check_permission or allow
    with (
        patch("app.routes.reader_routes.check_permission", new=checker),
        patch("app.routes.translation_routes.check_permission", new=checker),
        patch("app.routes.zenkb_routes.check_permission", new=checker),
    ):
        yield checker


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


def _flatten_chapters(nodes):
    result = []
    for node in nodes:
        result.append(node)
        result.extend(_flatten_chapters(node.get("children") or []))
    return result


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RecordingTranslationProvider:
    provider_name = "openai_compatible"
    model_name = "m4-fake-translator"
    placeholder_mode = "llm"

    def __init__(self):
        self.requests = []

    @staticmethod
    def _render(request) -> str:
        placeholders = re.findall(r"\[\[PH_\d+\]\]", request.text)
        if placeholders:
            return "平衡公式 " + " ".join(placeholders) + " 保持无损。"
        if any(
            entry.source_term == "constitutive relation"
            and entry.target_term == "本构关系"
            for entry in request.glossary
        ):
            return "本构关系连接应力与应变，是弹性力学的重要基础。"
        return "模拟翻译引擎输出的中文译文。"

    async def translate_stream(self, request):
        self.requests.append(request)
        rendered = self._render(request)
        midpoint = max(1, len(rendered) // 2)
        yield rendered[:midpoint]
        yield rendered[midpoint:]

    async def translate_once(self, request):
        self.requests.append(request)
        return TranslationResult(
            text=self._render(request),
            provider=self.provider_name,
            model_name=self.model_name,
        )


@pytest.mark.asyncio
async def test_e2e_zenkb_open_locate_translate_edit_and_sync_inherits_translations():
    pages_rev_1 = [
        {
            "page_number": 1,
            "text": PARAGRAPH_CHANGED + "\n\n" + FORMULA_PARAGRAPH,
        },
        {"page_number": 2, "text": RELATION_PARAGRAPH},
    ]
    pages_rev_2 = [
        {
            "page_number": 1,
            "text": PARAGRAPH_CHANGED_NEW + "\n\n" + FORMULA_PARAGRAPH,
        },
        {"page_number": 2, "text": RELATION_PARAGRAPH},
    ]
    client = MutableZenKBClient(
        collection_id=COL_1,
        document_id=DOC_1,
        title="弹性力学选读",
        pages_by_revision={"rev-1": pages_rev_1, "rev-2": pages_rev_2},
        initial_revision="rev-1",
    )
    session = ReaderFlowSession(
        spaces=[SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])]
    )
    app = _make_app(session, user=_user())
    provider = RecordingTranslationProvider()
    with (
        _permissions(),
        patch("app.routes.reader_routes.get_zenkb_client", lambda: client),
        patch(
            "app.routes.translation_routes.get_translation_provider",
            lambda: provider,
        ),
    ):
        opened = await _request(
            app,
            "POST",
            "/api/v1/reader/open",
            json={
                "search_space_id": SPACE_ID,
                "source_type": "zenkb",
                "source_id": DOC_1,
                "revision_id": "rev-1",
                "page": 2,
                "quote": "constitutive relation links stress and strain",
            },
        )
        assert opened.status_code == 200, opened.text
        open_body = opened.json()
        assert open_body["parse_status"] == "ready"
        assert open_body["initial_chapter_id"] is not None
        assert open_body["initial_block_id"] is not None
        item_id = open_body["item_id"]
        chapter_id = open_body["initial_chapter_id"]
        target_block_id = open_body["initial_block_id"]

        blocks_response = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/chapters/{chapter_id}/blocks",
        )
        assert blocks_response.status_code == 200, blocks_response.text
        blocks = blocks_response.json()["blocks"]
        assert len(blocks) == 3
        assert {block["locator"]["page_start"] for block in blocks} == {1, 2}
        target_block = next(block for block in blocks if block["id"] == target_block_id)
        assert target_block["source_text"] == RELATION_PARAGRAPH
        assert target_block["locator"]["page_start"] == 2
        formula_block = next(
            block for block in blocks if block["source_text"] == FORMULA_PARAGRAPH
        )
        assert FORMULA_EXPRESSION in formula_block["source_text"]

        term_response = await _request(
            app,
            "POST",
            "/api/v1/reader/glossary",
            json={
                "search_space_id": SPACE_ID,
                "reader_item_id": item_id,
                "source_term": "constitutive relation",
                "target_term": "本构关系",
                "notes": "continuum mechanics",
            },
        )
        assert term_response.status_code == 200, term_response.text
        assert term_response.json()["reader_item_id"] == item_id

        translated = await _request(
            app,
            "POST",
            f"/api/v1/reader/items/{item_id}/chapters/{chapter_id}/translate-stream",
            json={
                "block_ids": [block["id"] for block in blocks],
                "target_lang": "zh-CN",
                "style": "standard",
            },
        )
        assert translated.status_code == 200, translated.text
        frames = _parse_sse(translated.text)
        events = [payload for _, payload in frames]
        assert all(name == payload["event"] for name, payload in frames)
        block_done_events = [
            event for event in events if event["event"] == "block_done"
        ]
        assert len(block_done_events) == 3
        assert events[-1]["event"] == "stream_done"
        assert len(provider.requests) == 3

        formula_requests = [
            request for request in provider.requests if "[[PH_" in request.text
        ]
        assert len(formula_requests) == 1
        assert FORMULA_EXPRESSION not in formula_requests[0].text
        glossary_requests = [
            request for request in provider.requests if request.glossary
        ]
        assert len(glossary_requests) == 1
        assert [
            (entry.source_term, entry.target_term)
            for entry in glossary_requests[0].glossary
        ] == [("constitutive relation", "本构关系")]

        saved_translations = session.translations
        assert len(saved_translations) == 3
        formula_translation = next(
            translation
            for translation in saved_translations
            if translation.block_id == formula_block["id"]
        )
        assert FORMULA_EXPRESSION in formula_translation.translated_text
        assert "[[PH_" not in formula_translation.translated_text
        formula_done = next(
            event
            for event in block_done_events
            if event["block_id"] == formula_block["id"]
        )
        assert formula_done["translated_text"] == formula_translation.translated_text
        assert formula_done["translation"]["provider"] == "openai_compatible"
        assert formula_done["translation"]["model_name"] == "m4-fake-translator"
        relation_translation = next(
            translation
            for translation in saved_translations
            if translation.block_id == target_block_id
        )
        assert "本构关系" in relation_translation.translated_text
        assert relation_translation.is_user_edited is False

        edited = await _request(
            app,
            "PUT",
            f"/api/v1/reader/blocks/{formula_block['id']}/translation",
            json={
                "translated_text": MANUAL_FORMULA_TRANSLATION,
                "target_lang": "zh-CN",
                "style": "standard",
            },
        )
        assert edited.status_code == 200, edited.text
        edited_body = edited.json()
        assert edited_body["translated_text"] == MANUAL_FORMULA_TRANSLATION
        assert edited_body["is_user_edited"] is True
        assert edited_body["provider"] == "user"
        edited_updated_at = next(
            translation.updated_at
            for translation in session.translations
            if translation.block_id == formula_block["id"]
        )

        toc_before = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/toc",
            params={"target_lang": "zh-CN", "style": "standard"},
        )
        assert toc_before.status_code == 200, toc_before.text
        toc_before_body = toc_before.json()
        assert toc_before_body["stale"] is False
        assert toc_before_body["latest_revision_id"] == "rev-1"
        before_chapters = _flatten_chapters(toc_before_body["chapters"])
        assert before_chapters[0]["translation_status"] == "done"
        old_chapter_ids = {chapter.id for chapter in session.chapters}
        old_block_ids = {block.id for block in session.blocks}

        client.switch_revision("rev-2")
        toc_stale = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/toc",
            params={"target_lang": "zh-CN", "style": "standard"},
        )
        assert toc_stale.status_code == 200, toc_stale.text
        stale_body = toc_stale.json()
        assert stale_body["stale"] is True
        assert stale_body["latest_revision_id"] == "rev-2"

        synced = await _request(app, "POST", f"/api/v1/reader/items/{item_id}/sync")
        assert synced.status_code == 200, synced.text
        sync_body = synced.json()
        assert sync_body["synced"] is True
        assert sync_body["source_revision_id"] == "rev-2"
        assert sync_body["inherited_translations"] == 2
        assert sync_body["preserved_user_edits"] == 1
        assert sync_body["total_chapters"] == 1
        assert sync_body["total_blocks"] == 3

        assert len(session.translations) == 2
        new_blocks = session.blocks
        assert len(new_blocks) == 3
        assert {block.id for block in new_blocks}.isdisjoint(old_block_ids)
        assert {chapter.id for chapter in session.chapters}.isdisjoint(old_chapter_ids)
        new_by_text = {block.source_text: block for block in new_blocks}
        changed_block = new_by_text[PARAGRAPH_CHANGED_NEW]
        new_formula_block = new_by_text[FORMULA_PARAGRAPH]
        new_relation_block = new_by_text[RELATION_PARAGRAPH]
        assert all(
            translation.block_id != changed_block.id
            for translation in session.translations
        )
        inherited_manual = next(
            translation
            for translation in session.translations
            if translation.block_id == new_formula_block.id
        )
        assert inherited_manual.translated_text == MANUAL_FORMULA_TRANSLATION
        assert inherited_manual.is_user_edited is True
        assert inherited_manual.provider == "user"
        assert inherited_manual.model_name == "manual"
        assert inherited_manual.updated_at == edited_updated_at
        inherited_machine = next(
            translation
            for translation in session.translations
            if translation.block_id == new_relation_block.id
        )
        assert inherited_machine.translated_text == (
            relation_translation.translated_text
        )
        assert inherited_machine.is_user_edited is False
        assert inherited_machine.provider == "openai_compatible"
        assert inherited_machine.model_name == "m4-fake-translator"

        toc_after = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/toc",
            params={"target_lang": "zh-CN", "style": "standard"},
        )
        assert toc_after.status_code == 200, toc_after.text
        toc_after_body = toc_after.json()
        assert toc_after_body["stale"] is False
        assert toc_after_body["latest_revision_id"] == "rev-2"
        after_chapter = _flatten_chapters(toc_after_body["chapters"])[0]
        assert after_chapter["id"] not in old_chapter_ids
        assert after_chapter["translation_status"] == "partial"

        after_blocks_response = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/chapters/{after_chapter['id']}/blocks",
            params={"target_lang": "zh-CN", "style": "standard"},
        )
        assert after_blocks_response.status_code == 200, after_blocks_response.text
        after_blocks = {
            block["source_text"]: block
            for block in after_blocks_response.json()["blocks"]
        }
        assert after_blocks[PARAGRAPH_CHANGED_NEW]["translation"] is None
        assert after_blocks[FORMULA_PARAGRAPH]["translation"]["translated_text"] == (
            MANUAL_FORMULA_TRANSLATION
        )
        assert after_blocks[FORMULA_PARAGRAPH]["translation"]["is_user_edited"] is True
        assert after_blocks[RELATION_PARAGRAPH]["translation"] is not None
        assert (
            after_blocks[RELATION_PARAGRAPH]["translation"]["translated_text"]
            == relation_translation.translated_text
        )


@pytest.mark.asyncio
async def test_e2e_local_document_chunk_locator_and_progress_persistence():
    first_text = "Local documents preserve their original prose."
    target_text = "The second paragraph is the precise citation target."
    last_text = "A final paragraph closes the local note."
    blocknote = [
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": text, "styles": {}}],
            "children": [],
        }
        for text in (first_text, target_text, last_text)
    ]
    target_chunk = Chunk(
        id=701,
        document_id=12,
        content="  " + target_text.upper().replace(" ", "   ") + "\n",
    )
    other_chunk = Chunk(id=700, document_id=12, content=first_text)
    document = Document(
        id=12,
        search_space_id=SPACE_ID,
        title="本地研究笔记",
        document_type="NOTE",
        content="summary only",
        content_hash="local-document-content-hash-12",
        blocknote_document=blocknote,
    )
    document.chunks = [other_chunk, target_chunk]
    session = ReaderFlowSession(
        documents=[document],
        chunks=[other_chunk, target_chunk],
        spaces=[SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[])],
    )
    app = _make_app(session, user=_user())
    with _permissions():
        opened = await _request(
            app,
            "POST",
            "/api/v1/reader/open",
            json={
                "search_space_id": SPACE_ID,
                "source_type": "local",
                "source_id": "12",
                "chunk_id": str(target_chunk.id),
                "quote": target_text,
            },
        )
        assert opened.status_code == 200, opened.text
        body = opened.json()
        assert body["parse_status"] == "ready"
        item_id = body["item_id"]
        chapter_id = body["initial_chapter_id"]
        block_id = body["initial_block_id"]
        assert chapter_id is not None
        assert block_id is not None
        blocks_response = await _request(
            app,
            "GET",
            f"/api/v1/reader/items/{item_id}/chapters/{chapter_id}/blocks",
        )
        assert blocks_response.status_code == 200, blocks_response.text
        blocks = blocks_response.json()["blocks"]
        assert len(blocks) == 3
        target_block = next(block for block in blocks if block["id"] == block_id)
        assert target_block["source_text"] == target_text
        assert session.items[0].source_type == "local_document"

        reopened = await _request(
            app,
            "POST",
            "/api/v1/reader/open",
            json={
                "search_space_id": SPACE_ID,
                "source_type": "local",
                "source_id": "12",
                "chunk_id": str(target_chunk.id),
            },
        )
        assert reopened.status_code == 200, reopened.text
        reopened_body = reopened.json()
        assert reopened_body["item_id"] == item_id
        assert reopened_body["initial_chapter_id"] == chapter_id
        assert reopened_body["initial_block_id"] == block_id
        assert len(session.items) == 1

        initial = await _request(app, "GET", f"/api/v1/reader/items/{item_id}/progress")
        assert initial.status_code == 200, initial.text
        assert initial.json()["progress_percent"] == 0.0
        assert initial.json()["bookmarks"] == []

        bookmark = {
            "chapter_id": chapter_id,
            "block_id": block_id,
            "label": "Precise target",
            "note": "Keep this note",
            "created_at": "2026-12-22T09:00:00Z",
        }
        saved = await _request(
            app,
            "PUT",
            f"/api/v1/reader/items/{item_id}/progress",
            json={
                "last_chapter_id": chapter_id,
                "last_block_id": block_id,
                "progress_percent": 42.5,
                "bookmarks": [bookmark],
                "view_prefs": {"font_size": "L", "mode": "original"},
            },
        )
        assert saved.status_code == 200, saved.text
        saved_body = saved.json()
        assert saved_body["last_chapter_id"] == chapter_id
        assert saved_body["last_block_id"] == block_id
        assert saved_body["bookmarks"] == [bookmark]
        assert saved_body["view_prefs"] == {"font_size": "L", "mode": "original"}

        reread = await _request(app, "GET", f"/api/v1/reader/items/{item_id}/progress")
        assert reread.status_code == 200, reread.text
        reread_body = reread.json()
        assert reread_body["progress_percent"] == 42.5
        assert reread_body["last_chapter_id"] == chapter_id
        assert reread_body["last_block_id"] == block_id
        assert reread_body["bookmarks"] == [bookmark]
        stored = session.progresses
        assert len(stored) == 1
        assert stored[0].user_id == USER_ID
        assert stored[0].reader_item_id == item_id


@pytest.mark.asyncio
async def test_e2e_feature_flag_gradual_rollback(monkeypatch):
    session = ReaderFlowSession(
        items=[
            ReaderItem(
                id=10,
                search_space_id=SPACE_ID,
                source_type="uploaded_book",
                source_id="src-flag-10",
                source_revision_id="rev-flag",
                title="Flag Reader Item",
                kind="article",
                format="markdown",
                source_lang="en",
                parse_status="ready",
                total_chapters=1,
                total_blocks=1,
            )
        ],
        chapters=[
            ReaderChapter(
                id=20,
                reader_item_id=10,
                chapter_key="section-1",
                order_index=0,
                level=1,
                title="Chapter One",
                block_count=1,
                char_count=22,
            )
        ],
        blocks=[
            ReaderBlock(
                id=30,
                reader_item_id=10,
                chapter_id=20,
                order_index=0,
                block_type="paragraph",
                source_text="Reader still works.",
                content_hash=_hash("Reader still works."),
                translatable=True,
            )
        ],
        spaces=[SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1])],
    )
    app = _make_app(session, user=_user())
    with _permissions():
        monkeypatch.setattr(config, "TRANSLATION_ENABLED", False)
        stream = await _request(
            app,
            "POST",
            "/api/v1/reader/items/10/chapters/20/translate-stream",
            json={
                "block_ids": [30],
                "target_lang": "zh-CN",
                "style": "standard",
            },
        )
        assert stream.status_code == 503
        jobs_get = await _request(app, "GET", "/api/v1/reader/items/10/translate-jobs")
        assert jobs_get.status_code == 503
        jobs_post = await _request(
            app,
            "POST",
            "/api/v1/reader/items/10/translate-jobs",
            json={"target_lang": "zh-CN", "style": "standard"},
        )
        assert jobs_post.status_code == 503
        assert len(session.jobs) == 0

        items = await _request(
            app,
            "GET",
            "/api/v1/reader/items",
            params={"search_space_id": SPACE_ID},
        )
        assert items.status_code == 200, items.text
        assert items.json()["total"] == 1
        toc = await _request(app, "GET", "/api/v1/reader/items/10/toc")
        assert toc.status_code == 200, toc.text
        assert toc.json()["chapters"][0]["block_count"] == 1
        blocks = await _request(
            app,
            "GET",
            "/api/v1/reader/items/10/chapters/20/blocks",
        )
        assert blocks.status_code == 200, blocks.text
        assert blocks.json()["blocks"][0]["source_text"] == "Reader still works."

        monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
        monkeypatch.setattr(config, "READER_ENABLED", False)
        snapshot = ZenKBStatusSnapshotFactory.ready(COL_1)
        status_client = SimpleNamespace(refresh_status=lambda: _async_value(snapshot))
        with patch("app.routes.zenkb_routes.get_zenkb_client", lambda: status_client):
            disabled_requests = [
                (
                    "GET",
                    "/api/v1/reader/items",
                    {"params": {"search_space_id": SPACE_ID}},
                ),
                ("GET", "/api/v1/reader/items/10/toc", {}),
                ("GET", "/api/v1/reader/items/10/chapters/20/blocks", {}),
                ("GET", "/api/v1/reader/translation/status", {}),
                ("GET", "/api/v1/reader/items/10/translate-jobs", {}),
                (
                    "GET",
                    "/api/v1/reader/glossary",
                    {"params": {"search_space_id": SPACE_ID}},
                ),
                (
                    "POST",
                    "/api/v1/reader/items/10/chapters/20/translate-stream",
                    {
                        "json": {
                            "block_ids": [30],
                            "target_lang": "zh-CN",
                            "style": "standard",
                        }
                    },
                ),
            ]
            for method, url, kwargs in disabled_requests:
                disabled = await _request(app, method, url, **kwargs)
                assert disabled.status_code == 503, (url, disabled.text)
            zenkb_status = await _request(app, "GET", "/api/v1/zenkb/status")
            assert zenkb_status.status_code == 200, zenkb_status.text
            assert zenkb_status.json()["ready"] is True
        # Historical reader and translation rows stay untouched while disabled.
        assert len(session.items) == 1
        assert len(session.chapters) == 1
        assert len(session.blocks) == 1
        assert session.translations == []


async def _async_value(value):
    return value


@pytest.mark.asyncio
async def test_e2e_cross_space_isolation_for_glossary_sync_and_reader_items():
    client = MutableZenKBClient(
        collection_id=COL_1,
        document_id=DOC_1,
        title="Space A Book",
        pages_by_revision={
            "rev-a": [{"page_number": 1, "text": "Scoped content for space A."}]
        },
        initial_revision="rev-a",
    )
    # Both collections are authorized upstream; spaces bind to different ones.
    client.snapshot = ZenKBStatusSnapshotFactory.ready(COL_1, COL_B)
    item_a = ReaderItem(
        id=101,
        search_space_id=SPACE_ID,
        source_type="zenkb",
        source_id=DOC_1,
        source_collection_id=COL_1,
        source_revision_id="rev-a",
        title="Space A Book",
        kind="book",
        format="zenkb_text",
        source_lang="en",
        parse_status="ready",
        total_chapters=1,
        total_blocks=1,
    )
    item_b = ReaderItem(
        id=102,
        search_space_id=SPACE_B_ID,
        source_type="zenkb",
        source_id=DOC_B,
        source_collection_id=COL_B,
        source_revision_id="rev-b",
        title="Space B Book",
        kind="book",
        format="zenkb_text",
        source_lang="en",
        parse_status="ready",
        total_chapters=1,
        total_blocks=1,
    )
    forbidden_scope_item = ReaderItem(
        id=103,
        search_space_id=SPACE_ID,
        source_type="zenkb",
        source_id=DOC_B,
        source_collection_id=COL_B,
        source_revision_id="rev-b",
        title="Collection Outside Space Scope",
        kind="book",
        format="zenkb_text",
        source_lang="en",
        parse_status="ready",
        total_chapters=0,
        total_blocks=0,
    )
    text_a = "Scoped content for space A."
    text_b = "Private content for space B."
    chapter_a = ReaderChapter(
        id=201,
        reader_item_id=101,
        chapter_key="section-1",
        order_index=0,
        level=1,
        title="Space A Chapter",
        block_count=1,
        char_count=len(text_a),
    )
    chapter_b = ReaderChapter(
        id=202,
        reader_item_id=102,
        chapter_key="section-1",
        order_index=0,
        level=1,
        title="Space B Chapter",
        block_count=1,
        char_count=len(text_b),
    )
    block_a = ReaderBlock(
        id=301,
        reader_item_id=101,
        chapter_id=201,
        order_index=0,
        block_type="paragraph",
        source_text=text_a,
        content_hash=_hash(text_a),
        translatable=True,
    )
    block_b = ReaderBlock(
        id=302,
        reader_item_id=102,
        chapter_id=202,
        order_index=0,
        block_type="paragraph",
        source_text=text_b,
        content_hash=_hash(text_b),
        translatable=True,
    )
    term_a = ReaderGlossaryTerm(
        id=401,
        search_space_id=SPACE_ID,
        reader_item_id=101,
        source_term="energy",
        target_term="能量",
    )
    term_b = ReaderGlossaryTerm(
        id=402,
        search_space_id=SPACE_B_ID,
        reader_item_id=102,
        source_term="mass",
        target_term="质量",
    )
    global_a = ReaderGlossaryTerm(
        id=403,
        search_space_id=SPACE_ID,
        reader_item_id=None,
        source_term="force",
        target_term="力",
    )
    global_b = ReaderGlossaryTerm(
        id=404,
        search_space_id=SPACE_B_ID,
        reader_item_id=None,
        source_term="work",
        target_term="功",
    )
    spaces = [
        SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[COL_1]),
        SimpleNamespace(id=SPACE_B_ID, zenkb_collection_ids=[COL_B]),
    ]
    session = ReaderFlowSession(
        items=[item_a, item_b, forbidden_scope_item],
        chapters=[chapter_a, chapter_b],
        blocks=[block_a, block_b],
        glossary_terms=[term_a, term_b, global_a, global_b],
        spaces=spaces,
    )
    allowed_spaces = {
        str(USER_ID): {SPACE_ID},
        str(USER_B_ID): {SPACE_B_ID},
    }
    permission_calls = []

    async def scoped_permission(session, user, space_id, permission, message):
        permission_calls.append((str(user.id), space_id, permission))
        if space_id not in allowed_spaces.get(str(user.id), set()):
            raise HTTPException(status_code=403, detail=message)

    current_user = {"value": _user(USER_ID)}
    app = _make_app(session, user_getter=lambda: current_user["value"])
    with (
        _permissions(scoped_permission),
        patch("app.routes.reader_routes.get_zenkb_client", lambda: client),
    ):
        own_items = await _request(
            app,
            "GET",
            "/api/v1/reader/items",
            params={"search_space_id": SPACE_ID},
        )
        assert own_items.status_code == 200, own_items.text
        assert {item["id"] for item in own_items.json()["items"]} == {101, 103}
        other_items = await _request(
            app,
            "GET",
            "/api/v1/reader/items",
            params={"search_space_id": SPACE_B_ID},
        )
        assert other_items.status_code == 403
        assert (
            await _request(app, "GET", "/api/v1/reader/items/102")
        ).status_code == 403
        assert (
            await _request(app, "GET", "/api/v1/reader/items/102/toc")
        ).status_code == 403
        assert (
            await _request(
                app,
                "GET",
                "/api/v1/reader/items/102/chapters/202/blocks",
            )
        ).status_code == 403
        own_toc = await _request(app, "GET", "/api/v1/reader/items/101/toc")
        assert own_toc.status_code == 200, own_toc.text

        assert (
            await _request(app, "POST", "/api/v1/reader/items/102/sync")
        ).status_code == 403
        # In-space RBAC passes, but the item's ZenKB collection is outside
        # this space's allowed collection scope: reject before metadata fetch.
        metadata_before_forbidden_sync = client.metadata_calls
        forbidden_collection_sync = await _request(
            app, "POST", "/api/v1/reader/items/103/sync"
        )
        assert forbidden_collection_sync.status_code == 403
        assert client.metadata_calls == metadata_before_forbidden_sync
        own_sync = await _request(app, "POST", "/api/v1/reader/items/101/sync")
        assert own_sync.status_code == 200, own_sync.text
        assert own_sync.json()["synced"] is False

        denied_stream = await _request(
            app,
            "POST",
            "/api/v1/reader/items/102/chapters/202/translate-stream",
            json={
                "block_ids": [302],
                "target_lang": "zh-CN",
                "style": "standard",
            },
        )
        assert denied_stream.status_code == 403
        denied_edit = await _request(
            app,
            "PUT",
            "/api/v1/reader/blocks/302/translation",
            json={
                "translated_text": "越权修改",
                "target_lang": "zh-CN",
                "style": "standard",
            },
        )
        assert denied_edit.status_code == 403
        denied_job = await _request(
            app,
            "POST",
            "/api/v1/reader/items/102/translate-jobs",
            json={"target_lang": "zh-CN", "style": "standard"},
        )
        assert denied_job.status_code == 403
        assert session.translations == []
        assert session.jobs == []

        denied_glossary_read = await _request(
            app,
            "GET",
            "/api/v1/reader/glossary",
            params={"search_space_id": SPACE_B_ID},
        )
        assert denied_glossary_read.status_code == 403
        own_glossary = await _request(
            app,
            "GET",
            "/api/v1/reader/glossary",
            params={"search_space_id": SPACE_ID},
        )
        assert own_glossary.status_code == 200, own_glossary.text
        assert {term["id"] for term in own_glossary.json()} == {401, 403}
        cross_item_glossary = await _request(
            app,
            "GET",
            "/api/v1/reader/glossary",
            params={"search_space_id": SPACE_ID, "reader_item_id": 102},
        )
        assert cross_item_glossary.status_code == 403
        denied_glossary_create = await _request(
            app,
            "POST",
            "/api/v1/reader/glossary",
            json={
                "search_space_id": SPACE_ID,
                "reader_item_id": 102,
                "source_term": "illegal",
                "target_term": "越权",
            },
        )
        assert denied_glossary_create.status_code == 403
        denied_other_space_create = await _request(
            app,
            "POST",
            "/api/v1/reader/glossary",
            json={
                "search_space_id": SPACE_B_ID,
                "source_term": "illegal-global",
                "target_term": "越权全局",
            },
        )
        assert denied_other_space_create.status_code == 403
        denied_delete = await _request(app, "DELETE", "/api/v1/reader/glossary/402")
        assert denied_delete.status_code == 403
        assert any(term.id == 402 for term in session.glossary_terms)
        allowed_create = await _request(
            app,
            "POST",
            "/api/v1/reader/glossary",
            json={
                "search_space_id": SPACE_ID,
                "reader_item_id": 101,
                "source_term": "strain",
                "target_term": "应变",
                "notes": "mechanics",
            },
        )
        assert allowed_create.status_code == 200, allowed_create.text
        assert allowed_create.json()["reader_item_id"] == 101
        assert len(session.glossary_terms) == 5
        assert permission_calls

        current_user["value"] = _user(USER_B_ID)
        user_b_items = await _request(
            app,
            "GET",
            "/api/v1/reader/items",
            params={"search_space_id": SPACE_B_ID},
        )
        assert user_b_items.status_code == 200, user_b_items.text
        assert {item["id"] for item in user_b_items.json()["items"]} == {102}
        user_b_glossary = await _request(
            app,
            "GET",
            "/api/v1/reader/glossary",
            params={"search_space_id": SPACE_B_ID},
        )
        assert user_b_glossary.status_code == 200, user_b_glossary.text
        assert {term["id"] for term in user_b_glossary.json()} == {402, 404}
        assert current_user["value"].id == USER_B_ID
