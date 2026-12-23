"""Shared fixtures for the v0.4.0 M4 export and reader-publish tests.

The M3 in-memory SQLite schema is extended with the Reader Layer tables that
were introduced by v0.3.0, so export jobs and ``publish-to-reader``
orchestration run against real relational rows without PostgreSQL.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests.writing_m3_support import M3_SCHEMA_DDL

M4_READER_DDL: tuple[str, ...] = (
    """
    CREATE TABLE reader_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        source_type VARCHAR(32) NOT NULL,
        source_id VARCHAR(255) NOT NULL,
        source_collection_id VARCHAR(128),
        source_revision_id VARCHAR(128),
        title VARCHAR(500) NOT NULL,
        author VARCHAR(300),
        kind VARCHAR(16) NOT NULL,
        format VARCHAR(32) NOT NULL,
        source_lang VARCHAR(16) NOT NULL,
        parse_status VARCHAR(32) NOT NULL,
        parse_error TEXT,
        total_chapters INTEGER NOT NULL,
        total_blocks INTEGER NOT NULL,
        item_metadata JSON,
        updated_at DATETIME NOT NULL,
        UNIQUE (search_space_id, source_type, source_id)
    )
    """,
    """
    CREATE TABLE reader_chapters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        reader_item_id INTEGER NOT NULL,
        parent_id INTEGER,
        chapter_key VARCHAR(128) NOT NULL,
        order_index INTEGER NOT NULL,
        level INTEGER NOT NULL,
        title VARCHAR(500) NOT NULL,
        locator JSON,
        block_count INTEGER NOT NULL,
        char_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE reader_blocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        reader_item_id INTEGER NOT NULL,
        chapter_id INTEGER NOT NULL,
        order_index INTEGER NOT NULL,
        block_type VARCHAR(32) NOT NULL,
        source_text TEXT NOT NULL,
        content_hash VARCHAR(64) NOT NULL,
        locator JSON,
        translatable BOOLEAN NOT NULL
    )
    """,
    """
    CREATE TABLE block_translations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        block_id INTEGER NOT NULL,
        reader_item_id INTEGER NOT NULL,
        chapter_id INTEGER NOT NULL,
        content_hash VARCHAR(64) NOT NULL,
        target_lang VARCHAR(16) NOT NULL,
        style VARCHAR(32) NOT NULL,
        translated_text TEXT NOT NULL,
        provider VARCHAR(32) NOT NULL,
        model_name VARCHAR(128) NOT NULL,
        is_user_edited BOOLEAN NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE (block_id, target_lang, style)
    )
    """,
    """
    CREATE TABLE reading_progress (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        user_id CHAR(32) NOT NULL,
        reader_item_id INTEGER NOT NULL,
        last_chapter_id INTEGER,
        last_block_id INTEGER,
        progress_percent FLOAT NOT NULL,
        bookmarks JSON NOT NULL,
        view_prefs JSON NOT NULL,
        last_read_at DATETIME NOT NULL,
        UNIQUE (user_id, reader_item_id)
    )
    """,
)


async def build_m4_session_maker():
    """Create an isolated in-memory SQLite database with the M3 + Reader schema."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in (*M3_SCHEMA_DDL, *M4_READER_DDL):
            await conn.execute(text(ddl))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def dispose() -> None:
        await engine.dispose()

    return maker, dispose
