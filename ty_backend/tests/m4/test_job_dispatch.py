"""T4: writing cancellation, podcast ownership, and late worker fencing."""

from __future__ import annotations

from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import redis
from fastapi import HTTPException

from app.config import config
from app.db import BookJob
from app.infrastructure.tasks.dispatcher import DispatchUnavailable, TaskSnapshot
from app.schemas.writing import BookJobCreate


@pytest.fixture
def redis_url(tmp_path):
    from tests.m4.live_stack import _start_redis, _stop, _wait_redis, free_port

    port = free_port()
    log_path = tmp_path / "redis.log"
    process = _start_redis(port, log_path)
    try:
        _wait_redis(port, process, log_path)
        url = f"redis://127.0.0.1:{port}/0"
        yield url
        client = redis.Redis.from_url(url)
        with suppress(redis.RedisError):
            client.shutdown(nosave=True)
    finally:
        _stop(process)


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
    next_id = 8000

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.objects = []
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, _statement):
        if getattr(_statement, "is_update", False):
            for obj in self.objects:
                for key, value in _statement.compile().params.items():
                    if key in {"error_message", "status", "celery_task_id"}:
                        setattr(obj, key, value)
            return SimpleNamespace(rowcount=1)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)

    async def flush(self):
        for obj in self.objects:
            if getattr(obj, "id", None) is None and isinstance(obj, BookJob):
                _Session.next_id += 1
                obj.id = _Session.next_id

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, _obj):
        return None


@dataclass
class _Call:
    name: str
    args: tuple
    kwargs: dict
    task_id: str


@dataclass
class _Recorder:
    calls: list = field(default_factory=list)
    revocations: list = field(default_factory=list)
    states: dict = field(default_factory=dict)
    fail: bool = False
    state_reads: int = 0
    observer: object | None = None
    observed: list = field(default_factory=list)
    state_error: Exception | None = None

    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append(_Call(name, args, dict(kwargs), task_id))
        if self.observer is not None:
            self.observed.append(self.observer())
        if self.fail:
            raise DispatchUnavailable("Task execution service is unavailable")
        return task_id

    async def revoke(self, task_id, *, terminate=False):
        self.revocations.append((task_id, terminate))

    async def state(self, task_id):
        self.state_reads += 1
        if self.state_error is not None:
            raise self.state_error
        return self.states.get(task_id, TaskSnapshot("PENDING", None, None))


@pytest.mark.asyncio
async def test_cancel_owned_job(monkeypatch):
    from app.routes.writing_jobs_routes import cancel_book_job

    job = BookJob(
        id=44,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        status="running",
        celery_task_id="owned-execution-id",
        params={},
        progress_current=1,
        progress_total=3,
        progress_message="working",
        created_by_id=UUID("11111111-1111-1111-1111-111111111111"),
    )
    session = _Session(
        [
            _Result(scalar=SimpleNamespace(id=1, search_space_id=5)),
            _Result(scalar=job),
        ]
    )
    dispatcher = _Recorder()
    monkeypatch.setattr("app.routes.writing_jobs_routes.check_permission", AsyncMock())
    session.objects.append(job)
    response = await cancel_book_job(
        1,
        44,
        session=session,
        user=SimpleNamespace(id=job.created_by_id),
        dispatcher=dispatcher,
    )
    assert response.status == "cancelled"
    assert job.status == "cancelled"
    assert session.commits == 1
    assert dispatcher.revocations == [("owned-execution-id", True)]


