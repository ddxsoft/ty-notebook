"""Book export pipeline (v0.4.0 M4).

``compile_book`` produces one :class:`CompiledBook` snapshot that every format
renderer consumes, keeping numbering, typography and citations consistent
across Markdown/Quarto, EPUB, PDF and DOCX outputs.
"""

from app.services.writing.exporter.models import (
    EXPORT_FORMATS,
    PDF_PAGE_SIZES,
    CompiledBook,
    CompiledChapter,
    CompiledCitation,
    ExportOptions,
)
from app.services.writing.exporter.preprocessor import (
    compile_book,
    normalize_typography,
)

__all__ = [
    "EXPORT_FORMATS",
    "PDF_PAGE_SIZES",
    "CompiledBook",
    "CompiledChapter",
    "CompiledCitation",
    "ExportOptions",
    "compile_book",
    "normalize_typography",
]
