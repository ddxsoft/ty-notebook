"""M1/T2：唯一的数据库运行模式解析规则。"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import pytest

from app.infrastructure.database import settings as settings_module
from app.infrastructure.database.settings import (
    DatabaseSettings,
    DatabaseSettingsError,
    resolve_profile,
)
from tests.baseline_v050._isolation import BACKEND_ROOT, build_isolated_env, run_script

SERVER_URL = "postgresql+asyncpg://taiyi:s3cr3t-pass@db.internal:5432/taiyi"
LOCAL_DEFAULT_RELATIVE = Path("data") / "ty-notebook.db"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    directory = tmp_path / "知识库 目录"
    directory.mkdir()
    return directory


def _write_env(path: Path, values: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key}={value}" for key, value in values.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_defaults_and_missing_server(root: Path) -> None:
    resolved = resolve_profile({}, root=root)

    assert resolved.profile == "local"
    assert resolved.dialect == "sqlite"
    assert resolved.source.startswith("default")
    assert resolved.database_path == (root / LOCAL_DEFAULT_RELATIVE).resolve()
    assert (
        resolved.checkpoint_path
        == (root / "data" / "ty-notebook.checkpoints.db").resolve()
    )

    with pytest.raises(ValueError):
        resolve_profile({"APP_PROFILE": "server"}, root=root)
    with pytest.raises(ValueError):
        resolve_profile({}, root=root, required="server")

    assert not (root / "data").exists()


@pytest.mark.parametrize(
    ("env", "profile", "database"),
    [
        ({}, "local", LOCAL_DEFAULT_RELATIVE.as_posix()),
        ({"APP_PROFILE": "local"}, "local", LOCAL_DEFAULT_RELATIVE.as_posix()),
        (
            {
                "APP_PROFILE": "local",
                "DATABASE_URL": "sqlite+aiosqlite:///./data/custom.db",
            },
            "local",
            "data/custom.db",
        ),
        ({"APP_PROFILE": "server", "DATABASE_URL": SERVER_URL}, "server", "taiyi"),
        ({"DATABASE_URL": SERVER_URL}, "server", "taiyi"),
        (
            {"DATABASE_URL": "sqlite+aiosqlite:///legacy/old.db"},
            "local",
            "legacy/old.db",
        ),
    ],
)
def test_profile_rule_table_accepts_expected_combinations(
    root: Path, env: dict[str, str], profile: str, database: str
) -> None:
    resolved = resolve_profile(env, root=root)

    assert resolved.profile == profile
    assert resolved.database_path is not None or profile == "server"
    if resolved.database_path is not None:
        assert resolved.database_path.is_relative_to(root.resolve())
        assert resolved.database_path.as_posix().endswith(database)


@pytest.mark.parametrize(
    "env",
    [
        {"APP_PROFILE": "server"},
        {"APP_PROFILE": "local", "DATABASE_URL": SERVER_URL},
        {"APP_PROFILE": "server", "DATABASE_URL": "sqlite+aiosqlite:///data/x.db"},
        {"APP_PROFILE": "unknown", "DATABASE_URL": SERVER_URL},
        {"APP_PROFILE": "", "DATABASE_URL": SERVER_URL},
        {"APP_PROFILE": "   ", "DATABASE_URL": SERVER_URL},
        {"APP_PROFILE": "local", "DATABASE_URL": ""},
        {"APP_PROFILE": "local", "DATABASE_URL": "   "},
        {"DATABASE_URL": ""},
        {"APP_PROFILE": "local", "DATABASE_URL": "sqlite+aiosqlite:///:memory:"},
        {"DATABASE_URL": "sqlite+aiosqlite:///file::memory:?cache=shared"},
        {"APP_PROFILE": "server", "DATABASE_URL": "postgresql+asyncpg://u:p@db:5432/"},
        {"APP_PROFILE": "local", "DATABASE_URL": "sqlite+aiosqlite://"},
        {"APP_PROFILE": "local", "DATABASE_URL": "mysql+aiomysql://u:p@db/x"},
        {"APP_PROFILE": "server", "DATABASE_URL": "postgresql+psycopg://u:p@db/x"},
        {"APP_PROFILE": "local", "DATABASE_URL": "not a url at all"},
    ],
)
def test_profile_rule_table_rejects_unsafe_inputs(
    root: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(DatabaseSettingsError) as excinfo,
    ):
        resolve_profile(env, root=root)

    message = str(excinfo.value)
    assert "s3cr3t-pass" not in message
    assert "s3cr3t-pass" not in caplog.text
    assert not (root / "data").exists()


def test_dedicated_entry_rejects_the_other_profile(root: Path) -> None:
    with pytest.raises(DatabaseSettingsError):
        resolve_profile({"APP_PROFILE": "local"}, root=root, required="server")
    with pytest.raises(DatabaseSettingsError):
        resolve_profile(
            {"APP_PROFILE": "server", "DATABASE_URL": SERVER_URL},
            root=root,
            required="local",
        )
    with pytest.raises(DatabaseSettingsError):
        resolve_profile({}, root=root, required="tablet")

    assert (
        resolve_profile(
            {"APP_PROFILE": "server", "DATABASE_URL": SERVER_URL},
            root=root,
            required="server",
        ).profile
        == "server"
    )


def test_process_environment_overrides_the_selected_env_file(root: Path) -> None:
    _write_env(
        root / ".env",
        {"APP_PROFILE": "server", "DATABASE_URL": SERVER_URL},
    )

    from_file = resolve_profile({}, root=root)
    assert from_file.profile == "server"
    assert from_file.source.startswith("env-file")

    overridden = resolve_profile(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": "sqlite+aiosqlite:///data/from-process.db",
        },
        root=root,
    )
    assert overridden.profile == "local"
    assert overridden.database_path == (root / "data" / "from-process.db").resolve()
    assert overridden.source.startswith("process-env")


def test_only_the_selected_env_file_is_read(root: Path) -> None:
    _write_env(
        root / ".env.server.example",
        {"APP_PROFILE": "server", "DATABASE_URL": SERVER_URL},
    )
    _write_env(
        root / ".env.local.example",
        {"APP_PROFILE": "local", "DATABASE_URL": "sqlite+aiosqlite:///data/example.db"},
    )
    _write_env(
        root / "alternate.env",
        {"APP_PROFILE": "local", "DATABASE_URL": "sqlite+aiosqlite:///data/alt.db"},
    )

    # 默认只读根目录 .env；模板不会合并。
    assert resolve_profile({}, root=root).profile == "local"
    assert resolve_profile({}, root=root).source.startswith("default")

    alternate = resolve_profile({}, root=root, env_file=root / "alternate.env")
    assert alternate.database_path == (root / "data" / "alt.db").resolve()

    with pytest.raises(DatabaseSettingsError):
        resolve_profile({}, root=root, env_file=root / "missing.env")


def test_env_file_missing_assignment_and_blank_values_are_distinguished(
    root: Path,
) -> None:
    _write_env(root / "empty.env", {"APP_PROFILE": "local", "DATABASE_URL": ""})
    with pytest.raises(DatabaseSettingsError):
        resolve_profile({}, root=root, env_file=root / "empty.env")

    (root / "blank.env").write_text(
        "APP_PROFILE=local\nDATABASE_URL=   \n", encoding="utf-8"
    )
    with pytest.raises(DatabaseSettingsError):
        resolve_profile({}, root=root, env_file=root / "blank.env")

    (root / "absent.env").write_text("APP_PROFILE=local\n", encoding="utf-8")
    assert (
        resolve_profile({}, root=root, env_file=root / "absent.env").database_path
        == (root / LOCAL_DEFAULT_RELATIVE).resolve()
    )


def test_quoted_and_commented_env_file_values_are_parsed(root: Path) -> None:
    (root / "quoted.env").write_text(
        "# local profile\n"
        'export APP_PROFILE="local"\n'
        "DATABASE_URL='sqlite+aiosqlite:///data/quoted.db'\n",
        encoding="utf-8",
    )

    resolved = resolve_profile({}, root=root, env_file=root / "quoted.env")

    assert resolved.profile == "local"
    assert resolved.database_path == (root / "data" / "quoted.db").resolve()


def test_relative_paths_do_not_depend_on_the_current_directory(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {
        "APP_PROFILE": "local",
        "DATABASE_URL": "sqlite+aiosqlite:///./data/ty-notebook.db",
    }
    first = resolve_profile(env, root=root)

    elsewhere = tmp_path / "another cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    second = resolve_profile(env, root=root)

    assert first.database_path == second.database_path
    assert first.checkpoint_path == second.checkpoint_path
    assert first.database_path == (root / LOCAL_DEFAULT_RELATIVE).resolve()


@pytest.mark.skipif(os.name != "nt", reason="Windows 盘符路径")
def test_windows_drive_letter_paths_are_normalized(root: Path) -> None:
    absolute = root / "drive" / "abs.db"
    resolved = resolve_profile(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": f"sqlite+aiosqlite:///{absolute.as_posix()}",
        },
        root=root,
    )

    assert resolved.database_path == absolute.resolve()
    assert resolved.database_path.drive.upper() == absolute.drive.upper()


def test_checkpoint_file_stays_next_to_the_business_database(root: Path) -> None:
    resolved = resolve_profile(
        {
            "APP_PROFILE": "local",
            "DATABASE_URL": "sqlite+aiosqlite:///data/custom-name.db",
        },
        root=root,
    )

    assert (
        resolved.checkpoint_path
        == (root / "data" / "custom-name.checkpoints.db").resolve()
    )
    assert resolved.checkpoint_path != resolved.database_path
    assert resolved.checkpoint_path.parent == resolved.database_path.parent


def test_checkpoint_named_database_and_shared_locations_are_rejected(
    root: Path,
) -> None:
    with pytest.raises(DatabaseSettingsError):
        resolve_profile(
            {
                "APP_PROFILE": "local",
                "DATABASE_URL": "sqlite+aiosqlite:///data/ty-notebook.checkpoints.db",
            },
            root=root,
        )

    with pytest.raises(DatabaseSettingsError):
        resolve_profile(
            {
                "APP_PROFILE": "local",
                "DATABASE_URL": "sqlite+aiosqlite:////server/share/ty.db",
            },
            root=root,
        )


@pytest.mark.skipif(os.name != "nt", reason="只在 Windows 检查网络驱动器")
def test_network_drive_is_rejected(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_module, "_drive_type", lambda drive: 4)
    with pytest.raises(DatabaseSettingsError):
        resolve_profile(
            {
                "APP_PROFILE": "local",
                "DATABASE_URL": (f"sqlite+aiosqlite:///{root.drive}/taiyi/network.db"),
            },
            root=root,
        )


def test_credentials_and_query_parameters_are_redacted(
    root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    env = {
        "APP_PROFILE": "server",
        "DATABASE_URL": f"{SERVER_URL}?sslmode=require&application_name=taiyi",
    }
    with caplog.at_level(logging.INFO, logger="app.infrastructure.database.settings"):
        resolved = resolve_profile(env, root=root)

    assert "s3cr3t-pass" not in repr(resolved)
    assert "s3cr3t-pass" not in str(resolved.describe())
    assert "s3cr3t-pass" not in caplog.text
    assert "sslmode" not in repr(resolved)
    assert "sslmode" not in caplog.text
    assert "s3cr3t-pass" not in resolved.target_id
    assert resolved.target_id.startswith("server:")
    assert "taiyi" in resolved.target_id
    assert resolved.checkpoint_path is None


def test_resolving_creates_no_directories_and_opens_no_connections(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("解析阶段不得建立连接")

    monkeypatch.setattr("socket.socket", forbidden)

    resolved = resolve_profile({"APP_PROFILE": "local"}, root=root)

    assert isinstance(resolved, DatabaseSettings)
    assert not (root / "data").exists()
    assert not resolved.database_path.exists()


def test_settings_module_does_not_import_app_config(
    sandbox: Path, tmp_path: Path
) -> None:
    probe = sandbox / "import_probe.py"
    probe.write_text(
        "import json, sys\n"
        "from app.infrastructure.database.settings import resolve_profile\n"
        "print(json.dumps({\n"
        "    'app_config_loaded': 'app.config' in sys.modules,\n"
        "    'profile': resolve_profile({}, root=sys.argv[1]).profile,\n"
        "}))\n",
        encoding="utf-8",
    )
    env = build_isolated_env(sandbox, extra={"PYTHONPATH": str(BACKEND_ROOT)})
    result = run_script(
        sys.executable,
        probe,
        args=[str(tmp_path)],
        env=env,
        cwd=BACKEND_ROOT,
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload == {"app_config_loaded": False, "profile": "local"}


def test_quoted_value_with_trailing_comment(root):
    path = _write_env(
        root / ".env", {"APP_PROFILE": '"local" # mode', "LABEL": "'a # b' # label"}
    )
    assert settings_module.read_env_file(path) == {
        "APP_PROFILE": "local",
        "LABEL": "a # b",
    }
