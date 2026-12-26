"""Built-in lightweight local file parser for slim desktop/local mode.

Uses only core dependencies bundled in ``ty_backend/pyproject.toml``
(``python-docx``, ``pypdf``, ``markdownify``, ``ebooklib``) so document
uploads work without external ETL services (Unstructured, LlamaCloud, Docling).
"""

from __future__ import annotations

import re
from pathlib import Path

SUPPORTED_LOCAL_EXTENSIONS = frozenset({".docx", ".pdf", ".html", ".htm", ".epub"})

_HEADING_STYLE_RE = re.compile(r"^(?:heading|标题)\s*([1-6])$", re.IGNORECASE)


def _format_docx_paragraph(text: str, style_name: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return ""
    style_lower = style_name.strip().lower()
    if style_lower == "title":
        return f"# {cleaned}"
    match = _HEADING_STYLE_RE.match(style_name.strip())
    if match:
        level = int(match.group(1))
        return f"{'#' * level} {cleaned}"
    if "list bullet" in style_lower:
        return f"- {cleaned}"
    if "list number" in style_lower:
        return f"1. {cleaned}"
    return cleaned


def _format_docx_table(table) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [" ".join(cell.text.split()).replace("|", r"\|") for cell in row.cells]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    separator = "| " + " | ".join("---" for _ in range(col_count)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, separator, *body])


def extract_docx_to_markdown(file_path: str | Path, filename: str | None = None) -> str:
    """Extract paragraphs (with headings/lists) and tables from a ``.docx`` file."""
    from docx import Document as DocxDocument
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    path = Path(file_path)
    display_name = filename or path.name
    try:
        doc = DocxDocument(str(path))
    except Exception as exc:
        raise ValueError(f"无法解析 Word 文档 {display_name}：{exc}") from exc

    blocks: list[str] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, doc)
            style_name = paragraph.style.name if paragraph.style else ""
            formatted = _format_docx_paragraph(paragraph.text, style_name)
            if formatted:
                blocks.append(formatted)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            formatted = _format_docx_table(table)
            if formatted:
                blocks.append(formatted)

    markdown = "\n\n".join(blocks).strip()
    if not markdown:
        raise ValueError(f"Word 文档 {display_name} 未提取到有效文本内容")
    return markdown


def extract_pdf_to_markdown(file_path: str | Path, filename: str | None = None) -> str:
    """Extract text from a PDF file page by page using ``pypdf``."""
    from pypdf import PdfReader

    path = Path(file_path)
    display_name = filename or path.name
    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise ValueError(f"无法解析 PDF 文档 {display_name}：{exc}") from exc

    pages: list[str] = []
    for page in reader.pages:
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(text)

    markdown = "\n\n".join(pages).strip()
    if not markdown:
        raise ValueError(
            f"PDF 文档 {display_name} 未提取到有效文本内容（可能为纯扫描图片），请配置 OCR/ETL 解析服务后重试"
        )
    return markdown


def extract_html_to_markdown(file_path: str | Path, filename: str | None = None) -> str:
    """Convert an HTML file into Markdown using ``markdownify``."""
    from markdownify import markdownify

    path = Path(file_path)
    display_name = filename or path.name
    raw_html = path.read_text(encoding="utf-8", errors="replace")
    markdown = markdownify(raw_html, heading_style="ATX").strip()
    if not markdown:
        raise ValueError(f"HTML 文档 {display_name} 未提取到有效文本内容")
    return markdown


def extract_epub_to_markdown(file_path: str | Path, filename: str | None = None) -> str:
    """Extract chapters and blocks from an EPUB file into Markdown."""
    from app.services.reader.epub_parser import parse_epub

    path = Path(file_path)
    display_name = filename or path.name
    try:
        parsed = parse_epub(path)
    except Exception as exc:
        raise ValueError(f"无法解析 EPUB 文档 {display_name}：{exc}") from exc

    sections: list[str] = []
    if parsed.title:
        sections.append(f"# {parsed.title}")
    for chapter in parsed.chapters:
        if chapter.title:
            sections.append(f"## {chapter.title}")
        for block in chapter.blocks:
            content = (block.source_text or "").strip()
            if content:
                sections.append(content)

    markdown = "\n\n".join(sections).strip()
    if not markdown:
        raise ValueError(f"EPUB 文档 {display_name} 未提取到有效文本内容")
    return markdown


def parse_local_document_to_markdown(file_path: str | Path, filename: str) -> str:
    """Parse supported document formats into Markdown without external ETL services."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".docx":
        return extract_docx_to_markdown(file_path, filename)
    if ext == ".doc":
        raise ValueError(
            "暂不支持旧版 .doc 格式的本地解析，请先在 Word/WPS 中另存为 .docx 后再上传，或配置外部文档解析服务（ETL_SERVICE）。"
        )
    if ext == ".pdf":
        return extract_pdf_to_markdown(file_path, filename)
    if ext in (".html", ".htm"):
        return extract_html_to_markdown(file_path, filename)
    if ext == ".epub":
        return extract_epub_to_markdown(file_path, filename)
    raise ValueError(
        f"当前未配置外部文档解析服务（ETL_SERVICE），暂不支持本地解析 {ext or '该'} 格式文件：{filename}"
    )


__all__ = [
    "SUPPORTED_LOCAL_EXTENSIONS",
    "extract_docx_to_markdown",
    "extract_epub_to_markdown",
    "extract_html_to_markdown",
    "extract_pdf_to_markdown",
    "parse_local_document_to_markdown",
]
