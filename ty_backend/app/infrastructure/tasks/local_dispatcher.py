"""SQLite deliveries for the Local profile."""

import json
from typing import get_args

from sqlalchemy import text

from app.infrastructure.database.engine import task_session
from app.infrastructure.tasks.dispatcher import (
    DispatchUnavailable,
    TaskName,
    TaskSnapshot,
)
from app.infrastructure.tasks.namespace import runtime_task_namespace

PATHS = {"process_file_upload": 0, "parse_reader_item_task": 1}


class LocalTaskDispatcher:
    async def enqueue(
        self, session, name: TaskName, args: tuple, kwargs: dict, *, task_id: str
    ) -> str:
        ns = runtime_task_namespace()
        if (
            name not in get_args(TaskName)
            or not task_id
            or kwargs.get("instance_id", ns.instance_id) != ns.instance_id
        ):
            raise DispatchUnavailable("Invalid local delivery")
        values = list(args)
        if name in PATHS:
            i = PATHS[name]
            values[i] = (
                (ns.file_root / values[i])
                .resolve()
                .relative_to(ns.file_root.resolve())
                .as_posix()
            )
        data = {
            "id": task_id,
            "instance": ns.instance_id,
            "name": name,
            "payload": json.dumps([values, kwargs], sort_keys=True, allow_nan=False),
        }
        if name == "generate_content_podcast":
            from app.services.podcast_activity import encode_podcast_task_owner

            space = int(kwargs["search_space_id"])
            owner = encode_podcast_task_owner(
                instance_id=ns.instance_id,
                task_id=task_id,
                space_id=space,
                payload=kwargs,
                podcast_id=kwargs.get("podcast_id"),
            )
            await session.execute(
                text("""INSERT INTO local_executions
                (task_id,instance_id,name,payload,state,space_id,owner)
                VALUES(:id,:instance,:name,:payload,'queued',:space,:owner)
                ON CONFLICT DO NOTHING"""),
                dict(data, space=space, owner=owner),
            )
        else:
            await session.execute(
                text("""INSERT INTO local_executions
                (task_id,instance_id,name,payload,state) VALUES(:id,:instance,:name,:payload,'queued')
                ON CONFLICT(task_id) DO NOTHING"""),
                data,
            )
        match = await session.scalar(
            text("""SELECT 1 FROM local_executions WHERE
            task_id=:id AND instance_id=:instance AND name=:name AND payload=:payload"""),
            data,
        )
        if not match:
            raise DispatchUnavailable("Missing reservation or conflicting delivery")
        return task_id

    async def submit(
        self, name: TaskName, args: tuple, kwargs: dict, *, task_id: str
    ) -> str:
        async with task_session() as session:
            await self.enqueue(session, name, args, kwargs, task_id=task_id)
            await session.commit()
        return task_id

    async def podcast_owner(self, session, task_id):
        from app.services.podcast_activity import decode_podcast_task_owner

        instance = runtime_task_namespace().instance_id
        raw = await session.scalar(
            text("""SELECT owner FROM local_executions
            WHERE instance_id=:instance AND task_id=:id AND name='generate_content_podcast'"""),
            {"instance": instance, "id": task_id},
        )
        return decode_podcast_task_owner(raw, instance_id=instance, task_id=task_id)

    async def active_podcast(self, space_id):
        async with task_session() as session:
            return await session.scalar(
                text("""SELECT task_id FROM local_executions
                WHERE instance_id=:instance AND space_id=:space AND name='generate_content_podcast'
                AND state IN ('queued','running','cancelling','pending_reconcile')"""),
                {"instance": runtime_task_namespace().instance_id, "space": space_id},
            )

    async def retry_podcast(self, session, owner, new_id):
        changed = await session.execute(
            text("""UPDATE local_executions SET state='superseded'
            WHERE task_id=:task_id AND instance_id=:instance_id AND space_id=:search_space_id
            AND state IN ('failed','pending_reconcile','cancelled')"""),
            owner,
        )
        if not changed.rowcount:
            raise DispatchUnavailable("Podcast is not eligible for retry")
        kwargs = dict(
            owner["payload"],
            search_space_id=owner["search_space_id"],
            podcast_id=owner.get("podcast_id"),
        )
        await self.enqueue(
            session, "generate_content_podcast", (), kwargs, task_id=new_id
        )
        await session.commit()

    async def retry_job(self, session, job, name: TaskName) -> bool:
        """Caller authorizes the job and obtains explicit confirmation first."""
        from uuid import uuid4

        from sqlalchemy import update

        old = job.celery_task_id
        new = str(uuid4())
        payload = await session.scalar(
            text("""UPDATE local_executions SET state='superseded'
            WHERE instance_id=:instance AND task_id=:id AND name=:name
            AND state='pending_reconcile' RETURNING payload"""),
            {"instance": runtime_task_namespace().instance_id, "id": old, "name": name},
        )
        if not payload:
            return False
        args, kwargs = json.loads(payload)
        model = type(job)
        if (
            args != [job.id]
            or not (
                await session.execute(
                    update(model)
                    .where(
                        model.id == job.id,
                        model.celery_task_id == old,
                        model.status == "pending_reconcile",
                    )
                    .values(status="queued", celery_task_id=new, error_message=None)
                )
            ).rowcount
        ):
            await session.rollback()
            return False
        await self.enqueue(session, name, tuple(args), kwargs, task_id=new)
        await session.commit()
        await session.refresh(job)
        return True

    async def revoke(self, task_id: str, *, terminate: bool = False) -> None:
        ns = runtime_task_namespace()
        staged = None
        async with task_session() as session:
            row = (
                await session.execute(
                    text("""UPDATE local_executions SET state=CASE
                    WHEN state='queued' OR name='process_file_upload' THEN 'cancelled'
                    ELSE 'cancelling' END
                    WHERE instance_id=:instance AND task_id=:id AND state IN ('queued','running')
                    RETURNING name,payload"""),
                    {"instance": ns.instance_id, "id": task_id},
                )
            ).first()
            if row and row.name == "process_file_upload":
                _, kwargs = json.loads(row.payload)
                # The same write lock fences revalidate_local_import before publication.
                staged = await session.scalar(
                    text("""DELETE FROM local_import_jobs
                    WHERE instance_id=:instance AND request_id=:request
                    AND NOT EXISTS (SELECT 1 FROM local_executions WHERE instance_id=:instance
                        AND name='process_file_upload' AND state IN ('queued','running')
                        AND json_extract(payload,'$[1].request_id')=:request)
                    RETURNING staged_path"""),
                    {"instance": ns.instance_id, "request": kwargs["request_id"]},
                )
            await session.commit()
        if staged:
            from contextlib import suppress

            path = (ns.file_root / staged).resolve()
            if path.is_relative_to((ns.file_root / "imports").resolve()):
                with suppress(OSError):
                    path.unlink(missing_ok=True)

    async def state(self, task_id: str) -> TaskSnapshot:
        async with task_session() as session:
            row = (
                await session.execute(
                    text("""SELECT state,result FROM local_executions
                WHERE instance_id=:instance AND task_id=:id"""),
                    {"instance": runtime_task_namespace().instance_id, "id": task_id},
                )
            ).first()
        if not row:
            return TaskSnapshot("UNKNOWN", None, None)
        return TaskSnapshot(
            row.state.upper(),
            json.loads(row.result) if row.result else None,
            "Local task failed" if row.state == "failed" else None,
        )


async def dismiss_pending_reconcile(
    session, *, task_id: str, expected_name: TaskName
) -> bool:
    """Release the delivery slot in the caller's business transaction."""
    result = await session.execute(
        text("""UPDATE local_executions SET state='cancelled',external_pending=0
        WHERE instance_id=:instance AND task_id=:task AND name=:name AND state='pending_reconcile'"""),
        {
            "instance": runtime_task_namespace().instance_id,
            "task": task_id,
            "name": expected_name,
        },
    )
    return result.rowcount == 1
