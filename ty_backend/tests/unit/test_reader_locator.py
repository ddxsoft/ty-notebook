"""Behavioral tests for exact Reader position resolution."""

from __future__ import annotations

from collections import deque

import pytest

from app.db import Chunk, ReaderBlock, ReaderChapter, ReaderItem


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)

    def first(self):
        return self._values[0] if self._values else None


class _Result:
    def __init__(self, scalars):
        self._scalars = list(scalars)

    def scalars(self):
        return _Scalars(self._scalars)


class _QueueSession:
    """Return complete ORM collections in the order the locator requests them."""

    def __init__(self, *collections):
        self.results = deque(_Result(values) for values in collections)

    async def execute(self, statement):
        assert self.results, "locator executed an unexpected extra query"
        return self.results.popleft()


def _item(*, item_id=10, source_type="zenkb", source_id="doc-1"):
    return ReaderItem(
        id=item_id,
        search_space_id=5,
        source_type=source_type,
        source_id=source_id,
        title="Locator Test",
        kind="book",
        format="zenkb_text" if source_type == "zenkb" else "markdown",
        source_lang="en",
        parse_status="ready",
    )


def _block(
    block_id,
    chapter_id,
    text,
    *,
    order_index=0,
    locator=None,
):
    return ReaderBlock(
        id=block_id,
        reader_item_id=10,
        chapter_id=chapter_id,
        order_index=order_index,
        block_type="paragraph",
        source_text=text,
        content_hash=f"hash-{block_id}",
        locator=locator,
        translatable=True,
    )


@pytest.mark.asyncio
async def test_locator_matches_exact_zenkb_chunk_id():
    from app.services.reader.locator import resolve_reader_position

    blocks = [
        _block(
            101,
            21,
            "First chunk.",
            locator={"chunk_id": "zk-chunk-1", "page_start": 12, "page_end": 12},
        ),
        _block(
            102,
            22,
            "Target chunk.",
            locator={"chunk_id": "zk-chunk-2", "page_start": 12, "page_end": 12},
        ),
    ]
    session = _QueueSession(blocks)

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(),
        page=1,
        quote="First chunk.",
        chunk_id="zk-chunk-2",
    )

    assert (chapter_id, block_id) == (22, 102)


@pytest.mark.asyncio
async def test_locator_matches_local_numeric_chunk_id_via_chunk_text():
    from app.services.reader.locator import resolve_reader_position

    blocks = [
        _block(101, 21, "Unrelated preface."),
        _block(102, 21, "Energy is conserved in an isolated system."),
    ]
    chunk = Chunk(
        id=123,
        document_id=12,
        content="  ENERGY   is conserved\nin an isolated system. ",
    )
    session = _QueueSession(blocks, [chunk])

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(source_type="local_document", source_id="12"),
        chunk_id="123",
    )

    assert (chapter_id, block_id) == (21, 102)


@pytest.mark.asyncio
async def test_locator_matches_start_line_range():
    from app.services.reader.locator import resolve_reader_position

    blocks = [
        _block(
            101,
            21,
            "Opening line.",
            locator={"start_line": 1, "end_line": 3},
        ),
        _block(
            102,
            21,
            "def solve():\n    return 42",
            order_index=1,
            locator={"start_line": 5, "end_line": 8},
        ),
        _block(
            103,
            21,
            "Closing line.",
            order_index=2,
            locator={"start_line": 10, "end_line": 11},
        ),
    ]
    session = _QueueSession(blocks)

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(source_type="uploaded_book", source_id="src-1"),
        page=1,
        start_line=7,
    )

    assert (chapter_id, block_id) == (21, 102)


@pytest.mark.asyncio
async def test_locator_uses_quote_tie_breaker_within_same_page():
    from app.services.reader.locator import resolve_reader_position

    page = {"page_start": 12, "page_end": 12}
    blocks = [
        _block(101, 21, "An unrelated opening paragraph on this page.", locator=page),
        _block(
            102,
            21,
            "The constitutive relation links stress and strain in solids.",
            order_index=1,
            locator=page,
        ),
        _block(
            103,
            21,
            "The final paragraph continues the discussion.",
            order_index=2,
            locator=page,
        ),
    ]
    session = _QueueSession(blocks)

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(),
        page=12,
        quote="constitutive relation links stress",
    )

    assert (chapter_id, block_id) == (21, 102)


@pytest.mark.asyncio
async def test_locator_falls_back_to_chapter_page_range_when_block_lacks_page():
    from app.services.reader.locator import resolve_reader_position

    blocks = [
        _block(101, 21, "First chapter, first paragraph."),
        _block(102, 22, "Second chapter, first paragraph."),
        _block(103, 22, "Second chapter, second paragraph.", order_index=1),
    ]
    chapters = [
        ReaderChapter(
            id=21,
            reader_item_id=10,
            chapter_key="chapter-1",
            order_index=0,
            level=1,
            title="Chapter One",
            locator={"page_start": 1, "page_end": 4},
        ),
        ReaderChapter(
            id=22,
            reader_item_id=10,
            chapter_key="chapter-2",
            order_index=1,
            level=1,
            title="Chapter Two",
            locator={"page_start": 10, "page_end": 15},
        ),
    ]
    session = _QueueSession(blocks, chapters)

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(),
        page=12,
    )

    assert (chapter_id, block_id) == (22, 102)


@pytest.mark.asyncio
async def test_locator_matches_pure_quote_when_no_page_or_line_given():
    from app.services.reader.locator import resolve_reader_position

    blocks = [
        _block(101, 21, "Stress is discussed briefly near the beginning."),
        _block(
            102,
            21,
            "The constitutive relation links stress and strain in elastic solids.",
            order_index=1,
        ),
        _block(
            103,
            21,
            "A closing section discusses experimental methods.",
            order_index=2,
        ),
    ]
    session = _QueueSession(blocks)

    chapter_id, block_id = await resolve_reader_position(
        session,
        _item(),
        quote="constitutive relation stress strain elastic",
    )

    assert (chapter_id, block_id) == (21, 102)
