"""Unified export orchestration, safe path resolution and capability discovery."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import Book, BookChapter
from app.services.writing.exporter.docx_exporter import (
    ExportFormatUnavailableError,
    export_docx,
    is_docx_available,
)
from app.services.writing.exporter.epub_exporter import export_epub
from app.services.writing.exporter.markdown_exporter import (
    export_markdown_zip,
    safe_slug,
)
from app.services.writing.exporter.models import (
    EXPORT_FORMATS,
    CompiledBook,
    ExportOptions,
)
from app.services.writing.exporter.pdf_exporter import export_pdf
from app.services.writing.exporter.preprocessor import compile_book
from app.services.writing.snapshot_service import create_chapter_snapshot

_EXTENSIONS = {
    "markdown_zip": ".zip",
    "epub": ".epub",
    "pdf": ".pdf",
    "docx": ".docx",
}


class ExportCancelledError(RuntimeError):
    """Raised when the author cancels a running export."""


@dataclass(slots=True)
class ExportArtifact:
    export_format: str
    relative_path: str
    path: Path
    filename: str
    size_bytes: int


def is_pdf_available() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return True


def list_available_export_formats() -> list[str]:
    """Return the formats this installation can actually render right now."""
    if not config.WRITING_EXPORT_ENABLED:
        return []
    formats = ["markdown_zip", "epub"]
    if is_pdf_available():
        formats.append("pdf")
    if is_docx_available():
        formats.append("docx")
    return [value for value in EXPORT_FORMATS if value in formats]


def export_root() -> Path:
    return Path(config.WRITING_EXPORT_DIR).expanduser().resolve()


def book_export_dir(space_id: int, book_id: int) -> Path:
    return export_root() / str(int(space_id)) / str(int(book_id))


def resolve_safe_export_path(
    relative_path: str,
    *,
    space_id: int,
    book_id: int,
) -> Path:
    """Resolve an artifact path, refusing traversal, absolutes and other books."""
    raw_value = str(relative_path or "").strip()
    if not raw_value:
        raise ValueError("Export artifact path is empty")
    raw_path = Path(raw_value)
    if raw_path.is_absolute() or raw_value.startswith(("/", "\\")):
        raise PermissionError("Absolute export paths are not allowed")

    base = book_export_dir(space_id, book_id).resolve()
    candidate = (export_root() / raw_path).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise PermissionError(
            "Export artifact is outside this book's export directory"
        ) from exc
    if not candidate.is_file():
        raise PermissionError("Export artifact does not exist")
    return candidate


async def _dispatch(
    compiled: CompiledBook,
    export_format: str,
    target: Path,
    options: ExportOptions,
) -> None:
    if export_format == "markdown_zip":
        export_markdown_zip(compiled, target)
    elif export_format == "epub":
        export_epub(compiled, target)
    elif export_format == "pdf":
        await export_pdf(compiled, target, options)
    elif export_format == "docx":
        export_docx(compiled, target, options)
    else:
        raise ExportFormatUnavailableError(f"Unknown export format: {export_format}")


async def run_book_export(
    session: AsyncSession,
    *,
    book: Book,
    export_format: str,
    options: ExportOptions | None = None,
    user_id: Any = None,
    progress_callback: (
        Callable[[int, int, str | None], Awaitable[None]] | None
    ) = None,
    is_cancelled: Callable[[], Awaitable[bool]] | None = None,
) -> ExportArtifact:
    """Compile ``book`` and render one artifact into the isolated export tree."""
    export_options = options or ExportOptions()
    if export_format not in _EXTENSIONS:
        raise ExportFormatUnavailableError(f"Unknown export format: {export_format}")
    if not config.WRITING_EXPORT_ENABLED:
        raise ExportFormatUnavailableError("Book export is disabled")
    if export_format not in list_available_export_formats():
        raise ExportFormatUnavailableError(
            f"Export format {export_format!r} is not available on this host"
        )

    async def report(current: int, total: int, message: str | None) -> None:
        if progress_callback is not None:
            await progress_callback(current, total, message)

    async def check_cancelled() -> None:
        if is_cancelled is not None and await is_cancelled():
            raise ExportCancelledError("Export cancelled")

    await report(0, 3, "正在预编译书稿")
    await check_cancelled()
    compiled = await compile_book(session, book, export_options)
    await report(1, 3, "正在渲染导出文件")
    await check_cancelled()

    directory = book_export_dir(int(book.search_space_id), int(book.id))
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")
    filename = (
        f"{safe_slug(book.title, 'book')}-{int(book.id)}-{stamp}"
        f"{_EXTENSIONS[export_format]}"
    )
    target = directory / filename
    try:
        await _dispatch(compiled, export_format, target, export_options)
        if export_options.create_export_snapshot:
            for chapter in compiled.chapters:
                if chapter.chapter_id is None:
                    continue
                row = await session.get(BookChapter, int(chapter.chapter_id))
                if row is None:
                    continue
                await create_chapter_snapshot(
                    session,
                    row,
                    trigger="export",
                    label=f"导出版本 {export_format}",
                    created_by_id=user_id,
                )
            await session.commit()
    except Exception:
        target.unlink(missing_ok=True)
        raise
    await report(3, 3, "导出完成")

    size_bytes = target.stat().st_size
    relative_path = target.resolve().relative_to(export_root()).as_posix()
    return ExportArtifact(
        export_format=export_format,
        relative_path=relative_path,
        path=target,
        filename=filename,
        size_bytes=size_bytes,
    )


__all__ = [
    "ExportArtifact",
    "ExportCancelledError",
    "ExportFormatUnavailableError",
    "book_export_dir",
    "export_root",
    "is_pdf_available",
    "list_available_export_formats",
    "resolve_safe_export_path",
    "run_book_export",
]
