"""EPUB parsing with native multi-level TOC extraction for the Reader Layer."""

from __future__ import annotations

import logging
import posixpath
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from ebooklib import ITEM_DOCUMENT, epub
from markdownify import markdownify as html_to_markdown

from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import (
    ParsedBlock,
    ParsedBook,
    ParsedChapter,
    detect_source_lang,
)

logger = logging.getLogger(__name__)


def _metadata_value(book: epub.EpubBook, namespace: str, name: str) -> str | None:
    try:
        entries = book.get_metadata(namespace, name)
    except Exception:
        return None
    for entry in entries or []:
        value = entry[0] if isinstance(entry, tuple | list) and entry else entry
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalize_href(href: Any) -> str | None:
    if not isinstance(href, str) or not href.strip():
        return None
    path = unquote(urlsplit(href.strip()).path).replace("\\", "/")
    if not path:
        return None
    normalized = posixpath.normpath(path.lstrip("/"))
    if normalized in {"", "."}:
        return None
    return normalized


def _expand_toc(
    nodes: Any,
    *,
    level: int,
    parent_key: str | None,
    entries: list[dict[str, Any]],
) -> None:
    if nodes is None:
        return
    if isinstance(nodes, epub.Link | epub.Section):
        nodes = [nodes]
    if not isinstance(nodes, list | tuple):
        return

    def add_entry(title: str, href: Any) -> str:
        key = f"toc-{len(entries) + 1}"
        entries.append(
            {
                "key": key,
                "title": title.strip() or f"Section {len(entries) + 1}",
                "level": level,
                "parent_key": parent_key,
                "href": _normalize_href(href),
            }
        )
        return key

    for node in nodes:
        if (
            isinstance(node, tuple)
            and len(node) == 2
            and isinstance(node[1], list | tuple)
        ):
            head, children = node
            if isinstance(head, epub.Section):
                key = add_entry(
                    str(getattr(head, "title", "") or ""), getattr(head, "href", None)
                )
                _expand_toc(children, level=level + 1, parent_key=key, entries=entries)
                continue
            if isinstance(head, epub.Link):
                key = add_entry(
                    str(getattr(head, "title", "") or ""), getattr(head, "href", None)
                )
                _expand_toc(children, level=level + 1, parent_key=key, entries=entries)
                continue
            _expand_toc(node, level=level, parent_key=parent_key, entries=entries)
            continue
        if isinstance(node, epub.Link):
            add_entry(
                str(getattr(node, "title", "") or ""), getattr(node, "href", None)
            )
        elif isinstance(node, epub.Section):
            key = add_entry(
                str(getattr(node, "title", "") or ""), getattr(node, "href", None)
            )
            _expand_toc(
                getattr(node, "children", None),
                level=level + 1,
                parent_key=key,
                entries=entries,
            )
        elif isinstance(node, list | tuple):
            _expand_toc(node, level=level, parent_key=parent_key, entries=entries)


def _document_title(markdown: str) -> str | None:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            candidate = stripped[2:].strip()
            if candidate:
                return candidate
    return None


def _is_navigation_item(item: Any) -> bool:
    if isinstance(item, epub.EpubNav):
        return True
    item_id = getattr(item, "id", None) or ""
    name = (getattr(item, "file_name", None) or "").lower()
    return (
        item_id in {"nav", "toc"}
        or name.endswith("nav.xhtml")
        or name.endswith("toc.xhtml")
    )


def _spine_items(book: epub.EpubBook) -> list[Any]:
    by_id = {item.get_id(): item for item in book.get_items()}
    ordered: list[Any] = []
    for entry in getattr(book, "spine", None) or []:
        idref = entry[0] if isinstance(entry, tuple | list) and entry else entry
        idref = getattr(idref, "idref", idref)
        item = by_id.get(idref) if isinstance(idref, str) else None
        if (
            item is not None
            and item.get_type() == ITEM_DOCUMENT
            and not _is_navigation_item(item)
        ):
            ordered.append(item)
    if not ordered:
        ordered = [
            item
            for item in book.get_items_of_type(ITEM_DOCUMENT)
            if not _is_navigation_item(item)
        ]
    return ordered


