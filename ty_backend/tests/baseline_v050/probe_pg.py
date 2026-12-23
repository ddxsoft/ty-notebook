"""T3 独立 PG 作业探针：身份校验、历史迁移、ORM 与启动补建对比。"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import re
import sys
import traceback
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

PROBE_CONNECTION_ATTEMPTS = 0


def validate_identity(actual: dict[str, Any], expected: dict[str, str]) -> str | None:
    if actual.get("current_user") != expected["role"]:
        return "role_mismatch"
    if actual.get("current_database") != expected["database"]:
        return "database_mismatch"
    if actual.get("instance_id") != expected["instance_id"]:
        return "instance_mismatch"
    if actual.get("role_marker") != expected["role"]:
        return "role_marker_mismatch"
    return None


def _identity_selftest() -> dict[str, Any]:
    expected = {
        "role": "v050_role_demo",
        "database": "v050_mig_demo",
        "instance_id": "v050-instance-demo",
    }
    base_actual = {
        "current_user": expected["role"],
        "current_database": expected["database"],
        "instance_id": expected["instance_id"],
        "role_marker": expected["role"],
    }
    wrong_role = {**base_actual, "current_user": "other_role"}
    wrong_db = {**base_actual, "current_database": "other_db"}
    wrong_instance = {**base_actual, "instance_id": "other-instance"}
    return {
        "accepted_exact_match": validate_identity(base_actual, expected) is None,
        "rejected_role": validate_identity(wrong_role, expected) == "role_mismatch",
        "rejected_database": validate_identity(wrong_db, expected)
        == "database_mismatch",
        "rejected_instance": validate_identity(wrong_instance, expected)
        == "instance_mismatch",
        "connection_attempts": 0,
    }


def _dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://")


def _url_database(sqlalchemy_url: str) -> str:
    return urlsplit(sqlalchemy_url).path.lstrip("/")


def _redact(text: str) -> str:
    return re.sub(r"postgresql(?:\+asyncpg)?://[^\s'\"]+", "<redacted-dsn>", text)


def _fake_config(auth_type: str, dim: int, database_url: str) -> types.ModuleType:
    module = types.ModuleType("app.config")
    module.config = SimpleNamespace(
        AUTH_TYPE=auth_type,
        DATABASE_URL=database_url,
        embedding_model_instance=SimpleNamespace(dimension=dim),
        PAGES_LIMIT=999999999,
    )
    return module


def _load_db_module(
    name: str, backend_root: Path, *, auth_type: str, dim: int, database_url: str
) -> Any:
    sys.modules["app.config"] = _fake_config(auth_type, dim, database_url)
    module_name = f"_v050_probe_db_{name}"
    spec = importlib.util.spec_from_file_location(
        module_name, backend_root / "app" / "db.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _metadata_info(module: Any) -> dict[str, Any]:
    tables = sorted(module.Base.metadata.tables)
    dims: dict[str, Any] = {}
    for table_name in ("documents", "chunks"):
        table = module.Base.metadata.tables.get(table_name)
        if table is None:
            continue
        for column in table.columns:
            if column.name == "embedding":
                dims[f"{table_name}.embedding"] = getattr(
                    column.type, "dim", str(column.type)
                )
    oauth_table = "oauth_account" if "oauth_account" in tables else None
    oauth_columns: list[str] = []
    if oauth_table:
        oauth_columns = [
            column.name for column in module.Base.metadata.tables[oauth_table].columns
        ]
    return {
        "table_count": len(tables),
        "tables": tables,
        "embedding_dims": dims,
        "oauth_table": oauth_table,
        "oauth_columns": oauth_columns,
    }


async def _fetch_identity(dsn: str, expected: dict[str, str]) -> dict[str, Any]:
    global PROBE_CONNECTION_ATTEMPTS
    import asyncpg

    PROBE_CONNECTION_ATTEMPTS += 1
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "SELECT current_user AS current_user, "
            "current_database() AS current_database, "
            "current_setting('v050.instance_id', true) AS instance_id, "
            "current_setting('v050.role_marker', true) AS role_marker, "
            "inet_server_port() AS port, "
            "current_setting('server_version') AS server_version, "
            "(SELECT extversion FROM pg_extension WHERE extname='vector') AS vector_version"
        )
        actual = dict(row)
        error = validate_identity(actual, expected)
        if error is not None:
            raise RuntimeError(f"dedicated_pg_identity_rejected:{error}")
        if actual.get("vector_version") is None:
            raise RuntimeError("dedicated_pg_missing_vector_extension")
        return {
            "identity_ok": True,
            "role_marker_matches": actual.get("role_marker") == expected["role"],
            "database_matches": actual.get("current_database") == expected["database"],
            "instance_matches": actual.get("instance_id") == expected["instance_id"],
            "role_matches": actual.get("current_user") == expected["role"],
            "port": actual.get("port"),
            "server_version": actual.get("server_version"),
            "vector_version": actual.get("vector_version"),
        }
    finally:
        await conn.close()


async def _introspect(dsn: str) -> dict[str, Any]:
    global PROBE_CONNECTION_ATTEMPTS
    import asyncpg

    PROBE_CONNECTION_ATTEMPTS += 1
    conn = await asyncpg.connect(dsn)
    try:
        tables = [
            dict(row)
            for row in await conn.fetch(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' ORDER BY table_name"
            )
        ]
        table_names = [row["table_name"] for row in tables]
        vector_dims = {
            f"{row['relname']}.{row['attname']}": row["type"]
            for row in await conn.fetch(
                "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod) AS type "
                "FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND a.attnum>0 AND NOT a.attisdropped "
                "AND c.relkind='r' AND a.attname='embedding' "
                "ORDER BY c.relname"
            )
        }
        oauth_regclass = await conn.fetchval(
            "SELECT to_regclass('public.oauth_account')"
        )
        indexes = [
            {
                "tablename": row["tablename"],
                "indexname": row["indexname"],
                "indexdef": row["indexdef"],
            }
            for row in await conn.fetch(
                "SELECT tablename, indexname, indexdef FROM pg_indexes "
                "WHERE schemaname='public' ORDER BY tablename, indexname"
            )
        ]
        foreign_keys = [
            {"table": row["tbl"], "name": row["conname"], "definition": row["def"]}
            for row in await conn.fetch(
                "SELECT conrelid::regclass::text AS tbl, conname, "
                "pg_get_constraintdef(oid) AS def FROM pg_constraint "
                "WHERE contype='f' AND connamespace='public'::regnamespace "
                "ORDER BY 1, 2"
            )
        ]
        version_row = None
        if "alembic_version" in table_names:
            version_row = await conn.fetchval("SELECT version_num FROM alembic_version")
        vector_ext = await conn.fetchrow(
            "SELECT extversion FROM pg_extension WHERE extname='vector'"
        )
        return {
            "tables": table_names,
            "table_count": len(table_names),
            "vector_dims": vector_dims,
            "oauth_table": oauth_regclass.split(".")[-1] if oauth_regclass else None,
            "indexes": indexes,
            "index_names": sorted({row["indexname"] for row in indexes}),
            "foreign_keys": foreign_keys,
            "foreign_key_defs": sorted(
                f"{row['table']}|{row['definition']}" for row in foreign_keys
            ),
            "alembic_version": version_row,
            "vector_extension_version": vector_ext["extversion"]
            if vector_ext
            else None,
        }
    finally:
        await conn.close()


def _diff(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    return {
        "tables_only_left": sorted(set(left["tables"]) - set(right["tables"])),
        "tables_only_right": sorted(set(right["tables"]) - set(left["tables"])),
        "indexes_only_left": sorted(
            set(left["index_names"]) - set(right["index_names"])
        ),
        "indexes_only_right": sorted(
            set(right["index_names"]) - set(left["index_names"])
        ),
        "fk_defs_only_left": sorted(
            set(left["foreign_key_defs"]) - set(right["foreign_key_defs"])
        ),
        "fk_defs_only_right": sorted(
            set(right["foreign_key_defs"]) - set(left["foreign_key_defs"])
        ),
        "vector_dims_left": left["vector_dims"],
        "vector_dims_right": right["vector_dims"],
        "oauth_left": left["oauth_table"],
        "oauth_right": right["oauth_table"],
    }


async def _run_async_phase(
    *,
    primary_url: str,
    orm_url: str,
    startup_url: str,
    expected_identity: dict[str, str],
    backend_root: Path,
) -> dict[str, Any]:
    global PROBE_CONNECTION_ATTEMPTS
    import asyncpg  # noqa: F401  (ensures driver available)

    identity_migration = await _fetch_identity(
        _dsn(primary_url), {**expected_identity, "database": _url_database(primary_url)}
    )
    identity_orm = await _fetch_identity(
        _dsn(orm_url), {**expected_identity, "database": _url_database(orm_url)}
    )
    identity_startup = await _fetch_identity(
        _dsn(startup_url),
        {**expected_identity, "database": _url_database(startup_url)},
    )

    migration_schema = await _introspect(_dsn(primary_url))

    # ORM metadata 四种合成配置（普通/Google 与 768/非 768 组合），只编译/读元数据。
    meta_variants: dict[str, Any] = {}
    for auth_type in ("JWT", "GOOGLE"):
        for dim in (768, 1024):
            module = _load_db_module(
                f"{auth_type}_{dim}",
                backend_root,
                auth_type=auth_type,
                dim=dim,
                database_url=orm_url,
            )
            meta_variants[f"{auth_type}_{dim}"] = _metadata_info(module)

    # 另用新库获取 ORM 建库结果（普通 JWT、768 维）。
    orm_module = _load_db_module(
        "orm_create",
        backend_root,
        auth_type="JWT",
        dim=768,
        database_url=orm_url,
    )
    async with orm_module.engine.begin() as conn:
        await conn.run_sync(orm_module.Base.metadata.create_all)
    await orm_module.engine.dispose()
    orm_schema = await _introspect(_dsn(orm_url))

    # 启动补建路径：create_db_and_tables() 含扩展、create_all 与 setup_indexes。
    startup_module = _load_db_module(
        "startup_create",
        backend_root,
        auth_type="JWT",
        dim=768,
        database_url=startup_url,
    )
    startup_outcome = "ok"
    startup_error_type = None
    try:
        await startup_module.create_db_and_tables()
    except Exception as exc:  # pragma: no cover - 环境差异
        startup_outcome = "error"
        startup_error_type = type(exc).__name__
    finally:
        await startup_module.engine.dispose()
    startup_schema = await _introspect(_dsn(startup_url))

    return {
        "identities": {
            "migration": identity_migration,
            "orm": identity_orm,
            "startup": identity_startup,
        },
        "migration_schema": migration_schema,
        "orm_schema": orm_schema,
        "startup_schema": startup_schema,
        "startup_outcome": startup_outcome,
        "startup_error_type": startup_error_type,
        "metadata_variants": meta_variants,
        "diffs": {
            "orm_vs_migration": _diff(orm_schema, migration_schema),
            "startup_vs_migration": _diff(startup_schema, migration_schema),
            "startup_vs_orm": _diff(startup_schema, orm_schema),
        },
        "connection_attempts": PROBE_CONNECTION_ATTEMPTS,
    }


def main() -> int:
    global PROBE_CONNECTION_ATTEMPTS
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--backend-root", default=str(Path(__file__).resolve().parents[2])
    )
    parser.add_argument("--result")
    parser.add_argument("--require-pg", action="store_true")
    parser.add_argument("--identity-selftest", action="store_true")
    opts = parser.parse_args()

    if opts.identity_selftest:
        print(json.dumps(_identity_selftest(), ensure_ascii=False))
        return 0

    url = os.environ.get("V050_TEST_PG_URL")
    if (
        not url
        or not os.environ.get("V050_TEST_PG_ORM_URL")
        or not os.environ.get("V050_TEST_PG_STARTUP_URL")
    ):
        result = {
            "status": "incomplete",
            "reason": "V050_TEST_PG_URL_missing",
            "connection_attempts": 0,
        }
        if opts.result:
            Path(opts.result).write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if opts.require_pg:
            print(json.dumps(result, ensure_ascii=False))
            return 2
        return 2

    expected = {
        "role": os.environ.get("V050_TEST_PG_EXPECTED_ROLE", ""),
        "database": os.environ.get("V050_TEST_PG_EXPECTED_DATABASE", ""),
        "instance_id": os.environ.get("V050_TEST_PG_INSTANCE_ID", ""),
    }
    if not all(expected.values()):
        result = {
            "status": "incomplete",
            "reason": "dedicated_identity_env_missing",
            "connection_attempts": 0,
        }
        if opts.result:
            Path(opts.result).write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 2

    backend_root = Path(opts.backend_root).resolve()
    sys.path.insert(0, str(backend_root))
    # 同步阶段运行 Alembic 历史链至 head（禁用 API 启动建表）。
    os.environ["DATABASE_URL"] = url
    sys.modules["app.config"] = _fake_config("JWT", 768, url)
    sys.modules.pop("app.db", None)
    migration_outcome = "ok"
    migration_error_type = None
    try:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(backend_root / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_root / "alembic"))
        command.upgrade(cfg, "head")
    except Exception as exc:
        migration_outcome = "error"
        migration_error_type = type(exc).__name__
        traceback.print_exc()

    orm_url = os.environ["V050_TEST_PG_ORM_URL"]
    startup_url = os.environ["V050_TEST_PG_STARTUP_URL"]
    async_result = asyncio.run(
        _run_async_phase(
            primary_url=url,
            orm_url=orm_url,
            startup_url=startup_url,
            expected_identity=expected,
            backend_root=backend_root,
        )
    )
    result = {
        "status": "completed" if migration_outcome == "ok" else "migration_failed",
        "migration_outcome": migration_outcome,
        "migration_error_type": migration_error_type,
        "connection_attempts": PROBE_CONNECTION_ATTEMPTS,
        **async_result,
    }
    if opts.result:
        Path(opts.result).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "status": result["status"],
                "migration_version": result["migration_schema"]["alembic_version"],
                "vector_dims_migration": result["migration_schema"]["vector_dims"],
                "orm_table_count": result["orm_schema"]["table_count"],
                "startup_outcome": result["startup_outcome"],
                "connection_attempts": result["connection_attempts"],
            },
            ensure_ascii=False,
        )
    )
    return 0 if migration_outcome == "ok" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print(_redact(traceback.format_exc()), file=sys.stderr)
        sys.exit(1)
