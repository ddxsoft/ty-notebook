"""Frozen intermediate structures shared by every M4 export renderer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ExportFormat = Literal["markdown_zip", "epub", "pdf", "docx"]
CitationExportMode = Literal["endnotes", "chapter_notes", "inline"]
PdfPageSize = Literal["A4", "B5", "6x9in"]
ExportTemplateId = Literal[
    "classic_book",
    "academic_monograph",
    "technical_manual",
    "warm_fiction",
    "minimal_report",
]
ExportFontFamily = Literal["serif_sc", "sans_sc", "academic_cn"]
ExportFooterStyle = Literal["page_of_total", "page_number", "none"]
ChapterHeadingStyle = Literal["standard", "centered", "ornamental"]

EXPORT_FORMATS: tuple[str, ...] = ("markdown_zip", "epub", "pdf", "docx")
PDF_PAGE_SIZES: tuple[str, ...] = ("A4", "B5", "6x9in")
EXPORT_TEMPLATES: tuple[str, ...] = (
    "classic_book",
    "academic_monograph",
    "technical_manual",
    "warm_fiction",
    "minimal_report",
)
EXPORT_FONT_FAMILIES: tuple[str, ...] = ("serif_sc", "sans_sc", "academic_cn")
EXPORT_FOOTER_STYLES: tuple[str, ...] = ("page_of_total", "page_number", "none")
CHAPTER_HEADING_STYLES: tuple[str, ...] = ("standard", "centered", "ornamental")
MIN_FONT_SIZE_PT = 9.5
MAX_FONT_SIZE_PT = 14.0
MIN_LINE_HEIGHT = 1.4
MAX_LINE_HEIGHT = 2.2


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
    template_id: ExportTemplateId = "classic_book"
    font_family: ExportFontFamily = "serif_sc"
    font_size_pt: float = 11.0
    line_height: float = 1.75
    header_text: str | None = None
    footer_style: ExportFooterStyle = "page_of_total"
    chapter_heading_style: ChapterHeadingStyle = "standard"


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
    "CHAPTER_HEADING_STYLES",
    "EXPORT_FONT_FAMILIES",
    "EXPORT_FOOTER_STYLES",
    "EXPORT_FORMATS",
    "EXPORT_TEMPLATES",
    "MAX_FONT_SIZE_PT",
    "MAX_LINE_HEIGHT",
    "MIN_FONT_SIZE_PT",
    "MIN_LINE_HEIGHT",
    "PDF_PAGE_SIZES",
    "ChapterHeadingStyle",
    "CitationExportMode",
    "CompiledBook",
    "CompiledChapter",
    "CompiledCitation",
    "ExportFontFamily",
    "ExportFooterStyle",
    "ExportFormat",
    "ExportOptions",
    "ExportTemplateId",
    "PdfPageSize",
]
