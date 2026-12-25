"""Print-ready PDF exporter backed by offline Chromium rendering (M4-2b).

The page HTML is fully self-contained: the local KaTeX stylesheet is inlined
when available and every external ``http(s)`` request is aborted at the
Playwright route layer, so a malicious image URL inside a manuscript can never
trigger SSRF and a disconnected machine still renders formulas.
"""

from __future__ import annotations

import base64
import html
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from app.config import BASE_DIR
from app.services.writing.exporter.citation_resolver import bibliography_line
from app.services.writing.exporter.epub_exporter import render_markdown_xhtml
from app.services.writing.exporter.models import CompiledBook, ExportOptions
from app.services.writing.exporter.templates import (
    render_pdf_css,
    render_pdf_footer_template,
    render_pdf_header_template,
)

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


_FONT_URL_RE = re.compile(r"url\((['\"]?)fonts/([^)'\"]+)\1\)")
_FONT_MEDIA_TYPES = {
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
}
_KATEX_RENDER_SCRIPT = """\
(function () {
  if (typeof katex === "undefined") { return; }
  var nodes = document.querySelectorAll(".math, .math-block");
  for (var i = 0; i < nodes.length; i += 1) {
    var node = nodes[i];
    var displayMode = node.classList.contains("math-block");
    try {
      katex.render(node.textContent || "", node, {
        displayMode: displayMode,
        throwOnError: false,
        strict: false
      });
    } catch (_err) {}
  }
})();
"""


def _katex_dist_dirs() -> list[Path]:
    dirs: list[Path] = []
    override = os.getenv("WRITING_KATEX_CSS_PATH", "").strip()
    if override:
        dirs.append(Path(override).parent)
    dirs.append(Path(BASE_DIR).parent / "ty_web" / "node_modules" / "katex" / "dist")
    return dirs


def _inline_katex_fonts(css: str, dist_dir: Path) -> str:
    fonts_dir = (dist_dir / "fonts").resolve()
    if not fonts_dir.is_dir():
        return css

    def replace(match: re.Match[str]) -> str:
        rel_name = Path(match.group(2)).name
        candidate = (fonts_dir / rel_name).resolve()
        try:
            candidate.relative_to(fonts_dir)
        except ValueError:
            return match.group(0)
        media = _FONT_MEDIA_TYPES.get(candidate.suffix.lower())
        if not media or not candidate.is_file():
            return match.group(0)
        try:
            encoded = base64.b64encode(candidate.read_bytes()).decode("ascii")
        except OSError:
            return match.group(0)
        return f'url("data:{media};base64,{encoded}")'

    return _FONT_URL_RE.sub(replace, css)


def resolve_katex_css() -> str | None:
    """Return the locally installed KaTeX stylesheet (with inlined fonts), if any."""
    for dist_dir in _katex_dist_dirs():
        candidate = dist_dir / "katex.min.css"
        try:
            if candidate.is_file():
                return _inline_katex_fonts(
                    candidate.read_text(encoding="utf-8"), dist_dir
                )
        except OSError:
            continue
    return None


def resolve_katex_js() -> str | None:
    """Return the locally installed KaTeX runtime script, if any."""
    for dist_dir in _katex_dist_dirs():
        candidate = dist_dir / "katex.min.js"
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
    katex_js_inline: str | None = None,
) -> str:
    """Build the complete, network-free HTML document printed to PDF."""
    export_options = options or book.options
    citation_mode = str(export_options.citation_mode or "endnotes")
    css = render_pdf_css(export_options)
    stylesheet = katex_css_inline
    if stylesheet is None:
        stylesheet = resolve_katex_css()
    if stylesheet:
        css = f"{css}\n{stylesheet}"
    katex_js = katex_js_inline
    if katex_js is None and katex_css_inline is None:
        katex_js = resolve_katex_js()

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
        if citation_mode == "endnotes":
            href_prefix: str | None = "#ref-"
            max_citations = len(book.citations)
        elif citation_mode == "chapter_notes":
            href_prefix = f"#chap-{index}-ref-"
            max_citations = len(chapter.citations)
        else:
            href_prefix = None
            max_citations = 0
        block = [
            f'<section class="chapter" id="chapter-{index}">',
            f"<h1>{html.escape(chapter.display_title)}</h1>",
            render_markdown_xhtml(
                chapter.content_md,
                math=True,
                citation_href_prefix=href_prefix,
                max_citation_index=max_citations,
            ),
        ]
        if chapter.note_markdown.strip():
            block.append("<h2>本章注释</h2>")
            for note_idx, line in enumerate(
                chapter.note_markdown.strip().splitlines(), start=1
            ):
                if line.strip():
                    block.append(
                        f'<p class="bibliography-entry" id="chap-{index}-ref-{note_idx}">'
                        f"{html.escape(line.strip())}</p>"
                    )
        block.append("</section>")
        parts.append("\n".join(block))

    if citation_mode == "endnotes" and book.citations:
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

    scripts = ""
    if katex_js:
        safe_katex_js = katex_js.replace("</script", "<\\/script")
        scripts = (
            f"<script>{safe_katex_js}</script><script>{_KATEX_RENDER_SCRIPT}</script>"
        )

    lang = html.escape(str(book.language or "zh-CN"), quote=True)
    return (
        "<!doctype html>\n"
        f'<html lang="{lang}"><head><meta charset="utf-8" />'
        f"<title>{html.escape(book.title)}</title>"
        f"<style>{css}</style></head><body>"
        + "\n".join(parts)
        + scripts
        + "</body></html>"
    )


async def _guard_route(route: Any) -> None:
    """Abort every network/file request; allow only inline ``data:`` assets."""
    url = str(route.request.url)
    if url.startswith(("http://", "https://", "file://", "//")):
        await route.abort()
        return
    await route.continue_()


