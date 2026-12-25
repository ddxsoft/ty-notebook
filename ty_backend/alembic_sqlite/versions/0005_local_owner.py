"""Bind a Local owner only in the business database."""

import sqlalchemy as sa

from alembic import op

revision = "0005_local_owner"
down_revision = "0004_executions"


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("local_instance") and "owner_user_id" not in {
        col["name"] for col in inspector.get_columns("local_instance")
    }:
        op.add_column("local_instance", sa.Column("owner_user_id", sa.Text()))


def downgrade():
    op.drop_column("local_instance", "owner_user_id")
