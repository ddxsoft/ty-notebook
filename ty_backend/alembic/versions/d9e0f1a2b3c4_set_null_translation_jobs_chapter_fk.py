"""change translation_jobs.chapter_id FK to ON DELETE SET NULL

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-12-22 17:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9e0f1a2b3c4"
down_revision: str | None = "c8d9e0f1a2b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "fk_translation_jobs_chapter_id"


def _find_chapter_fk_name() -> str | None:
    inspector = sa.inspect(op.get_bind())
    for fk in inspector.get_foreign_keys("translation_jobs"):
        if (
            fk.get("constrained_columns") == ["chapter_id"]
            and fk.get("referred_table") == "reader_chapters"
        ):
            return fk.get("name")
    return None


def upgrade() -> None:
    existing_fk = _find_chapter_fk_name() or "translation_jobs_chapter_id_fkey"
    op.drop_constraint(existing_fk, "translation_jobs", type_="foreignkey")
    op.create_foreign_key(
        _FK_NAME,
        "translation_jobs",
        "reader_chapters",
        ["chapter_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    existing_fk = _find_chapter_fk_name() or _FK_NAME
    op.drop_constraint(existing_fk, "translation_jobs", type_="foreignkey")
    op.create_foreign_key(
        "translation_jobs_chapter_id_fkey",
        "translation_jobs",
        "reader_chapters",
        ["chapter_id"],
        ["id"],
        ondelete="CASCADE",
    )
