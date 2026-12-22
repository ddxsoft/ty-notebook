"""Resolve precise reader positions from citation locator hints and quotes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Chunk, ReaderBlock, ReaderChapter, ReaderItem

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\u2060\ufeff]")
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_EN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "with",
    }
)


def _normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = _ZERO_WIDTH_RE.sub("", text).replace("\u00ad", "")
    return re.sub(r"\s+", " ", text).strip()


def _tokens(normalized_text: str) -> set[str]:
    tokens = _TOKEN_RE.findall(normalized_text)
    meaningful = {token for token in tokens if token not in _EN_STOPWORDS}
    return meaningful or set(tokens)


def _quote_match_score(quote: str, text: str) -> float:
    """Score a normalized quote against candidate block text in ``[0, 1]``."""

    normalized_quote = _normalize_text(quote)
    normalized_text = _normalize_text(text)
    if not normalized_quote or not normalized_text:
        return 0.0
    if normalized_quote == normalized_text:
        return 1.0
    if normalized_quote in normalized_text:
        return 0.95 + 0.04 * min(len(normalized_quote) / len(normalized_text), 1.0)
    if normalized_text in normalized_quote:
        return 0.80 + 0.09 * min(len(normalized_text) / len(normalized_quote), 1.0)

    quote_tokens = _tokens(normalized_quote)
    text_tokens = _tokens(normalized_text)
    if not quote_tokens or not text_tokens:
        return 0.0
    overlap = quote_tokens & text_tokens
    if not overlap:
        return 0.0
    recall = len(overlap) / len(quote_tokens)
    precision = len(overlap) / len(text_tokens)
    return 0.79 * recall * (0.5 + 0.5 * precision)


def _locator_int(locator: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = locator.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value)
    return None


def _page_range(locator: dict[str, Any]) -> tuple[int, int] | None:
    start = _locator_int(locator, "page_start", "page")
    if start is None:
        return None
    end = _locator_int(locator, "page_end")
    if end is None or end < start:
        end = start
    return start, end


def _line_range(locator: dict[str, Any]) -> tuple[int, int] | None:
    start = _locator_int(locator, "start_line", "line_start")
    if start is None:
        return None
    end = _locator_int(locator, "end_line", "line_end")
    if end is None or end < start:
        end = start
    return start, end


def _best_quote_candidate(
    blocks: Iterable[ReaderBlock], quote: str | None, *, require_match: bool
) -> ReaderBlock | None:
    candidates = list(blocks)
    if not candidates:
        return None
    normalized_quote = _normalize_text(quote)
    if not normalized_quote:
        return None if require_match else candidates[0]
    best: ReaderBlock | None = None
    best_score = 0.0
    for block in candidates:
        score = _quote_match_score(normalized_quote, block.source_text)
        if score > best_score:
            best = block
            best_score = score
    if best is None:
        return None if require_match else candidates[0]
    return best


def _best_chunk_block(blocks: list[ReaderBlock], chunk_text: str) -> ReaderBlock | None:
    normalized_chunk = _normalize_text(chunk_text)
    if not normalized_chunk:
        return None
    normalized_blocks = [
        (block, _normalize_text(block.source_text)) for block in blocks
    ]
    for block, normalized_text in normalized_blocks:
        if normalized_text and normalized_text == normalized_chunk:
            return block

    contained: list[tuple[int, int, ReaderBlock]] = []
    for index, (block, normalized_text) in enumerate(normalized_blocks):
        if normalized_text:
            position = normalized_chunk.find(normalized_text)
            if position >= 0:
                contained.append((position, index, block))
    if contained:
        contained.sort(key=lambda item: (item[0], item[1]))
        return contained[0][2]

    covering: list[tuple[float, ReaderBlock]] = []
    for block, normalized_text in normalized_blocks:
        if normalized_text and normalized_chunk in normalized_text:
            covering.append((len(normalized_chunk) / len(normalized_text), block))
    if covering:
        return max(covering, key=lambda item: item[0])[1]

    best: ReaderBlock | None = None
    best_score = 0.0
    for block, _ in normalized_blocks:
        score = _quote_match_score(normalized_chunk, block.source_text)
        if score > best_score:
            best = block
            best_score = score
    return best


async def _load_blocks(session: AsyncSession, item_id: int) -> list[ReaderBlock]:
    result = await session.execute(
        select(ReaderBlock)
        .join(ReaderChapter, ReaderBlock.chapter_id == ReaderChapter.id)
        .where(ReaderBlock.reader_item_id == item_id)
        .order_by(
            ReaderChapter.order_index,
            ReaderChapter.id,
            ReaderBlock.order_index,
            ReaderBlock.id,
        )
    )
    return list(result.scalars().all())


async def _load_chapters(session: AsyncSession, item_id: int) -> list[ReaderChapter]:
    result = await session.execute(
        select(ReaderChapter)
        .where(ReaderChapter.reader_item_id == item_id)
        .order_by(ReaderChapter.order_index, ReaderChapter.id)
    )
    return list(result.scalars().all())


async def _match_local_chunk(
    session: AsyncSession,
    item: ReaderItem,
    blocks: list[ReaderBlock],
    chunk_id: str,
) -> ReaderBlock | None:
    if item.source_type not in {"local_document", "local"}:
        return None
    if not chunk_id.isdigit():
        return None
    numeric_chunk_id = int(chunk_id)
    if numeric_chunk_id <= 0:
        return None
    try:
        source_document_id = int(str(item.source_id))
    except (TypeError, ValueError):
        return None
    result = await session.execute(select(Chunk).where(Chunk.id == numeric_chunk_id))
    chunk = result.scalars().first()
    if chunk is None or getattr(chunk, "document_id", None) != source_document_id:
        return None
    return _best_chunk_block(blocks, str(getattr(chunk, "content", "") or ""))


async def resolve_reader_position(
    session: AsyncSession,
    item: ReaderItem,
    *,
    page: int | None = None,
    start_line: int | None = None,
    chunk_id: str | None = None,
    quote: str | None = None,
) -> tuple[int | None, int | None]:
    """Locate ``(chapter_id, block_id)`` using strict citation-hint priority.

    Priority: exact chunk id, local chunk text, line range, page range (quote
    breaks ties on the same page), chapter page fallback, then a book-wide
    normalized quote search. Missing or stale hints safely fall through.
    """

    blocks = await _load_blocks(session, item.id)
    if not blocks:
        return None, None

    normalized_chunk_id = str(chunk_id or "").strip()
    if normalized_chunk_id:
        for block in blocks:
            locator = block.locator or {}
            candidate = locator.get("chunk_id") or locator.get("chunk")
            if candidate is not None and str(candidate) == normalized_chunk_id:
                return block.chapter_id, block.id
        local_match = await _match_local_chunk(
            session, item, blocks, normalized_chunk_id
        )
        if local_match is not None:
            return local_match.chapter_id, local_match.id

    if start_line is not None:
        in_range: list[ReaderBlock] = []
        for block in blocks:
            line_range = _line_range(block.locator or {})
            if line_range is not None and line_range[0] <= start_line <= line_range[1]:
                in_range.append(block)
        if in_range:
            chosen = _best_quote_candidate(in_range, quote, require_match=False)
            if chosen is not None:
                return chosen.chapter_id, chosen.id

    if page is not None:
        on_page: list[ReaderBlock] = []
        for block in blocks:
            page_range = _page_range(block.locator or {})
            if page_range is not None and page_range[0] <= page <= page_range[1]:
                on_page.append(block)
        if on_page:
            chosen = _best_quote_candidate(on_page, quote, require_match=False)
            if chosen is not None:
                return chosen.chapter_id, chosen.id

        chapters = await _load_chapters(session, item.id)
        for chapter in chapters:
            page_range = _page_range(chapter.locator or {})
            if page_range is None or not (page_range[0] <= page <= page_range[1]):
                continue
            chapter_blocks = [
                block for block in blocks if block.chapter_id == chapter.id
            ]
            return (
                chapter.id,
                chapter_blocks[0].id if chapter_blocks else None,
            )

    normalized_quote = _normalize_text(quote)
    if normalized_quote:
        chosen = _best_quote_candidate(blocks, normalized_quote, require_match=True)
        if chosen is not None:
            return chosen.chapter_id, chosen.id
    return None, None
