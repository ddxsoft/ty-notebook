"""Tests for v0.7.0 M1 Task 1.1: ReaderAnnotation model and dual-mode migrations."""

from __future__ import annotations

import importlib.util
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PG_MIGRATION_PATH = (
    BACKEND_ROOT
    / "alembic"
    / "versions"
    / "f1a2b3c4d5e6_add_reader_annotations.py"
)


def test_sqlite_upgrade_downgrade_and_schema_differences(probe, tmp_path: Path) -> None:
    backup_dir = (tmp_path / "backups").as_posix()
    probe(
        f"""
from pathlib import Path
from alembic import command
from sqlalchemy import inspect
from app.bootstrap import current_settings
from app.infrastructure.database import local
from app.infrastructure.database.engine import make_engine

async def main():
    settings = current_settings()
    assert settings is not None and settings.is_local
    assert local.head_revision() == "0006_reader_annotations", local.head_revision()

    engine = make_engine(settings)
    try:
        async with engine.connect() as conn:
            table_names = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
            assert "reader_annotations" in table_names
            columns = await conn.run_sync(
                lambda sync_conn: {{
                    c["name"] for c in inspect(sync_conn).get_columns("reader_annotations")
                }}
            )
            expected_cols = {{
                "id",
                "search_space_id",
                "reader_item_id",
                "chapter_id",
                "block_id",
                "created_by_id",
                "target_side",
                "target_lang",
                "translation_style",
                "quote_text",
                "content_hash",
                "start_offset",
                "end_offset",
                "color",
                "kind",
                "note_text",
                "tags",
                "is_orphaned",
                "created_at",
                "updated_at",
            }}
            assert expected_cols.issubset(columns), expected_cols - columns
            index_names = await conn.run_sync(
                lambda sync_conn: {{
                    idx["name"]
                    for idx in inspect(sync_conn).get_indexes("reader_annotations")
                }}
            )
            assert {{
                "ix_reader_annotations_space_item",
                "ix_reader_annotations_item_chapter",
                "ix_reader_annotations_item_hash",
            }}.issubset(index_names), index_names

        diffs = await local._schema_differences(engine, include_search_tables=True)
        assert diffs == [], diffs
    finally:
        await engine.dispose()

    # Downgrade to 0005_local_owner and verify reader_annotations is removed.
    cfg = local.alembic_config(settings)
    await asyncio.to_thread(command.downgrade, cfg, "0005_local_owner")
    engine = make_engine(settings)
    try:
        async with engine.connect() as conn:
            table_names = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
            assert "reader_annotations" not in table_names
    finally:
        await engine.dispose()

    # Upgrade back to 0006_reader_annotations and verify check_local passes cleanly.
    await local.upgrade_local(settings, backup_dir=Path("{backup_dir}"))
    await local.check_local(settings)

asyncio.run(main())
"""
    )


def test_pg_migration_script_revision_chain_and_columns() -> None:
    assert PG_MIGRATION_PATH.is_file(), f"Missing PG migration: {PG_MIGRATION_PATH}"
    spec = importlib.util.spec_from_file_location("pg_m0006", PG_MIGRATION_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.revision == "f1a2b3c4d5e6"
    assert module.down_revision == "e0f1a2b3c4d5"
    assert callable(module.upgrade)
    assert callable(module.downgrade)

    source = PG_MIGRATION_PATH.read_text(encoding="utf-8")
    for token in (
        "reader_annotations",
        "target_lang",
        "translation_style",
        "is_orphaned",
        "ix_reader_annotations_space_item",
        "ix_reader_annotations_item_chapter",
        "ix_reader_annotations_item_hash",
    ):
        assert token in source
