# ruff: noqa: RUF001
"""On-demand ZenKB paginated text parsing into the normalized Reader model."""

from __future__ import annotations

import re
from typing import Any

from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import (
    ParsedBlock,
    ParsedBook,
    ParsedChapter,
    detect_source_lang,
)

_MD_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_CHAPTER_RE = re.compile(r"^chapter\s+(?:\d+|[ivxlcdm]+)\b(.*)$", re.IGNORECASE)
_CHINESE_CHAPTER_RE = re.compile(
    r"^第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[章节回卷部篇]"
    r"(?:\s*[:：\-—]?\s*.{0,100})?$"
)
_PAGE_MARKER_RE = re.compile(
    r"^[ \t]*(?:<!--[ \t]*)?(?:-{2,}[ \t]*)?(?:#{1,6}[ \t]+)?"
    r"(?:Page|PAGE|page)[ \t]+(\d+)(?:[ \t]*-{2,})?(?:[ \t]*-->)?[ \t]*$"
    r"|^[ \t]*\[(?:Page|page|PAGE)[ \t]+(\d+)\][ \t]*$",
    re.MULTILINE,
)


def _page_text(page: Any) -> str:
    if isinstance(page, str):
        return page
    if isinstance(page, dict):
        for key in ("text", "content", "markdown"):
            value = page.get(key)
            if isinstance(value, str):
                return value
            if isinstance(value, list):
                parts: list[str] = []
                for item in value:
                    if isinstance(item, str):
                        parts.append(item)
                    elif isinstance(item, dict):
                        text = item.get("text") or item.get("content")
                        if isinstance(text, str):
                            parts.append(text)
                return "\n".join(parts)
    return ""


def _explicit_page_number(page: Any) -> int | None:
    if not isinstance(page, dict):
        return None
    for key in ("page_start", "page_number", "page_no", "page"):
        value = page.get(key)
        if isinstance(value, bool) or value is None:
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed >= 1:
            return parsed
    return None


def _split_page_segments(text: str, default_page: int) -> list[tuple[int, str]]:
    matches = list(_PAGE_MARKER_RE.finditer(text))
    if matches:
        segments: list[tuple[int, str]] = []
        prefix = text[: matches[0].start()].strip("\r\n")
        if prefix.strip():
            segments.append((default_page, prefix))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            number = int(match.group(1) or match.group(2))
            segments.append((max(1, number), text[match.end() : end].strip("\r\n")))
        return segments
    if "\f" in text:
        return [
            (default_page + index, part.strip("\r\n"))
            for index, part in enumerate(text.split("\f"))
            if part.strip()
        ]
    return [(default_page, text)]


def _zenkb_heading(line: str) -> tuple[str, int] | None:
    stripped = line.strip()
    if not stripped or len(stripped) > 140:
        return None
    chapter = _CHAPTER_RE.match(stripped)
    if chapter:
        rest = chapter.group(1).strip()
        if not rest or rest[0] in ":.-–—" or rest[0].isupper() or rest[0].isdigit():
            return stripped, 1
    if _CHINESE_CHAPTER_RE.match(stripped):
        return stripped, 1
    return None


def _prepare_page(text: str) -> tuple[str, list[tuple[int, str, int]]]:
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headings: list[tuple[int, str, int]] = []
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
                headings.append((index + 1, md.group(2).strip(), level))
            continue
        chapter = _zenkb_heading(line)
        if chapter is not None:
            title, level = chapter
            lines[index] = "# " + title
            headings.append((index + 1, title, level))
    return "\n".join(lines), headings


def _page_blocks(prepared_markdown: str, page_number: int) -> list[ParsedBlock]:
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


def _split_oversized_block(
    block: ParsedBlock, max_words: int = 2800
) -> list[ParsedBlock]:
    tokens = re.findall(r"\S+", block.source_text)
    if len(tokens) <= max_words or block.block_type in {"code", "math"}:
        return [block]
    return [
        ParsedBlock(
            block_type=block.block_type,
            source_text=" ".join(tokens[offset : offset + max_words]),
            locator=dict(block.locator) if block.locator else None,
            translatable=block.translatable,
        )
        for offset in range(0, len(tokens), max_words)
    ]