@pytest.mark.asyncio
async def test_writing_submit_uses_prestored_execution_id_and_handles_failure(
    monkeypatch,
):
    from app.routes.writing_jobs_routes import create_book_job

    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
    monkeypatch.setattr("app.routes.writing_jobs_routes.check_permission", AsyncMock())
    book = SimpleNamespace(id=1, search_space_id=5)
    dispatcher = _Recorder()
    session = _Session([_Result(scalar=book)])
    observed = []
    dispatcher.observer = lambda: observed.append(
        (
            session.commits,
            [
                (obj.id, obj.celery_task_id, obj.status)
                for obj in session.objects
                if isinstance(obj, BookJob)
            ],
        )
    )
    result = await create_book_job(
        1,
        BookJobCreate(job_type="consistency_check"),
        session=session,
        user=SimpleNamespace(id=uuid4()),
        dispatcher=dispatcher,
    )
    job = next(obj for obj in session.objects if isinstance(obj, BookJob))
    assert result.id == job.id
    assert result.status == "queued"
    assert job.celery_task_id
    assert UUID(job.celery_task_id).version == 4
    assert len(dispatcher.calls) == 1
    call = dispatcher.calls[0]
    assert call.name == "writing.run_book_job"
    assert call.args == (job.id,)
    assert call.kwargs == {}
    assert call.task_id == job.celery_task_id
    # The queued row with its execution ID is committed before broker I/O.
    assert session.commits == 2
    assert observed == [(1, [(job.id, job.celery_task_id, "queued")])]

    failed_dispatcher = _Recorder(fail=True)
    failed_session = _Session([_Result(scalar=book)])
    with pytest.raises(HTTPException) as caught:
        await create_book_job(
            1,
            BookJobCreate(job_type="consistency_check"),
            session=failed_session,
            user=SimpleNamespace(id=uuid4()),
            dispatcher=failed_dispatcher,
        )
    assert caught.value.status_code == 503
    failed_job = next(obj for obj in failed_session.objects if isinstance(obj, BookJob))
    assert failed_job.status == "failed"
    assert failed_job.celery_task_id == failed_dispatcher.calls[0].task_id
    assert failed_job.error_message
    assert "redis://" not in failed_job.error_message
    assert "top-secret" not in failed_job.error_message


@pytest.mark.asyncio
async def test_writing_progress_and_finish_require_matching_execution_id():
    from app.tasks.celery_tasks.writing_tasks import (
        _finish_job,
        _job_status,
        _update_progress,
    )

    job = BookJob(
        id=99,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        status="running",
        celery_task_id="new-execution",
        params={},
        progress_current=1,
        progress_total=3,
        progress_message="working",
    )

    class _JobSession:
        async def execute(self, statement):
            params = statement.compile().params
            if (
                params["celery_task_id_1"] == job.celery_task_id
                and job.status == "running"
            ):
                for key, value in params.items():
                    if key in {
                        "progress_message",
                        "progress_current",
                        "progress_total",
                        "status",
                    }:
                        setattr(job, key, value)

        async def get(self, model, key):
            assert model is BookJob and key == job.id
            return job

        async def commit(self):
            return None

        async def close(self):
            return None

        async def rollback(self):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    def maker():
        return _JobSession()

    await _update_progress(
        maker, 99, 3, 3, "late old progress", task_id="old-execution"
    )
    assert job.progress_current == 1
    assert job.progress_message == "working"
    await _finish_job(
        maker,
        99,
        "failed",
        error_message="late old failure",
        task_id="old-execution",
    )
    assert job.status == "running"
    assert await _job_status(maker, 99, task_id="old-execution") == "superseded"

    await _update_progress(maker, 99, 2, 3, "owned progress", task_id="new-execution")
    assert job.progress_current == 2
    assert job.progress_message == "owned progress"
    await _finish_job(
        maker,
        99,
        "completed",
        message="owned completion",
        progress_current=3,
        progress_total=3,
        task_id="new-execution",
    )
    assert job.status == "completed"
    assert job.progress_message == "owned completion"


