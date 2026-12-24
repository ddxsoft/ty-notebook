"""T3: Reader indexing and async parsing use instance-scoped staged inputs."""

from __future__ import annotations


def test_reader_also_index_uses_staged_job(probe):
    probe(
        r"""
import json
from pathlib import Path
from types import SimpleNamespace
from celery.app.task import Task
import httpx
from sqlalchemy import select, text
from app import db
from app.app import app
from app.bootstrap import bootstrap
from app.infrastructure.tasks.dispatcher import DispatchUnavailable, get_task_dispatcher
from app.services.knowledge_base_service import KnowledgeBaseService
from app.tasks.celery_tasks.document_tasks import _process_file_upload

legacy_calls = []
def legacy_delay(self, *args, **kwargs):
    legacy_calls.append((self.name, args, kwargs))
    raise RuntimeError("legacy reader path must not call Celery directly")
Task.delay = legacy_delay

class Recorder:
    def __init__(self):
        self.calls = []
    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append(SimpleNamespace(name=name, args=args, kwargs=dict(kwargs), task_id=task_id))
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

recorder = Recorder()
app.dependency_overrides[get_task_dispatcher] = lambda: recorder

async def main():
    settings = bootstrap()
    file_root = settings.database_path.parent
    async with app.router.lifespan_context(app):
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

            original = "# Reader Source\n\nOriginal bamboo reader phrase.\n".encode()
            uploaded = await client.post(
                "/api/v1/reader/import/file",
                headers=auth,
                data={"search_space_id": str(space_id), "also_index_to_kb": "true"},
                files={"file": ("reader-source.md", original, "text/markdown")},
            )
            assert uploaded.status_code == 200, uploaded.text
            item_id = uploaded.json()["item_id"]
            assert uploaded.json()["parse_status"] == "ready"
            assert legacy_calls == [], legacy_calls
            assert len(recorder.calls) == 1, recorder.calls
            file_call = recorder.calls[0]
            assert file_call.name == "process_file_upload"
            assert file_call.kwargs["instance_id"] == local_id
            assert file_call.kwargs["request_id"]
            assert file_call.kwargs["expected_generation"] is None
            async with db.async_session_maker() as session:
                job = (await session.execute(
                    text("SELECT request_id, staged_path, status FROM local_import_jobs WHERE request_id=:request"),
                    {"request": file_call.kwargs["request_id"]},
                )).mappings().first()
                assert job is not None
                assert job["status"] == "dispatched"
                assert job["staged_path"].startswith("imports/")
                staged_file = file_root / job["staged_path"]
                assert staged_file.read_bytes() == original
            await _process_file_upload(*file_call.args, **file_call.kwargs)
            async with db.async_session_maker() as session:
                assert (await session.execute(
                    text("SELECT count(*) FROM local_import_jobs WHERE request_id=:request"),
                    {"request": file_call.kwargs["request_id"]},
                )).scalar_one() == 0
                assert not staged_file.exists()
                hits = await KnowledgeBaseService(session).search_documents("bamboo reader phrase", space_id, top_k=20)
                assert hits, "the original uploaded file must become searchable"
                assert "Original bamboo reader phrase." in hits[0]["content"]
                assert int((await session.execute(
                    text("SELECT count(*) FROM reader_chapters WHERE reader_item_id=:item"),
                    {"item": item_id},
                )).scalar_one()) == 1

            from app.routes import reader_routes
            from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter

            parsed = ParsedBook(
                title="Web Indexed Article",
                kind="article",
                format="html",
                chapters=[ParsedChapter(
                    chapter_key="web-1",
                    title="Web Heading",
                    level=1,
                    locator={"line": 1},
                    blocks=[ParsedBlock("paragraph", "Parsed markdown reader phrase for indexing.")],
                )],
            )
            reader_routes._validate_public_http_url = lambda url: url
            async def fake_parse(url):
                return parsed
            reader_routes.parse_web_article = fake_parse
            url_response = await client.post(
                "/api/v1/reader/import/url",
                headers=auth,
                json={
                    "search_space_id": space_id,
                    "url": "https://example.invalid/public-reader",
                    "also_index_to_kb": True,
                },
            )
            assert url_response.status_code == 200, url_response.text
            assert url_response.json()["parse_status"] == "ready"
            assert legacy_calls == [], legacy_calls
            assert len(recorder.calls) == 2, recorder.calls
            markdown_call = recorder.calls[1]
            assert markdown_call.name == "process_file_upload"
            assert markdown_call.kwargs["instance_id"] == local_id
            assert markdown_call.kwargs["request_id"] not in {None, file_call.kwargs["request_id"]}
            async with db.async_session_maker() as session:
                job = (await session.execute(
                    text("SELECT request_id, staged_path, status FROM local_import_jobs WHERE request_id=:request"),
                    {"request": markdown_call.kwargs["request_id"]},
                )).mappings().first()
                assert job is not None and job["status"] == "dispatched"
                assert job["staged_path"].startswith("imports/")
                assert job["staged_path"].endswith(".md")
                staged_markdown = file_root / job["staged_path"]
                body = staged_markdown.read_text(encoding="utf-8")
                assert "# Web Heading" in body and "Parsed markdown reader phrase" in body
                before_items = await session.scalar(text("SELECT count(*) FROM reader_items"))
                before_chapters = await session.scalar(text("SELECT count(*) FROM reader_chapters"))
            await _process_file_upload(*markdown_call.args, **markdown_call.kwargs)
            async with db.async_session_maker() as session:
                assert not staged_markdown.exists()
                assert await session.scalar(text("SELECT count(*) FROM reader_items")) == before_items
                assert await session.scalar(text("SELECT count(*) FROM reader_chapters")) == before_chapters
                hits = await KnowledgeBaseService(session).search_documents("Parsed markdown reader phrase", space_id, top_k=20)
                assert hits, "the parsed Markdown must become searchable"
                assert "Parsed markdown reader phrase" in hits[0]["content"]
    app.dependency_overrides.clear()

asyncio.run(main())
"""
    )


