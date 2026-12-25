"""Local task contracts on the existing isolated SQLite runtime."""


def test_local_submit(probe):
    probe("""
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.dispatcher import DispatchUnavailable
from app.infrastructure.database.engine import task_session
from sqlalchemy import text

async def main():
    d = LocalTaskDispatcher()
    async with task_session() as session:
        await d.enqueue(session, 'writing.run_book_job', (9,), {}, task_id='rollback')
        await session.rollback()
    for _ in range(2):
        assert await d.submit('writing.run_book_job', (9,), {}, task_id='job') == 'job'
    async with task_session() as session:
        assert (await session.execute(text('select task_id from local_executions'))).scalars().all() == ['job']
    try:
        await d.submit('writing.run_book_job', (10,), {}, task_id='job')
    except DispatchUnavailable:
        pass
    else:
        raise AssertionError("conflicting payload accepted")
    assert (await d.state('job')).state == 'QUEUED'
    await d.revoke('job')
    assert (await d.state('job')).state == 'CANCELLED'
asyncio.run(main())
""")


def test_local_import_reader_reindex(probe):
    probe(r"""
import httpx
from datetime import UTC, datetime, timedelta
from sqlalchemy import text
from app import db
from app.app import app
from app.infrastructure.tasks.dispatcher import get_task_dispatcher
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.local_runner import run_once, instance_lock
from app.services.knowledge_base_service import KnowledgeBaseService

d = get_task_dispatcher()
assert isinstance(d, LocalTaskDispatcher)
import sys
def reject_broker(event, args):
    if event == "socket.connect" and args[1][1] in {6379, 6381}:
        raise AssertionError("unexpected Redis connection")
sys.addaudithook(reject_broker)
async def main():
    async with app.router.lifespan_context(app):
        assert "app.celery_app" not in sys.modules
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            registered = await client.post("/auth/register", json={"email": "reader-index@example.com", "password": "reader-password-123"})
            assert registered.status_code in (200, 201), registered.text
            login = await client.post("/auth/jwt/login", data={"username": "reader-index@example.com", "password": "reader-password-123"})
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            created = await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Reader Index"})
            assert created.status_code == 200, created.text
            space_id = created.json()["id"]
            me = await client.get("/users/me", headers=auth)
            user_id = me.json()["id"]
            async with db.async_session_maker() as session:
                local_id = str(await session.scalar(text("SELECT instance_id FROM local_instance")))

            from app.config import config
            config.READER_ASYNC_PARSE_THRESHOLD_BYTES = 1
            original = "# Reader Source\n\nOriginal bamboo reader phrase.\n".encode()
            uploaded = await client.post(
                "/api/v1/reader/import/file",
                headers=auth,
                data={"search_space_id": str(space_id), "also_index_to_kb": "true"},
                files={"file": ("reader-source.md", original, "text/markdown")},
            )
            assert uploaded.status_code == 200, uploaded.text
            item_id = uploaded.json()["item_id"]
            assert uploaded.json()["parse_status"] == "parsing"
            with instance_lock():
                try:
                    with instance_lock():
                        raise AssertionError("second runner started")
                except BlockingIOError:
                    pass
                assert await run_once()
                assert await run_once()
                assert not await run_once()
                async with db.async_session_maker() as session:
                    assert await session.scalar(text("SELECT parse_status FROM reader_items")) == "ready"
                    doc_id = await session.scalar(text("SELECT id FROM documents"))
                    from app.services.local_document_write import current_generation
                    generation = await current_generation(session, doc_id)
                await d.submit("reindex_document", (doc_id, user_id),
                    dict(instance_id=local_id, expected_generation=generation), task_id="index")
                assert await run_once()
                assert (await d.state("index")).state == "COMPLETED"
                from app.services.file_import_dispatch import queue_file_import
                from unittest.mock import patch
                from app.services import local_document_write
                async def upload():
                    async with db.async_session_maker() as session:
                        return await queue_file_import(session, d, filename="cancel.md",
                            content=original, search_space_id=space_id, user_id=user_id)
                first = await upload()
                await d.revoke(first["task_id"])
                second = await upload()
                assert second["status"] == "accepted", second
                original_check = local_document_write.revalidate_local_import
                async def cancel_before_write(*args, **kwargs):
                    await d.revoke(second["task_id"])
                    await original_check(*args, **kwargs)
                with patch.object(local_document_write,"revalidate_local_import",cancel_before_write):
                    assert await run_once()
                assert (await d.state(second["task_id"])).state == "CANCELLED"
                assert not await run_once()
            async with db.async_session_maker() as session:
                assert await session.scalar(text("SELECT count(*) FROM local_import_jobs")) == 0
                assert await session.scalar(text("SELECT count(*) FROM documents")) == 1
                assert await KnowledgeBaseService(session).search_documents("bamboo reader phrase", space_id, top_k=20)
            config.TRANSLATION_ENABLED = True
            url = f"/api/v1/reader/items/{item_id}/translate-jobs"
            data = {"target_lang":"zh-CN","style":"standard"}
            submitted = await client.post(url, headers=auth, json=data)
            assert submitted.status_code == 200, submitted.text
            job = submitted.json()
            queued = (await client.get(url, headers=auth)).json()[0]
            assert queued["status"] == "queued" and queued["can_retry_paid"] is False, queued
            async with db.async_session_maker() as session:
                await session.execute(
                    text(
                        "UPDATE translation_jobs SET created_at=:old, error_message=:receipt "
                        "WHERE id=:id"
                    ),
                    {
                        "old": (datetime.now(UTC) - timedelta(seconds=120)).isoformat(),
                        "receipt": "Dispatch confirmation pending",
                        "id": job["id"],
                    },
                )
                await session.commit()
            inferred = (await client.get(url, headers=auth)).json()[0]
            assert inferred["status"] == "pending_reconcile", inferred
            assert inferred["can_retry_paid"] is False, inferred
            from app.infrastructure.tasks.local_runner import recover
            await recover(restored=True)
            duplicate = await client.post(url, headers=auth, json=data)
            assert duplicate.status_code == 409, duplicate.text
            assert (await client.get(url,headers=auth)).json()[0]["can_retry_paid"]
            retry = "/api/v1/reader/translate-jobs/" + str(job["id"]) + "/retry"
            assert (await client.post(retry,headers=auth)).status_code == 409
            retried = await client.post(retry+"?confirm_duplicate_cost=true", headers=auth)
            assert retried.status_code == 200, retried.text
            assert retried.json()["celery_task_id"] != job["celery_task_id"]
            assert (await client.post(retry+"?confirm_duplicate_cost=true",headers=auth)).status_code == 409
asyncio.run(main())
""")


