"""Add reader_annotations table for v0.7.0 M1."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0006_reader_annotations"
down_revision = "0005_local_owner"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reader_annotations",
        sa.Column("search_space_id", sa.Integer(), nullable=False),
        sa.Column("reader_item_id", sa.Integer(), nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=True),
        sa.Column("block_id", sa.Integer(), nullable=True),
        sa.Column("created_by_id", sa.CHAR(length=36), nullable=True),
        sa.Column(
            "target_side",
            sa.String(length=16),
            nullable=False,
            server_default="source",
        ),
        sa.Column("target_lang", sa.String(length=16), nullable=True),
        sa.Column("translation_style", sa.String(length=32), nullable=True),
        sa.Column("quote_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=True),
        sa.Column("end_offset", sa.Integer(), nullable=True),
        sa.Column(
            "color",
            sa.String(length=16),
            nullable=False,
            server_default="amber",
        ),
        sa.Column(
            "kind",
            sa.String(length=32),
            nullable=False,
            server_default="note",
        ),
        sa.Column("note_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column(
            "is_orphaned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["search_space_id"], ["searchspaces.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reader_item_id"], ["reader_items.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["reader_chapters.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["block_id"], ["reader_blocks.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_reader_annotations_content_hash", "reader_annotations", ["content_hash"]
    )
    op.create_index(
        "ix_reader_annotations_created_at", "reader_annotations", ["created_at"]
    )
    op.create_index(
        "ix_reader_annotations_created_by_id", "reader_annotations", ["created_by_id"]
    )
    op.create_index("ix_reader_annotations_id", "reader_annotations", ["id"])
    op.create_index(
        "ix_reader_annotations_item_chapter",
        "reader_annotations",
        ["reader_item_id", "chapter_id"],
    )
    op.create_index(
        "ix_reader_annotations_item_hash",
        "reader_annotations",
        ["reader_item_id", "content_hash"],
    )
    op.create_index(
        "ix_reader_annotations_reader_item_id",
        "reader_annotations",
        ["reader_item_id"],
    )
    op.create_index(
        "ix_reader_annotations_search_space_id",
        "reader_annotations",
        ["search_space_id"],
    )
    op.create_index(
        "ix_reader_annotations_space_item",
        "reader_annotations",
        ["search_space_id", "reader_item_id"],
    )
    op.create_index(
        "ix_reader_annotations_updated_at", "reader_annotations", ["updated_at"]
    )


def downgrade() -> None:
    op.drop_table("reader_annotations")
