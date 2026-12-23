"""add book writing studio tables

Revision ID: e0f1a2b3c4d5
Revises: d9e0f1a2b3c4
Create Date: 2026-12-23 10:00:00.000000

Creates the eight v0.4.0 writing-domain tables in one reversible step so that
M2-M4 never need another schema migration. No existing table is touched.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e0f1a2b3c4d5"
down_revision: str | None = "d9e0f1a2b3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB_OBJECT = sa.text("'{}'::jsonb")
_JSONB_ARRAY = sa.text("'[]'::jsonb")

_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_book_chapters_book_order", "book_chapters", ("book_id", "order_index")),
    (
        "ix_book_snapshots_chapter_created",
        "book_chapter_snapshots",
        ("chapter_id", "created_at"),
    ),
    ("ix_book_entities_book_type", "book_entities", ("book_id", "entity_type")),
    (
        "ix_book_sources_book_chapter",
        "book_chapter_sources",
        ("book_id", "chapter_id"),
    ),
    ("ix_book_jobs_book_status", "book_jobs", ("book_id", "status")),
    ("ix_book_proposals_book_status", "book_proposals", ("book_id", "status")),
)


def upgrade() -> None:
    op.create_table(
        "books",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "search_space_id",
            sa.Integer(),
            sa.ForeignKey("searchspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("subtitle", sa.String(length=500), nullable=True),
        sa.Column("author", sa.String(length=300), nullable=True),
        sa.Column(
            "book_type",
            sa.String(length=32),
            nullable=False,
            server_default="nonfiction",
        ),
        sa.Column(
            "language", sa.String(length=16), nullable=False, server_default="zh-CN"
        ),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="planning"
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_audience", sa.String(length=500), nullable=True),
        sa.Column(
            "target_word_count", sa.Integer(), nullable=False, server_default="50000"
        ),
        sa.Column(
            "style_guide",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_OBJECT,
        ),
        sa.Column(
            "source_scope",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_OBJECT,
        ),
        sa.Column(
            "cover_config",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_OBJECT,
        ),
        sa.Column(
            "linked_reader_item_id",
            sa.Integer(),
            sa.ForeignKey("reader_items.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("total_chapters", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_books_id", "books", ["id"])
    op.create_index("ix_books_search_space_id", "books", ["search_space_id"])
    op.create_index("ix_books_created_at", "books", ["created_at"])
    op.create_index("ix_books_updated_at", "books", ["updated_at"])
    op.create_index(
        "ix_books_space_updated",
        "books",
        ["search_space_id", sa.text("updated_at DESC")],
    )

    op.create_table(
        "book_chapters",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_id",
            sa.Integer(),
            sa.ForeignKey("book_chapters.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("chapter_key", sa.String(length=128), nullable=False),
        sa.Column(
            "node_kind", sa.String(length=16), nullable=False, server_default="chapter"
        ),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="idea"
        ),
        sa.Column("outline_brief", sa.Text(), nullable=True),
        sa.Column(
            "beat_sheet",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_ARRAY,
        ),
        sa.Column("content_md", sa.Text(), nullable=False, server_default=""),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "summary_is_manual", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "citations_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_OBJECT,
        ),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("target_word_count", sa.Integer(), nullable=True),
        sa.Column(
            "content_hash", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("book_id", "chapter_key", name="uq_book_chapter_key"),
    )
    op.create_index("ix_book_chapters_id", "book_chapters", ["id"])
    op.create_index("ix_book_chapters_created_at", "book_chapters", ["created_at"])
    op.create_index("ix_book_chapters_updated_at", "book_chapters", ["updated_at"])

    op.create_table(
        "book_chapter_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("book_chapters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("outline_brief", sa.Text(), nullable=True),
        sa.Column("content_md", sa.Text(), nullable=False, server_default=""),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_book_chapter_snapshots_id", "book_chapter_snapshots", ["id"])
    op.create_index(
        "ix_book_chapter_snapshots_created_at", "book_chapter_snapshots", ["created_at"]
    )

    op.create_table(
        "book_entities",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column(
            "aliases", postgresql.JSONB(), nullable=False, server_default=_JSONB_ARRAY
        ),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "attributes",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_OBJECT,
        ),
        sa.Column(
            "chapter_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_ARRAY,
        ),
        sa.Column(
            "is_always_inject",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "source_refs",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_ARRAY,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "book_id", "entity_type", "name", name="uq_book_entity_name"
        ),
    )
    op.create_index("ix_book_entities_id", "book_entities", ["id"])
    op.create_index("ix_book_entities_created_at", "book_entities", ["created_at"])
    op.create_index("ix_book_entities_updated_at", "book_entities", ["updated_at"])

    op.create_table(
        "book_chapter_sources",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("book_chapters.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_ref_id", sa.String(length=255), nullable=True),
        sa.Column("citation_key", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("locator", postgresql.JSONB(), nullable=True),
        sa.Column(
            "usage_role",
            sa.String(length=32),
            nullable=False,
            server_default="evidence",
        ),
        sa.Column("author_note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_book_chapter_sources_id", "book_chapter_sources", ["id"])
    op.create_index(
        "ix_book_chapter_sources_created_at", "book_chapter_sources", ["created_at"]
    )

    op.create_table(
        "book_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "search_space_id",
            sa.Integer(),
            sa.ForeignKey("searchspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("book_chapters.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="queued"
        ),
        sa.Column(
            "params", postgresql.JSONB(), nullable=False, server_default=_JSONB_OBJECT
        ),
        sa.Column("progress_current", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_message", sa.String(length=500), nullable=True),
        sa.Column("result_payload", postgresql.JSONB(), nullable=True),
        sa.Column("artifact_path", sa.String(length=500), nullable=True),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_book_jobs_id", "book_jobs", ["id"])
    op.create_index("ix_book_jobs_search_space_id", "book_jobs", ["search_space_id"])
    op.create_index("ix_book_jobs_status", "book_jobs", ["status"])
    op.create_index("ix_book_jobs_created_at", "book_jobs", ["created_at"])
    op.create_index("ix_book_jobs_updated_at", "book_jobs", ["updated_at"])

    op.create_table(
        "book_proposals",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("book_chapters.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("proposal_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "payload", postgresql.JSONB(), nullable=False, server_default=_JSONB_OBJECT
        ),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="pending"
        ),
        sa.Column(
            "source_job_id",
            sa.Integer(),
            sa.ForeignKey("book_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reviewed_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_book_proposals_id", "book_proposals", ["id"])
    op.create_index("ix_book_proposals_created_at", "book_proposals", ["created_at"])

    op.create_table(
        "book_consistency_reports",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "book_id",
            sa.Integer(),
            sa.ForeignKey("books.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "scope", sa.String(length=32), nullable=False, server_default="chapter"
        ),
        sa.Column(
            "target_chapter_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=_JSONB_ARRAY,
        ),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "issues", postgresql.JSONB(), nullable=False, server_default=_JSONB_ARRAY
        ),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warning_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "job_id",
            sa.Integer(),
            sa.ForeignKey("book_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_book_consistency_reports_id", "book_consistency_reports", ["id"]
    )
    op.create_index(
        "ix_book_consistency_reports_book_id", "book_consistency_reports", ["book_id"]
    )
    op.create_index(
        "ix_book_consistency_reports_created_at",
        "book_consistency_reports",
        ["created_at"],
    )

    for index_name, table_name, columns in _INDEXES:
        op.create_index(index_name, table_name, list(columns))


def downgrade() -> None:
    for index_name, table_name, _columns in reversed(_INDEXES):
        op.drop_index(index_name, table_name=table_name)

    op.drop_index(
        "ix_book_consistency_reports_created_at", table_name="book_consistency_reports"
    )
    op.drop_index(
        "ix_book_consistency_reports_book_id", table_name="book_consistency_reports"
    )
    op.drop_index(
        "ix_book_consistency_reports_id", table_name="book_consistency_reports"
    )
    op.drop_table("book_consistency_reports")

    op.drop_index("ix_book_proposals_created_at", table_name="book_proposals")
    op.drop_index("ix_book_proposals_id", table_name="book_proposals")
    op.drop_table("book_proposals")

    op.drop_index("ix_book_jobs_updated_at", table_name="book_jobs")
    op.drop_index("ix_book_jobs_created_at", table_name="book_jobs")
    op.drop_index("ix_book_jobs_status", table_name="book_jobs")
    op.drop_index("ix_book_jobs_search_space_id", table_name="book_jobs")
    op.drop_index("ix_book_jobs_id", table_name="book_jobs")
    op.drop_table("book_jobs")

    op.drop_index(
        "ix_book_chapter_sources_created_at", table_name="book_chapter_sources"
    )
    op.drop_index("ix_book_chapter_sources_id", table_name="book_chapter_sources")
    op.drop_table("book_chapter_sources")

    op.drop_index("ix_book_entities_updated_at", table_name="book_entities")
    op.drop_index("ix_book_entities_created_at", table_name="book_entities")
    op.drop_index("ix_book_entities_id", table_name="book_entities")
    op.drop_table("book_entities")

    op.drop_index(
        "ix_book_chapter_snapshots_created_at", table_name="book_chapter_snapshots"
    )
    op.drop_index("ix_book_chapter_snapshots_id", table_name="book_chapter_snapshots")
    op.drop_table("book_chapter_snapshots")

    op.drop_index("ix_book_chapters_updated_at", table_name="book_chapters")
    op.drop_index("ix_book_chapters_created_at", table_name="book_chapters")
    op.drop_index("ix_book_chapters_id", table_name="book_chapters")
    op.drop_table("book_chapters")

    op.drop_index("ix_books_space_updated", table_name="books")
    op.drop_index("ix_books_updated_at", table_name="books")
    op.drop_index("ix_books_created_at", table_name="books")
    op.drop_index("ix_books_search_space_id", table_name="books")
    op.drop_index("ix_books_id", table_name="books")
    op.drop_table("books")