def test_local_recovery(probe):
    probe("""
from app.infrastructure.tasks import local_runner as runner
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher

async def main():
    d = LocalTaskDispatcher()
    calls = []
    async def interrupted(*args):
        calls.append(args)
        raise asyncio.CancelledError
    runner.execute = interrupted
    await d.submit("translate_reader_item_task", (41,), {"skip_user_edited": False}, task_id="lost")
    try:
        await runner.run_once()
    except asyncio.CancelledError:
        pass
    await runner.recover()
    assert not await runner.run_once()
    assert len(calls) == 1 and calls[0][2]["skip_user_edited"] is False
    assert (await d.state("lost")).state == "PENDING_RECONCILE"
    await d.submit("translate_reader_item_task", (42,), {}, task_id="snapshot")
    await runner.recover(restored=True)
    assert not await runner.run_once()
    assert (await d.state("snapshot")).state == "PENDING_RECONCILE"
    async def receipt_failed(*args):
        return False
    runner.execute = receipt_failed
    await d.submit("translate_reader_item_task", (43,), {}, task_id="uncertain")
    assert await runner.run_once()
    assert (await d.state("uncertain")).state == "PENDING_RECONCILE"
asyncio.run(main())
""")


def test_local_podcast(probe):
    probe("""
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from fastapi import HTTPException
from app import db
from app.agents.new_chat.tools import podcast as tool
from app.routes import podcasts_routes as routes
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.local_runner import run_once
from app.services import podcast_activity

async def main():
    d = LocalTaskDispatcher()
    async with db.async_session_maker() as session:
        user = db.User(email="audio@example.com", hashed_password="x", is_active=True)
        other = db.User(email="other@example.com", hashed_password="x", is_active=True)
        viewer = db.User(email="audio-viewer@example.com", hashed_password="x", is_active=True)
        session.add_all([user,other,viewer])
        await session.flush()
        space = db.SearchSpace(name="Podcast", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(search_space_id=space.id,user_id=user.id,is_owner=True))
        role = db.SearchSpaceRole(
            name="Podcast reader",
            permissions=[db.Permission.PODCASTS_READ.value],
            search_space_id=space.id,
        )
        session.add(role)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                search_space_id=space.id,
                user_id=viewer.id,
                role_id=role.id,
                is_owner=False,
            )
        )
        await session.commit()
        runtime = SimpleNamespace(context=SimpleNamespace(search_space_id=space.id,user_id=str(user.id)))
        generate = tool.create_generate_podcast_tool().coroutine
        with patch.object(tool, "get_task_dispatcher", return_value=d), patch.object(podcast_activity, "_client", side_effect=AssertionError("Redis")):
            first = await generate(source_content="text", runtime=runtime)
            assert first["status"] == "processing", first
            task = first["task_id"]
            busy = await generate(source_content="text", runtime=runtime)
            assert busy["status"] == "already_generating" and busy["task_id"] == task
            for action in [routes.get_podcast_task_status, routes.retry_podcast_task]:
                try:
                    await action(task, session=session, user=other, dispatcher=d)
                except HTTPException as exc:
                    assert exc.status_code == 403, exc
                else:
                    raise AssertionError("foreign user allowed")
            active = await routes.active_podcast_task(space.id, session, user, d)
            assert active == {
                "task_id": task,
                "status": "processing",
                "can_retry_paid": False,
            }, active
            import time
            with patch.object(routes.time, "time", return_value=time.time() + 3600):
                stale = await routes.active_podcast_task(space.id, session, user, d)
            assert stale == {
                "task_id": task,
                "status": "pending_reconcile",
                "can_retry_paid": False,
            }, stale
            from app.infrastructure.tasks.local_runner import recover
            await recover(restored=True)
            try:
                await routes.active_podcast_task(space.id, session, other, d)
            except HTTPException as exc:
                assert exc.status_code == 403
            else:
                raise AssertionError("foreign active task exposed")
            active = await routes.active_podcast_task(space.id, session, user, d)
            assert active == {"task_id":task,"status":"pending_reconcile","can_retry_paid":True}, active
            restricted = await routes.active_podcast_task(space.id, session, viewer, d)
            assert restricted == {
                "task_id": task,
                "status": "pending_reconcile",
                "can_retry_paid": False,
            }, restricted
            try:
                await routes.retry_podcast_task(task, session, viewer, d, True)
            except HTTPException as exc:
                assert exc.status_code == 403, exc
            else:
                raise AssertionError("read-only user retried podcast")
            retried = await routes.retry_podcast_task(task, session, user, d, True)
            assert retried["task_id"] != task
            task = retried["task_id"]
            from app.services.podcast_handler import podcaster_graph
            with patch.object(podcaster_graph, "ainvoke", new=AsyncMock(return_value={"final_podcast_file_path":"fixture.mp3"})):
                assert await run_once()
            assert (await d.state(task)).state == "COMPLETED", await d.state(task)
            owner = await d.podcast_owner(session, task)
            assert owner["search_space_id"] == space.id and owner["podcast_id"]
            assert not await run_once()
asyncio.run(main())
""")


