"""Print-ready PDF exporter backed by offline Chromium rendering (M4-2b).

The page HTML is fully self-contained: the local KaTeX stylesheet is inlined
when available and every external ``http(s)`` request is aborted at the
Playwright route layer, so a malicious image URL inside a manuscript can never
trigger SSRF and a disconnected machine still renders formulas.
"""

from __future__ import annotations

import html
import os
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from app.config import BASE_DIR
from app.services.writing.exporter.citation_resolver import bibliography_line
from app.services.writing.exporter.epub_exporter import render_markdown_xhtml
from app.services.writing.exporter.models import CompiledBook, ExportOptions

_PAGE_SIZE_CSS: dict[str, str] = {
    "A4": "A4",
    "B5": "B5",
    "6x9in": "6in 9in",
}

_PRINT_CSS = """\
@page {
  size: __PAGE_SIZE__;
  margin: 20mm 18mm 22mm;
  @top-center {
    content: string(book-title);
    font-size: 9pt;
    color: #666;
  }
  @top-right {
    content: string(chapter-title);
    font-size: 9pt;
    color: #666;
  }
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-size: 9pt;
    color: #555;
  }
}
body {
  font-family: "Noto Serif SC", Georgia, serif;
  font-size: 11pt;
  line-height: 1.75;
  color: #1f1f1f;
}
h1 {
  string-set: chapter-title content();
  break-after: avoid;
}
h1, h2, h3, h4 {
  font-family: "Noto Sans SC", "Helvetica Neue", sans-serif;
}
.cover {
  break-after: page;
  text-align: center;
  padding-top: 32%;
}
.cover h1 {
  font-size: 26pt;
  string-set: book-title content();
}
.cover .subtitle { font-size: 13pt; color: #444; }
.cover .author { margin-top: 2em; font-size: 12pt; }
nav.toc { break-after: page; }
nav.toc ol { list-style: none; padding-left: 0; }
nav.toc li { margin: 0.25em 0; }
nav.toc li.level-2 { padding-left: 1.4em; }
nav.toc li.level-3 { padding-left: 2.8em; }
section.chapter { break-before: page; }
section.chapter h1 { font-size: 18pt; margin-bottom: 0.6em; }
section.bibliography { break-before: page; }
.bibliography-entry { text-indent: -1.6em; padding-left: 1.6em; }
pre {
  background: #f6f1e7;
  border-radius: 4px;
  padding: 0.7em;
  white-space: pre-wrap;
}
code { font-family: "JetBrains Mono", "Consolas", monospace; font-size: 0.92em; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; }
th, td { border: 1px solid #d8cfc0; padding: 0.35em 0.55em; text-align: left; }
blockquote { border-left: 3px solid #c9b89a; margin-left: 0; padding-left: 1em; color: #555; }
.math { font-family: "KaTeX_Main", "Latin Modern Math", serif; font-style: italic; }
.math-block {
  font-family: "KaTeX_Main", "Latin Modern Math", serif;
  text-align: center;
  margin: 1.1em 0;
  font-style: italic;
}
a.citation { text-decoration: none; vertical-align: super; font-size: 0.75em; }
"""

_FOOTER_TEMPLATE = """\
<div style="font-size:8px;width:100%;text-align:center;color:#666;">
  <span class="pageNumber"></span> / <span class="totalPages"></span>
</div>"""

_HEADER_TEMPLATE = """\
<div style="font-size:8px;width:100%;text-align:right;color:#888;padding-right:12mm;">
  ty-notebook
</div>"""


def resolve_katex_css() -> str | None:
    """Return the locally installed KaTeX stylesheet, if any."""
    candidates: list[Path] = []
    override = os.getenv("WRITING_KATEX_CSS_PATH", "").strip()
    if override:
        candidates.append(Path(override))
    candidates.append(
        Path(BASE_DIR).parent
        / "ty_web"
        / "node_modules"
        / "katex"
        / "dist"
        / "katex.min.css"
    )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        except OSError:
            continue
    return None


