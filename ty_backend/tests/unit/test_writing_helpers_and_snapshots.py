"""Unit tests for writing helpers: word count, templates and snapshot services."""

from __future__ import annotations

from collections import deque

import pytest

from app.db import (
    BaseModel,
    Book,
    BookChapter,
    BookChapterSnapshot,
)
from app.services.writing.snapshot_service import (
    PROTECTED_SNAPSHOT_TRIGGERS,
    PRUNABLE_SNAPSHOT_TRIGGERS,
    build_line_diff,
    create_chapter_snapshot,
    prune_old_snapshots,
    restore_chapter_from_snapshot,
)
from app.services.writing.templates import (
    get_book_template,
    list_book_templates,
    merge_style_guide,
)
from app.services.writing.word_count import compute_content_hash, count_book_words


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
    next_id = 500

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.pending = []
        self.deleted = []
        self.commits = 0
        self.rollbacks = 0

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
        self.rollbacks += 1

    async def delete(self, obj):
        self.deleted.append(obj)
        if obj in self.objects:
            self.objects.remove(obj)


def _chapter(**overrides) -> BookChapter:
    values = {
        "id": 10,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": "ch-01",
        "node_kind": "chapter",
        "order_index": 0,
        "level": 1,
        "title": "第 1 章 核心命题",
        "status": "drafting",
        "outline_brief": "本章提出核心命题",
        "beat_sheet": [],
        "content_md": "one two three",
        "word_count": 999,
        "content_hash": "",
        "version": 3,
    }
    values.update(overrides)
    return BookChapter(**values)


def _snapshot(
    snapshot_id: int, trigger: str, *, chapter_id: int = 10
) -> BookChapterSnapshot:
    return BookChapterSnapshot(
        id=snapshot_id,
        book_id=1,
        chapter_id=chapter_id,
        version=1,
        trigger=trigger,
        title="t",
        content_md="x",
        word_count=1,
    )


def test_word_count_handles_chinese_english_mixed_and_ignores_markdown_noise():
    # 有/限/元/分/析/方/法 = 7 个汉字(计划文档示例写 6,实际按字计数为 7)。
    assert count_book_words("有限元分析方法") == 7
    assert count_book_words("Finite element method") == 3
    assert count_book_words("第1章介绍 DeepAgents 框架") == 8

    link = "[有限元方法](https://example.com/very/long/path?with=query)"
    assert count_book_words(link) == 5
    long_link = "[有限元方法](https://example.com/" + "a" * 400 + ")"
    assert count_book_words(long_link) == 5

    assert count_book_words("```python\nprint(1)\n```") == 2
    assert count_book_words("正文<!-- 隐藏备注 hidden note -->") == 2
    assert count_book_words("") == 0
    assert count_book_words(None) == 0


def test_templates_cover_all_four_book_types_with_valid_defaults():
    templates = list_book_templates()
    assert [spec.key for spec in templates] == [
        "nonfiction",
        "technical",
        "academic",
        "fiction",
    ]

    allowed_kinds = {"frontmatter", "part", "chapter", "section", "appendix"}
    for spec in templates:
        assert spec.default_target_word_count > 0
        assert spec.enabled_entity_types
        assert set(spec.enabled_entity_types) <= {
            "glossary",
            "concept",
            "argument",
            "case",
            "figure_formula",
            "character",
            "world_rule",
            "location",
            "faction",
            "timeline",
        }
        for key in (
            "pov",
            "tone",
            "tense",
            "citation_style",
            "formatting_rules",
            "forbidden_phrases",
            "sample_prose",
            "custom_instructions",
        ):
            assert key in spec.style_guide

        seen_keys: set[str] = set()
        stack = list(spec.initial_chapters)
        levels = []
        while stack:
            node = stack.pop(0)
            assert isinstance(node["chapter_key"], str) and node["chapter_key"]
            assert node["chapter_key"] not in seen_keys
            seen_keys.add(node["chapter_key"])
            assert node["node_kind"] in allowed_kinds
            assert 1 <= node["level"] <= 3
            levels.append(node["level"])
            assert isinstance(node["title"], str) and node["title"]
            stack.extend(node.get("children") or [])
        assert levels

    assert get_book_template("fiction").enabled_entity_types[0] == "character"
    with pytest.raises(ValueError):
        get_book_template("poetry")

    merged = merge_style_guide("nonfiction", {"tone": "犀利", "pov": "第一人称"})
    assert merged["tone"] == "犀利"
    assert merged["pov"] == "第一人称"
    assert (
        merged["citation_style"]
        == get_book_template("nonfiction").style_guide["citation_style"]
    )


def test_compute_content_hash_is_stable_sha256():
    digest = compute_content_hash("有限元方法")
    assert digest == compute_content_hash("有限元方法")
    assert digest != compute_content_hash("有限元方法 ")
    assert len(digest) == 64
    assert compute_content_hash(None) == compute_content_hash("")


