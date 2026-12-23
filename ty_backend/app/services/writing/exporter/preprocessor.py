"""Book pre-compilation: typography cleanup, numbering, snapshot assembly.

Every exporter consumes the same :class:`CompiledBook`, so the expensive and
error-prone work (placeholder-safe Chinese/Latin spacing, blank-line
normalisation, chapter numbering and citation rewriting) happens exactly once
here instead of being reimplemented by each format renderer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookChapterSource, BookEntity
from app.services.writing.entity_service import list_merged_glossary
from app.services.writing.exporter.citation_resolver import resolve_citations
from app.services.writing.exporter.models import (
    CompiledBook,
    CompiledChapter,
    ExportOptions,
)
from app.services.writing.word_count import count_book_words

_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*$")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_INLINE_MATH_RE = re.compile(r"(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_PLACEHOLDER_RE = re.compile(r"\x00(\d+)\x00")
_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)


def _is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return any(start <= codepoint <= end for start, end in _CJK_RANGES)


def _is_ascii_word(character: str) -> bool:
    return character.isascii() and (character.isalnum() or character == "_")


def _stash(store: list[str], segment: str) -> str:
    store.append(segment)
    return f"\x00{len(store) - 1}\x00"


def _protect_segments(text: str) -> tuple[str, list[str]]:
    """Replace code/math/URL segments with opaque placeholders.

    The placeholders contain no letters, digits or CJK, so the spacing pass
    cannot touch them; restoration is therefore byte-for-byte lossless.
    """
    store: list[str] = []
    lines = text.split("\n")
    protected: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        fence = _FENCE_OPEN_RE.match(line)
        if fence:
            marker = fence.group(1)
            start = index
            index += 1
            while index < len(lines):
                closing = _FENCE_CLOSE_RE.match(lines[index])
                if (
                    closing
                    and closing.group(1)[0] == marker[0]
                    and len(closing.group(1)) >= len(marker)
                ):
                    index += 1
                    break
                index += 1
            protected.append(_stash(store, "\n".join(lines[start:index])))
            continue
        stripped = line.strip()
        if stripped.startswith("$$"):
            start = index
            index += 1
            if not (len(stripped) > 2 and stripped.endswith("$$")):
                while index < len(lines):
                    closing = lines[index].strip()
                    index += 1
                    if closing.endswith("$$"):
                        break
            protected.append(_stash(store, "\n".join(lines[start:index])))
            continue
        protected.append(line)
        index += 1

    text = "\n".join(protected)
    text = _INLINE_CODE_RE.sub(lambda match: _stash(store, match.group(0)), text)
    text = _INLINE_MATH_RE.sub(lambda match: _stash(store, match.group(0)), text)
    text = _URL_RE.sub(lambda match: _stash(store, match.group(0)), text)
    return text, store


def _normalize_spacing(text: str) -> str:
    """Insert Pangu-style spaces between CJK and Latin/digit runs."""
    output: list[str] = []
    for character in text:
        if output and character not in " \t\n":
            previous = output[-1]
            if previous not in " \t\n":
                cjk_boundary = _is_cjk(previous) and _is_ascii_word(character)
                latin_boundary = _is_ascii_word(previous) and _is_cjk(character)
                if cjk_boundary or latin_boundary:
                    output.append(" ")
        output.append(character)
    return "".join(output)


def _normalize_punctuation(text: str) -> str:
    for ascii_mark, fullwidth in (
        (",", "，"),
        (";", "；"),
        ("!", "\uff01"),
        ("?", "\uff1f"),
    ):
        text = re.sub(
            rf"(?<=[\u4e00-\u9fff]){re.escape(ascii_mark)}(?=[\u4e00-\u9fff])",
            fullwidth,
            text,
        )
    return text


def normalize_typography(
    text: str,
    *,
    normalize_punctuation: bool = False,
) -> str:
    """Clean prose spacing without ever mutating code, math or URLs."""
    if not text:
        return ""
    protected, store = _protect_segments(text)
    protected = _normalize_spacing(protected)
    protected = _MULTI_BLANK_RE.sub("\n\n", protected)
    if normalize_punctuation:
        protected = _normalize_punctuation(protected)
    return _PLACEHOLDER_RE.sub(lambda match: store[int(match.group(1))], protected)


# ---------------------------------------------------------------------------
# Snapshot assembly
# ---------------------------------------------------------------------------


async def _load_chapters(session: AsyncSession, book_id: int) -> list[BookChapter]:
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    return list(result.scalars().all())


async def _load_sources(session: AsyncSession, book_id: int) -> list[BookChapterSource]:
    result = await session.execute(
        select(BookChapterSource)
        .where(BookChapterSource.book_id == book_id)
        .order_by(BookChapterSource.id)
    )
    return list(result.scalars().all())


async def _load_entities(session: AsyncSession, book_id: int) -> list[BookEntity]:
    result = await session.execute(
        select(BookEntity)
        .where(BookEntity.book_id == book_id)
        .order_by(BookEntity.sort_order, BookEntity.id)
    )
    return list(result.scalars().all())


def _filter_chapters(
    chapters: Sequence[BookChapter],
    include_statuses: Sequence[str] | None,
) -> list[BookChapter]:
    allowed = {str(status) for status in include_statuses or ()}
    if not allowed:
        return list(chapters)
    by_id = {int(chapter.id): chapter for chapter in chapters}
    keep_ids: set[int] = {
        int(chapter.id) for chapter in chapters if str(chapter.status) in allowed
    }
    # Keep ancestors so卷/章 containers survive while drafts without live
    # descendants still disappear.
    pending = list(keep_ids)
    while pending:
        chapter = by_id.get(pending.pop())
        if chapter is None or chapter.parent_id is None:
            continue
        parent_id = int(chapter.parent_id)
        if parent_id in by_id and parent_id not in keep_ids:
            keep_ids.add(parent_id)
            pending.append(parent_id)
    return [chapter for chapter in chapters if int(chapter.id) in keep_ids]


def _nearest_numbered_ancestor(
    chapter: BookChapter,
    by_id: dict[int, BookChapter],
    numbers: dict[int, int],
) -> int | None:
    parent_id = chapter.parent_id
    seen: set[int] = set()
    while parent_id is not None and int(parent_id) in by_id:
        parent_id = int(parent_id)
        if parent_id in seen:
            return None
        seen.add(parent_id)
        if parent_id in numbers:
            return parent_id
        parent = by_id[parent_id]
        parent_id = parent.parent_id
    return None


def _assign_number_labels(
    chapters: Sequence[BookChapter],
    language: str,
    *,
    auto_number: bool,
) -> dict[int, str | None]:
    if not auto_number:
        return {}
    chinese = not str(language or "").strip().lower().startswith("en")
    by_id = {int(chapter.id): chapter for chapter in chapters}
    labels: dict[int, str | None] = {}
    part_numbers: dict[int, int] = {}
    chapter_numbers: dict[int, int] = {}
    section_sequences: dict[int, int] = {}
    part_counter = 0
    chapter_counter = 0

    for chapter in chapters:
        chapter_id = int(chapter.id)
        kind = str(chapter.node_kind or "chapter")
        if kind == "part":
            part_counter += 1
            part_numbers[chapter_id] = part_counter
            labels[chapter_id] = (
                f"第 {part_counter} 卷" if chinese else f"Part {part_counter}"
            )
        elif kind == "chapter":
            chapter_counter += 1
            chapter_numbers[chapter_id] = chapter_counter
            labels[chapter_id] = (
                f"第 {chapter_counter} 章" if chinese else f"Chapter {chapter_counter}"
            )
        elif kind == "section":
            anchor = _nearest_numbered_ancestor(chapter, by_id, chapter_numbers)
            if anchor is None:
                anchor = _nearest_numbered_ancestor(chapter, by_id, part_numbers)
            parent_number = (
                chapter_numbers.get(anchor) or part_numbers.get(anchor)
                if anchor is not None
                else None
            )
            sequence_key = anchor if anchor is not None else -1
            sequence = section_sequences.get(sequence_key, 0) + 1
            section_sequences[sequence_key] = sequence
            labels[chapter_id] = (
                f"{parent_number}.{sequence}"
                if parent_number is not None
                else str(sequence)
            )
        else:
            labels[chapter_id] = None
    return labels


def _chapter_parent_key(
    chapter: BookChapter, by_id: dict[int, BookChapter]
) -> str | None:
    if chapter.parent_id is None:
        return None
    parent = by_id.get(int(chapter.parent_id))
    return str(parent.chapter_key) if parent is not None else None


async def compile_book(
    session: AsyncSession,
    book: Book,
    options: ExportOptions | None = None,
) -> CompiledBook:
    """Assemble the frozen export snapshot for ``book``.

    Raises ``ValueError`` when no chapter survives the status filter, because
    silently exporting an empty book is worse than refusing the job.
    """
    export_options = options or ExportOptions()
    chapters = await _load_chapters(session, int(book.id))
    sources = await _load_sources(session, int(book.id))
    entities = await _load_entities(session, int(book.id))
    glossary = await list_merged_glossary(
        session,
        search_space_id=int(book.search_space_id),
        book_id=int(book.id),
    )

    selected = _filter_chapters(chapters, export_options.include_statuses)
    if not selected:
        raise ValueError(
            "No exportable chapters: every chapter is filtered out or the "
            "book is still empty"
        )

    prepared: list[tuple[BookChapter, str]] = []
    for chapter in selected:
        content = chapter.content_md or ""
        if export_options.normalize_typography:
            content = normalize_typography(
                content,
                normalize_punctuation=export_options.normalize_punctuation,
            )
        prepared.append((chapter, content))

    selected_chapters = [chapter for chapter, _ in prepared]
    resolution = resolve_citations(
        selected_chapters,
        sources,
        mode=export_options.citation_mode,
        bibliography_title=export_options.bibliography_title,
        contents={int(chapter.id): content for chapter, content in prepared},
    )

    by_id = {int(chapter.id): chapter for chapter in chapters}
    labels = _assign_number_labels(
        selected,
        str(book.language or ""),
        auto_number=export_options.auto_number_chapters,
    )

    compiled_chapters: list[CompiledChapter] = []
    for chapter, _content in prepared:
        chapter_id = int(chapter.id)
        citation_result = resolution.chapters[chapter_id]
        rendered_content = citation_result.content_md
        compiled_chapters.append(
            CompiledChapter(
                chapter_id=chapter_id,
                chapter_key=str(chapter.chapter_key),
                parent_key=_chapter_parent_key(chapter, by_id),
                node_kind=str(chapter.node_kind or "chapter"),
                level=int(chapter.level or 1),
                order_index=int(chapter.order_index or 0),
                title=str(chapter.title or ""),
                status=str(chapter.status or ""),
                number_label=labels.get(chapter_id),
                content_md=rendered_content,
                word_count=count_book_words(rendered_content),
                citations=list(citation_result.citation_keys),
                note_markdown=citation_result.note_markdown,
                source_ids=[
                    int(source.id)
                    for source in sources
                    if source.chapter_id is None or int(source.chapter_id) == chapter_id
                ],
            )
        )

    return CompiledBook(
        book_id=int(book.id),
        title=str(book.title or ""),
        subtitle=str(book.subtitle) if book.subtitle else None,
        author=str(book.author) if book.author else None,
        language=str(book.language or "zh-CN"),
        book_type=str(book.book_type or "nonfiction"),
        options=export_options,
        chapters=compiled_chapters,
        citations=resolution.citations,
        unresolved_handles=resolution.unresolved_handles,
        bibliography_markdown=resolution.bibliography_markdown,
        entities=list(entities),
        glossary=list(glossary),
        sources=list(sources),
    )


__all__ = [
    "compile_book",
    "normalize_typography",
]
