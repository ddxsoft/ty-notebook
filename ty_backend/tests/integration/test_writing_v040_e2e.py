"""v0.4.0 M1-M4 end-to-end acceptance loop on in-memory SQLite.

Covers the author journey (book → chapters → truth library → sources →
consistency → bible sync → export/download → reader publish/inherit) plus the
three-level feature-switch degradation matrix.
"""

from __future__ import annotations

import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import ebooklib
import pytest
from ebooklib import epub
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.config import config
from app.db import (
    BlockTranslation,
    Book,
    BookChapter,
    BookEntity,
    BookJob,
    BookProposal,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    get_async_session,
)
from app.infrastructure.tasks.dispatcher import get_task_dispatcher
from app.tasks.celery_tasks.writing_tasks import _execute_book_job
from app.users import current_active_user
from tests.writing_m3_support import USER_ID
from tests.writing_m4_support import build_m4_session_maker

CHAPTER_ONE = """## 研究背景

使用Python处理100万条数据时，需要先建立模型。总而言之，这是一段需要改写的套话。

$$
\\sigma = E\\varepsilon
$$

```python
print("中文")
```

引用本地文档[citation:12]与知识库[citation:zk-1]。
"""

CHAPTER_TWO = """## 方法

方法章节引用[citation:zk-1]，并包含一个悬空引用[citation:999]。

- 第一步
- 第二步
"""

REVISED_CHAPTER_TWO = """## 方法

方法章节已经修订，新增了一段论据，并保留[citation:zk-1]。
"""


