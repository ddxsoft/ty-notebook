"""Lossless placeholder extraction for formulas, code spans, and link targets."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class ProtectedText:
    masked: str
    mapping: list[str] = field(default_factory=list)


_CURRENCY_LIKE_RE = re.compile(r"^[\d\s,.\-\u2013\u2014]+$")
_LINK_TARGET_RE = re.compile(r"\]\([^)\n]+\)")


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _looks_like_currency(content: str) -> bool:
    stripped = content.strip()
    if not stripped:
        return True
    if not any(char.isdigit() for char in stripped):
        return False
    if any(char in stripped for char in r"\^_{}=<>+*/|"):
        return False
    return bool(_CURRENCY_LIKE_RE.fullmatch(stripped))


class PlaceholderProtector:
    """Mask protected Markdown fragments using LLM or XML placeholder syntax."""

    def __init__(self, mode: str = "llm") -> None:
        if mode not in {"llm", "xml"}:
            raise ValueError("placeholder mode must be 'llm' or 'xml'")
        self.mode = mode

    def _token(self, index: int) -> str:
        if self.mode == "xml":
            return f'<x id="{index}"/>'
        return f"[[PH_{index}]]"

    def _find_inline_math_end(self, text: str, start: int) -> int | None:
        """Return the closing ``$`` index, applying Pandoc-style currency guards."""
        length = len(text)
        if start + 1 >= length or text[start + 1] in "$ \t\r\n":
            return None
        cursor = start + 1
        while cursor < length:
            char = text[cursor]
            if char == "\n":
                return None
            if char == "\\":
                cursor += 2
                continue
            if char == "$":
                previous_is_space = text[cursor - 1].isspace()
                next_is_digit = cursor + 1 < length and text[cursor + 1].isdigit()
                if not previous_is_space and not next_is_digit:
                    content = text[start + 1 : cursor]
                    if _looks_like_currency(content):
                        return None
                    if content:
                        return cursor
            cursor += 1
        return None

    def protect(self, text: str) -> ProtectedText:
        mapping: list[str] = []
        output: list[str] = []
        cursor = 0
        length = len(text)

        def mask(original: str) -> None:
            index = len(mapping)
            mapping.append(original)
            output.append(self._token(index))

        while cursor < length:
            char = text[cursor]
            if char == "\\" and cursor + 1 < length:
                output.append(text[cursor : cursor + 2])
                cursor += 2
                continue

            # 1) Block math: $$...$$
            if text.startswith("$$", cursor) and not _is_escaped(text, cursor):
                end = text.find("$$", cursor + 2)
                if end != -1 and end > cursor + 2:
                    mask(text[cursor : end + 2])
                    cursor = end + 2
                    continue

            # 2) Inline math: $...$, with currency heuristics.
            if char == "$" and not _is_escaped(text, cursor):
                end = self._find_inline_math_end(text, cursor)
                if end is not None:
                    mask(text[cursor : end + 1])
                    cursor = end + 1
                    continue

            # 3) Inline code: `...` (also supports multi-backtick fences).
            if char == "`" and not _is_escaped(text, cursor):
                run_end = cursor
                while run_end < length and text[run_end] == "`":
                    run_end += 1
                fence = text[cursor:run_end]
                end = text.find(fence, run_end)
                if end != -1:
                    mask(text[cursor : end + len(fence)])
                    cursor = end + len(fence)
                    continue

            # 4) Markdown link destination, leaving the label translatable.
            if char == "]" and cursor + 1 < length and text[cursor + 1] == "(":
                match = _LINK_TARGET_RE.match(text, cursor)
                if match:
                    mask(match.group(0))
                    cursor = match.end()
                    continue

            output.append(char)
            cursor += 1

        return ProtectedText(masked="".join(output), mapping=mapping)

    def restore(self, translated: str, mapping: list[str]) -> tuple[str, list[str]]:
        """Restore protected fragments and return any placeholders the model lost."""
        restored = translated or ""
        missing: list[str] = []
        for index, original in enumerate(mapping):
            if self.mode == "xml":
                token = self._token(index)
                pattern = re.compile(rf"<x\s+id\s*=\s*[\"']{index}[\"']\s*/>")
                if pattern.search(restored):
                    restored = pattern.sub(
                        lambda _match, value=original: value, restored
                    )
                else:
                    missing.append(token)
            else:
                token = self._token(index)
                if token in restored:
                    restored = restored.replace(token, original)
                else:
                    missing.append(token)
        return restored, missing
