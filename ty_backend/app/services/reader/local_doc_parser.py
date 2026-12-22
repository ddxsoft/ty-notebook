"""Restore a local historical Document's full text from BlockNote or Chunks."""

from __future__ import annotations

import re
from typing import Any

from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import ParsedBook

_LIST_TYPES = {"bulletListItem", "numberedListItem", "checkListItem"}
_MAX_OVERLAP_CHARS = 4096


def _unwrap_blocks(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        return [block for block in document if isinstance(block, dict)]
    if isinstance(document, dict):
        if isinstance(document.get("type"), str):
            return [document]
        for key in ("blocks", "content", "document"):
            candidate = document.get(key)
            if isinstance(candidate, list):
                return [block for block in candidate if isinstance(block, dict)]
            if isinstance(candidate, dict):
                return _unwrap_blocks(candidate)
    return []


def _style_text(text: str, styles: dict[str, Any]) -> str:
    if not text:
        return ""
    if styles.get("code"):
        text = f"`{text}`"
    if styles.get("bold"):
        text = f"**{text}**"
    if styles.get("italic"):
        text = f"*{text}*"
    if styles.get("strikethrough"):
        text = f"~~{text}~~"
    return text


def _inline_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        node_type = content.get("type")
        if node_type in {"hardBreak", "lineBreak"}:
            return "\n"
        if node_type == "link":
            label = _inline_text(content.get("content"))
            href = content.get("href") or (content.get("props") or {}).get("href")
            return f"[{label}]({href})" if href else label
        if node_type == "image":
            props = content.get("props") or {}
            alt = content.get("alt") or props.get("alt") or props.get("name") or "image"
            return f"![{alt}]({props.get('url') or ''})"
        text = content.get("text")
        if text is None:
            text = _inline_text(content.get("content"))
        styles = content.get("styles") or {}
        return _style_text(str(text), styles if isinstance(styles, dict) else {})
    if isinstance(content, list):
        return "".join(_inline_text(item) for item in content)
    return str(content)


def _render_table(block: dict[str, Any]) -> str | None:
    content = block.get("content")
    if not isinstance(content, dict):
        return None
    rows = content.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    rendered_rows: list[list[str]] = []
    for row in rows:
        cells = row.get("cells") if isinstance(row, dict) else None
        if not isinstance(cells, list):
            return None
        rendered_cells = []
        for cell in cells:
            if isinstance(cell, dict) and "content" in cell:
                text = _inline_text(cell.get("content"))
            else:
                text = _inline_text(cell)
            rendered_cells.append(text.replace("|", "\\|").replace("\n", " ").strip())
        if rendered_cells:
            rendered_rows.append(rendered_cells)
    if not rendered_rows:
        return None
    width = max(len(row) for row in rendered_rows)
    normalized = [row + [""] * (width - len(row)) for row in rendered_rows]
    lines = ["| " + " | ".join(normalized[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    lines.extend("| " + " | ".join(row) + " |" for row in normalized[1:])
    return "\n".join(lines)


def _render_block(block: dict[str, Any], depth: int = 0) -> list[str]:
    block_type = str(block.get("type") or "paragraph")
    props = block.get("props") if isinstance(block.get("props"), dict) else {}
    children = block.get("children") if isinstance(block.get("children"), list) else []
    indent = "  " * depth
    lines: list[str] = []

    if block_type == "table":
        table = _render_table(block)
        if table:
            lines.extend(table.split("\n"))
        return lines

    text = _inline_text(block.get("content"))
    if block_type == "heading":
        try:
            level = int(props.get("level", block.get("level", 1)))
        except (TypeError, ValueError):
            level = 1
        level = max(1, min(6, level))
        lines.append(f"{indent}{'#' * level} {text.strip()}")
    elif block_type == "codeBlock":
        code = text.rstrip("\n")
        language = str(props.get("language") or props.get("languageName") or "").strip()
        longest_run = max((len(match) for match in re.findall(r"`+", code)), default=0)
        fence = "`" * max(3, longest_run + 1)
        lines.append(f"{indent}{fence}{language}")
        lines.extend(f"{indent}{code_line}" for code_line in code.split("\n"))
        lines.append(f"{indent}{fence}")
        return lines
    elif block_type == "bulletListItem":
        lines.append(f"{indent}- {text.strip()}")
    elif block_type == "numberedListItem":
        lines.append(f"{indent}1. {text.strip()}")
    elif block_type == "checkListItem":
        checked = bool(props.get("checked"))
        lines.append(f"{indent}- [{'x' if checked else ' '}] {text.strip()}")
    elif block_type == "quote":
        quote_text = text.strip() or ""
        lines.extend(f"{indent}> {part}" for part in quote_text.split("\n") or [""])
    else:
        if text.strip():
            lines.append(f"{indent}{text.strip()}")

    for child in children:
        if isinstance(child, dict):
            child_depth = depth + 1 if block_type in _LIST_TYPES else depth
            lines.extend(_render_block(child, child_depth))
    return lines


def blocknote_to_markdown(document: Any) -> str:
    """Convert the BlockNote subset persisted by ty-notebook into Markdown."""

    blocks = _unwrap_blocks(document)
    rendered: list[str] = []
    previous_type: str | None = None
    for block in blocks:
        lines = _render_block(block)
        if not lines:
            continue
        chunk = "\n".join(lines)
        block_type = str(block.get("type") or "paragraph")
        separator = (
            "\n"
            if previous_type in _LIST_TYPES and block_type in _LIST_TYPES
            else "\n\n"
        )
        if rendered:
            rendered.append(separator)
        rendered.append(chunk)
        previous_type = block_type
    return "".join(rendered).strip()


def _merge_chunk_texts(chunks: list[Any]) -> str:
    ordered = sorted(
        chunks,
        key=lambda chunk: (
            getattr(chunk, "id", 0) is None,
            getattr(chunk, "id", 0) or 0,
        ),
    )
    merged = ""
    for chunk in ordered:
        content = getattr(chunk, "content", None) or ""
        if not content:
            continue
        if not merged:
            merged = content
            continue
        max_overlap = min(len(merged), len(content), _MAX_OVERLAP_CHARS)
        overlap = 0
        for size in range(max_overlap, 0, -1):
            if merged.endswith(content[:size]):
                overlap = size
                break
        if overlap:
            merged += content[overlap:]
        else:
            separator = (
                "" if merged.endswith("\n") or content.startswith("\n") else "\n\n"
            )
            merged += separator + content
    return merged


def parse_local_document(document: Any) -> ParsedBook:
    """Parse a local Document, never using its summary ``content`` as full text."""

    title = str(getattr(document, "title", None) or "Untitled")
    metadata: dict[str, Any] = {}
    document_id = getattr(document, "id", None)
    if document_id is not None:
        metadata["source_document_id"] = document_id

    blocknote = getattr(document, "blocknote_document", None)
    markdown = blocknote_to_markdown(blocknote) if blocknote else ""
    if not markdown.strip():
        chunks = list(getattr(document, "chunks", None) or [])
        markdown = _merge_chunk_texts(chunks)
    if not markdown.strip():
        raise ValueError(
            "Local document has neither BlockNote full text nor ordered chunks"
        )

    return parse_markdown(
        markdown,
        title=title,
        kind="article",
        format="markdown",
        metadata=metadata,
    )


parse_local_doc = parse_local_document
