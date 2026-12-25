"""Run one Local consumer per database, without a broker."""

import asyncio
import json
import logging
from contextlib import contextmanager
from dataclasses import replace

from sqlalchemy import text

from app.bootstrap import bootstrap
from app.infrastructure.database.engine import task_session
from app.infrastructure.tasks.namespace import (
    TaskNamespaceError,
    acquire_beat_lock,
    runtime_task_namespace,
)

logger = logging.getLogger(__name__)


@contextmanager
def instance_lock():
    settings = bootstrap()
    if not settings.is_local:
        raise RuntimeError("Local runner requires a Local database")
    ns = runtime_task_namespace()
    try:
        lock = acquire_beat_lock(
            replace(
                ns, beat_lock_file=settings.database_path.with_suffix(".runner.lock")
            )
        )
    except TaskNamespaceError as exc:
        raise BlockingIOError("Local runner lock unavailable") from exc
    try:
        yield
    finally:
        lock.release()


async def execute(name, args, kwargs, task_id):
    from app.infrastructure.local_settings import sync_local_settings_if_changed

    await sync_local_settings_if_changed()
    if name == "process_file_upload":
        from app.services.import_handler import _process_file_upload

        args[0] = str(runtime_task_namespace().file_root / args[0])
        await _process_file_upload(*args, **kwargs, execution_id=task_id)
        async with task_session() as session:
            status = await session.scalar(
                text("SELECT status FROM local_import_jobs WHERE request_id=:id"),
                {"id": kwargs["request_id"]},
            )
        return status in (None, "cleanup_failed")
    if name == "parse_reader_item_task":
        from app.services.reader_handler import _parse_reader_item_async

        return await _parse_reader_item_async(*args, **kwargs)
    if name == "reindex_document":
        from app.services.document_reindex_handler import _reindex_document

        return bool(await _reindex_document(*args, **kwargs))
    if name == "translate_reader_item_task":
        from app.services.translation_job import run_translation

        return await run_translation(*args, **kwargs, task_id=task_id)
    if name == "writing.run_book_job":
        from app.services.writing.job_handler import _run_book_job_with_owned_engine

        return await _run_book_job_with_owned_engine(*args, **kwargs, task_id=task_id)
    if name == "generate_content_podcast":
        from app.services.podcast_handler import _generate_content_podcast

        return await _generate_content_podcast(
            *args, **kwargs, task_id=task_id, local=True
        )
    raise ValueError("Unknown task name")


