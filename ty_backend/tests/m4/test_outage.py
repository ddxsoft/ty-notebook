"""T6: durable Local saves survive Redis loss and dependent jobs fail visibly."""

from __future__ import annotations

import sqlite3
import subprocess
from contextlib import closing
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import redis


def test_receipt_reconciliation_never_downgrades_known_work():
    from app.services.task_recovery import (
        RECONCILE_WINDOW_SECONDS,
        classify_task_receipt,
    )

    assert classify_task_receipt(
        "FAILURE",
        execution_id="exec-1",
        business_status="completed",
    ).state == "completed"
    assert classify_task_receipt(
        "FAILURE",
        execution_id="exec-1",
        business_status="running",
    ).state == "processing"
    assert classify_task_receipt(
        "queued",
        execution_id="exec-1",
        age_seconds=3600,
    ).state == "processing"
    reconcile = classify_task_receipt(
        "queued",
        execution_id=None,
        age_seconds=RECONCILE_WINDOW_SECONDS + 1,
    )
    assert reconcile.state == "pending_reconcile"
    assert reconcile.reconcile_at_seconds == RECONCILE_WINDOW_SECONDS
    assert classify_task_receipt(
        "failed", execution_id=None, retryable_error=True
    ).state == "retryable"
    assert classify_task_receipt(
        "failed", execution_id="exec-1"
    ).state == "failed"
    # A broker-side report alone cannot cancel a business row still running.
    assert classify_task_receipt(
        "cancelled", execution_id="exec-1", business_status="running"
    ).state == "processing"



def _blocks(text):
    return [
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": text, "styles": {}}],
            "children": [],
        }
    ]


def test_save_and_retry_during_outage(live_stack):
    headers = live_stack.headers()
    note = httpx.post(
        f"{live_stack.api_url}/api/v1/search-spaces/{live_stack.search_space_id}/notes",
        headers=headers,
        json={"title": "断网笔记", "blocknote_document": _blocks("Redis 中断仍可保存")},
        timeout=15,
    )
    assert note.status_code == 200, note.text

    # Stop only this stack's dedicated Redis server.
    live_stack.redis_client.shutdown(nosave=True)
    saved = httpx.post(
        f"{live_stack.api_url}/api/v1/search-spaces/{live_stack.search_space_id}/notes",
        headers=headers,
        json={"title": "断网后的第二篇", "blocknote_document": _blocks("前台保存不依赖队列")},
        timeout=15,
    )
    assert saved.status_code == 200, saved.text
    search = httpx.get(
        f"{live_stack.api_url}/api/v1/documents/search",
        headers=headers,
        params={"search_space_id": live_stack.search_space_id, "title": "断网后的第二篇"},
        timeout=15,
    )
    assert search.status_code == 200, search.text
    assert search.json()["total"] >= 1

    # A queued operation gets an explicit terminal failure, never a fake queued row.
    unavailable = live_stack.submit_translation()
    assert unavailable.status_code == 503, unavailable.text
    jobs = live_stack.list_jobs()
    assert len(jobs) == 1
    failed = jobs[0]
    assert failed["status"] == "failed"
    assert failed["celery_task_id"]
    assert failed["error_message"] == "Could not enqueue translation job"
    assert "redis://" not in unavailable.text
    with closing(sqlite3.connect(live_stack.db_path)) as connection:
        queued_without_receipt = int(
            connection.execute(
                "SELECT count(*) FROM translation_jobs "
                "WHERE status='queued' AND (celery_task_id IS NULL OR celery_task_id='')"
            ).fetchone()[0]
        )
        assert queued_without_receipt == 0

    # Restore Redis on the same port and retry; only the new job executes.
    from tests.m4.live_stack import _redis_command, _stop, _wait_redis

    port = urlsplit(live_stack.broker_url).port
    assert port is not None
    log_handle = live_stack.redis_log.open("ab")
    replacement = subprocess.Popen(
        [
            *_redis_command(),
            "--port",
            str(port),
            "--bind",
            "0.0.0.0",
            "--protected-mode",
            "no",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        _wait_redis(port, replacement, live_stack.redis_log)
        client = redis.Redis(host="127.0.0.1", port=port)
        retried = live_stack.submit_translation()
        assert retried.status_code == 200, retried.text
        retry_body = retried.json()
        finished = live_stack.wait_job(retry_body["id"], timeout=45)
        assert finished["status"] == "completed"
        assert finished["celery_task_id"] == retry_body["celery_task_id"]
        assert finished["completed_blocks"] == 1
        with closing(sqlite3.connect(live_stack.db_path)) as connection:
            states = [
                row[0]
                for row in connection.execute(
                    "SELECT status FROM translation_jobs ORDER BY id"
                ).fetchall()
            ]
        assert states == ["failed", "completed"]
        assert len(live_stack.provider_requests) == 1
        client.shutdown(nosave=True)
    finally:
        _stop(replacement)
        log_handle.close()


def test_lost_ack_then_late_worker(live_stack):
    """An old delivery arriving after manual retry cannot claim the job."""
    job_id = live_stack.insert_queued_job()
    with closing(sqlite3.connect(live_stack.db_path)) as connection:
        old_id = connection.execute(
            "SELECT celery_task_id FROM translation_jobs WHERE id=?", (job_id,)
        ).fetchone()[0]
        new_id = str(uuid4())
        connection.execute(
            "UPDATE translation_jobs SET celery_task_id=? WHERE id=?",
            (new_id, job_id),
        )
        connection.commit()
    live_stack.foreign_job_id = job_id
    headers = {
        "x-taiyi-instance-id": live_stack.env["TASK_INSTANCE_ID"],
        "x-taiyi-namespace-fingerprint": live_stack.namespace["fingerprint"],
    }
    # The old message was already sent but its acknowledgement was lost.
    live_stack.send_raw(
        "translate_reader_item_task", task_id=old_id, headers=headers
    )
    assert live_stack.result_app().AsyncResult(old_id).get(
        timeout=20, propagate=False
    ) is False
    row = live_stack.job_row(job_id)
    assert row["status"] == "queued"
    assert row["completed_blocks"] == 0
    assert live_stack.translation_count() == 0
    assert live_stack.provider_requests == []

    # Only the new execution ID from the manual retry may do the paid work.
    live_stack.send_raw(
        "translate_reader_item_task", task_id=new_id, headers=headers
    )
    finished = live_stack.wait_job(job_id)
    assert finished["celery_task_id"] == new_id
    assert finished["completed_blocks"] == 1
    assert live_stack.translated_texts(job_id) == ["实时译文"]
    assert len(live_stack.provider_requests) == 1
