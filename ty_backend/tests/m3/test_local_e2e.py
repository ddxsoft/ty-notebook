"""T8: Local ASGI acceptance through real auth, routes, uploads, tools and restart."""


def test_local_asgi_search_import_restart_and_maintenance(probe) -> None:
    probe(
        r"""
import asyncio
from sqlalchemy import select, text

import httpx
from app import db
from app.app import app
from app.bootstrap import bootstrap
from app.agents.new_chat.tools.knowledge_base import search_knowledge_base_async
from app.infrastructure.tasks.dispatcher import get_task_dispatcher
from app.infrastructure.database import search_index
from app.services.knowledge_base_service import KnowledgeBaseService
from app.tasks.celery_tasks.document_tasks import _process_file_upload

queued = []
class RecordingDispatcher:
    async def submit(self, name, args, kwargs, *, task_id):
        queued.append((args, kwargs))
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

dispatcher = RecordingDispatcher()
app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher

EMAIL = "m3-e2e@example.com"
PASSWORD = "e2e-password-123"

def blocks(*texts):
    return [
        {"type": "paragraph", "content": [{"type": "text", "text": text, "styles": {}}], "children": []}
        for text in texts
    ]

async def hits_for(session, space_id, term):
    return [hit["document_id"] for hit in await KnowledgeBaseService(session).search_documents(term, space_id, top_k=20)]

async def run():
    settings = bootstrap()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            registered = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
            assert registered.status_code in (200, 201), registered.text
            login = await client.post("/auth/jwt/login", data={"username": EMAIL, "password": PASSWORD})
            assert login.status_code == 200, login.text
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            me = await client.get("/users/me", headers=auth)
            assert me.status_code == 200
            user_id = me.json()["id"]
            created_space = await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Local E2E A"})
            assert created_space.status_code == 200, created_space.text
            space_a = created_space.json()["id"]
            second_space = await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Local E2E B"})
            space_b = second_space.json()["id"]

            note = await client.post(
                f"/api/v1/search-spaces/{space_a}/notes", headers=auth,
                json={"title": "E2E古琴谱", "blocknote_document": blocks("古琴谱与中医 首版")},
            )
            assert note.status_code == 200, note.text
            note_id = note.json()["id"]
            async with db.async_session_maker() as session:
                for term in ("琴", "古琴", "古琴谱"):
                    assert note_id in await hits_for(session, space_a, term), term
            other_note = await client.post(
                f"/api/v1/search-spaces/{space_b}/notes", headers=auth,
                json={"title": "B空间保留", "blocknote_document": blocks("B空间保留古琴谱")},
            )
            assert other_note.status_code == 200
            other_id = other_note.json()["id"]

            markdown = "导入文件初稿\n\n古琴谱尾段导入唯一词".encode()
            upload = await client.post(
                "/api/v1/documents/fileupload", headers=auth,
                data={"search_space_id": str(space_a)},
                files=[("files", ("e2e-import.md", markdown, "text/markdown"))],
            )
            assert upload.status_code == 200 and upload.json()["files"][0]["status"] == "accepted", upload.text
            args, kwargs = queued.pop(0)
            await _process_file_upload(*args, **kwargs)
            async with db.async_session_maker() as session:
                imported = await session.scalar(select(db.Document).where(db.Document.title == "e2e-import.md"))
                imported_id = imported.id
                assert imported_id in await hits_for(session, space_a, "尾段导入唯一词")
                output = await search_knowledge_base_async(
                    "古琴谱", space_a, session, document_types=["NOTE"], top_k=5, user_id=user_id
                )
                chunk_ids = [
                    row[0]
                    for row in (
                        await session.execute(
                            text("SELECT id FROM chunks WHERE document_id=:id ORDER BY id"), {"id": note_id}
                        )
                    ).all()
                ]
                assert chunk_ids and all(f"id='{chunk_id}'" in output for chunk_id in chunk_ids)
                assert await hits_for(session, space_b, "尾段导入唯一词") == []
                assert other_id in await hits_for(session, space_b, "古琴谱")

            saved = await client.post(
                f"/api/v1/search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": blocks("更新后的标题", "更新后的古琴谱段落")},
            )
            assert saved.status_code == 200, saved.text
            async with db.async_session_maker() as session:
                assert note_id in await hits_for(session, space_a, "更新后的古琴谱")
                assert other_id in await hits_for(session, space_b, "古琴谱")

        # Process exit is simulated by leaving lifespan; state stays on the real file.
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
            login = await client.post("/auth/jwt/login", data={"username": EMAIL, "password": PASSWORD})
            assert login.status_code == 200, login.text
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            async with db.async_session_maker() as session:
                assert note_id in await hits_for(session, space_a, "更新后的古琴谱")
                assert imported_id in await hits_for(session, space_a, "尾段导入唯一词")
                assert other_id in await hits_for(session, space_b, "古琴谱")
                report, code = await search_index.rebuild_local_index(settings, space_a)
                assert code == 0 and report["total"] == 2, report
                assert note_id in await hits_for(session, space_a, "更新后的古琴谱")
            cleared = await client.post(
                f"/api/v1/search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": []},
            )
            assert cleared.status_code == 200, cleared.text
            async with db.async_session_maker() as session:
                assert await hits_for(session, space_a, "更新后的古琴谱") == []
            deleted = await client.delete(f"/api/v1/documents/{imported_id}", headers=auth)
            assert deleted.status_code == 200, deleted.text
            async with db.async_session_maker() as session:
                assert await hits_for(session, space_a, "尾段导入唯一词") == []
                assert other_id in await hits_for(session, space_b, "古琴谱")
                report, code = await search_index.rebuild_local_index(settings, space_a)
                assert code == 0 and report["total"] == 1, report
                assert other_id in await hits_for(session, space_b, "古琴谱")

asyncio.run(run())
"""
    )
