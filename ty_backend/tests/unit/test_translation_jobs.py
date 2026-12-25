"""Tests for Celery pre-translation jobs, cancellation, and ZenKB status hydration."""

from __future__ import annotations

import asyncio
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    BlockTranslation,
    Permission,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    TranslationJob,
    get_async_session,
)
from app.services.translation.base import (
    TranslationRateLimitError,
    TranslationResult,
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

    def scalar(self):
        return self._scalars[0] if self._scalars else None


class FakeSession:
    next_id = 4000

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if getattr(statement, "is_update", False):
            for key, value in statement.compile().params.items():
                if key in {"status", "celery_task_id", "error_message"}:
                    setattr(
                        self.job if hasattr(self, "job") else self.objects[0],
                        key,
                        value,
                    )
            return SimpleNamespace(rowcount=1)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)

    async def flush(self):
        self.flushes += 1
        for obj in self.objects:
            if getattr(obj, "id", None) is None and isinstance(
                obj, TranslationJob | BlockTranslation | ReaderGlossaryTerm
            ):
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, _obj):
        return None


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return False


class JobProvider:
    provider_name = "openai_compatible"
    model_name = "job-model"
    placeholder_mode = "llm"

    def __init__(self, delay=0.0, fail_texts=None):
        self.delay = delay
        self.fail_texts = set(fail_texts or [])
        self.calls = []
        self.active = 0
        self.max_active = 0

    async def translate_once(self, req):
        self.calls.append(req.text)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if req.text in self.fail_texts:
                raise TranslationRateLimitError("HTTP 429")
            return TranslationResult(
                text=f"译文: {req.text}",
                provider=self.provider_name,
                model_name=self.model_name,
            )
        finally:
            self.active -= 1


def _item(item_id=10):
    return ReaderItem(
        id=item_id,
        search_space_id=SPACE_ID,
        source_type="uploaded_book",
        source_id=f"src-{item_id}",
        title="Job Book",
        kind="book",
        format="epub",
        source_lang="en",
        parse_status="ready",
    )


def _chapter(chapter_id=20, *, order_index=0, title="Chapter", locator=None):
    return ReaderChapter(
        id=chapter_id,
        reader_item_id=10,
        chapter_key=f"ch-{chapter_id}",
        order_index=order_index,
        level=1,
        title=title,
        locator=locator,
        block_count=0,
        char_count=0,
    )


def _block(
    block_id,
    text,
    *,
    chapter_id=20,
    order_index=0,
    translatable=True,
    content_hash=None,
):
    return ReaderBlock(
        id=block_id,
        reader_item_id=10,
        chapter_id=chapter_id,
        order_index=order_index,
        block_type="paragraph" if translatable else "code",
        source_text=text,
        content_hash=content_hash or f"hash-{block_id}",
        translatable=translatable,
    )


def _cached(block, *, text="已有译文", is_user_edited=False):
    return BlockTranslation(
        id=3000 + block.id,
        block_id=block.id,
        reader_item_id=10,
        chapter_id=block.chapter_id,
        content_hash=block.content_hash,
        target_lang="zh-CN",
        style="standard",
        translated_text=text,
        provider="openai_compatible",
        model_name="job-model",
        is_user_edited=is_user_edited,
    )


def _job(job_id=501, **overrides):
    values = {
        "id": job_id,
        "search_space_id": SPACE_ID,
        "reader_item_id": 10,
        "chapter_id": None,
        "target_lang": "zh-CN",
        "style": "standard",
        "status": "queued",
        "total_blocks": 0,
        "completed_blocks": 0,
        "skipped_blocks": 0,
        "failed_blocks": 0,
        "celery_task_id": None,
        "error_message": None,
        "created_by_id": USER_1,
    }
    values.update(overrides)
    return TranslationJob(**values)


def _app(session, dispatcher=None):
    from app.infrastructure.tasks.dispatcher import get_task_dispatcher
    from app.routes.translation_routes import router as translation_router

    app = FastAPI()
    app.include_router(translation_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_1)
    if dispatcher is not None:
        app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    return app


