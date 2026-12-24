"""T2: a real API and independent Celery process exchange one scoped message."""

from __future__ import annotations

import time
from uuid import UUID, uuid4


def test_real_worker_translates_submitted_job(live_stack):
    assert live_stack.api_process.poll() is None
    assert live_stack.worker_process.poll() is None
    assert live_stack.worker_pid != live_stack.api_pid
    # Eager task execution would hide both the broker and the worker process.
    assert live_stack.env["CELERY_TASK_ALWAYS_EAGER"] == "FALSE"

    response = live_stack.submit_translation()
    assert response.status_code == 200, response.text
    submitted = response.json()
    submitted_id = submitted["celery_task_id"]
    assert submitted["status"] == "queued"
    assert UUID(submitted_id).version == 4

    finished = live_stack.wait_job(submitted["id"])
    assert finished["celery_task_id"] == submitted_id
    assert finished["status"] == "completed"
    assert finished["total_blocks"] == 1
    assert finished["completed_blocks"] == 1
    assert finished["failed_blocks"] == 0
    assert finished["error_message"] is None
    assert live_stack.translated_texts(submitted["id"]) == ["实时译文"]
    assert live_stack.task_result(submitted_id) is True
    assert len(live_stack.provider_requests) == 1
    request = live_stack.provider_requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["json"]["model"] == "deterministic-m4"
    assert live_stack.worker_pid != live_stack.api_pid


def test_worker_rejects_foreign_instance_header_without_retry(live_stack):
    job_id = live_stack.insert_queued_job()
    live_stack.foreign_job_id = job_id
    request_count = live_stack.translation_count()
    provider_count = len(live_stack.provider_requests)
    task_id = str(uuid4())
    live_stack.send_raw(
        "translate_reader_item_task",
        task_id=task_id,
        headers={
            "x-taiyi-instance-id": "another-instance",
            "x-taiyi-namespace-fingerprint": live_stack.namespace["fingerprint"],
        },
    )

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        assert live_stack.worker_process.poll() is None, (
            "worker died: " + live_stack.worker_log.read_text(errors="replace")[-2000:]
        )
        if live_stack.task_state(task_id) == "FAILURE":
            break
        time.sleep(0.25)
    else:
        raise AssertionError(
            f"foreign task was not rejected: {live_stack.task_state(task_id)}"
        )

    assert live_stack.task_state(task_id) == "FAILURE"
    row = live_stack.job_row(job_id)
    assert row["status"] == "queued"
    assert row["completed_blocks"] == 0
    assert live_stack.translation_count() == request_count
    assert len(live_stack.provider_requests) == provider_count
    # Rejected deliveries are acknowledged as failures, not routed for retry.
    assert live_stack.redis_client.llen(live_stack.namespace["queue"]) == 0
