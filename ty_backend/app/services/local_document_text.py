"""Local-only document text selection and model-free chunking."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.db import Chunk, Document, DocumentType
from app.utils.blocknote_converter import convert_blocknote_to_markdown

LOCAL_CONTENT_SOURCE_KEY = "_local_content_source"
_PARAGRAPH_BREAK = re.compile(r"(?:\r?\n){2}")


def split_text(text: str, limit: int = 512) -> list[str]:
    """Split on paragraph, then line boundaries, then by characters.

    Break characters stay with the preceding part so joining all parts restores
    the input exactly. No tokenizer or embedding model is involved.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")
    if not text:
        return []

    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        paragraph_breaks = list(_PARAGRAPH_BREAK.finditer(window))
        if paragraph_breaks:
            cut = paragraph_breaks[-1].end()
        else:
            newline = window.rfind("\n")
            cut = newline + 1 if newline >= 0 else limit
        parts.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        parts.append(remaining)
    return parts


async def projection_text(document: Document, chunks: Sequence[Chunk]) -> str:
    """Return the complete searchable body for a Local document.

    Editor-authored content is authoritative even when empty. Imported copies
    created automatically from a file never override their persisted chunks or
    full source content. Legacy unmarked NOTE rows already follow the editor
    contract; unmarked FILE rows are treated as imports.
    """
    metadata = (
        document.document_metadata
        if isinstance(document.document_metadata, dict)
        else {}
    )
    source = metadata.get(LOCAL_CONTENT_SOURCE_KEY)
    blocknote = document.blocknote_document
    editor_content = source == "editor" or (
        source is None and document.document_type == DocumentType.NOTE
    )
    if editor_content and blocknote is not None:
        return await convert_blocknote_to_markdown(blocknote) or ""

    ordered = sorted(chunks, key=lambda chunk: (chunk.id is None, chunk.id or 0))
    from_chunks = "".join(chunk.content or "" for chunk in ordered)
    if from_chunks:
        return from_chunks

    return document.content or ""
