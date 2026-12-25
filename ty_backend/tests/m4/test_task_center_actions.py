def test_task_center_actions(probe):
    probe("""
import httpx
from sqlalchemy import select,text
from app import db
from app.app import app
from app.users import current_active_user
from app.services.local_identity import initialize_local_owner
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.config import config
from unittest.mock import patch,AsyncMock

async def main():
    d=LocalTaskDispatcher()
    ns=runtime_task_namespace()
    async with db.async_session_maker() as session:
        owner=await initialize_local_owner(session,created=True)
        space=await session.scalar(select(db.SearchSpace.id))
        item=db.ReaderItem(search_space_id=space,title="reader",source_type="file",source_id="a",format="txt")
        book=db.Book(search_space_id=space,title="novel")
        doc=db.Document(search_space_id=space,title="doc",content="test",content_hash="hash",document_type=db.DocumentType.FILE)
        session.add_all([item,book,doc])
        await session.flush()
        tr=db.TranslationJob(search_space_id=space,reader_item_id=item.id,target_lang="zh",celery_task_id="tr",status="pending_reconcile")
        wr=db.BookJob(search_space_id=space,book_id=book.id,job_type="outline",celery_task_id="wr",status="running")
        session.add_all([tr,wr])
        await session.flush()
        await d.enqueue(session,"translate_reader_item_task",(tr.id,),{},task_id="tr")
        await d.enqueue(session,"writing.run_book_job",(wr.id,),{},task_id="wr")
        await d.enqueue(session,"parse_reader_item_task",(item.id,"test.txt","txt"),{},task_id="parse")
        await d.enqueue(session,"reindex_document",(doc.id,str(owner.id)),{},task_id="idx")
        await d.enqueue(session,"process_file_upload",("imports/file","file.txt",space,str(owner.id)),{"request_id":"req"},task_id="imp")
        await d.enqueue(session,"generate_content_podcast",(),{"search_space_id":space},task_id="pod")
        await session.execute(text("UPDATE local_executions SET state=CASE task_id WHEN 'tr' THEN 'pending_reconcile' WHEN 'wr' THEN 'running' WHEN 'pod' THEN 'running' ELSE 'queued' END"))
        await session.commit()
    app.dependency_overrides[current_active_user]=lambda:owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1/api/v1/tasks") as c:
        staged=ns.file_root/"imports/file"
        staged.parent.mkdir(parents=True,exist_ok=True)
        staged.write_text("test")
        async with db.async_session_maker() as session:
            await session.execute(text("INSERT INTO local_import_jobs(request_id,instance_id,search_space_id,user_id,source_key,staged_path,expected_generation,status,created_at) VALUES ('req',:inst,:space,:user,'key','imports/file','gen','pending',CURRENT_TIMESTAMP)"),{"inst":ns.instance_id,"space":space,"user":str(owner.id)})
            await session.commit()
        from types import SimpleNamespace
        from uuid import uuid4
        app.dependency_overrides[current_active_user]=lambda:SimpleNamespace(id=uuid4())
        assert (await c.post("document_import/imp/cancel")).status_code==403
        app.dependency_overrides[current_active_user]=lambda:owner
        assert (await c.post("document_import/imp/cancel")).json()["cancelled"]
        assert not staged.exists()
        assert (await c.post("podcast/pod/cancel")).json()["status"]=="cancelling"
        assert await d.active_podcast(space)=="pod"
        assert (await c.post("podcast/pod/dismiss",json={})).status_code==400
        confirm={"confirm_abandon":True}
        assert (await c.post("podcast/pod/dismiss",json=confirm)).status_code==409
        async with db.async_session_maker() as session:
            await session.execute(text("UPDATE local_executions SET state='pending_reconcile' WHERE task_id IN ('pod','wr')"))
            (await session.get(db.BookJob,wr.id)).status="pending_reconcile"
            await session.commit()
        for ref in ("podcast/pod",f"translation/{tr.id}",f"writing/{wr.id}"):
            response=await c.post(ref+"/dismiss",json=confirm)
            assert response.status_code==200 and response.json()["dismissed"],response.text
            assert (await c.post(ref+"/dismiss",json=confirm)).status_code==409
        async with db.async_session_maker() as session:
            assert (await session.get(db.BookJob,wr.id)).status=="cancelled"
            assert (await session.get(db.TranslationJob,tr.id)).status=="cancelled"
            await d.enqueue(session,"generate_content_podcast",(),{"search_space_id":space},task_id="next")
            await session.commit()
        config.APP_PROFILE="server"
        assert (await c.post("podcast/next/cancel")).status_code==400
asyncio.run(main())
""")
