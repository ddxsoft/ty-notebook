"""T6 tail: podcast receipt classification, business fallback, and manual retry."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.infrastructure.tasks.dispatcher import DispatchUnavailable, TaskSnapshot


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def first(self):
        return self.value

    def all(self):
        if self.value is None:
            return []
        return list(self.value) if isinstance(self.value, list) else [self.value]


class _Result:
    def __init__(self, *, scalar=None):
        self.scalar = scalar

    def scalars(self):
        return _ScalarResult(self.scalar)

    def scalar_one_or_none(self):
        return self.scalar


class _Session:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.commits = 0

    async def execute(self, _statement):
        if self.results:
            return self.results.pop(0)
        return _Result()

    def add(self, _obj):
        return None

    async def flush(self):
        return None

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        return None


class _StatusDispatcher:
    def __init__(self, snapshot=None, error=None):
        self.snapshot = snapshot
        self.error = error
        self.state_reads = 0

    async def state(self, _task_id):
        self.state_reads += 1
        if self.error is not None:
            raise self.error
        return self.snapshot or TaskSnapshot("PENDING", None, None)


class _RetryDispatcher(_StatusDispatcher):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = []

    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append(
            SimpleNamespace(name=name, args=args, kwargs=dict(kwargs), task_id=task_id)
        )
        return task_id


def _namespace(instance_id="instance-a"):
    return SimpleNamespace(instance_id=instance_id)


def _owner(
    *, task_id="pod-task", space_id=42, created_at=None, podcast_id=None, payload=None
):
    record = {
        "instance_id": "instance-a",
        "task_id": task_id,
        "search_space_id": space_id,
        "created_at": time.time() if created_at is None else created_at,
    }
    if podcast_id is not None:
        record["podcast_id"] = podcast_id
    if payload is not None:
        record["payload"] = payload
    return record


def _podcast(*, podcast_id=7, file_location="", transcript=None):
    return SimpleNamespace(
        id=podcast_id,
        title="Safe Title",
        search_space_id=42,
        file_location=file_location,
        podcast_transcript=[] if transcript is None else transcript,
    )


def test_business_record_completion_outranks_a_lost_broker_result():
    from app.services.task_recovery import classify_podcast_receipt

    decision = classify_podcast_receipt(
        "FAILURE",
        has_business_record=True,
        business_complete=True,
        age_seconds=5,
    )

    assert decision.state == "completed"
    assert decision.terminal is True


def test_placeholder_business_record_keeps_the_task_processing():
    from app.services.task_recovery import classify_podcast_receipt

    decision = classify_podcast_receipt(
        "STARTED",
        has_business_record=True,
        business_complete=False,
        age_seconds=900,
    )

    assert decision.state == "processing"
    assert decision.terminal is False


def test_placeholder_past_the_occupancy_ttl_needs_reconciliation():
    from app.services.task_recovery import (
        PODCAST_STALE_SECONDS,
        classify_podcast_receipt,
    )

    decision = classify_podcast_receipt(
        "PENDING",
        has_business_record=True,
        business_complete=False,
        age_seconds=PODCAST_STALE_SECONDS + 1,
    )

    assert decision.state == "pending_reconcile"
    assert decision.retryable is True


def test_missing_business_record_past_the_window_needs_reconciliation():
    from app.services.task_recovery import (
        RECONCILE_WINDOW_SECONDS,
        classify_podcast_receipt,
    )

    decision = classify_podcast_receipt(
        "PENDING",
        has_business_record=False,
        business_complete=False,
        age_seconds=RECONCILE_WINDOW_SECONDS + 1,
    )

    assert decision.state == "pending_reconcile"
    assert decision.reconcile_at_seconds == RECONCILE_WINDOW_SECONDS


def test_recent_missing_business_record_stays_processing():
    from app.services.task_recovery import classify_podcast_receipt

    decision = classify_podcast_receipt(
        "PENDING",
        has_business_record=False,
        business_complete=False,
        age_seconds=5,
    )

    assert decision.state == "processing"


def test_broker_failure_without_a_business_record_is_a_failure():
    from app.services.task_recovery import classify_podcast_receipt

    decision = classify_podcast_receipt(
        "FAILURE",
        has_business_record=False,
        business_complete=False,
        age_seconds=30,
    )

    assert decision.state == "failed"
    assert decision.terminal is True


def test_owner_record_round_trips_the_retry_payload():
    from app.services.podcast_activity import (
        decode_podcast_task_owner,
        encode_podcast_task_owner,
    )

    payload = {
        "source_content": "source text",
        "podcast_title": "Safe Title",
        "user_prompt": None,
    }
    raw = encode_podcast_task_owner(
        instance_id="instance-a",
        task_id="pod-task",
        space_id=42,
        payload=payload,
        podcast_id=9,
        created_at=1750000000.5,
    )

    owner = decode_podcast_task_owner(raw, instance_id="instance-a", task_id="pod-task")

    assert owner == {
        "instance_id": "instance-a",
        "task_id": "pod-task",
        "search_space_id": 42,
        "created_at": 1750000000.5,
        "podcast_id": 9,
        "payload": payload,
    }


def test_owner_record_from_another_instance_is_ignored():
    from app.services.podcast_activity import (
        decode_podcast_task_owner,
        encode_podcast_task_owner,
    )

    raw = encode_podcast_task_owner(
        instance_id="instance-a", task_id="pod-task", space_id=42
    )

    assert (
        decode_podcast_task_owner(raw, instance_id="instance-b", task_id="pod-task")
        is None
    )


@pytest.mark.asyncio
async def test_status_reconciles_a_lost_podcast_delivery(monkeypatch):
    from app.routes import podcasts_routes

    owner = _owner(podcast_id=None, created_at=time.time() - 600)
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())

    result = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session(),
        dispatcher=_StatusDispatcher(TaskSnapshot("PENDING", None, None)),
    )

    assert result == {"status": "pending_reconcile", "retryable": True}


@pytest.mark.asyncio
async def test_status_falls_back_to_the_business_record_when_results_are_unreadable(
    monkeypatch,
):
    from app.routes import podcasts_routes

    owner = _owner(podcast_id=7)
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())
    podcast = _podcast(file_location="/data/podcast.mp3", transcript=[{"dialog": "a"}])

    result = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session([_Result(scalar=podcast)]),
        dispatcher=_StatusDispatcher(error=DispatchUnavailable("down")),
    )

    assert result == {
        "status": "success",
        "podcast_id": 7,
        "title": "Safe Title",
        "transcript_entries": 1,
    }


@pytest.mark.asyncio
async def test_status_reports_unconfirmed_while_the_placeholder_exists(monkeypatch):
    from app.routes import podcasts_routes

    owner = _owner(podcast_id=7)
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())

    result = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session([_Result(scalar=_podcast())]),
        dispatcher=_StatusDispatcher(error=DispatchUnavailable("down")),
    )

    assert result == {"status": "processing", "state": "unconfirmed"}


@pytest.mark.asyncio
async def test_status_keeps_503_when_neither_receipt_nor_record_is_readable(
    monkeypatch,
):
    from app.routes import podcasts_routes

    owner = _owner(podcast_id=None)
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())

    with pytest.raises(HTTPException) as unavailable:
        await podcasts_routes.get_podcast_task_status(
            "pod-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session(),
            dispatcher=_StatusDispatcher(error=DispatchUnavailable("down")),
        )

    assert unavailable.value.status_code == 503


@pytest.mark.asyncio
async def test_retry_resubmits_with_a_new_task_id_and_reuses_the_placeholder(
    monkeypatch,
):
    from app.routes import podcasts_routes

    payload = {
        "source_content": "source text",
        "podcast_title": "Safe Title",
        "user_prompt": "calm",
    }
    owner = _owner(podcast_id=7, payload=payload, created_at=time.time() - 3600)
    recorded: list[dict] = []
    acquired: list[str] = []
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())
    monkeypatch.setattr(
        podcasts_routes,
        "acquire_active_podcast",
        lambda instance_id, space_id, task_id, **_: acquired.append(task_id) or True,
        raising=False,
    )
    monkeypatch.setattr(
        podcasts_routes,
        "record_podcast_task_owner",
        lambda *args, **kwargs: recorded.append(kwargs),
        raising=False,
    )
    dispatcher = _RetryDispatcher(TaskSnapshot("PENDING", None, None))

    result = await podcasts_routes.retry_podcast_task(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session([_Result(scalar=_podcast(podcast_id=7))]),
        dispatcher=dispatcher,
    )

    assert result["status"] == "processing"
    assert result["task_id"] != "pod-task"
    assert dispatcher.calls[0].name == "generate_content_podcast"
    assert dispatcher.calls[0].kwargs["podcast_id"] == 7
    assert dispatcher.calls[0].kwargs["source_content"] == "source text"
    assert acquired == [result["task_id"]]
    assert recorded and recorded[0]["payload"] == payload
    assert recorded[0]["podcast_id"] == 7


@pytest.mark.asyncio
async def test_retry_rejects_a_task_that_is_still_processing(monkeypatch):
    from app.routes import podcasts_routes

    owner = _owner(
        podcast_id=7,
        payload={"source_content": "source text", "podcast_title": "Safe Title"},
        created_at=time.time(),
    )
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())
    dispatcher = _RetryDispatcher(TaskSnapshot("STARTED", None, None))

    with pytest.raises(HTTPException) as running:
        await podcasts_routes.retry_podcast_task(
            "pod-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session([_Result(scalar=_podcast())]),
            dispatcher=dispatcher,
        )

    assert running.value.status_code == 409
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_retry_requires_a_persisted_payload(monkeypatch):
    from app.routes import podcasts_routes

    owner = _owner(podcast_id=None, created_at=time.time() - 600)
    monkeypatch.setattr(
        podcasts_routes, "runtime_task_namespace", _namespace, raising=False
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id, **_: owner,
        raising=False,
    )
    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())
    dispatcher = _RetryDispatcher(TaskSnapshot("PENDING", None, None))

    with pytest.raises(HTTPException) as blocked:
        await podcasts_routes.retry_podcast_task(
            "pod-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session(),
            dispatcher=dispatcher,
        )

    assert blocked.value.status_code == 409
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_podcast_tool_keeps_the_dispatch_payload_for_retry(monkeypatch):
    from app.agents.new_chat.tools import podcast as podcast_tool_module
    from app.infrastructure.tasks import namespace as namespace_module

    recorded: dict = {}
    stub = SimpleNamespace(
        acquire_active_podcast=lambda *args, **kwargs: True,
        get_active_podcast_task=lambda *args, **kwargs: None,
        record_podcast_task_owner=lambda instance, task_id, space, **kwargs: (
            recorded.update(kwargs)
        ),
        release_active_podcast=lambda *args, **kwargs: None,
        clear_podcast_task_owner=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        namespace_module,
        "runtime_task_namespace",
        lambda: SimpleNamespace(
            instance_id="instance-tool", broker_url="redis://cache"
        ),
        raising=False,
    )
    monkeypatch.setattr(podcast_tool_module, "podcast_activity", stub, raising=False)
    monkeypatch.setattr(
        podcast_tool_module, "get_task_dispatcher", _RetryDispatcher, raising=False
    )
    tool = podcast_tool_module.create_generate_podcast_tool()
    runtime = SimpleNamespace(
        context=SimpleNamespace(search_space_id=42, user_id=str(uuid4()))
    )

    started = await tool.coroutine(
        source_content="source text",
        podcast_title="Safe Title",
        user_prompt="calm",
        runtime=runtime,
    )

    assert started["status"] == "processing"
    assert recorded["payload"] == {
        "source_content": "source text",
        "podcast_title": "Safe Title",
        "user_prompt": "calm",
    }


class _WorkerSession:
    def __init__(self, existing=None):
        self.existing = existing
        self.added: list = []
        self.commits = 0

    async def get(self, _model, pk):
        if self.existing is not None and self.existing.id == pk:
            return self.existing
        return None

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 91
        self.added.append(obj)

    async def commit(self):
        self.commits += 1

    async def refresh(self, _obj):
        return None


@pytest.mark.asyncio
async def test_worker_reuses_the_linked_placeholder_row():
    from app.tasks.celery_tasks.podcast_tasks import _placeholder_podcast

    linked = _podcast(podcast_id=7)
    session = _WorkerSession(existing=linked)

    reused = await _placeholder_podcast(
        session, search_space_id=42, title="Safe Title", podcast_id=7
    )

    assert reused is linked
    assert session.added == []
    assert session.commits == 0


@pytest.mark.asyncio
async def test_worker_creates_a_placeholder_when_the_link_is_missing():
    from app.tasks.celery_tasks.podcast_tasks import _placeholder_podcast

    session = _WorkerSession()

    created = await _placeholder_podcast(
        session, search_space_id=42, title="Safe Title", podcast_id=None
    )

    assert created in session.added
    assert created.search_space_id == 42
    assert session.commits == 1


def test_worker_links_the_row_without_dropping_the_retry_payload(monkeypatch):
    from app.tasks.celery_tasks import podcast_tasks

    payload = {
        "source_content": "source text",
        "podcast_title": "Safe Title",
        "user_prompt": "calm",
    }
    recorded: dict = {}
    stub = SimpleNamespace(
        get_podcast_task_owner=lambda instance, task, **kwargs: {"payload": payload},
        record_podcast_task_owner=lambda instance, task, space, **kwargs: (
            recorded.update(kwargs)
        ),
    )
    monkeypatch.setattr(podcast_tasks, "podcast_activity", stub, raising=False)

    podcast_tasks._link_owner_podcast("instance-a", "pod-task", 42, 9)

    assert recorded["podcast_id"] == 9
    assert recorded["payload"] == payload


@pytest.mark.asyncio
async def test_finished_podcast_never_retries_without_backend(monkeypatch):
    from app.routes import podcasts_routes as routes

    owner = _owner(podcast_id=7, payload={"source_content": "source"})
    monkeypatch.setattr(routes, "runtime_task_namespace", _namespace)
    monkeypatch.setattr(routes, "get_podcast_task_owner", lambda *_: owner)
    monkeypatch.setattr(routes, "check_permission", AsyncMock())
    monkeypatch.setattr(routes, "acquire_active_podcast", lambda *_: True)
    monkeypatch.setattr(routes, "record_podcast_task_owner", lambda *_, **kw: None)
    dispatcher = _RetryDispatcher(error=DispatchUnavailable("unreadable"))
    with pytest.raises(HTTPException) as caught:
        await routes.retry_podcast_task(
            "pod-task", user=SimpleNamespace(id=uuid4()),
            session=_Session([_Result(scalar=_podcast(file_location="finished.mp3"))]),
            dispatcher=dispatcher,
        )
    assert caught.value.status_code == 409
    assert not dispatcher.calls
