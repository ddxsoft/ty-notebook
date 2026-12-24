"""T9 step 1: two Local instances share a host without sharing work.

Local first: it exercises the same namespace, queue, result-backend and file-root
machinery the Server profile uses, without needing a second database engine.
The Server stack joins this file once the Local skeleton is green.
"""

from __future__ import annotations

import time
from contextlib import ExitStack
from pathlib import Path

import httpx

from tests.m4.live_stack import (
    _stop,
    postgres_container,
    prepare_local_instance,
    prepare_server_instance,
    restart_worker,
    start_stack,
    start_web,
)


def test_two_local_instances_keep_their_own_work(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(sandbox, tmp_path / "a", name="a")
    env_b, identity_b = prepare_local_instance(sandbox, tmp_path / "b", name="b")

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )

        # Each instance resolves its own queue, node and fingerprint.
        assert first.namespace["queue"] != second.namespace["queue"]
        assert first.namespace["worker_node"] != second.namespace["worker_node"]
        assert first.namespace["fingerprint"] != second.namespace["fingerprint"]
        assert first.broker_url != second.broker_url

        # The same business shape submitted on both sides stays separate.
        job_a = first.submit_translation().json()
        job_b = second.submit_translation().json()
        first.wait_job(job_a["id"], timeout=60)
        second.wait_job(job_b["id"], timeout=60)
        assert first.translation_count() == 1
        assert second.translation_count() == 1

        # A result written by one instance is not readable from the other's backend.
        assert second.task_state(job_a["celery_task_id"]) == "PENDING"
        assert first.task_state(job_b["celery_task_id"]) == "PENDING"


def test_peer_stop_leaves_the_surviving_instance_working(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(sandbox, tmp_path / "a", name="a")
    env_b, identity_b = prepare_local_instance(sandbox, tmp_path / "b", name="b")

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )

        _stop(first.worker_process)
        time.sleep(1)

        stranded = first.submit_translation().json()
        surviving = second.submit_translation().json()

        second.wait_job(surviving["id"], timeout=60)
        assert second.translation_count() == 1

        # The dead instance's delivery is not consumed by the surviving worker.
        time.sleep(2)
        assert first.job_row(stranded["id"])["status"] == "queued"
        assert first.translation_count() == 0


def test_local_and_server_instances_stay_separate(sandbox, tmp_path):
    env_local, identity_local = prepare_local_instance(
        sandbox, tmp_path / "local", name="local"
    )

    with postgres_container(tmp_path) as database_url:
        env_server, identity_server = prepare_server_instance(
            sandbox,
            tmp_path / "server",
            name="server",
            database_url=database_url,
        )
        with ExitStack() as lifetime:
            local = lifetime.enter_context(
                start_stack(
                    None,
                    sandbox,
                    tmp_path,
                    name="local",
                    env=env_local,
                    identity=identity_local,
                )
            )
            server = lifetime.enter_context(
                start_stack(
                    None,
                    sandbox,
                    tmp_path,
                    name="server",
                    env=env_server,
                    identity=identity_server,
                )
            )

            assert local.namespace["queue"] != server.namespace["queue"]
            assert local.namespace["fingerprint"] != server.namespace["fingerprint"]
            assert local.broker_url != server.broker_url

            local_job = local.submit_translation().json()
            server_job = server.submit_translation().json()
            local.wait_job(local_job["id"], timeout=90)
            server.wait_job(server_job["id"], timeout=90)

            assert local.translation_count() == 1
            # The Server item carries only the Server job, never the Local one.
            assert [job["id"] for job in server.list_jobs()] == [server_job["id"]]
            assert server.task_state(local_job["celery_task_id"]) == "PENDING"


