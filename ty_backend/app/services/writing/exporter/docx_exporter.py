"""Optional DOCX exporter; degrades cleanly when ``python-docx`` is absent."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.services.writing.exporter.models import CompiledBook, ExportOptions

_FENCE_RE = re.compile(r"^(`{3,}|~{3,})\s*([^\s`]*)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST_RE = re.compile(r"^(?:\s*)([-*+]|\d+[.)])\s+(.*)$")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")


class ExportFormatUnavailableError(RuntimeError):
    """Raised when an optional renderer dependency is not installed."""


def is_docx_available() -> bool:
    try:
        import docx  # noqa: F401
    except ImportError:
        return False
    return True


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _blocks(markdown: str) -> list[tuple[str, Any]]:
    """Split the supported Markdown subset into simple document blocks."""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[tuple[str, Any]] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            text = " ".join(part.strip() for part in paragraph if part.strip())
            paragraph.clear()
            if text:
                blocks.append(("paragraph", text))

    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped:
            flush()
            index += 1
            continue
        fence = _FENCE_RE.match(stripped)
        if fence:
            flush()
            marker = fence.group(1)
            index += 1
            code_lines: list[str] = []
            while index < len(lines):
                candidate = lines[index].strip()
                if candidate and set(candidate) == {marker[0]} and len(candidate) >= 3:
                    index += 1
                    break
                code_lines.append(lines[index])
                index += 1
            blocks.append(("code", "\n".join(code_lines)))
            continue
        heading = _HEADING_RE.match(stripped)
        if heading:
            flush()
            blocks.append(("heading", (len(heading.group(1)), heading.group(2))))
            index += 1
            continue
        if (
            stripped.startswith("|")
            and index + 1 < len(lines)
            and _TABLE_SEPARATOR_RE.match(lines[index + 1])
        ):
            flush()
            header = _table_cells(stripped)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                rows.append(_table_cells(lines[index].strip()))
                index += 1
            blocks.append(("table", (header, rows)))
            continue
        list_match = _LIST_RE.match(stripped)
        if list_match:
            flush()
            items: list[str] = []
            ordered = list_match.group(1)[0].isdigit()
            while index < len(lines):
                item_match = _LIST_RE.match(lines[index].strip())
                if item_match is None:
                    break
                items.append(item_match.group(2))
                index += 1
            blocks.append(("list", (ordered, items)))
            continue
        if stripped.startswith(">"):
            flush()
            quoted: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quoted.append(lines[index].strip().lstrip(">").strip())
                index += 1
            blocks.append(("paragraph", " ".join(quoted)))
            continue
        paragraph.append(stripped)
        index += 1
    flush()
    return blocks


def export_docx(
    book: CompiledBook,
    output_path: str | Path,
    options: ExportOptions | None = None,
) -> Path:
    """Render the compiled book as a Word document."""
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
    except ImportError as exc:
        raise ExportFormatUnavailableError("python-docx is not installed") from exc

    export_options = options or book.options
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    document = Document()
    normal_style = document.styles["Normal"]
    if normal_style is not None:
        normal_style.font.size = Pt(float(export_options.font_size_pt or 11.0))
        normal_style.paragraph_format.line_spacing = float(
            export_options.line_height or 1.75
        )
    document.add_heading(book.title, level=0)
    if book.author:
        document.add_paragraph(book.author)
    if book.subtitle:
        document.add_paragraph(book.subtitle)

    for chapter in book.chapters:
        level = min(3, max(1, int(chapter.level or 1)))
        heading = document.add_heading(chapter.display_title, level=level)
        if export_options.chapter_heading_style in ("centered", "ornamental"):
            heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for kind, payload in _blocks(chapter.content_md):
            if kind == "heading":
                heading_level, text = payload
                document.add_heading(text, level=min(4, heading_level + 1))
            elif kind == "code":
                run = document.add_paragraph().add_run(str(payload))
                run.font.name = "Consolas"
                run.font.size = Pt(9)
            elif kind == "table":
                header, rows = payload
                table = document.add_table(rows=1 + len(rows), cols=len(header))
                for column, value in enumerate(header):
                    table.rows[0].cells[column].text = value
                for row_index, row in enumerate(rows, start=1):
                    for column, value in enumerate(row):
                        if column < len(header):
                            table.rows[row_index].cells[column].text = value
            elif kind == "list":
                ordered, items = payload
                style = "List Number" if ordered else "List Bullet"
                for item in items:
                    document.add_paragraph(item, style=style)
            else:
                document.add_paragraph(str(payload))
        if chapter.note_markdown.strip():
            document.add_heading("本章注释", level=2)
            for kind, payload in _blocks(chapter.note_markdown):
                document.add_paragraph(
                    str(payload[1]) if kind == "heading" else str(payload)
                )

    if book.citations:
        from app.services.writing.exporter.citation_resolver import (
            bibliography_line,
        )

        document.add_heading(book.options.bibliography_title, level=1)
        for citation in book.citations:
            document.add_paragraph(bibliography_line(citation))

    document.save(str(target))
    return target


__all__ = [
    "ExportFormatUnavailableError",
    "export_docx",
    "is_docx_available",
]
