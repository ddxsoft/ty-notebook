import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^[-*+]\s+(.*)$")
_NUMBERED_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})\s*(\S*)?\s*$")
_QUOTE_RE = re.compile(r"^>\s?(.*)$")


def _make_text_content(text: str) -> list[dict[str, Any]]:
    if not text:
        return []
    return [{"type": "text", "text": text, "styles": {}}]


def _make_block(
    block_type: str,
    text: str,
    *,
    props: dict[str, Any] | None = None,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": block_type,
        "content": _make_text_content(text),
        "children": children if children is not None else [],
    }
    if props:
        block["props"] = props
    return block


def _markdown_to_blocks(markdown: str) -> list[dict[str, Any]]:
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict[str, Any]] = []
    paragraph_lines: list[str] = []
    quote_lines: list[str] = []

    def flush_paragraph() -> None:
        if paragraph_lines:
            text = "\n".join(paragraph_lines).strip()
            if text:
                blocks.append(_make_block("paragraph", text))
            paragraph_lines.clear()

    def flush_quote() -> None:
        if quote_lines:
            text = "\n".join(quote_lines).strip()
            if text:
                blocks.append(_make_block("quote", text))
            quote_lines.clear()

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        stripped = line.strip()

        fence_match = _FENCE_RE.match(stripped)
        if fence_match:
            flush_paragraph()
            flush_quote()
            fence_marker = fence_match.group(1)
            language = (fence_match.group(2) or "").strip()
            code_lines: list[str] = []
            i += 1
            while i < total:
                if lines[i].strip().startswith(fence_marker[0] * len(fence_marker)):
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            props = {"language": language} if language else {}
            blocks.append(_make_block("codeBlock", "\n".join(code_lines), props=props))
            continue

        if not stripped:
            flush_paragraph()
            flush_quote()
            i += 1
            continue

        quote_match = _QUOTE_RE.match(line.lstrip())
        if quote_match:
            flush_paragraph()
            quote_lines.append(quote_match.group(1))
            i += 1
            continue
        else:
            flush_quote()

        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            flush_paragraph()
            level = min(len(heading_match.group(1)), 3)
            heading_text = heading_match.group(2).strip()
            blocks.append(_make_block("heading", heading_text, props={"level": level}))
            i += 1
            continue

        bullet_match = _BULLET_RE.match(line.lstrip())
        if bullet_match:
            flush_paragraph()
            blocks.append(_make_block("bulletListItem", bullet_match.group(1).strip()))
            i += 1
            continue

        numbered_match = _NUMBERED_RE.match(line.lstrip())
        if numbered_match:
            flush_paragraph()
            blocks.append(
                _make_block("numberedListItem", numbered_match.group(1).strip())
            )
            i += 1
            continue

        paragraph_lines.append(line)
        i += 1

    flush_paragraph()
    flush_quote()
    return blocks


