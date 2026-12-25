"""Dual-mode offline export templates and safe CSS generators (v0.7.0 M3).

All templates rely exclusively on local/system font stacks — zero external
``http(s)://`` URLs, ``@import`` directives, or raw user CSS injection.
"""

from __future__ import annotations

import html
import re
from typing import Any

from app.services.writing.exporter.models import (
    CHAPTER_HEADING_STYLES,
    EXPORT_FONT_FAMILIES,
    EXPORT_FOOTER_STYLES,
    EXPORT_TEMPLATES,
    MAX_FONT_SIZE_PT,
    MAX_LINE_HEIGHT,
    MIN_FONT_SIZE_PT,
    MIN_LINE_HEIGHT,
    PDF_PAGE_SIZES,
    ExportOptions,
)

_PAGE_SIZE_CSS: dict[str, str] = {
    "A4": "A4",
    "B5": "B5",
    "6x9in": "6in 9in",
}

_FONT_STACKS: dict[str, str] = {
    "serif_sc": '"Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", Georgia, serif',
    "sans_sc": '"Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", "Helvetica Neue", sans-serif',
    "academic_cn": '"Songti SC", "STSong", "Noto Serif SC", "Times New Roman", Georgia, serif',
}

_HEADING_STACKS: dict[str, str] = {
    "serif_sc": '"Noto Sans SC", "Source Han Sans SC", "Helvetica Neue", sans-serif',
    "sans_sc": '"Noto Sans SC", "Source Han Sans SC", "PingFang SC", sans-serif',
    "academic_cn": '"STHeiti", "Noto Sans SC", "SimHei", Georgia, serif',
}

EXPORT_TEMPLATE_SPECS: dict[str, dict[str, Any]] = {
    "classic_book": {
        "name": "经典出版书稿",
        "recommended_for": ("nonfiction",),
        "margin": "22mm 19mm 24mm",
        "text_color": "#1f1f1f",
        "muted_color": "#5c564c",
        "accent_color": "#8c6d46",
        "code_bg": "#f6f1e7",
        "border_color": "#d8cfc0",
        "paragraph_indent": "0",
        "paragraph_spacing": "0.75em",
        "default_font_family": "serif_sc",
        "default_font_size_pt": 11.0,
        "default_line_height": 1.75,
        "default_footer_style": "page_of_total",
        "default_chapter_heading_style": "standard",
    },
    "academic_monograph": {
        "name": "学术专著 / 论文",
        "recommended_for": ("academic",),
        "margin": "25mm 22mm 25mm",
        "text_color": "#111111",
        "muted_color": "#4b5563",
        "accent_color": "#1e3a5f",
        "code_bg": "#f3f4f6",
        "border_color": "#cbd5e1",
        "paragraph_indent": "2em",
        "paragraph_spacing": "0.55em",
        "default_font_family": "academic_cn",
        "default_font_size_pt": 10.5,
        "default_line_height": 1.65,
        "default_footer_style": "page_of_total",
        "default_chapter_heading_style": "centered",
    },
    "technical_manual": {
        "name": "技术手册 / 文档",
        "recommended_for": ("technical",),
        "margin": "18mm 16mm 20mm",
        "text_color": "#18181b",
        "muted_color": "#52525b",
        "accent_color": "#0f766e",
        "code_bg": "#f4f4f5",
        "border_color": "#d4d4d8",
        "paragraph_indent": "0",
        "paragraph_spacing": "0.7em",
        "default_font_family": "sans_sc",
        "default_font_size_pt": 10.5,
        "default_line_height": 1.68,
        "default_footer_style": "page_of_total",
        "default_chapter_heading_style": "standard",
    },
    "warm_fiction": {
        "name": "暖纸小说 / 文学",
        "recommended_for": ("fiction",),
        "margin": "23mm 21mm 24mm",
        "text_color": "#2b241d",
        "muted_color": "#6b5d4f",
        "accent_color": "#9a6b3f",
        "code_bg": "#f7f1e5",
        "border_color": "#e0d2be",
        "paragraph_indent": "2em",
        "paragraph_spacing": "0.55em",
        "default_font_family": "serif_sc",
        "default_font_size_pt": 11.5,
        "default_line_height": 1.85,
        "default_footer_style": "page_number",
        "default_chapter_heading_style": "ornamental",
    },
    "minimal_report": {
        "name": "极简研报 / 白皮书",
        "recommended_for": (),
        "margin": "18mm 18mm 20mm",
        "text_color": "#111827",
        "muted_color": "#6b7280",
        "accent_color": "#374151",
        "code_bg": "#f9fafb",
        "border_color": "#e5e7eb",
        "paragraph_indent": "0",
        "paragraph_spacing": "0.75em",
        "default_font_family": "sans_sc",
        "default_font_size_pt": 10.5,
        "default_line_height": 1.65,
        "default_footer_style": "page_of_total",
        "default_chapter_heading_style": "standard",
    },
}

