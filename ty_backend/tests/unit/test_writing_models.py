"""Unit tests for v0.4.0 writing-domain config, ORM models and Alembic revision."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from app.config import config
from app.db import Base

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = (
    BACKEND_ROOT / "alembic" / "versions" / "e0f1a2b3c4d5_add_book_writing_tables.py"
)

WRITING_TABLES = (
    "books",
    "book_chapters",
    "book_chapter_snapshots",
    "book_entities",
    "book_chapter_sources",
    "book_proposals",
    "book_consistency_reports",
    "book_jobs",
)


def _unique_constraint_names(table) -> set[str]:
    names = set()
    for constraint in table.constraints:
        name = getattr(constraint, "name", None)
        if name and type(constraint).__name__ == "UniqueConstraint":
            names.add(name)
    return names


def _index_names(table) -> set[str]:
    return {index.name for index in table.indexes}


def _fk_ondelete(table, column_name: str) -> str | None:
    column = table.c[column_name]
    foreign_keys = list(column.foreign_keys)
    assert len(foreign_keys) == 1, (
        f"{table.name}.{column_name} must declare exactly one foreign key"
    )
    return foreign_keys[0].ondelete


def _load_migration_module():
    assert MIGRATION_PATH.exists(), f"missing migration file: {MIGRATION_PATH}"
    spec = importlib.util.spec_from_file_location(
        "e0f1a2b3c4d5_add_book_writing_tables", MIGRATION_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_writing_config_defaults_and_bounds():
    assert config.WRITING_ENABLED is True
    assert config.WRITING_AI_ENABLED is True
    assert config.WRITING_EXPORT_ENABLED is True
    assert isinstance(config.LLM_WRITING_MODEL, str)
    assert isinstance(config.WRITING_BASE_URL, str)
    assert isinstance(config.WRITING_API_KEY, str)
    assert isinstance(config.WRITING_TEMPERATURE, float)
    assert 0.0 <= config.WRITING_TEMPERATURE <= 2.0
    assert isinstance(config.WRITING_EXPORT_DIR, str)
    assert config.WRITING_EXPORT_DIR.strip()
    assert config.WRITING_EXPORT_DIR.endswith("books_exports")
    assert isinstance(config.WRITING_MAX_SNAPSHOTS_PER_CHAPTER, int)
    assert 10 <= config.WRITING_MAX_SNAPSHOTS_PER_CHAPTER <= 500


def test_writing_tables_registered_with_expected_constraints():
    tables = Base.metadata.tables
    for table_name in WRITING_TABLES:
        assert table_name in tables, f"{table_name} is not registered in metadata"

    chapters = tables["book_chapters"]
    assert "uq_book_chapter_key" in _unique_constraint_names(chapters)
    assert "ix_book_chapters_book_order" in _index_names(chapters)
    assert _fk_ondelete(chapters, "book_id") == "CASCADE"
    assert _fk_ondelete(chapters, "parent_id") == "CASCADE"

    snapshots = tables["book_chapter_snapshots"]
    assert "ix_book_snapshots_chapter_created" in _index_names(snapshots)
    assert "trigger" in snapshots.c
    assert _fk_ondelete(snapshots, "chapter_id") == "CASCADE"

    entities = tables["book_entities"]
    assert "uq_book_entity_name" in _unique_constraint_names(entities)
    assert "ix_book_entities_book_type" in _index_names(entities)

    sources = tables["book_chapter_sources"]
    assert "ix_book_sources_book_chapter" in _index_names(sources)

    proposals = tables["book_proposals"]
    assert "ix_book_proposals_book_status" in _index_names(proposals)

    reports = tables["book_consistency_reports"]
    assert "issues" in reports.c
    assert "target_chapter_ids" in reports.c

    jobs = tables["book_jobs"]
    assert "params" in jobs.c
    assert "progress_current" in jobs.c

    books = tables["books"]
    assert _fk_ondelete(books, "linked_reader_item_id") == "SET NULL"
    assert _fk_ondelete(jobs, "chapter_id") == "SET NULL"
    assert _fk_ondelete(books, "search_space_id") == "CASCADE"
    assert _fk_ondelete(books, "created_by_id") == "SET NULL"


def test_writing_migration_revision_chain_and_reversibility():
    module = _load_migration_module()
    assert module.revision == "e0f1a2b3c4d5"
    assert module.down_revision == "d9e0f1a2b3c4"
    assert callable(module.upgrade)
    assert callable(module.downgrade)
