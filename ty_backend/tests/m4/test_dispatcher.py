"""T1: routes depend on a replaceable dispatcher and preserve translation behavior."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.config import config
from app.db import (
    BlockTranslation,
    Permission,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    TranslationJob,
    get_async_session,
)
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    TaskDispatcher,
    TaskSnapshot,
    get_task_dispatcher,
)
from app.infrastructure.tasks.namespace import (
    TASK_FINGERPRINT_HEADER,
    TASK_INSTANCE_HEADER,
    set_active_task_namespace,
)
from app.services.translation.base import TranslationResult
from app.users import current_active_user

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
SPACE_ID = 5


@dataclass
class _Scalars:
    values: list

    def first(self):
        return self.values[0] if self.values else None

    def all(self):
        return list(self.values)


class _Result:
    def __init__(self, scalars=None):
        self._scalars = list(scalars or [])

    def scalars(self):
        return _Scalars(self._scalars)


class _Session:
    next_id = 7000

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.objects = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, _statement):
        if getattr(_statement, "is_update", False):
            for obj in self.objects:
                for key, value in _statement.compile().params.items():
                    if key in {"error_message", "status"}:
                        setattr(obj, key, value)
            return SimpleNamespace(rowcount=1)
        if not self.results:
            return _Result()
        return self.results.popleft()

    def add(self, obj):
        self.objects.append(obj)

    async def commit(self):
        for obj in self.objects:
            if getattr(obj, "id", None) is None:
                _Session.next_id += 1
                obj.id = _Session.next_id
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, _obj):
        return None


@dataclass(frozen=True)
class _Call:
    name: str
    args: tuple
    kwargs: dict
    task_id: str


@dataclass
class _RecordingDispatcher:
    calls: list = field(default_factory=list)
    revocations: list = field(default_factory=list)
    states: dict = field(default_factory=dict)
    submit_error: Exception | None = None
    state_error: Exception | None = None

    async def submit(self, name, args, kwargs, *, task_id):
        if self.submit_error is not None:
            raise self.submit_error
        self.calls.append(_Call(name, args, dict(kwargs), task_id))
        return task_id

    async def revoke(self, task_id, *, terminate=False):
        self.revocations.append((task_id, terminate))

    async def state(self, task_id):
        if self.state_error is not None:
            raise self.state_error
        return self.states.get(
            task_id, TaskSnapshot(state="PENDING", result=None, error=None)
        )


def _item():
    return ReaderItem(
        id=10,
        search_space_id=SPACE_ID,
        source_type="uploaded_book",
        source_id="src-10",
        title="Dispatching",
        kind="book",
        format="epub",
        source_lang="en",
        parse_status="ready",
    )


def _chapter():
    return ReaderChapter(
        id=20,
        reader_item_id=10,
        chapter_key="ch-20",
        order_index=0,
        level=1,
        title="Chapter",
        block_count=0,
        char_count=0,
    )


def _block(block_id=101, text="Hello world"):
    return ReaderBlock(
        id=block_id,
        reader_item_id=10,
        chapter_id=20,
        order_index=0,
        block_type="paragraph",
        source_text=text,
        content_hash=f"hash-{block_id}",
        translatable=True,
    )


def _app(session, dispatcher):
    from app.routes.translation_routes import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher
    return app


async def _post(app, url, body):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.post(url, json=body)


def _creation_session(*, active=None):
    return _Session(
        [
            _Result([_item()]),
            _Result([_chapter()]),
            _Result([active] if active is not None else []),
            _Result([_block()]),
            _Result([]),
        ]
    )


@pytest.mark.asyncio
async def test_translation_dispatch_contract(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    dispatcher = _RecordingDispatcher()
    sessions = [_creation_session(), _creation_session()]
    with patch(
        "app.routes.translation_routes.check_permission", new=AsyncMock()
    ) as permission:
        for session, overrides in zip(
            sessions,
            ({}, {"skip_references": False, "skip_user_edited": False}),
            strict=True,
        ):
            response = await _post(
                _app(session, dispatcher),
                "/api/v1/reader/items/10/translate-jobs",
                {"target_lang": "zh-CN", "style": "standard", **overrides},
            )
            assert response.status_code == 200, response.text
            job = next(
                obj for obj in session.objects if isinstance(obj, TranslationJob)
            )
            assert response.json()["celery_task_id"] == job.celery_task_id
            assert job.celery_task_id
            assert permission.await_count >= 1
            assert any(
                call.args[3] == Permission.DOCUMENTS_UPDATE.value
                for call in permission.await_args_list
            )

    assert len(dispatcher.calls) == 2
    jobs = [
        next(obj for obj in session.objects if isinstance(obj, TranslationJob))
        for session in sessions
    ]
    assert dispatcher.calls[0].name == "translate_reader_item_task"
    assert dispatcher.calls[0].args == (jobs[0].id,)
    assert dispatcher.calls[0].kwargs == {}
    assert dispatcher.calls[1].args == (jobs[1].id,)
    assert dispatcher.calls[1].kwargs == {
        "skip_references": False,
        "skip_user_edited": False,
    }
    assert all(
        call.task_id == job.celery_task_id
        for call, job in zip(dispatcher.calls, jobs, strict=True)
    )
    assert all(UUID(job.celery_task_id).version == 4 for job in jobs)


@pytest.mark.asyncio
async def test_unauthorized_translation_does_not_dispatch(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    dispatcher = _RecordingDispatcher()
    session = _Session([_Result([_item()])])
    denied = HTTPException(status_code=403, detail="not allowed")
    with patch(
        "app.routes.translation_routes.check_permission",
        new=AsyncMock(side_effect=denied),
    ):
        response = await _post(
            _app(session, dispatcher),
            "/api/v1/reader/items/10/translate-jobs",
            {"target_lang": "zh-CN", "style": "standard"},
        )
    assert response.status_code == 403
    assert dispatcher.calls == []
    assert not any(isinstance(obj, TranslationJob) for obj in session.objects)


@pytest.mark.asyncio
async def test_dispatch_failure_marks_job_failed_without_leaking_credentials(
    monkeypatch,
):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    secret = "redis://user:top-secret@example.invalid:6379/9"
    dispatcher = _RecordingDispatcher(
        submit_error=DispatchUnavailable("Task execution service is unavailable")
    )
    session = _creation_session()
    with patch("app.routes.translation_routes.check_permission", new=AsyncMock()):
        response = await _post(
            _app(session, dispatcher),
            "/api/v1/reader/items/10/translate-jobs",
            {"target_lang": "zh-CN", "style": "standard"},
        )
    assert response.status_code == 503
    assert secret not in response.text
    job = next(obj for obj in session.objects if isinstance(obj, TranslationJob))
    assert job.status == "failed"
    assert job.error_message
    assert "top-secret" not in job.error_message
    assert "example.invalid" not in job.error_message
    # The row is committed before submit so a failed broker call leaves a real
    # failed state rather than rolling the user's job back into thin air.
    assert job.celery_task_id
    assert session.commits >= 2


@pytest.mark.asyncio
async def test_cancelled_translation_does_not_dispatch_or_regress_progress(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    dispatcher = _RecordingDispatcher()
    job = TranslationJob(
        id=501,
        search_space_id=SPACE_ID,
        reader_item_id=10,
        target_lang="zh-CN",
        style="standard",
        status="running",
        total_blocks=8,
        completed_blocks=3,
        skipped_blocks=0,
        failed_blocks=0,
        celery_task_id="execution-501",
        created_by_id=USER_ID,
    )
    session = _Session([_Result([job])])
    with patch("app.routes.translation_routes.check_permission", new=AsyncMock()):
        response = await _post(
            _app(session, dispatcher),
            "/api/v1/reader/translate-jobs/501/cancel",
            None,
        )
    assert response.status_code == 200, response.text
    assert job.status == "cancelled"
    assert job.completed_blocks == 3
    assert response.json()["status"] == "cancelled"
    assert response.json()["completed_blocks"] == 3
    assert dispatcher.revocations == [("execution-501", True)]
    assert dispatcher.calls == []

    from app.services import translation_job

    provider = SimpleNamespace()
    session.results.append(_Result([job]))
    handled = await translation_job._run_translation_job(
        session,
        job.id,
        provider=provider,
        skip_references=True,
        skip_user_edited=True,
        task_id="execution-501",
    )
    assert handled is True
    assert job.status == "cancelled"
    assert job.completed_blocks == 3
    assert session.commits == 1
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_shared_handler_translates_one_block_and_keeps_manual_text(monkeypatch):
    from app.services import translation_job

    block = _block(102, "One paragraph.")
    manual = BlockTranslation(
        id=3001,
        block_id=102,
        reader_item_id=10,
        chapter_id=20,
        content_hash=block.content_hash,
        target_lang="zh-CN",
        style="standard",
        translated_text="人工译文",
        provider="human",
        model_name="manual",
        is_user_edited=True,
    )
    job = TranslationJob(
        id=502,
        search_space_id=SPACE_ID,
        reader_item_id=10,
        target_lang="zh-CN",
        style="standard",
        status="queued",
        total_blocks=1,
        completed_blocks=0,
        skipped_blocks=0,
        failed_blocks=0,
        celery_task_id="execution-502",
        created_by_id=USER_ID,
    )
    session = _Session(
        [
            _Result([job]),
            _Result([_item()]),
            _Result([_chapter()]),
            _Result([block]),
            _Result([manual]),
            _Result([]),
            _Result(["running"]),
            _Result([]),
            _Result(["running"]),
        ]
    )

    class Provider:
        provider_name = "test"
        model_name = "deterministic"
        placeholder_mode = "none"

        def __init__(self):
            self.calls = []

        async def translate_once(self, request):
            self.calls.append(request.text)
            return TranslationResult(
                text="Translated once.",
                provider=self.provider_name,
                model_name=self.model_name,
            )

    provider = Provider()
    saved = await translation_job._run_translation_job(
        session,
        job.id,
        provider=provider,
        skip_references=True,
        skip_user_edited=True,
        task_id="execution-502",
    )
    assert saved is True
    assert provider.calls == []
    assert job.status == "completed"
    assert job.completed_blocks == 0
    assert job.skipped_blocks == 1
    assert manual.translated_text == "人工译文"


def test_celery_wrapper_keeps_registered_name_and_reads_request_id(monkeypatch):
    from app.tasks.celery_tasks import translation_tasks

    seen = {}

    async def fake_run_translation(job_id, **kwargs):
        seen["job_id"] = job_id
        seen.update(kwargs)
        return True

    monkeypatch.setattr(translation_tasks, "run_translation", fake_run_translation)
    assert translation_tasks.celery_app.tasks["translate_reader_item_task"].name == (
        "translate_reader_item_task"
    )
    namespace = SimpleNamespace(
        instance_id="unit-instance",
        fingerprint="unit-fingerprint",
        legacy_headers_allowed=False,
    )
    set_active_task_namespace(namespace)
    try:
        result = translation_tasks.translate_reader_item_task.apply(
            args=(77,),
            kwargs={"skip_references": False, "skip_user_edited": False},
            task_id="execution-from-request",
            headers={
                TASK_INSTANCE_HEADER: "unit-instance",
                TASK_FINGERPRINT_HEADER: "unit-fingerprint",
            },
        ).get()
    finally:
        set_active_task_namespace(None)
    assert result is True
    assert seen == {
        "job_id": 77,
        "skip_references": False,
        "skip_user_edited": False,
        "task_id": "execution-from-request",
    }


@pytest.mark.asyncio
async def test_celery_dispatcher_uses_task_id_and_sanitizes_failures(monkeypatch):
    from app.infrastructure.tasks import celery_dispatcher

    secret = "redis://user:top-secret@example.invalid:6379/9"
    submitted = []

    class AsyncResult:
        def __init__(self, task_id):
            self.task_id = task_id
            self.state = "FAILURE"
            self.result = RuntimeError(secret)
            self.revoked = []

        def revoke(self, terminate=False):
            self.revoked.append(terminate)

    class App:
        def send_task(self, name, **kwargs):
            submitted.append((name, kwargs))
            return SimpleNamespace(id=kwargs["task_id"])

        def AsyncResult(self, task_id):  # noqa: N802 - mirrors Celery's API
            return AsyncResult(task_id)

    namespace = SimpleNamespace(
        instance_id="instance-a", queue="ty.instance-a", fingerprint="fingerprint-a"
    )
    dispatcher = celery_dispatcher.CeleryTaskDispatcher(app=App(), namespace=namespace)
    execution_id = await dispatcher.submit(
        "translate_reader_item_task", (77,), {}, task_id="execution-77"
    )
    assert execution_id == "execution-77"
    assert submitted == [
        (
            "translate_reader_item_task",
            {
                "args": [77],
                "kwargs": {},
                "task_id": "execution-77",
                "queue": "ty.instance-a",
                "headers": {
                    TASK_INSTANCE_HEADER: "instance-a",
                    TASK_FINGERPRINT_HEADER: "fingerprint-a",
                },
            },
        )
    ]
    await dispatcher.revoke("execution-77", terminate=True)
    snapshot = await dispatcher.state("execution-77")
    assert snapshot.state == "FAILURE"
    assert snapshot.result is None
    assert snapshot.error
    assert secret not in snapshot.error
    assert "top-secret" not in snapshot.error
    assert "example.invalid" not in snapshot.error

    def broken(*_args, **_kwargs):
        raise RuntimeError(secret)

    failing = celery_dispatcher.CeleryTaskDispatcher(
        app=SimpleNamespace(send_task=broken), namespace=namespace
    )
    with pytest.raises(DispatchUnavailable) as caught:
        await failing.submit("translate_reader_item_task", (1,), {}, task_id="x")
    assert secret not in str(caught.value)
    assert caught.value.__cause__ is None

    pending = SimpleNamespace(
        AsyncResult=lambda _task_id: SimpleNamespace(state="PENDING", result=None)
    )
    assert (
        await celery_dispatcher.CeleryTaskDispatcher(
            app=pending, namespace=namespace
        ).state("x")
    ) == (TaskSnapshot(state="PENDING", result=None, error=None))


def test_default_dispatcher_implements_interface():
    dispatcher = get_task_dispatcher()
    assert isinstance(dispatcher, TaskDispatcher)


@pytest.mark.asyncio
async def test_translation_list_reconciles_only_old_queued_without_receipt(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)

    def make(job_id, *, age, execution_id=None):
        return TranslationJob(
            id=job_id,
            search_space_id=SPACE_ID,
            reader_item_id=10,
            target_lang="zh-CN",
            style="standard",
            status="queued",
            total_blocks=1,
            completed_blocks=0,
            skipped_blocks=0,
            failed_blocks=0,
            celery_task_id=execution_id,
            created_by_id=USER_ID,
            created_at=datetime.now(UTC) - age,
        )

    old = make(601, age=timedelta(seconds=90))
    recent = make(602, age=timedelta(0))
    with_receipt = make(603, age=timedelta(hours=1), execution_id="exec-603")
    unconfirmed = make(604, age=timedelta(hours=1), execution_id="exec-604")
    unconfirmed.error_message = "Dispatch confirmation pending"
    session = _Session(
        [
            _Result([_item()]),
            _Result([old, recent, with_receipt, unconfirmed]),
        ]
    )
    with patch("app.routes.translation_routes.check_permission", new=AsyncMock()):
        async with AsyncClient(
            transport=ASGITransport(app=_app(session, _RecordingDispatcher())),
            base_url="http://test",
        ) as client:
            response = await client.get("/api/v1/reader/items/10/translate-jobs")
    assert response.status_code == 200, response.text
    statuses = {row["id"]: row["status"] for row in response.json()}
    assert statuses == {
        601: "pending_reconcile",
        602: "queued",
        603: "queued",
        604: "pending_reconcile",
    }


@pytest.mark.asyncio
async def test_timeout_preserves_job_for_reconciliation(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    session = _creation_session()
    dispatcher = _RecordingDispatcher(submit_error=TimeoutError())
    with patch("app.routes.translation_routes.check_permission", new=AsyncMock()):
        response = await _post(
            _app(session, dispatcher),
            "/api/v1/reader/items/10/translate-jobs",
            {"target_lang": "zh-CN", "style": "standard"},
        )
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert response.json()["error_message"] == "Dispatch confirmation pending"


def test_profile_selects_dispatcher(monkeypatch):
    from app.infrastructure.tasks.celery_dispatcher import CeleryTaskDispatcher
    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    monkeypatch.setattr(type(config), "is_local", True)
    assert isinstance(get_task_dispatcher(), LocalTaskDispatcher)
    monkeypatch.setattr(type(config), "is_local", False)
    assert isinstance(get_task_dispatcher(), CeleryTaskDispatcher)
