"""Regression tests for local Word (.docx) and fallback document ingestion."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as DocxDocument


def _create_sample_docx(path: Path) -> None:
    doc = DocxDocument()
    doc.add_heading("项目研究报告", level=1)
    doc.add_paragraph("这是正文第一段，包含核心关键词青鸾玉简。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "数值"
    table.cell(1, 0).text = "吞吐量"
    table.cell(1, 1).text = "9980"
    doc.save(str(path))


def _create_empty_docx(path: Path) -> None:
    doc = DocxDocument()
    doc.save(str(path))


def test_local_docx_parser_extracts_headings_paragraphs_and_tables(
    tmp_path: Path,
) -> None:
    from app.services.local_file_parser import parse_local_document_to_markdown

    docx_path = tmp_path / "report.docx"
    _create_sample_docx(docx_path)

    markdown = parse_local_document_to_markdown(docx_path, "report.docx")

    assert "# 项目研究报告" in markdown
    assert "青鸾玉简" in markdown
    assert "| 指标 | 数值 |" in markdown
    assert "| 吞吐量 | 9980 |" in markdown


def test_local_parser_supports_html_and_epub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.local_file_parser import parse_local_document_to_markdown
    from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter

    html_path = tmp_path / "page.html"
    html_path.write_text("<h1>网页标题</h1><p>正文内容</p>", encoding="utf-8")
    html_md = parse_local_document_to_markdown(html_path, "page.html")
    assert "# 网页标题" in html_md
    assert "正文内容" in html_md

    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(b"stub")
    monkeypatch.setattr(
        "app.services.reader.epub_parser.parse_epub",
        lambda _path: ParsedBook(
            title="电子书标题",
            kind="book",
            format="epub",
            chapters=[
                ParsedChapter(
                    chapter_key="ch-1",
                    title="第一章",
                    level=1,
                    blocks=[
                        ParsedBlock(block_type="paragraph", source_text="电子书正文")
                    ],
                )
            ],
        ),
    )
    epub_md = parse_local_document_to_markdown(epub_path, "book.epub")
    assert "# 电子书标题" in epub_md
    assert "## 第一章" in epub_md
    assert "电子书正文" in epub_md


def test_local_parser_rejects_legacy_doc_and_empty_docx(tmp_path: Path) -> None:
    from app.services.local_file_parser import parse_local_document_to_markdown

    legacy_doc = tmp_path / "legacy.doc"
    legacy_doc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1fake-doc")
    with pytest.raises(ValueError, match=r"\.docx"):
        parse_local_document_to_markdown(legacy_doc, "legacy.doc")

    empty_docx = tmp_path / "empty.docx"
    _create_empty_docx(empty_docx)
    with pytest.raises(ValueError, match="未提取到有效文本"):
        parse_local_document_to_markdown(empty_docx, "empty.docx")

    unknown = tmp_path / "archive.xyz"
    unknown.write_bytes(b"binary")
    with pytest.raises(ValueError, match="暂不支持"):
        parse_local_document_to_markdown(unknown, "archive.xyz")


def test_local_upload_docx_without_etl_service_persists_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows desktop default (ETL_SERVICE unset) must parse .docx and save to library."""
    from app.config import config

    monkeypatch.setattr(config, "ETL_SERVICE", None)

    from app.services.local_file_parser import parse_local_document_to_markdown

    docx_path = tmp_path / "desktop_upload.docx"
    _create_sample_docx(docx_path)
    assert "青鸾玉简" in parse_local_document_to_markdown(
        docx_path, "desktop_upload.docx"
    )


def test_process_file_in_background_local_docx_and_unsupported_error(
    tmp_path: Path,
) -> None:
    """End-to-end local runner check via isolated subprocess probe."""
    import os
    import subprocess
    import sys

    backend_dir = Path(__file__).resolve().parents[2]
    db_path = tmp_path / "local.db"
    file_root = tmp_path / "files"
    file_root.mkdir(parents=True, exist_ok=True)
    docx_src = tmp_path / "测试文档.docx"
    _create_sample_docx(docx_src)

    script = f"""
import asyncio
from pathlib import Path
from sqlalchemy import select, text

from app import db
from app.bootstrap import bootstrap
from app.config import config
from app.infrastructure.database.local import init_local
from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
from app.infrastructure.tasks.local_runner import run_once
from app.services.file_import_dispatch import queue_file_import
from app.services.knowledge_base_service import KnowledgeBaseService

assert config.is_local
assert not config.ETL_SERVICE

async def main():
    await init_local(bootstrap())
    async with db.async_session_maker() as session:
        user = db.User(
            email="desktop@example.invalid",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="桌面资料库", user_id=user.id)
        session.add(space)
        await session.flush()
        role = db.SearchSpaceRole(
            name="Owner",
            search_space_id=space.id,
            permissions=[p.value for p in db.Permission],
        )
        session.add(role)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                user_id=user.id,
                search_space_id=space.id,
                role_id=role.id,
                is_owner=True,
            )
        )
        await session.commit()
        uid, sid = str(user.id), space.id

    dispatcher = LocalTaskDispatcher()
    # 1) Upload .docx with ETL_SERVICE unset -> must complete AND appear in documents
    async with db.async_session_maker() as session:
        queued = await queue_file_import(
            session,
            dispatcher,
            filename="测试文档.docx",
            content=Path({str(docx_src)!r}).read_bytes(),
            search_space_id=sid,
            user_id=uid,
        )
        assert queued["status"] == "accepted", queued
        docx_task_id = queued["task_id"]

    assert await run_once() is True

    async with db.async_session_maker() as session:
        exec_state = await session.scalar(
            text("SELECT state FROM local_executions WHERE task_id=:id"),
            {{"id": docx_task_id}},
        )
        assert exec_state == "completed", f"expected completed, got {{exec_state}}"
        docs = (
            await session.scalars(
                select(db.Document).where(db.Document.search_space_id == sid)
            )
        ).all()
        assert len(docs) == 1, f"expected 1 document in library, got {{len(docs)}}"
        assert docs[0].title == "测试文档.docx"
        assert docs[0].document_metadata.get("ETL_SERVICE") == "LOCAL"
        hits = await KnowledgeBaseService(session).search_documents("青鸾玉简", sid)
        assert hits and hits[0]["document_id"] == docs[0].id

    # 2) Upload legacy .doc with ETL_SERVICE unset -> must FAIL instead of silent completed
    async with db.async_session_maker() as session:
        queued_doc = await queue_file_import(
            session,
            dispatcher,
            filename="旧版文档.doc",
            content=b"\\xd0\\xcf\\x11\\xe0\\xa1\\xb1\\x1a\\xe1legacy-doc",
            search_space_id=sid,
            user_id=uid,
        )
        assert queued_doc["status"] == "accepted", queued_doc
        legacy_task_id = queued_doc["task_id"]

    assert await run_once() is True

    async with db.async_session_maker() as session:
        legacy_state = await session.scalar(
            text("SELECT state FROM local_executions WHERE task_id=:id"),
            {{"id": legacy_task_id}},
        )
        assert legacy_state == "failed", f"legacy .doc must fail, got {{legacy_state}}"

asyncio.run(main())
"""
    env = os.environ.copy()
    env["ETL_SERVICE"] = ""
    env["APP_PROFILE"] = "local"
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env["TASK_FILE_ROOT"] = str(file_root)
    env["SECRET_KEY"] = "test-secret-key-for-local-word-upload"
    env["TY_DESKTOP_MODE"] = "1"
    env["PYTHONUTF8"] = "1"

    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
