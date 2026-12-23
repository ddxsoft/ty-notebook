"""Shared fixtures for the v0.4.0 M3 writing tests.

The production stack runs on PostgreSQL/JSONB, but these tests keep the same
column surface on an in-memory SQLite database so service and route behaviour
can be exercised end-to-end without external infrastructure. The raw DDL mirrors
the M1 migration exactly; no ORM metadata is created here.
"""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

SPACE_ID = 5
OTHER_SPACE_ID = 99
USER_ID = UUID("11111111-1111-1111-1111-111111111111")

M3_SCHEMA_DDL: tuple[str, ...] = (
    """
    CREATE TABLE books (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        created_by_id CHAR(32),
        title VARCHAR(500) NOT NULL,
        subtitle VARCHAR(500),
        author VARCHAR(300),
        book_type VARCHAR(32) NOT NULL,
        language VARCHAR(16) NOT NULL,
        status VARCHAR(32) NOT NULL,
        description TEXT,
        target_audience VARCHAR(500),
        target_word_count INTEGER NOT NULL,
        style_guide JSON NOT NULL,
        source_scope JSON NOT NULL,
        cover_config JSON NOT NULL,
        linked_reader_item_id INTEGER,
        total_chapters INTEGER NOT NULL,
        total_word_count INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_chapters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        parent_id INTEGER,
        chapter_key VARCHAR(128) NOT NULL,
        node_kind VARCHAR(16) NOT NULL,
        order_index INTEGER NOT NULL,
        level INTEGER NOT NULL,
        title VARCHAR(500) NOT NULL,
        status VARCHAR(32) NOT NULL,
        outline_brief TEXT,
        beat_sheet JSON NOT NULL,
        content_md TEXT NOT NULL,
        summary TEXT,
        summary_is_manual BOOLEAN NOT NULL,
        citations_json JSON NOT NULL,
        word_count INTEGER NOT NULL,
        target_word_count INTEGER,
        content_hash VARCHAR(64) NOT NULL,
        version INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_chapter_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER NOT NULL,
        version INTEGER NOT NULL,
        trigger VARCHAR(32) NOT NULL,
        label VARCHAR(200),
        title VARCHAR(500) NOT NULL,
        outline_brief TEXT,
        content_md TEXT NOT NULL,
        word_count INTEGER NOT NULL,
        created_by_id CHAR(32)
    )
    """,
    """
    CREATE TABLE book_entities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        entity_type VARCHAR(32) NOT NULL,
        name VARCHAR(300) NOT NULL,
        aliases JSON NOT NULL,
        summary TEXT NOT NULL,
        attributes JSON NOT NULL,
        chapter_ids JSON NOT NULL,
        is_always_inject BOOLEAN NOT NULL,
        sort_order INTEGER NOT NULL,
        source_refs JSON NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE (book_id, entity_type, name)
    )
    """,
    """
    CREATE TABLE book_chapter_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        source_type VARCHAR(32) NOT NULL,
        source_ref_id VARCHAR(255),
        citation_key VARCHAR(64),
        title VARCHAR(500) NOT NULL,
        excerpt TEXT NOT NULL,
        locator JSON,
        usage_role VARCHAR(32) NOT NULL,
        author_note TEXT
    )
    """,
    """
    CREATE TABLE book_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        job_type VARCHAR(32) NOT NULL,
        status VARCHAR(32) NOT NULL,
        params JSON NOT NULL,
        progress_current INTEGER NOT NULL,
        progress_total INTEGER NOT NULL,
        progress_message VARCHAR(500),
        result_payload JSON,
        artifact_path VARCHAR(500),
        celery_task_id VARCHAR(255),
        error_message TEXT,
        created_by_id CHAR(32),
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_proposals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        proposal_type VARCHAR(32) NOT NULL,
        target_id INTEGER,
        title VARCHAR(300) NOT NULL,
        rationale TEXT NOT NULL,
        payload JSON NOT NULL,
        status VARCHAR(32) NOT NULL,
        source_job_id INTEGER,
        reviewed_by_id CHAR(32),
        reviewed_at DATETIME
    )
    """,
    """
    CREATE TABLE book_consistency_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        scope VARCHAR(32) NOT NULL,
        target_chapter_ids JSON NOT NULL,
        summary TEXT NOT NULL,
        issues JSON NOT NULL,
        error_count INTEGER NOT NULL,
        warning_count INTEGER NOT NULL,
        job_id INTEGER
    )
    """,
    """
    CREATE TABLE reader_glossary_terms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        reader_item_id INTEGER,
        source_term VARCHAR(500) NOT NULL,
        target_term VARCHAR(500) NOT NULL,
        notes TEXT
    )
    """,
)