async def recover(*, restored=False, finished_id=None):
    """Resolve stale or just-finished deliveries against their business records."""
    instance = runtime_task_namespace().instance_id
    async with task_session() as session:
        rows = (
            await session.execute(
                text("""
            SELECT task_id,name,payload,state,external_pending FROM local_executions
            WHERE instance_id=:instance AND (:finished IS NULL OR task_id=:finished) AND (state IN ('running','cancelling')
                OR (:restored AND state='queued' AND name IN
                    ('writing.run_book_job','translate_reader_item_task','generate_content_podcast')))
        """),
                {"instance": instance, "restored": restored, "finished": finished_id},
            )
        ).all()
        for row in rows:
            args, kwargs = json.loads(row.payload)
            state = "pending_reconcile"
            if row.name in ("translate_reader_item_task", "writing.run_book_job"):
                from app.db import BookJob, TranslationJob

                model = (
                    TranslationJob
                    if row.name == "translate_reader_item_task"
                    else BookJob
                )
                job = await session.get(model, args[0])
                if job and job.celery_task_id != row.task_id:
                    state = "cancelled"
                elif job and job.status in ("completed", "cancelled", "failed"):
                    state = job.status
                elif (
                    job
                    and job.status == "queued"
                    and not restored
                    and finished_id is None
                ):
                    # Both business handlers claim the row before touching the provider.
                    state = "queued"
                elif job:
                    job.status = "pending_reconcile"
                    job.error_message = (
                        "Interrupted task. Verify provider charges before retrying."
                    )
            elif row.name == "process_file_upload":
                status = await session.scalar(
                    text(
                        "SELECT status FROM local_import_jobs WHERE request_id=:request_id"
                    ),
                    kwargs,
                )
                if status in ("pending", "dispatched"):
                    state = "queued"
                elif status in (None, "cleanup_failed"):
                    state = "completed"
                else:
                    state = "failed"
            elif row.name == "parse_reader_item_task":
                from app.db import ReaderItem

                item = await session.get(ReaderItem, args[0])
                meta = (
                    (item.item_metadata or {}).get("_local_parse", {}) if item else {}
                )
                if item and item.parse_status == "ready" and not meta:
                    state = "completed"
                elif meta.get("request_id") != kwargs["request_id"]:
                    state = "cancelled"
                elif item.parse_status == "ready":
                    state = "completed"
                elif item.parse_status == "failed":
                    state = "failed"
                else:
                    state = "queued"
            elif row.name == "generate_content_podcast":
                from app.db import Podcast
                from app.infrastructure.tasks.local_dispatcher import (
                    LocalTaskDispatcher,
                )

                owner = await LocalTaskDispatcher().podcast_owner(session, row.task_id)
                if owner and owner.get("podcast_id"):
                    podcast = await session.get(Podcast, owner["podcast_id"])
                    if (
                        podcast
                        and podcast.search_space_id == owner["search_space_id"]
                        and podcast.file_location
                    ):
                        state = "completed"
            elif row.name == "reindex_document":
                state = "queued"
            if row.state == "cancelling" and state == "queued":
                state = "cancelled"
            await session.execute(
                text("""UPDATE local_executions SET state=:state,
                external_pending=:pending WHERE task_id=:id AND state=:old"""),
                {
                    "id": row.task_id,
                    "state": state,
                    "old": row.state,
                    "pending": state == "pending_reconcile",
                },
            )
        await session.commit()


async def run_once() -> bool:
    instance = runtime_task_namespace().instance_id
    from app.infrastructure.database.local import LocalDatabaseError, _maintenance_lock

    try:
        with _maintenance_lock(bootstrap()):
            async with task_session() as session:
                row = (
                    await session.execute(
                        text("""UPDATE local_executions SET state='running',
                    external_pending=name IN ('translate_reader_item_task','writing.run_book_job','generate_content_podcast')
                    WHERE rowid=(SELECT rowid FROM local_executions WHERE instance_id=:instance
                        AND state='queued' ORDER BY rowid LIMIT 1) AND state='queued'
                    RETURNING task_id,name,payload"""),
                        {"instance": instance},
                    )
                ).first()
                await session.commit()
    except LocalDatabaseError:
        return False
    if not row:
        return False
    result = None
    try:
        args, kwargs = json.loads(row.payload)
        result = await execute(row.name, args, kwargs, row.task_id)
        state = "failed" if result is False else "completed"
        if row.name == "generate_content_podcast":
            state = {"success": "completed", "cancelled": "cancelled"}.get(
                result.get("status"), "pending_reconcile"
            )
    except Exception as exc:
        logger.error("Local task %s failed (%s)", row.task_id, type(exc).__name__)
        state = "failed"
    if row.name in ("translate_reader_item_task", "writing.run_book_job") or (
        state == "failed" and row.name == "generate_content_podcast"
    ):
        await recover(finished_id=row.task_id)
        return True
    async with task_session() as session:
        await session.execute(
            text("""UPDATE local_executions SET state=CASE
            WHEN state='cancelling' AND :state NOT IN ('pending_reconcile','completed') THEN 'cancelled' ELSE :state END,
            external_pending=(:state='pending_reconcile'), result=:result WHERE task_id=:id AND instance_id=:instance
            AND state IN ('running','cancelling')"""),
            {
                "state": state,
                "result": json.dumps(result),
                "id": row.task_id,
                "instance": instance,
            },
        )
        await session.commit()
    return True


async def main():
    from app.infrastructure.database.local import check_local

    with instance_lock():
        await check_local(bootstrap())
        await recover()
        while True:
            if not await run_once():
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
