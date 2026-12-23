"""T2 真实 SQLite 文件探测：ORM 编译审计、替身元数据、约束/FTS/身份复用。"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import traceback
import types
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from _guard import install_guard


def _fake_config(auth_type: str, dim: int, db_path: Path) -> types.ModuleType:
    module = types.ModuleType("app.config")
    module.config = SimpleNamespace(
        AUTH_TYPE=auth_type,
        DATABASE_URL=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        embedding_model_instance=SimpleNamespace(dimension=dim),
        PAGES_LIMIT=999999999,
    )
    return module


def _compile_audit(db_module: Any) -> dict[str, Any]:
    from pgvector.sqlalchemy import Vector
    from sqlalchemy import ARRAY
    from sqlalchemy.dialects import sqlite as sqlite_dialect
    from sqlalchemy.dialects.postgresql import JSONB, UUID
    from sqlalchemy.schema import CreateTable

    dialect = sqlite_dialect.dialect()
    failures: list[dict[str, Any]] = []
    for name, table in db_module.Base.metadata.tables.items():
        try:
            str(CreateTable(table).compile(dialect=dialect))
        except Exception as exc:
            text = str(exc)
            match = re.search(r"column '([^']+)'", text)
            failures.append(
                {
                    "table": name,
                    "first_failing_column": match.group(1) if match else None,
                    "error_type": type(exc).__name__,
                }
            )
    type_counts = {"jsonb": 0, "array": 0, "vector": 0, "pg_uuid": 0}
    for table in db_module.Base.metadata.tables.values():
        for col in table.columns:
            if isinstance(col.type, JSONB):
                type_counts["jsonb"] += 1
            if isinstance(col.type, ARRAY):
                type_counts["array"] += 1
            if isinstance(col.type, Vector):
                type_counts["vector"] += 1
            if isinstance(col.type, UUID):
                type_counts["pg_uuid"] += 1
    return {
        "table_count": len(db_module.Base.metadata.tables),
        "failing_table_count": len(failures),
        "failures": failures,
        "type_counts": type_counts,
    }


def _adapt_metadata(db_module: Any) -> tuple[Any, list[str]]:
    from fastapi_users_db_sqlalchemy.generics import GUID
    from pgvector.sqlalchemy import Vector
    from sqlalchemy import ARRAY, JSON, DefaultClause, MetaData, text
    from sqlalchemy.dialects.postgresql import JSONB, UUID
    from sqlalchemy.sql.elements import TextClause

    adapted = MetaData()
    for table in db_module.Base.metadata.tables.values():
        table.to_metadata(adapted)

    replaced: list[str] = []
    for table in adapted.tables.values():
        for col in table.columns:
            col_type = col.type
            if isinstance(col_type, JSONB):
                col.type = JSON()
                replaced.append(f"{table.name}.{col.name}:JSONB->JSON")
            elif isinstance(col_type, ARRAY):
                col.type = JSON()
                replaced.append(f"{table.name}.{col.name}:ARRAY->JSON")
            elif isinstance(col_type, Vector):
                col.type = JSON()
                replaced.append(f"{table.name}.{col.name}:VECTOR->JSON")
            elif isinstance(col_type, UUID):
                col.type = GUID()
                replaced.append(f"{table.name}.{col.name}:UUID->GUID")
            if col.server_default is not None:
                arg = col.server_default.arg
                raw = arg.text if isinstance(arg, TextClause) else str(arg)
                if "::" in raw:
                    cleaned = raw.replace("::jsonb", "").replace("::json", "")
                    col.server_default = DefaultClause(text(cleaned))
                    replaced.append(f"{table.name}.{col.name}:default:{raw}->{cleaned}")
    return adapted, replaced


def _configure_engine(db_path: Path) -> Any:
    from sqlalchemy import create_engine, event
    from sqlalchemy.engine import URL

    engine = create_engine(URL.create("sqlite", database=str(db_path)))

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

    return engine


def _pragma_snapshot(conn: Any) -> dict[str, Any]:
    from sqlalchemy import text

    return {
        "foreign_keys": conn.execute(text("PRAGMA foreign_keys")).scalar(),
        "busy_timeout": conn.execute(text("PRAGMA busy_timeout")).scalar(),
        "journal_mode": conn.execute(text("PRAGMA journal_mode")).scalar(),
        "synchronous": conn.execute(text("PRAGMA synchronous")).scalar(),
    }


def _exercise_schema(
    db: Any, adapted: Any, engine: Any, db_path: Path
) -> dict[str, Any]:
    from sqlalchemy import delete, insert, select, text
    from sqlalchemy.exc import IntegrityError

    tables = adapted.tables
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    out: dict[str, Any] = {}

    with engine.begin() as conn:
        conn.execute(
            insert(tables["user"]).values(
                id=user_id,
                email="v050-probe@example.invalid",
                hashed_password="synthetic-password",
                is_active=True,
                is_superuser=False,
                is_verified=True,
                pages_limit=999999999,
                pages_used=0,
            )
        )
        space_ids: dict[str, int] = {}
        for label, collections in (
            ("A", None),
            ("B", []),
            ("C", ["collection-synthetic"]),
        ):
            result = conn.execute(
                insert(tables["searchspaces"]).values(
                    name=f"space-{label}",
                    description=None,
                    citations_enabled=True,
                    qna_custom_instructions="",
                    zenkb_collection_ids=collections,
                    user_id=user_id,
                    created_at=now,
                )
            )
            space_ids[label] = result.inserted_primary_key[0]

        role_result = conn.execute(
            insert(tables["search_space_roles"]).values(
                name="Owner",
                description="owner role",
                permissions=["*", "documents:read"],
                is_default=False,
                is_system_role=True,
                search_space_id=space_ids["A"],
                created_at=now,
            )
        )
        role_id = role_result.inserted_primary_key[0]
        conn.execute(
            insert(tables["search_space_memberships"]).values(
                user_id=user_id,
                search_space_id=space_ids["A"],
                role_id=role_id,
                is_owner=True,
                joined_at=now,
                invited_by_invite_id=None,
                created_at=now,
            )
        )

    out["space_ids"] = space_ids
    out["role_id"] = role_id

    # 重新从引擎取连接读取，验证类型往返、UUID JOIN 与权限数组。
    with engine.connect() as conn:
        collection_readback = {
            label: conn.execute(
                select(tables["searchspaces"].c.zenkb_collection_ids).where(
                    tables["searchspaces"].c.id == sid
                )
            ).scalar()
            for label, sid in space_ids.items()
        }
        permissions = conn.execute(
            select(tables["search_space_roles"].c.permissions).where(
                tables["search_space_roles"].c.id == role_id
            )
        ).scalar()
        join_row = conn.execute(
            select(
                tables["user"].c.id,
                tables["searchspaces"].c.name,
                tables["search_space_roles"].c.name,
                tables["search_space_memberships"].c.is_owner,
            )
            .select_from(
                tables["user"]
                .join(
                    tables["search_space_memberships"],
                    tables["user"].c.id == tables["search_space_memberships"].c.user_id,
                )
                .join(
                    tables["searchspaces"],
                    tables["searchspaces"].c.id
                    == tables["search_space_memberships"].c.search_space_id,
                )
                .join(
                    tables["search_space_roles"],
                    tables["search_space_roles"].c.id
                    == tables["search_space_memberships"].c.role_id,
                )
            )
            .where(tables["user"].c.id == user_id)
        ).one()
        raw_user = conn.execute(
            text("SELECT id, length(id), instr(id, '-') FROM user WHERE id = :id"),
            {"id": str(user_id)},
        ).one()
        raw_space_user = conn.execute(
            text("SELECT user_id, length(user_id) FROM searchspaces WHERE id = :id"),
            {"id": space_ids["A"]},
        ).one()
        fk_check = conn.execute(text("PRAGMA foreign_key_check")).all()
        integrity = conn.execute(text("PRAGMA integrity_check")).scalar()

    out["collection_readback"] = collection_readback
    out["permissions_readback"] = permissions
    out["uuid_join"] = {
        "user_id_is_uuid": isinstance(join_row[0], uuid.UUID),
        "user_id_matches": str(join_row[0]) == str(user_id),
        "space_name": join_row[1],
        "role_name": join_row[2],
        "is_owner": bool(join_row[3]),
    }
    out["raw_uuid_storage"] = {
        "user_id_length": raw_user[1],
        "user_id_has_hyphen": raw_user[2] > 0,
        "space_user_id_length": raw_space_user[1],
        "space_user_id_equals_user_id": raw_space_user[0] == raw_user[0],
    }
    out["foreign_key_check_rows"] = len(fk_check)
    out["integrity_check"] = integrity

    # 非法外键必须由每条连接的 PRAGMA foreign_keys=ON 拒绝。
    rejected = False
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(tables["search_space_memberships"]).values(
                    user_id=uuid.uuid4(),
                    search_space_id=space_ids["A"],
                    role_id=role_id,
                    is_owner=False,
                    joined_at=now,
                    invited_by_invite_id=None,
                    created_at=now,
                )
            )
    except IntegrityError:
        rejected = True
    out["illegal_foreign_key_rejected"] = rejected

    # 身份复用场景：删除空间 A 唯一最大会话 ID，再在空间 B 新建。
    with engine.begin() as conn:
        old_thread_id = conn.execute(
            insert(tables["new_chat_threads"]).values(
                title="A old thread",
                archived=False,
                updated_at=now,
                search_space_id=space_ids["A"],
                created_at=now,
            )
        ).inserted_primary_key[0]
        conn.execute(
            insert(tables["new_chat_messages"]).values(
                role="USER",
                content="A old user message",
                thread_id=old_thread_id,
                created_at=now,
            )
        )
        conn.execute(
            insert(tables["new_chat_messages"]).values(
                role="ASSISTANT",
                content={"text": "A old reply"},
                thread_id=old_thread_id,
                created_at=now,
            )
        )
        conn.execute(
            text(
                "CREATE TABLE sim_saver_state ("
                "thread_key TEXT PRIMARY KEY, state_json TEXT NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO sim_saver_state (thread_key, state_json) VALUES (:k, :v)"
            ),
            {
                "k": str(old_thread_id),
                "v": json.dumps(
                    {
                        "boundary": "space-A",
                        "messages": [
                            {"role": "user", "content": "A only context"},
                            {"role": "assistant", "content": "A old reply"},
                        ],
                        "checkpoint_step": 7,
                    },
                    ensure_ascii=False,
                ),
            },
        )
        conn.execute(
            delete(tables["new_chat_threads"]).where(
                tables["new_chat_threads"].c.id == old_thread_id
            )
        )
        messages_after_delete = conn.execute(
            text("SELECT count(*) FROM new_chat_messages WHERE thread_id = :tid"),
            {"tid": old_thread_id},
        ).scalar()
        new_thread_id = conn.execute(
            insert(tables["new_chat_threads"]).values(
                title="B new thread",
                archived=False,
                updated_at=now,
                search_space_id=space_ids["B"],
                created_at=now,
            )
        ).inserted_primary_key[0]
        retained_state = conn.execute(
            text("SELECT state_json FROM sim_saver_state WHERE thread_key = :k"),
            {"k": str(new_thread_id)},
        ).scalar()
        parsed_state = json.loads(retained_state) if retained_state else None

        # 模拟旧流式任务迟到写回：按整数 chat_id 查询线程（实际 persist_chat_turn 行 477-480）。
        late_target_space = conn.execute(
            select(tables["new_chat_threads"].c.search_space_id).where(
                tables["new_chat_threads"].c.id == old_thread_id
            )
        ).scalar()
        conn.execute(
            insert(tables["new_chat_messages"]).values(
                role="USER",
                content="late writeback from old space A task",
                thread_id=old_thread_id,
                created_at=now,
            )
        )
        conn.execute(
            text("UPDATE sim_saver_state SET state_json = :v WHERE thread_key = :k"),
            {
                "k": str(old_thread_id),
                "v": json.dumps(
                    {
                        "boundary": "space-A",
                        "late_writeback": True,
                        "messages": [
                            {"role": "user", "content": "A only context"},
                            {"role": "assistant", "content": "A old reply"},
                            {"role": "user", "content": "late writeback"},
                        ],
                    },
                    ensure_ascii=False,
                ),
            },
        )
        late_state = json.loads(
            conn.execute(
                text("SELECT state_json FROM sim_saver_state WHERE thread_key = :k"),
                {"k": str(old_thread_id)},
            ).scalar()
        )
        messages_in_b = conn.execute(
            text("SELECT count(*) FROM new_chat_messages WHERE thread_id = :tid"),
            {"tid": new_thread_id},
        ).scalar()
        messages_in_a = conn.execute(
            text(
                "SELECT count(*) FROM new_chat_messages WHERE thread_id IN "
                "(SELECT id FROM new_chat_threads WHERE search_space_id = :sid)"
            ),
            {"sid": space_ids["A"]},
        ).scalar()

    space_label = {"A": "A", "B": "B", "C": "C"}
    out["identity_reuse_sample"] = {
        "deleted_thread": {"id": old_thread_id, "space": space_label["A"]},
        "new_thread": {"id": new_thread_id, "space": space_label["B"]},
        "max_thread_id_reused": old_thread_id == new_thread_id,
        "messages_of_deleted_thread_after_cascade": messages_after_delete,
        "saver_key": str(new_thread_id),
        "old_checkpoint_boundary": parsed_state.get("boundary")
        if parsed_state
        else None,
        "old_checkpoint_readable_by_new_thread": parsed_state is not None,
        "late_task_lookup_thread_space": (
            "B"
            if late_target_space == space_ids["B"]
            else ("A" if late_target_space == space_ids["A"] else "other")
        ),
        "late_message_landed_in_space": "B" if messages_in_b > 0 else "none",
        "space_b_message_count_after_late_write": messages_in_b,
        "space_a_message_count_after_delete": messages_in_a,
        "late_writeback_checkpoint_boundary": late_state.get("boundary"),
        "note": (
            "T2 仅用 SQLite 模拟表复现整数 ID 复用与迟到写回；"
            "M2 必须用真实 AsyncSqliteSaver 验证新会话读不到旧状态且不接收旧消息。"
        ),
    }
    return out


def _fts_probe(db_path: Path) -> dict[str, Any]:
    if hasattr(sqlite3, "Connection"):
        con = sqlite3.connect(str(db_path))
    con.execute(
        "CREATE VIRTUAL TABLE fts_probe USING fts5(content, tokenize='trigram')"
    )
    con.execute("INSERT INTO fts_probe(content) VALUES (?)", ("古琴谱",))
    con.commit()
    result: dict[str, Any] = {
        "sqlite_version": sqlite3.sqlite_version,
        "fts5_compiled": bool(
            con.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]
        ),
        "probe_document": "古琴谱",
        "queries": {},
    }
    for query in ("琴", "古琴", "古琴谱"):
        match_rows = con.execute(
            "SELECT rowid, bm25(fts_probe) FROM fts_probe "
            "WHERE fts_probe MATCH ? ORDER BY bm25(fts_probe)",
            (query,),
        ).fetchall()
        literal_count = con.execute(
            "SELECT count(*) FROM fts_probe WHERE instr(content, ?) > 0", (query,)
        ).fetchone()[0]
        result["queries"][query] = {
            "match_count": len(match_rows),
            "match_bm25": [row[1] for row in match_rows],
            "literal_count": literal_count,
        }
    con.close()
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-root", required=True)
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--db-path", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--auth-type", default="JWT")
    parser.add_argument("--dim", type=int, default=768)
    opts = parser.parse_args()

    backend_root = Path(opts.backend_root).resolve()
    allowed_root = Path(opts.allowed_root).resolve()
    db_path = Path(opts.db_path).resolve()
    events: list[dict[str, Any]] = []
    install_guard(allowed_root, events)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(backend_root))
    sys.modules["app.config"] = _fake_config(opts.auth_type, opts.dim, db_path)

    from sqlalchemy import text

    import app.db as db_module

    compile_result = _compile_audit(db_module)
    adapted, replaced = _adapt_metadata(db_module)

    engine = _configure_engine(db_path)
    try:
        with engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
        adapted.create_all(engine)
        with engine.connect() as conn:
            table_names = (
                conn.execute(
                    text(
                        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                    )
                )
                .scalars()
                .all()
            )

        # 两条并发连接 + dispose 重开，逐条核对 PRAGMA。
        conn1 = engine.connect()
        conn2 = engine.connect()
        try:
            pragmas_conn1 = _pragma_snapshot(conn1)
            pragmas_conn2 = _pragma_snapshot(conn2)
        finally:
            conn1.close()
            conn2.close()
        engine.dispose()
        with engine.connect() as reopened:
            pragmas_reopened = _pragma_snapshot(reopened)

        schema_result = _exercise_schema(db_module, adapted, engine, db_path)
        fts_result = _fts_probe(db_path)
    finally:
        engine.dispose()

    result = {
        "auth_type": opts.auth_type,
        "dimension": opts.dim,
        "sqlite_version": sqlite3.sqlite_version,
        "compile_audit": compile_result,
        "adapted": {
            "table_count_created": len(table_names),
            "table_names": table_names,
            "replacement_count": len(replaced),
            "replaced_samples": replaced[:10],
            "create_all_succeeded": True,
        },
        "pragmas": {
            "conn1": pragmas_conn1,
            "conn2": pragmas_conn2,
            "reopened_after_dispose": pragmas_reopened,
        },
        "schema": schema_result,
        "fts": fts_result,
        "guard_events": [e for e in events if e.get("kind") == "guard_blocked"],
    }
    Path(opts.result).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