def test_reader_index_retry_does_not_reparse_or_duplicate(probe):
    probe(
        r"""
from pathlib import Path
from types import SimpleNamespace
from celery.app.task import Task
import httpx
from sqlalchemy import select, text
from app import db
from app.app import app
from app.bootstrap import bootstrap
from app.infrastructure.tasks.dispatcher import DispatchUnavailable, get_task_dispatcher
from app.services.knowledge_base_service import KnowledgeBaseService
from app.tasks.celery_tasks.document_tasks import _process_file_upload

def legacy_fail(*args, **kwargs):
    raise AssertionError("legacy task call")
Task.delay = legacy_fail

class RetryRecorder:
    def __init__(self):
        self.attempts = []
        self.fail = True
    async def submit(self, name, args, kwargs, *, task_id):
        call = SimpleNamespace(name=name, args=args, kwargs=dict(kwargs), task_id=task_id)
        self.attempts.append(call)
        if self.fail:
            raise DispatchUnavailable("Task execution service is unavailable")
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

recorder = RetryRecorder()
app.dependency_overrides[get_task_dispatcher] = lambda: recorder

async def main():
    settings = bootstrap()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/auth/register", json={"email": "reader-retry@example.com", "password": "reader-password-123"})
            login = await client.post("/auth/jwt/login", data={"username": "reader-retry@example.com", "password": "reader-password-123"})
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            space = (await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Reader Retry"})).json()["id"]
            content = b"# Retry Reader\n\nReader retry body stays readable.\n"
            first = await client.post(
                "/api/v1/reader/import/file", headers=auth,
                data={"search_space_id": str(space), "also_index_to_kb": "true"},
                files={"file": ("reader-retry.md", content, "text/markdown")},
            )
            assert first.status_code == 200, first.text
            assert first.json()["parse_status"] == "ready"
            item_id = first.json()["item_id"]
            assert len(recorder.attempts) == 1
            failed = recorder.attempts[0]
            assert failed.name == "process_file_upload"
            request_id = failed.kwargs["request_id"]
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                index_state = (item.item_metadata or {}).get("knowledge_index")
                assert index_state and index_state["status"] == "retry", item.item_metadata
                assert index_state["request_id"] == request_id
                assert item.parse_status == "ready"
                chapters_before = await session.scalar(text("SELECT count(*) FROM reader_chapters WHERE reader_item_id=:item"), {"item": item_id})
                assert chapters_before == 1
                job = (await session.execute(text("SELECT status, staged_path FROM local_import_jobs WHERE request_id=:request"), {"request": request_id})).mappings().one()
                assert job["status"] == "pending"
                staged = settings.database_path.parent / job["staged_path"]
                assert staged.is_file()
                assert await session.scalar(text("SELECT count(*) FROM documents")) == 0

            recorder.fail = False
            retried = await client.post(
                "/api/v1/reader/import/file", headers=auth,
                data={"search_space_id": str(space), "also_index_to_kb": "true"},
                files={"file": ("reader-retry.md", content, "text/markdown")},
            )
            assert retried.status_code == 200, retried.text
            assert retried.json()["item_id"] == item_id
            assert len(recorder.attempts) == 2
            success = recorder.attempts[1]
            assert success.kwargs["request_id"] == request_id
            assert success.task_id != failed.task_id
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                index_state = (item.item_metadata or {}).get("knowledge_index")
                assert index_state["status"] == "accepted"
                assert await session.scalar(text("SELECT count(*) FROM reader_chapters WHERE reader_item_id=:item"), {"item": item_id}) == 1
                assert await session.scalar(text("SELECT count(*) FROM reader_items")) == 1
                job = (await session.execute(text("SELECT status FROM local_import_jobs WHERE request_id=:request"), {"request": request_id})).scalar_one()
                assert job == "dispatched"

            await _process_file_upload(*success.args, **success.kwargs)
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                assert item.parse_status == "ready"
                assert await session.scalar(text("SELECT count(*) FROM reader_items")) == 1
                assert await session.scalar(text("SELECT count(*) FROM reader_chapters WHERE reader_item_id=:item"), {"item": item_id}) == 1
                hits = await KnowledgeBaseService(session).search_documents("Reader retry body", space, top_k=20)
                assert hits and "Reader retry body stays readable" in hits[0]["content"]
                assert await session.scalar(text("SELECT count(*) FROM local_import_jobs")) == 0
                assert not staged.exists()
    app.dependency_overrides.clear()

asyncio.run(main())
"""
    )