@pytest.mark.asyncio
async def test_podcast_owner_and_late_cleanup(redis_url, monkeypatch):
    from app.routes import podcasts_routes
    from app.services import podcast_activity

    client = redis.Redis.from_url(redis_url, decode_responses=True)
    first_key = podcast_activity.active_key("instance-a", 42)
    second_key = podcast_activity.active_key("instance-b", 42)
    assert first_key == "instance-a:podcast:active:42"
    assert second_key == "instance-b:podcast:active:42"
    assert first_key != second_key
    assert podcast_activity.acquire_active_podcast(
        "instance-a", 42, "old-task", client=client
    )
    assert not podcast_activity.acquire_active_podcast(
        "instance-a", 42, "duplicate-task", client=client
    )
    assert podcast_activity.acquire_active_podcast(
        "instance-b", 42, "other-instance-task", client=client
    )
    assert (
        podcast_activity.get_active_podcast_task("instance-a", 42, client=client)
        == "old-task"
    )
    assert not podcast_activity.release_active_podcast(
        "instance-a", 42, "not-owner", client=client
    )
    assert podcast_activity.renew_active_podcast(
        "instance-a", 42, "old-task", ttl=120, client=client
    )
    assert not podcast_activity.renew_active_podcast(
        "instance-a", 42, "not-owner", ttl=120, client=client
    )
    assert 0 < client.ttl(first_key) <= 120
    assert podcast_activity.release_active_podcast(
        "instance-a", 42, "old-task", client=client
    )
    assert podcast_activity.acquire_active_podcast(
        "instance-a", 42, "new-task", client=client
    )
    # A late cleanup from the old execution cannot delete the new occupancy.
    assert not podcast_activity.release_active_podcast(
        "instance-a", 42, "old-task", client=client
    )
    assert (
        podcast_activity.get_active_podcast_task("instance-a", 42, client=client)
        == "new-task"
    )
    assert (
        podcast_activity.get_active_podcast_task("instance-b", 42, client=client)
        == "other-instance-task"
    )

    podcast_activity.record_podcast_task_owner(
        "instance-a", "new-task", 42, client=client
    )
    owner = podcast_activity.get_podcast_task_owner(
        "instance-a", "new-task", client=client
    )
    assert owner["instance_id"] == "instance-a"
    assert owner["task_id"] == "new-task"
    assert owner["search_space_id"] == 42
    # The record also carries the retry payload link; a bare record stays empty.
    assert owner["podcast_id"] is None
    assert owner["payload"] is None
    assert owner["created_at"] > 0
    assert podcast_activity.claim_podcast("instance-a", 42, "new-task", client=client)
    assert not podcast_activity.claim_podcast(
        "instance-a", 42, "new-task", client=client
    )
    assert podcast_activity.link_podcast("instance-a", "new-task", 42, 9, client=client)
    assert not podcast_activity.link_podcast(
        "instance-a", "old-task", 42, 10, client=client
    )
    linked = podcast_activity.get_podcast_task_owner(
        "instance-a", "new-task", client=client
    )
    assert (
        linked["podcast_id"] == 9
        and abs(linked["created_at"] - owner["created_at"]) < 0.001
    )
    assert (
        podcast_activity.get_podcast_task_owner("instance-b", "new-task", client=client)
        is None
    )
    assert (
        0
        < client.ttl(podcast_activity.podcast_task_owner_key("instance-a", "new-task"))
        <= podcast_activity.PODCAST_TASK_TTL_SECONDS
    )

    # An unauthorized status query stops before reading the execution backend.
    monkeypatch.setattr(
        podcasts_routes,
        "runtime_task_namespace",
        lambda: SimpleNamespace(instance_id="instance-a"),
        raising=False,
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id: owner
        if (instance_id, task_id) == ("instance-a", "new-task")
        else None,
        raising=False,
    )
    monkeypatch.setattr(
        podcasts_routes,
        "check_permission",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="not allowed")),
    )
    dispatcher = _Recorder()
    with pytest.raises(HTTPException) as denied:
        await podcasts_routes.get_podcast_task_status(
            "new-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session(),
            dispatcher=dispatcher,
        )
    assert denied.value.status_code == 403
    assert dispatcher.state_reads == 0


def _status_namespace(instance_id="instance-a"):
    return SimpleNamespace(instance_id=instance_id)


