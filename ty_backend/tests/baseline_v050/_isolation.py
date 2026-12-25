"""隔离环境、临时沙箱副本与子进程启动工具。

本模块只依赖标准库，供 baseline_v050 的测试与探测脚本共用。
不导入 app，不读取真实 .env，也不继承父进程中的业务配置。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
BACKEND_ROOT = BASE_DIR.parent.parent
REPO_ROOT = BACKEND_ROOT.parent

# 只允许最小 Windows/Python 运行变量；业务配置一律由测试显式合成。
_SYSTEM_ALLOWLIST = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "OS",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
)

# 这些前缀/名字用于检查隔离环境未泄漏父进程业务配置。
_SENSITIVE_NAMES = {
    "DATABASE_URL",
    "DATABASE_URL_ASYNC",
    "DEV_AUTO_USER_TOKEN_PATH",
    "DEV_FRONTEND_ENV_PATH",
    "NEXT_PUBLIC_AUTH_TOKEN",
    "SECRET_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "DEEPL_API_KEY",
    "ZENKB_API_TOKEN",
    "ZENKB_BASE_URL",
    "ETL_SERVICE",
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
    "REDIS_URL",
    "WRITING_BASE_URL",
    "WRITING_API_KEY",
    "TRANSLATION_BASE_URL",
    "TRANSLATION_API_KEY",
    "GOOGLE_OAUTH_CLIENT_ID",
    "GOOGLE_OAUTH_CLIENT_SECRET",
    "APP_PROFILE",
    "LANGSMITH_API_KEY",
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "UV_INDEX_URL",
    "PIP_INDEX_URL",
}


def resolve_under(root: Path, path: Path) -> Path:
    """确认 path 位于 root 之下并返回绝对路径。"""
    root_abs = root.resolve()
    path_abs = path.resolve()
    path_abs.relative_to(root_abs)
    return path_abs


def build_isolated_env(
    sandbox_dir: Path,
    *,
    extra: dict[str, str] | None = None,
    base: dict[str, str] | None = None,
) -> dict[str, str]:
    """生成不继承业务 URL、令牌、追踪配置的子进程环境。

    base 仅用于单测验证剥离逻辑；默认读取当前进程环境后只保留系统白名单。
    """
    source = dict(os.environ if base is None else base)
    env: dict[str, str] = {}
    for key in _SYSTEM_ALLOWLIST:
        value = source.get(key)
        if value:
            env[key] = value

    sandbox = sandbox_dir.resolve()
    tmp_dir = sandbox / "tmp"
    home_dir = sandbox / "home"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)
    env.update(
        {
            "TEMP": str(tmp_dir),
            "TMP": str(tmp_dir),
            "TMPDIR": str(tmp_dir),
            "HOME": str(home_dir),
            "USERPROFILE": str(home_dir),
            "HOMEDRIVE": home_dir.drive,
            "HOMEPATH": str(home_dir)[len(home_dir.drive) :],
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
            "NO_COLOR": "1",
        }
    )
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env


def contains_sensitive_key(env: dict[str, str]) -> list[str]:
    """返回仍包含业务敏感名字的键（供隔离测试断言）。"""
    bad: list[str] = []
    for key, value in env.items():
        upper = key.upper()
        # 探测环境显式关闭追踪只允许 false 值，不能带真实追踪密钥/开关。
        if (
            key in {"LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"}
            and str(value).lower() == "false"
        ):
            continue
        if (
            key in _SENSITIVE_NAMES
            or any(
                upper.startswith(prefix)
                for prefix in (
                    "CELERY_",
                    "ZENKB_",
                    "LLM_",
                    "OPENAI_",
                    "ANTHROPIC_",
                    "LANGSMITH_",
                    "LANGCHAIN_",
                    "WRITING_",
                    "TRANSLATION_",
                    "DEV_AUTO_",
                    "GOOGLE_OAUTH_",
                    "DATABASE_",
                )
            )
            or key.lower().endswith(("_token", "_secret", "_password", "_api_key"))
        ):
            bad.append(key)
    return sorted(bad)


def copy_entry_tree(
    sandbox_root: Path,
    *,
    include_alembic: bool = False,
) -> dict[str, Path]:
    """把当前入口与最小依赖复制到临时沙箱，避免 load_dotenv 搜索真实目录。"""
    sandbox_root.mkdir(parents=True, exist_ok=True)
    copied: dict[str, Path] = {}
    # 复制完整 app 源码树到临时目录：入口、任务、路由的 __file__ 都指向沙箱，
    # load_dotenv 与相对路径不会落回真实仓库；仍只使用本测试合成的配置。
    shutil.copytree(
        BACKEND_ROOT / "app",
        sandbox_root / "app",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        dirs_exist_ok=True,
    )
    copied["app"] = sandbox_root / "app"
    for rel in ("main.py", "celery_worker.py"):
        src = BACKEND_ROOT / rel
        dst = sandbox_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied[rel] = dst

    if include_alembic:
        src_ini = BACKEND_ROOT / "alembic.ini"
        dst_ini = sandbox_root / "alembic.ini"
        shutil.copy2(src_ini, dst_ini)
        copied["alembic.ini"] = dst_ini
        src_dir = BACKEND_ROOT / "alembic"
        dst_dir = sandbox_root / "alembic"
        shutil.copytree(
            src_dir,
            dst_dir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            dirs_exist_ok=True,
        )
        copied["alembic"] = dst_dir

    # 提供一个空的假 ffmpeg，避免真实 ffmpeg 发现逻辑触发 static_ffmpeg 下载。
    fake_bin = sandbox_root / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    fake_ffmpeg = fake_bin / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"")
    copied["bin/ffmpeg.exe"] = fake_ffmpeg
    return copied


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def label_for_value(value: Any, manifest: dict[str, str]) -> str:
    """把探针读到的配置值映射为脱敏标签；未知值只返回类型/方案。"""
    if value is None:
        return "None"
    text = str(value)
    for raw, label in manifest.items():
        if text == raw:
            return label
    if text.startswith("postgresql"):
        return "unmapped:postgresql"
    if text.startswith("sqlite"):
        return "unmapped:sqlite"
    if text.startswith("redis"):
        return "unmapped:redis"
    if text.startswith("http"):
        return "unmapped:http"
    return f"unmapped:{type(value).__name__}:len{len(text)}"


def run_script(
    python_exe: str | Path,
    script_path: str | Path,
    *,
    args: list[str] | None = None,
    env: dict[str, str],
    cwd: Path,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    """以隔离解释器模式运行探测脚本并捕获输出。"""
    command = [
        str(python_exe),
        "-E",
        "-s",
        "-B",
        str(script_path),
        *(args or []),
    ]
    return subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
