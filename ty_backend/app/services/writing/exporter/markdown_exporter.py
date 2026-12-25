"""Quarto/Leanpub compatible Markdown project packager (M4-2a)."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from app.services.writing.exporter.citation_resolver import render_bibtex
from app.services.writing.exporter.models import CompiledBook, CompiledChapter

_UNSAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SAFE_SLUG_LENGTH = 60


def safe_slug(value: Any, fallback: str = "chapter") -> str:
    """Reduce arbitrary text to one traversal-safe path component."""
    text = str(value or "").replace("\\", "/")
    text = text.rsplit("/", 1)[-1]
    text = _UNSAFE_SLUG_RE.sub("-", text)
    text = text.replace("..", "_").strip("._-")
    if not text:
        text = fallback
    return text[:_SAFE_SLUG_LENGTH]


def chapter_filename(chapter: CompiledChapter, index: int) -> str:
    return f"{index:02d}-{safe_slug(chapter.chapter_key)}.md"


def _yaml_string(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _chapter_markdown(chapter: CompiledChapter) -> str:
    frontmatter = [
        "---",
        f"title: {_yaml_string(chapter.display_title)}",
        f"chapter_key: {_yaml_string(chapter.chapter_key)}",
        f"level: {int(chapter.level)}",
        f"status: {_yaml_string(chapter.status)}",
        f"number: {_yaml_string(chapter.number_label or '')}",
        "---",
        "",
    ]
    body = [f"# {chapter.display_title}", "", chapter.content_md.strip(), ""]
    if chapter.note_markdown.strip():
        body.extend(["", "### 本章注释", "", chapter.note_markdown.strip(), ""])
    return "\n".join(frontmatter + body)


def _quarto_config(book: CompiledBook, chapter_files: list[str]) -> str:
    lines = [
        "project:",
        "  type: book",
        "  output-dir: _book",
        "",
        "book:",
        f"  title: {_yaml_string(book.title)}",
        f"  author: {_yaml_string(book.author or '')}",
        f"  language: {_yaml_string(book.language)}",
        "  chapters:",
    ]
    lines.extend(f"    - {name}" for name in chapter_files)
    if book.bibliography_markdown:
        lines.append("    - bibliography.md")
    lines.extend(
        [
            "",
            "bibliography: references.bib",
            "format:",
            "  html:",
            "    toc: true",
            "  pdf:",
            "    documentclass: book",
            f"    template-id: {_yaml_string(book.options.template_id)}",
            f"    fontsize: {_yaml_string(f'{book.options.font_size_pt:g}pt')}",
            f"    linestretch: {round(float(book.options.line_height), 2):g}",
            f"    papersize: {_yaml_string(book.options.pdf_page_size)}",
            "",
        ]
    )
    return "\n".join(lines)


def _book_json(book: CompiledBook, chapter_files: list[str]) -> str:
    payload = {
        "schema_version": 1,
        "generator": "ty-notebook 0.4.0",
        "book_id": book.book_id,
        "title": book.title,
        "subtitle": book.subtitle,
        "author": book.author,
        "language": book.language,
        "book_type": book.book_type,
        "export_template": {
            "template_id": book.options.template_id,
            "font_family": book.options.font_family,
            "font_size_pt": book.options.font_size_pt,
            "line_height": book.options.line_height,
            "footer_style": book.options.footer_style,
            "chapter_heading_style": book.options.chapter_heading_style,
        },
        "total_word_count": book.total_word_count,
        "citation_count": len(book.citations),
        "unresolved_handles": list(book.unresolved_handles),
        "chapters": [
            {
                "file": file_name,
                "chapter_key": chapter.chapter_key,
                "title": chapter.title,
                "display_title": chapter.display_title,
                "number_label": chapter.number_label,
                "node_kind": chapter.node_kind,
                "level": chapter.level,
                "status": chapter.status,
                "word_count": chapter.word_count,
                "citations": list(chapter.citations),
            }
            for chapter, file_name in zip(book.chapters, chapter_files, strict=True)
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _entities_json(book: CompiledBook) -> str:
    payload = [
        {
            "id": getattr(entity, "id", None),
            "entity_type": getattr(entity, "entity_type", ""),
            "name": getattr(entity, "name", ""),
            "aliases": list(getattr(entity, "aliases", []) or []),
            "summary": getattr(entity, "summary", "") or "",
            "attributes": getattr(entity, "attributes", {}) or {},
            "chapter_ids": list(getattr(entity, "chapter_ids", []) or []),
        }
        for entity in book.entities
    ]
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _glossary_markdown(book: CompiledBook) -> str:
    lines = [
        "# 术语表",
        "",
        "| 原词 | 统一译法 | 范围 | 说明 |",
        "| --- | --- | --- | --- |",
    ]
    for term in book.glossary:
        lines.append(
            "| {source} | {target} | {scope} | {notes} |".format(
                source=str(term.get("source_term") or "").replace("|", "\\|"),
                target=str(term.get("target_term") or "").replace("|", "\\|"),
                scope="本书" if term.get("scope") == "book" else "空间",
                notes=str(term.get("notes") or "").replace("|", "\\|"),
            )
        )
    if not book.glossary:
        lines.append("| （暂无术语） | — | — | — |")
    return "\n".join(lines) + "\n"


def export_markdown_zip(book: CompiledBook, output_path: str | Path) -> Path:
    """Write a self-contained Quarto project as one ``.zip`` archive."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    chapter_files = [
        chapter_filename(chapter, index)
        for index, chapter in enumerate(book.chapters, start=1)
    ]

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("book.json", _book_json(book, chapter_files))
        archive.writestr("_quarto.yml", _quarto_config(book, chapter_files))
        archive.writestr("references.bib", render_bibtex(book.citations))
        for chapter, file_name in zip(book.chapters, chapter_files, strict=True):
            archive.writestr(file_name, _chapter_markdown(chapter))
        if book.bibliography_markdown:
            archive.writestr("bibliography.md", book.bibliography_markdown + "\n")
        archive.writestr("bible/entities.json", _entities_json(book))
        archive.writestr("bible/glossary.md", _glossary_markdown(book))

    return target


__all__ = [
    "chapter_filename",
    "export_markdown_zip",
    "safe_slug",
]