def _toc_html(book: CompiledBook) -> str:
    items = "".join(
        f'<li class="level-{min(3, max(1, int(chapter.level or 1)))}">'
        f"{html.escape(chapter.display_title)}</li>"
        for chapter in book.chapters
    )
    return f'<nav class="toc"><h1>目录</h1><ol>{items}</ol></nav>'


def build_print_html(
    book: CompiledBook,
    options: ExportOptions | None = None,
    *,
    katex_css_inline: str | None = None,
) -> str:
    """Build the complete, network-free HTML document printed to PDF."""
    export_options = options or book.options
    page_size = _PAGE_SIZE_CSS.get(str(export_options.pdf_page_size), "A4")
    css = _PRINT_CSS.replace("__PAGE_SIZE__", page_size)
    stylesheet = katex_css_inline
    if stylesheet is None:
        stylesheet = resolve_katex_css()
    if stylesheet:
        css = f"{css}\n{stylesheet}"

    parts: list[str] = []
    if export_options.include_cover:
        cover: list[str] = [
            '<section class="cover">',
            f"<h1>{html.escape(book.title)}</h1>",
        ]
        if book.subtitle:
            cover.append(f'<p class="subtitle">{html.escape(book.subtitle)}</p>')
        if book.author:
            cover.append(f'<p class="author">{html.escape(book.author)}</p>')
        cover.append("</section>")
        parts.append("\n".join(cover))

    if export_options.include_toc:
        parts.append(_toc_html(book))

    for index, chapter in enumerate(book.chapters, start=1):
        block = [
            f'<section class="chapter" id="chapter-{index}">',
            f"<h1>{html.escape(chapter.display_title)}</h1>",
            render_markdown_xhtml(chapter.content_md, math=True),
        ]
        if chapter.note_markdown.strip():
            block.append("<h2>本章注释</h2>")
            block.append(render_markdown_xhtml(chapter.note_markdown, math=True))
        block.append("</section>")
        parts.append("\n".join(block))

    if book.citations:
        entries = "".join(
            f'<p class="bibliography-entry" id="ref-{citation.index}">'
            f"{html.escape(bibliography_line(citation))}</p>"
            for citation in book.citations
        )
        parts.append(
            '<section class="bibliography">'
            f"<h1>{html.escape(export_options.bibliography_title)}</h1>"
            f"{entries}</section>"
        )

    lang = html.escape(str(book.language or "zh-CN"), quote=True)
    return (
        "<!doctype html>\n"
        f'<html lang="{lang}"><head><meta charset="utf-8" />'
        f"<title>{html.escape(book.title)}</title>"
        f"<style>{css}</style></head><body>" + "\n".join(parts) + "</body></html>"
    )


async def _guard_route(route: Any) -> None:
    """Abort every network/file request; allow only inline ``data:`` assets."""
    url = str(route.request.url)
    if url.startswith(("http://", "https://", "file://", "//")):
        await route.abort()
        return
    await route.continue_()


async def export_pdf(
    book: CompiledBook,
    output_path: str | Path,
    options: ExportOptions | None = None,
    *,
    katex_css_inline: str | None = None,
) -> Path:
    """Render ``book`` to ``output_path`` with a single short-lived Chromium."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    document = build_print_html(book, options, katex_css_inline=katex_css_inline)

    playwright = await async_playwright().start()
    browser: Any = None
    context: Any = None
    try:
        browser = await playwright.chromium.launch()
        context = await browser.new_context()
        page = await context.new_page()
        await page.route("**/*", _guard_route)
        await page.set_content(document, wait_until="load")
        await page.pdf(
            path=str(target),
            print_background=True,
            display_header_footer=True,
            prefer_css_page_size=True,
            header_template=_HEADER_TEMPLATE,
            footer_template=_FOOTER_TEMPLATE,
            margin={"top": "20mm", "bottom": "22mm", "left": "18mm", "right": "18mm"},
        )
    finally:
        if context is not None:
            await context.close()
        if browser is not None:
            await browser.close()
        await playwright.stop()
    return target


__all__ = [
    "build_print_html",
    "export_pdf",
    "resolve_katex_css",
]