async def _request(app, method, url, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


@pytest.fixture(autouse=True)
def _enabled_config(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_MAX_CONCURRENCY", 3)
    with patch(
        "app.routes.translation_routes.check_permission", new=AsyncMock()
    ) as check:
        yield check


@pytest.mark.asyncio
async def test_create_translation_job_dry_run_dispatch_and_duplicate_guard(monkeypatch):
    chapters = [
        _chapter(20, order_index=0, title="Introduction"),
        _chapter(
            21,
            order_index=1,
            title="References",
            locator={"is_references": True},
        ),
    ]
    b_hello = _block(101, "Hello world", chapter_id=20, order_index=0)
    b_code = _block(102, "print('x')", chapter_id=20, order_index=1, translatable=False)
    b_done = _block(103, "Already finished.", chapter_id=20, order_index=2)
    b_edited = _block(104, "Human polished.", chapter_id=20, order_index=3)
    b_ref = _block(105, "Reference entry.", chapter_id=21, order_index=0)
    blocks = [b_hello, b_code, b_done, b_edited, b_ref]
    translations = [_cached(b_done), _cached(b_edited, is_user_edited=True)]

    def dry_session():
        return FakeSession(
            [
                _Result(scalars=[_item()]),
                _Result(scalars=chapters),
                _Result(scalars=blocks),
                _Result(scalars=translations),
            ]
        )

    dry = await _request(
        _app(dry_session()),
        "POST",
        "/api/v1/reader/items/10/translate-jobs",
        json={"target_lang": "zh-CN", "style": "standard", "dry_run": True},
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["dry_run"] is True
    assert dry.json()["total_blocks"] == 1
    assert dry.json()["estimated_chars"] == len("Hello world")

    # Explicit opt-outs include edited paragraphs and reference chapters in the work.
    dry_include = await _request(
        _app(dry_session()),
        "POST",
        "/api/v1/reader/items/10/translate-jobs",
        json={
            "target_lang": "zh-CN",
            "style": "standard",
            "dry_run": True,
            "skip_references": False,
            "skip_user_edited": False,
        },
    )
    assert dry_include.status_code == 200, dry_include.text
    assert dry_include.json()["total_blocks"] == 3
    assert dry_include.json()["estimated_chars"] == len(
        "Hello world" + "Human polished." + "Reference entry."
    )

    session = FakeSession(
        [
            _Result(scalars=[_item()]),
            _Result(scalars=chapters),
            _Result(scalars=[]),  # active job duplicate guard
            _Result(scalars=blocks),
            _Result(scalars=translations),
        ]
    )
    dispatcher = SimpleNamespace(
        submit=AsyncMock(side_effect=lambda *args, task_id: task_id), revoke=AsyncMock()
    )
    created = await _request(
        _app(session, dispatcher),
        "POST",
        "/api/v1/reader/items/10/translate-jobs",
        json={"target_lang": "zh-CN", "style": "standard"},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "queued"
    assert body["total_blocks"] == 1
    assert body["skipped_blocks"] == 4
    assert body["estimated_chars"] == len("Hello world")
    job = next(obj for obj in session.objects if isinstance(obj, TranslationJob))
    assert job.reader_item_id == 10
    assert job.chapter_id is None
    assert job.status == "queued"
    assert job.total_blocks == 1
    dispatcher.submit.assert_awaited_once()
    name, args, kwargs = dispatcher.submit.await_args.args
    task_id = dispatcher.submit.await_args.kwargs["task_id"]
    assert name == "translate_reader_item_task"
    assert args == (job.id,)
    assert kwargs == {}
    assert UUID(task_id).version == 4

    duplicate = await _request(
        _app(
            FakeSession(
                [
                    _Result(scalars=[_item()]),
                    _Result(scalars=chapters),
                    _Result(scalars=[job]),
                ]
            )
        ),
        "POST",
        "/api/v1/reader/items/10/translate-jobs",
        json={"target_lang": "zh-CN", "style": "standard"},
    )
    assert duplicate.status_code == 409
    assert dispatcher.submit.await_count == 1


def test_translate_reader_item_task_runs_with_concurrency_limits_and_skips(monkeypatch):
    from app.services import translation_job

    monkeypatch.setattr(config, "TRANSLATION_MAX_CONCURRENCY", 3)
    ch_intro = _chapter(20, order_index=0, title="Introduction")
    ch_refs = _chapter(
        21, order_index=1, title="References", locator={"is_references": True}
    )
    pending_blocks = [
        _block(101 + index, f"Paragraph {index + 1}.", order_index=index)
        for index in range(6)
    ]
    code = _block(201, "print('skip')", order_index=6, translatable=False)
    done = _block(202, "Already finished.", order_index=7)
    edited = _block(203, "Human polished.", order_index=8)
    reference_block = _block(204, "Reference body.", chapter_id=21, order_index=0)
    all_blocks = [*pending_blocks, code, done, edited, reference_block]
    existing = [_cached(done), _cached(edited, is_user_edited=True)]
    job = _job(501, total_blocks=6, skipped_blocks=4)
    session = FakeSession(
        [
            _Result(scalars=[job]),  # load job
            _Result(scalars=[_item()]),  # item
            _Result(scalars=[ch_intro, ch_refs]),  # chapters
            _Result(scalars=all_blocks),  # pending-work block scan
            _Result(scalars=existing),  # current translations
            _Result(scalars=[]),  # glossary
            _Result(scalars=["running"]),  # batch 1 cancellation probe
            *[_Result(scalars=[]) for _ in range(5)],  # upserts in batch 1
            _Result(scalars=["running"]),  # batch 2 cancellation probe
            _Result(scalars=[]),  # upsert in batch 2
            _Result(scalars=["running"]),  # final cancellation probe
        ]
    )
    session.job = job
    provider = JobProvider(delay=0.01)

    def session_factory():
        return _SessionContext(session)

    monkeypatch.setattr(
        translation_job, "get_celery_session_maker", lambda: session_factory
    )
    monkeypatch.setattr(translation_job, "get_translation_provider", lambda: provider)
    from app.tasks.celery_tasks import translation_tasks

    result = translation_tasks.translate_reader_item_task.run(job.id)

    assert result is True
    assert job.status == "completed"
    assert job.total_blocks == 6
    assert job.completed_blocks == 6
    assert job.failed_blocks == 0
    assert job.skipped_blocks == 4
    assert job.error_message is None
    assert provider.calls == [f"Paragraph {index + 1}." for index in range(6)]
    assert provider.max_active <= 3
    assert provider.max_active >= 2
    saved = [obj for obj in session.objects if isinstance(obj, BlockTranslation)]
    assert len(saved) == 6
    assert {item.translated_text for item in saved} == {
        f"译文: Paragraph {index + 1}." for index in range(6)
    }
    assert all(item.target_lang == "zh-CN" for item in saved)
    assert session.commits >= 4


@pytest.mark.asyncio
async def test_cancel_translation_job_endpoint_sets_cancelled_with_update_permission(
    _enabled_config,
):
    job = _job(501, status="running", total_blocks=8, completed_blocks=3)
    session = FakeSession([_Result(scalars=[job])])
    response = await _request(
        _app(session),
        "POST",
        "/api/v1/reader/translate-jobs/501/cancel",
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    assert job.status == "cancelled"
    assert session.commits == 1
    check = _enabled_config
    assert any(
        call.args[3] == Permission.DOCUMENTS_UPDATE.value
        for call in check.await_args_list
    )


@pytest.mark.asyncio
async def test_background_task_stops_before_next_batch_when_status_cancelled(
    monkeypatch,
):
    from app.services import translation_job

    pending_blocks = [
        _block(301 + index, f"Long paragraph {index + 1}.", order_index=index)
        for index in range(7)
    ]
    job = _job(502, status="queued", total_blocks=7)
    session = FakeSession(
        [
            _Result(scalars=[job]),
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter(20)]),
            _Result(scalars=pending_blocks),
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(scalars=["running"]),  # batch 1 starts
            *[_Result(scalars=[]) for _ in range(5)],
            _Result(scalars=["cancelled"]),  # batch 2 must not start
        ]
    )
    provider = JobProvider()
    await translation_job._run_translation_job(session, job.id, provider=provider)

    assert provider.calls == [f"Long paragraph {index + 1}." for index in range(5)]
    assert job.completed_blocks == 5
    assert job.status == "cancelled"
    saved = [obj for obj in session.objects if isinstance(obj, BlockTranslation)]
    assert len(saved) == 5
    assert session.commits >= 3


@pytest.mark.asyncio
async def test_background_rate_limit_retries_twice_and_records_partial_failure(
    monkeypatch,
):
    from app.services import translation_job

    blocks = [
        _block(401, "Good one.", order_index=0),
        _block(402, "Rate limited block.", order_index=1),
        _block(403, "Good two.", order_index=2),
    ]
    job = _job(503, status="queued", total_blocks=3)
    session = FakeSession(
        [
            _Result(scalars=[job]),
            _Result(scalars=[_item()]),
            _Result(scalars=[_chapter(20)]),
            _Result(scalars=blocks),
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(scalars=["running"]),  # batch start
            _Result(scalars=[]),  # upsert good one
            _Result(scalars=[]),  # upsert good two
            _Result(scalars=["running"]),  # final cancellation probe
        ]
    )
    provider = JobProvider(fail_texts={"Rate limited block."})
    sleep_mock = AsyncMock()
    monkeypatch.setattr(config, "TRANSLATION_MAX_CONCURRENCY", 2)
    monkeypatch.setattr(translation_job, "_sleep_before_retry", sleep_mock)
    await translation_job._run_translation_job(session, job.id, provider=provider)

    assert job.status == "completed"
    assert job.completed_blocks == 2
    assert job.failed_blocks == 1
    assert job.skipped_blocks == 0
    assert provider.calls.count("Rate limited block.") == 3
    assert provider.calls.count("Good one.") == 1
    assert provider.calls.count("Good two.") == 1
    assert sleep_mock.await_count == 2
    attempts = [call.args[0] for call in sleep_mock.await_args_list]
    assert attempts == [0, 1]
    saved = [obj for obj in session.objects if isinstance(obj, BlockTranslation)]
    assert {item.translated_text for item in saved} == {
        "译文: Good one.",
        "译文: Good two.",
    }
    assert all(item.block_id != 402 for item in saved)


@pytest.mark.asyncio
async def test_zenkb_documents_hydrates_translation_status_from_reader_aggregate():
    from app.routes.zenkb_routes import (
        clear_zenkb_documents_cache,
        router as zenkb_router,
    )
    from app.services.zenkb_client import (
        ZenKBCollection,
        ZenKBStatusSnapshot,
    )

    col = "11111111-1111-1111-1111-111111111111"
    doc_done = "33333333-3333-3333-3333-333333333333"
    doc_partial = "44444444-4444-4444-4444-444444444444"
    doc_none = "55555555-5555-5555-5555-555555555555"
    doc_unlinked = "66666666-6666-6666-6666-666666666666"
    snapshot = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.2",
        collections=(ZenKBCollection(id=col, title="Engineering"),),
        reason="ok",
        supports_documents_list=True,
    )

    def doc_payload(doc_id, title):
        return {
            "document_id": doc_id,
            "revision_id": "revision-1",
            "collection_id": col,
            "title": title,
            "media_type": "application/pdf",
            "page_count": 12,
            "char_count": 1000,
            "tags": [],
            "updated_at": "2026-12-20T08:00:00Z",
        }

    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = snapshot
    mock_client.list_documents.return_value = {
        "items": [
            doc_payload(doc_done, "Done"),
            doc_payload(doc_partial, "Partial"),
            doc_payload(doc_none, "None"),
            doc_payload(doc_unlinked, "Unlinked"),
        ],
        "next_cursor": None,
        "total": 4,
    }
    space = SimpleNamespace(id=SPACE_ID, zenkb_collection_ids=[col])
    session = FakeSession(
        [
            _Result(scalars=[space]),  # _load_search_space
            _Result(
                rows=[
                    (10, doc_done, 25.0),
                    (11, doc_partial, None),
                    (12, doc_none, None),
                ]
            ),  # progress hydration
            _Result(rows=[(10, 4, 4), (11, 4, 1), (12, 4, 0)]),  # aggregate
        ]
    )

    class _ProgressRow(tuple):
        pass

    # Make the progress rows indexable just like SQLAlchemy Row objects.
    session.results[1] = _Result(
        rows=[
            _ProgressRow((10, doc_done, 25.0)),
            _ProgressRow((11, doc_partial, None)),
            _ProgressRow((12, doc_none, None)),
        ]
    )

    app = FastAPI()
    app.include_router(zenkb_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_1)
    clear_zenkb_documents_cache()
    try:
        with (
            patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
            patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
            patch(
                "app.routes.zenkb_routes.get_zenkb_client",
                return_value=mock_client,
            ),
        ):
            response = await _request(
                app,
                "GET",
                "/api/v1/zenkb/documents",
                params={"search_space_id": SPACE_ID},
            )
    finally:
        clear_zenkb_documents_cache()
    assert response.status_code == 200, response.text
    items = {item["document_id"]: item for item in response.json()["items"]}
    assert items[doc_done]["reader_item_id"] == 10
    assert items[doc_done]["translation_status"] == "done"
    assert items[doc_partial]["translation_status"] == "partial"
    assert items[doc_none]["translation_status"] == "none"
    assert items[doc_unlinked]["translation_status"] is None
    assert len(session.statements) == 3
