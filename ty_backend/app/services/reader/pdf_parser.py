# ruff: noqa: RUF001
"""Academic PDF parsing: pypdf outline metadata fused with Docling Markdown."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import pypdf

from app.services.docling_service import DoclingService
from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import (
    ParsedBlock,
    ParsedBook,
    ParsedChapter,
    detect_source_lang,
)

logger = logging.getLogger(__name__)

_ORIGINAL_PDF_READER = pypdf.PdfReader
# Kept as a module attribute so tests/callers can substitute a reader factory.
PdfReader = _ORIGINAL_PDF_READER
_PDF_READER_CACHE: ContextVar[dict[str, Any] | None] = ContextVar(
    "_PDF_READER_CACHE", default=None
)

_MD_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_CHAPTER_RE = re.compile(r"^chapter\s+(?:\d+|[ivxlcdm]+)\b(.*)$", re.IGNORECASE)
_CHINESE_CHAPTER_RE = re.compile(
    r"^第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[章节回卷部篇]"
    r"(?:\s*[:：\-—]?\s*.{0,100})?$"
)
_NUMBERED_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.+?)\s*$")
_UNNUMBERED_HEADING_RE = re.compile(
    r"^(abstract|references|bibliography|acknowledg(?:e)?ments?)\s*[:：]?$",
    re.IGNORECASE,
)
_APPENDIX_RE = re.compile(
    r"^appendix(?:\s+[A-Za-z0-9][A-Za-z0-9\s.\-:]{0,100})?$", re.IGNORECASE
)
_REFERENCES_RE = re.compile(r"\b(?:references|bibliography)\b|参考文献", re.IGNORECASE)


def _pdf_reader(path: str | Path) -> Any:
    key = str(path)
    cache = _PDF_READER_CACHE.get()
    if cache is not None and key in cache:
        return cache[key]
    reader_cls = PdfReader
    if reader_cls is _ORIGINAL_PDF_READER:
        reader_cls = pypdf.PdfReader
    reader = reader_cls(key)
    if cache is not None:
        cache[key] = reader
    return reader


def _extract_pdf_outline(file_path: str | Path) -> list[tuple[str, int, int]]:
    """Recursively return ``(title, level, page_1based)`` native PDF bookmarks."""

    reader = _pdf_reader(file_path)
    outline = getattr(reader, "outline", None) or []
    result: list[tuple[str, int, int]] = []

    def walk(items: Any, level: int) -> None:
        if not isinstance(items, list | tuple):
            return
        for item in items:
            if isinstance(item, list | tuple):
                walk(item, level + 1)
                continue
            if isinstance(item, dict):
                title = item.get("title")
                page_raw = item.get("page", 1)
                level_raw = item.get("level", level)
                if isinstance(title, str) and title.strip():
                    try:
                        result.append(
                            (
                                title.strip(),
                                max(1, int(level_raw)),
                                max(1, int(page_raw)),
                            )
                        )
                    except (TypeError, ValueError):
                        continue
                continue
            title = getattr(item, "title", None)
            if not isinstance(title, str) or not title.strip():
                continue
            page_index: Any = None
            get_page_number = getattr(reader, "get_destination_page_number", None)
            if callable(get_page_number):
                try:
                    page_index = get_page_number(item)
                except Exception:
                    page_index = None
            if page_index is None:
                page_index = getattr(item, "page", None)
            if isinstance(page_index, bool):
                page_index = None
            try:
                page_number = max(1, int(page_index) + 1)
            except (TypeError, ValueError):
                page_number = 1
            result.append((title.strip(), max(1, level), page_number))

    walk(outline, 1)
    return result


def _split_page_markers(text: str) -> list[str] | None:
    if not isinstance(text, str) or not text:
        return None
    if "\f" in text:
        parts = text.split("\f")
        if len(parts) > 1:
            return parts
    marker_re = re.compile(
        r"^[ \t]*(?:<!--[ \t]*)?(?:-{2,}[ \t]*)?(?:#{1,6}[ \t]+)?"
        r"(?:Page|PAGE|page)[ \t]+(\d+)(?:[ \t]*-{2,})?(?:[ \t]*-->)?[ \t]*$"
        r"|^[ \t]*\[(?:Page|page|PAGE)[ \t]+(\d+)\][ \t]*$",
        re.MULTILINE,
    )
    matches = list(marker_re.finditer(text))
    if len(matches) < 2 and not (len(matches) == 1 and matches[0].start() == 0):
        return None
    if len(matches) == 1 and not text[matches[0].end() :].strip():
        return None
    parts: list[str] = []
    prefix = text[: matches[0].start()].strip()
    if prefix:
        parts.append(prefix)
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        parts.append(text[match.end() : end].strip("\r\n"))
    return parts if len(parts) > 1 else None


def _docling_page_numbers(document: Any) -> list[int]:
    pages = getattr(document, "pages", None)
    if pages is None:
        return []
    try:
        if hasattr(pages, "keys"):
            return sorted(int(key) for key in pages)
        if hasattr(pages, "__len__"):
            length = len(pages)
            return list(range(1, length + 1))
    except Exception:
        return []
    return []


def _run_awaitable_sync(value: Any) -> Any:
    if not inspect.isawaitable(value):
        return value
    try:
        return asyncio.run(value)
    except RuntimeError:
        close = getattr(value, "close", None)
        if callable(close):
            close()
        return None


def _extract_content_from_docling_result(result: Any) -> str | None:
    if isinstance(result, dict):
        for key in ("content", "full_text", "markdown"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value
        return None
    value = getattr(result, "content", None)
    return value if isinstance(value, str) and value.strip() else None


def _extract_pdf_markdown_pages(file_path: str | Path) -> list[str]:
    """Return Markdown per PDF page, preferring Docling and falling back to pypdf."""

    path = Path(file_path)
    page_count_hint = 0
    single_candidate: str | None = None
    service: Any = None
    try:
        service = DoclingService()
        converter = getattr(service, "converter", None)
        if converter is not None and callable(getattr(converter, "convert", None)):
            conversion = converter.convert(str(path))
            document = getattr(conversion, "document", None)
            if document is not None:
                page_numbers = _docling_page_numbers(document)
                page_count_hint = len(page_numbers)
                export = getattr(document, "export_to_markdown", None)
                if callable(export):
                    if len(page_numbers) > 1:
                        per_page: list[str] = []
                        for page_number in page_numbers:
                            text = export(page_no=page_number)
                            if not isinstance(text, str):
                                per_page = []
                                break
                            per_page.append(text)
                        if per_page and any(part.strip() for part in per_page):
                            return per_page
                    try:
                        full_markdown = export()
                    except TypeError:
                        full_markdown = None
                    if isinstance(full_markdown, str) and full_markdown.strip():
                        marked = _split_page_markers(full_markdown)
                        if marked:
                            return marked
                        single_candidate = full_markdown
                    if page_count_hint > 1:
                        # We know there are several pages but Docling could not
                        # expose per-page boundaries; keep pypdf for locators.
                        single_candidate = None
    except Exception as exc:
        logger.warning(
            "Docling PDF extraction unavailable for %s, trying fallback: %s",
            path.name,
            exc,
        )

    # Some Docling wrappers/mocks expose only the high-level async method.
    process_document = getattr(service, "process_document", None)
    if callable(process_document) and single_candidate is None:
        try:
            maybe_result = process_document(str(path), filename=path.name)
            result = _run_awaitable_sync(maybe_result)
            content = _extract_content_from_docling_result(result)
            if content:
                marked = _split_page_markers(content)
                if marked:
                    return marked
                if page_count_hint <= 1:
                    single_candidate = content
        except Exception as exc:
            logger.warning("Docling process_document failed for %s: %s", path.name, exc)

    if single_candidate is not None and page_count_hint <= 1:
        return [single_candidate]

    try:
        reader = _pdf_reader(path)
        pages = [
            page.extract_text() or "" for page in (getattr(reader, "pages", None) or [])
        ]
        if pages:
            return pages
    except Exception as exc:
        logger.warning("pypdf text extraction failed for %s: %s", path.name, exc)

    if single_candidate is not None:
        return [single_candidate]
    return []


def _extract_pdf_metadata(file_path: str | Path) -> tuple[str | None, str | None]:
    try:
        reader = _pdf_reader(file_path)
        metadata = getattr(reader, "metadata", None)
        title = getattr(metadata, "title", None) if metadata is not None else None
        author = getattr(metadata, "author", None) if metadata is not None else None
        return (
            title.strip() if isinstance(title, str) and title.strip() else None,
            author.strip() if isinstance(author, str) and author.strip() else None,
        )
    except Exception:
        return None, None


def _academic_heading(line: str) -> tuple[str, int] | None:
    stripped = line.strip()
    if not stripped or len(stripped) > 160:
        return None
    unnumbered = _UNNUMBERED_HEADING_RE.match(stripped)
    if unnumbered:
        return stripped.rstrip(":：").strip(), 1
    if _APPENDIX_RE.match(stripped):
        return stripped, 1
    numbered = _NUMBERED_HEADING_RE.match(stripped)
    if numbered:
        number, heading = numbered.groups()
        heading = heading.strip()
        if (
            not heading
            or len(heading) > 120
            or not heading[0].isupper()
            or any(character in heading for character in ".!?;")
            or len(heading.split()) > 16
        ):
            return None
        level = max(1, min(3, len(number.split("."))))
        return stripped, level
    chapter = _CHAPTER_RE.match(stripped)
    if chapter:
        rest = chapter.group(1).strip()
        if len(stripped) <= 140 and (
            not rest
            or rest[0] in ":.-–—"
            or rest[0].isupper()
            or rest[0].isdigit()
            or "\u4e00" <= rest[0] <= "\u9fff"
        ):
            return stripped, 1
    if _CHINESE_CHAPTER_RE.match(stripped):
        return stripped, 1
    return None


def _prepare_page(text: str) -> tuple[str, list[tuple[int, str, int]]]:
    """Normalize plain academic headings into Markdown and return outline events."""

    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    outlines: list[tuple[int, str, int]] = []
    fence_char: str | None = None
    fence_length = 0
    in_math = False

    for index, line in enumerate(lines):
        stripped = line.strip()
        fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence_char is not None:
            if re.match(
                r"^ {0,3}"
                + re.escape(fence_char)
                + "{"
                + str(fence_length)
                + r",}[ \t]*$",
                line,
            ):
                fence_char = None
                fence_length = 0
            continue
        if fence_match:
            fence = fence_match.group(1)
            fence_char = fence[0]
            fence_length = len(fence)
            continue
        if in_math:
            if stripped.endswith("$$"):
                in_math = False
            continue
        if line.lstrip(" ").startswith("$$") and len(line) - len(line.lstrip(" ")) <= 3:
            if not (len(stripped) > 2 and stripped.endswith("$$")):
                in_math = True
            continue

        md = _MD_HEADING_RE.match(line)
        if md:
            level = len(md.group(1))
            if level <= 3:
                outlines.append((index + 1, md.group(2).strip(), level))
            continue
        academic = _academic_heading(line)
        if academic is not None:
            title, level = academic
            # Plain academic heading: rewrite as Markdown so the block parser
            # does not also emit the heading text as a paragraph.
            lines[index] = f"#{'#' * (level - 1)} {title}"
            outlines.append((index + 1, title, level))

    return "\n".join(lines), outlines


def _flatten_page_blocks(prepared_markdown: str, page_number: int) -> list[ParsedBlock]:
    parsed = parse_markdown(prepared_markdown, title="")
    blocks: list[ParsedBlock] = []
    for chapter in parsed.chapters:
        for block in chapter.blocks:
            locator = dict(block.locator or {})
            locator["page_start"] = page_number
            locator["page_end"] = page_number
            blocks.append(
                ParsedBlock(
                    block_type=block.block_type,
                    source_text=block.source_text,
                    locator=locator,
                    translatable=block.translatable,
                )
            )
    return blocks


def _mark_references(chapter: ParsedChapter) -> None:
    if chapter.locator is None:
        chapter.locator = {}
    if _REFERENCES_RE.search(chapter.title):
        chapter.locator["is_references"] = True


def _finalize_chapter_locators(chapters: list[ParsedChapter]) -> None:
    for chapter in chapters:
        if chapter.locator is None:
            chapter.locator = {}
        _mark_references(chapter)
        if not chapter.blocks:
            chapter.locator.setdefault("page_end", chapter.locator.get("page_start", 1))
            continue
        pages = [
            block.locator.get("page_start", chapter.locator.get("page_start", 1))
            for block in chapter.blocks
            if block.locator
        ]
        if pages:
            chapter.locator["page_end"] = max(pages)
            chapter.locator["page_start"] = chapter.locator.get(
                "page_start", min(pages)
            )
        last_block = chapter.blocks[-1]
        if last_block.locator and "end_line" in last_block.locator:
            chapter.locator["end_line"] = last_block.locator["end_line"]


def _build_outline_chapters(
    outline: list[tuple[str, int, int]], total_pages: int
) -> tuple[list[ParsedChapter], list[dict[str, Any]]]:
    chapters: list[ParsedChapter] = []
    stack: list[tuple[int, str]] = []
    normalized: list[dict[str, Any]] = []
    for index, (title, level, page) in enumerate(outline):
        level = max(1, int(level))
        page = max(1, int(page))
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_key = stack[-1][1] if stack else None
        key = f"ch-{index + 1}"
        chapters.append(
            ParsedChapter(
                chapter_key=key,
                title=title,
                level=level,
                parent_key=parent_key,
                locator={"page_start": page},
                blocks=[],
            )
        )
        stack.append((level, key))
        normalized.append({"key": key, "page": page})
    for index, entry in enumerate(normalized):
        next_start = (
            normalized[index + 1]["page"] if index + 1 < len(normalized) else None
        )
        if next_start is not None and next_start > entry["page"]:
            page_end = max(entry["page"], min(total_pages, next_start - 1))
        elif next_start == entry["page"]:
            page_end = entry["page"]
        else:
            page_end = max(entry["page"], total_pages)
        chapters[index].locator["page_end"] = page_end
    return chapters, normalized


def _parse_with_outline(
    outline: list[tuple[str, int, int]], pages: list[str]
) -> tuple[list[ParsedChapter], ParsedChapter | None]:
    total_pages = max(len(pages), max((int(page) for _, _, page in outline), default=1))
    chapters, normalized = _build_outline_chapters(outline, total_pages)
    active_index = -1
    orphan_blocks: list[ParsedBlock] = []
    for page_number in range(1, total_pages + 1):
        while (
            active_index + 1 < len(normalized)
            and normalized[active_index + 1]["page"] <= page_number
        ):
            active_index += 1
        raw = pages[page_number - 1] if page_number - 1 < len(pages) else ""
        blocks = _flatten_page_blocks(raw, page_number)
        if active_index >= 0:
            chapters[active_index].blocks.extend(blocks)
        else:
            orphan_blocks.extend(blocks)
    preface = None
    if orphan_blocks:
        preface = ParsedChapter(
            chapter_key="preface",
            title="前言",
            level=1,
            parent_key=None,
            locator={
                "page_start": min(
                    block.locator["page_start"] for block in orphan_blocks
                ),
                "page_end": max(block.locator["page_end"] for block in orphan_blocks),
            },
            blocks=orphan_blocks,
        )
    _finalize_chapter_locators(chapters)
    return chapters, preface


def _parse_academic_fallback(
    pages: list[str],
) -> tuple[list[ParsedChapter], ParsedChapter | None]:
    chapters: list[ParsedChapter] = []
    stack: list[tuple[int, str]] = []
    current: ParsedChapter | None = None
    orphan_blocks: list[ParsedBlock] = []

    for page_index, raw in enumerate(pages, start=1):
        prepared, outlines = _prepare_page(raw)
        blocks = _flatten_page_blocks(prepared, page_index)
        events: list[tuple[int, int, str, Any]] = []
        for line_number, title, level in outlines:
            events.append((line_number, 0, "heading", (title, level)))
        for block in blocks:
            line_number = int((block.locator or {}).get("start_line", 0))
            events.append((line_number, 1, "block", block))
        events.sort(key=lambda event: (event[0], event[1]))
        for line_number, _, kind, payload in events:
            if kind == "heading":
                title, level = payload
                while stack and stack[-1][0] >= level:
                    stack.pop()
                parent_key = stack[-1][1] if stack else None
                current = ParsedChapter(
                    chapter_key=f"ch-{len(chapters) + 1}",
                    title=title,
                    level=max(1, int(level)),
                    parent_key=parent_key,
                    locator={
                        "page_start": page_index,
                        "page_end": page_index,
                        "start_line": line_number,
                    },
                    blocks=[],
                )
                chapters.append(current)
                stack.append((level, current.chapter_key))
            elif current is not None:
                current.blocks.append(payload)
            else:
                orphan_blocks.append(payload)

    preface = None
    if orphan_blocks:
        preface = ParsedChapter(
            chapter_key="preface",
            title="前言",
            level=1,
            parent_key=None,
            locator={
                "page_start": min(
                    block.locator["page_start"] for block in orphan_blocks
                ),
                "page_end": max(block.locator["page_end"] for block in orphan_blocks),
            },
            blocks=orphan_blocks,
        )
    _finalize_chapter_locators(chapters)
    return chapters, preface


def _split_headingless_pages(pages: list[str]) -> list[ParsedChapter]:
    all_blocks: list[ParsedBlock] = []
    for page_index, raw in enumerate(pages, start=1):
        all_blocks.extend(_flatten_page_blocks(raw, page_index))
    chapters: list[ParsedChapter] = []
    current_blocks: list[ParsedBlock] = []
    current_words = 0

    def flush() -> None:
        nonlocal current_blocks, current_words
        if not current_blocks:
            return
        number = len(chapters) + 1
        chapters.append(
            ParsedChapter(
                chapter_key=f"section-{number}",
                title=f"第 {number} 节",
                level=1,
                parent_key=None,
                locator={
                    "page_start": current_blocks[0].locator["page_start"],
                    "page_end": current_blocks[-1].locator["page_end"],
                },
                blocks=current_blocks,
            )
        )
        current_blocks = []
        current_words = 0

    for block in all_blocks:
        words = len(re.findall(r"\w+", block.source_text))
        if current_blocks and current_words + words > 3000:
            flush()
        current_blocks.append(block)
        current_words += words
    flush()
    return chapters


def parse_pdf(file_path: str | Path) -> ParsedBook:
    """Parse a PDF preserving Docling formulas/tables and native outline pages."""

    path = Path(file_path)
    cache_token = _PDF_READER_CACHE.set({})
    try:
        return _parse_pdf_cached(path)
    finally:
        _PDF_READER_CACHE.reset(cache_token)


def _parse_pdf_cached(path: Path) -> ParsedBook:
    outline = _extract_pdf_outline(path)
    raw_pages = _extract_pdf_markdown_pages(path)
    if isinstance(raw_pages, dict):
        pages = [str(raw_pages[key] or "") for key in sorted(raw_pages.keys())]
    elif isinstance(raw_pages, str):
        marked = _split_page_markers(raw_pages)
        pages = marked if marked is not None else [raw_pages]
    else:
        pages = [str(page or "") for page in (raw_pages or [])]

    if not pages and not outline:
        raise ValueError("Unable to extract readable PDF content")

    normalized_outline: list[tuple[str, int, int]] = []
    for entry in outline:
        if isinstance(entry, dict):
            title = entry.get("title")
            level = entry.get("level", 1)
            page = entry.get("page", entry.get("page_start", 1))
        else:
            title, level, page = entry
        if isinstance(title, str) and title.strip():
            normalized_outline.append(
                (title.strip(), max(1, int(level)), max(1, int(page)))
            )

    if normalized_outline:
        chapters, preface = _parse_with_outline(normalized_outline, pages)
    else:
        chapters, preface = _parse_academic_fallback(pages)
        if not chapters and not preface:
            chapters = _split_headingless_pages(pages)
            preface = None
    if preface is not None:
        chapters.insert(0, preface)

    metadata_title, author = _extract_pdf_metadata(path)
    title = metadata_title or path.stem or "Untitled"
    all_text = "\n".join(
        block.source_text for chapter in chapters for block in chapter.blocks
    )
    return ParsedBook(
        title=title,
        kind="article",
        format="pdf",
        source_lang=detect_source_lang(all_text),
        author=author,
        metadata={"page_count": len(pages)},
        chapters=chapters,
    )


parse_pdf_book = parse_pdf