@pytest.fixture
async def session_maker(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WRITING_EXPORT_DIR", str(tmp_path / "exports"))
    maker, dispose = await build_m4_session_maker()
    yield maker
    await dispose()


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setattr(config, "WRITING_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_AI_ENABLED", True)
    monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
    monkeypatch.setattr(config, "READER_ENABLED", True)


@pytest.fixture(autouse=True)
def check_permission_mock():
    check = AsyncMock()
    with (
        patch("app.routes.writing_routes.check_permission", new=check),
        patch("app.routes.writing_jobs_routes.check_permission", new=check),
        patch("app.routes.writing_ai_routes.check_permission", new=check),
    ):
        yield check


class RecordingDispatcher:
    async def submit(self, name, args, kwargs, *, task_id):
        return task_id

    async def revoke(self, task_id, *, terminate=False):
        return None

    async def state(self, task_id):
        raise AssertionError("not used")


def _app(session) -> FastAPI:
    from app.routes.writing_ai_routes import writing_ai_router
    from app.routes.writing_jobs_routes import writing_jobs_router
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")
    app.include_router(writing_jobs_router, prefix="/api/v1")
    app.include_router(writing_ai_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    return app


async def _request(app: FastAPI, method: str, url: str, **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.request(method, url, **kwargs)


async def _create_book(app: FastAPI, title: str = "v0.4.0 端到端书稿") -> dict:
    response = await _request(
        app,
        "POST",
        "/api/v1/books",
        json={
            "search_space_id": 5,
            "title": title,
            "author": "太一",
            "book_type": "nonfiction",
            "initialize_from_template": False,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_chapter(app: FastAPI, book_id: int, title: str, content: str) -> dict:
    created = await _request(
        app,
        "POST",
        f"/api/v1/books/{book_id}/chapters",
        json={"title": title, "node_kind": "chapter", "status": "final"},
    )
    assert created.status_code == 201, created.text
    chapter = created.json()
    updated = await _request(
        app,
        "PUT",
        f"/api/v1/books/{book_id}/chapters/{chapter['id']}",
        json={"content_md": content, "status": "final", "create_snapshot": False},
    )
    assert updated.status_code == 200, updated.text
    return updated.json()


async def _start_job(app: FastAPI, book_id: int, payload: dict) -> dict:
    previous = app.dependency_overrides.get(get_task_dispatcher)
    app.dependency_overrides[get_task_dispatcher] = lambda: RecordingDispatcher()
    try:
        response = await _request(
            app, "POST", f"/api/v1/books/{book_id}/jobs", json=payload
        )
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_task_dispatcher, None)
        else:
            app.dependency_overrides[get_task_dispatcher] = previous
    assert response.status_code == 201, response.text
    return response.json()


def _fake_llm_factory():
    class FakeModel:
        async def ainvoke(self, prompt: str):
            return json.dumps(
                {
                    "summary": "背景：数据规模扩大；问题：模型假设；方法：有限元；"
                    "结论：需要实证。",
                    "entities": [
                        {
                            "entity_type": "concept",
                            "name": "有限元方法",
                            "aliases": ["FEM"],
                            "summary": "数值求解偏微分方程的方法",
                            "attributes": {"definition": "把连续体离散为单元"},
                            "chapter_id": 1,
                        }
                    ],
                },
                ensure_ascii=False,
            )

    async def factory(*args, **kwargs):
        return FakeModel()

    return factory


# ---------------------------------------------------------------------------
# Main author journey
# ---------------------------------------------------------------------------


async def test_writing_v040_full_loop(session_maker, tmp_path, check_permission_mock):
    async with session_maker() as session:
        app = _app(session)

        # 1. Book + two chapters with LaTeX, code, forbidden phrase, citations.
        book = await _create_book(app)
        book_id = book["id"]
        chapter_one = await _create_chapter(app, book_id, "导论", CHAPTER_ONE)
        chapter_two = await _create_chapter(app, book_id, "方法", CHAPTER_TWO)

        # 2. Truth library: a book glossary overriding a space term, plus sources.
        entity = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/entities",
            json={
                "entity_type": "glossary",
                "name": "Elasticity",
                "aliases": ["弹性力学"],
                "summary": "材料在外力作用下变形的能力。",
                "attributes": {
                    "target_term": "弹性模量",
                    "forbidden_translations": ["弹性系数"],
                },
            },
        )
        assert entity.status_code == 201, entity.text
        concept = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/entities",
            json={
                "entity_type": "concept",
                "name": "有限元方法",
                "summary": "数值求解偏微分方程的方法",
                "attributes": {"definition": "把连续体离散为单元"},
            },
        )
        assert concept.status_code == 201, concept.text

        space_term = ReaderGlossaryTerm(
            search_space_id=5,
            reader_item_id=None,
            source_term="Finite Element",
            target_term="有限元",
            notes="空间术语",
        )
        session.add(space_term)
        await session.commit()

        for source in (
            {
                "source_type": "local_document",
                "source_ref_id": "12",
                "citation_key": "12",
                "title": "本地文档甲",
                "excerpt": "本地文档摘要",
                "locator": {"page_start": 12},
            },
            {
                "source_type": "zenkb_chunk",
                "source_ref_id": "c1",
                "citation_key": "zk-1",
                "title": "弹性力学导论",
                "excerpt": "弹性模量是描述材料刚度的核心参数。",
                "locator": {"page_start": 30, "line_start": 4},
            },
        ):
            created_source = await _request(
                app,
                "POST",
                f"/api/v1/books/{book_id}/sources",
                json=source,
            )
            assert created_source.status_code == 201, created_source.text

        glossary = await _request(app, "GET", f"/api/v1/books/{book_id}/glossary")
        assert glossary.status_code == 200, glossary.text
        scopes = {term["scope"] for term in glossary.json()}
        assert scopes == {"book", "space"}

        # 3. Consistency check catches the forbidden phrase and dangling handle.
        with patch(
            "app.services.writing.consistency_service.get_writing_llm",
            new=AsyncMock(return_value=None),
        ):
            consistency_job = await _start_job(
                app,
                book_id,
                {
                    "job_type": "consistency_check",
                    "params": {
                        "scope": "book",
                        "chapter_ids": [chapter_one["id"], chapter_two["id"]],
                    },
                },
            )
            assert await _execute_book_job(
                consistency_job["id"], session_maker=session_maker
            )
        reports = await _request(
            app, "GET", f"/api/v1/books/{book_id}/consistency-reports"
        )
        assert reports.status_code == 200, reports.text
        report = reports.json()[0]
        categories = {issue["category"] for issue in report["issues"]}
        assert "forbidden_phrase" in categories
        assert "citation" in categories
        citation_issue = next(
            issue
            for issue in report["issues"]
            if issue["category"] == "citation" and issue["conflict_with"] == "999"
        )
        resolved = await _request(
            app,
            "PATCH",
            f"/api/v1/books/{book_id}/consistency-reports/{report['id']}"
            f"/issues/{citation_issue['id']}",
            json={"resolved": True},
        )
        assert resolved.status_code == 200, resolved.text

        # 4. Bible sync proposes a summary + entity; approval lands in the library.
        with patch(
            "app.services.writing.bible_sync_service.get_writing_llm",
            new=_fake_llm_factory(),
        ):
            bible_job = await _start_job(
                app, book_id, {"job_type": "bible_sync", "params": {}}
            )
            assert await _execute_book_job(bible_job["id"], session_maker=session_maker)

        proposals = await _request(
            app, "GET", f"/api/v1/books/{book_id}/proposals?status=pending"
        )
        assert proposals.status_code == 200, proposals.text
        pending = proposals.json()["items"]
        assert pending, "bible sync should create at least one proposal"
        for proposal in pending:
            applied = await _request(
                app,
                "POST",
                f"/api/v1/books/{book_id}/proposals/{proposal['id']}/apply",
                json={},
            )
            assert applied.status_code == 200, applied.text

        # 5. Export Markdown/ZIP and EPUB, then download with authentication.
        export_jobs = {}
        for export_format in ("markdown_zip", "epub"):
            job = await _start_job(
                app,
                book_id,
                {
                    "job_type": "export_book",
                    "params": {
                        "format": export_format,
                        "citation_mode": "endnotes",
                        "include_statuses": ["final", "reviewing"],
                    },
                },
            )
            assert await _execute_book_job(job["id"], session_maker=session_maker)
            export_jobs[export_format] = job["id"]

        downloads = {}
        for export_format, job_id in export_jobs.items():
            job_row = await session.get(BookJob, job_id)
            assert job_row.status == "completed"
            assert job_row.artifact_path
            assert job_row.result_payload["filename"].endswith(
                ".zip" if export_format == "markdown_zip" else ".epub"
            )
            downloaded = await _request(
                app, "GET", f"/api/v1/books/{book_id}/exports/{job_id}/download"
            )
            assert downloaded.status_code == 200, downloaded.text
            downloads[export_format] = downloaded.content

        with zipfile.ZipFile(io.BytesIO(downloads["markdown_zip"])) as archive:
            names = set(archive.namelist())
            quarto = archive.read("_quarto.yml").decode("utf-8")
            references = archive.read("references.bib").decode("utf-8")
            bibliography = archive.read("bibliography.md").decode("utf-8")
            body = "".join(
                archive.read(name).decode("utf-8")
                for name in names
                if name.endswith(".md") and name[0].isdigit()
            )
        assert {"_quarto.yml", "references.bib", "book.json"} <= names
        assert any("bible/" in name for name in names)
        assert "chapters:" in quarto
        assert "@article{" in references and "@misc{" in references
        assert "\\sigma = E\\varepsilon" in body
        assert "参考文献" in bibliography
        assert "本地文档甲" in bibliography

        epub_path = tmp_path / "downloaded.epub"
        epub_path.write_bytes(downloads["epub"])
        parsed_epub = epub.read_epub(str(epub_path))
        assert parsed_epub.get_metadata("DC", "title")[0][0] == book["title"]
        epub_html = "".join(
            item.get_content().decode("utf-8")
            for item in parsed_epub.get_items_of_type(ebooklib.ITEM_DOCUMENT)
        )
        assert "参考文献" in epub_html
        assert "sigma" in epub_html
        assert "#ref-1" in epub_html

        # Path traversal and cross-space access are both refused.
        tampered = await session.get(BookJob, export_jobs["epub"])
        tampered.artifact_path = "../../secret"
        await session.commit()
        blocked = await _request(
            app,
            "GET",
            f"/api/v1/books/{book_id}/exports/{export_jobs['epub']}/download",
        )
        assert blocked.status_code in (403, 404)

        check_permission_mock.side_effect = HTTPException(
            status_code=403, detail="cross-space"
        )
        cross_space = await _request(
            app,
            "GET",
            f"/api/v1/books/{book_id}/exports/{export_jobs['markdown_zip']}/download",
        )
        assert cross_space.status_code == 403, cross_space.text
        check_permission_mock.side_effect = None

        # 6. Publish to reader, translate one block, edit chapter 2, re-publish.
        first_publish = await _request(
            app, "POST", f"/api/v1/books/{book_id}/publish-to-reader", json={}
        )
        assert first_publish.status_code == 200, first_publish.text
        first_body = first_publish.json()
        assert first_body["created"] is True
        reader_item_id = first_body["reader_item_id"]

        item = await session.get(ReaderItem, reader_item_id)
        assert item is not None
        assert item.source_id == str(book_id)
        first_chapter = (
            (
                await session.execute(
                    select(ReaderChapter)
                    .where(
                        ReaderChapter.reader_item_id == reader_item_id,
                        ReaderChapter.title.contains("导论"),
                    )
                    .order_by(ReaderChapter.order_index)
                )
            )
            .scalars()
            .first()
        )
        assert first_chapter is not None
        block = (
            (
                await session.execute(
                    select(ReaderBlock)
                    .where(ReaderBlock.chapter_id == first_chapter.id)
                    .order_by(ReaderBlock.order_index)
                )
            )
            .scalars()
            .first()
        )
        assert block is not None
        session.add(
            BlockTranslation(
                block_id=block.id,
                reader_item_id=reader_item_id,
                chapter_id=first_chapter.id,
                content_hash=block.content_hash,
                target_lang="en",
                style="standard",
                translated_text="Hand-polished English paragraph",
                provider="manual",
                model_name="human",
                is_user_edited=True,
            )
        )
        await session.commit()

        edited = await _request(
            app,
            "PUT",
            f"/api/v1/books/{book_id}/chapters/{chapter_two['id']}",
            json={"content_md": REVISED_CHAPTER_TWO, "create_snapshot": False},
        )
        assert edited.status_code == 200, edited.text

        second_publish = await _request(
            app, "POST", f"/api/v1/books/{book_id}/publish-to-reader", json={}
        )
        assert second_publish.status_code == 200, second_publish.text
        second_body = second_publish.json()
        assert second_body["created"] is False
        assert second_body["reader_item_id"] == reader_item_id
        assert second_body["inherited_translations"] >= 1
        translations = (
            (
                await session.execute(
                    select(BlockTranslation).where(
                        BlockTranslation.reader_item_id == reader_item_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any(
            row.translated_text == "Hand-polished English paragraph"
            and row.is_user_edited
            for row in translations
        )
        texts = (
            (
                await session.execute(
                    select(ReaderBlock.source_text).where(
                        ReaderBlock.reader_item_id == reader_item_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any("已经修订" in text for text in texts)

        stored_book = await session.get(Book, book_id)
        assert stored_book.linked_reader_item_id == reader_item_id

        # 7a. Export switch off: export/download 503; writing + AI still work.
        config.WRITING_EXPORT_ENABLED = False
        disabled_export = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/jobs",
            json={"job_type": "export_book", "params": {"format": "epub"}},
        )
        assert disabled_export.status_code == 503, disabled_export.text
        disabled_download = await _request(
            app,
            "GET",
            f"/api/v1/books/{book_id}/exports/{export_jobs['markdown_zip']}/download",
        )
        assert disabled_download.status_code == 503, disabled_download.text
        book_readable = await _request(app, "GET", f"/api/v1/books/{book_id}")
        assert book_readable.status_code == 200
        chapters_readable = await _request(
            app, "GET", f"/api/v1/books/{book_id}/chapters"
        )
        assert chapters_readable.status_code == 200
        config.WRITING_EXPORT_ENABLED = True

        # 7b. AI switch off: AI endpoints 503, manual writing still works.
        config.WRITING_AI_ENABLED = False
        ai_job = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/jobs",
            json={"job_type": "draft_chapter", "chapter_id": chapter_one["id"]},
        )
        assert ai_job.status_code == 503, ai_job.text
        inline = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/chapters/{chapter_one['id']}/ai/inline-edit",
            json={"selected_text": "总而言之", "action": "de_ai"},
        )
        assert inline.status_code == 503, inline.text
        manual = await _request(
            app,
            "PUT",
            f"/api/v1/books/{book_id}/chapters/{chapter_one['id']}",
            json={"outline_brief": "手工细纲", "create_snapshot": False},
        )
        assert manual.status_code == 200, manual.text
        snapshot = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/chapters/{chapter_one['id']}/snapshots",
            json={"label": "验收快照"},
        )
        assert snapshot.status_code == 201, snapshot.text
        entity_ok = await _request(
            app,
            "POST",
            f"/api/v1/books/{book_id}/entities",
            json={"entity_type": "argument", "name": "主线论点"},
        )
        assert entity_ok.status_code == 201, entity_ok.text
        config.WRITING_AI_ENABLED = True

        # 7c. Writing switch off: every /books/* is 503 except /books/status.
        config.WRITING_ENABLED = False
        status = await _request(app, "GET", "/api/v1/books/status")
        assert status.status_code == 200
        assert status.json()["enabled"] is False
        assert status.json()["export_formats"] == []
        for method, url in (
            ("GET", f"/api/v1/books/{book_id}"),
            ("GET", f"/api/v1/books/{book_id}/chapters"),
            ("GET", f"/api/v1/books/{book_id}/jobs"),
            ("POST", f"/api/v1/books/{book_id}/publish-to-reader"),
        ):
            response = await _request(
                app, method, url, json={} if method == "POST" else None
            )
            assert response.status_code == 503, f"{method} {url}: {response.text}"
        config.WRITING_ENABLED = True

        total_books = (
            await session.execute(select(func.count()).select_from(Book))
        ).scalar()
        total_chapters = (
            await session.execute(select(func.count()).select_from(BookChapter))
        ).scalar()
        assert total_books == 1
        assert total_chapters == 2
        assert (
            await session.execute(select(func.count()).select_from(BookProposal))
        ).scalar() >= 1
        assert (
            await session.execute(select(func.count()).select_from(BookEntity))
        ).scalar() >= 2
