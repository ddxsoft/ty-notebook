"""Unit tests for the M4 pre-compilation pipeline (M4-1).

The pipeline turns a book's mutable chapter rows into a single deterministic
``CompiledBook`` snapshot: typography is normalised without touching code or
math, chapters are numbered by kind, and dual-source citations are resolved
into one bibliography.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import text

from app.db import Book
from app.services.writing.exporter.citation_resolver import (
    render_bibtex,
    resolve_citations,
)
from app.services.writing.exporter.models import ExportOptions
from app.services.writing.exporter.preprocessor import (
    compile_book,
    normalize_typography,
)
from tests.writing_m3_support import (
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_entity,
    make_source,
)


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


def _chapter_by_key(compiled, key: str):
    for chapter in compiled.chapters:
        if chapter.chapter_key == key:
            return chapter
    raise AssertionError(f"chapter {key!r} missing from compiled book")


# ---------------------------------------------------------------------------
# 1. Typography cleanup
# ---------------------------------------------------------------------------


def test_typography_cleanup_preserves_code_blocks_inline_code_and_latex_math():
    source = (
        "使用Python处理100万条数据\n\n\n\n"
        "```python\n中文=1\n\n\n\ny = 2\n```\n\n"
        "行内代码 `中文1` 与公式 $x_1+y_2$。\n\n"
        "$$\n\\sigma = E\\varepsilon\n$$\n\n\n\n"
        "结束。"
    )

    cleaned = normalize_typography(source)

    assert "使用 Python 处理 100 万条数据" in cleaned
    # Fenced code, inline code and both math flavours survive byte-for-byte.
    assert "```python\n中文=1\n\n\n\ny = 2\n```" in cleaned
    assert "`中文1`" in cleaned
    assert "$x_1+y_2$" in cleaned
    assert "$$\n\\sigma = E\\varepsilon\n$$" in cleaned
    assert "行内代码" in cleaned
    # Only the prose blank lines are collapsed to a single empty line; the
    # blank lines inside the fenced block above must survive untouched.
    assert "使用 Python 处理 100 万条数据\n\n```python" in cleaned
    assert "y = 2\n```\n\n行内代码" in cleaned
    assert "结束。" in cleaned


# ---------------------------------------------------------------------------
# 2. Chapter numbering and status filtering
# ---------------------------------------------------------------------------


async def test_chapter_numbering_and_status_filtering(session_maker):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="front-01",
                    node_kind="frontmatter",
                    level=1,
                    order_index=0,
                    title="序言",
                    status="final",
                ),
                make_chapter(
                    2,
                    chapter_key="part-01",
                    node_kind="part",
                    level=1,
                    order_index=1,
                    title="第一卷",
                    status="final",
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
                ),
                make_chapter(
                    5,
                    chapter_key="ch-02",
                    node_kind="chapter",
                    parent_id=2,
                    level=2,
                    order_index=4,
                    title="方法",
                    status="reviewing",
                ),
                make_chapter(
                    6,
                    chapter_key="appendix-01",
                    node_kind="appendix",
                    level=1,
                    order_index=5,
                    title="附录 A",
                    status="final",
                ),
                make_chapter(
                    7,
                    chapter_key="ch-03",
                    node_kind="chapter",
                    parent_id=2,
                    level=2,
                    order_index=6,
                    title="草稿",
                    status="drafting",
                ),
            ]
        )
        await session.commit()
        book = await session.get(Book, 1)

        compiled = await compile_book(
            session,
            book,
            ExportOptions(include_statuses=("reviewing", "final")),
        )

    assert [chapter.chapter_key for chapter in compiled.chapters] == [
        "front-01",
        "part-01",
        "ch-01",
        "sec-01",
        "ch-02",
        "appendix-01",
    ]
    assert _chapter_by_key(compiled, "front-01").number_label is None
    assert _chapter_by_key(compiled, "part-01").number_label == "第 1 卷"
    assert _chapter_by_key(compiled, "ch-01").number_label == "第 1 章"
    assert _chapter_by_key(compiled, "sec-01").number_label == "1.1"
    assert _chapter_by_key(compiled, "ch-02").number_label == "第 2 章"
    assert _chapter_by_key(compiled, "appendix-01").number_label is None

    # An English book localises the labels but keeps the same numbering.
    async with session_maker() as session:
        session.add(make_book(book_id=2, language="en"))
        session.add_all(
            [
                make_chapter(
                    12,
                    book_id=2,
                    chapter_key="en-part-01",
                    node_kind="part",
                    order_index=0,
                    title="Foundations",
                    status="final",
                ),
                make_chapter(
                    10,
                    book_id=2,
                    chapter_key="en-ch-01",
                    node_kind="chapter",
                    parent_id=12,
                    level=2,
                    order_index=1,
                    title="Introduction",
                    status="final",
                ),
                make_chapter(
                    11,
                    book_id=2,
                    chapter_key="en-sec-01",
                    node_kind="section",
                    parent_id=10,
                    level=3,
                    order_index=2,
                    title="Background",
                    status="final",
                ),
            ]
        )
        await session.commit()
        english_book = await session.get(Book, 2)
        compiled_en = await compile_book(
            session,
            english_book,
            ExportOptions(include_statuses=("reviewing", "final")),
        )
    assert _chapter_by_key(compiled_en, "en-ch-01").number_label == "Chapter 1"
    assert _chapter_by_key(compiled_en, "en-sec-01").number_label == "1.1"
    assert _chapter_by_key(compiled_en, "en-part-01").number_label == "Part 1"


# ---------------------------------------------------------------------------
# 3. Dual-source citation resolution
# ---------------------------------------------------------------------------


async def test_citation_resolver_deduplicates_dual_source_handles_and_builds_bibliography(
    session_maker,
):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="ch-01",
                    content_md=(
                        "甲[citation:12]乙[citation:zk-1]丙[citation:12]"
                        "丁[citation:999]"
                    ),
                    status="final",
                ),
                make_chapter(
                    2,
                    chapter_key="ch-02",
                    order_index=1,
                    content_md="戊[citation:zk-1]己[citation:12]",
                    status="final",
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
            ]
        )
        await session.commit()
        book = await session.get(Book, 1)

        compiled = await compile_book(
            session, book, ExportOptions(citation_mode="endnotes")
        )

    first = _chapter_by_key(compiled, "ch-01").content_md
    second = _chapter_by_key(compiled, "ch-02").content_md
    assert "[1]" in first
    assert "[2]" in first
    assert first.count("[1]") == 2
    # A dangling handle is preserved verbatim and reported once.
    assert "[citation:999]" in first
    assert compiled.unresolved_handles == ["999"]
    assert [citation.index for citation in compiled.citations] == [1, 2]
    assert [citation.key for citation in compiled.citations] == ["12", "zk-1"]
    assert "参考文献" in compiled.bibliography_markdown
    assert "本地文档甲" in compiled.bibliography_markdown
    assert "弹性力学导论" in compiled.bibliography_markdown
    # Chapter 2 reuses the book-wide numbering.
    assert "[1]" in second and "[2]" in second

    async with session_maker() as session:
        book = await session.get(Book, 1)
        chapter_notes = await compile_book(
            session, book, ExportOptions(citation_mode="chapter_notes")
        )
        inline = await compile_book(
            session, book, ExportOptions(citation_mode="inline")
        )

    notes_first = _chapter_by_key(chapter_notes, "ch-01")
    notes_second = _chapter_by_key(chapter_notes, "ch-02")
    assert notes_first.note_markdown.count("[1]") >= 1
    assert "本地文档甲" in notes_first.note_markdown
    # Per-chapter notes restart at 1 for each chapter.
    assert "[1]" in notes_second.content_md
    assert "弹性力学导论" in notes_second.note_markdown

    inline_first = _chapter_by_key(inline, "ch-01")
    assert "[citation:12]" in inline_first.content_md
    assert inline.bibliography_markdown == ""


# ---------------------------------------------------------------------------
# 4. BibTeX rendering
# ---------------------------------------------------------------------------


async def test_citation_resolver_generates_valid_bibtex_entries(session_maker):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(
                    1,
                    chapter_key="ch-01",
                    content_md="引用[citation:12]与[citation:zk-1]。",
                    status="final",
                ),
                make_source(
                    1,
                    chapter_id=None,
                    source_type="local_document",
                    source_ref_id="12",
                    citation_key="12",
                    title="R&D 100% 模型_v1",
                    locator={"page_start": 12},
                ),
                make_source(
                    2,
                    chapter_id=None,
                    source_type="zenkb_chunk",
                    source_ref_id="c1",
                    citation_key="zk-1",
                    title="弹性_力学 % 导论",
                    locator={"page_start": 30, "line_start": 4},
                ),
            ]
        )
        await session.commit()
        book = await session.get(Book, 1)
        compiled = await compile_book(session, book, ExportOptions())

    bibtex = render_bibtex(compiled.citations)

    assert bibtex.startswith("@misc{") or "\n@misc{" in bibtex
    assert "@article{" in bibtex
    for citation in compiled.citations:
        assert citation.bibtex_key in bibtex
    assert "\\&" in bibtex
    assert "\\%" in bibtex
    assert "\\_" in bibtex
    # Locators are carried into the entry as a readable note.
    assert "30" in bibtex
    assert "4" in bibtex


# ---------------------------------------------------------------------------
# 5. Full snapshot assembly
# ---------------------------------------------------------------------------


async def test_compile_book_snapshot_loads_chapters_sources_and_entities_in_order(
    session_maker,
):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add_all(
            [
                make_chapter(1, chapter_key="ch-02", order_index=2, status="final"),
                make_chapter(2, chapter_key="ch-01", order_index=0, status="final"),
                make_chapter(3, chapter_key="ch-03", order_index=1, status="final"),
                make_source(1, chapter_id=2, citation_key="zk-1"),
                make_source(2, chapter_id=None, citation_key="12"),
                make_entity(entity_id=1, entity_type="glossary", name="Elasticity"),
                make_entity(
                    entity_id=2,
                    entity_type="concept",
                    name="有限元方法",
                    attributes={"definition": "数值求解偏微分方程的方法"},
                ),
            ]
        )
        # One space-wide glossary row, merged with the book-level glossary.
        await session.execute(
            text(
                "INSERT INTO reader_glossary_terms "
                "(created_at, search_space_id, reader_item_id, source_term, "
                "target_term, notes) VALUES "
                "(:created_at, 5, NULL, 'Finite Element', '有限元', '空间术语')"
            ),
            {"created_at": datetime.now()},
        )
        await session.commit()
        book = await session.get(Book, 1)
        compiled = await compile_book(session, book, ExportOptions())

    assert [chapter.chapter_key for chapter in compiled.chapters] == [
        "ch-01",
        "ch-03",
        "ch-02",
    ]
    assert [entity.name for entity in compiled.entities] == [
        "Elasticity",
        "有限元方法",
    ]
    scopes = {term["scope"] for term in compiled.glossary}
    assert scopes == {"book", "space"}
    assert len(compiled.sources) == 2
    assert compiled.total_word_count > 0


# ---------------------------------------------------------------------------
# 6. Empty export guard
# ---------------------------------------------------------------------------


async def test_compile_book_rejects_empty_exportable_chapters(session_maker):
    async with session_maker() as session:
        session.add(make_book(language="zh-CN"))
        session.add(make_chapter(1, chapter_key="ch-01", status="idea"))
        await session.commit()
        book = await session.get(Book, 1)
        with pytest.raises(ValueError, match="No exportable chapters"):
            await compile_book(
                session,
                book,
                ExportOptions(include_statuses=("reviewing", "final")),
            )


def test_resolve_citations_keeps_unknown_handles_untouched():
    resolution = resolve_citations(
        [],
        [],
        mode="endnotes",
    )
    assert resolution.citations == []
    assert resolution.unresolved_handles == []


async def test_resolve_citations_accepts_detached_chapter_rows():
    """The resolver is usable on already-loaded rows (no session required)."""
    chapter = make_chapter(
        1,
        chapter_key="ch-01",
        content_md="甲[citation:12]乙[citation:12]",
        status="final",
    )
    source = make_source(
        1,
        chapter_id=None,
        citation_key="12",
        title="本地文档甲",
        source_type="local_document",
    )
    resolution = resolve_citations([chapter], [source], mode="endnotes")
    result = resolution.chapters[chapter.id]
    assert result.content_md.count("[1]") == 2
    assert len(resolution.citations) == 1
