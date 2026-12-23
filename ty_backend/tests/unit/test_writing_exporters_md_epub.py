"""Unit tests for the Markdown/Quarto and EPUB exporters (M4-2a)."""

from __future__ import annotations

import json
import zipfile

import ebooklib
import pytest
from ebooklib import epub

from app.db import Book
from app.services.writing.exporter.epub_exporter import export_epub
from app.services.writing.exporter.markdown_exporter import export_markdown_zip
from app.services.writing.exporter.models import ExportOptions
from app.services.writing.exporter.preprocessor import compile_book
from tests.writing_m3_support import (
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_entity,
    make_source,
)

RICH_BODY = """## 小节标题

第一段包含 **加粗**、*斜体*、`行内代码` 与引用[citation:12]、[citation:zk-1]。

| 指标 | 数值 |
| --- | --- |
| 弹性模量 | 210 GPa |

```python
print("中文")
```

> 引用块

- 条目一
- 条目二
"""


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


async def _seed_compiled(session_maker, *, extra_chapter: dict | None = None):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="front-01",
                    node_kind="frontmatter",
                    order_index=0,
                    title="前言",
                    status="final",
                    content_md="前言正文。",
                ),
                make_chapter(
                    2,
                    chapter_key="part-01",
                    node_kind="part",
                    order_index=1,
                    title="第一卷 基础",
                    status="final",
                    content_md="",
                ),
                make_chapter(
                    3,
                    chapter_key="ch-01",
                    node_kind="chapter",
                    parent_id=2,
                    level=2,
                    order_index=2,
                    title="导论",
                    status="final",
                    content_md=RICH_BODY,
                ),
                make_chapter(
                    4,
                    chapter_key="sec-01",
                    node_kind="section",
                    parent_id=3,
                    level=3,
                    order_index=3,
                    title="背景",
                    status="final",
                    content_md="背景段落。",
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
                make_source(
                    2,
                    chapter_id=None,
                    source_type="zenkb_chunk",
                    source_ref_id="c1",
                    citation_key="zk-1",
                    title="弹性力学导论",
                    locator={"page_start": 30, "line_start": 4},
                ),
                make_entity(entity_id=1, entity_type="glossary", name="Elasticity"),
            ]
        )
        if extra_chapter:
            session.add(make_chapter(**extra_chapter))
        await session.commit()
        book = await session.get(Book, 1)
        return await compile_book(session, book, ExportOptions())


# ---------------------------------------------------------------------------
# 1. Markdown / Quarto package
# ---------------------------------------------------------------------------


async def test_markdown_zip_exporter_produces_quarto_compatible_archive(
    session_maker, tmp_path
):
    compiled = await _seed_compiled(session_maker)
    output = tmp_path / "book.zip"

    result = export_markdown_zip(compiled, output)

    assert result == output
    assert output.exists()
    with zipfile.ZipFile(output) as archive:
        names = set(archive.namelist())
        quarto = archive.read("_quarto.yml").decode("utf-8")
        book_json = json.loads(archive.read("book.json").decode("utf-8"))
        references = archive.read("references.bib").decode("utf-8")
        chapter_md = archive.read("03-ch-01.md").decode("utf-8")
        bible = json.loads(archive.read("bible/entities.json").decode("utf-8"))

    for required in (
        "book.json",
        "_quarto.yml",
        "references.bib",
        "bibliography.md",
        "bible/entities.json",
        "bible/glossary.md",
    ):
        assert required in names, required
    assert {"01-front-01.md", "02-part-01.md", "03-ch-01.md"} <= names
    assert any(name.startswith("04-") and name.endswith(".md") for name in names)
    for name in names:
        if name.endswith(".md") and name[0].isdigit():
            assert name in quarto
    assert "bibliography.md" in quarto
    assert book_json["title"] == compiled.title
    assert [item["file"] for item in book_json["chapters"]][2] == "03-ch-01.md"
    assert "@article{" in references
    assert chapter_md.startswith("---\n")
    assert "title:" in chapter_md
    assert "第 1 章 导论" in chapter_md
    assert "## 小节标题" in chapter_md
    assert bible[0]["name"] == "Elasticity"


# ---------------------------------------------------------------------------
# 2. Path traversal sanitisation
# ---------------------------------------------------------------------------


