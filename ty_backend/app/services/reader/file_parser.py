"""Synchronous file parser dispatch shared by import routes and Celery tasks."""

from __future__ import annotations

from pathlib import Path

from app.services.reader.epub_parser import parse_epub
from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import ParsedBook
from app.services.reader.pdf_parser import parse_pdf

SUPPORTED_FILE_EXTENSIONS = frozenset({".epub", ".pdf", ".md", ".markdown", ".txt"})


def normalize_format_hint(format_hint: str) -> str:
    value = (format_hint or "").strip().lower().lstrip(".")
    if value in {"md", "markdown", "txt", "text"}:
        return "markdown"
    if value in {"epub", "pdf"}:
        return value
    return value


def format_from_filename(filename: str | None) -> str:
    extension = Path(filename or "").suffix.lower()
    return normalize_format_hint(extension)


def parse_uploaded_file(
    file_path: str | Path,
    format_hint: str,
    *,
    title: str | None = None,
) -> ParsedBook:
    """Parse an uploaded file on the current thread."""

    path = Path(file_path)
    normalized = normalize_format_hint(format_hint)
    if normalized == "epub":
        parsed = parse_epub(path)
        if title and (not parsed.title or parsed.title == path.stem):
            parsed.title = title
        return parsed
    if normalized == "pdf":
        parsed = parse_pdf(path)
        if title and (not parsed.title or parsed.title == path.stem):
            parsed.title = title
        return parsed
    if normalized == "markdown":
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        parsed = parse_markdown(text, title=None, kind="article", format="markdown")
        if title and (not parsed.title or parsed.title == "Untitled"):
            parsed.title = title
        return parsed
    raise ValueError(f"Unsupported reader file format: {format_hint}")