def _split_headingless(blocks: list[ParsedBlock]) -> list[ParsedChapter]:
    expanded: list[ParsedBlock] = []
    for block in blocks:
        expanded.extend(_split_oversized_block(block))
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

    for block in expanded:
        words = len(re.findall(r"\w+", block.source_text))
        if current_blocks and current_words + words > 3000:
            flush()
        current_blocks.append(block)
        current_words += words
    flush()
    return chapters


async def parse_zenkb_document(
    client: Any,
    document_id: str,
    revision_id: str,
    title: str | None = None,
    kind: str = "article",
    author: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ParsedBook:
    """Consume all ZenKB content pages and build page-located chapters."""

    fetched_pages: list[Any] = []
    async for page in client.iter_document_content(
        document_id=document_id, revision_id=revision_id
    ):
        fetched_pages.append(page)
    if not fetched_pages:
        raise ValueError("ZenKB returned no document content")

    chapters: list[ParsedChapter] = []
    stack: list[tuple[int, str]] = []
    current: ParsedChapter | None = None
    orphan_blocks: list[ParsedBlock] = []
    first_h1: str | None = None

    for page_index, page in enumerate(fetched_pages, start=1):
        text = _page_text(page)
        if not text.strip():
            continue
        default_page = _explicit_page_number(page) or page_index
        for page_number, segment in _split_page_segments(text, default_page):
            if not segment.strip():
                continue
            prepared, headings = _prepare_page(segment)
            blocks = _page_blocks(prepared, page_number)
            events: list[tuple[int, int, str, Any]] = []
            for line_number, heading_title, level in headings:
                events.append((line_number, 0, "heading", (heading_title, level)))
            for block in blocks:
                events.append(
                    (
                        int((block.locator or {}).get("start_line", 0)),
                        1,
                        "block",
                        block,
                    )
                )
            events.sort(key=lambda event: (event[0], event[1]))
            for line_number, _, event_kind, payload in events:
                if event_kind == "heading":
                    heading_title, level = payload
                    if first_h1 is None and level == 1:
                        first_h1 = heading_title
                    while stack and stack[-1][0] >= level:
                        stack.pop()
                    parent_key = stack[-1][1] if stack else None
                    chapter_key = f"ch-{len(chapters) + 1}"
                    current = ParsedChapter(
                        chapter_key=chapter_key,
                        title=heading_title,
                        level=max(1, int(level)),
                        parent_key=parent_key,
                        locator={
                            "page_start": page_number,
                            "page_end": page_number,
                            "start_line": line_number,
                        },
                        blocks=[],
                    )
                    chapters.append(current)
                    stack.append((level, chapter_key))
                elif current is not None:
                    current.blocks.append(payload)
                else:
                    orphan_blocks.append(payload)

    preface: ParsedChapter | None = None
    if chapters:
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
                    "page_end": max(
                        block.locator["page_end"] for block in orphan_blocks
                    ),
                },
                blocks=orphan_blocks,
            )
            chapters.insert(0, preface)
    elif orphan_blocks:
        chapters = _split_headingless(orphan_blocks)

    for chapter in chapters:
        if chapter.locator is None:
            chapter.locator = {}
        if chapter.blocks:
            chapter.locator["page_end"] = max(
                block.locator.get("page_end", chapter.locator["page_start"])
                for block in chapter.blocks
            )
            last_block_locator = chapter.blocks[-1].locator or {}
            if "end_line" in last_block_locator:
                chapter.locator["end_line"] = last_block_locator["end_line"]
        else:
            chapter.locator.setdefault("page_end", chapter.locator.get("page_start", 1))

    all_text = "\n".join(
        block.source_text for chapter in chapters for block in chapter.blocks
    )
    merged_metadata = dict(metadata or {})
    merged_metadata.update(
        {
            "document_id": document_id,
            "source_revision_id": revision_id,
            "pagination_pages": len(fetched_pages),
        }
    )
    return ParsedBook(
        title=title or first_h1 or "Untitled",
        kind=kind,
        format="zenkb_text",
        source_lang=detect_source_lang(all_text),
        author=author,
        metadata=merged_metadata,
        chapters=chapters,
    )


parse_zenkb = parse_zenkb_document
