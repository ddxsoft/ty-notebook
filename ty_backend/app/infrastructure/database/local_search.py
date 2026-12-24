"""Transactional SQLite FTS projections with an explicit degraded mode."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    text,
)
from sqlalchemy.exc import DatabaseError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Document

logger = logging.getLogger(__name__)

# Separate from ORM metadata: these are Local-owned ordinary tables and are
# validated explicitly by local._schema_differences.
LOCAL_SEARCH_METADATA = MetaData()
SEARCH_CONTENT_MAP_TABLE = Table(
    "documents_fts_content_map",
    LOCAL_SEARCH_METADATA,
    Column(
        "document_id",
        Integer,
        ForeignKey("documents.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("generation", String(36), nullable=True),
    Column("dirty", Integer, nullable=False, server_default=text("0")),
)
PENDING_DELETE_TABLE = Table(
    "documents_fts_pending_delete",
    LOCAL_SEARCH_METADATA,
    Column("document_id", Integer, primary_key=True),
    Column("space_id", Integer, primary_key=True),
)
LOCAL_IMPORT_JOBS_TABLE = Table(
    "local_import_jobs",
    LOCAL_SEARCH_METADATA,
    Column("request_id", String(36), primary_key=True),
    Column("instance_id", String(36), nullable=False),
    Column(
        "search_space_id",
        Integer,
        ForeignKey("searchspaces.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column(
        "user_id",
        String(36),
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("source_key", String(255), nullable=False),
    Column("staged_path", String(500), nullable=False),
    Column("expected_generation", String(36), nullable=True),
    Column("status", String(32), nullable=False, server_default=text("'pending'")),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=True),
    Index(
        "ix_local_import_jobs_lookup",
        "instance_id",
        "search_space_id",
        "source_key",
    ),
)
LOCAL_SEARCH_TABLES = {
    table.name: table
    for table in (
        SEARCH_CONTENT_MAP_TABLE,
        PENDING_DELETE_TABLE,
        LOCAL_IMPORT_JOBS_TABLE,
    )
}

_FATAL_FTS_ERRORS = (
    "disk is full",
    "disk i/o error",
    "readonly",
    "read-only",
    "permission",
    "access denied",
    "database is locked",
    "database table is locked",
    "busy",
)


@dataclass(frozen=True)
class SearchStatus:
    mode: str
    reason: str | None = None


def _trigram_capability() -> str | None:
    """Exercise trigram in a throwaway in-memory database, never in business files."""
    try:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute(
                "CREATE VIRTUAL TABLE probe USING fts5(title, body, tokenize='trigram')"
            )
            connection.execute(
                "INSERT INTO probe(title, body) VALUES (?, ?)", ("古琴谱", "古琴谱")
            )
            hit = connection.execute(
                "SELECT rowid FROM probe WHERE probe MATCH ?", ('"古琴谱"',)
            ).fetchall()
            short = connection.execute(
                "SELECT rowid FROM probe WHERE probe MATCH ?", ('"古琴"',)
            ).fetchall()
            if hit != [(1,)] or short:
                return "SQLite FTS5 trigram 行为探测未通过"
    except sqlite3.Error as exc:
        return f"SQLite FTS5 trigram 不可用：{exc}"
    return None


def _recoverable_fts_error(exc: DatabaseError) -> bool:
    message = str(exc).lower()
    statement = str(getattr(exc, "statement", "")).lower()
    if any(token in message for token in _FATAL_FTS_ERRORS):
        return False
    if "documents_fts" not in statement:
        return False
    return any(
        token in message
        for token in (
            "fts5",
            "trigram",
            "no such tokenizer",
            "no such module",
            "malformed",
            "vtable",
            "no such table",
        )
    )


async def _availability(session: AsyncSession) -> SearchStatus:
    reason = _trigram_capability()
    if reason:
        return SearchStatus("literal", reason)

    rows = await session.execute(
        text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('documents_fts', 'documents_fts_content_map', "
            "'documents_fts_pending_delete')"
        )
    )
    tables = {row[0] for row in rows}
    required = {
        "documents_fts",
        "documents_fts_content_map",
        "documents_fts_pending_delete",
    }
    if not required <= tables:
        missing = ", ".join(sorted(required - tables))
        return SearchStatus("literal", f"SQLite FTS 派生对象缺失：{missing}")

    try:
        async with session.begin_nested():
            await session.execute(text("SELECT rowid FROM documents_fts LIMIT 1"))
    except DatabaseError as exc:
        if not _recoverable_fts_error(exc):
            raise
        return SearchStatus("literal", f"SQLite FTS 派生索引损坏：{exc}")
    return SearchStatus("fts")


async def search_status(session: AsyncSession) -> SearchStatus:
    """Return the usable mode plus a non-empty explanation when degraded."""
    status = await _availability(session)
    if status.mode != "fts":
        return status
    try:
        unsynced = await session.scalar(
            text(
                "SELECT CASE WHEN "
                "EXISTS(SELECT 1 FROM documents_fts_content_map WHERE dirty <> 0) "
                "OR EXISTS(SELECT 1 FROM documents_fts_pending_delete) "
                "OR EXISTS(SELECT 1 FROM documents d LEFT JOIN "
                "documents_fts_content_map m ON m.document_id=d.id "
                "LEFT JOIN documents_fts f ON f.rowid=d.id "
                "WHERE m.document_id IS NULL OR f.rowid IS NULL) "
                "THEN 1 ELSE 0 END"
            )
        )
    except DatabaseError as exc:
        if not _recoverable_fts_error(exc):
            raise
        return SearchStatus("literal", f"SQLite FTS 投影状态不可读：{exc}")
    if unsynced:
        return SearchStatus(
            "literal", "存在未同步、缺失或待删除的 SQLite 检索投影，需显式重建"
        )
    return status


async def probe_search(session: AsyncSession) -> str:
    """Return ``fts`` or ``literal`` without creating persistent objects."""
    status = await search_status(session)
    if status.mode != "fts":
        logger.warning("SQLite 检索降级为字面查询：%s", status.reason)
    return status.mode


async def sync_projection(session: AsyncSession, document: Document, body: str) -> None:
    """Upsert the ordinary map and FTS row in the caller's transaction."""
    await session.flush()
    document_id = document.id
    title = document.title or ""
    body = body or ""
    existing = (
        (
            await session.execute(
                text(
                    "SELECT title, body, generation, dirty "
                    "FROM documents_fts_content_map WHERE document_id=:id"
                ),
                {"id": document_id},
            )
        )
        .mappings()
        .first()
    )
    if existing is not None:
        same = existing["title"] == title and existing["body"] == body
        generation = (
            existing["generation"]
            if same and existing["generation"]
            else str(uuid.uuid4())
        )
        dirty = int(existing["dirty"] or 0)
    else:
        generation = str(uuid.uuid4())
        dirty = 0

    pending_spaces = set(
        (
            await session.execute(
                text(
                    "SELECT space_id FROM documents_fts_pending_delete "
                    "WHERE document_id=:id"
                ),
                {"id": document_id},
            )
        ).scalars()
    )
    cross_space_reuse = any(
        space_id != document.search_space_id for space_id in pending_spaces
    )
    status = await _availability(session)
    if status.mode != "fts":
        dirty = 1
        logger.warning(
            "SQLite 检索投影写入 document=%s 降级：%s", document_id, status.reason
        )
    elif cross_space_reuse:
        dirty = 1
        logger.warning("document_id=%s 跨空间复用，保留降级并要求全量重建", document_id)
    if pending_spaces:
        dirty = 1

    async def upsert_map(dirty_value: int) -> None:
        await session.execute(
            text(
                "INSERT INTO documents_fts_content_map"
                "(document_id, title, body, generation, dirty) "
                "VALUES (:id, :title, :body, :generation, :dirty) "
                "ON CONFLICT(document_id) DO UPDATE SET title=excluded.title, "
                "body=excluded.body, generation=excluded.generation, "
                "dirty=excluded.dirty"
            ),
            {
                "id": document_id,
                "title": title,
                "body": body,
                "generation": generation,
                "dirty": dirty_value,
            },
        )

    # Write the ordinary table first. This forces the DBAPI transaction to begin
    # before touching an FTS5 virtual table, whose writes must share the same
    # rollback boundary.
    await upsert_map(dirty)

    if status.mode == "fts" and not cross_space_reuse:
        try:
            async with session.begin_nested():
                await session.execute(
                    text("DELETE FROM documents_fts WHERE rowid=:id"),
                    {"id": document_id},
                )
                await session.execute(
                    text(
                        "INSERT INTO documents_fts(rowid, title, body) "
                        "VALUES (:id, :title, :body)"
                    ),
                    {"id": document_id, "title": title, "body": body},
                )
        except DatabaseError as exc:
            if not _recoverable_fts_error(exc):
                raise
            dirty = 1
            logger.warning(
                "SQLite FTS 写入 document=%s 失败，保留 dirty：%s", document_id, exc
            )
            await upsert_map(1)


