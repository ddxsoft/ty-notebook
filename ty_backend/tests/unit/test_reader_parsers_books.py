"""Unit tests for EPUB/PDF/ZenKB parsers and atomic Reader persistence."""

from types import SimpleNamespace

import pytest
from ebooklib import epub

from app.db import (
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
)
from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter


def _write_epub(path):
    book = epub.EpubBook()
    book.set_identifier("reader-test-epub-001")
    book.set_title("A Nested EPUB")
    book.set_language("en")
    book.add_author("Ada Reader")
    chapter_one = epub.EpubHtml(
        title="Chapter One",
        file_name="ch1.xhtml",
        lang="en",
        content=(
            "<html><body><nav>Navigation noise</nav>"
            "<h1>Chapter One</h1><p>First clean paragraph.</p>"
            "<script>alert('bad')</script><style>.x{color:red}</style>"
            "<p>Second clean paragraph with <strong>bold</strong> words.</p>"
            "</body></html>"
        ),
    )
    chapter_two = epub.EpubHtml(
        title="Chapter Two",
        file_name="ch2.xhtml",
        lang="en",
        content=(
            "<html><body><h1>Chapter Two</h1>"
            "<p>Nested subsection text.</p></body></html>"
        ),
    )
    book.add_item(chapter_one)
    book.add_item(chapter_two)
    book.toc = [
        (
            epub.Section("Part I"),
            [
                epub.Link("ch1.xhtml", "Chapter One", "c1"),
                (
                    epub.Section("Part I.A"),
                    [epub.Link("ch2.xhtml", "Chapter Two", "c2")],
                ),
            ],
        )
    ]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter_one, chapter_two]
    assert epub.write_epub(str(path), book)


def test_epub_parser_extracts_metadata_nested_toc_and_chapters(tmp_path):
    from app.services.reader.epub_parser import parse_epub

    path = tmp_path / "nested.epub"
    _write_epub(path)
    parsed = parse_epub(path)

    assert parsed.kind == "book"
    assert parsed.format == "epub"
    assert parsed.title == "A Nested EPUB"
    assert parsed.author == "Ada Reader"
    assert parsed.source_lang == "en"

    titles = [chapter.title for chapter in parsed.chapters]
    assert "Part I" in titles
    assert "Chapter One" in titles
    assert "Part I.A" in titles
    assert "Chapter Two" in titles
    by_title = {chapter.title: chapter for chapter in parsed.chapters}
    assert by_title["Part I"].level == 1
    assert by_title["Chapter One"].parent_key == by_title["Part I"].chapter_key
    assert by_title["Chapter Two"].parent_key == by_title["Part I.A"].chapter_key
    assert by_title["Part I.A"].parent_key == by_title["Part I"].chapter_key

    text = "\n".join(
        block.source_text for chapter in parsed.chapters for block in chapter.blocks
    )
    assert "First clean paragraph." in text
    assert "Second clean paragraph" in text
    assert "Nested subsection text." in text
    assert "alert('bad')" not in text
    assert "Navigation noise" not in text
    assert ".x{color:red}" not in text
    blocks = [block for chapter in parsed.chapters for block in chapter.blocks]
    assert all(block.locator and "spine_href" in block.locator for block in blocks)


def test_extract_pdf_outline_recurses_and_maps_destinations_to_1based_pages(
    monkeypatch,
):
    from app.services.reader import pdf_parser

    class FakeDest:
        def __init__(self, title):
            self.title = title

    intro = FakeDest("Introduction")
    background = FakeDest("Background")
    method = FakeDest("Method")
    fake_reader = SimpleNamespace(
        outline=[intro, [background], method],
    )
    page_numbers = {id(intro): 0, id(background): 1, id(method): 2}

    def get_destination_page_number(item):
        return page_numbers[id(item)]

    fake_reader.get_destination_page_number = get_destination_page_number
    monkeypatch.setattr(pdf_parser, "PdfReader", lambda path: fake_reader)

    outline = pdf_parser._extract_pdf_outline("ignored.pdf")
    assert outline == [
        ("Introduction", 1, 1),
        ("Background", 2, 2),
        ("Method", 1, 3),
    ]


