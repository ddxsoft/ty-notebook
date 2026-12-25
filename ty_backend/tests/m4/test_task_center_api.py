def test_task_center_api(probe):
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
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1/api/v1/") as c:
        r=await c.get("tasks")
        assert r.status_code==200,r.text
        data=r.json()
        assert data["summary"]==dict(queued=3,running=2,pending_reconcile=1,failed_recent=0)
        rows=data["items"]
        assert [i["domain"] for i in rows[3:]]==["reader_parse","document_reindex","document_import"]
        assert [i["queue_position"] for i in rows[3:]]==[1,2,3]
        assert rows[0]["target_href"]==f"/reader/{item.id}" and rows[0]["can_retry_paid"]
        assert (await c.get("tasks",params={"search_space_id":space+99})).status_code==403
        with patch("app.services.task_center_service.get_user_permissions",AsyncMock(return_value=["documents:read"])):
            items=(await c.get("tasks")).json()["items"]
            assert {i["domain"] for i in items}=={"document_import","document_reindex"}
            assert not any(i["can_cancel"] for i in items)
        async with db.async_session_maker() as session:
            (await session.get(db.TranslationJob,tr.id)).status="completed"
            await session.commit()
        stale=(await c.get("tasks",params={"domain":"translation"})).json()["items"][0]
        assert stale["status"]=="completed" and not stale["can_retry_paid"] and not stale["can_dismiss"]
        config.APP_PROFILE="server"
        data=(await c.get("tasks")).json()
        assert data["profile"]=="server"
        assert {i["domain"] for i in data["items"] if i["can_cancel"]}=={"writing"}
asyncio.run(main())
""")
