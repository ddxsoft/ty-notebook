"""中英混合字数统计与正文哈希工具。

中文按汉字计数、英文/数字按词元计数,并在统计前剥离 Markdown 噪音
(代码围栏标记、链接目标 URL、自动链接、HTML 注释),避免长 URL 或
围栏反引号被算进正文字数。
"""

from __future__ import annotations

import hashlib
import re

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+(?:[-'][A-Za-z0-9_]+)*")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_LINE_RE = re.compile(r"^[ \t]*(?:```|~~~)[^\n]*$", re.MULTILINE)
_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
_AUTOLINK_RE = re.compile(r"<(?:https?|mailto|ftp):[^>\s]*>", re.IGNORECASE)


def strip_markdown_noise(markdown: str) -> str:
    """Remove fenced-code markers, link targets, autolinks and HTML comments."""
    text = _HTML_COMMENT_RE.sub("", markdown or "")
    text = _FENCE_LINE_RE.sub("", text)
    text = _LINK_TARGET_RE.sub("]", text)
    return _AUTOLINK_RE.sub("", text)


def count_book_words(markdown: str | None) -> int:
    """Count CJK characters plus non-CJK word tokens in mixed Markdown text."""
    if not markdown:
        return 0
    text = strip_markdown_noise(markdown)
    cjk_count = len(_CJK_RE.findall(text))
    word_count = len(_WORD_RE.findall(_CJK_RE.sub(" ", text)))
    return cjk_count + word_count


def compute_content_hash(content_md: str | None) -> str:
    """Stable SHA-256 of the chapter body (used for cheap change detection)."""
    return hashlib.sha256((content_md or "").encode("utf-8")).hexdigest()