def test_async_reader_parse_is_staged_fenced_and_cleaned(probe):
    probe(
        r"""
from pathlib import Path
from types import SimpleNamespace
from celery.app.task import Task
import httpx
from sqlalchemy import select, text
from app import db
from app.app import app
from app.bootstrap import bootstrap
from app.config import config
from app.infrastructure.tasks.dispatcher import get_task_dispatcher

def legacy_fail(*args, **kwargs):
    raise AssertionError("legacy task call")
Task.delay = legacy_fail

class Recorder:
    def __init__(self):
        self.calls = []
    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append(SimpleNamespace(name=name, args=args, kwargs=dict(kwargs), task_id=task_id))
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

recorder = Recorder()
app.dependency_overrides[get_task_dispatcher] = lambda: recorder

async def main():
    settings = bootstrap()
    config.READER_ASYNC_PARSE_THRESHOLD_BYTES = 1
    file_root = settings.database_path.parent
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/auth/register", json={"email": "reader-async@example.com", "password": "reader-password-123"})
            login = await client.post("/auth/jwt/login", data={"username": "reader-async@example.com", "password": "reader-password-123"})
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            space = (await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Reader Async"})).json()["id"]
            body = b"# Async Reader Title\n\nAsync reader body unique phrase."
            response = await client.post(
                "/api/v1/reader/import/file", headers=auth,
                data={"search_space_id": str(space)},
                files={"file": ("async-reader.md", body, "text/markdown")},
            )
            assert response.status_code == 200, response.text
            assert response.json()["parse_status"] == "parsing"
            item_id = response.json()["item_id"]
            assert len(recorder.calls) == 1, recorder.calls
            call = recorder.calls[0]
            assert call.name == "parse_reader_item_task"
            assert call.args[0] == item_id
            assert call.args[2] == "markdown"
            assert call.args[1].startswith("reader-imports/")
            assert call.kwargs["instance_id"] == call.kwargs["instance_id"].strip()
            assert call.kwargs["request_id"]
            assert call.task_id
            staged = (file_root / call.args[1]).resolve()
            assert staged.is_relative_to((file_root / "reader-imports").resolve())
            assert staged.read_bytes() == body
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                state = (item.item_metadata or {}).get("_local_parse")
                assert state == {
                    "instance_id": call.kwargs["instance_id"],
                    "request_id": call.kwargs["request_id"],
                    "staged_path": call.args[1],
                    "status": "dispatched",
                }, item.item_metadata
                assert await session.scalar(text("SELECT count(*) FROM reader_chapters")) == 0

            from app.tasks.celery_tasks.reader_tasks import _parse_reader_item_async
            outside = settings.database_path.parent.parent / "outside-reader.md"
            outside.write_bytes(b"# outside\n\nmust not be parsed or deleted")
            try:
                await _parse_reader_item_async(
                    item_id, str(outside), "md",
                    instance_id=call.kwargs["instance_id"],
                    request_id=call.kwargs["request_id"],
                )
            except (RuntimeError, ValueError):
                pass
            else:
                raise AssertionError("out-of-root parse input was accepted")
            assert outside.is_file()
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                assert item.parse_status == "parsing"
                assert await session.scalar(text("SELECT count(*) FROM reader_chapters")) == 0

            parsed = await _parse_reader_item_async(
                item_id, call.args[1], "md",
                instance_id=call.kwargs["instance_id"],
                request_id=call.kwargs["request_id"],
            )
            assert parsed is True
            async with db.async_session_maker() as session:
                item = await session.get(db.ReaderItem, item_id)
                assert item.parse_status == "ready"
                assert item.total_chapters == 1 and item.total_blocks == 1
                assert "_local_parse" not in (item.item_metadata or {})
                block = await session.scalar(select(db.ReaderBlock))
                assert "Async reader body unique phrase." in block.source_text
            assert not staged.exists()
            assert outside.is_file()
    app.dependency_overrides.clear()

asyncio.run(main())
"""
    )


