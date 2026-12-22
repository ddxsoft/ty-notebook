"""add reader and translation tables

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-22 11:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c8d9e0f1a2b3"
down_revision: str | None = "b7c8d9e0f1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "reader_items",
        sa.Column("search_space_id", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("source_collection_id", sa.String(length=128), nullable=True),
        sa.Column("source_revision_id", sa.String(length=128), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("author", sa.String(length=300), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("format", sa.String(length=32), nullable=False),
        sa.Column("source_lang", sa.String(length=16), nullable=False),
        sa.Column("parse_status", sa.String(length=32), nullable=False),
        sa.Column("parse_error", sa.Text(), nullable=True),
        sa.Column("total_chapters", sa.Integer(), nullable=False),
        sa.Column("total_blocks", sa.Integer(), nullable=False),
        sa.Column("item_metadata", JSONB, nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["search_space_id"], ["searchspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "search_space_id",
            "source_type",
            "source_id",
            name="uq_reader_item_source",
        ),
    )
    op.create_index(
        "ix_reader_items_created_at", "reader_items", ["created_at"], unique=False
    )
    op.create_index(
        "ix_reader_items_search_space_id",
        "reader_items",
        ["search_space_id"],
        unique=False,
    )
    op.create_index("ix_reader_items_id", "reader_items", ["id"], unique=False)
    op.create_index(
        "ix_reader_items_parse_status",
        "reader_items",
        ["parse_status"],
        unique=False,
    )
    op.create_index(
        "ix_reader_items_source_type",
        "reader_items",
        ["source_type"],
        unique=False,
    )
    op.create_index(
        "ix_reader_items_updated_at", "reader_items", ["updated_at"], unique=False
    )

    op.create_table(
        "reader_chapters",
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("chapter_key", sa.String(length=128), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("locator", JSONB, nullable=True),
        sa.Column("block_count", sa.Integer(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["reader_chapters.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reader_chapters_created_at",
        "reader_chapters",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reader_chapters_item_order",
        "reader_chapters",
        ["reader_item_id", "order_index"],
        unique=False,
    )
    op.create_index("ix_reader_chapters_id", "reader_chapters", ["id"], unique=False)

    op.create_table(
        "reader_blocks",
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(length=32), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("locator", JSONB, nullable=True),
        sa.Column(
            "translatable",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["reader_chapters.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reader_blocks_chapter_order",
        "reader_blocks",
        ["chapter_id", "order_index"],
        unique=False,
    )
    op.create_index(
        "ix_reader_blocks_content_hash",
        "reader_blocks",
        ["content_hash"],
        unique=False,
    )
    op.create_index("ix_reader_blocks_created_at", "reader_blocks", ["created_at"], unique=False)
    op.create_index("ix_reader_blocks_id", "reader_blocks", ["id"], unique=False)
    op.create_index(
        "ix_reader_blocks_item_hash",
        "reader_blocks",
        ["reader_item_id", "content_hash"],
        unique=False,
    )

    op.create_table(
        "block_translations",
        sa.Column("block_id", sa.Integer(), nullable=False),
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("target_lang", sa.String(length=16), nullable=False),
        sa.Column("style", sa.String(length=32), nullable=False),
        sa.Column("translated_text", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column(
            "is_user_edited",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["block_id"], ["reader_blocks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["reader_chapters.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "block_id", "target_lang", "style", name="uq_block_translation"
        ),
    )
    op.create_index(
        "ix_block_translations_content_hash",
        "block_translations",
        ["content_hash"],
        unique=False,
    )
    op.create_index(
        "ix_block_translations_created_at",
        "block_translations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_block_translations_hash_lookup",
        "block_translations",
        ["content_hash", "target_lang", "provider"],
        unique=False,
    )
    op.create_index(
        "ix_block_translations_id", "block_translations", ["id"], unique=False
    )
    op.create_index(
        "ix_block_translations_updated_at",
        "block_translations",
        ["updated_at"],
        unique=False,
    )

    op.create_table(
        "reading_progress",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("last_chapter_id", sa.Integer(), nullable=True),
        sa.Column("last_block_id", sa.Integer(), nullable=True),
        sa.Column("progress_percent", sa.Float(), nullable=False),
        sa.Column("bookmarks", JSONB, nullable=False),
        sa.Column("view_prefs", JSONB, nullable=False),
        sa.Column("last_read_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "reader_item_id", name="uq_user_reader_progress"
        ),
    )
    op.create_index(
        "ix_reading_progress_created_at",
        "reading_progress",
        ["created_at"],
        unique=False,
    )
    op.create_index("ix_reading_progress_id", "reading_progress", ["id"], unique=False)
    op.create_index(
        "ix_reading_progress_reader_item_id",
        "reading_progress",
        ["reader_item_id"],
        unique=False,
    )

    op.create_table(
        "reader_glossary_terms",
        sa.Column("search_space_id", sa.Integer(), nullable=False),
        sa.Column("reader_item_id", sa.Integer(), nullable=True),
        sa.Column("source_term", sa.String(length=500), nullable=False),
        sa.Column("target_term", sa.String(length=500), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["search_space_id"], ["searchspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reader_glossary_terms_created_at",
        "reader_glossary_terms",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reader_glossary_terms_id", "reader_glossary_terms", ["id"], unique=False
    )
    op.create_index(
        "ix_reader_glossary_terms_search_space_id",
        "reader_glossary_terms",
        ["search_space_id"],
        unique=False,
    )
    op.create_index(
        "uq_reader_glossary_term",
        "reader_glossary_terms",
        [
            "search_space_id",
            sa.text("coalesce(reader_item_id, 0)"),
            sa.text("lower(source_term)"),
        ],
        unique=True,
    )

    op.create_table(
        "translation_jobs",
        sa.Column("search_space_id", sa.Integer(), nullable=False),
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=True),
        sa.Column("target_lang", sa.String(length=16), nullable=False),
        sa.Column("style", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_blocks", sa.Integer(), nullable=False),
        sa.Column("completed_blocks", sa.Integer(), nullable=False),
        sa.Column("skipped_blocks", sa.Integer(), nullable=False),
        sa.Column("failed_blocks", sa.Integer(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_by_id", sa.UUID(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["reader_chapters.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["user.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["search_space_id"], ["searchspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_translation_jobs_created_at",
        "translation_jobs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_translation_jobs_id", "translation_jobs", ["id"], unique=False
    )
    op.create_index(
        "ix_translation_jobs_reader_item_id",
        "translation_jobs",
        ["reader_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_translation_jobs_search_space_id",
        "translation_jobs",
        ["search_space_id"],
        unique=False,
    )
    op.create_index(
        "ix_translation_jobs_status",
        "translation_jobs",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_translation_jobs_updated_at",
        "translation_jobs",
        ["updated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_translation_jobs_updated_at", table_name="translation_jobs"
    )
    op.drop_index("ix_translation_jobs_status", table_name="translation_jobs")
    op.drop_index(
        "ix_translation_jobs_search_space_id", table_name="translation_jobs"
    )
    op.drop_index(
        "ix_translation_jobs_reader_item_id", table_name="translation_jobs"
    )
    op.drop_index("ix_translation_jobs_id", table_name="translation_jobs")
    op.drop_index("ix_translation_jobs_created_at", table_name="translation_jobs")
    op.drop_table("translation_jobs")

    op.drop_index(
        "uq_reader_glossary_term", table_name="reader_glossary_terms"
    )
    op.drop_index(
        "ix_reader_glossary_terms_search_space_id",
        table_name="reader_glossary_terms",
    )
    op.drop_index(
        "ix_reader_glossary_terms_id", table_name="reader_glossary_terms"
    )
    op.drop_index(
        "ix_reader_glossary_terms_created_at",
        table_name="reader_glossary_terms",
    )
    op.drop_table("reader_glossary_terms")

    op.drop_index(
        "ix_reading_progress_reader_item_id", table_name="reading_progress"
    )
    op.drop_index("ix_reading_progress_id", table_name="reading_progress")
    op.drop_index("ix_reading_progress_created_at", table_name="reading_progress")
    op.drop_table("reading_progress")

    op.drop_index(
        "ix_block_translations_updated_at", table_name="block_translations"
    )
    op.drop_index("ix_block_translations_id", table_name="block_translations")
    op.drop_index(
        "ix_block_translations_hash_lookup", table_name="block_translations"
    )
    op.drop_index(
        "ix_block_translations_created_at", table_name="block_translations"
    )
    op.drop_index(
        "ix_block_translations_content_hash", table_name="block_translations"
    )
    op.drop_table("block_translations")

    op.drop_index("ix_reader_blocks_item_hash", table_name="reader_blocks")
    op.drop_index("ix_reader_blocks_id", table_name="reader_blocks")
    op.drop_index("ix_reader_blocks_created_at", table_name="reader_blocks")
    op.drop_index("ix_reader_blocks_content_hash", table_name="reader_blocks")
    op.drop_index("ix_reader_blocks_chapter_order", table_name="reader_blocks")
    op.drop_table("reader_blocks")

    op.drop_index("ix_reader_chapters_id", table_name="reader_chapters")
    op.drop_index("ix_reader_chapters_item_order", table_name="reader_chapters")
    op.drop_index("ix_reader_chapters_created_at", table_name="reader_chapters")
    op.drop_table("reader_chapters")

    op.drop_index("ix_reader_items_updated_at", table_name="reader_items")
    op.drop_index("ix_reader_items_source_type", table_name="reader_items")
    op.drop_index("ix_reader_items_parse_status", table_name="reader_items")
    op.drop_index("ix_reader_items_id", table_name="reader_items")
    op.drop_index("ix_reader_items_search_space_id", table_name="reader_items")
    op.drop_index("ix_reader_items_created_at", table_name="reader_items")
    op.drop_table("reader_items")
