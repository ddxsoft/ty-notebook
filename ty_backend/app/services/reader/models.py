"""Normalized, storage-independent Reader data structures."""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ParsedBlock:
    block_type: str
    source_text: str
    locator: dict[str, Any] | None = None
    translatable: bool = True
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        self.content_hash = hashlib.sha256(self.source_text.encode("utf-8")).hexdigest()


@dataclass
class ParsedChapter:
    chapter_key: str
    title: str
    level: int
    parent_key: str | None = None
    locator: dict[str, Any] | None = None
    blocks: list[ParsedBlock] = field(default_factory=list)


@dataclass
class ParsedBook:
    title: str
    kind: str
    format: str
    source_lang: str = "auto"
    author: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    chapters: list[ParsedChapter] = field(default_factory=list)


def _is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return (
        0x3400 <= codepoint <= 0x4DBF
        or 0x4E00 <= codepoint <= 0x9FFF
        or 0xF900 <= codepoint <= 0xFAFF
        or 0x20000 <= codepoint <= 0x2FA1F
    )


def detect_source_lang(text: str) -> str:
    """Detect zh/en/auto using the ratio of CJK to Latin letters."""

    cjk = 0
    latin = 0
    for character in text or "":
        if _is_cjk(character):
            cjk += 1
        elif character.isalpha():
            try:
                if "LATIN" in unicodedata.name(character):
                    latin += 1
            except ValueError:
                continue
    total = cjk + latin
    if total == 0:
        return "auto"
    if cjk / total >= 0.2:
        return "zh"
    if latin > cjk:
        return "en"
    return "auto"