def test_two_web_entries_serve_their_own_instance(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(sandbox, tmp_path / "a", name="a")
    env_b, identity_b = prepare_local_instance(sandbox, tmp_path / "b", name="b")

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )
        web_a = lifetime.enter_context(start_web(first, root=tmp_path, name="a"))
        web_b = lifetime.enter_context(start_web(second, root=tmp_path, name="b"))

        # Each instance runs its own Beat against its own schedule file.
        assert first.beat_process.poll() is None
        assert second.beat_process.poll() is None
        assert Path(first.namespace["beat_schedule_file"]) != Path(
            second.namespace["beat_schedule_file"]
        )

        job_a = first.submit_translation().json()
        job_b = second.submit_translation().json()
        first.wait_job(job_a["id"], timeout=90)
        second.wait_job(job_b["id"], timeout=90)

        jobs_a = httpx.get(
            f"{web_a}/api/backend/reader/items/{first.item_id}/translate-jobs",
            headers=first.headers(),
            timeout=30,
        )
        assert jobs_a.status_code == 200, jobs_a.text
        assert [row["id"] for row in jobs_a.json()] == [job_a["id"]]
        jobs_b = httpx.get(
            f"{web_b}/api/backend/reader/items/{second.item_id}/translate-jobs",
            headers=second.headers(),
            timeout=30,
        )
        assert jobs_b.status_code == 200, jobs_b.text
        assert [row["id"] for row in jobs_b.json()] == [job_b["id"]]

        # The same Web entry streams SSE from its own backend only.
        streamed = httpx.post(
            f"{web_a}/api/backend/reader/items/{first.item_id}"
            f"/chapters/{first.chapter_id}/translate-stream",
            headers={**first.headers(), "Accept": "text/event-stream"},
            json={"block_ids": [first.block_id]},
            timeout=60,
        )
        assert streamed.status_code == 200, streamed.text
        assert "text/event-stream" in streamed.headers.get("content-type", "")
        assert "data:" in streamed.text


def test_same_ids_on_two_instances_keep_their_own_content(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(
        sandbox, tmp_path / "a", name="a", content="青竹与松风的摘录", title="书 A"
    )
    env_b, identity_b = prepare_local_instance(
        sandbox, tmp_path / "b", name="b", content="古琴谱与汤剂的摘录", title="书 B"
    )

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )

        # Fresh databases hand out the same business IDs on both instances.
        assert (first.item_id, first.chapter_id) == (
            second.item_id,
            second.chapter_id,
        )

        def blocks(stack) -> str:
            response = httpx.get(
                f"{stack.api_url}/api/v1/reader/items/{stack.item_id}"
                f"/chapters/{stack.chapter_id}/blocks",
                headers=stack.headers(),
                timeout=20,
            )
            assert response.status_code == 200, response.text
            return response.json()["blocks"][0]["source_text"]

        assert blocks(first) == "青竹与松风的摘录"
        assert blocks(second) == "古琴谱与汤剂的摘录"

        job_a = first.submit_translation().json()
        job_b = second.submit_translation().json()
        first.wait_job(job_a["id"], timeout=90)
        second.wait_job(job_b["id"], timeout=90)
        assert first.translation_count() == 1
        assert second.translation_count() == 1
        # Neither job list leaks the other instance's row despite equal IDs.
        assert [job["id"] for job in first.list_jobs()] == [job_a["id"]]
        assert [job["id"] for job in second.list_jobs()] == [job_b["id"]]


def test_old_queue_is_drained_only_by_its_own_instance(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(sandbox, tmp_path / "a", name="a")
    env_b, identity_b = prepare_local_instance(sandbox, tmp_path / "b", name="b")

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )

        _stop(first.worker_process)
        time.sleep(1)
        stranded = first.submit_translation().json()
        time.sleep(1.5)

        assert first.job_row(stranded["id"])["status"] == "queued"
        assert first.redis_client.llen(first.namespace["queue"]) >= 1
        # The surviving instance neither sees the row nor consumes the message.
        assert second.redis_client.llen(second.namespace["queue"]) == 0
        assert [job["id"] for job in second.list_jobs()] == []

        restart_worker(first)
        drained = first.wait_job(stranded["id"], timeout=90)
        assert drained["status"] == "completed"
        assert first.redis_client.llen(first.namespace["queue"]) == 0
        assert second.translation_count() == 0


def test_foreign_instance_token_is_rejected(sandbox, tmp_path):
    env_a, identity_a = prepare_local_instance(sandbox, tmp_path / "a", name="a")
    env_b, identity_b = prepare_local_instance(sandbox, tmp_path / "b", name="b")

    with ExitStack() as lifetime:
        first = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="a", env=env_a, identity=identity_a
            )
        )
        second = lifetime.enter_context(
            start_stack(
                None, sandbox, tmp_path, name="b", env=env_b, identity=identity_b
            )
        )

        path = f"{second.api_url}/api/v1/reader/items/{second.item_id}/translate-jobs"
        foreign = httpx.get(path, headers=first.headers(), timeout=20)
        assert foreign.status_code == 401, foreign.text
        own = httpx.get(path, headers=second.headers(), timeout=20)
        assert own.status_code == 200, own.text
