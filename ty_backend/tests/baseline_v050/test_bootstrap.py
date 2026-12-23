"""T1 入口与双实例配置基线。"""

from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.baseline_v050._isolation import (
    BASE_DIR,
    build_isolated_env,
    copy_entry_tree,
    run_script,
)

LEGACY_ENV = """# synthetic legacy .env, sentinel values only
APP_PROFILE=
EMBEDDING_MODEL=synthetic://file-embedding
DATABASE_URL=postgresql+asyncpg://fileuser:filepass@file.invalid:5432/file_db
CELERY_BROKER_URL=redis://file-broker.invalid:6379/7
CELERY_RESULT_BACKEND=redis://file-broker.invalid:6379/8
AUTH_TYPE=JWT
SECRET_KEY=file-secret-sentinel
DEV_AUTO_USER=TRUE
DEV_AUTO_USER_EMAIL=file-dev@example.invalid
DEV_AUTO_USER_PASSWORD=file-password-sentinel
"""


def _make_instances(tmp_path: Path) -> dict[str, Any]:
    sandbox = tmp_path / "sandbox"
    copied = copy_entry_tree(sandbox, include_alembic=True)

    file_token = sandbox / ".dev-token"
    file_frontend = sandbox.parent / "ty_web" / ".env.local"
    file_export = sandbox / "books_exports"
    legacy = LEGACY_ENV + (
        f"DEV_AUTO_USER_TOKEN_PATH={file_token}\n"
        f"DEV_FRONTEND_ENV_PATH={file_frontend}\n"
        f"WRITING_EXPORT_DIR={file_export}\n"
    )
    (sandbox / ".env").write_text(legacy, encoding="utf-8")

    local_template = """APP_PROFILE=local
EMBEDDING_MODEL=synthetic://local-template-embedding
DATABASE_URL=sqlite+aiosqlite:///./template_local.db
CELERY_BROKER_URL=redis://local-template.invalid:6379/1
CELERY_RESULT_BACKEND=redis://local-template.invalid:6379/2
DEV_AUTO_USER_TOKEN_PATH={token}
DEV_FRONTEND_ENV_PATH={frontend}
WRITING_EXPORT_DIR={export}
""".format(
        token=sandbox / "template-local" / ".dev-token",
        frontend=sandbox / "template-local" / "ty_web" / ".env.local",
        export=sandbox / "template-local" / "books_exports",
    )
    server_template = """APP_PROFILE=server
EMBEDDING_MODEL=synthetic://server-template-embedding
DATABASE_URL=postgresql+asyncpg://templateuser:templatepass@server-template.invalid:5432/template_db
CELERY_BROKER_URL=redis://server-template.invalid:6379/3
CELERY_RESULT_BACKEND=redis://server-template.invalid:6379/4
DEV_AUTO_USER_TOKEN_PATH={token}
DEV_FRONTEND_ENV_PATH={frontend}
WRITING_EXPORT_DIR={export}
""".format(
        token=sandbox / "template-server" / ".dev-token",
        frontend=sandbox / "template-server" / "ty_web" / ".env.local",
        export=sandbox / "template-server" / "books_exports",
    )
    (sandbox / ".env.local.example").write_text(local_template, encoding="utf-8")
    (sandbox / ".env.server.example").write_text(server_template, encoding="utf-8")

    nested = tmp_path / "nested_cwd"
    nested.mkdir()
    nested_env = """# synthetic .env in another cwd; must not be picked up by these entries
APP_PROFILE=server
EMBEDDING_MODEL=synthetic://nested-embedding
DATABASE_URL=postgresql+asyncpg://nesteduser:nestedpass@nested.invalid:5432/nested_db
CELERY_BROKER_URL=redis://nested-broker.invalid:6379/5
CELERY_RESULT_BACKEND=redis://nested-broker.invalid:6379/6
"""
    (nested / ".env").write_text(nested_env, encoding="utf-8")

    process = {
        "APP_PROFILE": "local",
        "EMBEDDING_MODEL": "synthetic://process-embedding",
        "DATABASE_URL": "postgresql+asyncpg://processuser:processpass@process.invalid:5432/process_db",
        "CELERY_BROKER_URL": "redis://process-broker.invalid:6379/9",
        "CELERY_RESULT_BACKEND": "redis://process-broker.invalid:6379/10",
        "DEV_AUTO_USER_TOKEN_PATH": str(sandbox / "process" / ".dev-token"),
        "DEV_FRONTEND_ENV_PATH": str(sandbox / "process" / "ty_web" / ".env.local"),
        "WRITING_EXPORT_DIR": str(sandbox / "process" / "books_exports"),
    }

    manifest_values: dict[str, str] = {
        # source values -> sanitized labels
        "synthetic://file-embedding": "file_embedding",
        "synthetic://local-template-embedding": "local_template_embedding",
        "synthetic://server-template-embedding": "server_template_embedding",
        "synthetic://nested-embedding": "nested_cwd_embedding",
        "synthetic://process-embedding": "process_embedding",
        "postgresql+asyncpg://fileuser:filepass@file.invalid:5432/file_db": "file_db_url",
        "sqlite+aiosqlite:///./template_local.db": "local_template_db_url",
        "postgresql+asyncpg://templateuser:templatepass@server-template.invalid:5432/template_db": "server_template_db_url",
        "postgresql+asyncpg://nesteduser:nestedpass@nested.invalid:5432/nested_db": "nested_db_url",
        "postgresql+asyncpg://processuser:processpass@process.invalid:5432/process_db": "process_db_url",
        "redis://file-broker.invalid:6379/7": "file_broker",
        "redis://file-broker.invalid:6379/8": "file_result",
        "redis://local-template.invalid:6379/1": "local_template_broker",
        "redis://local-template.invalid:6379/2": "local_template_result",
        "redis://server-template.invalid:6379/3": "server_template_broker",
        "redis://server-template.invalid:6379/4": "server_template_result",
        "redis://nested-broker.invalid:6379/5": "nested_broker",
        "redis://nested-broker.invalid:6379/6": "nested_result",
        "redis://process-broker.invalid:6379/9": "process_broker",
        "redis://process-broker.invalid:6379/10": "process_result",
        "local": "profile_local",
        "server": "profile_server",
        str(file_token): "file_token_path",
        str(file_frontend): "file_frontend_path",
        str(file_export): "file_export_dir",
        str(sandbox / "template-local" / ".dev-token"): "local_template_token_path",
        str(
            sandbox / "template-local" / "ty_web" / ".env.local"
        ): "local_template_frontend_path",
        str(sandbox / "template-local" / "books_exports"): "local_template_export_dir",
        str(sandbox / "template-server" / ".dev-token"): "server_template_token_path",
        str(
            sandbox / "template-server" / "ty_web" / ".env.local"
        ): "server_template_frontend_path",
        str(
            sandbox / "template-server" / "books_exports"
        ): "server_template_export_dir",
        process["DEV_AUTO_USER_TOKEN_PATH"]: "process_token_path",
        process["DEV_FRONTEND_ENV_PATH"]: "process_frontend_path",
        process["WRITING_EXPORT_DIR"]: "process_export_dir",
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(manifest_values, ensure_ascii=False), encoding="utf-8"
    )
    return {
        "sandbox": sandbox,
        "nested": nested,
        "copied": copied,
        "process": process,
        "manifest": manifest,
        "file_token": file_token,
        "file_frontend": file_frontend,
        "file_export": file_export,
    }


