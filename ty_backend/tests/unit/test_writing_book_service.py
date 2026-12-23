"""Unit tests for the book/outline business service invariants (M1-2b)."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.db import BaseModel, Book, BookChapter, BookChapterSnapshot
from app.services.writing.book_service import (
    OutlineValidationError,
    VersionConflictError,
    create_book_with_optional_template,
    create_chapter,
    delete_chapter,
    reorder_chapters,
    update_chapter,
)

USER_ID = UUID("11111111-1111-1111-1111-111111111111")


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)

    def unique(self):
        return self


class _Result:
    def __init__(self, scalars=None, one=None, scalar=None):
        self._scalars = list(scalars or [])
        self._one = one
        self._scalar = scalar

    def scalars(self):
        return _Scalars(self._scalars)

    def one(self):
        if self._one is None:
            raise AssertionError("unexpected aggregate query")
        return self._one

    def scalar(self):
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar

    def first(self):
        return self._scalars[0] if self._scalars else None


class FakeSession:
    next_id = 900

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.pending = []
        self.deleted = []
        self.commits = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)
        self.pending.append(obj)

    async def flush(self):
        for obj in self.pending:
            if isinstance(obj, BaseModel) and getattr(obj, "id", None) is None:
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id
        self.pending.clear()

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.pending.clear()

    async def delete(self, obj):
        self.deleted.append(obj)
        if obj in self.objects:
            self.objects.remove(obj)


def _book(**overrides) -> Book:
    values = {
        "id": 1,
        "search_space_id": 7,
        "title": "书",
        "book_type": "nonfiction",
        "target_word_count": 60000,
        "total_chapters": 0,
        "total_word_count": 0,
    }
    values.update(overrides)
    return Book(**values)


def _chapter(chapter_id: int, **overrides) -> BookChapter:
    values = {
        "id": chapter_id,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": f"ch-{chapter_id:02d}",
        "node_kind": "chapter",
        "order_index": chapter_id - 1,
        "level": 1,
        "title": f"章节 {chapter_id}",
        "status": "drafting",
        "outline_brief": "",
        "beat_sheet": [],
        "content_md": "",
        "summary": None,
        "summary_is_manual": False,
        "citations_json": {},
        "word_count": 0,
        "content_hash": "",
        "version": 1,
        "updated_at": datetime.now(UTC),
    }
    values.update(overrides)
    return BookChapter(**values)


@pytest.mark.asyncio
async def test_create_book_with_template_initializes_nested_chapters_and_counts():
    session = FakeSession(results=[_Result(one=(4, 0))])

    book = await create_book_with_optional_template(
        session,
        search_space_id=7,
        user_id=USER_ID,
        payload={
            "title": "研究方法论",
            "subtitle": "从问题到证据",
            "author": "太一",
            "book_type": "nonfiction",
            "description": "简介",
            "target_audience": "研究生",
            "target_word_count": 70000,
            "initialize_from_template": True,
        },
    )
    assert book is not None
    assert book in session.objects

    chapters = [obj for obj in session.objects if isinstance(obj, BookChapter)]
    assert len(chapters) == 4
    by_key = {chapter.chapter_key: chapter for chapter in chapters}
    assert set(by_key) == {"front-01", "part-01", "ch-01", "ch-02"}

    part = by_key["part-01"]
    assert part.node_kind == "part"
    assert part.parent_id is None
    assert part.level == 1
    assert by_key["front-01"].parent_id is None
    for child_key in ("ch-01", "ch-02"):
        assert by_key[child_key].parent_id == part.id
        assert by_key[child_key].level == 2

    assert [chapter.order_index for chapter in chapters] == [0, 1, 2, 3]
    assert book.total_chapters == 4
    assert book.target_word_count == 70000
    assert book.style_guide["tone"].startswith("清晰")
    assert book.created_by_id == USER_ID
    assert session.commits == 1


@pytest.mark.asyncio
async def test_create_chapter_generates_unique_chapter_key_and_appends_order():
    book = _book()
    existing = [
        _chapter(1, chapter_key="ch-01", order_index=0, content_md="a"),
        _chapter(2, chapter_key="ch-02", order_index=1, content_md="b"),
        _chapter(3, chapter_key="ch-03", order_index=2, content_md="c"),
        _chapter(4, chapter_key="part-01", node_kind="part", order_index=3, level=1),
    ]
    session = FakeSession(results=[_Result(scalars=existing), _Result(one=(5, 2))])

    created = await create_chapter(
        session,
        book,
        {
            "title": "新的一章",
            "node_kind": "chapter",
            "content_md": "initial body",
        },
    )

    assert created in session.objects
    assert created.chapter_key == "ch-04"
    assert created.order_index == 4
    assert created.level == 1
    assert created.book_id == book.id
    assert created.word_count == 2
    assert created.content_hash != ""
    assert book.total_chapters == 5
    assert book.total_word_count == 2

    # A section under a level-1 parent becomes level 2, inserts right after its
    # parent's subtree, and keeps global order_index contiguous (0..N-1).
    all_nodes = [*existing, created]
    session = FakeSession(results=[_Result(scalars=all_nodes), _Result(one=(6, 2))])
    section = await create_chapter(
        session,
        book,
        {"title": "第一节", "node_kind": "section", "parent_id": 1},
    )
    assert section.parent_id == 1
    assert section.level == 2
    assert section.chapter_key == "sec-01"
    assert section.order_index == 1
    assert sorted(node.order_index for node in [*all_nodes, section]) == [
        0,
        1,
        2,
        3,
        4,
        5,
    ]

    # Explicit key collision earns a numeric suffix instead of a DB error.
    session = FakeSession(results=[_Result(scalars=existing), _Result(one=(5, 0))])
    renamed = await create_chapter(
        session,
        book,
        {"title": "撞键", "node_kind": "chapter", "chapter_key": "ch-01"},
    )
    assert renamed.chapter_key == "ch-01-2"


@pytest.mark.asyncio
async def test_create_chapter_rejects_parent_from_another_book_or_too_deep():
    book = _book()
    existing = [
        _chapter(1, chapter_key="ch-01", level=1),
        _chapter(2, book_id=99, chapter_key="ch-99", level=1),
        _chapter(3, chapter_key="ch-02", level=2, parent_id=1),
        _chapter(4, chapter_key="sec-01", level=3, parent_id=3),
    ]
    session = FakeSession(
        results=[_Result(scalars=existing), _Result(scalars=existing)]
    )
    with pytest.raises(OutlineValidationError):
        await create_chapter(session, book, {"title": "跨书", "parent_id": 2})

    session = FakeSession(results=[_Result(scalars=existing)])
    with pytest.raises(OutlineValidationError):
        await create_chapter(session, book, {"title": "过深", "parent_id": 4})


@pytest.mark.asyncio
async def test_update_chapter_enforces_optimistic_lock_version():
    book = _book()
    chapter = _chapter(
        1,
        version=3,
        content_md="old body",
        content_hash="",
        word_count=2,
        updated_at=datetime(2026, 12, 23, 8, 0, tzinfo=UTC),
    )
    session = FakeSession()

    with pytest.raises(VersionConflictError) as excinfo:
        await update_chapter(
            session,
            book,
            chapter,
            {"expected_version": 2, "content_md": "new body"},
        )
    assert excinfo.value.current_version == 3
    assert excinfo.value.current_updated_at == chapter.updated_at
    assert session.statements == []
    assert chapter.content_md == "old body"

    session = FakeSession(results=[_Result(one=(2, 12))])
    updated = await update_chapter(
        session,
        book,
        chapter,
        {
            "expected_version": 3,
            "title": "新标题",
            "content_md": "brand new body with five words",
            "status": "reviewing",
            "create_snapshot": False,
        },
    )
    assert updated is chapter
    assert chapter.title == "新标题"
    assert chapter.status == "reviewing"
    assert chapter.version == 4
    assert chapter.word_count == 6
    assert chapter.content_hash
    assert chapter.content_hash != ""
    assert book.total_chapters == 2
    assert book.total_word_count == 12
    assert session.commits == 1


@pytest.mark.asyncio
async def test_update_chapter_triggers_autosave_snapshot_when_content_changed_significantly():
    book = _book()
    chapter = _chapter(1, version=1, content_md="", word_count=0)

    # Significant growth: snapshot immediately, pruned-lookup returns nothing.
    session = FakeSession(results=[_Result(scalars=[]), _Result(one=(1, 300))])
    await update_chapter(
        session,
        book,
        chapter,
        {"expected_version": 1, "content_md": "word " * 300},
    )
    snapshots = [obj for obj in session.objects if isinstance(obj, BookChapterSnapshot)]
    assert len(snapshots) == 1
    assert snapshots[0].trigger == "autosave"

    # Title-only edits must not create empty snapshots.
    book = _book()
    chapter = _chapter(2, version=1, content_md="stable body", word_count=2)
    session = FakeSession(results=[_Result(one=(1, 2))])
    await update_chapter(
        session, book, chapter, {"expected_version": 1, "title": "改名"}
    )
    assert not [obj for obj in session.objects if isinstance(obj, BookChapterSnapshot)]

    # Snapshot can be explicitly disabled by the caller.
    book = _book()
    chapter = _chapter(3, version=1, content_md="", word_count=0)
    session = FakeSession(results=[_Result(one=(1, 300))])
    await update_chapter(
        session,
        book,
        chapter,
        {
            "expected_version": 1,
            "content_md": "word " * 300,
            "create_snapshot": False,
        },
    )
    assert not [obj for obj in session.objects if isinstance(obj, BookChapterSnapshot)]

    # A small edit right after an autosave stays snapshot-free (no spam).
    book = _book()
    chapter = _chapter(4, version=1, content_md="one two three", word_count=3)
    session = FakeSession(
        results=[_Result(scalars=[datetime.now(UTC)]), _Result(one=(1, 4))]
    )
    await update_chapter(
        session,
        book,
        chapter,
        {"expected_version": 1, "content_md": "one two three four"},
    )
    assert not [obj for obj in session.objects if isinstance(obj, BookChapterSnapshot)]


@pytest.mark.asyncio
async def test_reorder_chapters_validates_completeness_depth_and_cycles():
    book = _book()
    chapters = [
        _chapter(1, chapter_key="part-01", node_kind="part", level=1, order_index=0),
        _chapter(2, chapter_key="ch-01", level=2, parent_id=1, order_index=1),
        _chapter(3, chapter_key="ch-02", level=2, parent_id=1, order_index=2),
    ]

    def session_for():
        return FakeSession(results=[_Result(scalars=list(chapters))])

    with pytest.raises(OutlineValidationError):
        await reorder_chapters(session_for(), book, [{"id": 1, "parent_id": None}])

    with pytest.raises(OutlineValidationError):
        await reorder_chapters(
            session_for(),
            book,
            [
                {"id": 1, "parent_id": None},
                {"id": 2, "parent_id": 1},
                {"id": 3, "parent_id": 1},
                {"id": 4, "parent_id": None},
            ],
        )

    with pytest.raises(OutlineValidationError):
        await reorder_chapters(
            session_for(),
            book,
            [
                {"id": 1, "parent_id": 1},
                {"id": 2, "parent_id": 1},
                {"id": 3, "parent_id": 1},
            ],
        )

    with pytest.raises(OutlineValidationError):
        await reorder_chapters(
            session_for(),
            book,
            [
                {"id": 1, "parent_id": 2},
                {"id": 2, "parent_id": 1},
                {"id": 3, "parent_id": 1},
            ],
        )

    # Four nested levels exceed the supported depth of 3.
    deep = [
        _chapter(1, chapter_key="p1", node_kind="part", level=1, order_index=0),
        _chapter(2, chapter_key="c1", level=2, parent_id=1, order_index=1),
        _chapter(3, chapter_key="s1", level=3, parent_id=2, order_index=2),
        _chapter(4, chapter_key="s2", level=3, parent_id=3, order_index=3),
    ]
    with pytest.raises(OutlineValidationError):
        await reorder_chapters(
            FakeSession(results=[_Result(scalars=deep)]),
            book,
            [
                {"id": 1, "parent_id": None},
                {"id": 2, "parent_id": 1},
                {"id": 3, "parent_id": 2},
                {"id": 4, "parent_id": 3},
            ],
        )

    session = session_for()
    reordered = await reorder_chapters(
        session,
        book,
        [
            {"id": 2, "parent_id": None},
            {"id": 3, "parent_id": 2},
            {"id": 1, "parent_id": None},
        ],
    )
    assert [chapter.id for chapter in reordered] == [2, 3, 1]
    by_id = {chapter.id: chapter for chapter in chapters}
    assert by_id[2].parent_id is None
    assert by_id[2].level == 1
    assert by_id[3].parent_id == 2
    assert by_id[3].level == 2
    assert by_id[1].parent_id is None
    assert by_id[1].level == 1
    assert [by_id[i].order_index for i in (2, 3, 1)] == [0, 1, 2]
    assert session.commits == 1


@pytest.mark.asyncio
async def test_delete_chapter_recalculates_book_totals():
    book = _book(total_chapters=4, total_word_count=100)
    chapters = [
        _chapter(
            1, chapter_key="part-01", node_kind="part", word_count=0, order_index=0
        ),
        _chapter(
            2, chapter_key="ch-01", parent_id=1, level=2, word_count=40, order_index=1
        ),
        _chapter(
            3, chapter_key="sec-01", parent_id=2, level=3, word_count=10, order_index=2
        ),
        _chapter(
            4, chapter_key="ch-02", parent_id=1, level=2, word_count=50, order_index=3
        ),
    ]
    session = FakeSession(
        results=[_Result(scalars=list(chapters)), _Result(one=(2, 50))]
    )

    deleted = await delete_chapter(session, book, chapters[1])

    assert {chapter.id for chapter in deleted} == {2, 3}
    assert {chapter.id for chapter in session.deleted} == {2, 3}
    assert book.total_chapters == 2
    assert book.total_word_count == 50
    remaining = [chapter for chapter in chapters if chapter.id not in {2, 3}]
    assert [chapter.order_index for chapter in remaining] == [0, 1]
    assert session.commits == 1


@pytest.mark.asyncio
async def test_update_chapter_rejects_unknown_fields_and_invalid_status():
    book = _book()
    chapter = _chapter(1, version=1, content_md="body")

    with pytest.raises(ValueError):
        await update_chapter(
            session=FakeSession(results=[_Result(one=(1, 2))]),
            book=book,
            chapter=chapter,
            payload={"expected_version": 1, "unknown_field": "x"},
        )

    with pytest.raises(ValueError):
        await update_chapter(
            session=FakeSession(results=[_Result(one=(1, 2))]),
            book=book,
            chapter=chapter,
            payload={"expected_version": 1, "status": "not-a-status"},
        )
