"""M1/T4 类型探针：编译双库元数据并在临时文件上验证读写契约。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _compile(sandbox_label: str) -> dict:
    from sqlalchemy.dialects import postgresql, sqlite
    from sqlalchemy.schema import CreateTable

    import app.db as db

    sqlite_errors: dict[str, str] = {}
    pg_errors: dict[str, str] = {}
    sqlite_ddl: list[str] = []
    pg_ddl: list[str] = []

    for name, table in sorted(db.Base.metadata.tables.items()):
        try:
            sqlite_ddl.append(str(CreateTable(table).compile(dialect=sqlite.dialect())))
        except Exception as exc:
            sqlite_errors[name] = f"{type(exc).__name__}: {exc}"
        try:
            pg_ddl.append(str(CreateTable(table).compile(dialect=postgresql.dialect())))
        except Exception as exc:
            pg_errors[name] = f"{type(exc).__name__}: {exc}"

    return {
        "label": sandbox_label,
        "profile": db._settings.profile,
        "tables": len(db.Base.metadata.tables),
        "table_names": sorted(db.Base.metadata.tables),
        "sqlite_errors": sqlite_errors,
        "pg_errors": pg_errors,
        "sqlite_ddl": "\n".join(sqlite_ddl),
        "pg_ddl": "\n".join(pg_ddl),
        "has_session_uuid": "session_uuid"
        in db.Base.metadata.tables["new_chat_threads"].columns,
    }


def _roundtrip(database: Path) -> dict:
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    import app.db as db

    engine = create_engine(f"sqlite:///{database.as_posix()}")
    db.Base.metadata.create_all(engine)
    result: dict = {}

    with Session(engine) as session:
        user = db.User(
            email="m1-types@example.invalid",
            hashed_password="hash",
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
        session.add(user)
        session.commit()
        user_pk = user.id
        user_id = str(user.id)

        space_null = db.SearchSpace(name="null", user_id=user.id)
        space_empty = db.SearchSpace(
            name="empty", user_id=user.id, zenkb_collection_ids=[]
        )
        space_list = db.SearchSpace(
            name="list", user_id=user.id, zenkb_collection_ids=["a", "b"]
        )
        session.add_all([space_null, space_empty, space_list])
        session.flush()

        role_a = db.SearchSpaceRole(name="Owner", search_space_id=space_null.id)
        role_b = db.SearchSpaceRole(name="Viewer", search_space_id=space_null.id)
        role_a.permissions = ["*"]
        log = db.Log(
            level=db.LogLevel.WARNING,
            status=db.LogStatus.SUCCESS,
            message="m1",
            search_space_id=space_null.id,
        )
        document = db.Document(
            title="doc",
            document_type=db.DocumentType.NOTE,
            content="正文",
            content_hash="hash-1",
            search_space_id=space_null.id,
        )
        session.add_all([role_a, role_b, log, document])
        session.commit()
        ids = {
            "space_null": space_null.id,
            "space_empty": space_empty.id,
            "space_list": space_list.id,
            "role_a": role_a.id,
            "role_b": role_b.id,
            "log": log.id,
            "document": document.id,
        }
        role_a_id, role_b_id = role_a.id, role_b.id
        del role_a, role_b

    with Session(engine) as session:
        spaces = {
            space.name: space for space in session.scalars(select(db.SearchSpace))
        }
        result["zenkb"] = {
            "null": spaces["null"].zenkb_collection_ids,
            "empty": spaces["empty"].zenkb_collection_ids,
            "list": spaces["list"].zenkb_collection_ids,
        }
        role_a = session.get(db.SearchSpaceRole, role_a_id)
        role_b = session.get(db.SearchSpaceRole, role_b_id)
        result["permissions"] = {
            "a": list(role_a.permissions),
            "b": list(role_b.permissions),
            "shared_object": role_a.permissions is role_b.permissions,
        }
        log = session.get(db.Log, ids["log"])
        result["datetime"] = {
            "created_at_utc": log.created_at.tzinfo is not None
            and log.created_at.utcoffset().total_seconds() == 0,
            "enum_level": log.level.name,
            "enum_status": log.status.name,
        }
        space_null = session.get(db.SearchSpace, ids["space_null"])
        result["booleans"] = {"citations_enabled": space_null.citations_enabled}

        document = session.get(db.Document, ids["document"])
        result["embedding"] = {"is_sql_null": document.embedding is None}

        stored_user = session.get(db.User, user_pk)
        result["user"] = {
            "id_length": len(str(stored_user.id)),
            "has_hyphen": "-" in str(stored_user.id),
            "space_user_id_equal": str(space_null.user_id) == str(stored_user.id),
        }

        joined = session.execute(
            select(db.SearchSpace.name).join(
                db.User, db.SearchSpace.user_id == db.User.id
            )
        ).scalars()
        result["join_rows"] = len(list(joined))

    engine.dispose()
    result["user_id"] = user_id
    return result


def _session_identity(database: Path) -> dict:
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    import app.db as db

    engine = create_engine(f"sqlite:///{database.as_posix()}")
    db.Base.metadata.create_all(engine)

    with Session(engine) as session:
        user = db.User(
            email="m1-session@example.invalid",
            hashed_password="hash",
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
        session.add(user)
        session.commit()

        space_a = db.SearchSpace(name="A", user_id=user.id)
        session.add(space_a)
        session.commit()
        thread_a = db.NewChatThread(search_space_id=space_a.id)
        session.add(thread_a)
        session.commit()
        old_id, old_uuid = thread_a.id, thread_a.session_uuid
        session.delete(thread_a)
        session.commit()

        space_b = db.SearchSpace(name="B", user_id=user.id)
        session.add(space_b)
        session.commit()
        replacement = db.NewChatThread(search_space_id=space_b.id)
        session.add(replacement)
        session.commit()
        new_id, new_uuid = replacement.id, replacement.session_uuid

    engine.dispose()

    engine = create_engine(f"sqlite:///{database.as_posix()}")
    with Session(engine) as session:
        reopened = session.get(db.NewChatThread, new_id)
        reopened_id = reopened.id
        reopened_uuid = reopened.session_uuid
        threads = list(session.scalars(select(db.NewChatThread)))
    engine.dispose()

    return {
        "old_id": old_id,
        "new_id": new_id,
        "old_uuid": str(old_uuid),
        "new_uuid": str(new_uuid),
        "reopened_id": reopened_id,
        "reopened_uuid": str(reopened_uuid),
        "reused_integer_id": old_id == new_id,
        "uuid_changed": str(old_uuid) != str(new_uuid),
        "has_session_uuid_column": "session_uuid" in db.NewChatThread.__table__.columns,
        "thread_rows_after_reopen": len(threads),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode", choices=["compile", "roundtrip", "session"], required=True
    )
    parser.add_argument("--database", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    if opts.mode == "compile":
        payload = _compile("compile")
    elif opts.mode == "roundtrip":
        payload = _roundtrip(Path(opts.database))
    else:
        payload = _session_identity(Path(opts.database))

    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