def test_build_line_diff_returns_structured_hunks_and_stats():
    old_text = "# 标题\n\nalpha beta\nsecond line\n"
    new_text = "# 标题\n\nalpha beta gamma\nsecond line\nbrand new\n"

    diff = build_line_diff(old_text, new_text)

    assert diff["added_lines"] == 2
    assert diff["removed_lines"] == 1
    assert diff["word_delta"] == count_book_words(new_text) - count_book_words(old_text)
    assert diff["old_word_count"] == count_book_words(old_text)
    assert diff["new_word_count"] == count_book_words(new_text)

    lines = diff["lines"]
    assert lines, "line diff must not be empty"
    for line in lines:
        assert line["op"] in {"equal", "insert", "delete"}
        assert isinstance(line["text"], str)
        assert line["old_line"] is None or isinstance(line["old_line"], int)
        assert line["new_line"] is None or isinstance(line["new_line"], int)

    inserted = [line["text"] for line in lines if line["op"] == "insert"]
    deleted = [line["text"] for line in lines if line["op"] == "delete"]
    assert "alpha beta gamma" in inserted
    assert "brand new" in inserted
    assert "alpha beta" in deleted

    identical = build_line_diff("same", "same")
    assert identical["added_lines"] == 0
    assert identical["removed_lines"] == 0
    assert all(line["op"] == "equal" for line in identical["lines"])


@pytest.mark.asyncio
async def test_create_snapshot_computes_hash_and_prunes_only_auto_triggers():
    assert {"manual", "export", "pre_rollback"} == PROTECTED_SNAPSHOT_TRIGGERS
    assert {"autosave", "ai_pre_apply"} == PRUNABLE_SNAPSHOT_TRIGGERS

    chapter = _chapter(content_md="本章 正文 three words", word_count=999)
    session = FakeSession()
    snapshot = await create_chapter_snapshot(
        session,
        chapter,
        trigger="autosave",
        label="自动归档",
        created_by_id=None,
        prune=False,
    )

    assert snapshot.word_count == count_book_words(chapter.content_md)
    assert snapshot.word_count != 999
    assert snapshot.content_md == chapter.content_md
    assert snapshot.version == chapter.version
    assert snapshot.trigger == "autosave"
    assert snapshot in session.objects

    prunable = [
        _snapshot(1, "manual"),
        _snapshot(2, "autosave"),
        _snapshot(3, "ai_pre_apply"),
        _snapshot(4, "export"),
        _snapshot(5, "autosave"),
        _snapshot(6, "pre_rollback"),
        _snapshot(7, "ai_pre_apply"),
    ]
    # The production query only fetches prunable rows, newest first.
    newest_first = [prunable[6], prunable[4], prunable[2], prunable[1]]
    session = FakeSession(results=[_Result(scalars=newest_first)])
    session.objects.extend(prunable)

    deleted = await prune_old_snapshots(session, 10, max_keep=2)

    assert {snap.id for snap in deleted} == {2, 3}
    assert {snap.id for snap in session.deleted} == {2, 3}
    assert all(snap.trigger in PRUNABLE_SNAPSHOT_TRIGGERS for snap in deleted)
    protected_ids = {1, 4, 6}
    assert protected_ids.isdisjoint({snap.id for snap in session.deleted})
    assert all(any(snap.id == pid for snap in session.objects) for pid in protected_ids)


@pytest.mark.asyncio
async def test_restore_snapshot_creates_pre_rollback_protection_and_bumps_version():
    book = Book(
        id=1,
        search_space_id=1,
        title="书",
        total_chapters=2,
        total_word_count=0,
    )
    chapter = _chapter(
        content_md="current content two",
        outline_brief="current brief",
        version=3,
        title="当前标题",
    )
    target = BookChapterSnapshot(
        id=7,
        book_id=1,
        chapter_id=10,
        version=2,
        trigger="manual",
        label="旧版本",
        title="旧标题",
        outline_brief="旧细纲",
        content_md="restored body one two",
        word_count=99,
    )
    session = FakeSession(results=[_Result(scalar=target), _Result(one=(2, 4))])

    restored = await restore_chapter_from_snapshot(
        session, book, chapter, target.id, user_id=None
    )

    assert restored is chapter
    assert chapter.title == "旧标题"
    assert chapter.outline_brief == "旧细纲"
    assert chapter.content_md == "restored body one two"
    assert chapter.word_count == count_book_words("restored body one two")
    assert chapter.content_hash == compute_content_hash("restored body one two")
    assert chapter.version == 4
    assert book.total_chapters == 2
    assert book.total_word_count == 4

    pre_rollback = [
        obj for obj in session.objects if isinstance(obj, BookChapterSnapshot)
    ]
    assert len(pre_rollback) == 1
    guard = pre_rollback[0]
    assert guard.trigger == "pre_rollback"
    assert guard.content_md == "current content two"
    assert guard.title == "当前标题"
    assert session.commits == 1


@pytest.mark.asyncio
async def test_restore_snapshot_rejects_cross_chapter_or_cross_book_snapshot():
    book = Book(id=1, search_space_id=1, title="书")
    chapter = _chapter(id=10, book_id=1)
    foreign = BookChapterSnapshot(
        id=8,
        book_id=1,
        chapter_id=99,
        version=1,
        trigger="manual",
        title="别人的章节",
        content_md="x",
        word_count=1,
    )

    session = FakeSession(results=[_Result(scalar=foreign)])
    with pytest.raises(LookupError):
        await restore_chapter_from_snapshot(session, book, chapter, foreign.id)

    other_book = BookChapterSnapshot(
        id=9,
        book_id=2,
        chapter_id=10,
        version=1,
        trigger="manual",
        title="别的书",
        content_md="x",
        word_count=1,
    )
    session = FakeSession(results=[_Result(scalar=other_book)])
    with pytest.raises(LookupError):
        await restore_chapter_from_snapshot(session, book, chapter, other_book.id)

    # Missing snapshot id resolves to LookupError as well.
    session = FakeSession(results=[_Result(scalar=None)])
    with pytest.raises(LookupError):
        await restore_chapter_from_snapshot(session, book, chapter, 12345)
