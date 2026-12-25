"""T1.2 tests: offline PDF export system browser detection and fallback."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.writing.exporter.models import (
    CompiledBook,
    CompiledChapter,
    ExportOptions,
)


def _sample_book() -> CompiledBook:
    return CompiledBook(
        book_id=1,
        title="测试书籍",
        subtitle=None,
        author="太一",
        language="zh-CN",
        book_type="nonfiction",
        options=ExportOptions(),
        chapters=[
            CompiledChapter(
                chapter_id=1,
                chapter_key="ch-1",
                parent_key=None,
                node_kind="chapter",
                level=1,
                order_index=0,
                title="第一章",
                status="draft",
                number_label="第 1 章",
                content_md="正文内容。",
                word_count=5,
            )
        ],
        citations=[],
    )


def test_resolve_prefers_explicit_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.writing.exporter.pdf_exporter import resolve_pdf_browser_target

    fake_browser = tmp_path / "custom-edge.exe"
    fake_browser.write_bytes(b"binary")
    monkeypatch.setenv("TY_PDF_BROWSER_PATH", str(fake_browser))
    monkeypatch.delenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", raising=False)

    target = resolve_pdf_browser_target()
    assert target is not None
    assert target.provider == "env"
    assert target.executable_path == str(fake_browser)


def test_resolve_detects_system_browser_windows_and_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.writing.exporter import pdf_exporter

    monkeypatch.delenv("TY_PDF_BROWSER_PATH", raising=False)
    monkeypatch.delenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", raising=False)

    edge_exe = tmp_path / "msedge.exe"
    chrome_exe = tmp_path / "chrome.exe"
    edge_exe.write_bytes(b"edge")
    chrome_exe.write_bytes(b"chrome")

    monkeypatch.setattr(
        pdf_exporter,
        "_system_browser_candidates",
        lambda platform_name=None: [("edge", str(edge_exe)), ("chrome", str(chrome_exe))],
    )
    monkeypatch.setattr(pdf_exporter, "_playwright_bundled_executable", lambda: None)

    target = pdf_exporter.resolve_pdf_browser_target()
    assert target is not None
    assert target.provider == "edge"
    assert target.executable_path == str(edge_exe)

    edge_exe.unlink()
    target_chrome = pdf_exporter.resolve_pdf_browser_target()
    assert target_chrome is not None
    assert target_chrome.provider == "chrome"
    assert target_chrome.executable_path == str(chrome_exe)


def test_resolve_falls_back_to_playwright_bundled_when_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.writing.exporter import pdf_exporter

    monkeypatch.delenv("TY_PDF_BROWSER_PATH", raising=False)
    monkeypatch.delenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH", raising=False)
    monkeypatch.setattr(pdf_exporter, "_system_browser_candidates", lambda platform_name=None: [])

    bundled = tmp_path / "chromium.exe"
    bundled.write_bytes(b"playwright-chromium")
    monkeypatch.setattr(
        pdf_exporter, "_playwright_bundled_executable", lambda: str(bundled)
    )

    target = pdf_exporter.resolve_pdf_browser_target()
    assert target is not None
    assert target.provider == "playwright"
    assert target.executable_path == str(bundled)


@pytest.mark.asyncio
async def test_export_pdf_raises_chinese_guidance_when_no_browser_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.writing.exporter import pdf_exporter

    monkeypatch.setattr(pdf_exporter, "resolve_pdf_browser_target", lambda: None)

    with pytest.raises(RuntimeError) as exc_info:
        await pdf_exporter.export_pdf(_sample_book(), tmp_path / "out.pdf")

    msg = str(exc_info.value)
    assert "Edge" in msg
    assert "Chrome" in msg
    assert "EPUB" in msg


@pytest.mark.asyncio
async def test_export_pdf_passes_executable_path_and_keeps_ssrf_route_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.writing.exporter import pdf_exporter

    fake_exe = str(tmp_path / "msedge.exe")
    monkeypatch.setattr(
        pdf_exporter,
        "resolve_pdf_browser_target",
        lambda: pdf_exporter.PdfBrowserTarget(provider="edge", executable_path=fake_exe),
    )

    launch_calls: list[dict] = []
    route_calls: list[tuple] = []

    fake_page = SimpleNamespace(
        route=AsyncMock(side_effect=lambda pattern, handler: route_calls.append((pattern, handler))),
        set_content=AsyncMock(),
        pdf=AsyncMock(),
    )
    fake_context = SimpleNamespace(
        new_page=AsyncMock(return_value=fake_page),
        close=AsyncMock(),
    )
    fake_browser = SimpleNamespace(
        new_context=AsyncMock(return_value=fake_context),
        close=AsyncMock(),
    )

    async def _fake_launch(**kwargs):
        launch_calls.append(kwargs)
        return fake_browser

    fake_playwright = SimpleNamespace(
        chromium=SimpleNamespace(launch=_fake_launch),
        stop=AsyncMock(),
    )
    monkeypatch.setattr(
        pdf_exporter,
        "async_playwright",
        lambda: SimpleNamespace(start=AsyncMock(return_value=fake_playwright)),
    )

    out_pdf = tmp_path / "book.pdf"
    result = await pdf_exporter.export_pdf(_sample_book(), out_pdf)

    assert result == out_pdf
    assert launch_calls == [{"executable_path": fake_exe}]
    assert route_calls == [("**/*", pdf_exporter._guard_route)]