async def remove_projection(session: AsyncSession, document_id: int) -> None:
    """Remove one document projection before the caller deletes business data."""
    space_id = await session.scalar(
        text("SELECT search_space_id FROM documents WHERE id=:id"),
        {"id": document_id},
    )
    if space_id is None:
        # The document is already gone; leave any durable deletion memory intact.
        return

    # Start with an ordinary-table write so the FTS removal below is inside an
    # actual SQLite transaction and rolls back with the business delete.
    await session.execute(
        text("DELETE FROM documents_fts_content_map WHERE document_id=:id"),
        {"id": document_id},
    )
    status = await _availability(session)
    removed = False
    if status.mode == "fts":
        try:
            async with session.begin_nested():
                await session.execute(
                    text("DELETE FROM documents_fts WHERE rowid=:id"),
                    {"id": document_id},
                )
            removed = True
        except DatabaseError as exc:
            if not _recoverable_fts_error(exc):
                raise
            logger.warning(
                "SQLite FTS 删除 document=%s 失败，记录待修复删除：%s",
                document_id,
                exc,
            )
    if not removed:
        await session.execute(
            text(
                "INSERT OR IGNORE INTO documents_fts_pending_delete"
                "(document_id, space_id) VALUES (:id, :space)"
            ),
            {"id": document_id, "space": space_id},
        )
