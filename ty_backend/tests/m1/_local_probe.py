"""M1/T6 Local 数据库探针：只读检查、单行写入与故障注入。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import uuid
from pathlib import Path


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path)


def _inspect(database: Path, checkpoint: Path) -> dict:
    connection = _connect(database)
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        version = None
        if "local_alembic_version" in tables:
            row = connection.execute(
                "SELECT version_num FROM local_alembic_version"
            ).fetchone()
            version = row[0] if row else None
        business_instance = None
        if "local_instance" in tables:
            row = connection.execute(
                "SELECT instance_id FROM local_instance"
            ).fetchone()
            business_instance = row[0] if row else None
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()

    checkpoint_connection = _connect(checkpoint)
    try:
        checkpoint_tables = [
            row[0]
            for row in checkpoint_connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
        checkpoint_instance = None
        if "local_instance" in checkpoint_tables:
            row = checkpoint_connection.execute(
                "SELECT instance_id FROM local_instance"
            ).fetchone()
            checkpoint_instance = row[0] if row else None
    finally:
        checkpoint_connection.close()

    return {
        "version": version,
        "business_instance": business_instance,
        "checkpoint_instance": checkpoint_instance,
        "instance_bound": business_instance is not None
        and business_instance == checkpoint_instance,
        "journal_mode": journal_mode,
        "tables": tables,
        "checkpoint_tables": checkpoint_tables,
    }


def _seed(database: Path) -> dict:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    import app.db as db

    engine = create_engine(f"sqlite:///{database.as_posix()}")
    try:
        with Session(engine) as session:
            user = db.User(
                email="m1-local@example.invalid",
                hashed_password="hash",
                is_active=True,
                is_superuser=False,
                is_verified=True,
            )
            session.add(user)
            session.commit()
            space = db.SearchSpace(name="M1", user_id=user.id)
            session.add(space)
            session.commit()
            return {"space_id": space.id}
    finally:
        engine.dispose()


def _count_spaces(database: Path) -> dict:
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import Session

    import app.db as db

    engine = create_engine(f"sqlite:///{database.as_posix()}")
    try:
        with Session(engine) as session:
            total = session.scalar(select(func.count()).select_from(db.SearchSpace))
            return {"spaces": int(total or 0)}
    finally:
        engine.dispose()


def _corrupt_binding(checkpoint: Path) -> dict:
    connection = _connect(checkpoint)
    try:
        connection.execute(
            "UPDATE local_instance SET instance_id = ?", (str(uuid.uuid4()),)
        )
        connection.commit()
    finally:
        connection.close()
    return {"ok": True}


def _set_version(database: Path, version: str) -> dict:
    connection = _connect(database)
    try:
        connection.execute(
            "UPDATE local_alembic_version SET version_num = ?", (version,)
        )
        connection.commit()
    finally:
        connection.close()
    return {"version": version}


def _unknown_schema(database: Path) -> dict:
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = _connect(database)
    try:
        connection.execute("CREATE TABLE foreign_table (id INTEGER PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()
    return {"created": str(database)}


def _corrupt_file(database: Path) -> dict:
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_bytes(b"not a sqlite database" * 8)
    return {"bytes": database.stat().st_size}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=[
            "inspect",
            "seed",
            "count",
            "corrupt-binding",
            "set-version",
            "unknown-schema",
            "empty-checkpoint",
            "corrupt-file",
        ],
        required=True,
    )
    parser.add_argument("--database", required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--value", default=None)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    database = Path(opts.database)
    checkpoint = Path(opts.checkpoint)
    if opts.mode == "inspect":
        payload = _inspect(database, checkpoint)
    elif opts.mode == "seed":
        payload = _seed(database)
    elif opts.mode == "count":
        payload = _count_spaces(database)
    elif opts.mode == "corrupt-binding":
        payload = _corrupt_binding(checkpoint)
    elif opts.mode == "set-version":
        payload = _set_version(database, opts.value or "9999_future")
    elif opts.mode == "unknown-schema":
        payload = _unknown_schema(database)
    elif opts.mode == "empty-checkpoint":
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        connection = _connect(checkpoint)
        connection.execute("CREATE TABLE placeholder (id INTEGER PRIMARY KEY)")
        connection.commit()
        connection.close()
        payload = {"created": str(checkpoint)}
    else:
        payload = _corrupt_file(database)

    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