def test_pdf_parser_fuses_pypdf_outline_with_structured_markdown(monkeypatch):
    from app.services.reader import pdf_parser

    outline = [
        ("Introduction", 1, 1),
        ("Background", 2, 2),
        ("Method", 1, 3),
        ("References", 1, 4),
    ]
    pages = [
        "# Introduction\n\nWelcome to the paper with inline $E = mc^2$ math.\n\n| Name | Value |\n| --- | --- |\n| alpha | 1 |",
        "## Background\n\nPrior work studied this problem.",
        "# Method\n\nWe optimize the following objective:\n\n$$\n\\min_x f(x)\n$$",
        "# References\n\n[1] A. Author. A referenced paper. 2024.",
    ]
    monkeypatch.setattr(pdf_parser, "_extract_pdf_outline", lambda path: outline)
    monkeypatch.setattr(pdf_parser, "_extract_pdf_markdown_pages", lambda path: pages)

    parsed = pdf_parser.parse_pdf("paper.pdf")

    assert parsed.kind == "article"
    assert parsed.format == "pdf"
    assert [chapter.title for chapter in parsed.chapters] == [
        "Introduction",
        "Background",
        "Method",
        "References",
    ]
    chapters = {chapter.title: chapter for chapter in parsed.chapters}
    assert chapters["Introduction"].level == 1
    assert chapters["Background"].level == 2
    assert chapters["Background"].parent_key == chapters["Introduction"].chapter_key
    assert chapters["Method"].parent_key is None

    assert chapters["Introduction"].locator["page_start"] == 1
    assert chapters["Introduction"].locator["page_end"] == 1
    assert chapters["Background"].locator["page_start"] == 2
    assert chapters["Method"].locator["page_start"] == 3
    assert chapters["Method"].locator["page_end"] == 3
    assert chapters["References"].locator["is_references"] is True
    assert (
        "page_start" not in chapters["Method"].locator
        or chapters["Method"].locator["page_start"] == 3
    )

    intro_types = [block.block_type for block in chapters["Introduction"].blocks]
    assert "table" in intro_types
    assert any(
        "$E = mc^2$" in block.source_text for block in chapters["Introduction"].blocks
    )
    assert any(
        block.block_type == "math" and "\\min_x" in block.source_text
        for block in chapters["Method"].blocks
    )
    for chapter in parsed.chapters:
        if chapter.blocks:
            assert all(
                block.locator["page_start"] >= chapter.locator["page_start"]
                and block.locator["page_end"] <= chapter.locator["page_end"]
                for block in chapter.blocks
            )


def test_pdf_parser_falls_back_to_academic_headings_when_no_outline(monkeypatch):
    from app.services.reader import pdf_parser

    monkeypatch.setattr(pdf_parser, "_extract_pdf_outline", lambda path: [])
    monkeypatch.setattr(
        pdf_parser,
        "_extract_pdf_markdown_pages",
        lambda path: [
            "Abstract\n\nWe present a study of equations.",
            "1. Introduction\n\nPrevious work is limited.",
            "2. Method\n\nOur approach is efficient.\n\n2.1 Setup\n\nLet x be a variable.",
            "References\n\n[1] A reference.",
            "Appendix A Proofs\n\nProof details.",
        ],
    )

    parsed = pdf_parser.parse_pdf("no-outline.pdf")

    assert [chapter.title for chapter in parsed.chapters] == [
        "Abstract",
        "1. Introduction",
        "2. Method",
        "2.1 Setup",
        "References",
        "Appendix A Proofs",
    ]
    chapters = {chapter.title: chapter for chapter in parsed.chapters}
    assert chapters["2.1 Setup"].parent_key == chapters["2. Method"].chapter_key
    assert chapters["2.1 Setup"].level == 2
    assert chapters["References"].locator["is_references"] is True
    assert any(
        "equations" in block.source_text for block in chapters["Abstract"].blocks
    )
    assert any(
        "efficient" in block.source_text for block in chapters["2. Method"].blocks
    )
    assert chapters["2.1 Setup"].locator["page_start"] == 3


def test_zenkb_parser_paginates_and_splits_chapters():
    from app.services.reader.zenkb_parser import parse_zenkb_document

    pages = [
        {
            "text": (
                "Page 1\n# Chapter One\n\nFirst paragraph.\n\n"
                "## Section 1.1\n\nSubsection paragraph."
            )
        },
        {
            "text": (
                "Page 2\nChapter 2: The End\n\nSecond chapter text.\n\n"
                "第3章 中文标题\n\n中文段落内容。"
            )
        },
    ]

    class FakeClient:
        def __init__(self):
            self.calls = []

        async def iter_document_content(self, **kwargs):
            self.calls.append(kwargs)
            for page in pages:
                yield page

    async def run():
        client = FakeClient()
        parsed = await parse_zenkb_document(
            client,
            document_id="doc-123",
            revision_id="rev-456",
            title="ZenKB Book",
        )
        return client, parsed

    import asyncio

    client, parsed = asyncio.run(run())
    assert client.calls == [{"document_id": "doc-123", "revision_id": "rev-456"}]
    assert parsed.format == "zenkb_text"
    assert parsed.metadata["document_id"] == "doc-123"
    assert parsed.metadata["source_revision_id"] == "rev-456"

    titles = [chapter.title for chapter in parsed.chapters]
    assert titles == [
        "Chapter One",
        "Section 1.1",
        "Chapter 2: The End",
        "第3章 中文标题",
    ]
    by_title = {chapter.title: chapter for chapter in parsed.chapters}
    assert by_title["Section 1.1"].parent_key == by_title["Chapter One"].chapter_key
    assert by_title["Chapter One"].locator["page_start"] == 1
    assert by_title["Chapter One"].locator["page_end"] == 1
    assert by_title["Chapter 2: The End"].locator["page_start"] == 2
    all_text = "\n".join(
        block.source_text for chapter in parsed.chapters for block in chapter.blocks
    )
    assert "Page 1" not in all_text and "Page 2" not in all_text
    assert "First paragraph." in all_text
    assert "Subsection paragraph." in all_text
    assert "Second chapter text." in all_text
    assert "中文段落内容。" in all_text
    assert by_title["Chapter 2: The End"].blocks[0].locator["page_start"] == 2


