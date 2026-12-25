"""Managed local optional tools (FFmpeg detection/install/remove) and runtime capability probing."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import ipaddress
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.services.local_maintenance import MaintenanceBusyError

MAX_FFMPEG_ARCHIVE_BYTES = 300 * 1024 * 1024  # 300 MiB

_DEFAULT_FFMPEG_URLS: dict[str, str] = {
    "win32": "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "darwin": "https://evermeet.cx/ffmpeg/getrelease/zip",
    "linux": "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
}

_ffmpeg_install_lock = threading.Lock()


def _managed_ffmpeg_candidates(data_dir: Path | None) -> list[Path]:
    if data_dir is None:
        return []
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    base = data_dir / "tools" / "ffmpeg"
    return [
        base / exe_name,
        base / "bin" / exe_name,
    ]


def _default_local_data_dir() -> Path | None:
    try:
        from app.bootstrap import current_settings

        settings = current_settings()
        if settings and settings.is_local and settings.database_path:
            return settings.database_path.resolve().parent
    except Exception:
        return None
    return None


def resolve_ffmpeg_binary(data_dir: Path | None = None) -> tuple[str | None, str]:
    """Locate FFmpeg purely locally: <DataDir>/tools/ffmpeg -> system PATH -> TY_FFMPEG_PATH.

    Returns ``(executable_path, source)`` where ``source`` is one of
    ``"data_dir"``, ``"system"``, ``"static_ffmpeg"``, or ``"none"``.
    """
    resolved_dir = data_dir if data_dir is not None else _default_local_data_dir()
    for candidate in _managed_ffmpeg_candidates(resolved_dir):
        if candidate.is_file():
            return str(candidate), "data_dir"

    system_bin = shutil.which("ffmpeg")
    if system_bin:
        return system_bin, "system"

    env_override = os.getenv("TY_FFMPEG_PATH", "").strip()
    if env_override and Path(env_override).is_file():
        return env_override, "system"

    return None, "none"


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_download_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned or len(cleaned) > 2048:
        raise ValueError("下载地址不能为空且长度不能超过 2048 字符。")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("仅允许使用 HTTPS 地址下载 FFmpeg。")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("无效的 FFmpeg 下载地址。")
    hostname = parsed.hostname.strip().lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
        raise ValueError("禁止从本机或内网地址下载 FFmpeg。")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip):
            raise ValueError("禁止从私网、回环或链路本地地址下载 FFmpeg。")
        return cleaned

    try:
        infos = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法解析下载地址域名（{hostname}）：{exc}") from exc

    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_forbidden_ip(resolved_ip):
            raise ValueError("下载地址解析到私网或回环地址，已拒绝下载。")
    return cleaned


def _safe_target_path(dest_root: Path, member_name: str) -> Path:
    normalized = member_name.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise ValueError(f"压缩包包含非法绝对路径：{member_name}")
    parts = Path(normalized).parts
    if any(part == ".." for part in parts):
        raise ValueError(f"压缩包包含路径穿越条目：{member_name}")
    target = (dest_root / Path(*parts)).resolve()
    root_resolved = dest_root.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"压缩包目标超出安全解压目录：{member_name}")
    return target


def _safe_extract_archive(archive_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                # Reject symlinks encoded in unix external_attr
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError(f"压缩包包含不受支持的符号链接：{info.filename}")
                target = _safe_target_path(dest_dir, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        return

    if tarfile.is_tarfile(archive_path):
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError(f"压缩包包含不受支持的链接条目：{member.name}")
                target = _safe_target_path(dest_dir, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(member)
                    if src is not None:
                        with src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
        return

    raise ValueError("不支持的 FFmpeg 压缩包格式，仅支持 .zip / .tar.xz / .tar.gz。")


def _verify_ffmpeg_executable(exe_path: Path) -> str:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.run(
        [str(exe_path), "-version"],
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=creationflags,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"FFmpeg 可执行校验失败（退出码 {proc.returncode}）。")
    first_line = (proc.stdout or proc.stderr or "").splitlines()
    return first_line[0].strip() if first_line else "ffmpeg"


def _download_archive(url: str, target_path: Path) -> str:
    hasher = hashlib.sha256()
    total_bytes = 0
    with (
        httpx.Client(follow_redirects=True, timeout=180.0) as client,
        client.stream("GET", url) as resp,
    ):
        if resp.status_code >= 400:
            raise ValueError(f"下载 FFmpeg 失败（HTTP {resp.status_code}）。")
        final_url = str(resp.url)
        if final_url != url:
            _validate_download_url(final_url)
        with open(target_path, "wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 128):
                total_bytes += len(chunk)
                if total_bytes > MAX_FFMPEG_ARCHIVE_BYTES:
                    raise ValueError("FFmpeg 压缩包超过 300 MB 大小限制，已中止下载。")
                hasher.update(chunk)
                fh.write(chunk)
    return hasher.hexdigest()


def _tools_root(settings: Any) -> Path:
    if not settings or not getattr(settings, "is_local", False) or not getattr(settings, "database_path", None):
        raise ValueError("仅本地模式支持管理内置 FFmpeg。")
    return Path(settings.database_path).resolve().parent / "tools"


def install_managed_ffmpeg(
    settings: Any,
    *,
    download_url: str | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Download, verify, and atomically install FFmpeg into <DataDir>/tools/ffmpeg."""
    if not _ffmpeg_install_lock.acquire(blocking=False):
        raise MaintenanceBusyError("FFmpeg 正在安装中，请勿重复操作。")
    temp_root: Path | None = None
    try:
        url = download_url.strip() if download_url else _DEFAULT_FFMPEG_URLS.get(sys.platform, _DEFAULT_FFMPEG_URLS["linux"])
        url = _validate_download_url(url)

        tools_dir = _tools_root(settings)
        tools_dir.mkdir(parents=True, exist_ok=True)
        temp_root = Path(tempfile.mkdtemp(prefix=".tmp-ffmpeg-", dir=tools_dir))

        archive_path = temp_root / "ffmpeg-archive"
        actual_sha256 = _download_archive(url, archive_path)

        if expected_sha256 is not None and expected_sha256.strip():
            want = expected_sha256.strip().lower()
            if actual_sha256.lower() != want:
                raise ValueError(
                    f"FFmpeg 压缩包 SHA256 校验失败（期望 {want[:12]}...，实际 {actual_sha256[:12]}...）。"
                )

        extract_dir = temp_root / "extracted"
        _safe_extract_archive(archive_path, extract_dir)

        exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        found_bins = [
            p for p in extract_dir.rglob(exe_name) if p.is_file() and not p.is_symlink()
        ]
        if not found_bins:
            raise ValueError(f"压缩包内未找到可执行文件 {exe_name}。")

        stage_dir = temp_root / "stage"
        stage_dir.mkdir(parents=True, exist_ok=True)
        staged_exe = stage_dir / exe_name
        shutil.copy2(found_bins[0], staged_exe)
        if sys.platform != "win32":
            staged_exe.chmod(staged_exe.stat().st_mode | 0o755)

        version_line = _verify_ffmpeg_executable(staged_exe)

        manifest = {
            "tool": "ffmpeg",
            "version": version_line,
            "source_url": url,
            "sha256": actual_sha256,
            "installed_at": datetime.now(UTC).isoformat(),
        }
        (stage_dir / "tool-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        final_dir = tools_dir / "ffmpeg"
        backup_old: Path | None = None
        if final_dir.exists():
            backup_old = temp_root / "old-ffmpeg"
            final_dir.rename(backup_old)
        try:
            stage_dir.rename(final_dir)
        except Exception:
            if backup_old is not None and backup_old.exists() and not final_dir.exists():
                backup_old.rename(final_dir)
            raise

        return {
            "available": True,
            "source": "data_dir",
            "path": str(final_dir / exe_name),
            "version": version_line,
            "sha256": actual_sha256,
        }
    finally:
        if temp_root is not None and temp_root.exists():
            with contextlib.suppress(OSError):
                shutil.rmtree(temp_root)
        _ffmpeg_install_lock.release()


def remove_managed_ffmpeg(settings: Any) -> dict[str, Any]:
    """Remove the managed FFmpeg installation under <DataDir>/tools/ffmpeg."""
    if not _ffmpeg_install_lock.acquire(blocking=False):
        raise MaintenanceBusyError("FFmpeg 正在操作中，请稍后重试。")
    try:
        target_dir = _tools_root(settings) / "ffmpeg"
        if target_dir.is_symlink() or target_dir.is_junction():
            raise ValueError("无效的 FFmpeg 目录路径。")
        if target_dir.exists():
            shutil.rmtree(target_dir)
            return {"removed": True}
        return {"removed": False}
    finally:
        _ffmpeg_install_lock.release()


def collect_optional_capabilities(settings: Any) -> dict[str, Any]:
    """Collect lightweight desktop/local optional capability statuses."""
    from app.config import config as app_config
    from app.services.writing.exporter.pdf_exporter import resolve_pdf_browser_target

    data_dir = (
        Path(settings.database_path).resolve().parent
        if settings and getattr(settings, "database_path", None)
        else None
    )

    pdf_target = resolve_pdf_browser_target()
    docx_available = importlib.util.find_spec("docx") is not None
    ffmpeg_path, ffmpeg_source = resolve_ffmpeg_binary(data_dir)
    local_ml_available = (
        importlib.util.find_spec("kokoro") is not None
        and importlib.util.find_spec("torch") is not None
    )

    tts_service = (getattr(app_config, "TTS_SERVICE", None) or "").strip()
    tts_api_key = (
        getattr(app_config, "TTS_API_KEY", None)
        or getattr(app_config, "OPENAI_API_KEY", None)
        or getattr(app_config, "LLM_API_KEY", None)
        or ""
    ).strip()
    if tts_service.startswith("openai/"):
        tts_mode = "cloud"
        tts_ready = bool(tts_api_key)
    elif tts_service == "local/kokoro":
        tts_mode = "local_kokoro"
        tts_ready = local_ml_available
    else:
        tts_mode = "unconfigured"
        tts_ready = False

    return {
        "pdf_export": {
            "available": pdf_target is not None,
            "provider": pdf_target.provider if pdf_target else None,
        },
        "docx_export": {
            "available": docx_available,
        },
        "ffmpeg": {
            "available": ffmpeg_path is not None,
            "source": ffmpeg_source,
            "managed": ffmpeg_source == "data_dir",
        },
        "tts": {
            "service": tts_service or None,
            "mode": tts_mode,
            "ready": tts_ready,
            "output_format": "mp3" if ffmpeg_path is not None else "wav",
        },
        "local_ml": {
            "available": local_ml_available,
        },
    }


__all__ = [
    "collect_optional_capabilities",
    "install_managed_ffmpeg",
    "remove_managed_ffmpeg",
    "resolve_ffmpeg_binary",
]
