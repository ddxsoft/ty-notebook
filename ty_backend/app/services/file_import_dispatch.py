"""Stage Local file imports and submit them through the task boundary."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Document, DocumentType
from app.infrastructure.tasks.dispatcher import DispatchUnavailable, TaskDispatcher
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.services.local_document_write import current_generation, current_instance_id
from app.utils.document_converters import generate_unique_identifier_hash

logger = logging.getLogger(__name__)


def safe_upload_suffix(filename: str) -> str:
    suffix = os.path.splitext(filename or "")[1]
    return suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix) else ""


async def queue_file_import(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    filename: str,
    content: bytes,
    search_space_id: int,
    user_id: str,
) -> dict:
    """Reuse one durable request while giving every delivery a fresh task ID."""
    uid = str(user_id)
    unique_hash = generate_unique_identifier_hash(
        DocumentType.FILE, filename, search_space_id
    )
    raw_hash = hashlib.sha256(f"{search_space_id}:".encode() + content).hexdigest()
    source_key = f"{unique_hash}:{raw_hash}"
    namespace = runtime_task_namespace()
    file_root = namespace.file_root
    stage_root = (file_root / "imports").resolve()
    instance_id = await current_instance_id(session)
    if instance_id != namespace.instance_id:
        raise RuntimeError("Local import session belongs to another instance")
    existing = await session.scalar(
        select(Document).where(Document.unique_identifier_hash == unique_hash)
    )
    expected_generation = (
        await current_generation(session, existing.id) if existing is not None else None
    )
    if existing is not None and not expected_generation:
        return {
            "filename": filename,
            "status": "retry",
            "detail": "Projection metadata is missing; run search_index rebuild and retry",
        }

    job = (
        (
            await session.execute(
                text(
                    "SELECT request_id, staged_path, expected_generation, status "
                    "FROM local_import_jobs WHERE instance_id=:instance "
                    "AND search_space_id=:space AND user_id=:user "
                    "AND source_key=:key AND status IN ('pending','dispatched','processing','failed') "
                    "ORDER BY created_at LIMIT 1"
                ),
                {
                    "instance": instance_id,
                    "space": search_space_id,
                    "user": uid,
                    "key": source_key,
                },
            )
        )
        .mappings()
        .first()
    )
    if job is not None and job["expected_generation"] != expected_generation:
        await session.execute(
            text(
                "UPDATE local_import_jobs SET status='stale', updated_at=:now "
                "WHERE request_id=:request"
            ),
            {"now": datetime.now(UTC).isoformat(), "request": job["request_id"]},
        )
        await session.commit()
        job = None
    if job is not None and job["status"] != "pending":
        # A crashed worker or lost delivery can be reclaimed on re-upload.
        reclaimed = await session.execute(
            text(
                "UPDATE local_import_jobs SET status='pending', updated_at=:now "
                "WHERE request_id=:request AND status=:status AND "
                "(status='failed' OR julianday(coalesce(updated_at, created_at)) "
                "<= julianday('now', '-1 hour'))"
            ),
            {
                "request": job["request_id"],
                "status": job["status"],
                "now": datetime.now(UTC).isoformat(),
            },
        )
        await session.commit()
        if not reclaimed.rowcount:
            return {
                "filename": filename,
                "status": "already_processing",
                "request_id": job["request_id"],
            }

    created_job = False
    if job is None:
        request_id = str(uuid.uuid4())
        relative_path = f"imports/{request_id}{safe_upload_suffix(filename)}"
        expected_generation_arg = expected_generation
        created_job = True
    else:
        request_id = job["request_id"]
        relative_path = job["staged_path"]
        expected_generation_arg = job["expected_generation"]
    stage_path = (file_root / relative_path).resolve()
    if not stage_path.is_relative_to(stage_root):
        raise RuntimeError("Invalid staged import path")
    stage_path.parent.mkdir(parents=True, exist_ok=True)
    if not stage_path.is_file():
        stage_path.write_bytes(content)

    from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

    local = isinstance(dispatcher, LocalTaskDispatcher)
    delivery_id = str(uuid.uuid4())
    if created_job:
        now = datetime.now(UTC).isoformat()
        try:
            if existing is not None:
                existing.content_needs_reindexing = True
            await session.execute(
                text(
                    "INSERT INTO local_import_jobs(request_id, instance_id, "
                    "search_space_id, user_id, source_key, staged_path, "
                    "expected_generation, status, created_at) VALUES (:request, "
                    ":instance, :space, :user, :key, :path, :generation, "
                    "'pending', :created)"
                ),
                {
                    "request": request_id,
                    "instance": instance_id,
                    "space": search_space_id,
                    "user": uid,
                    "key": source_key,
                    "path": relative_path,
                    "generation": expected_generation_arg,
                    "created": now,
                },
            )
            if not local:
                await session.commit()
        except Exception:
            await session.rollback()
            stage_path.unlink(missing_ok=True)
            raise

    try:
        submit = dispatcher.submit
        if local:
            from functools import partial

            submit = partial(dispatcher.enqueue, session)
        execution_id = await submit(
            "process_file_upload",
            (str(stage_path), filename, search_space_id, uid),
            {
                "expected_generation": expected_generation_arg,
                "instance_id": instance_id,
                "request_id": request_id,
            },
            task_id=delivery_id,
        )
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise DispatchUnavailable("Task execution ID was not returned")
    except Exception as exc:
        logger.warning(
            "Local import dispatch failed for request %s (%s)",
            request_id,
            type(exc).__name__,
        )
        await session.rollback()
        if local and created_job:
            stage_path.unlink(missing_ok=True)
            raise
        return {
            "filename": filename,
            "status": "retry",
            "request_id": request_id,
            "detail": "Task dispatch failed; the staged upload is retained for retry",
        }
    try:
        await session.execute(
            text(
                "UPDATE local_import_jobs SET status='dispatched', updated_at=:now "
                "WHERE request_id=:request AND instance_id=:instance AND status='pending'"
            ),
            {
                "now": datetime.now(UTC).isoformat(),
                "request": request_id,
                "instance": instance_id,
            },
        )
        await session.commit()
    except Exception:
        await session.rollback()
        # The pending record remains and a retry can dispatch it idempotently.
        return {
            "filename": filename,
            "status": "retry",
            "request_id": request_id,
            "detail": "Dispatch acknowledgement was not saved; retry is safe",
        }
    return {
        "filename": filename,
        "status": "accepted",
        "request_id": request_id,
        "task_id": execution_id,
        "retry": False,
    }


__all__ = ["queue_file_import", "safe_upload_suffix"]