@pytest.mark.asyncio
async def test_podcast_status_verifies_record_and_sanitizes_failures(monkeypatch):
    from app.routes import podcasts_routes

    owner = {
        "instance_id": "instance-a",
        "task_id": "pod-task",
        "search_space_id": 42,
    }
    monkeypatch.setattr(
        podcasts_routes,
        "runtime_task_namespace",
        _status_namespace,
        raising=False,
    )
    monkeypatch.setattr(
        podcasts_routes,
        "get_podcast_task_owner",
        lambda instance_id, task_id: owner
        if (instance_id, task_id) == ("instance-a", "pod-task")
        else None,
        raising=False,
    )
    check = AsyncMock()
    monkeypatch.setattr(podcasts_routes, "check_permission", check)
    dispatcher = _Recorder(
        states={
            "pod-task": TaskSnapshot(
                "SUCCESS",
                {
                    "status": "success",
                    "podcast_id": 7,
                    "title": "Safe Title",
                    "transcript_entries": 2,
                },
                None,
            )
        }
    )
    podcast = SimpleNamespace(
        id=7,
        title="Safe Title",
        search_space_id=42,
        podcast_transcript=[{"dialog": "a"}, {"dialog": "b"}],
    )
    session = _Session([_Result(scalar=podcast)])
    result = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=session,
        dispatcher=dispatcher,
    )
    assert result == {
        "status": "success",
        "podcast_id": 7,
        "title": "Safe Title",
        "transcript_entries": 2,
    }
    assert check.await_count == 1
    assert dispatcher.state_reads == 1

    # Successful task metadata without an actual Podcast row is not success.
    missing_session = _Session([_Result(scalar=None)])
    missing = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=missing_session,
        dispatcher=dispatcher,
    )
    assert missing["status"] == "error"
    assert missing["error"] == "Podcast generation failed"

    dispatcher.states["pod-task"] = TaskSnapshot(
        "FAILURE", None, "RuntimeError: SECRET SOURCE AND URL"
    )
    failed = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session(),
        dispatcher=dispatcher,
    )
    assert failed["status"] == "error"
    assert failed["error"] == "Podcast generation failed"

    dispatcher.states["pod-task"] = TaskSnapshot(
        "SUCCESS",
        {"status": "error", "error": "SECRET SOURCE CONTENT redis://private"},
        None,
    )
    external_error = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session(),
        dispatcher=dispatcher,
    )
    assert external_error["status"] == "error"
    assert external_error["error"] == "Podcast generation failed"

    dispatcher.states["pod-task"] = TaskSnapshot("STARTED", None, None)
    processing = await podcasts_routes.get_podcast_task_status(
        "pod-task",
        user=SimpleNamespace(id=uuid4()),
        session=_Session(),
        dispatcher=dispatcher,
    )
    assert processing == {"status": "processing", "state": "STARTED"}

    reads = dispatcher.state_reads
    with pytest.raises(HTTPException) as missing_owner:
        await podcasts_routes.get_podcast_task_status(
            "unknown-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session(),
            dispatcher=dispatcher,
        )
    assert missing_owner.value.status_code == 404
    assert dispatcher.state_reads == reads

    # An unreadable result backend is a transient query failure, not a task error.
    dispatcher.state_error = DispatchUnavailable(
        "Task execution service is unavailable"
    )
    with pytest.raises(HTTPException) as backend_down:
        await podcasts_routes.get_podcast_task_status(
            "pod-task",
            user=SimpleNamespace(id=uuid4()),
            session=_Session(),
            dispatcher=dispatcher,
        )
    assert backend_down.value.status_code == 503
    assert "unavailable" in str(backend_down.value.detail).lower()