def _sample_book():
    return ParsedBook(
        title="Persisted Book",
        kind="book",
        format="markdown",
        source_lang="en",
        author="Tester",
        chapters=[
            ParsedChapter(
                "ch-1",
                "Root",
                1,
                None,
                {"start_line": 1},
                [ParsedBlock("paragraph", "root text", {"start_line": 2})],
            ),
            ParsedChapter(
                "ch-2",
                "Child",
                2,
                "ch-1",
                {"start_line": 3},
                [
                    ParsedBlock("paragraph", "child one", {"start_line": 4}),
                    ParsedBlock("math", "$$x$$", {"start_line": 5}, False),
                ],
            ),
        ],
        metadata={"source_name": "unit-test"},
    )


class _FakePersistSession:
    def __init__(self):
        self.statements = []
        self.chapters = []
        self.blocks = []
        self.committed = 0
        self.rolled_back = 0
        self.flush_count = 0
        self._id = 500
        self.fail_on_add = False

    async def execute(self, statement):
        self.statements.append(statement)
        return SimpleNamespace()

    def add_all(self, objects):
        if self.fail_on_add:
            raise RuntimeError("simulated database error")
        for obj in objects:
            if isinstance(obj, ReaderChapter):
                if obj.id is None:
                    self._id += 1
                    obj.id = self._id
                self.chapters.append(obj)
            elif isinstance(obj, ReaderBlock):
                if obj.id is None:
                    self._id += 1
                    obj.id = self._id
                self.blocks.append(obj)

    async def flush(self):
        self.flush_count += 1

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        self.rolled_back += 1


def test_persist_parsed_book_writes_chapters_and_blocks_atomically():
    import asyncio

    from app.services.reader.persistence import persist_parsed_book

    item = ReaderItem(
        id=77,
        search_space_id=1,
        source_type="uploaded_book",
        source_id="unit",
        title="Old title",
        kind="article",
        format="markdown",
        source_lang="auto",
        parse_status="parsing",
        parse_error="old error",
    )
    session = _FakePersistSession()
    parsed = _sample_book()

    asyncio.run(persist_parsed_book(session, item, parsed))

    assert len(session.statements) == 2  # existing blocks, then chapters
    assert len(session.chapters) == 2
    root, child = session.chapters
    assert root.reader_item_id == 77
    assert root.parent_id is None
    assert child.parent_id == root.id
    assert root.order_index == 0 and child.order_index == 1
    assert root.block_count == 1
    assert root.char_count == len("root text")
    assert child.block_count == 2
    assert child.char_count == len("child one") + len("$$x$$")

    assert len(session.blocks) == 3
    assert all(block.reader_item_id == 77 for block in session.blocks)
    assert session.blocks[0].chapter_id == root.id
    assert session.blocks[0].order_index == 0
    assert session.blocks[1].chapter_id == child.id
    assert session.blocks[2].order_index == 1
    assert session.blocks[2].translatable is False
    assert session.blocks[1].content_hash == parsed.chapters[1].blocks[0].content_hash

    assert item.total_chapters == 2
    assert item.total_blocks == 3
    assert item.parse_status == "ready"
    assert item.parse_error is None
    assert item.title == "Persisted Book"
    assert item.author == "Tester"
    assert item.kind == "book"
    assert item.source_lang == "en"
    assert session.committed == 1
    assert session.rolled_back == 0

    failed_item = ReaderItem(id=78, parse_status="parsing")
    failed_session = _FakePersistSession()
    failed_session.fail_on_add = True
    with pytest.raises(RuntimeError):
        asyncio.run(persist_parsed_book(failed_session, failed_item, parsed))
    assert failed_session.rolled_back == 1
    assert failed_session.committed == 0
    assert failed_item.parse_status == "parsing"


def test_parse_pdf_reuses_single_pdf_reader_instance(monkeypatch):
    from app.services.reader import pdf_parser

    open_calls = 0

    class FakePage:
        def __init__(self, text):
            self._text = text

        def extract_text(self):
            return self._text

    class FakeReader:
        outline = []
        metadata = SimpleNamespace(title="Pooled PDF", author="Dr. Test")
        pages = [FakePage("# Abstract\n\nSingle open paragraph.")]

    def open_reader(path):
        nonlocal open_calls
        open_calls += 1
        return FakeReader()

    monkeypatch.setattr(pdf_parser, "PdfReader", open_reader)
    monkeypatch.setattr(
        pdf_parser,
        "DoclingService",
        lambda: (_ for _ in ()).throw(RuntimeError("docling disabled")),
    )

    parsed = pdf_parser.parse_pdf("single-open.pdf")
    assert open_calls == 1
    assert parsed.title == "Pooled PDF"
    assert parsed.author == "Dr. Test"
