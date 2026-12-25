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
    if name == "process_file_upload":
        from app.services.import_handler import _process_file_upload

        args[0] = str(runtime_task_namespace().file_root / args[0])
        await _process_file_upload(*args, **kwargs)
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
    raise ValueError("Unknown task name")


async def run_once() -> bool:
    instance = runtime_task_namespace().instance_id
    async with task_session() as session:
        row = (
            await session.execute(
                text("""UPDATE local_executions SET state='running'
            WHERE rowid=(SELECT rowid FROM local_executions WHERE instance_id=:instance
                AND state='queued' ORDER BY rowid LIMIT 1) AND state='queued'
            RETURNING task_id,name,payload"""),
                {"instance": instance},
            )
        ).first()
        await session.commit()
    if not row:
        return False
    result = None
    try:
        args, kwargs = json.loads(row.payload)
        result = await execute(row.name, args, kwargs, row.task_id)
        state = "failed" if result is False else "completed"
    except Exception as exc:
        logger.error("Local task %s failed (%s)", row.task_id, type(exc).__name__)
        state = "failed"
    async with task_session() as session:
        await session.execute(
            text("""UPDATE local_executions SET state=CASE
            WHEN state='cancelling' THEN 'cancelled' ELSE :state END,
            result=:result WHERE task_id=:id AND instance_id=:instance
            AND state IN ('running','cancelling')"""),
            dict(
                state=state,
                result=json.dumps(result),
                id=row.task_id,
                instance=instance,
            ),
        )
        await session.commit()
    return True


async def main():
    from app.infrastructure.database.local import check_local

    with instance_lock():
        await check_local(bootstrap())
        while True:
            if not await run_once():
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
