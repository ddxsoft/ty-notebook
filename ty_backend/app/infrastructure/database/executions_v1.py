"""Frozen SQLite delivery schema for revision 0004."""

from sqlalchemy import Column, Index, Integer, MetaData, Table, Text, text

executions = Table(
    "local_executions",
    MetaData(),
    Column("task_id", Text, primary_key=True),
    Column("instance_id", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("payload", Text),
    Column("state", Text, nullable=False),
    Column(
        "created_at", Text, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    ),
    Column("result", Text),
    Column("owner", Text),
    Column("space_id", Integer),
    Column("external_pending", Integer, nullable=False, server_default=text("0")),
    Index("local_ready", "instance_id", "state"),
    Index(
        "local_podcast_slot",
        "instance_id",
        "space_id",
        unique=True,
        sqlite_where=text(
            "name='generate_content_podcast' AND state IN ('reserved','queued','running','cancelling','pending_reconcile')"
        ),
    ),
)