def test_server_editor_reindex_uses_dispatcher(probe):
    probe(
        r"""
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID
from celery.app.task import Task
import httpx
from app import db
from app.app import app
from app.config import config
from app.infrastructure.tasks.dispatcher import get_task_dispatcher

def legacy_fail(*args, **kwargs):
    raise AssertionError("legacy task call")
Task.delay = legacy_fail
Task.apply_async = legacy_fail

class Recorder:
    def __init__(self):
        self.calls = []
    async def submit(self, name, args, kwargs, *, task_id):
        self.calls.append(SimpleNamespace(name=name, args=args, kwargs=dict(kwargs), task_id=task_id))
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

recorder = Recorder()
app.dependency_overrides[get_task_dispatcher] = lambda: recorder

def blocks(text):
    return [{"type": "paragraph", "content": [{"type": "text", "text": text, "styles": {}}], "children": []}]

async def main():
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/auth/register", json={"email": "server-editor@example.com", "password": "reader-password-123"})
            login = await client.post("/auth/jwt/login", data={"username": "server-editor@example.com", "password": "reader-password-123"})
            auth = {"Authorization": "Bearer " + login.json()["access_token"]}
            space = (await client.post("/api/v1/searchspaces", headers=auth, json={"name": "Server Editor"})).json()["id"]
            user_id = (await client.get("/users/me", headers=auth)).json()["id"]
            note = await client.post(f"/api/v1/search-spaces/{space}/notes", headers=auth, json={"title": "Server Note", "blocknote_document": blocks("old")})
            assert note.status_code == 200, note.text
            note_id = note.json()["id"]
            with patch.object(config, "APP_PROFILE", "server"):
                saved = await client.post(
                    f"/api/v1/search-spaces/{space}/documents/{note_id}/save",
                    headers=auth,
                    json={"blocknote_document": blocks("server background content")},
                )
            assert saved.status_code == 200, saved.text
            assert saved.json()["status"] == "saved"
            assert len(recorder.calls) == 1, recorder.calls
            call = recorder.calls[0]
            assert call.name == "reindex_document"
            assert call.args == (note_id, user_id)
            assert call.kwargs == {}
            assert UUID(call.task_id).version == 4
            async with db.async_session_maker() as session:
                document = await session.get(db.Document, note_id)
                assert document.content_needs_reindexing is True
                assert document.blocknote_document
    app.dependency_overrides.clear()

asyncio.run(main())
"""
    )