@dataclass(frozen=True, slots=True)
class PdfBrowserTarget:
    """Resolved Chromium-compatible browser executable for offline PDF export."""

    provider: str
    executable_path: str | None


def _system_browser_candidates(
    platform_name: str | None = None,
) -> list[tuple[str, str]]:
    """Return ordered (provider, path) candidates for system Edge/Chrome/Chromium."""
    plat = platform_name or sys.platform
    candidates: list[tuple[str, str]] = []

    if plat == "win32":
        prog_x86 = os.getenv("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        prog = os.getenv("PROGRAMFILES", r"C:\Program Files")
        local_app = os.getenv("LOCALAPPDATA", "")
        raw_paths: list[tuple[str, str]] = [
            ("edge", str(Path(prog_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe")),
            ("edge", str(Path(prog) / "Microsoft" / "Edge" / "Application" / "msedge.exe")),
            ("chrome", str(Path(prog) / "Google" / "Chrome" / "Application" / "chrome.exe")),
            ("chrome", str(Path(prog_x86) / "Google" / "Chrome" / "Application" / "chrome.exe")),
        ]
        if local_app:
            raw_paths.extend(
                [
                    ("edge", str(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe")),
                    ("chrome", str(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")),
                ]
            )
        for provider, exe in raw_paths:
            candidates.append((provider, exe))
        for provider, binary in (("edge", "msedge"), ("chrome", "chrome")):
            found = shutil.which(binary)
            if found:
                candidates.append((provider, found))
    elif plat == "darwin":
        candidates.extend(
            [
                ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                ("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                ("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ]
        )
    else:
        for provider, binary in (
            ("chrome", "google-chrome"),
            ("chrome", "google-chrome-stable"),
            ("edge", "microsoft-edge"),
            ("edge", "microsoft-edge-stable"),
            ("chromium", "chromium"),
            ("chromium", "chromium-browser"),
        ):
            found = shutil.which(binary)
            if found:
                candidates.append((provider, found))

    return candidates


def _playwright_bundled_executable() -> str | None:
    """Return Playwright's installed Chromium binary if present on disk."""
    try:
        from playwright._impl._driver import compute_driver_executable  # noqa: F401
    except Exception:
        return None
    cache_roots: list[Path] = []
    custom_root = os.getenv("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom_root and custom_root != "0":
        cache_roots.append(Path(custom_root))
    else:
        if sys.platform == "win32":
            local_app = os.getenv("LOCALAPPDATA", "")
            if local_app:
                cache_roots.append(Path(local_app) / "ms-playwright")
        elif sys.platform == "darwin":
            cache_roots.append(Path.home() / "Library" / "Caches" / "ms-playwright")
        else:
            cache_roots.append(Path.home() / ".cache" / "ms-playwright")

    exe_patterns = (
        ("chromium-*", "chrome-win/chrome.exe"),
        ("chromium-*", "chrome-win64/chrome.exe"),
        ("chromium_headless_shell-*", "chrome-win/headless_shell.exe"),
        ("chromium-*", "chrome-mac/Chromium.app/Contents/MacOS/Chromium"),
        ("chromium-*", "chrome-linux/chrome"),
    )
    for root in cache_roots:
        if not root.is_dir():
            continue
        for dir_glob, rel_exe in exe_patterns:
            for match_dir in sorted(root.glob(dir_glob), reverse=True):
                candidate = match_dir / rel_exe
                if candidate.is_file():
                    return str(candidate)
    return None


def resolve_pdf_browser_target() -> PdfBrowserTarget | None:
    """Resolve an available Chromium/Edge browser for offline PDF export."""
    for env_name in ("TY_PDF_BROWSER_PATH", "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"):
        explicit = os.getenv(env_name, "").strip()
        if explicit and Path(explicit).is_file():
            return PdfBrowserTarget(provider="env", executable_path=explicit)

    for provider, exe_path in _system_browser_candidates():
        if exe_path and Path(exe_path).is_file():
            return PdfBrowserTarget(provider=provider, executable_path=exe_path)

    bundled = _playwright_bundled_executable()
    if bundled and Path(bundled).is_file():
        return PdfBrowserTarget(provider="playwright", executable_path=bundled)

    return None


async def export_pdf(
    book: CompiledBook,
    output_path: str | Path,
    options: ExportOptions | None = None,
    *,
    katex_css_inline: str | None = None,
) -> Path:
    """Render ``book`` to ``output_path`` with a single short-lived Chromium."""
    browser_target = resolve_pdf_browser_target()
    if browser_target is None:
        raise RuntimeError(
            "未检测到可用的 Edge / Chrome 浏览器，暂无法导出 PDF。请安装 Edge 或 Chrome，或选择导出 EPUB / DOCX / Markdown。"
        )

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    export_options = options or book.options
    document = build_print_html(book, export_options, katex_css_inline=katex_css_inline)

    playwright = await async_playwright().start()
    browser: Any = None
    context: Any = None
    try:
        launch_kwargs: dict[str, Any] = {}
        if browser_target.executable_path:
            launch_kwargs["executable_path"] = browser_target.executable_path
        browser = await playwright.chromium.launch(**launch_kwargs)
        context = await browser.new_context()
        page = await context.new_page()
        await page.route("**/*", _guard_route)
        await page.set_content(document, wait_until="load")
        await page.pdf(
            path=str(target),
            print_background=True,
            display_header_footer=True,
            prefer_css_page_size=True,
            header_template=render_pdf_header_template(export_options, book.title),
            footer_template=render_pdf_footer_template(export_options),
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
    "PdfBrowserTarget",
    "build_print_html",
    "export_pdf",
    "resolve_katex_css",
    "resolve_katex_js",
    "resolve_pdf_browser_target",
]