def _base_env(info: dict[str, Any], sandbox_for_env: Path) -> dict[str, str]:
    fake_path = os.pathsep.join(
        [
            str(info["sandbox"] / "bin"),
            str(Path(os.environ.get("SYSTEMROOT", "C:\\Windows")) / "System32"),
        ]
    )
    return build_isolated_env(sandbox_for_env, extra={"PATH": fake_path})


def _run_entry(
    info: dict[str, Any],
    tmp_path: Path,
    *,
    entry: str,
    mode: str,
) -> dict[str, Any]:
    sandbox = info["sandbox"]
    env = _base_env(info, tmp_path / "envroot")
    cwd = sandbox
    if mode == "process_override":
        env.update(info["process"])
    elif mode == "nested_cwd":
        cwd = info["nested"]
    result_path = tmp_path / f"result_{entry}_{mode}.json"
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_bootstrap.py",
        args=[
            "--entry",
            entry,
            "--sandbox-root",
            str(sandbox),
            "--allowed-root",
            str(tmp_path),
            "--manifest",
            str(info["manifest"]),
            "--result",
            str(result_path),
        ],
        env=env,
        cwd=cwd,
        timeout=120,
    )
    assert result.returncode == 0, (entry, mode, result.stderr)
    return json.loads(result_path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", ["api", "worker", "beat", "alembic"])
@pytest.mark.parametrize("mode", ["file_only", "process_override", "nested_cwd"])
def test_entry_import_order_and_config_source(
    tmp_path: Path, entry: str, mode: str
) -> None:
    info = _make_instances(tmp_path)
    data = _run_entry(info, tmp_path, entry=entry, mode=mode)
    snap = data["snapshot"]

    assert data["error_type"] is None, data
    assert data["first_config_read"] is not None
    assert data["first_config_read"]["path"] == ".env"
    assert data["first_config_read"]["source"] == "dotenv"
    # 所有实际 dotenv 读取均落在临时副本根目录，未读取模板或真实仓库目录。
    assert data["all_config_reads"]
    assert all(item["path"] == ".env" for item in data["all_config_reads"])

    if mode == "process_override":
        expected_db = "process_db_url"
        expected_broker = "process_broker"
        expected_result = "process_result"
        expected_model = "process_embedding"
    else:
        expected_db = "file_db_url"
        expected_broker = "file_broker"
        expected_result = "file_result"
        expected_model = "file_embedding"

    if entry == "api":
        assert data["outcome"] == "ok"
        assert [e["kind"] for e in data["events"]].count("config_read") >= 2
        assert data["first_external_side_effect"]["name"] == "model_init"
        assert data["first_external_side_effect"]["kind"] == "external_side_effect"
        # 模型初始化发生在 main.py 第二次 dotenv 与 server.run 之前。
        names = [e.get("name") or e.get("kind") for e in data["events"]]
        assert names.index("model_init") < names.index("server_run")
        assert snap["config_value_labels"]["DATABASE_URL"] == expected_db
        assert snap["config_value_labels"]["EMBEDDING_MODEL"] == expected_model
        assert snap["env_value_labels"]["CELERY_BROKER_URL"] == expected_broker
        assert snap["env_value_labels"]["CELERY_RESULT_BACKEND"] == expected_result
        assert snap["config_value_labels"]["DEV_AUTO_USER_TOKEN_PATH"] == (
            "process_token_path" if mode == "process_override" else "file_token_path"
        )
        assert snap["config_value_labels"]["DEV_FRONTEND_ENV_PATH"] == (
            "process_frontend_path"
            if mode == "process_override"
            else "file_frontend_path"
        )
        assert snap["config_value_labels"]["WRITING_EXPORT_DIR"] == (
            "process_export_dir" if mode == "process_override" else "file_export_dir"
        )
        # 当前 Config 不读取 APP_PROFILE；即使进程设置了也不会成为配置字段。
        assert snap["config_value_labels"]["APP_PROFILE"] == "<missing>"
        assert data["first_boundary_attempt"]["name"] == "server_run"
    elif entry == "worker":
        assert data["outcome"] == "ok", data
        assert data["first_external_side_effect"] is None
        boundary_names = [
            e["name"] for e in data["events"] if e.get("kind") == "boundary_intercepted"
        ]
        assert "task_module_import" in boundary_names
        assert "worker_start" in boundary_names
        assert data["first_boundary_attempt"]["name"] in {
            "task_module_import",
            "worker_start",
        }
        conf = snap["celery_conf"]
        assert conf["broker_url"] == expected_broker
        assert conf["result_backend"] == expected_result
        assert conf["task_default_queue"] == "celery"
        assert conf["task_routes"] in (None, {})
        assert conf["beat_schedule"] == {}
        assert snap["module_attrs"]["CELERY_BROKER_URL"] == expected_broker
    elif entry == "beat":
        assert data["outcome"].startswith("ok:"), data
        assert data["first_external_side_effect"] is None
        assert data["first_boundary_attempt"]["name"] == "beat_start"
        conf = snap["celery_conf"]
        assert conf["broker_url"] == expected_broker
        assert conf["result_backend"] == expected_result
        assert conf["beat_schedule"] == {}
        assert conf["task_default_queue"] == "celery"
    else:  # alembic
        assert data["first_external_side_effect"]["name"] == "model_init"
        event_names = [
            e.get("name")
            for e in data["events"]
            if e.get("kind") == "boundary_intercepted"
        ]
        guard_events = [e for e in data["events"] if e.get("kind") == "guard_blocked"]
        assert "database_connect" in event_names or any(
            e.get("category") == "network" for e in guard_events
        ), (
            "expected asyncpg.connect interception before network",
            data,
        )
        assert snap["config_value_labels"]["DATABASE_URL"] == expected_db
        assert snap["config_value_labels"]["EMBEDDING_MODEL"] == expected_model

    # 无论哪种模式，模板哨兵均未进入当前入口读到的配置。
    all_labels = set(snap["config_value_labels"].values()) | set(
        snap["env_value_labels"].values()
    )
    assert not any("template" in label for label in all_labels)
    assert not any("nested" in label for label in all_labels)


def _run_config_case(
    tmp_path: Path,
    name: str,
    *,
    env_file: str | None,
    process_env: dict[str, str],
    manifest_extra: dict[str, str],
) -> dict[str, Any]:
    case_dir = tmp_path / name
    sandbox = case_dir / "sandbox"
    copy_entry_tree(sandbox)
    if env_file is not None:
        (sandbox / ".env").write_text(env_file, encoding="utf-8")
    manifest_map = {
        "postgresql+asyncpg://legacyuser:legacy@legacy.invalid:5432/legacy": "legacy_pg_url",
        "postgresql+asyncpg://localuser:local@conflict.invalid:5432/pg_db": "local_conflict_pg_url",
        "postgresql+asyncpg://suser:spass@server.invalid:5432/server_db": "server_pg_url",
        "sqlite+aiosqlite:///./data/ty-notebook.db": "local_default_sqlite_url",
        "sqlite+aiosqlite:///./server-sqlite.db": "server_sqlite_url",
        "": "explicit_empty_string",
        "local": "profile_local",
        "server": "profile_server",
        "unknown": "profile_unknown",
        "synthetic://case-embedding": "case_embedding",
        **manifest_extra,
    }
    manifest = case_dir / "manifest.json"
    manifest.write_text(json.dumps(manifest_map, ensure_ascii=False), encoding="utf-8")
    fake_path = os.pathsep.join(
        [
            str(sandbox / "bin"),
            str(Path(os.environ.get("SYSTEMROOT", "C:\\Windows")) / "System32"),
        ]
    )
    env = build_isolated_env(case_dir / "envroot", extra={"PATH": fake_path})
    env.update(process_env)
    result_path = case_dir / "result.json"
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_config_rules.py",
        args=[
            "--sandbox-root",
            str(sandbox),
            "--allowed-root",
            str(tmp_path),
            "--manifest",
            str(manifest),
            "--result",
            str(result_path),
        ],
        env=env,
        cwd=case_dir,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result_path.read_text(encoding="utf-8"))