def _extract_document_blocks(item: Any, href: str) -> list[ParsedBlock]:
    raw = item.get_content()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    soup = BeautifulSoup(str(raw or ""), "html.parser")
    for tag in soup(["script", "style", "nav", "head"]):
        tag.decompose()
    body = soup.body or soup
    markdown = html_to_markdown(str(body), heading_style="ATX", bullets="-")
    if not markdown.strip():
        return []
    parsed = parse_markdown(markdown, title="")
    blocks: list[ParsedBlock] = []
    for chapter in parsed.chapters:
        for block in chapter.blocks:
            locator = dict(block.locator or {})
            locator["spine_href"] = href
            blocks.append(
                ParsedBlock(
                    block_type=block.block_type,
                    source_text=block.source_text,
                    locator=locator,
                    translatable=block.translatable,
                )
            )
    return blocks


def parse_epub(file_path: str | Path) -> ParsedBook:
    """Parse an EPUB file into a normalized book with its native nested TOC."""

    path = Path(file_path)
    book = epub.read_epub(str(path))
    title = _metadata_value(book, "DC", "title") or path.stem
    author = _metadata_value(book, "DC", "creator")
    language = _metadata_value(book, "DC", "language")

    entries: list[dict[str, Any]] = []
    _expand_toc(book.toc or [], level=1, parent_key=None, entries=entries)
    chapters: list[ParsedChapter] = []
    entry_chapter: dict[str, ParsedChapter] = {}
    href_to_key: dict[str, str] = {}
    for entry in entries:
        chapter = ParsedChapter(
            chapter_key=entry["key"],
            title=entry["title"],
            level=entry["level"],
            parent_key=entry["parent_key"],
            locator={"spine_href": entry["href"]} if entry["href"] else None,
            blocks=[],
        )
        chapters.append(chapter)
        entry_chapter[chapter.chapter_key] = chapter
        if entry["href"] and entry["href"] not in href_to_key:
            href_to_key[entry["href"]] = chapter.chapter_key

    for position, item in enumerate(_spine_items(book), start=1):
        href = _normalize_href(item.get_name()) or f"spine-{position}"
        chapter = entry_chapter.get(href_to_key.get(href, ""))
        blocks = _extract_document_blocks(item, href)
        if chapter is None:
            derived_title = (
                _document_title("\n".join(block.source_text for block in blocks))
                or str(getattr(item, "title", "") or "").strip()
                or (f"Chapter {position}" if blocks else None)
            )
            if derived_title is None:
                continue
            chapter = ParsedChapter(
                chapter_key=f"spine-{position:02d}",
                title=derived_title,
                level=1,
                parent_key=None,
                locator={"spine_href": href},
                blocks=[],
            )
            chapters.append(chapter)
            entry_chapter[chapter.chapter_key] = chapter
            href_to_key[href] = chapter.chapter_key
        chapter.blocks.extend(blocks)
        if blocks and chapter.locator is not None:
            chapter.locator["spine_href"] = href

    # Drop non-linked TOC containers that have neither content nor children.
    referenced_parents = {
        chapter.parent_key for chapter in chapters if chapter.parent_key is not None
    }
    chapters = [
        chapter
        for chapter in chapters
        if chapter.blocks
        or chapter.chapter_key in referenced_parents
        or chapter.locator is not None
    ]

    all_text = "\n".join(
        block.source_text for chapter in chapters for block in chapter.blocks
    )
    detected = detect_source_lang(all_text)
    if detected == "auto" and language:
        language_code = language.lower().replace("_", "-")
        if language_code.startswith("zh"):
            detected = "zh"
        elif language_code.startswith("en"):
            detected = "en"

    metadata: dict[str, Any] = {"spine_count": len(_spine_items(book))}
    if language:
        metadata["epub_language"] = language
    logger.debug(
        "Parsed EPUB %s: %d chapters, %d blocks",
        path.name,
        len(chapters),
        sum(len(chapter.blocks) for chapter in chapters),
    )
    return ParsedBook(
        title=title,
        kind="book",
        format="epub",
        source_lang=detected,
        author=author,
        metadata=metadata,
        chapters=chapters,
    )