async def test_markdown_zip_sanitizes_filenames_against_path_traversal(
    session_maker, tmp_path
):
    compiled = await _seed_compiled(
        session_maker,
        extra_chapter={
            "chapter_id": 9,
            "chapter_key": "../evil",
            "order_index": 9,
            "title": "越界章节",
            "status": "final",
            "content_md": "正文。",
        },
    )
    output = tmp_path / "book.zip"
    export_markdown_zip(compiled, output)

    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()

    assert any("evil" in name for name in names)
    for name in names:
        assert not name.startswith("/")
        assert "\\" not in name
        assert ".." not in name.split("/")


# ---------------------------------------------------------------------------
# 3. EPUB structure
# ---------------------------------------------------------------------------


def _toc_titles(items) -> list[str]:
    titles: list[str] = []
    for item in items or ():
        if isinstance(item, tuple | list):
            node = item[0]
            titles.append(str(getattr(node, "title", "")))
            titles.extend(_toc_titles(item[1]))
        else:
            titles.append(str(getattr(item, "title", "")))
    return titles


async def test_epub_exporter_produces_valid_readable_epub_with_toc_and_bibliography(
    session_maker, tmp_path
):
    compiled = await _seed_compiled(session_maker)
    output = tmp_path / "book.epub"

    export_epub(compiled, output)
    book = epub.read_epub(str(output))

    assert book.get_metadata("DC", "title")[0][0] == compiled.title
    assert book.get_metadata("DC", "creator")[0][0] == compiled.author
    assert book.get_metadata("DC", "language")[0][0].startswith("zh")

    titles = _toc_titles(book.toc)
    assert "封面" in titles, titles
    assert any("第一卷" in title for title in titles), titles
    assert any("导论" in title for title in titles), titles
    assert any("背景" in title for title in titles), titles
    assert "参考文献" in titles, titles

    html = "".join(
        item.get_content().decode("utf-8")
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)
    )
    assert "<h1" in html
    assert "<table" in html
    assert "<pre" in html
    assert "<code" in html
    assert "<blockquote" in html
    assert "<ul" in html
    assert "#ref-1" in html
    assert "bibliography" in html


# ---------------------------------------------------------------------------
# 4. XHTML injection
# ---------------------------------------------------------------------------


async def test_epub_exporter_escapes_html_injection_in_title_and_body(
    session_maker, tmp_path
):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add(
            make_chapter(
                1,
                chapter_key="ch-01",
                order_index=0,
                title="<script>alert(1)</script>标题",
                status="final",
                content_md="正文 <script>alert(2)</script> 与 <img src=x onerror=alert(3)>。",
            )
        )
        await session.commit()
        book = await session.get(Book, 1)
        compiled = await compile_book(session, book, ExportOptions())

    output = tmp_path / "book.epub"
    export_epub(compiled, output)
    read_back = epub.read_epub(str(output))
    html = "".join(
        item.get_content().decode("utf-8")
        for item in read_back.get_items_of_type(ebooklib.ITEM_DOCUMENT)
    )

    lowered = html.lower()
    assert "<script" not in lowered
    assert "<img" not in lowered
    assert "&lt;script&gt;" in html
    assert "&lt;img" in html


async def test_epub_chapter_notes_avoids_bibliography_and_ignores_invalid_brackets(
    session_maker, tmp_path
):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="ch-01",
                    order_index=0,
                    title="导论",
                    status="final",
                    content_md="引用[citation:12]，数组元素 arr[0] 与越界[99]。",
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
        compiled = await compile_book(
            session, book, ExportOptions(citation_mode="chapter_notes")
        )

    output = tmp_path / "chapter-notes.epub"
    export_epub(compiled, output)
    read_back = epub.read_epub(str(output))
    assert "参考文献" not in _toc_titles(read_back.toc)
    html = "".join(
        item.get_content().decode("utf-8")
        for item in read_back.get_items_of_type(ebooklib.ITEM_DOCUMENT)
    )
    assert 'href="#chap-ref-1"' in html
    assert 'id="chap-ref-1"' in html
    assert "bibliography.xhtml" not in html
    assert "arr[0]" in html
    assert "#chap-ref-0" not in html
    assert "#chap-ref-99" not in html
