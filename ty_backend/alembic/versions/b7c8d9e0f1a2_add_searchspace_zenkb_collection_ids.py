"""add searchspace zenkb_collection_ids

Revision ID: b7c8d9e0f1a2
Revises: 86ef51dfe776
Create Date: 2026-12-22 00:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b7c8d9e0f1a2"
down_revision: str | None = "86ef51dfe776"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "searchspaces",
        sa.Column(
            "zenkb_collection_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("searchspaces", "zenkb_collection_ids")
