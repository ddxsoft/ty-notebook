# ruff: noqa: RUF001
"""A small, deterministic Markdown block parser for the Reader Layer.

The parser deliberately understands only the structural subset needed for
reading: ATX headings, fenced code, display math, GFM tables, blockquotes,
lists and paragraphs. It never interprets headings inside code or math.
"""

from __future__ import annotations

import re
from typing import Any

from app.services.reader.models import (
    ParsedBlock,
    ParsedBook,
    ParsedChapter,
    detect_source_lang,
)

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_LIST_RE = re.compile(r"^\s*(?:[-+*]|\d+[.)])[ \t]+")
_TABLE_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?。！？])[\s]+")

HEADINGLESS_TARGET_CHARS = 4000


def _table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_separator(line: str) -> bool:
    if "|" not in line:
        return False
    cells = _table_cells(line)
    return bool(cells) and all(_TABLE_SEPARATOR_CELL_RE.match(cell) for cell in cells)


def _is_table_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines) or "|" not in lines[index]:
        return False
    return _is_table_separator(lines[index + 1])


def _is_math_start(line: str) -> bool:
    return line.lstrip(" ").startswith("$$") and len(line) - len(line.lstrip(" ")) <= 3


def _is_blockquote(line: str) -> bool:
    stripped = line.lstrip(" ")
    return len(line) - len(stripped) <= 3 and stripped.startswith(">")


def _closing_fence(line: str, fence_char: str, fence_length: int) -> bool:
    match = re.match(
        r"^ {0,3}(" + re.escape(fence_char) + r"{" + str(fence_length) + r",})[ \t]*$",
        line,
    )
    return match is not None


def _line_locator(start: int, end_exclusive: int) -> dict[str, int]:
    return {"start_line": start + 1, "end_line": end_exclusive}


def _append_block(
    target: list[ParsedBlock],
    block_type: str,
    text: str,
    start: int,
    end_exclusive: int,
    *,
    translatable: bool = True,
) -> None:
    if not text.strip():
        return
    target.append(
        ParsedBlock(
            block_type=block_type,
            source_text=text.strip(),
            locator=_line_locator(start, end_exclusive),
            translatable=translatable,
        )
    )