def test_local_writing_paid_retry_requires_restored_state(probe):
    probe(r"""
from datetime import UTC, datetime, timedelta
from fastapi import HTTPException
from app import db
from app.config import config
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.local_runner import recover
from app.routes.writing_jobs_routes import list_book_jobs, retry_book_job
from app.services.task_recovery import PENDING_RECEIPT

async def main():
    config.WRITING_ENABLED = True
    config.WRITING_AI_ENABLED = True
    dispatcher = LocalTaskDispatcher()
    now = datetime.now(UTC)
    async with db.async_session_maker() as session:
        owner = db.User(email="writer@example.com", hashed_password="x", is_active=True)
        viewer = db.User(email="writer-viewer@example.com", hashed_password="x", is_active=True)
        session.add_all([owner, viewer])
        await session.flush()
        space = db.SearchSpace(name="Paid writing", user_id=owner.id)
        session.add(space)
        await session.flush()
        session.add(db.SearchSpaceMembership(search_space_id=space.id, user_id=owner.id, is_owner=True))
        role = db.SearchSpaceRole(
            name="Reader",
            permissions=[db.Permission.DOCUMENTS_READ.value],
            search_space_id=space.id,
        )
        session.add(role)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                search_space_id=space.id,
                user_id=viewer.id,
                role_id=role.id,
                is_owner=False,
            )
        )
        book = db.Book(
            search_space_id=space.id,
            created_by_id=owner.id,
            title="Retry book",
            updated_at=now,
        )
        session.add(book)
        await session.flush()
        job = db.BookJob(
            search_space_id=space.id,
            book_id=book.id,
            job_type="consistency_check",
            status="queued",
            params={},
            progress_current=0,
            progress_total=0,
            celery_task_id="writing-attempt-1",
            error_message=PENDING_RECEIPT,
            created_by_id=owner.id,
            created_at=now - timedelta(seconds=120),
            updated_at=now - timedelta(seconds=120),
        )
        session.add(job)
        await session.flush()
        await dispatcher.enqueue(
            session,
            "writing.run_book_job",
            (job.id,),
            {},
            task_id="writing-attempt-1",
        )
        await session.commit()

        inferred = (await list_book_jobs(book.id, None, None, 20, session, owner))[0]
        assert inferred.status == "pending_reconcile", inferred
        assert inferred.can_retry_paid is False, inferred

        await recover(restored=True)
        await session.refresh(job)
        await session.refresh(book)
        explicit = (await list_book_jobs(book.id, None, None, 20, session, owner))[0]
        assert explicit.status == "pending_reconcile", explicit
        assert explicit.can_retry_paid is True, explicit
        restricted = (await list_book_jobs(book.id, None, None, 20, session, viewer))[0]
        assert restricted.can_retry_paid is False, restricted

        try:
            await retry_book_job(book.id, job.id, session, owner, dispatcher)
        except HTTPException as exc:
            assert exc.status_code == 409, exc
        else:
            raise AssertionError("paid retry without confirmation")

        retried = await retry_book_job(book.id, job.id, session, owner, dispatcher, True)
        assert retried.status == "queued", retried
        assert retried.celery_task_id != "writing-attempt-1", retried
        assert retried.can_retry_paid is False, retried

asyncio.run(main())
""")
