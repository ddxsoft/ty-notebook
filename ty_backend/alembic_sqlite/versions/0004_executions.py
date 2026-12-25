"""Durable local deliveries. Business progress stays on the original records."""

from alembic import op

revision = "0004_executions"
down_revision = "0003_search"
branch_labels = None
depends_on = None


def upgrade():
    from app.infrastructure.database.executions_v1 import executions

    executions.create(op.get_bind())


def downgrade():
    op.drop_table("local_executions")
