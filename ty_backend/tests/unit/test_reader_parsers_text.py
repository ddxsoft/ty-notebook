"""Unit tests for Reader text parsers and normalized data structures."""

from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
import respx

from app.db import Chunk, Document


def _joined(lines: list[str]) -> str:
    return "\n".join(lines)


def test_markdown_parser_builds_nested_toc_and_protects_code_and_math():
    from app.services.reader.markdown_parser import parse_markdown

    markdown = _joined(
        [
            "# Chapter One",
            "",
            "Intro paragraph with $x^2$ inline math.",
            "",
            "## Section 1.1",
            "",
            "Detailed prose.",
            "",
            "```python",
            "# comment that is not a heading",
            "print('hello')",
            "```",
            "",
            "$$",
            "E = mc^2",
            "$$",
            "",
            "| Name | Value |",
            "| --- | --- |",
            "| alpha | 1 |",
            "| beta | 2 |",
            "",
            "> A quoted line.",
            "",
            "- first item",
            "- second item",
            "",
            "#### Deep note",
            "",
            "Closing paragraph.",
        ]
    )

    book = parse_markdown(markdown, title="Demo Book", kind="book", format="markdown")

    assert book.title == "Demo Book"
    assert book.kind == "book"
    assert book.format == "markdown"
    assert book.source_lang == "en"
    assert [chapter.title for chapter in book.chapters] == [
        "Chapter One",
        "Section 1.1",
    ]
    root, section = book.chapters
    assert root.level == 1 and root.parent_key is None
    assert section.level == 2 and section.parent_key == root.chapter_key

    all_blocks = [block for chapter in book.chapters for block in chapter.blocks]
    types = [block.block_type for block in all_blocks]
    assert "code" in types and "math" in types and "table" in types
    assert "quote" in types and "list" in types and "heading" in types

    code = next(block for block in all_blocks if block.block_type == "code")
    math = next(block for block in all_blocks if block.block_type == "math")
    assert code.translatable is False
    assert math.translatable is False
    assert "# comment that is not a heading" in code.source_text
    assert "E = mc^2" in math.source_text
    assert not any("not a heading" in chapter.title for chapter in book.chapters)

    table = next(block for block in all_blocks if block.block_type == "table")
    assert "| alpha | 1 |" in table.source_text

    deep = next(block for block in all_blocks if block.block_type == "heading")
    assert "Deep note" in deep.source_text
    assert len(code.content_hash) == 64
    assert code.content_hash == code.content_hash
    assert code.locator["start_line"] >= 1
    assert code.locator["end_line"] >= code.locator["start_line"]


def test_markdown_parser_handles_headingless_long_text():
    from app.services.reader.markdown_parser import parse_markdown

    paragraphs = [
        f"Paragraph {i} " + ("This is a lengthy readable sentence about science. " * 8)
        for i in range(1, 31)
    ]
    book = parse_markdown("\n\n".join(paragraphs), title="Long Essay")

    assert len(book.chapters) >= 2
    assert all(chapter.blocks for chapter in book.chapters)
    assert all(chapter.title.strip() for chapter in book.chapters)
    assert all(
        chapter.parent_key is None and chapter.level == 1 for chapter in book.chapters
    )
    assert all(
        sum(len(block.source_text) for block in chapter.blocks) <= 8000
        for chapter in book.chapters
    )
    assert "Paragraph 1" in book.chapters[0].blocks[0].source_text
    assert "Paragraph 30" in book.chapters[-1].blocks[-1].source_text


def test_markdown_parser_protects_tilde_fences_and_multiline_math():
    from app.services.reader.markdown_parser import parse_markdown

    markdown = _joined(
        [
            "# Part",
            "",
            "~~~",
            "# still code",
            "x = 1",
            "~~~",
            "",
            "$$a = b",
            "c = d$$",
            "",
            "Para after.",
        ]
    )
    book = parse_markdown(markdown, title="Fences")
    blocks = book.chapters[0].blocks
    assert [block.block_type for block in blocks] == ["code", "math", "paragraph"]
    assert blocks[0].translatable is False
    assert blocks[1].translatable is False
    assert "# still code" not in blocks[2].source_text


def test_detect_source_lang_and_block_hash():
    from app.services.reader.models import ParsedBlock, detect_source_lang

    assert detect_source_lang("This is a purely English academic sentence.") == "en"
    assert detect_source_lang("这是中文内容\uff0cthis is mixed.") == "zh"
    assert detect_source_lang("12345 !!!") == "auto"
    assert (
        ParsedBlock("paragraph", "same").content_hash
        == ParsedBlock("quote", "same").content_hash
    )
    assert isinstance(ParsedBlock("paragraph", "same").content_hash, str)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/book",
        "http://127.0.0.1:8000",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/a",
        "http://[::1]/",
        "http://0.0.0.0/",
        "javascript:alert(1)",
    ],
)
def test_web_parser_rejects_ssrf_urls(url):
    from app.services.reader.web_parser import _validate_public_http_url

    with pytest.raises(ValueError):
        _validate_public_http_url(url)


@respx.mock
async def test_web_parser_rejects_redirect_to_private_address():
    from app.services.reader.web_parser import parse_web_article

    public_info = [
        (2, 1, 6, "", ("93.184.216.34", 443)),
    ]
    route = respx.get("https://example.com/start").mock(
        return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})
    )
    with (
        patch(
            "app.services.reader.web_parser.socket.getaddrinfo",
            return_value=public_info,
        ),
        pytest.raises(ValueError),
    ):
        await parse_web_article("https://example.com/start")
    assert route.called


