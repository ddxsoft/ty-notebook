"""Local search projections, deletion memory and first-upload jobs."""

from sqlalchemy.exc import DatabaseError

from alembic import op

revision = "0003_search"
down_revision = "0002_oauth"
branch_labels = None
depends_on = None


def _create_fts_table() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("SAVEPOINT create_local_fts")
    try:
        bind.exec_driver_sql(
            "CREATE VIRTUAL TABLE documents_fts USING fts5("
            "title, body, tokenize='trigram')"
        )
    except DatabaseError as exc:
        message = str(exc).lower()
        recoverable = (
            "fts5",
            "tokenizer",
            "trigram",
            "no such module",
        )
        if not any(token in message for token in recoverable):
            raise
        # Missing optional FTS/trigram support must not make business data
        # unopenable. Writes remain dirty until an explicit maintenance rebuild.
        bind.exec_driver_sql("ROLLBACK TO create_local_fts")
        bind.exec_driver_sql("RELEASE create_local_fts")
    else:
        bind.exec_driver_sql("RELEASE create_local_fts")


def upgrade():
    op.execute(
        """CREATE TABLE documents_fts_content_map (
            document_id INTEGER NOT NULL PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            generation VARCHAR(36),
            dirty INTEGER NOT NULL DEFAULT 0 CHECK (dirty IN (0, 1)),
            FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
        )"""
    )
    op.execute(
        """CREATE TABLE documents_fts_pending_delete (
            document_id INTEGER NOT NULL,
            space_id INTEGER NOT NULL,
            PRIMARY KEY (document_id, space_id)
        )"""
    )
    op.execute(
        """CREATE TABLE local_import_jobs (
            request_id VARCHAR(36) NOT NULL PRIMARY KEY,
            instance_id VARCHAR(36) NOT NULL,
            search_space_id INTEGER NOT NULL,
            user_id VARCHAR(36) NOT NULL,
            source_key VARCHAR(255) NOT NULL,
            staged_path VARCHAR(500) NOT NULL,
            expected_generation VARCHAR(36),
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            created_at DATETIME NOT NULL,
            updated_at DATETIME,
            FOREIGN KEY(search_space_id) REFERENCES searchspaces(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES user(id) ON DELETE CASCADE
        )"""
    )
    op.execute(
        "CREATE INDEX ix_local_import_jobs_lookup "
        "ON local_import_jobs (instance_id, search_space_id, source_key)"
    )
    _create_fts_table()


def downgrade():
    raise RuntimeError("Restore the pre-upgrade pair to preserve Local search data")