def _inline_content_to_markdown(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content_type = content.get("type")
        if content_type == "tableContent":
            rows = content.get("rows")
            if isinstance(rows, list):
                md_rows: list[str] = []
                for idx, row in enumerate(rows):
                    cells = row.get("cells") if isinstance(row, dict) else None
                    if not isinstance(cells, list):
                        continue
                    cell_texts = [
                        _inline_content_to_markdown(cell).replace("\n", " ").strip()
                        for cell in cells
                    ]
                    md_rows.append("| " + " | ".join(cell_texts) + " |")
                    if idx == 0:
                        md_rows.append(
                            "| " + " | ".join(["---"] * len(cell_texts)) + " |"
                        )
                return "\n".join(md_rows)
        if content_type == "link":
            href = content.get("href", "")
            label = _inline_content_to_markdown(content.get("content", ""))
            return f"[{label}]({href})" if href else label
        if "text" in content and isinstance(content["text"], str):
            text = content["text"]
            styles = content.get("styles")
            if isinstance(styles, dict) and text:
                if styles.get("code"):
                    text = f"`{text}`"
                if styles.get("bold"):
                    text = f"**{text}**"
                if styles.get("italic"):
                    text = f"*{text}*"
                if styles.get("strike"):
                    text = f"~~{text}~~"
            return text
        if "content" in content:
            return _inline_content_to_markdown(content["content"])
        return ""
    if isinstance(content, list):
        return "".join(_inline_content_to_markdown(item) for item in content)
    return ""


def _block_to_markdown(block: dict[str, Any], indent: int = 0) -> str:
    block_type = block.get("type", "paragraph")
    props = block.get("props") if isinstance(block.get("props"), dict) else {}
    text = _inline_content_to_markdown(block.get("content", "")).strip()
    prefix = "  " * indent

    if block_type == "heading":
        raw_level = props.get("level", 1)
        level = raw_level if isinstance(raw_level, int) and 1 <= raw_level <= 6 else 1
        line = f"{'#' * level} {text}" if text else ""
    elif block_type == "bulletListItem":
        line = f"{prefix}- {text}" if text else ""
    elif block_type == "numberedListItem":
        line = f"{prefix}1. {text}" if text else ""
    elif block_type == "checkListItem":
        checked = "x" if props.get("checked") else " "
        line = f"{prefix}- [{checked}] {text}" if text else ""
    elif block_type == "codeBlock":
        language = str(props.get("language") or "").strip()
        raw_code = _inline_content_to_markdown(block.get("content", ""))
        line = f"```{language}\n{raw_code}\n```"
    elif block_type == "quote":
        line = "\n".join(f"> {part}" for part in text.splitlines()) if text else ""
    else:
        line = f"{prefix}{text}" if text and indent > 0 else text

    children = block.get("children")
    child_parts: list[str] = []
    if isinstance(children, list):
        for child in children:
            if isinstance(child, dict):
                rendered = _block_to_markdown(child, indent=indent + 1)
                if rendered:
                    child_parts.append(rendered)

    if line and child_parts:
        return "\n".join([line, *child_parts])
    if child_parts:
        return "\n".join(child_parts)
    return line


async def convert_markdown_to_blocknote(markdown: str) -> list[dict[str, Any]] | None:
    """
    Convert markdown to BlockNote JSON blocks locally in Python.

    Args:
        markdown: Markdown string to convert

    Returns:
        List of BlockNote blocks, or None if markdown is empty
    """
    if not markdown or not markdown.strip():
        logger.warning("Empty markdown provided for conversion")
        return None

    blocks = _markdown_to_blocks(markdown)
    if not blocks:
        return [_make_block("paragraph", markdown.strip())]

    logger.info(
        f"Converted markdown to BlockNote locally ({len(markdown)} chars -> {len(blocks)} blocks)"
    )
    return blocks


async def convert_blocknote_to_markdown(
    blocknote_document: dict[str, Any] | list[dict[str, Any]],
) -> str | None:
    """
    Convert BlockNote JSON to markdown locally in Python.

    Args:
        blocknote_document: BlockNote document as list of blocks or dict

    Returns:
        Markdown string, or None if conversion yields empty output
    """
    if not blocknote_document:
        logger.warning("Empty BlockNote document provided for conversion")
        return None

    blocks: list[dict[str, Any]]
    if isinstance(blocknote_document, list):
        blocks = [b for b in blocknote_document if isinstance(b, dict)]
    elif isinstance(blocknote_document, dict):
        nested = blocknote_document.get("blocks") or blocknote_document.get("content")
        if isinstance(nested, list):
            blocks = [b for b in nested if isinstance(b, dict)]
        else:
            blocks = [blocknote_document]
    else:
        return None

    rendered_blocks: list[str] = []
    for block in blocks:
        rendered = _block_to_markdown(block)
        if rendered:
            rendered_blocks.append(rendered)

    markdown = "\n\n".join(rendered_blocks).strip()
    if not markdown:
        logger.warning("BlockNote document produced empty markdown")
        return None

    logger.info(f"Converted BlockNote to markdown locally ({len(markdown)} chars)")
    return markdown