_BOOK_TYPE_RECOMMENDATIONS: dict[str, str] = {
    "academic": "academic_monograph",
    "technical": "technical_manual",
    "fiction": "warm_fiction",
    "nonfiction": "classic_book",
}

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]+")
_DISALLOWED_URL_RE = re.compile(
    r"(?:https?://\S*|@import\b|url\s*\([^)]*\)|</?script\b[^>]*>)",
    re.IGNORECASE,
)
_UNSAFE_CSS_CHARS_RE = re.compile(r'["\'\\<>{};]|/\*|\*/')


def recommended_template_for_book_type(book_type: str | None) -> str:
    """Return the default recommended export template for ``book_type``."""
    key = str(book_type or "nonfiction").strip().lower()
    return _BOOK_TYPE_RECOMMENDATIONS.get(key, "classic_book")


def sanitize_header_text(raw: Any) -> str:
    """Strip unsafe CSS/HTML tokens and control characters from header text."""
    if raw is None:
        return ""
    text = _CONTROL_CHAR_RE.sub(" ", str(raw))
    text = _DISALLOWED_URL_RE.sub("", text)
    text = _UNSAFE_CSS_CHARS_RE.sub("", text)
    text = " ".join(text.split()).strip()
    return text[:120]


def _css_string(text: str) -> str:
    cleaned = sanitize_header_text(text)
    escaped = cleaned.replace("\\", "").replace('"', "")
    return f'"{escaped}"'


def _format_number(value: float) -> str:
    return f"{round(float(value), 2):g}"


