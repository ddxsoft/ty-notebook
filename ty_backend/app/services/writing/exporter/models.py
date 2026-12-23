"""Frozen intermediate structures shared by every M4 export renderer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ExportFormat = Literal["markdown_zip", "epub", "pdf", "docx"]
CitationExportMode = Literal["endnotes", "chapter_notes", "inline"]
PdfPageSize = Literal["A4", "B5", "6x9in"]

EXPORT_FORMATS: tuple[str, ...] = ("markdown_zip", "epub", "pdf", "docx")
PDF_PAGE_SIZES: tuple[str, ...] = ("A4", "B5", "6x9in")


@dataclass(slots=True)
class ExportOptions:
    """Author-facing switches shared by the exporters and the REST layer."""

    include_statuses: tuple[str, ...] | None = None
    auto_number_chapters: bool = True
    normalize_typography: bool = True
    normalize_punctuation: bool = False
    citation_mode: CitationExportMode = "endnotes"
    pdf_page_size: PdfPageSize = "A4"
    include_cover: bool = True
    include_toc: bool = True
    bibliography_title: str = "参考文献"
    create_export_snapshot: bool = False


@dataclass(slots=True)
class CompiledCitation:
    """One deduplicated, book-wide reference with its final display number."""

    key: str
    index: int
    title: str
    author: str | None = None
    source_type: str = "manual_snippet"
    locator: dict[str, Any] | None = None
    excerpt: str | None = None
    entry_type: str = "misc"
    bibtex_key: str = ""


@dataclass(slots=True)
class CompiledChapter:
    """A filtered, numbered and citation-rewritten chapter ready for rendering."""

    chapter_id: int | None
    chapter_key: str
    parent_key: str | None
    node_kind: str
    level: int
    order_index: int
    title: str
    status: str
    number_label: str | None
    content_md: str
    word_count: int = 0
    citations: list[str] = field(default_factory=list)
    note_markdown: str = ""
    source_ids: list[int] = field(default_factory=list)

    @property
    def display_title(self) -> str:
        if self.number_label and self.number_label not in self.title:
            return f"{self.number_label} {self.title}"
        return self.title


@dataclass(slots=True)
class CompiledBook:
    """The single snapshot every format renderer consumes."""

    book_id: int
    title: str
    subtitle: str | None
    author: str | None
    language: str
    book_type: str
    options: ExportOptions
    chapters: list[CompiledChapter] = field(default_factory=list)
    citations: list[CompiledCitation] = field(default_factory=list)
    unresolved_handles: list[str] = field(default_factory=list)
    bibliography_markdown: str = ""
    entities: list[Any] = field(default_factory=list)
    glossary: list[dict[str, Any]] = field(default_factory=list)
    sources: list[Any] = field(default_factory=list)

    @property
    def total_word_count(self) -> int:
        return sum(chapter.word_count for chapter in self.chapters)

    @property
    def has_citations(self) -> bool:
        return bool(self.citations)


__all__ = [
    "EXPORT_FORMATS",
    "PDF_PAGE_SIZES",
    "CitationExportMode",
    "CompiledBook",
    "CompiledChapter",
    "CompiledCitation",
    "ExportFormat",
    "ExportOptions",
    "PdfPageSize",
]
