"""M1/T7 PG 样本与只读检查工具（在一次性实例内运行）。

- ``alembic``：把库迁移到指定历史 revision（使用真实历史脚本）。
- ``seed_legacy``：用原始 SQL 写入旧样本，不复用新 ORM。
- ``create_all``：生成 v0.4.0 风格的未版本化库（近似样本，见验证记录）。
- ``inspect``：读取版本、表、向量维度、索引与业务行数。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

VECTOR = "[" + ",".join(["0.1"] * 768) + "]"


def _connect(url: str):
    import psycopg

    dsn = url.replace("postgresql+asyncpg://", "postgresql://")
    return psycopg.connect(dsn)


def _alembic(url: str, revision: str) -> dict:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, revision)
    return {"revision": revision}


def _create_all(url: str) -> dict:
    from sqlalchemy import create_engine

    import app.db as db

    engine = create_engine(url.replace("+asyncpg", "+psycopg"))
    try:
        db.Base.metadata.create_all(engine)
    finally:
        engine.dispose()
    return {"tables": len(db.Base.metadata.tables)}


def _seed_legacy(url: str) -> dict:
    import uuid

    user_id = str(uuid.uuid4())
    with _connect(url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                'INSERT INTO "user" (id, email, hashed_password, is_active, '
                "is_superuser, is_verified) VALUES (%s, %s, %s, true, false, true)",
                (user_id, "m1-pg@example.invalid", "hash"),
            )
            cursor.execute(
                "INSERT INTO searchspaces (name, user_id, citations_enabled, "
                "qna_custom_instructions, created_at) "
                "VALUES (%s, %s, true, '', now()) RETURNING id",
                ("M1", user_id),
            )
            space_id = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO documents (title, document_type, content, content_hash, "
                "embedding, search_space_id, created_at) VALUES "
                "(%s, %s, %s, %s, %s::vector, %s, now()) RETURNING id",
                ("legacy", "NOTE", "正文", "hash-legacy", VECTOR, space_id),
            )
            document_id = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO chunks (content, embedding, document_id, created_at) "
                "VALUES (%s, %s::vector, %s, now())",
                ("chunk", VECTOR, document_id),
            )
        connection.commit()
    return {"user_id": user_id, "space_id": space_id, "document_id": document_id}


def _inspect(url: str) -> dict:
    with _connect(url) as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() "
                "ORDER BY tablename"
            )
            tables = [row[0] for row in cursor.fetchall()]
            version = None
            if "alembic_version" in tables:
                cursor.execute("SELECT version_num FROM alembic_version")
                row = cursor.fetchone()
                version = row[0] if row else None
            cursor.execute(
                "SELECT c.relname, format_type(a.atttypid, a.atttypmod) "
                "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                "WHERE c.relnamespace = current_schema()::regnamespace "
                "AND c.relname IN ('documents','chunks') AND a.attname='embedding' "
                "AND NOT a.attisdropped ORDER BY c.relname"
            )
            dimensions = [list(row) for row in cursor.fetchall()]
            cursor.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                "ORDER BY indexname"
            )
            indexes = [row[0] for row in cursor.fetchall()]
            counts = {}
            for table in (
                "user",
                "searchspaces",
                "documents",
                "chunks",
                "oauth_account",
            ):
                if table in tables:
                    cursor.execute(f'SELECT count(*) FROM "{table}"')
                    counts[table] = cursor.fetchone()[0]
    return {
        "tables": tables,
        "version": version,
        "dimensions": dimensions,
        "indexes": indexes,
        "counts": counts,
    }


def _drop_oauth(url: str) -> dict:
    with _connect(url) as connection, connection.cursor() as cursor:
        cursor.execute("DROP TABLE IF EXISTS oauth_account CASCADE")
        connection.commit()
    return {"dropped": "oauth_account"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=["alembic", "create_all", "seed_legacy", "inspect", "drop_oauth"],
        required=True,
    )
    parser.add_argument("--url", required=True)
    parser.add_argument("--revision", default="head")
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    os.environ.setdefault("APP_PROFILE", "server")
    os.environ.setdefault("DATABASE_URL", opts.url)

    if opts.mode == "alembic":
        payload = _alembic(opts.url, opts.revision)
    elif opts.mode == "create_all":
        payload = _create_all(opts.url)
    elif opts.mode == "seed_legacy":
        payload = _seed_legacy(opts.url)
    elif opts.mode == "drop_oauth":
        payload = _drop_oauth(opts.url)
    else:
        payload = _inspect(opts.url)

    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