def test_profile_rules_table_records_current_deviations(tmp_path: Path) -> None:
    """设计 §3.1 规则与当前基线差异表；不断言期望行为已实现，只记录 M0 事实。"""

    embedding = "EMBEDDING_MODEL=synthetic://case-embedding\n"
    cases: list[dict[str, Any]] = [
        {
            "name": "legacy_pg_only",
            "env_file": embedding
            + "DATABASE_URL=postgresql+asyncpg://legacyuser:legacy@legacy.invalid:5432/legacy\n",
            "process_env": {},
            "design_expected": "未设置 APP_PROFILE + 旧 PG URL -> 兼容为 Server（旧用户原地升级）",
            "current_db_label": "legacy_pg_url",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "server_missing_database_url",
            "env_file": "APP_PROFILE=server\n" + embedding,
            "process_env": {},
            "design_expected": "Server 缺连接 -> 启动失败，禁止回落 SQLite",
            "current_db_label": "None",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "local_with_pg_url_conflict",
            "env_file": "APP_PROFILE=local\n"
            + embedding
            + "DATABASE_URL=postgresql+asyncpg://localuser:local@conflict.invalid:5432/pg_db\n",
            "process_env": {},
            "design_expected": "Local + PG URL 冲突 -> 拒绝启动",
            "current_db_label": "local_conflict_pg_url",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "server_explicit_empty_database_url",
            "env_file": "APP_PROFILE=server\n" + embedding + "DATABASE_URL=\n",
            "process_env": {},
            "design_expected": "显式空值 -> 拒绝启动并报告字段",
            "current_db_label": "explicit_empty_string",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "completely_unset",
            "env_file": None,
            "process_env": {"EMBEDDING_MODEL": "synthetic://case-embedding"},
            "design_expected": "APP_PROFILE 与 DATABASE_URL 均未设置 -> 通用新安装进入 Local 默认文件",
            "current_db_label": "None",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "local_default_sqlite",
            "env_file": "APP_PROFILE=local\n"
            + embedding
            + "DATABASE_URL=sqlite+aiosqlite:///./data/ty-notebook.db\n",
            "process_env": {},
            "design_expected": "Local + SQLite 文件 URL -> Local 接受",
            "current_db_label": "local_default_sqlite_url",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "process_server_override_file_local",
            "env_file": "APP_PROFILE=local\n"
            + embedding
            + "DATABASE_URL=sqlite+aiosqlite:///./data/ty-notebook.db\n",
            "process_env": {
                "APP_PROFILE": "server",
                "DATABASE_URL": "postgresql+asyncpg://suser:spass@server.invalid:5432/server_db",
            },
            "design_expected": "显式 launch 选定文件后进程变量覆盖同名值；当前无解析器，仅进程 env 覆盖生效",
            "current_db_label": "server_pg_url",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "unknown_profile",
            "env_file": "APP_PROFILE=unknown\n" + embedding,
            "process_env": {},
            "design_expected": "未知模式 -> 拒绝启动",
            "current_db_label": "None",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
        {
            "name": "server_sqlite_conflict",
            "env_file": "APP_PROFILE=server\n"
            + embedding
            + "DATABASE_URL=sqlite+aiosqlite:///./server-sqlite.db\n",
            "process_env": {},
            "design_expected": "Server + SQLite URL 驱动冲突 -> 拒绝启动",
            "current_db_label": "server_sqlite_url",
            "current_profile_attr": False,
            "fix_owner": "M1",
        },
    ]

    records = []
    for case in cases:
        data = _run_config_case(
            tmp_path,
            case["name"],
            env_file=case["env_file"],
            process_env=case["process_env"],
            manifest_extra={},
        )
        assert data["outcome"] == "loaded", (case["name"], data)
        snap = data["snapshot"]
        observed_db = snap["config_value_labels"]["DATABASE_URL"]
        assert observed_db == case["current_db_label"], (
            case["name"],
            observed_db,
            snap,
        )
        assert data["has_app_profile_attr"] is case["current_profile_attr"]
        # APP_PROFILE 仅作为普通环境变量存在，不参与当前 Config 字段与模式选择。
        if (
            "APP_PROFILE" in (case["env_file"] or "")
            or "APP_PROFILE" in case["process_env"]
        ):
            assert snap["config_value_labels"]["APP_PROFILE"] == "<missing>"
        records.append(
            {
                "name": case["name"],
                "design_expected": case["design_expected"],
                "current_db_label": observed_db,
                "has_app_profile_attr": data["has_app_profile_attr"],
                "fix_owner": case["fix_owner"],
            }
        )

    assert len(records) == len(cases)
    # 关键 P0 差异：Local+PG 冲突与未知/空值当前均未被拒绝，模式字段从未存在。
    by_name = {r["name"]: r for r in records}
    assert (
        by_name["local_with_pg_url_conflict"]["current_db_label"]
        == "local_conflict_pg_url"
    )
    assert (
        by_name["server_explicit_empty_database_url"]["current_db_label"]
        == "explicit_empty_string"
    )
    assert by_name["completely_unset"]["current_db_label"] == "None"


def _celery_task_contracts() -> dict[str, list[str]]:
    contracts: dict[str, list[str]] = {}
    tasks_dir = BACKEND_ROOT_FOR_TESTS / "app" / "tasks" / "celery_tasks"
    for path in sorted(tasks_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            task_name = None
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call):
                    func = dec.func
                    if isinstance(func, ast.Attribute) and func.attr == "task":
                        for kw in dec.keywords:
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                                task_name = str(kw.value.value)
            if task_name is None:
                continue
            names = [
                a.arg for a in node.args.args + node.args.kwonlyargs if a.arg != "self"
            ]
            contracts[task_name] = names
    return contracts


BACKEND_ROOT_FOR_TESTS = BASE_DIR.parent.parent


def test_dual_instance_inventory_and_task_contracts(tmp_path: Path) -> None:
    repo = BACKEND_ROOT_FOR_TESTS.parent
    next_config = (repo / "ty_web" / "next.config.ts").read_text(encoding="utf-8")
    chat_route = (repo / "ty_web" / "app" / "api" / "chat" / "route.ts").read_text(
        encoding="utf-8"
    )
    config_src = (BACKEND_ROOT_FOR_TESTS / "app" / "config" / "__init__.py").read_text(
        encoding="utf-8"
    )
    celery_src = (BACKEND_ROOT_FOR_TESTS / "app" / "celery_app.py").read_text(
        encoding="utf-8"
    )
    dev_user_src = (
        BACKEND_ROOT_FOR_TESTS / "app" / "services" / "dev_user_service.py"
    ).read_text(encoding="utf-8")
    podcast_tool_src = (
        BACKEND_ROOT_FOR_TESTS / "app" / "agents" / "new_chat" / "tools" / "podcast.py"
    ).read_text(encoding="utf-8")
    podcast_task_src = (
        BACKEND_ROOT_FOR_TESTS / "app" / "tasks" / "celery_tasks" / "podcast_tasks.py"
    ).read_text(encoding="utf-8")
    podcaster_nodes_src = (
        BACKEND_ROOT_FOR_TESTS / "app" / "agents" / "podcaster" / "nodes.py"
    ).read_text(encoding="utf-8")

    # REST rewrite 固定 8000：用同一 Web 构建启动 A/B 两个实例时目标冲突。
    assert 'destination: "http://127.0.0.1:8000/api/v1/:path*"' in next_config
    assert "destination: `http://127.0.0.1:8000" not in next_config
    assert "process.env.BACKEND_URL || 'http://localhost:8000'" in chat_route
    assert "NEXT_PUBLIC_AUTH_TOKEN" in chat_route

    # 令牌、媒体目录、导出目录默认共享；部分可被 env 覆盖但与实例 ID 无绑定。
    assert 'str(BASE_DIR / ".dev-token")' in config_src
    assert 'str(BASE_DIR.parent / "ty_web" / ".env.local")' in config_src
    assert 'str(BASE_DIR / "books_exports")' in config_src
    assert 'Path("temp_audio")' in podcaster_nodes_src
    assert 'output_path = f"podcasts/{session_id}_podcast.mp3"' in podcaster_nodes_src
    assert 'os.makedirs("podcasts", exist_ok=True)' in podcaster_nodes_src
    assert 'token_path.write_text(token + "\\n", encoding="utf-8")' in dev_user_src
    assert 'logger.info("Dev token: %s", token)' in dev_user_src
    assert '_update_env_file(env_path, "NEXT_PUBLIC_AUTH_TOKEN", token)' in dev_user_src

    # broker/结果后端默认都指向 redis://localhost:6379/0；conf 中没有队列路由隔离。
    assert 'os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")' in celery_src
    assert (
        'os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")' in celery_src
    )
    assert "task_routes" not in celery_src
    assert "task_default_queue" not in celery_src
    assert "task_queues" not in celery_src
    assert "beat_schedule = {}" in celery_src
    assert "beat_schedule_filename" not in celery_src
    # 播客活动键只按 space id，不区分实例；两处来源同样硬编码。
    assert 'return f"podcast:active:{search_space_id}"' in podcast_tool_src
    assert 'key = f"podcast:active:{search_space_id}"' in podcast_task_src
    assert "podcast:active:{same_space_id}" not in podcast_tool_src
    assert (
        podcast_tool_src.count(
            'os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")'
        )
        == 1
    )

    contracts = _celery_task_contracts()
    assert contracts == {
        "populate_blocknote_for_documents": ["document_ids", "batch_size"],
        "reindex_document": ["document_id", "user_id"],
        "process_file_upload": ["file_path", "filename", "search_space_id", "user_id"],
        "generate_content_podcast": [
            "source_content",
            "search_space_id",
            "podcast_title",
            "user_prompt",
        ],
        "parse_reader_item_task": ["reader_item_id", "file_path", "format_hint"],
        "translate_reader_item_task": [
            "job_id",
            "skip_references",
            "skip_user_edited",
        ],
        "writing.run_book_job": ["job_id"],
    }

    # 静态派发契约样本（全部脱敏；只读源码，不连接队列）。
    samples = {
        "process_file_upload": {
            "args": ["<tmp_upload_path>", "<filename>", 7, "<user_uuid>"],
            "queue": "celery(default)",
        },
        "reindex_document": {"args": [11, "<user_uuid>"], "queue": "celery(default)"},
        "generate_content_podcast": {
            "kwargs": {
                "source_content": "<content>",
                "search_space_id": 7,
                "podcast_title": "Taiyi Podcast",
                "user_prompt": None,
            },
            "queue": "celery(default)",
        },
        "populate_blocknote_for_documents": {
            "kwargs": {"document_ids": None, "batch_size": 50},
            "queue": "celery(default)",
        },
        "parse_reader_item_task": {
            "args": [3, "<owned_temp_path>", "epub"],
            "queue": "celery(default)",
        },
        "translate_reader_item_task": {
            "args": [5],
            "kwargs": {"skip_references": True, "skip_user_edited": True},
            "queue": "celery(default)",
        },
        "writing.run_book_job": {"args": [9], "queue": "celery(default)"},
    }
    assert set(samples) == set(contracts)
    dispatch_src = {
        p.relative_to(BACKEND_ROOT_FOR_TESTS).as_posix(): p.read_text(encoding="utf-8")
        for p in (BACKEND_ROOT_FOR_TESTS / "app").rglob("*.py")
    }
    assert any(".delay(" in text for text in dispatch_src.values())
    assert not any("apply_async(" in text for text in dispatch_src.values())
    # 没有按实例设置 queue/routing 的派发参数。
    for relative, text in dispatch_src.items():
        if ".delay(" not in text:
            continue
        assert "queue=" not in text, relative
