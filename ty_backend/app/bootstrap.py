"""启动引导：确定性解析数据库运行模式，只读一次配置。

约束：
- 本模块不得导入 ``app.config``（其父包初始化会构造模型、分块器和 FFmpeg）。
- 全部入口（API、Worker、Beat、Alembic、运维命令）都必须先调用 ``bootstrap``。
- 进程内只解析一次；重复调用仍然校验 ``required``，防止专用入口误用对方模式。

``bootstrap`` 会把选定文件中的键以 ``setdefault`` 方式补进 ``os.environ``，
与旧版 ``load_dotenv(override=False)`` 的可见性保持一致，但只读取一次文件。
"""

from __future__ import annotations

import os
from pathlib import Path

from app.infrastructure.database import settings as db_settings
from app.infrastructure.database.settings import (
    DatabaseSettings,
    DatabaseSettingsError,
    resolve_profile,
)

BACKEND_ROOT = Path(__file__).resolve().parent.parent

_settings: DatabaseSettings | None = None
_env_file_loaded: Path | None = None


def bootstrap(
    required: str | None = None,
    *,
    root: Path | None = None,
    env_file: Path | None = None,
) -> DatabaseSettings:
    """返回本次进程的数据库目标；失败时抛出 ``DatabaseSettingsError``。"""
    global _settings, _env_file_loaded

    if _settings is None:
        root_path = Path(root) if root is not None else BACKEND_ROOT
        if env_file is None and "TY_ENV_FILE" in os.environ:
            env_file = Path(os.environ["TY_ENV_FILE"])
        file_path = Path(env_file) if env_file is not None else root_path / _env_name()
        if not file_path.is_absolute():
            file_path = root_path / file_path

        if env_file is not None and not file_path.is_file():
            raise DatabaseSettingsError("env_file: 指定的环境文件不存在")
        values = db_settings.read_env_file(file_path) if file_path.is_file() else {}

        _settings = resolve_profile(
            os.environ,
            root=root_path,
            env_file=env_file,
            file_values=values,
        )
        for key, value in values.items():
            os.environ.setdefault(key, value)
        _env_file_loaded = file_path if file_path.is_file() else None

    if required is not None and _settings.profile != required:
        raise DatabaseSettingsError(
            f"APP_PROFILE: 专用入口要求 {required}，实际解析为 {_settings.profile}"
        )
    return _settings


def current_settings() -> DatabaseSettings | None:
    """返回已缓存的解析结果；未引导时返回 ``None``。"""
    return _settings


def loaded_env_file() -> Path | None:
    """返回本次进程实际读取的环境文件。"""
    return _env_file_loaded


def reset_bootstrap() -> None:
    """清空进程内缓存，仅供测试与需要重新解析的运维脚本使用。"""
    global _settings, _env_file_loaded
    _settings = None
    _env_file_loaded = None


def _env_name() -> str:
    return db_settings.ENV_FILE_NAME


__all__ = [
    "BACKEND_ROOT",
    "DatabaseSettings",
    "DatabaseSettingsError",
    "bootstrap",
    "current_settings",
    "loaded_env_file",
    "reset_bootstrap",
    "resolve_profile",
]