def normalize_export_preset(
    raw: dict[str, Any] | None,
    *,
    strict: bool = False,
    book_type: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize an ``export_preset`` dictionary."""
    data = raw if isinstance(raw, dict) else {}
    if raw is not None and not isinstance(raw, dict):
        if strict:
            raise ValueError("export_preset must be an object")
        data = {}

    default_tpl = recommended_template_for_book_type(book_type)
    raw_tpl = data.get("template_id")
    if raw_tpl is None or str(raw_tpl).strip() == "":
        template_id = default_tpl
    else:
        template_id = str(raw_tpl).strip()
        if template_id not in EXPORT_TEMPLATES:
            if strict:
                raise ValueError(f"Unknown export template_id: {template_id!r}")
            template_id = default_tpl

    spec = EXPORT_TEMPLATE_SPECS[template_id]

    raw_font = data.get("font_family")
    if raw_font is None or str(raw_font).strip() == "":
        font_family = str(spec["default_font_family"])
    else:
        font_family = str(raw_font).strip()
        if font_family not in EXPORT_FONT_FAMILIES:
            if strict:
                raise ValueError(f"Unknown export font_family: {font_family!r}")
            font_family = str(spec["default_font_family"])

    raw_size = data.get("font_size_pt")
    if raw_size is None or raw_size == "":
        font_size_pt = float(spec["default_font_size_pt"])
    else:
        try:
            font_size_pt = float(raw_size)
        except (TypeError, ValueError) as exc:
            if strict:
                raise ValueError("font_size_pt must be a number") from exc
            font_size_pt = float(spec["default_font_size_pt"])
        if not (MIN_FONT_SIZE_PT <= font_size_pt <= MAX_FONT_SIZE_PT):
            if strict:
                raise ValueError(
                    f"font_size_pt must be between {MIN_FONT_SIZE_PT} and {MAX_FONT_SIZE_PT}"
                )
            font_size_pt = min(MAX_FONT_SIZE_PT, max(MIN_FONT_SIZE_PT, font_size_pt))

    raw_lh = data.get("line_height")
    if raw_lh is None or raw_lh == "":
        line_height = float(spec["default_line_height"])
    else:
        try:
            line_height = float(raw_lh)
        except (TypeError, ValueError) as exc:
            if strict:
                raise ValueError("line_height must be a number") from exc
            line_height = float(spec["default_line_height"])
        if not (MIN_LINE_HEIGHT <= line_height <= MAX_LINE_HEIGHT):
            if strict:
                raise ValueError(
                    f"line_height must be between {MIN_LINE_HEIGHT} and {MAX_LINE_HEIGHT}"
                )
            line_height = min(MAX_LINE_HEIGHT, max(MIN_LINE_HEIGHT, line_height))

    raw_footer = data.get("footer_style")
    if raw_footer is None or str(raw_footer).strip() == "":
        footer_style = str(spec["default_footer_style"])
    else:
        footer_style = str(raw_footer).strip()
        if footer_style not in EXPORT_FOOTER_STYLES:
            if strict:
                raise ValueError(f"Unknown footer_style: {footer_style!r}")
            footer_style = str(spec["default_footer_style"])

    raw_heading = data.get("chapter_heading_style")
    if raw_heading is None or str(raw_heading).strip() == "":
        chapter_heading_style = str(spec["default_chapter_heading_style"])
    else:
        chapter_heading_style = str(raw_heading).strip()
        if chapter_heading_style not in CHAPTER_HEADING_STYLES:
            if strict:
                raise ValueError(
                    f"Unknown chapter_heading_style: {chapter_heading_style!r}"
                )
            chapter_heading_style = str(spec["default_chapter_heading_style"])

    header_text = sanitize_header_text(data.get("header_text")) or None

    normalized: dict[str, Any] = {
        "template_id": template_id,
        "font_family": font_family,
        "font_size_pt": round(font_size_pt, 2),
        "line_height": round(line_height, 2),
        "header_text": header_text,
        "footer_style": footer_style,
        "chapter_heading_style": chapter_heading_style,
    }

    raw_page_size = data.get("pdf_page_size")
    if raw_page_size is not None and str(raw_page_size).strip() != "":
        page_size = str(raw_page_size).strip()
        if page_size not in PDF_PAGE_SIZES:
            if strict:
                raise ValueError(f"Unknown pdf_page_size: {page_size!r}")
        else:
            normalized["pdf_page_size"] = page_size

    return normalized


def options_from_preset(
    raw: dict[str, Any] | None,
    *,
    base: ExportOptions | None = None,
    book_type: str | None = None,
) -> ExportOptions:
    """Build an ``ExportOptions`` instance merged with a saved or ad-hoc preset."""
    preset = normalize_export_preset(raw, strict=False, book_type=book_type)
    source = base or ExportOptions()
    return ExportOptions(
        include_statuses=source.include_statuses,
        auto_number_chapters=source.auto_number_chapters,
        normalize_typography=source.normalize_typography,
        normalize_punctuation=source.normalize_punctuation,
        citation_mode=source.citation_mode,
        pdf_page_size=preset.get("pdf_page_size", source.pdf_page_size),  # type: ignore[arg-type]
        include_cover=source.include_cover,
        include_toc=source.include_toc,
        bibliography_title=source.bibliography_title,
        create_export_snapshot=source.create_export_snapshot,
        template_id=preset["template_id"],  # type: ignore[arg-type]
        font_family=preset["font_family"],  # type: ignore[arg-type]
        font_size_pt=float(preset["font_size_pt"]),
        line_height=float(preset["line_height"]),
        header_text=preset["header_text"],
        footer_style=preset["footer_style"],  # type: ignore[arg-type]
        chapter_heading_style=preset["chapter_heading_style"],  # type: ignore[arg-type]
    )


def _heading_style_css(style: str, accent_color: str) -> str:
    if style == "centered":
        return (
            "section.chapter h1, body > h1 { "
            "text-align: center; margin-top: 1.4em; margin-bottom: 1em; "
            f"border-bottom: 1px solid {accent_color}; padding-bottom: 0.45em; }}"
        )
    if style == "ornamental":
        return (
            "section.chapter h1, body > h1 { "
            "text-align: center; letter-spacing: 0.08em; margin-top: 1.6em; margin-bottom: 1.2em; }\n"
            "section.chapter h1::after, body > h1::after { "
            f'content: "— ✦ —"; display: block; font-size: 0.55em; color: {accent_color}; margin-top: 0.45em; }}'
        )
    return (
        "section.chapter h1, body > h1 { "
        "text-align: left; margin-top: 1.1em; margin-bottom: 0.65em; "
        f"border-left: 3px solid {accent_color}; padding-left: 0.55em; }}"
    )


def render_pdf_css(options: ExportOptions) -> str:
    """Generate a self-contained, offline print CSS stylesheet for PDF export."""
    preset = normalize_export_preset(
        {
            "template_id": options.template_id,
            "font_family": options.font_family,
            "font_size_pt": options.font_size_pt,
            "line_height": options.line_height,
            "header_text": options.header_text,
            "footer_style": options.footer_style,
            "chapter_heading_style": options.chapter_heading_style,
        },
        strict=False,
    )
    spec = EXPORT_TEMPLATE_SPECS[preset["template_id"]]
    page_size = _PAGE_SIZE_CSS.get(str(options.pdf_page_size), "A4")
    body_font = _FONT_STACKS[preset["font_family"]]
    heading_font = _HEADING_STACKS[preset["font_family"]]
    size_pt = _format_number(preset["font_size_pt"])
    line_height = _format_number(preset["line_height"])
    header_content = (
        _css_string(preset["header_text"])
        if preset["header_text"]
        else "string(book-title)"
    )
    footer_style = preset["footer_style"]
    if footer_style == "none":
        footer_content = '""'
    elif footer_style == "page_number":
        footer_content = "counter(page)"
    else:
        footer_content = 'counter(page) " / " counter(pages)'

    heading_css = _heading_style_css(
        preset["chapter_heading_style"], spec["accent_color"]
    )

    return f"""\
@page {{
  size: {page_size};
  margin: {spec["margin"]};
  @top-center {{
    content: {header_content};
    font-size: 9pt;
    color: {spec["muted_color"]};
  }}
  @top-right {{
    content: string(chapter-title);
    font-size: 9pt;
    color: {spec["muted_color"]};
  }}
  @bottom-center {{
    content: {footer_content};
    font-size: 9pt;
    color: {spec["muted_color"]};
  }}
}}
body {{
  font-family: {body_font};
  font-size: {size_pt}pt;
  line-height: {line_height};
  color: {spec["text_color"]};
}}
p {{
  text-indent: {spec["paragraph_indent"]};
  margin: 0 0 {spec["paragraph_spacing"]};
}}
h1 {{
  string-set: chapter-title content();
  break-after: avoid;
}}
h1, h2, h3, h4 {{
  font-family: {heading_font};
  color: {spec["text_color"]};
}}
{heading_css}
.cover {{
  break-after: page;
  text-align: center;
  padding-top: 32%;
}}
.cover h1 {{
  font-size: 26pt;
  string-set: book-title content();
  border: none;
  padding: 0;
}}
.cover .subtitle {{ font-size: 13pt; color: {spec["muted_color"]}; text-indent: 0; }}
.cover .author {{ margin-top: 2em; font-size: 12pt; text-indent: 0; }}
nav.toc {{ break-after: page; }}
nav.toc ol {{ list-style: none; padding-left: 0; }}
nav.toc li {{ margin: 0.25em 0; }}
nav.toc li.level-2 {{ padding-left: 1.4em; }}
nav.toc li.level-3 {{ padding-left: 2.8em; }}
section.chapter {{ break-before: page; }}
section.chapter h1 {{ font-size: 18pt; }}
section.bibliography {{ break-before: page; }}
.bibliography-entry {{ text-indent: -1.6em; padding-left: 1.6em; }}
pre {{
  background: {spec["code_bg"]};
  border-radius: 4px;
  padding: 0.7em;
  white-space: pre-wrap;
}}
code {{ font-family: "JetBrains Mono", "Consolas", monospace; font-size: 0.92em; }}
table {{ border-collapse: collapse; width: 100%; margin: 1em 0; }}
th, td {{ border: 1px solid {spec["border_color"]}; padding: 0.35em 0.55em; text-align: left; }}
blockquote {{ border-left: 3px solid {spec["accent_color"]}; margin-left: 0; padding-left: 1em; color: {spec["muted_color"]}; }}
blockquote p {{ text-indent: 0; }}
.math {{ font-family: "KaTeX_Main", "Latin Modern Math", serif; font-style: italic; }}
.math-block {{
  font-family: "KaTeX_Main", "Latin Modern Math", serif;
  text-align: center;
  margin: 1.1em 0;
  font-style: italic;
}}
a.citation {{ text-decoration: none; vertical-align: super; font-size: 0.75em; color: {spec["accent_color"]}; }}
"""


def render_epub_css(options: ExportOptions) -> str:
    """Generate a self-contained, offline EPUB3 stylesheet."""
    preset = normalize_export_preset(
        {
            "template_id": options.template_id,
            "font_family": options.font_family,
            "font_size_pt": options.font_size_pt,
            "line_height": options.line_height,
            "header_text": options.header_text,
            "footer_style": options.footer_style,
            "chapter_heading_style": options.chapter_heading_style,
        },
        strict=False,
    )
    spec = EXPORT_TEMPLATE_SPECS[preset["template_id"]]
    body_font = _FONT_STACKS[preset["font_family"]]
    heading_font = _HEADING_STACKS[preset["font_family"]]
    size_pt = _format_number(preset["font_size_pt"])
    line_height = _format_number(preset["line_height"])
    heading_css = _heading_style_css(
        preset["chapter_heading_style"], spec["accent_color"]
    )

    return f"""\
body {{
  font-family: {body_font};
  font-size: {size_pt}pt;
  line-height: {line_height};
  color: {spec["text_color"]};
  margin: 0 1.1em;
}}
p {{
  text-indent: {spec["paragraph_indent"]};
  margin: 0 0 {spec["paragraph_spacing"]};
}}
h1, h2, h3, h4 {{
  font-family: {heading_font};
  line-height: 1.35;
  color: {spec["text_color"]};
}}
{heading_css}
pre {{
  background: {spec["code_bg"]};
  border-radius: 4px;
  padding: 0.8em;
  overflow-x: auto;
  white-space: pre-wrap;
}}
code {{ font-family: "JetBrains Mono", "Consolas", monospace; font-size: 0.92em; }}
table {{ border-collapse: collapse; width: 100%; margin: 1em 0; }}
th, td {{ border: 1px solid {spec["border_color"]}; padding: 0.35em 0.55em; text-align: left; }}
blockquote {{
  border-left: 3px solid {spec["accent_color"]};
  margin-left: 0;
  padding-left: 1em;
  color: {spec["muted_color"]};
}}
blockquote p {{ text-indent: 0; }}
a.citation {{ text-decoration: none; vertical-align: super; font-size: 0.75em; color: {spec["accent_color"]}; }}
.bibliography-entry {{ text-indent: -1.6em; padding-left: 1.6em; }}
.cover {{ text-align: center; padding-top: 28%; }}
.cover h1 {{ font-size: 2em; border: none; padding: 0; }}
.cover p {{ text-indent: 0; }}
"""


def render_pdf_header_template(options: ExportOptions, book_title: str) -> str:
    """Safe HTML header template for Playwright ``page.pdf``."""
    label = sanitize_header_text(options.header_text) or sanitize_header_text(
        book_title
    )
    safe_label = html.escape(label or "ty-notebook")
    return (
        '<div style="font-size:8px;width:100%;text-align:right;color:#888;padding-right:12mm;">'
        f"{safe_label}</div>"
    )


def render_pdf_footer_template(options: ExportOptions) -> str:
    """Safe HTML footer template for Playwright ``page.pdf``."""
    style = str(options.footer_style or "page_of_total")
    if style == "none":
        return "<div></div>"
    if style == "page_number":
        return (
            '<div style="font-size:8px;width:100%;text-align:center;color:#666;">'
            '<span class="pageNumber"></span></div>'
        )
    return (
        '<div style="font-size:8px;width:100%;text-align:center;color:#666;">'
        '<span class="pageNumber"></span> / <span class="totalPages"></span></div>'
    )


__all__ = [
    "EXPORT_TEMPLATES",
    "EXPORT_TEMPLATE_SPECS",
    "normalize_export_preset",
    "options_from_preset",
    "recommended_template_for_book_type",
    "render_epub_css",
    "render_pdf_css",
    "render_pdf_footer_template",
    "render_pdf_header_template",
    "sanitize_header_text",
]