def _split_large_block(
    block: ParsedBlock, max_chars: int = HEADINGLESS_TARGET_CHARS - 200
) -> list[ParsedBlock]:
    """Split an oversized prose block on paragraph/sentence boundaries."""

    if len(block.source_text) <= max_chars or block.block_type in {"code", "math"}:
        return [block]
    pieces: list[str] = []
    for paragraph in re.split(r"\n\s*\n", block.source_text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
            continue
        sentences = [
            part.strip()
            for part in _SENTENCE_BOUNDARY_RE.split(paragraph)
            if part.strip()
        ]
        buffer = ""
        for sentence in sentences:
            if len(sentence) > max_chars:
                if buffer:
                    pieces.append(buffer)
                    buffer = ""
                pieces.extend(
                    sentence[offset : offset + max_chars]
                    for offset in range(0, len(sentence), max_chars)
                )
                continue
            candidate = f"{buffer} {sentence}".strip() if buffer else sentence
            if buffer and len(candidate) > max_chars:
                pieces.append(buffer)
                buffer = sentence
            else:
                buffer = candidate
        if buffer:
            pieces.append(buffer)
    if not pieces:
        return [block]
    return [
        ParsedBlock(
            block_type=block.block_type,
            source_text=piece,
            locator=dict(block.locator) if block.locator else None,
            translatable=block.translatable,
        )
        for piece in pieces
    ]


def _split_headingless(blocks: list[ParsedBlock]) -> list[ParsedChapter]:
    expanded: list[ParsedBlock] = []
    for block in blocks:
        expanded.extend(_split_large_block(block))
    chapters: list[ParsedChapter] = []
    current_blocks: list[ParsedBlock] = []
    current_chars = 0

    def flush() -> None:
        nonlocal current_blocks, current_chars
        if not current_blocks:
            return
        index = len(chapters) + 1
        locator: dict[str, Any] = {}
        first_locator = current_blocks[0].locator or {}
        last_locator = current_blocks[-1].locator or {}
        if "start_line" in first_locator:
            locator["start_line"] = first_locator["start_line"]
        if "end_line" in last_locator:
            locator["end_line"] = last_locator["end_line"]
        chapters.append(
            ParsedChapter(
                chapter_key=f"section-{index}",
                title=f"第 {index} 节",
                level=1,
                parent_key=None,
                locator=locator or None,
                blocks=current_blocks,
            )
        )
        current_blocks = []
        current_chars = 0

    for block in expanded:
        if (
            current_blocks
            and current_chars + len(block.source_text) > HEADINGLESS_TARGET_CHARS
        ):
            flush()
        current_blocks.append(block)
        current_chars += len(block.source_text)
    flush()
    return chapters


def parse_markdown(
    markdown: str,
    *,
    title: str | None = None,
    kind: str = "article",
    format: str = "markdown",
    author: str | None = None,
    source_lang: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ParsedBook:
    """Parse Markdown into a normalized :class:`ParsedBook`."""

    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    chapters: list[ParsedChapter] = []
    orphan_blocks: list[ParsedBlock] = []
    heading_stack: list[tuple[int, str]] = []
    current: ParsedChapter | None = None
    first_h1: str | None = None
    chapter_counter = 0
    index = 0

    def active_blocks() -> list[ParsedBlock]:
        return current.blocks if current is not None else orphan_blocks

    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence = fence_match.group(1)
            fence_char = fence[0]
            start = index
            index += 1
            while index < len(lines) and not _closing_fence(
                lines[index], fence_char, len(fence)
            ):
                index += 1
            if index < len(lines):
                index += 1
            _append_block(
                active_blocks(),
                "code",
                "\n".join(lines[start:index]),
                start,
                index,
                translatable=False,
            )
            continue

        if _is_math_start(line):
            start = index
            stripped = line.strip()
            if len(stripped) > 2 and stripped.endswith("$$"):
                index += 1
            else:
                index += 1
                while index < len(lines):
                    if lines[index].strip().endswith("$$"):
                        index += 1
                        break
                    index += 1
            _append_block(
                active_blocks(),
                "math",
                "\n".join(lines[start:index]),
                start,
                index,
                translatable=False,
            )
            continue

        if _is_blockquote(line):
            start = index
            index += 1
            while index < len(lines) and _is_blockquote(lines[index]):
                index += 1
            _append_block(
                active_blocks(),
                "quote",
                "\n".join(lines[start:index]),
                start,
                index,
            )
            continue

        if _is_table_start(lines, index):
            start = index
            index += 2
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                index += 1
            _append_block(
                active_blocks(),
                "table",
                "\n".join(lines[start:index]),
                start,
                index,
            )
            continue

        if _LIST_RE.match(line):
            start = index
            index += 1
            while index < len(lines) and lines[index].strip():
                if _LIST_RE.match(lines[index]):
                    index += 1
                    continue
                candidate = lines[index]
                if candidate.startswith("  ") or candidate.startswith("\t"):
                    index += 1
                    continue
                break
            _append_block(
                active_blocks(),
                "list",
                "\n".join(lines[start:index]),
                start,
                index,
            )
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            heading_title = heading_match.group(2).strip()
            if level == 1 and first_h1 is None:
                first_h1 = heading_title
            if level <= 3:
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                parent_key = heading_stack[-1][1] if heading_stack else None
                chapter_counter += 1
                chapter_key = f"ch-{chapter_counter}"
                current = ParsedChapter(
                    chapter_key=chapter_key,
                    title=heading_title,
                    level=level,
                    parent_key=parent_key,
                    locator={"start_line": index + 1},
                    blocks=[],
                )
                chapters.append(current)
                heading_stack.append((level, chapter_key))
            else:
                active_blocks().append(
                    ParsedBlock(
                        block_type="heading",
                        source_text=line.strip(),
                        locator=_line_locator(index, index + 1),
                    )
                )
            index += 1
            continue

        start = index
        index += 1
        while index < len(lines) and lines[index].strip():
            candidate = lines[index]
            if (
                _HEADING_RE.match(candidate)
                or _FENCE_OPEN_RE.match(candidate)
                or _is_math_start(candidate)
                or _is_blockquote(candidate)
                or _LIST_RE.match(candidate)
                or _is_table_start(lines, index)
            ):
                break
            index += 1
        _append_block(
            active_blocks(),
            "paragraph",
            "\n".join(lines[start:index]),
            start,
            index,
        )

    if chapters:
        if orphan_blocks:
            chapter_counter += 1
            preface_locator: dict[str, Any] = {}
            first_locator = orphan_blocks[0].locator or {}
            last_locator = orphan_blocks[-1].locator or {}
            if "start_line" in first_locator:
                preface_locator["start_line"] = first_locator["start_line"]
            if "end_line" in last_locator:
                preface_locator["end_line"] = last_locator["end_line"]
            chapters.insert(
                0,
                ParsedChapter(
                    chapter_key="preface",
                    title="前言",
                    level=1,
                    parent_key=None,
                    locator=preface_locator or None,
                    blocks=orphan_blocks,
                ),
            )
        for chapter in chapters:
            if chapter.locator is not None:
                last_line = max(
                    (
                        int((block.locator or {}).get("end_line", 0))
                        for block in chapter.blocks
                    ),
                    default=0,
                )
                if last_line:
                    chapter.locator["end_line"] = last_line
    elif orphan_blocks:
        chapters = _split_headingless(orphan_blocks)

    return ParsedBook(
        title=title or first_h1 or "Untitled",
        kind=kind,
        format=format,
        source_lang=source_lang or detect_source_lang(text),
        author=author,
        metadata=dict(metadata or {}),
        chapters=chapters,
    )


class MarkdownParser:
    """Compatibility wrapper for callers preferring an object interface."""

    @staticmethod
    def parse(markdown: str, **kwargs: Any) -> ParsedBook:
        return parse_markdown(markdown, **kwargs)