@respx.mock
async def test_web_parser_extracts_article_with_safe_fetch():
    from app.services.reader import web_parser

    source_url = "https://example.com/articles/transformers"
    original_html = (
        "<html><head><title>Transformers Explained</title></head><body>"
        "<article><h1>Transformers Explained</h1><p>Original markup.</p></article>"
        "</body></html>"
    )
    extracted_html = (
        "<article><h1>Transformers Explained</h1>"
        "<h2>Introduction</h2><p>Attention is all you need.</p>"
        "<h2>Architecture</h2><p>Encoder and decoder stacks.</p>"
        "<table><tr><th>Layer</th><th>Value</th></tr><tr><td>d_model</td><td>512</td></tr></table>"
        "</article>"
    )
    public_info = [(2, 1, 6, "", ("93.184.216.34", 443))]
    route = respx.get(source_url).mock(
        return_value=httpx.Response(
            200,
            text=original_html,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    )
    with (
        patch(
            "app.services.reader.web_parser.socket.getaddrinfo",
            return_value=public_info,
        ),
        patch.object(
            web_parser.trafilatura, "extract", return_value=extracted_html
        ) as extract,
    ):
        book = await web_parser.parse_web_article(source_url)

    assert route.called
    assert book.kind == "article"
    assert book.format == "html"
    assert book.title == "Transformers Explained"
    assert book.metadata["source_url"] == source_url
    assert [chapter.title for chapter in book.chapters] == [
        "Transformers Explained",
        "Introduction",
        "Architecture",
    ]
    assert book.chapters[1].parent_key == book.chapters[0].chapter_key
    all_text = "\n".join(
        block.source_text for chapter in book.chapters for block in chapter.blocks
    )
    assert "Attention is all you need." in all_text
    assert "Encoder and decoder stacks." in all_text
    assert any(
        block.block_type == "table"
        for chapter in book.chapters
        for block in chapter.blocks
    )
    kwargs = extract.call_args.kwargs
    assert kwargs["output_format"] == "html"
    assert kwargs["include_formatting"] is True
    assert kwargs["include_tables"] is True


def _local_doc(title: str, *, blocknote=None, chunks=None):
    kwargs = {
        "id": 41,
        "title": title,
        "content": "SUMMARY_ONLY_50_WORDS",
        "content_hash": f"hash-{title}",
        "blocknote_document": blocknote,
    }
    if chunks is not None:
        kwargs["chunks"] = chunks
    return Document(**kwargs)


def test_local_doc_parser_prefers_blocknote_and_chunks_over_summary():
    from app.services.reader.local_doc_parser import parse_local_document

    blocknote = [
        {
            "type": "heading",
            "props": {"level": 2},
            "content": [{"type": "text", "text": "Restored Heading", "styles": {}}],
            "children": [],
        },
        {
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "Full text from BlockNote.", "styles": {}}
            ],
            "children": [],
        },
        {
            "type": "codeBlock",
            "props": {"language": "python"},
            "content": [{"type": "text", "text": "print('local')", "styles": {}}],
            "children": [],
        },
        {
            "type": "bulletListItem",
            "content": [{"type": "text", "text": "First bullet", "styles": {}}],
            "children": [],
        },
    ]
    from_blocknote = parse_local_document(
        _local_doc("BlockNote Book", blocknote=blocknote)
    )
    from_blocknote_text = "\n".join(
        block.source_text
        for chapter in from_blocknote.chapters
        for block in chapter.blocks
    )
    assert "SUMMARY_ONLY_50_WORDS" not in from_blocknote_text
    assert "Full text from BlockNote." in from_blocknote_text
    assert "Restored Heading" in [chapter.title for chapter in from_blocknote.chapters]
    assert "print('local')" in from_blocknote_text
    assert "First bullet" in from_blocknote_text
    assert from_blocknote.metadata["source_document_id"] == 41

    chunks = [
        Chunk(id=2, content="beta gamma delta"),
        Chunk(id=1, content="Alpha beta"),
        Chunk(id=3, content="delta epsilon # Tag"),
    ]
    from_chunks = parse_local_document(
        _local_doc("Chunk Book", blocknote=None, chunks=chunks)
    )
    from_chunks_text = "\n".join(
        block.source_text
        for chapter in from_chunks.chapters
        for block in chapter.blocks
    )
    assert "SUMMARY_ONLY_50_WORDS" not in from_chunks_text
    assert from_chunks_text.startswith("Alpha beta gamma delta epsilon # Tag")
    assert from_chunks_text.count("beta") == 1
    assert from_chunks_text.count("delta") == 1


def test_local_doc_parser_never_falls_back_to_summary_when_fulltext_missing():
    from app.services.reader.local_doc_parser import parse_local_document

    with pytest.raises(ValueError):
        parse_local_document(_local_doc("Summary Only", blocknote=None, chunks=[]))


def test_parsed_models_accept_planned_constructor_shapes():
    from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter

    block = ParsedBlock("paragraph", "hello", {"page_start": 1}, True)
    chapter = ParsedChapter("ch-1", "Chapter", 1, None, {"page_start": 1}, [block])
    book = ParsedBook("Title", "book", "epub", "en", "Author", {"x": 1}, [chapter])
    assert book.chapters[0].blocks[0].source_text == "hello"
    assert uuid4()  # keeps UUID import useful for local metadata fixtures
