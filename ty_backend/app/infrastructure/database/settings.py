"""数据库运行模式的唯一解析规则。

本模块只做纯计算：读取选定的一份环境文件与进程环境，返回不可变的
:class:`DatabaseSettings`。不创建目录、不建立连接、不导入 app.config，
也不回写 ``os.environ``。

解析顺序固定为：只读选定文件 -> 进程同名键覆盖 -> 校验 -> 归一化路径。
缺失键、无赋值（``KEY=``）和纯空白（``KEY=   ``）必须区分对待。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

logger = logging.getLogger(__name__)

PROFILE_LOCAL = "local"
PROFILE_SERVER = "server"
PROFILES = (PROFILE_LOCAL, PROFILE_SERVER)

DRIVER_LOCAL = "sqlite+aiosqlite"
DRIVER_SERVER = "postgresql+asyncpg"

DEFAULT_LOCAL_RELATIVE_PATH = Path("data") / "ty-notebook.db"
CHECKPOINT_SUFFIX = ".checkpoints.db"
ENV_FILE_NAME = ".env"

_DEFAULT_PORTS = {"postgresql": 5432}
_DRIVE_REMOTE = 4


class DatabaseSettingsError(ValueError):
    """解析失败。

    异常文本只包含字段名与原因，绝不包含连接串、凭据或查询参数。
    """


@dataclass(frozen=True)
class DatabaseSettings:
    """一次启动所使用的数据库目标。

    ``url`` 不进 ``repr``，避免凭据随日志或异常外泄。
    """

    profile: str
    url: str = field(repr=False)
    source: str
    target_id: str
    database_path: Path | None = None
    checkpoint_path: Path | None = None

    @property
    def is_local(self) -> bool:
        return self.profile == PROFILE_LOCAL

    @property
    def is_server(self) -> bool:
        return self.profile == PROFILE_SERVER

    @property
    def dialect(self) -> str:
        return "sqlite" if self.is_local else "postgresql"

    def describe(self) -> dict[str, str]:
        """返回可安全写入日志的摘要：来源、方言、脱敏标识。"""
        return {
            "profile": self.profile,
            "source": self.source,
            "dialect": self.dialect,
            "target": self.target_id,
        }


def resolve_profile(
    env: Mapping[str, str],
    *,
    root: Path,
    env_file: Path | None = None,
    required: str | None = None,
    file_values: Mapping[str, str] | None = None,
) -> DatabaseSettings:
    """解析并校验数据库运行模式。

    Args:
        env: 进程环境映射（只读，不会被修改）。
        root: ty_backend 根目录，用于归一化相对路径。
        env_file: 显式指定的环境文件；缺省只用 ``root/.env``。
        required: 专用入口要求的模式，``local``/``server``/``None``。
        file_values: 已读取的环境文件内容；用于保证一次启动只读一次文件。

    Raises:
        DatabaseSettingsError: 模式、驱动、库名或路径任一不合法。
    """
    if required is not None and required not in PROFILES:
        raise DatabaseSettingsError(
            f"required: 只接受 {PROFILE_LOCAL} 或 {PROFILE_SERVER}"
        )

    root_path = Path(root).resolve()
    if file_values is None:
        file_values = _load_env_file(root_path, env_file)

    profile_value, profile_origin = _lookup(file_values, env, "APP_PROFILE")
    url_value, url_origin = _lookup(file_values, env, "DATABASE_URL")

    profile_name, explicit_profile = _parse_profile(profile_value)
    parsed = _parse_url(url_value)

    if explicit_profile:
        profile = profile_name
        basis = "explicit"
    elif parsed is not None:
        profile = _infer_profile(parsed)
        basis = "inferred"
    else:
        profile = PROFILE_LOCAL
        basis = "default"

    if required is not None and profile != required:
        raise DatabaseSettingsError(
            f"APP_PROFILE: 专用入口要求 {required}，实际解析为 {profile}"
        )

    expected_driver = DRIVER_LOCAL if profile == PROFILE_LOCAL else DRIVER_SERVER
    if parsed is not None and parsed.drivername.lower() != expected_driver:
        raise DatabaseSettingsError(
            f"DATABASE_URL: {profile} 模式要求驱动 {expected_driver}"
        )
    if parsed is None and profile == PROFILE_SERVER:
        raise DatabaseSettingsError("DATABASE_URL: server 模式必须显式配置连接串")

    if profile == PROFILE_LOCAL:
        database_path = _resolve_local_path(parsed, root_path)
        checkpoint_path = database_path.with_name(
            database_path.stem + CHECKPOINT_SUFFIX
        )
        if checkpoint_path == database_path:
            raise DatabaseSettingsError("DATABASE_URL: 业务库与检查点文件路径冲突")
        url = _render_local_url(database_path, parsed)
        target_id = _local_target_id(database_path)
    else:
        assert parsed is not None  # 上方已保证 server 必须有连接串
        database = (parsed.database or "").strip()
        if not database:
            raise DatabaseSettingsError("DATABASE_URL: 缺少数据库名")
        database_path = None
        checkpoint_path = None
        url = parsed.render_as_string(hide_password=False)
        target_id = _server_target_id(parsed, database)

    origin = _combine_origins(profile_origin, url_origin)
    settings = DatabaseSettings(
        profile=profile,
        url=url,
        source=f"{origin}/{basis}",
        target_id=target_id,
        database_path=database_path,
        checkpoint_path=checkpoint_path,
    )
    logger.info(
        "database profile resolved profile=%s source=%s dialect=%s target=%s",
        settings.profile,
        settings.source,
        settings.dialect,
        settings.target_id,
    )
    return settings


def read_env_file(path: Path) -> dict[str, str]:
    """读取一份环境文件；调用方负责决定是否合并进进程环境。"""
    candidate = Path(path)
    if not candidate.is_file():
        raise DatabaseSettingsError("env_file: 指定的环境文件不存在")
    return _parse_env_file(candidate)


def _load_env_file(root_path: Path, env_file: Path | None) -> dict[str, str]:
    if env_file is None:
        candidate = root_path / ENV_FILE_NAME
        return _parse_env_file(candidate) if candidate.is_file() else {}

    candidate = Path(env_file)
    if not candidate.is_absolute():
        candidate = root_path / candidate
    return read_env_file(candidate)


def _parse_env_file(path: Path) -> dict[str, str]:
    """解析 KEY=VALUE；支持 export、注释、包裹引号和行尾注释。"""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        if not key:
            continue
        values[key] = _strip_value(value.strip())
    return values


def _strip_value(value: str) -> str:
    quoted = re.fullmatch(r"""(["'])(.*?)\1(?:[ \t]+#.*)?""", value)
    if quoted:
        return quoted.group(2)
    for marker in (" #", "\t#"):
        index = value.find(marker)
        if index != -1:
            return value[:index].rstrip()
    return value


def _lookup(
    file_values: Mapping[str, str],
    env: Mapping[str, str],
    key: str,
) -> tuple[str | None, str | None]:
    """返回（原始值，来源）；进程环境优先于文件。"""
    if key in env:
        return str(env[key]), "process-env"
    if key in file_values:
        return file_values[key], "env-file"
    return None, None


def _parse_profile(value: str | None) -> tuple[str, bool]:
    if value is None:
        return PROFILE_LOCAL, False
    text = value.strip()
    if not text:
        raise DatabaseSettingsError("APP_PROFILE: 不接受显式空值")
    lowered = text.lower()
    if lowered not in PROFILES:
        raise DatabaseSettingsError(
            f"APP_PROFILE: 未知模式，只接受 {PROFILE_LOCAL} 或 {PROFILE_SERVER}"
        )
    return lowered, True


def _parse_url(value: str | None) -> URL | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise DatabaseSettingsError("DATABASE_URL: 不接受显式空值")
    try:
        return make_url(text)
    except (ArgumentError, ValueError) as exc:
        raise DatabaseSettingsError("DATABASE_URL: 无法解析为数据库连接串") from exc


def _infer_profile(url: URL) -> str:
    driver = url.drivername.lower()
    if driver == DRIVER_LOCAL:
        return PROFILE_LOCAL
    if driver == DRIVER_SERVER:
        return PROFILE_SERVER
    raise DatabaseSettingsError(f"DATABASE_URL: 不支持的数据库驱动 {driver}")


def _resolve_local_path(parsed: URL | None, root_path: Path) -> Path:
    if parsed is None:
        return (root_path / DEFAULT_LOCAL_RELATIVE_PATH).resolve()

    database = (parsed.database or "").strip()
    if not database:
        raise DatabaseSettingsError("DATABASE_URL: 缺少数据库文件名")
    decoded = unquote(database)
    lowered = decoded.lower()
    if lowered in {":memory:", ""} or lowered.startswith("file::memory"):
        raise DatabaseSettingsError("DATABASE_URL: 不接受内存数据库")

    # Windows 上以斜杠开头却没有盘符的路径既可能指向 UNC 共享，也可能被
    # 静默改写到当前盘根目录；两种解释都不接受。
    if decoded.startswith("\\\\") or decoded.startswith("//"):
        raise DatabaseSettingsError("DATABASE_URL: 不接受网络共享路径")
    if os.name == "nt" and decoded.startswith(("/", "\\")):
        raise DatabaseSettingsError("DATABASE_URL: 绝对路径必须包含盘符")

    path = Path(decoded)
    if not path.is_absolute():
        path = root_path / path
    resolved = path.resolve()

    _reject_shared_location(resolved)
    if resolved.name.lower().endswith(CHECKPOINT_SUFFIX):
        raise DatabaseSettingsError("DATABASE_URL: 业务库不能使用检查点文件名后缀")
    if resolved.exists() and resolved.is_dir():
        raise DatabaseSettingsError("DATABASE_URL: 数据库路径指向了目录")
    return resolved


def _render_local_url(database_path: Path, parsed: URL | None) -> str:
    url = URL.create(DRIVER_LOCAL, database=database_path.as_posix())
    if parsed is not None and parsed.query:
        url = url.set(query=dict(parsed.query))
    return str(url)


def _local_target_id(database_path: Path) -> str:
    digest = hashlib.sha256(database_path.as_posix().encode("utf-8")).hexdigest()[:8]
    return f"local:{database_path.name}#{digest}"


def _server_target_id(parsed: URL, database: str) -> str:
    host = parsed.host or "unix"
    port = parsed.port or _DEFAULT_PORTS.get(parsed.get_backend_name(), 5432)
    return f"server:{host}:{port}/{database}"


def _combine_origins(*origins: str | None) -> str:
    unique = {origin for origin in origins if origin}
    if not unique:
        return "default"
    if len(unique) == 1:
        return unique.pop()
    return "mixed"


def _reject_shared_location(path: Path) -> None:
    text = path.as_posix()
    if text.startswith("//"):
        raise DatabaseSettingsError("DATABASE_URL: 不接受网络共享路径")
    if os.name == "nt" and path.drive and _drive_type(path.drive) == _DRIVE_REMOTE:
        raise DatabaseSettingsError("DATABASE_URL: 不接受网络驱动器")


def _drive_type(drive: str) -> int | None:
    """返回 Windows 盘符类型；非 Windows 或查询失败时返回 None。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\"))
    except Exception:  # pragma: no cover - 平台/权限边界
        return None