@pytest.mark.asyncio
async def test_podcast_tool_occupies_before_submit_and_releases_on_failure(
    redis_url, monkeypatch
):
    from app.agents.new_chat.tools import podcast as podcast_tool_module
    from app.infrastructure.tasks import namespace as namespace_module
    from app.services import podcast_activity

    fake_namespace = SimpleNamespace(instance_id="instance-tool", broker_url=redis_url)
    monkeypatch.setattr(
        namespace_module, "runtime_task_namespace", lambda: fake_namespace
    )
    dispatcher = _Recorder(fail=True)
    monkeypatch.setattr(
        podcast_tool_module,
        "get_task_dispatcher",
        lambda: dispatcher,
        raising=False,
    )
    # Prevent pre-M4 code from trying outbound Celery in the red run.
    monkeypatch.setattr(
        podcast_tool_module,
        "get_redis_client",
        lambda: (_ for _ in ()).throw(AssertionError("legacy path")),
        raising=False,
    )
    tool = podcast_tool_module.create_generate_podcast_tool()
    runtime = SimpleNamespace(
        context=SimpleNamespace(search_space_id=42, user_id=str(uuid4()))
    )
    secret_source = "TOP SECRET PODCAST SOURCE CONTENT"
    failed = await tool.coroutine(
        source_content=secret_source,
        podcast_title="Private Recording",
        runtime=runtime,
    )
    assert failed["status"] == "error"
    rendered = str(failed)
    assert secret_source not in rendered
    assert "Private Recording" not in rendered
    assert "redis://" not in rendered
    assert len(dispatcher.calls) == 1
    attempted_task_id = dispatcher.calls[0].task_id
    assert dispatcher.calls[0].name == "generate_content_podcast"
    assert dispatcher.calls[0].kwargs["source_content"] == secret_source
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    assert (
        podcast_activity.get_active_podcast_task("instance-tool", 42, client=client)
        is None
    )
    assert (
        podcast_activity.get_podcast_task_owner(
            "instance-tool", attempted_task_id, client=client
        )
        is None
    )

    dispatcher.fail = False
    started = await tool.coroutine(
        source_content=secret_source,
        podcast_title="Safe Title",
        runtime=runtime,
    )
    assert started["status"] == "processing"
    task_id = started["task_id"]
    assert (
        podcast_activity.get_active_podcast_task("instance-tool", 42, client=client)
        == task_id
    )
    assert (
        podcast_activity.get_podcast_task_owner(
            "instance-tool", task_id, client=client
        )["search_space_id"]
        == 42
    )

    duplicate = await tool.coroutine(
        source_content=secret_source,
        podcast_title="Duplicate",
        runtime=runtime,
    )
    assert duplicate["status"] == "already_generating"
    assert duplicate["task_id"] == task_id
    assert len(dispatcher.calls) == 2


@pytest.mark.asyncio
async def test_writing_job_list_exposes_retryable_and_reconcile_states(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.routes.writing_jobs_routes import list_book_jobs

    now = datetime.now(UTC)
    old = BookJob(
        id=701,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        status="queued",
        params={},
        progress_current=0,
        progress_total=0,
        celery_task_id=None,
        created_at=now - timedelta(seconds=61),
    )
    recent = BookJob(
        id=702,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        status="queued",
        params={},
        progress_current=0,
        progress_total=0,
        celery_task_id=None,
        created_at=now,
    )
    retryable = BookJob(
        id=703,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        status="failed",
        params={},
        progress_current=0,
        progress_total=0,
        celery_task_id="exec-703",
        error_message="Failed to enqueue job",
        created_at=now,
    )
    session = _Session(
        [
            _Result(scalar=SimpleNamespace(id=1, search_space_id=5)),
            _Result(scalar=[old, recent, retryable]),
        ]
    )
    monkeypatch.setattr("app.routes.writing_jobs_routes.check_permission", AsyncMock())
    rows = await list_book_jobs(
        1, None, None, 20, session=session, user=SimpleNamespace(id=uuid4())
    )
    assert {row.id: row.status for row in rows} == {
        701: "pending_reconcile",
        702: "queued",
        703: "retryable",
    }


@pytest.mark.asyncio
async def test_retry_only_failed_enqueue_rotates_execution(monkeypatch):
    from app.routes import writing_jobs_routes as routes

    job = BookJob(
        id=47,
        search_space_id=5,
        book_id=1,
        job_type="consistency_check",
        params={},
        status="failed",
        error_message="Failed to enqueue job",
        celery_task_id="old",
        progress_current=0,
        progress_total=0,
    )
    session = _Session()
    session.objects.append(job)
    monkeypatch.setattr(
        routes,
        "_load_book_with_permission",
        AsyncMock(return_value=SimpleNamespace(id=1)),
    )
    monkeypatch.setattr(routes, "_load_job", AsyncMock(return_value=job))
    monkeypatch.setattr(routes, "_require_writing_ai_enabled", AsyncMock())
    dispatcher = _Recorder()
    user = SimpleNamespace(id=uuid4())
    result = await routes.retry_book_job(1, 47, session, user, dispatcher)
    assert result.status == "queued" and result.celery_task_id != "old"
    assert dispatcher.calls[0].task_id == result.celery_task_id
    with pytest.raises(HTTPException) as conflict:
        await routes.retry_book_job(1, 47, session, user, dispatcher)
    assert conflict.value.status_code == 409 and len(dispatcher.calls) == 1
