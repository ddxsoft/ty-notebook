"""Unit tests for the PDF/DOCX exporters and the unified export service (M4-2b)."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document
from sqlalchemy import select

from app.config import config
from app.db import Book, BookChapterSnapshot
from app.services.writing.exporter.docx_exporter import (
    ExportFormatUnavailableError,
    export_docx,
    is_docx_available,
)
from app.services.writing.exporter.export_service import (
    export_root,
    list_available_export_formats,
    resolve_safe_export_path,
    run_book_export,
)
from app.services.writing.exporter.models import ExportOptions
from app.services.writing.exporter.pdf_exporter import build_print_html, export_pdf
from app.services.writing.exporter.preprocessor import compile_book
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_source,
)

MATH_BODY = """## 公式与表格

行内公式 $x_1$ 与块级公式：

$$
\\sigma = E\\varepsilon
$$

| 指标 | 数值 |
| --- | --- |
| 弹性模量 | 210 GPa |

引用[citation:12]。
"""


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


async def _seed_compiled(session_maker, *, body: str = MATH_BODY, title: str = "导论"):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="ch-01",
                    order_index=0,
                    title=title,
                    status="final",
                    content_md=body,
                ),
                make_chapter(
                    2,
                    chapter_key="ch-02",
                    parent_id=1,
                    level=2,
                    order_index=1,
                    title="方法",
                    status="final",
                    content_md="方法正文。",
                ),
                make_chapter(
                    3,
                    chapter_key="sec-01",
                    node_kind="section",
                    parent_id=2,
                    level=3,
                    order_index=2,
                    title="背景",
                    status="final",
                    content_md="背景正文。",
                ),
                make_source(
                    1,
                    chapter_id=None,
                    source_type="local_document",
                    source_ref_id="12",
                    citation_key="12",
                    title="本地文档甲",
                    locator={"page_start": 12},
                ),
            ]
        )
        await session.commit()
        book = await session.get(Book, 1)
        return await compile_book(session, book, ExportOptions())


# ---------------------------------------------------------------------------
# 1. Print HTML builder
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("page_size", "expected"),
    [("A4", "size: A4"), ("B5", "size: B5"), ("6x9in", "size: 6in 9in")],
)
async def test_pdf_html_builder_embeds_print_css_page_size_and_escapes_script(
    session_maker, page_size, expected
):
    compiled = await _seed_compiled(
        session_maker,
        title="<script>alert(1)</script>导论",
        body=MATH_BODY + "\n\n<script>alert(2)</script>\n",
    )

    html = build_print_html(
        compiled,
        ExportOptions(pdf_page_size=page_size),
        katex_css_inline=".katex { font-family: KaTeX_Main; }",
    )

    assert "@page" in html
    assert expected in html
    assert "counter(page)" in html
    assert "counter(pages)" in html
    assert 'class="cover"' in html
    assert 'class="toc"' in html
    assert "break-before: page" in html
    assert 'class="math-block"' in html
    assert 'class="math"' in html
    assert 'class="bibliography"' in html
    assert ".katex" in html
    assert "<script" not in html
    assert "&lt;script&gt;" in html
    assert 'href="#ref-1"' in html
    assert "bibliography.xhtml" not in html


async def test_pdf_html_builder_inlines_katex_js_render_script(session_maker):
    compiled = await _seed_compiled(
        session_maker,
        body="公式 $x_1$ 与数组 arr[0]。\n\n$$\n\\sigma = E\\varepsilon\n$$\n\n引用[citation:12]。",
    )
    html = build_print_html(
        compiled,
        ExportOptions(pdf_page_size="A4"),
        katex_css_inline=".katex { font-family: KaTeX_Main; }",
        katex_js_inline="window.katex = { render: function() {} };",
    )
    assert "window.katex" in html
    assert "katex.render(" in html
    assert 'href="#ref-1"' in html
    assert "arr[0]" in html
    assert "#ref-0" not in html


# ---------------------------------------------------------------------------
# 2. Offline, SSRF-guarded Playwright rendering
# ---------------------------------------------------------------------------


def _fake_playwright():
    page = SimpleNamespace(
        route=AsyncMock(),
        set_content=AsyncMock(),
        pdf=AsyncMock(),
        close=AsyncMock(),
    )
    context = SimpleNamespace(
        new_page=AsyncMock(return_value=page),
        close=AsyncMock(),
    )
    browser = SimpleNamespace(
        new_context=AsyncMock(return_value=context),
        close=AsyncMock(),
    )
    playwright = SimpleNamespace(
        chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)),
        stop=AsyncMock(),
    )
    starter = SimpleNamespace(start=AsyncMock(return_value=playwright))
    return starter, page, context, browser, playwright


async def test_pdf_exporter_blocks_external_network_requests_and_closes_browser_in_finally(
    session_maker, tmp_path
):
    compiled = await _seed_compiled(session_maker)
    starter, page, context, browser, playwright = _fake_playwright()

    with patch(
        "app.services.writing.exporter.pdf_exporter.async_playwright",
        return_value=starter,
    ):
        await export_pdf(compiled, tmp_path / "book.pdf", ExportOptions())

    page.route.assert_awaited_once()
    pattern, handler = page.route.await_args.args
    assert pattern == "**/*"

    external = SimpleNamespace(
        request=SimpleNamespace(url="https://evil.example/pixel.png"),
        abort=AsyncMock(),
        continue_=AsyncMock(),
    )
    await handler(external)
    external.abort.assert_awaited_once()
    external.continue_.assert_not_awaited()

    inline = SimpleNamespace(
        request=SimpleNamespace(url="data:image/png;base64,AAAA"),
        abort=AsyncMock(),
        continue_=AsyncMock(),
    )
    await handler(inline)
    inline.continue_.assert_awaited_once()
    inline.abort.assert_not_awaited()

    page.set_content.assert_awaited_once()
    page.pdf.assert_awaited_once()
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()

    # Failure path: the browser must still be released in finally.
    starter, page, context, browser, playwright = _fake_playwright()
    page.pdf.side_effect = RuntimeError("chromium crashed")
    with (
        patch(
            "app.services.writing.exporter.pdf_exporter.async_playwright",
            return_value=starter,
        ),
        pytest.raises(RuntimeError, match="chromium crashed"),
    ):
        await export_pdf(compiled, tmp_path / "broken.pdf", ExportOptions())
    context.close.assert_awaited_once()
    browser.close.assert_awaited_once()
    playwright.stop.assert_awaited_once()


# ---------------------------------------------------------------------------
# 3. DOCX rendering and graceful degradation
# ---------------------------------------------------------------------------


async def test_docx_exporter_renders_headings_tables_and_degrades_when_missing(
    session_maker, tmp_path, monkeypatch
):
    compiled = await _seed_compiled(session_maker)
    output = tmp_path / "book.docx"

    export_docx(compiled, output)
    document = Document(str(output))
    styles = {paragraph.style.name for paragraph in document.paragraphs}
    assert {"Heading 1", "Heading 2", "Heading 3"} <= styles
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert compiled.title in text
    assert "导论" in text
    assert "sigma" in text or "\u03c3" in text
    assert document.tables, "the GFM table must survive the DOCX export"

    monkeypatch.setitem(sys.modules, "docx", None)
    assert is_docx_available() is False
    monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
    assert "docx" not in list_available_export_formats()
    with pytest.raises(ExportFormatUnavailableError, match="python-docx"):
        export_docx(compiled, tmp_path / "missing.docx")


# ---------------------------------------------------------------------------
# 4. Safe artifact path resolution
# ---------------------------------------------------------------------------


def test_resolve_safe_export_path_blocks_traversal_and_cross_book_access(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(config, "WRITING_EXPORT_DIR", str(tmp_path))
    book_dir = tmp_path / str(SPACE_ID) / "1"
    book_dir.mkdir(parents=True)
    artifact = book_dir / "book.zip"
    artifact.write_bytes(b"zip")

    assert export_root() == tmp_path.resolve()
    resolved = resolve_safe_export_path(
        f"{SPACE_ID}/1/book.zip", space_id=SPACE_ID, book_id=1
    )
    assert resolved == artifact.resolve()

    with pytest.raises(PermissionError):
        resolve_safe_export_path("../../etc/passwd", space_id=SPACE_ID, book_id=1)
    with pytest.raises(PermissionError):
        resolve_safe_export_path(str(artifact.resolve()), space_id=SPACE_ID, book_id=1)
    with pytest.raises(PermissionError):
        resolve_safe_export_path(f"{SPACE_ID}/2/book.zip", space_id=SPACE_ID, book_id=1)


# ---------------------------------------------------------------------------
# 5. Unified export dispatch and optional export snapshots
# ---------------------------------------------------------------------------


async def test_export_service_dispatches_all_formats_and_creates_optional_export_snapshot(
    session_maker, tmp_path, monkeypatch
):
    monkeypatch.setattr(config, "WRITING_EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1, chapter_key="ch-01", order_index=0, status="final", title="导论"
                ),
                make_chapter(
                    2,
                    chapter_key="ch-02",
                    order_index=1,
                    status="final",
                    title="方法",
                    content_md="方法正文。",
                ),
            ]
        )
        await session.commit()
        book = await session.get(Book, 1)

        async def fake_pdf(compiled, output_path, options=None, **kwargs):
            from pathlib import Path

            target = Path(output_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"%PDF-1.4 fake")
            return target

        with patch(
            "app.services.writing.exporter.export_service.export_pdf",
            new=AsyncMock(side_effect=fake_pdf),
        ):
            artifacts = []
            for export_format, suffix in (
                ("markdown_zip", ".zip"),
                ("epub", ".epub"),
                ("pdf", ".pdf"),
                ("docx", ".docx"),
            ):
                artifact = await run_book_export(
                    session,
                    book=book,
                    export_format=export_format,
                    options=ExportOptions(
                        create_export_snapshot=export_format == "markdown_zip"
                    ),
                    user_id=USER_ID,
                )
                artifacts.append((artifact, suffix))

        for artifact, suffix in artifacts:
            assert artifact.relative_path.startswith(f"{SPACE_ID}/1/")
            assert artifact.filename.endswith(suffix)
            stored = tmp_path / artifact.relative_path
            assert stored.exists()
            assert artifact.size_bytes == stored.stat().st_size > 0

        snaps = (
            (
                await session.execute(
                    select(BookChapterSnapshot).where(BookChapterSnapshot.book_id == 1)
                )
            )
            .scalars()
            .all()
        )
        assert len(snaps) == 2
        assert {snapshot.trigger for snapshot in snaps} == {"export"}
        assert {snapshot.created_by_id for snapshot in snaps} == {USER_ID}


# ---------------------------------------------------------------------------
# 6. Dynamic status formats
# ---------------------------------------------------------------------------


async def test_status_endpoint_reflects_dynamically_available_export_formats(
    session_maker, monkeypatch
):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.routes.writing_routes import writing_router
    from app.users import current_active_user

    async with session_maker() as session:
        app = FastAPI()
        app.include_router(writing_router, prefix="/api/v1")
        from app.db import get_async_session

        app.dependency_overrides[get_async_session] = lambda: session
        app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(
            id=USER_ID
        )

        async def get_status() -> dict:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.get("/api/v1/books/status")
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(config, "WRITING_ENABLED", True)
        monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", False)
        assert (await get_status())["export_formats"] == []

        monkeypatch.setattr(config, "WRITING_EXPORT_ENABLED", True)
        with patch(
            "app.routes.writing_routes.list_available_export_formats",
            return_value=["epub"],
        ):
            assert (await get_status())["export_formats"] == ["epub"]
