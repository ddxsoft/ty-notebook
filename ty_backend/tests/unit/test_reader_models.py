"""Unit tests for Reader Layer ORM models and the M2 migration stub."""

import importlib.util
from pathlib import Path

import app.db as db

READER_TABLES = {
    "reader_items",
    "reader_chapters",
    "reader_blocks",
    "block_translations",
    "reading_progress",
    "reader_glossary_terms",
    "translation_jobs",
}

MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "c8d9e0f1a2b3_add_reader_and_translation_tables.py"
)


def _unique_constraints(table_name: str) -> dict[str, tuple[str, ...]]:
    table = db.Base.metadata.tables[table_name]
    return {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, db.UniqueConstraint)
    }


def _foreign_key(table_name: str, column_name: str):
    table = db.Base.metadata.tables[table_name]
    keys = list(table.c[column_name].foreign_keys)
    assert len(keys) == 1, f"{table_name}.{column_name} must have one foreign key"
    return next(iter(keys))


def _load_migration():
    spec = importlib.util.spec_from_file_location("m2_reader_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reader_layer_registers_all_seven_tables():
    for table_name in READER_TABLES:
        assert table_name in db.Base.metadata.tables, f"missing table {table_name}"

    for model_name in (
        "ReaderItem",
        "ReaderChapter",
        "ReaderBlock",
        "BlockTranslation",
        "ReadingProgress",
        "ReaderGlossaryTerm",
        "TranslationJob",
    ):
        assert hasattr(db, model_name), f"missing ORM model {model_name}"


def test_reader_unique_constraints_match_contract():
    assert _unique_constraints("reader_items")["uq_reader_item_source"] == (
        "search_space_id",
        "source_type",
        "source_id",
    )
    assert _unique_constraints("block_translations")["uq_block_translation"] == (
        "block_id",
        "target_lang",
        "style",
    )
    assert _unique_constraints("reading_progress")["uq_user_reader_progress"] == (
        "user_id",
        "reader_item_id",
    )


def test_reader_foreign_keys_cascade_on_delete():
    expected = {
        ("reader_items", "search_space_id"): "searchspaces.id",
        ("reader_chapters", "reader_item_id"): "reader_items.id",
        ("reader_chapters", "parent_id"): "reader_chapters.id",
        ("reader_blocks", "reader_item_id"): "reader_items.id",
        ("reader_blocks", "chapter_id"): "reader_chapters.id",
        ("block_translations", "block_id"): "reader_blocks.id",
        ("block_translations", "reader_item_id"): "reader_items.id",
        ("block_translations", "chapter_id"): "reader_chapters.id",
        ("reading_progress", "user_id"): "user.id",
        ("reading_progress", "reader_item_id"): "reader_items.id",
        ("reader_glossary_terms", "search_space_id"): "searchspaces.id",
        ("reader_glossary_terms", "reader_item_id"): "reader_items.id",
        ("translation_jobs", "search_space_id"): "searchspaces.id",
        ("translation_jobs", "reader_item_id"): "reader_items.id",
    }
    for (table_name, column_name), target in expected.items():
        foreign_key = _foreign_key(table_name, column_name)
        assert foreign_key.target_fullname == target
        assert foreign_key.ondelete == "CASCADE", (table_name, column_name)
    chapter_fk = _foreign_key("translation_jobs", "chapter_id")
    assert chapter_fk.target_fullname == "reader_chapters.id"
    assert chapter_fk.ondelete == "SET NULL"
    assert db.Base.metadata.tables["reader_chapters"].c.parent_id.nullable is True


def test_reader_nullable_columns_and_defaults():
    items = db.Base.metadata.tables["reader_items"]
    assert items.c.parse_status.nullable is False
    assert items.c.source_revision_id.nullable is True
    assert items.c.item_metadata.nullable is True

    chapters = db.Base.metadata.tables["reader_chapters"]
    assert chapters.c.parent_id.nullable is True
    assert chapters.c.locator.nullable is True

    blocks = db.Base.metadata.tables["reader_blocks"]
    assert blocks.c.translatable.default is not None
    assert blocks.c.locator.nullable is True

    jobs = db.Base.metadata.tables["translation_jobs"]
    assert jobs.c.chapter_id.nullable is True
    assert jobs.c.created_by_id.nullable is True

    progress = db.Base.metadata.tables["reading_progress"]
    for column_name in ("bookmarks", "view_prefs", "progress_percent"):
        assert progress.c[column_name].default is not None


def test_reader_indexes_match_contract():
    expected = {
        "reader_chapters": {
            "ix_reader_chapters_item_order": ("reader_item_id", "order_index")
        },
        "reader_blocks": {
            "ix_reader_blocks_chapter_order": ("chapter_id", "order_index"),
            "ix_reader_blocks_item_hash": ("reader_item_id", "content_hash"),
        },
        "block_translations": {
            "ix_block_translations_hash_lookup": (
                "content_hash",
                "target_lang",
                "provider",
            )
        },
    }
    for table_name, indexes in expected.items():
        table = db.Base.metadata.tables[table_name]
        by_name = {index.name: index for index in table.indexes}
        for index_name, columns in indexes.items():
            assert index_name in by_name
            assert (
                tuple(column.name for column in by_name[index_name].columns) == columns
            )


def test_reader_migration_is_importable_and_chained_to_m1_head():
    module = _load_migration()
    assert module.revision == "c8d9e0f1a2b3"
    assert module.down_revision == "b7c8d9e0f1a2"
    assert callable(module.upgrade)
    assert callable(module.downgrade)

    fk_migration_path = (
        MIGRATION_PATH.parent / "d9e0f1a2b3c4_set_null_translation_jobs_chapter_fk.py"
    )
    spec = importlib.util.spec_from_file_location("m4_fk_migration", fk_migration_path)
    assert spec is not None and spec.loader is not None
    fk_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fk_module)
    assert fk_module.revision == "d9e0f1a2b3c4"
    assert fk_module.down_revision == "c8d9e0f1a2b3"
    assert callable(fk_module.upgrade)
    assert callable(fk_module.downgrade)


def test_reader_config_defaults_and_clamping(monkeypatch):
    from app.config import config

    assert config.READER_ENABLED in (True, False)
    assert 1 <= config.READER_MAX_UPLOAD_MB <= 500
    assert config.READER_ASYNC_PARSE_THRESHOLD_BYTES >= 100_000