async def build_m3_session_maker():
    """Create an isolated in-memory SQLite database with the M3 schema."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in M3_SCHEMA_DDL:
            await conn.execute(text(ddl))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def dispose() -> None:
        await engine.dispose()

    return maker, dispose


def utcnow() -> datetime:
    return datetime.now(UTC)


def make_book(book_id: int = 1, **overrides) -> SimpleNamespace:
    """Return a detached Book-like object usable with fake sessions."""
    from app.db import Book

    values = {
        "id": book_id,
        "search_space_id": SPACE_ID,
        "created_by_id": USER_ID,
        "title": "研学与著书",
        "subtitle": "从材料到成书",
        "author": "太一",
        "book_type": "nonfiction",
        "language": "zh-CN",
        "status": "drafting",
        "description": None,
        "target_audience": "研究者",
        "target_word_count": 60000,
        "style_guide": {
            "tone": "克制",
            "forbidden_phrases": ["总而言之", "毋庸置疑"],
        },
        "source_scope": {},
        "cover_config": {},
        "linked_reader_item_id": None,
        "total_chapters": 2,
        "total_word_count": 200,
        "created_at": utcnow(),
        "updated_at": utcnow(),
    }
    values.update(overrides)
    return Book(**values)


def make_chapter(chapter_id: int = 1, **overrides) -> SimpleNamespace:
    from app.db import BookChapter

    values = {
        "id": chapter_id,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": f"ch-{chapter_id:02d}",
        "node_kind": "chapter",
        "order_index": chapter_id - 1,
        "level": 1,
        "title": f"第 {chapter_id} 章",
        "status": "drafting",
        "outline_brief": "本章细纲",
        "beat_sheet": [
            {
                "id": "b1",
                "heading": "开场",
                "goal": "提出问题",
                "key_points": [],
                "target_words": 500,
                "required_citations": [],
                "done": False,
            }
        ],
        "content_md": "开篇正文。总而言之，这是一段测试正文[citation:zk-1]。",
        "summary": "旧摘要",
        "summary_is_manual": False,
        "citations_json": {"zk-1": {"source": "zenkb", "chunk_id": "c1"}},
        "word_count": 20,
        "target_word_count": 3000,
        "content_hash": "hash",
        "version": 3,
        "created_at": utcnow(),
        "updated_at": utcnow(),
    }
    values.update(overrides)
    return BookChapter(**values)


def make_entity(entity_id: int | None = None, **overrides):
    from app.db import BookEntity

    values = {
        "book_id": 1,
        "entity_type": "glossary",
        "name": "Elasticity",
        "aliases": ["弹性力学"],
        "summary": "材料在外力作用下变形的能力。",
        "attributes": {
            "target_term": "弹性模量",
            "forbidden_translations": ["弹性系数"],
        },
        "chapter_ids": [1],
        "is_always_inject": False,
        "sort_order": 0,
        "source_refs": [],
        "created_at": utcnow(),
        "updated_at": utcnow(),
    }
    values.update(overrides)
    if entity_id is not None:
        values["id"] = entity_id
    return BookEntity(**values)


def make_source(source_id: int | None = None, **overrides):
    from app.db import BookChapterSource

    values = {
        "book_id": 1,
        "chapter_id": 1,
        "source_type": "zenkb_chunk",
        "source_ref_id": "c1",
        "citation_key": "zk-1",
        "title": "弹性力学导论",
        "excerpt": "弹性模量是描述材料刚度的核心参数。",
        "locator": {"page_start": 12},
        "usage_role": "evidence",
        "author_note": None,
        "created_at": utcnow(),
    }
    values.update(overrides)
    if source_id is not None:
        values["id"] = source_id
    return BookChapterSource(**values)


def make_proposal(proposal_id: int | None = None, **overrides):
    from app.db import BookProposal

    values = {
        "book_id": 1,
        "chapter_id": 1,
        "proposal_type": "chapter_patch",
        "target_id": None,
        "title": "润色开篇",
        "rationale": "去 AI 味",
        "payload": {"mode": "append", "replacement_text": "新增段落。"},
        "status": "pending",
        "source_job_id": None,
        "reviewed_by_id": None,
        "reviewed_at": None,
        "created_at": utcnow(),
    }
    values.update(overrides)
    if proposal_id is not None:
        values["id"] = proposal_id
    return BookProposal(**values)


def make_job(job_id: int | None = None, **overrides):
    from app.db import BookJob

    values = {
        "search_space_id": SPACE_ID,
        "book_id": 1,
        "chapter_id": 1,
        "job_type": "draft_chapter",
        "status": "queued",
        "params": {},
        "progress_current": 0,
        "progress_total": 0,
        "progress_message": None,
        "result_payload": None,
        "artifact_path": None,
        "celery_task_id": None,
        "error_message": None,
        "created_by_id": USER_ID,
        "created_at": utcnow(),
        "updated_at": utcnow(),
    }
    values.update(overrides)
    if job_id is not None:
        values["id"] = job_id
    return BookJob(**values)


def make_report(report_id: int | None = None, **overrides):
    from app.db import BookConsistencyReport

    values = {
        "book_id": 1,
        "scope": "chapter",
        "target_chapter_ids": [1],
        "summary": "共发现 2 处问题。",
        "issues": [
            {
                "id": "issue-1",
                "severity": "error",
                "category": "citation",
                "chapter_id": 1,
                "chapter_title": "第 1 章",
                "excerpt": "[citation:999]",
                "conflict_with": "999",
                "description": "悬空引用",
                "suggested_fix": "补充来源",
                "resolved": False,
            },
            {
                "id": "issue-2",
                "severity": "warning",
                "category": "forbidden_phrase",
                "chapter_id": 1,
                "chapter_title": "第 1 章",
                "excerpt": "总而言之",
                "conflict_with": "总而言之",
                "description": "禁用词",
                "suggested_fix": "改写",
                "resolved": False,
            },
        ],
        "error_count": 1,
        "warning_count": 1,
        "job_id": None,
        "created_at": utcnow(),
    }
    values.update(overrides)
    if report_id is not None:
        values["id"] = report_id
    return BookConsistencyReport(**values)


async def seed_book_bundle(maker, *, two_chapters: bool = True) -> None:
    """Insert a book plus its chapters using isolated short sessions."""
    async with maker() as session:
        session.add(make_book())
        session.add(make_chapter(1))
        if two_chapters:
            session.add(make_chapter(2))
        await session.commit()


# ---------------------------------------------------------------------------
# Fake AsyncSession for route-level tests that do not need real SQL
# ---------------------------------------------------------------------------


class FakeScalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)

    def unique(self):
        return self


class FakeResult:
    def __init__(self, scalars=None, one=None, scalar=None):
        self._scalars = list(scalars or [])
        self._one = one
        self._scalar = scalar

    def scalars(self):
        return FakeScalars(self._scalars)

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
        return FakeResult()

    def add(self, obj):
        self.objects.append(obj)
        self.pending.append(obj)

    async def flush(self):
        from app.db import BaseModel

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

    async def get(self, model, key):
        for obj in self.objects:
            if isinstance(obj, model) and getattr(obj, "id", None) == key:
                return obj
        return None
