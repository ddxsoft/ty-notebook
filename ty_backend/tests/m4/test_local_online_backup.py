def test_online_backup(probe, sandbox):
    import shutil

    from tests.baseline_v050._isolation import BACKEND_ROOT

    shutil.copytree(
        BACKEND_ROOT / "scripts",
        sandbox / "scripts",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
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
        from sqlalchemy import text,select
        from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
        import sys,subprocess,sqlite3
        from contextlib import closing
        root=settings.database_path.parent
        (root/"files").mkdir(exist_ok=True)
        (root/"files/doc.txt").write_text("test")
        (root/"local-secret.key").write_text("secret")
        (root/"local-settings.json").write_text("{}")
        async with db.async_session_maker() as session:
            space=await session.scalar(select(db.SearchSpace.id))
            book=db.Book(search_space_id=space,title="test")
            session.add(book)
            await session.flush()
            job=db.BookJob(search_space_id=space,book_id=book.id,job_type="draft_chapter",celery_task_id="paid")
            session.add(job)
            await session.flush()
            await LocalTaskDispatcher().enqueue(session,"writing.run_book_job",(job.id,),{},task_id="paid")
            await session.commit()
        url="local/maintenance/backups"
        r=await c.post(url)
        assert r.status_code==201,r.text
        name=r.json()["name"]
        folder=root/"backups"/name
        assert r.json()["verified"] and (folder/"manifest.json").is_file()
        assert not list(folder.rglob("local-secret.key")) and not list(folder.rglob("local-settings.json"))
        assert (await c.get(url)).json()["backups"][0]["name"]==name
        assert (await c.post(f"{url}/{name}/verify")).json()["ok"]
        target=root.parent/"restored"
        for cmd,args in [("verify",["--target",str(folder)]),("restore",["--source",str(folder),"--target",str(target)])]:
            result=subprocess.run([sys.executable,"-m","scripts.m5",cmd,*args,"--report",str(root.parent/(cmd+".json"))],capture_output=True,text=True,timeout=80)
            assert result.returncode==0,result.stderr
        with closing(sqlite3.connect(target/"ty-notebook.db")) as conn:
            assert conn.execute("select state from local_executions where task_id='paid'").fetchone()==("pending_reconcile",)
        for bad in ("%2E%2E","%2E%2E%5Cfiles","fake","C%3A%5Cfiles"):
            assert (await c.delete(url+"/"+bad)).status_code in (400,404)
            assert (await c.post(url+"/"+bad+"/verify")).status_code in (400,404)
        assert (root/"files/doc.txt").read_text()=="test"
        (folder/"files/doc.txt").write_text("tampered")
        assert not (await c.post(f"{url}/{name}/verify")).json()["ok"]
        assert (await c.delete(url+"/"+name)).json()["deleted"] and not folder.exists()
        async with db.async_session_maker() as session:
            await session.execute(text("UPDATE local_executions SET state='running'"))
            await session.commit()
        assert (await c.post(url)).status_code==409
asyncio.run(main())
""")
