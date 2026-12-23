"""Dual-source citation resolution for the M4 export pipeline.

Handles come from the author's Markdown (``[citation:key]``) and may point at
either a chapter's ``citations_json`` map or a row in ``book_chapter_sources``.
This module merges both sources, renumbers every resolved handle once per
export mode, and renders the Markdown bibliography plus BibTeX entries.

Unknown handles are never rewritten: the original text survives so a typo can
still be fixed in the editor, and the key is reported as an unresolved warning.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.db import BookChapter, BookChapterSource
from app.services.writing.exporter.models import (
    CitationExportMode,
    CompiledCitation,
)

CITATION_HANDLE_RE = re.compile(r"\[citation:([A-Za-z0-9_-]+)\]")

_PAGE_KEYS = ("page_start", "page", "page_number")
_LINE_KEYS = ("line_start", "line")
_ARTICLE_SOURCE_TYPES = frozenset({"zenkb_chunk"})


@dataclass(slots=True)
class CitationSource:
    """Merged provenance for one citation handle."""

    key: str
    title: str
    author: str | None = None
    source_type: str = "manual_snippet"
    locator: dict[str, Any] | None = None
    excerpt: str | None = None

    @property
    def entry_type(self) -> str:
        return "article" if self.source_type in _ARTICLE_SOURCE_TYPES else "misc"


@dataclass(slots=True)
class ChapterCitationResult:
    """Per-chapter rewrite output."""

    content_md: str
    note_markdown: str = ""
    citation_keys: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CitationResolution:
    """Book-wide citation resolution result."""

    chapters: dict[int, ChapterCitationResult] = field(default_factory=dict)
    citations: list[CompiledCitation] = field(default_factory=list)
    unresolved_handles: list[str] = field(default_factory=list)
    bibliography_markdown: str = ""


def _locator_int(locator: dict[str, Any] | None, keys: Sequence[str]) -> int | None:
    if not isinstance(locator, dict):
        return None
    for key in keys:
        value = locator.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value > 0:
            return value
        if isinstance(value, str) and value.strip().isdigit():
            number = int(value.strip())
            if number > 0:
                return number
    return None


def locator_text(locator: dict[str, Any] | None) -> str:
    """Human readable ``第 N 页，第 M 行`` locator (empty when unknown)."""

    page = _locator_int(locator, _PAGE_KEYS)
    line = _locator_int(locator, _LINE_KEYS)
    parts: list[str] = []
    if page is not None:
        parts.append(f"第 {page} 页")
    if line is not None:
        parts.append(f"第 {line} 行")
    return "，".join(parts)


def _raw_entry_map(chapter: BookChapter) -> dict[str, dict[str, Any]]:
    raw = chapter.citations_json if isinstance(chapter.citations_json, dict) else {}
    entries: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            entries[str(key)] = value
        elif isinstance(value, str):
            entries[str(key)] = {"title": value}
        else:
            entries[str(key)] = {}
    return entries


def _source_from_json(key: str, raw: dict[str, Any]) -> CitationSource:
    title = (
        raw.get("title")
        or raw.get("document_title")
        or raw.get("source_title")
        or raw.get("chunk_title")
        or f"来源 {key}"
    )
    author = raw.get("author") or raw.get("document_author")
    source_type = str(raw.get("source_type") or raw.get("source") or "manual_snippet")
    locator = raw.get("locator") if isinstance(raw.get("locator"), dict) else None
    excerpt = raw.get("excerpt") if isinstance(raw.get("excerpt"), str) else None
    return CitationSource(
        key=key,
        title=str(title).strip() or f"来源 {key}",
        author=str(author).strip() if author else None,
        source_type=source_type,
        locator=dict(locator) if locator else None,
        excerpt=excerpt,
    )


def _source_from_row(source: BookChapterSource) -> CitationSource:
    key = str(source.citation_key)
    locator = source.locator if isinstance(source.locator, dict) else None
    return CitationSource(
        key=key,
        title=str(source.title or "").strip() or f"来源 {key}",
        author=None,
        source_type=str(source.source_type or "manual_snippet"),
        locator=dict(locator) if locator else None,
        excerpt=str(source.excerpt) if source.excerpt else None,
    )


def _merge_citation_index(
    chapters: Sequence[BookChapter],
    sources: Sequence[BookChapterSource],
) -> dict[str, CitationSource]:
    index: dict[str, CitationSource] = {}
    for chapter in chapters:
        for key, raw in _raw_entry_map(chapter).items():
            if key not in index:
                index[key] = _source_from_json(key, raw)
    for source in sources:
        if not source.citation_key:
            continue
        key = str(source.citation_key)
        merged = _source_from_row(source)
        existing = index.get(key)
        if existing is not None:
            # The material-library row is authoritative for provenance, but a
            # citation map may still carry a richer display title.
            if merged.author is None:
                merged.author = existing.author
            if merged.excerpt is None:
                merged.excerpt = existing.excerpt
            if merged.locator is None:
                merged.locator = existing.locator
        index[key] = merged
    return index


def _bibtex_key(key: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", key)
    return f"ref{cleaned or 'source'}"


def _citation_from_source(
    citation_source: CitationSource, index: int
) -> CompiledCitation:
    return CompiledCitation(
        key=citation_source.key,
        index=index,
        title=citation_source.title,
        author=citation_source.author,
        source_type=citation_source.source_type,
        locator=dict(citation_source.locator) if citation_source.locator else None,
        excerpt=citation_source.excerpt,
        entry_type=citation_source.entry_type,
        bibtex_key=_bibtex_key(citation_source.key),
    )


def bibliography_line(citation: CompiledCitation) -> str:
    """One rendered reference line, shared by Markdown/EPUB/PDF renderers."""
    segments = [f"[{citation.index}]"]
    if citation.author:
        segments.append(f"{citation.author}.")
    segments.append(f"{citation.title}.")
    locator = locator_text(citation.locator)
    if locator:
        segments.append(f"{locator}.")
    return " ".join(segments)


def _chapter_notes_line(
    citation: CompiledCitation,
    local_index: int,
) -> str:
    suffix = locator_text(citation.locator)
    note = f"[{local_index}] {citation.title}"
    if suffix:
        note = f"{note}（{suffix}）"
    return note


def resolve_citations(
    chapters: Sequence[BookChapter],
    sources: Sequence[BookChapterSource],
    *,
    mode: CitationExportMode = "endnotes",
    bibliography_title: str = "参考文献",
    contents: dict[int, str] | None = None,
) -> CitationResolution:
    """Rewrite every handle in ``chapters`` according to ``mode``.

    ``contents`` optionally overrides each chapter body (used after typography
    normalisation) keyed by chapter id; otherwise ``chapter.content_md`` is used.
    """
    citation_index = _merge_citation_index(chapters, sources)
    overrides = contents or {}

    resolution = CitationResolution()
    global_numbers: dict[str, int] = {}
    ordered_keys: list[str] = []
    unresolved_seen: set[str] = set()
    chapter_results: dict[int, ChapterCitationResult] = {}

    for chapter in chapters:
        body = overrides.get(int(chapter.id), chapter.content_md or "")
        local_numbers: dict[str, int] = {}
        chapter_keys: list[str] = []
        parts: list[str] = []
        last_end = 0
        for match in CITATION_HANDLE_RE.finditer(body):
            parts.append(body[last_end : match.start()])
            last_end = match.end()
            key = match.group(1)
            if key not in citation_index:
                if key not in unresolved_seen:
                    unresolved_seen.add(key)
                    resolution.unresolved_handles.append(key)
                parts.append(match.group(0))
                continue
            if key not in global_numbers:
                global_numbers[key] = len(ordered_keys) + 1
                ordered_keys.append(key)
            if key not in chapter_keys:
                chapter_keys.append(key)
            if mode == "inline":
                parts.append(match.group(0))
                continue
            if mode == "chapter_notes":
                if key not in local_numbers:
                    local_numbers[key] = len(local_numbers) + 1
                number = local_numbers[key]
            else:
                number = global_numbers[key]
            parts.append(f"[{number}]")
        parts.append(body[last_end:])
        rewritten = "".join(parts)
        note_markdown = ""
        if mode == "chapter_notes" and local_numbers:
            note_markdown = "\n".join(
                _chapter_notes_line(
                    _citation_from_source(citation_index[key], global_numbers[key]),
                    number,
                )
                for key, number in local_numbers.items()
            )
        chapter_results[int(chapter.id)] = ChapterCitationResult(
            content_md=rewritten,
            note_markdown=note_markdown,
            citation_keys=chapter_keys,
        )

    resolution.chapters = chapter_results
    resolution.citations = [
        _citation_from_source(citation_index[key], global_numbers[key])
        for key in ordered_keys
    ]
    if mode == "endnotes" and resolution.citations:
        lines = [f"## {bibliography_title}", ""]
        lines.extend(bibliography_line(citation) for citation in resolution.citations)
        resolution.bibliography_markdown = "\n".join(lines)
    return resolution


def _escape_bibtex(value: str) -> str:
    text = str(value)
    for char in ("\\", "&", "%", "$", "#", "_", "{", "}", "~", "^"):
        text = text.replace(char, f"\\{char}")
    return text


def render_bibtex(citations: Iterable[CompiledCitation]) -> str:
    """Render standard ``@misc``/``@article`` entries for the project bundle."""

    entries: list[str] = []
    used_keys: set[str] = set()
    for citation in citations:
        key = citation.bibtex_key or _bibtex_key(citation.key)
        candidate = key
        suffix = 1
        while candidate in used_keys:
            suffix += 1
            candidate = f"{key}x{suffix}"
        used_keys.add(candidate)

        fields: list[tuple[str, str]] = []
        if citation.author:
            fields.append(("author", citation.author))
        fields.append(("title", citation.title))
        locator = locator_text(citation.locator)
        if citation.entry_type == "article":
            fields.append(("journal", "ZenKB"))
            page = _locator_int(citation.locator, _PAGE_KEYS)
            if page is not None:
                fields.append(("pages", str(page)))
        else:
            fields.append(("howpublished", "本地文档"))
        if locator:
            fields.append(("note", locator))

        body = ",\n".join(
            f"  {name} = {{{_escape_bibtex(value)}}}" for name, value in fields
        )
        entries.append(f"@{citation.entry_type}{{{candidate},\n{body}\n}}")
    return "\n\n".join(entries)


__all__ = [
    "CITATION_HANDLE_RE",
    "ChapterCitationResult",
    "CitationResolution",
    "CitationSource",
    "bibliography_line",
    "locator_text",
    "render_bibtex",
    "resolve_citations",
]
