"""T9 step 1: two Local instances share a host without sharing work.

Local first: it exercises the same namespace, queue, result-backend and file-root
machinery the Server profile uses, without needing a second database engine.
The Server stack joins this file once the Local skeleton is green.
"""

from __future__ import annotations

import time
from contextlib import ExitStack

from tests.m4.live_stack import (
    _stop,
    postgres_container,
    prepare_local_instance,
    prepare_server_instance,
    start_stack,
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
