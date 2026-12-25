"""T1.4 tests: managed FFmpeg installer (SSRF/ZipSlip/SHA256) and /system/runtime capabilities."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx


def _make_fake_settings(data_dir: Path) -> SimpleNamespace:
    db_path = data_dir / "ty-notebook.db"
    return SimpleNamespace(
        is_local=True,
        database_path=db_path,
        checkpoint_path=data_dir / "ty-notebook.checkpoints.db",
    )


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_resolve_ffmpeg_prefers_data_dir_then_system_then_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import local_tools

    exe_name = "ffmpeg.exe" if local_tools.sys.platform == "win32" else "ffmpeg"
    managed_bin = tmp_path / "tools" / "ffmpeg" / exe_name
    managed_bin.parent.mkdir(parents=True, exist_ok=True)
    managed_bin.write_bytes(b"managed-ffmpeg")

    path, source = local_tools.resolve_ffmpeg_binary(tmp_path)
    assert path == str(managed_bin)
    assert source == "data_dir"

    managed_bin.unlink()
    monkeypatch.setattr(local_tools.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    path2, source2 = local_tools.resolve_ffmpeg_binary(tmp_path)
    assert path2 == "/usr/bin/ffmpeg"
    assert source2 == "system"

    monkeypatch.setattr(local_tools.shutil, "which", lambda name: None)
    monkeypatch.delenv("TY_FFMPEG_PATH", raising=False)
    path3, source3 = local_tools.resolve_ffmpeg_binary(tmp_path)
    assert path3 is None
    assert source3 == "none"


def test_install_ffmpeg_rejects_ssrf_and_non_https_urls(tmp_path: Path) -> None:
    from app.services import local_tools

    settings = _make_fake_settings(tmp_path)
    for bad_url in (
        "http://127.0.0.1/ffmpeg.zip",
        "https://127.0.0.1/ffmpeg.zip",
        "https://169.254.169.254/latest/meta-data/ffmpeg.zip",
        "https://10.0.0.1/ffmpeg.zip",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError):
            local_tools.install_managed_ffmpeg(settings, download_url=bad_url)

    assert not (tmp_path / "tools" / "ffmpeg").exists()


def test_install_ffmpeg_rejects_zipslip_and_bad_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import local_tools

    settings = _make_fake_settings(tmp_path)
    monkeypatch.setattr(local_tools, "_validate_download_url", lambda url: url)

    evil_zip = _zip_bytes({"../../evil.exe": b"bad"})
    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://downloads.example.test/evil.zip").mock(
            return_value=httpx.Response(200, content=evil_zip)
        )
        with pytest.raises(ValueError) as exc_info:
            local_tools.install_managed_ffmpeg(
                settings, download_url="https://downloads.example.test/evil.zip"
            )
    assert "路径" in str(exc_info.value) or "穿越" in str(exc_info.value)
    assert not (tmp_path / "evil.exe").exists()
    assert not list((tmp_path / "tools").glob(".tmp-*")) if (tmp_path / "tools").exists() else True

    good_zip = _zip_bytes({"ffmpeg-bin/ffmpeg.exe": b"binary"})
    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://downloads.example.test/good.zip").mock(
            return_value=httpx.Response(200, content=good_zip)
        )
        with pytest.raises(ValueError) as exc_info2:
            local_tools.install_managed_ffmpeg(
                settings,
                download_url="https://downloads.example.test/good.zip",
                expected_sha256="0" * 64,
            )
    assert "SHA256" in str(exc_info2.value) or "校验" in str(exc_info2.value)
    assert not list((tmp_path / "tools").glob(".tmp-*")) if (tmp_path / "tools").exists() else True


def test_install_and_remove_managed_ffmpeg_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import local_tools

    settings = _make_fake_settings(tmp_path)
    monkeypatch.setattr(local_tools, "_validate_download_url", lambda url: url)
    monkeypatch.setattr(
        local_tools,
        "_verify_ffmpeg_executable",
        lambda exe_path: "ffmpeg version 7.1-static",
    )

    exe_name = "ffmpeg.exe" if local_tools.sys.platform == "win32" else "ffmpeg"
    archive_bytes = _zip_bytes({f"ffmpeg-release/bin/{exe_name}": b"fake-ffmpeg-binary"})
    digest = hashlib.sha256(archive_bytes).hexdigest()

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.get("https://downloads.example.test/ffmpeg.zip").mock(
            return_value=httpx.Response(200, content=archive_bytes)
        )
        installed = local_tools.install_managed_ffmpeg(
            settings,
            download_url="https://downloads.example.test/ffmpeg.zip",
            expected_sha256=digest,
        )

    assert installed["available"] is True
    assert installed["source"] == "data_dir"
    assert installed["version"] == "ffmpeg version 7.1-static"
    assert (tmp_path / "tools" / "ffmpeg" / exe_name).is_file()
    assert (tmp_path / "tools" / "ffmpeg" / "tool-manifest.json").is_file()

    removed = local_tools.remove_managed_ffmpeg(settings)
    assert removed["removed"] is True
    assert not (tmp_path / "tools" / "ffmpeg").exists()


@pytest.mark.asyncio
async def test_system_runtime_exposes_desktop_mode_and_optional_capabilities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import config as app_config
    from app.routes import system_routes
    from app.services import local_maintenance, local_tools

    monkeypatch.setenv("TY_DESKTOP_MODE", "1")
    monkeypatch.setattr(app_config, "APP_PROFILE", "local")
    monkeypatch.setattr(system_routes, "is_bound_local_owner", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "app.infrastructure.database.local_search.search_status",
        AsyncMock(return_value=SimpleNamespace(mode="fts", reason=None)),
    )
    fake_settings = _make_fake_settings(tmp_path)
    monkeypatch.setattr("app.bootstrap.current_settings", lambda: fake_settings)
    monkeypatch.setattr(
        local_maintenance,
        "runtime_details",
        lambda settings: {
            "instance_id": "inst-1",
            "schema_version": "0006_reader_annotations",
            "runner": {"alive": True, "status": "idle", "current_task": None},
            "storage": {"data_dir": tmp_path.name},
        },
    )

    request = SimpleNamespace(app=SimpleNamespace(version="0.8.0"))
    payload = await system_routes.runtime(request, session=None, user=SimpleNamespace(id="u1"))

    assert payload["desktop_mode"] is True
    caps = payload["optional_capabilities"]
    for key in ("pdf_export", "docx_export", "ffmpeg", "tts", "local_ml"):
        assert key in caps, f"Missing capability key: {key}"

    backup_dir = tmp_path / "backups" / "backup-20261225-120000"
    backup_dir.mkdir(parents=True, exist_ok=True)
    summary = local_maintenance._summary(
        backup_dir,
        {
            "created_at": "2026-12-25T12:00:00Z",
            "files": [],
            "schema_version": "0006_reader_annotations",
            "pending_tasks": {},
        },
    )
    assert summary["desktop_restore_hint"] is not None
    assert "从备份恢复" in summary["desktop_restore_hint"]
    assert local_tools.collect_optional_capabilities(fake_settings)["ffmpeg"]["source"] in {
        "data_dir",
        "system",
        "static_ffmpeg",
        "none",
    }
