def test_maintenance_runtime(probe):
    probe("""
import httpx
from types import SimpleNamespace
from uuid import uuid4
from app import db
from app.app import app
from app.users import current_active_user
from app.services.local_identity import initialize_local_owner
from app.infrastructure import local_settings as s

async def main():
    async with db.async_session_maker() as session:
        owner=await initialize_local_owner(session,created=True)
    app.dependency_overrides[current_active_user]=lambda:owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1/api/v1/") as c:
        from sqlalchemy import select,text
        from app.infrastructure.database.local import _maintenance_lock
        from app.infrastructure.tasks.local_runner import run_once,instance_lock
        from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
        r=await c.get("system/runtime")
        assert r.status_code==200,r.text
        data=r.json()
        assert data["runner"]["status"]=="offline" and data["schema_version"]=="0006_reader_annotations"
        assert data["storage"]["database_bytes"]>0 and data["fts_index"] and data["instance_id"]
        with instance_lock():
            assert (await c.get("system/runtime")).json()["runner"]["alive"]
        from app.services.local_maintenance import maintenance_guard
        async with db.async_session_maker() as session:
            space=await session.scalar(select(db.SearchSpace.id))
            session.add(db.Document(search_space_id=space,title="dirty",content="test",content_hash="hash",document_type=db.DocumentType.FILE))
            await session.commit()
        url="local/maintenance/index-"
        assert (await c.get(url+"check")).json()["pending_repairs"]>0
        r=await c.post(url+"rebuild",json={"space_id":None})
        assert r.status_code==200 and r.json()["pending_repairs"]==0,r.text
        await LocalTaskDispatcher().submit("writing.run_book_job",(9,),{},task_id="queued")
        with _maintenance_lock(settings):
            assert not await run_once()
            assert (await c.post(url+"rebuild",json={})).status_code==409
        with maintenance_guard(settings):
            for endpoint,key in [("documents/fileupload","files"),("reader/import/file","file")]:
                r=await c.post(endpoint,files={key:("test.txt",b"test")},data={"search_space_id":space})
                assert r.status_code==409,r.text
        async with db.async_session_maker() as session:
            await session.execute(text("update local_executions set state='running'"))
            await session.commit()
        assert (await c.post(url+"rebuild",json={})).status_code==409
        app.dependency_overrides[current_active_user]=lambda:SimpleNamespace(id=uuid4())
        assert "runner" not in (await c.get("system/runtime")).json()
        assert (await c.get(url+"check")).status_code==403
        from app.config import config
        config.APP_PROFILE="server"
        assert (await c.get("system/runtime")).json()["search_mode"]=="hybrid_pgvector"
asyncio.run(main())
""")
