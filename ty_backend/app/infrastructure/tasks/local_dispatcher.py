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
        data = dict(
            id=task_id,
            instance=ns.instance_id,
            name=name,
            payload=json.dumps([values, kwargs], sort_keys=True, allow_nan=False),
        )
        if name == "generate_content_podcast":
            await session.execute(
                text("""UPDATE local_executions SET state='queued',payload=:payload
                WHERE instance_id=:instance AND task_id=:id AND name=:name
                AND state='reserved' AND owner IS NOT NULL AND space_id=:space"""),
                dict(
                    data,
                    space=kwargs.get(
                        "search_space_id", values[1] if len(values) > 1 else None
                    ),
                ),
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
            dict(instance=runtime_task_namespace().instance_id, id=old, name=name),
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
        async with task_session() as session:
            await session.execute(
                text("""UPDATE local_executions SET state=CASE state
                WHEN 'queued' THEN 'cancelled' ELSE 'cancelling' END
                WHERE instance_id=:instance AND task_id=:id AND state IN ('queued','running')"""),
                dict(instance=runtime_task_namespace().instance_id, id=task_id),
            )
            await session.commit()

    async def state(self, task_id: str) -> TaskSnapshot:
        async with task_session() as session:
            row = (
                await session.execute(
                    text("""SELECT state,result FROM local_executions
                WHERE instance_id=:instance AND task_id=:id"""),
                    dict(instance=runtime_task_namespace().instance_id, id=task_id),
                )
            ).first()
        if not row:
            return TaskSnapshot("UNKNOWN", None, None)
        return TaskSnapshot(
            row.state.upper(),
            json.loads(row.result) if row.result else None,
            "Local task failed" if row.state == "failed" else None,
        )
