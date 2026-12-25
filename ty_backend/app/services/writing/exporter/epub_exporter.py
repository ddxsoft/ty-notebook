"""EPUB3 exporter with a small, fully escaping Markdown → XHTML renderer."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from ebooklib import epub

from app.services.writing.exporter.citation_resolver import bibliography_line
from app.services.writing.exporter.markdown_exporter import safe_slug
from app.services.writing.exporter.models import CompiledBook, CompiledChapter
from app.services.writing.exporter.templates import render_epub_css

_FENCE_RE = re.compile(r"^(`{3,}|~{3,})\s*([^\s`]*)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST_RE = re.compile(r"^(?:\s*)([-*+]|\d+[.)])\s+(.*)$")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")
_CODE_TOKEN = "\x01C{}\x01"
_LINK_TOKEN = "\x01L{}\x01"
_MATH_TOKEN = "\x01M{}\x01"
_CITATION_RE = re.compile(r"\[(\d+)\]")
_INLINE_MATH_RE = re.compile(r"(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$")

_CSS = """\
body {
  font-family: Georgia, "Noto Serif SC", serif;
  line-height: 1.75;
  margin: 0 1.1em;
}
h1, h2, h3, h4 {
  font-family: "Noto Sans SC", "Helvetica Neue", sans-serif;
  line-height: 1.35;
}
h1 { margin-top: 1.2em; }
pre {
  background: #f6f1e7;
  border-radius: 4px;
  padding: 0.8em;
  overflow-x: auto;
  white-space: pre-wrap;
}
code { font-family: "JetBrains Mono", "Consolas", monospace; font-size: 0.92em; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; }
th, td { border: 1px solid #d8cfc0; padding: 0.35em 0.55em; text-align: left; }
blockquote {
  border-left: 3px solid #c9b89a;
  margin-left: 0;
  padding-left: 1em;
  color: #555;
}
a.citation { text-decoration: none; vertical-align: super; font-size: 0.75em; }
.bibliography-entry { text-indent: -1.6em; padding-left: 1.6em; }
.cover { text-align: center; padding-top: 28%; }
.cover h1 { font-size: 2em; }
"""


def _inline_html(
    text: str,
    *,
    math: bool = False,
    citation_href_prefix: str | None = None,
    max_citation_index: int = 0,
) -> str:
    """Render one line of inline Markdown, escaping every literal character."""
    code_store: list[str] = []

    def stash_code(match: re.Match[str]) -> str:
        code_store.append(match.group(1))
        return _CODE_TOKEN.format(len(code_store) - 1)

    protected = re.sub(r"`([^`\n]+)`", stash_code, text)

    link_store: list[str] = []

    def stash_link(match: re.Match[str]) -> str:
        label, href = match.group(1), match.group(2)
        if not re.match(r"^(https?://|mailto:|#)", href):
            return label
        link_store.append(
            f'<a href="{html.escape(href, quote=True)}">{html.escape(label)}</a>'
        )
        return _LINK_TOKEN.format(len(link_store) - 1)

    protected = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", stash_link, protected)

    math_store: list[str] = []
    if math:

        def stash_math(match: re.Match[str]) -> str:
            math_store.append(match.group(1).strip())
            return _MATH_TOKEN.format(len(math_store) - 1)

        protected = _INLINE_MATH_RE.sub(stash_math, protected)

    escaped = html.escape(protected)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", escaped)
    if citation_href_prefix and max_citation_index > 0:

        def replace_citation(match: re.Match[str]) -> str:
            number = int(match.group(1))
            if 1 <= number <= max_citation_index:
                href = html.escape(f"{citation_href_prefix}{number}", quote=True)
                return f'<a class="citation" href="{href}">[{number}]</a>'
            return match.group(0)

        escaped = _CITATION_RE.sub(replace_citation, escaped)
    for index, code in enumerate(code_store):
        escaped = escaped.replace(
            _CODE_TOKEN.format(index), f"<code>{html.escape(code)}</code>"
        )
    for index, link in enumerate(link_store):
        escaped = escaped.replace(_LINK_TOKEN.format(index), link)
    for index, expression in enumerate(math_store):
        escaped = escaped.replace(
            _MATH_TOKEN.format(index),
            f'<span class="math">{html.escape(expression)}</span>',
        )
    return escaped


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_html(
    header: list[str],
    rows: list[list[str]],
    *,
    math: bool,
    citation_href_prefix: str | None = None,
    max_citation_index: int = 0,
) -> str:
    head = "".join(
        f"<th>{_inline_html(cell, math=math, citation_href_prefix=citation_href_prefix, max_citation_index=max_citation_index)}</th>"
        for cell in header
    )
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{_inline_html(cell, math=math, citation_href_prefix=citation_href_prefix, max_citation_index=max_citation_index)}</td>"
            for cell in row
        )
        + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render_markdown_xhtml(
    markdown: str,
    *,
    math: bool = False,
    citation_href_prefix: str | None = None,
    max_citation_index: int = 0,
) -> str:
    """Convert the supported Markdown subset into semantic XHTML."""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output: list[str] = []
    paragraph: list[str] = []

    def inline(text: str) -> str:
        return _inline_html(
            text,
            math=math,
            citation_href_prefix=citation_href_prefix,
            max_citation_index=max_citation_index,
        )

    def flush_paragraph() -> None:
        if not paragraph:
            return
        text = " ".join(part.strip() for part in paragraph if part.strip())
        paragraph.clear()
        if text:
            output.append(f"<p>{inline(text)}</p>")

    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped:
            flush_paragraph()
            index += 1
            continue

        if math and stripped.startswith("$$"):
            flush_paragraph()
            if len(stripped) > 2 and stripped.endswith("$$"):
                expression = stripped[2:-2].strip()
                index += 1
            else:
                expression_lines: list[str] = []
                index += 1
                while index < len(lines):
                    candidate = lines[index].strip()
                    index += 1
                    if candidate.endswith("$$"):
                        expression_lines.append(candidate[:-2])
                        break
                    expression_lines.append(candidate)
                expression = "\n".join(expression_lines).strip()
            output.append(f'<div class="math-block">{html.escape(expression)}</div>')
            continue

        fence = _FENCE_RE.match(stripped)
        if fence:
            flush_paragraph()
            marker = fence.group(1)
            language = fence.group(2)
            index += 1
            code_lines: list[str] = []
            while index < len(lines):
                candidate = lines[index].strip()
                if candidate and set(candidate) == {marker[0]} and len(candidate) >= 3:
                    index += 1
                    break
                code_lines.append(lines[index])
                index += 1
            class_attr = (
                f' class="language-{html.escape(language, quote=True)}"'
                if language
                else ""
            )
            code = html.escape("\n".join(code_lines))
            output.append(f"<pre><code{class_attr}>{code}</code></pre>")
            continue

        heading = _HEADING_RE.match(stripped)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            output.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            index += 1
            continue

        if (
            stripped.startswith("|")
            and index + 1 < len(lines)
            and _TABLE_SEPARATOR_RE.match(lines[index + 1])
        ):
            flush_paragraph()
            header = _table_cells(stripped)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(_table_cells(lines[index].strip()))
                index += 1
            output.append(
                _table_html(
                    header,
                    rows,
                    math=math,
                    citation_href_prefix=citation_href_prefix,
                    max_citation_index=max_citation_index,
                )
            )
            continue

        list_match = _LIST_RE.match(stripped)
        if list_match:
            flush_paragraph()
            ordered = list_match.group(1)[0].isdigit()
            items: list[str] = []
            while index < len(lines):
                item_match = _LIST_RE.match(lines[index].strip())
                if item_match is None:
                    break
                items.append(f"<li>{inline(item_match.group(2))}</li>")
                index += 1
            tag = "ol" if ordered else "ul"
            output.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            quoted: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quoted.append(lines[index].strip().lstrip(">").strip())
                index += 1
            output.append(f"<blockquote><p>{inline(' '.join(quoted))}</p></blockquote>")
            continue

        paragraph.append(raw)
        index += 1

    flush_paragraph()
    return "\n".join(output)


def _normalize_language(language: str) -> str:
    value = str(language or "").strip().replace("_", "-")
    if len(value) < 2:
        return "zh-CN"
    return value


def _xhtml_document(title: str, body: str) -> str:
    return f"<html><body>{body}</body></html>"


def _build_toc_nodes(chapters: list[CompiledChapter], hrefs: list[str]) -> list[dict]:
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for chapter, href in zip(chapters, hrefs, strict=True):
        level = max(1, int(chapter.level or 1))
        node = {
            "chapter": chapter,
            "href": href,
            "children": [],
        }
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def _toc_entries(nodes: list[dict[str, Any]]) -> list[Any]:
    entries: list[Any] = []
    for node in nodes:
        chapter = node["chapter"]
        if node["children"]:
            entries.append(
                (
                    epub.Section(chapter.display_title),
                    _toc_entries(node["children"]),
                )
            )
        else:
            entries.append(epub.Link(node["href"], chapter.display_title))
    return entries


def export_epub(book: CompiledBook, output_path: str | Path) -> Path:
    """Render ``book`` as a valid EPUB3 archive at ``output_path``."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    epub_book = epub.EpubBook()
    epub_book.set_identifier(f"urn:ty-notebook:book:{book.book_id}")
    epub_book.set_title(book.title)
    epub_book.set_language(_normalize_language(book.language))
    if book.author:
        epub_book.add_author(book.author)

    style = epub.EpubItem(
        uid="style-book",
        file_name="style/book.css",
        media_type="text/css",
        content=render_epub_css(book.options),
    )
    epub_book.add_item(style)

    toc_prefix: list[Any] = []
    spine: list[Any] = []

    if book.options.include_cover:
        cover = epub.EpubHtml(
            title="封面",
            file_name="text/cover.xhtml",
            lang=_normalize_language(book.language),
        )
        cover_body = (
            '<div class="cover">'
            f"<h1>{html.escape(book.title)}</h1>"
            + (f"<p>{html.escape(book.subtitle)}</p>" if book.subtitle else "")
            + (f"<p>{html.escape(book.author or '')}</p>" if book.author else "")
            + "</div>"
        )
        cover.content = _xhtml_document("封面", cover_body)
        cover.add_link(
            href="../style/book.css", rel="stylesheet", **{"type": "text/css"}
        )
        epub_book.add_item(cover)
        spine.append(cover)
        toc_prefix.append(epub.Link("text/cover.xhtml", "封面"))

    citation_mode = str(book.options.citation_mode or "endnotes")
    chapter_items: list[epub.EpubHtml] = []
    chapter_hrefs: list[str] = []
    for index, chapter in enumerate(book.chapters, start=1):
        file_name = f"text/{index:02d}-{safe_slug(chapter.chapter_key)}.xhtml"
        item = epub.EpubHtml(
            title=chapter.display_title,
            file_name=file_name,
            lang=_normalize_language(book.language),
        )
        if citation_mode == "endnotes":
            href_prefix: str | None = "bibliography.xhtml#ref-"
            max_citations = len(book.citations)
        elif citation_mode == "chapter_notes":
            href_prefix = "#chap-ref-"
            max_citations = len(chapter.citations)
        else:
            href_prefix = None
            max_citations = 0
        body = [f"<h1>{html.escape(chapter.display_title)}</h1>"]
        body.append(
            render_markdown_xhtml(
                chapter.content_md,
                citation_href_prefix=href_prefix,
                max_citation_index=max_citations,
            )
        )
        if chapter.note_markdown.strip():
            body.append("<h2>本章注释</h2>")
            for note_idx, line in enumerate(
                chapter.note_markdown.strip().splitlines(), start=1
            ):
                if line.strip():
                    body.append(
                        f'<p class="bibliography-entry" id="chap-ref-{note_idx}">'
                        f"{html.escape(line.strip())}</p>"
                    )
        item.content = _xhtml_document(chapter.display_title, "\n".join(body))
        item.add_link(
            href="../style/book.css", rel="stylesheet", **{"type": "text/css"}
        )
        epub_book.add_item(item)
        chapter_items.append(item)
        chapter_hrefs.append(file_name)

    bibliography_item: epub.EpubHtml | None = None
    if citation_mode == "endnotes" and book.citations:
        bibliography_item = epub.EpubHtml(
            title=book.options.bibliography_title,
            file_name="text/bibliography.xhtml",
            lang=_normalize_language(book.language),
        )
        entries = "".join(
            f'<p class="bibliography-entry" id="ref-{citation.index}">'
            f"{html.escape(bibliography_line(citation))}</p>"
            for citation in book.citations
        )
        bibliography_item.content = _xhtml_document(
            book.options.bibliography_title,
            f"<h1>{html.escape(book.options.bibliography_title)}</h1>{entries}",
        )
        bibliography_item.add_link(
            href="../style/book.css", rel="stylesheet", **{"type": "text/css"}
        )
        epub_book.add_item(bibliography_item)

    toc_nodes = _build_toc_nodes(book.chapters, chapter_hrefs)
    toc: list[Any] = list(toc_prefix)
    toc.extend(_toc_entries(toc_nodes))
    if bibliography_item is not None:
        toc.append(
            epub.Link("text/bibliography.xhtml", book.options.bibliography_title)
        )
    epub_book.toc = toc

    epub_book.add_item(epub.EpubNcx())
    epub_book.add_item(epub.EpubNav())
    spine.extend(chapter_items)
    if bibliography_item is not None:
        spine.append(bibliography_item)
    epub_book.spine = ["nav", *spine]

    epub.write_epub(str(target), epub_book)
    return target


__all__ = [
    "export_epub",
    "render_markdown_xhtml",
]
