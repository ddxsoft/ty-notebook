"""add reader_annotations table

Revision ID: f1a2b3c4d5e6
Revises: e0f1a2b3c4d5
Create Date: 2026-12-25 18:30:00.000000

Adds the v0.7.0 reader_annotations table with dual-mode variant binding and
composite lookup indexes. Fully reversible via downgrade().
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "e0f1a2b3c4d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB_ARRAY = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "reader_annotations",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "search_space_id",
            sa.Integer(),
            sa.ForeignKey("searchspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "reader_item_id",
            sa.Integer(),
            sa.ForeignKey("reader_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("reader_chapters.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "block_id",
            sa.Integer(),
            sa.ForeignKey("reader_blocks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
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
        sa.Column(
            "tags",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=_JSONB_ARRAY,
        ),
        sa.Column(
            "is_orphaned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_reader_annotations_search_space_id",
        "reader_annotations",
        ["search_space_id"],
    )
    op.create_index(
        "ix_reader_annotations_reader_item_id",
        "reader_annotations",
        ["reader_item_id"],
    )
    op.create_index(
        "ix_reader_annotations_created_by_id",
        "reader_annotations",
        ["created_by_id"],
    )
    op.create_index(
        "ix_reader_annotations_content_hash",
        "reader_annotations",
        ["content_hash"],
    )
    op.create_index(
        "ix_reader_annotations_updated_at",
        "reader_annotations",
        ["updated_at"],
    )
    op.create_index(
        "ix_reader_annotations_space_item",
        "reader_annotations",
        ["search_space_id", "reader_item_id"],
    )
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


def downgrade() -> None:
    op.drop_table("reader_annotations")
