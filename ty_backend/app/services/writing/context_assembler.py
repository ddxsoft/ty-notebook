"""分层 Token 预算的书稿上下文组装器(M2-2)。

为长篇写作提供「最小充分上下文」:按固定锚点 / 当前章蓝图 / 前 2 章滚动摘要 /
按需真相库与两级术语 / 绑定素材 五层装配,并在总预算内按 15/20/15/25/25 配比
逐层下传预算。固定锚点层永不因预算被裁剪;其余层允许向下游顺延未用预算,
超预算时优先截断长素材与低相关实体,从而在 8k 级模型窗口下依然稳定可写。

设计要点:
- Token 估算不依赖外部 tokenizer(中文约 0.7、英文词约 1.3,向上取整);
- 实体优先级 ``is_always_inject`` > 显式绑定 ``chapter.id`` > 名称/别名命中;
- 两级术语复用 ``entity_service.list_merged_glossary``(本书覆盖空间),上限 30 条;
- 素材统一注册到 ``CitationRegistry``,以 ``[citation:zk-N]`` 句柄注入 Prompt。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.new_chat.context import CitationEntry, CitationRegistry
from app.config import config
from app.db import Book, BookChapter, BookChapterSource, BookEntity
from app.services.writing.entity_service import list_entities, list_merged_glossary
from app.services.writing.templates import get_book_template, merge_style_guide

__all__ = [
    "ANCHOR_SHARE",
    "BLUEPRINT_SHARE",
    "LIBRARY_SHARE",
    "MAX_GLOSSARY_TERMS",
    "SOURCES_SHARE",
    "SUMMARY_SHARE",
    "TAIL_WINDOW_CHARS",
    "AssembledBookContext",
    "assemble_book_context",
    "estimate_tokens",
]

# 五层预算配比(合计 100%),未用预算向下游层顺延。
ANCHOR_SHARE = 0.15
BLUEPRINT_SHARE = 0.20
SUMMARY_SHARE = 0.15
LIBRARY_SHARE = 0.25
SOURCES_SHARE = 0.25

DEFAULT_BUDGET_RATIO = 0.55
MIN_DEFAULT_BUDGET = 1200

TAIL_WINDOW_CHARS = 2000
MAX_GLOSSARY_TERMS = 30
MAX_TOC_NODES = 40
TOC_BRIEF_CHARS = 40
MIN_ENTITY_CARD_TOKENS = 24
# 真相库层内部:实体卡保留 60%,其余留给两级术语(未用预算双向顺延)。
ENTITY_SHARE_IN_LIBRARY = 0.6
# 包裹标签本身占用的估算 token,避免「内容贴边 + 标签」冲出预算。
BUDGET_RESERVE_TOKENS = 32

_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
)
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")

_TRUNCATED_SUFFIX = "\n…(后文已按预算截断)"
_TRUNCATED_PREFIX = "…(前文已按预算略去)\n"

_ENTITY_FIELD_LABELS: dict[str, tuple[tuple[str, str], ...]] = {
    "glossary": (
        ("target_term", "统一译法"),
        ("definition", "定义"),
        ("preferred_usage", "推荐用法"),
        ("forbidden_translations", "禁用译法"),
    ),
    "concept": (("definition", "定义"),),
    "argument": (
        ("claim", "主张"),
        ("evidence_status", "证据状态"),
        ("counter_arguments", "反例"),
        ("chapter_anchor", "章节锚点"),
    ),
    "case": (
        ("subject", "研究对象"),
        ("year_or_period", "时间"),
        ("key_data", "关键数据"),
        ("takeaway", "结论"),
    ),
    "figure_formula": (
        ("ref_label", "编号"),
        ("latex_or_caption", "公式/图表"),
        ("first_chapter_key", "首次出现"),
    ),
    "character": (
        ("role", "定位"),
        ("appearance", "外貌"),
        ("personality", "性格"),
        ("motivation", "动机"),
        ("flaw", "缺陷"),
        ("voice_notes", "语癖"),
        ("arc_stages", "人物弧光"),
        ("relations", "人物关系"),
    ),
    "world_rule": (
        ("domain", "领域"),
        ("constraint", "规则约束"),
        ("cost_or_limit", "代价与限制"),
        ("exceptions", "例外"),
    ),
    "location": (
        ("atmosphere", "氛围"),
        ("description", "描述"),
    ),
    "faction": (
        ("goal", "目标"),
        ("leader", "首领"),
    ),
    "timeline": (
        ("story_time", "故事时间"),
        ("timeline_order", "时间线序号"),
        ("participants", "参与者"),
        ("consequences", "后果"),
        ("chapter_key", "关联章节"),
    ),
}


@dataclass(slots=True)
class AssembledBookContext:
    """One assembled prompt plus the truth-library/citation bookkeeping."""

    prompt_text: str
    estimated_tokens: int
    budget_tokens: int
    included_entity_ids: list[int] = field(default_factory=list)
    included_glossary_count: int = 0
    included_source_ids: list[int] = field(default_factory=list)
    previous_chapter_ids: list[int] = field(default_factory=list)
    citations: dict[str, dict[str, Any]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Token 估算与截断
# ---------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """Estimate prompt tokens without any external tokenizer, rounding up.

    Chinese characters count 0.7 each, English/number words 1.3 each and every
    remaining character (punctuation, spaces, markdown) 0.5 each.
    """
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    words = _WORD_RE.findall(text)
    word_chars = sum(len(word) for word in words)
    other_chars = max(0, len(text) - cjk_count - word_chars)
    return math.ceil(cjk_count * 0.7 + len(words) * 1.3 + other_chars * 0.5)


def _clip_head(text: str, max_tokens: int) -> str:
    """Keep the head of ``text`` within ``max_tokens`` (head truncation)."""
    if not text or max_tokens <= 0:
        return ""
    normalised = text.strip()
    if estimate_tokens(normalised) <= max_tokens:
        return normalised
    reserve = estimate_tokens(_TRUNCATED_SUFFIX)
    limit = max_tokens - reserve
    if limit <= 0:
        return ""
    low, high = 0, len(normalised)
    while low < high:
        mid = (low + high + 1) // 2
        if estimate_tokens(normalised[:mid]) <= limit:
            low = mid
        else:
            high = mid - 1
    head = normalised[:low].rstrip()
    return f"{head}{_TRUNCATED_SUFFIX}" if head else ""


def _clip_tail(text: str, max_tokens: int) -> str:
    """Keep the tail of ``text`` within ``max_tokens`` (tail truncation)."""
    if not text or max_tokens <= 0:
        return ""
    normalised = text.strip()
    if estimate_tokens(normalised) <= max_tokens:
        return normalised
    reserve = estimate_tokens(_TRUNCATED_PREFIX)
    limit = max_tokens - reserve
    if limit <= 0:
        return ""
    low, high = 0, len(normalised)
    while low < high:
        mid = (low + high) // 2
        if estimate_tokens(normalised[mid:]) <= limit:
            high = mid
        else:
            low = mid + 1
    tail = normalised[low:].lstrip()
    return f"{_TRUNCATED_PREFIX}{tail}" if tail else ""


def _inner_limit(tag: str, alloc: int) -> int:
    """Tokens available for a layer body once its XML wrapper is accounted for."""
    wrapper_tokens = estimate_tokens(f"<{tag}>\n") + estimate_tokens(f"\n</{tag}>")
    return max(0, alloc - wrapper_tokens)


def _wrap_layer(tag: str, inner: str, alloc: int) -> str:
    """Wrap a layer body, hard-clipping it so the wrapper never exceeds ``alloc``."""
    inner = (inner or "").strip()
    if not inner:
        return ""
    limit = _inner_limit(tag, alloc)
    if estimate_tokens(inner) > limit:
        inner = _clip_head(inner, limit)
    if not inner:
        return ""
    return f"<{tag}>\n{inner}\n</{tag}>"


def _layer_alloc(remaining: int, budget: int, share: float, carry: int) -> int:
    """Share of the base budget plus unused upstream budget, capped by remaining."""
    return max(0, min(remaining, int(budget * share) + carry))


# ---------------------------------------------------------------------------
# 通用格式化
# ---------------------------------------------------------------------------


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _first_sentence(value: Any, limit: int) -> str:
    text = _one_line(value)
    if not text:
        return ""
    for separator in ("。", ";", "!", "?", ". "):
        index = text.find(separator)
        if index > 0:
            text = text[:index]
            break
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def _chapter_sort_key(chapter: BookChapter) -> tuple[int, int]:
    order = chapter.order_index if chapter.order_index is not None else 0
    return int(order), int(chapter.id or 0)


def _book_type_label(book_type: str | None) -> str:
    key = (book_type or "nonfiction").strip().lower()
    try:
        return get_book_template(key).name
    except ValueError:
        return key


def _resolve_style_guide(book: Book) -> dict[str, Any]:
    raw_override = book.style_guide if isinstance(book.style_guide, dict) else {}
    override = dict(raw_override)
    for legacy_key, canonical_key in (
        ("perspective", "pov"),
        ("sample_paragraph", "sample_prose"),
        ("custom_instruction", "custom_instructions"),
    ):
        if not override.get(canonical_key) and override.get(legacy_key):
            override[canonical_key] = override[legacy_key]
    try:
        return merge_style_guide(book.book_type or "nonfiction", override)
    except ValueError:
        return override


def _entity_chapter_ids(entity: BookEntity) -> set[int]:
    chapter_ids: set[int] = set()
    for raw in entity.chapter_ids or []:
        if isinstance(raw, bool):
            continue
        try:
            chapter_ids.add(int(raw))
        except (TypeError, ValueError):
            continue
    return chapter_ids


def _contains_needle(corpus: str, needle: str) -> bool:
    """Word-boundary match for Latin terms, plain substring for Chinese terms.

    Latin terms use explicit ASCII lookarounds instead of ``\\b`` so ``FEM``
    still matches inside ``FEM方法`` (Python's ``\\b`` treats CJK as word chars).
    """
    needle = (needle or "").strip()
    if not needle or not corpus:
        return False
    if _CJK_RE.search(needle):
        return needle in corpus
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(needle) + r"(?![A-Za-z0-9_])"
    return re.search(pattern, corpus, re.IGNORECASE) is not None


def _format_attribute(key: str, value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, str | int | float):
        return _one_line(value)
    if isinstance(value, dict):
        return ",".join(
            f"{item_key}={_one_line(item_value)}"
            for item_key, item_value in value.items()
        )
    if isinstance(value, list):
        if key == "arc_stages":
            stages = []
            for stage in value:
                if isinstance(stage, dict):
                    chapter_key = _one_line(stage.get("chapter_key"))
                    state = _one_line(stage.get("state"))
                    stages.append(f"{chapter_key}:{state}" if chapter_key else state)
                else:
                    stages.append(_one_line(stage))
            return ";".join(item for item in stages if item)
        if key == "relations":
            relations = []
            for relation in value:
                if not isinstance(relation, dict):
                    relations.append(_one_line(relation))
                    continue
                relation_type = _one_line(relation.get("relation_type"))
                target_id = relation.get("target_entity_id")
                note = _one_line(relation.get("note"))
                text = relation_type or "关联"
                if target_id is not None:
                    text += f"→目标实体#{target_id}"
                if note:
                    text += f"({note})"
                relations.append(text)
            return "、".join(item for item in relations if item)
        return "、".join(_one_line(item) for item in value if _one_line(item))
    return _one_line(value)


def _render_entity_card(entity: BookEntity) -> str:
    lines = [f"#### [{entity.entity_type}] {entity.name}"]
    aliases = [
        alias
        for alias in (entity.aliases or [])
        if isinstance(alias, str) and alias.strip()
    ]
    if aliases:
        lines.append("- 别名: " + "、".join(alias.strip() for alias in aliases))
    summary = _one_line(entity.summary)
    if summary:
        lines.append(f"- 摘要: {summary}")

    attributes = entity.attributes if isinstance(entity.attributes, dict) else {}
    labels = _ENTITY_FIELD_LABELS.get(entity.entity_type, ())
    consumed: set[str] = set()
    for key, label in labels:
        if key not in attributes:
            continue
        consumed.add(key)
        rendered = _format_attribute(key, attributes[key])
        if rendered:
            lines.append(f"- {label}: {rendered}")
    for key in sorted(attributes):
        if key in consumed:
            continue
        rendered = _format_attribute(key, attributes[key])
        if rendered:
            lines.append(f"- {key}: {rendered}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------


async def _load_chapters(
    session: AsyncSession, book_id: int | None
) -> list[BookChapter]:
    if book_id is None:
        return []
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    return list(result.scalars().all())


async def _load_sources(
    session: AsyncSession,
    book_id: int | None,
    chapter: BookChapter | None,
) -> list[BookChapterSource]:
    if book_id is None:
        return []
    statement = select(BookChapterSource).where(BookChapterSource.book_id == book_id)
    if chapter is None:
        statement = statement.where(BookChapterSource.chapter_id.is_(None))
    else:
        statement = statement.where(
            or_(
                BookChapterSource.chapter_id == chapter.id,
                BookChapterSource.chapter_id.is_(None),
            )
        )
    result = await session.execute(statement.order_by(BookChapterSource.id))
    sources = list(result.scalars().all())
    chapter_id = chapter.id if chapter is not None else None
    # 本章专属素材优先于全书级素材,同类按 id 稳定排序。
    return sorted(
        sources,
        key=lambda item: (
            0 if chapter_id is not None and item.chapter_id == chapter_id else 1,
            int(item.id or 0),
        ),
    )


# ---------------------------------------------------------------------------
# 第 1 层:固定锚点(永不裁切)
# ---------------------------------------------------------------------------


def _toc_line(node: BookChapter, current_chapter_id: int | None) -> str:
    depth = "  " * max(0, int(node.level or 1) - 1)
    line = f"{depth}- [{node.chapter_key}] {node.title}"
    if current_chapter_id is not None and node.id == current_chapter_id:
        line += "(当前章)"
    brief = _first_sentence(node.outline_brief, TOC_BRIEF_CHARS)
    if brief:
        line += f" — {brief}"
    return line


def _build_anchor(
    book: Book,
    chapters: list[BookChapter],
    chapter: BookChapter | None,
) -> str:
    style = _resolve_style_guide(book)
    lines = [
        "<book_anchor>",
        "## 书籍固定锚点",
        f"- 书名: 《{book.title}》",
    ]
    if book.subtitle:
        lines.append(f"- 副标题: {book.subtitle}")
    lines.append(f"- 书型: {_book_type_label(book.book_type)}({book.book_type})")
    if book.author:
        lines.append(f"- 作者: {book.author}")
    if book.target_audience:
        lines.append(f"- 目标读者: {book.target_audience}")
    if book.target_word_count:
        lines.append(f"- 目标字数: {int(book.target_word_count)}")

    style_bits = [
        f"视角={style['pov']}" if style.get("pov") else "",
        f"语气={style['tone']}" if style.get("tone") else "",
        f"时态={style['tense']}" if style.get("tense") else "",
    ]
    style_bits = [bit for bit in style_bits if bit]
    if style_bits:
        lines.append("- 文风: " + ";".join(style_bits))
    if style.get("citation_style"):
        lines.append(f"- 引用规范: {style['citation_style']}")
    formatting_rules = style.get("formatting_rules") or []
    if isinstance(formatting_rules, list) and formatting_rules:
        lines.append(
            "- 格式规范: " + ";".join(_one_line(item) for item in formatting_rules)
        )
    forbidden = style.get("forbidden_phrases") or []
    if isinstance(forbidden, list) and forbidden:
        lines.append("- 禁止套话: " + "、".join(_one_line(item) for item in forbidden))
    if style.get("sample_prose"):
        lines.append(f"- 文风样本: {_one_line(style['sample_prose'])}")
    if style.get("custom_instructions"):
        lines.append(f"- 写作要求: {_one_line(style['custom_instructions'])}")

    current_chapter_id = chapter.id if chapter is not None else None
    lines.append("### 全书结构(精简目录)")
    if not chapters:
        lines.append("- (尚无章节)")
    for node in chapters[:MAX_TOC_NODES]:
        lines.append(_toc_line(node, current_chapter_id))
    if len(chapters) > MAX_TOC_NODES:
        lines.append(f"- …(其余 {len(chapters) - MAX_TOC_NODES} 个节点省略)")
    lines.append("</book_anchor>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 第 2 层:当前章蓝图与正文尾部窗口
# ---------------------------------------------------------------------------


def _build_blueprint(
    chapter: BookChapter | None,
    selection_text: str | None,
    alloc: int,
) -> str:
    if chapter is None or alloc <= 0:
        return ""
    outline_brief = _one_line(chapter.outline_brief)
    beats = chapter.beat_sheet if isinstance(chapter.beat_sheet, list) else []
    selection = _one_line(selection_text)
    content = (chapter.content_md or "").strip()
    if not (outline_brief or beats or selection or content):
        # 首章尚无细纲/节拍/正文时不生成空分段,保持结构干净。
        return ""

    inner_limit = _inner_limit("current_chapter", alloc)
    core_lines = [
        "## 当前章蓝图",
        f"- 章节: {chapter.title}({chapter.chapter_key})",
    ]
    if chapter.target_word_count:
        core_lines.append(f"- 目标字数: {int(chapter.target_word_count)}")
    if outline_brief:
        core_lines.append(f"- 细纲: {outline_brief}")
    if beats:
        core_lines.append("### 节拍清单")
        for index, beat in enumerate(beats, start=1):
            if isinstance(beat, dict):
                title = _one_line(
                    beat.get("heading")
                    or beat.get("title")
                    or beat.get("name")
                    or beat.get("summary")
                    or beat.get("beat")
                )
                detail = _one_line(
                    beat.get("goal")
                    or beat.get("description")
                    or beat.get("brief")
                    or beat.get("content")
                )
                status_tag = "[已完成]" if beat.get("done") else "[待写]"
                text = title or detail
                if title and detail and detail != title:
                    text = f"{title}:{detail}"
                if text:
                    text = f"{status_tag} {text}"
            else:
                text = _one_line(beat)
            if text:
                core_lines.append(f"{index}. {text}")

    core = _clip_head("\n".join(core_lines), inner_limit)
    if not core:
        return ""
    parts = [core]
    used = estimate_tokens(core)

    if selection:
        remaining = inner_limit - used
        if remaining > 8:
            block = _clip_head(f"### 本次选中文本\n{selection}", remaining)
            if block:
                parts.append(block)
                used += estimate_tokens(block)

    if content:
        remaining = inner_limit - used
        if remaining > 12:
            tail_window = content[-TAIL_WINDOW_CHARS:]
            shown = min(len(content), TAIL_WINDOW_CHARS)
            note = f"### 已写正文尾部窗口(约 {shown} 字)"
            block = _wrap_plain_tail(note, tail_window, remaining)
            if block:
                parts.append(block)

    return _wrap_layer("current_chapter", "\n".join(parts), alloc)


def _wrap_plain_tail(note: str, window: str, max_tokens: int) -> str:
    """Render the chapter tail window, keeping its end when tokens are tight."""
    header = note + "\n"
    header_tokens = estimate_tokens(header)
    if max_tokens <= header_tokens:
        return ""
    body_limit = max_tokens - header_tokens
    body = _clip_tail(window, body_limit)
    if not body:
        return ""
    return header + body


# ---------------------------------------------------------------------------
# 第 3 层:前 2 章滚动摘要
# ---------------------------------------------------------------------------


def _preceding_nodes(
    chapters: list[BookChapter],
    chapter: BookChapter | None,
) -> list[BookChapter]:
    if chapter is None:
        return []
    target_key = _chapter_sort_key(chapter)
    return [
        node
        for node in chapters
        if node.node_kind != "part" and _chapter_sort_key(node) < target_key
    ]


def _volume_line(
    chapters: list[BookChapter],
    chapter: BookChapter | None,
) -> str:
    if chapter is None or chapter.parent_id is None:
        return ""
    parent = next(
        (node for node in chapters if node.id == chapter.parent_id),
        None,
    )
    if parent is None:
        return ""
    brief = _first_sentence(parent.outline_brief, 60)
    line = f"- 所属卷: {parent.title}"
    return f"{line} — {brief}" if brief else line


def _build_previous(
    chapters: list[BookChapter],
    chapter: BookChapter | None,
    alloc: int,
) -> tuple[str, list[int]]:
    if chapter is None or alloc <= 0:
        return "", []
    previous = _preceding_nodes(chapters, chapter)[-2:]
    entries = [
        (node, _one_line(node.summary)) for node in previous if _one_line(node.summary)
    ]
    volume = _volume_line(chapters, chapter)
    if not entries and not volume:
        return "", []

    inner_limit = _inner_limit("previous_chapters", alloc)
    head_lines = ["## 滑动前文记忆(最近 2 章摘要)"]
    if volume:
        head_lines.append(volume)
    head = _clip_head("\n".join(head_lines), inner_limit)
    if not head:
        return "", []
    parts = [head]
    used = estimate_tokens(head)

    included_ids: list[int] = []
    for position, (node, summary) in enumerate(entries):
        remaining = inner_limit - used
        left = len(entries) - position
        share = remaining // left if left > 0 else remaining
        if share <= 6:
            break
        block = _clip_head(
            f"### {node.title}({node.chapter_key})\n{summary}",
            min(share, remaining),
        )
        if not block:
            continue
        parts.append(block)
        used += estimate_tokens(block)
        included_ids.append(int(node.id))

    return _wrap_layer("previous_chapters", "\n".join(parts), alloc), included_ids


# ---------------------------------------------------------------------------
# 第 4 层:按需真相库与两级术语
# ---------------------------------------------------------------------------


def _match_corpus_tail(chapter: BookChapter | None) -> str:
    if chapter is None:
        return ""
    content = chapter.content_md or ""
    return content[-TAIL_WINDOW_CHARS:]


def _select_entities(
    entities: list[BookEntity],
    chapter: BookChapter | None,
    corpus: str,
) -> list[list[BookEntity]]:
    """Return three tiers: always-inject, chapter-bound, name/alias hits."""
    chapter_id = chapter.id if chapter is not None else None
    always: list[BookEntity] = []
    bound: list[BookEntity] = []
    hits: list[BookEntity] = []
    for entity in entities:
        if entity.is_always_inject:
            always.append(entity)
            continue
        if chapter_id is not None and chapter_id in _entity_chapter_ids(entity):
            bound.append(entity)
            continue
        needles = [entity.name or "", *(entity.aliases or [])]
        if any(_contains_needle(corpus, needle) for needle in needles):
            hits.append(entity)

    def _sort_key(entity: BookEntity) -> tuple[int, int]:
        return int(entity.sort_order or 0), int(entity.id or 0)

    return [
        sorted(always, key=_sort_key),
        sorted(bound, key=_sort_key),
        sorted(hits, key=_sort_key),
    ]


def _render_entity_cards(
    tiers: list[list[BookEntity]],
    budget: int,
) -> tuple[str, list[int]]:
    if budget <= 0:
        return "", []
    header = "### 相关设定卡"
    lines = [header]
    used = estimate_tokens(header)
    included: list[int] = []

    for tier_index, tier in enumerate(tiers):
        # 术语类实体统一在两级术语表呈现,不重复占用设定卡预算。
        cards = [entity for entity in tier if entity.entity_type != "glossary"]
        minimum = 6 if tier_index == 0 else MIN_ENTITY_CARD_TOKENS
        for position, entity in enumerate(cards):
            remaining = budget - used
            left = len(cards) - position
            share = remaining // left if left > 0 else remaining
            if share < minimum:
                return ("\n".join(lines) if included else ""), included
            card = _clip_head(_render_entity_card(entity), min(share, remaining))
            if not card:
                continue
            lines.append(card)
            used += estimate_tokens(card)
            included.append(int(entity.id))

    if not included:
        return "", []
    return "\n".join(lines), included


def _render_glossary(
    merged_glossary: list[dict[str, Any]],
    entities: list[BookEntity],
    corpus: str,
    budget: int,
) -> tuple[str, list[int], int]:
    if budget <= 0:
        return "", [], 0
    aliases_by_id: dict[int, list[str]] = {
        int(entity.id): [
            alias for alias in (entity.aliases or []) if isinstance(alias, str)
        ]
        for entity in entities
        if entity.id is not None
    }

    matched: list[dict[str, Any]] = []
    for entry in merged_glossary:
        needles = [entry.get("source_term") or ""]
        entity_id = entry.get("entity_id")
        if entity_id is not None:
            needles.extend(aliases_by_id.get(int(entity_id), []))
        if any(_contains_needle(corpus, needle) for needle in needles):
            matched.append(entry)
        if len(matched) >= MAX_GLOSSARY_TERMS:
            break
    if not matched:
        return "", [], 0

    header_lines = [
        "### 两级术语表(本书覆盖空间,最多 30 条)",
        "| 原文术语 | 统一译法 | 说明 | 作用域 |",
        "| --- | --- | --- | --- |",
    ]
    header = "\n".join(header_lines)
    used = estimate_tokens(header)
    lines = list(header_lines)
    entity_ids: list[int] = []
    rendered = 0
    for entry in matched:
        row = "| {} | {} | {} | {} |".format(
            _one_line(entry.get("source_term")).replace("|", "/"),
            _one_line(entry.get("target_term")).replace("|", "/") or "—",
            _one_line(entry.get("notes")).replace("|", "/") or "—",
            _one_line(entry.get("scope")) or "space",
        )
        if used + estimate_tokens(row) > budget:
            break
        lines.append(row)
        used += estimate_tokens(row)
        rendered += 1
        entity_id = entry.get("entity_id")
        if entity_id is not None:
            entity_ids.append(int(entity_id))

    if rendered == 0:
        return "", [], 0
    return "\n".join(lines), entity_ids, rendered


def _build_library(
    entities: list[BookEntity],
    merged_glossary: list[dict[str, Any]],
    chapter: BookChapter | None,
    selection_text: str | None,
    alloc: int,
) -> tuple[str, list[int], list[int], int]:
    if alloc <= 0 or (not entities and not merged_glossary):
        return "", [], [], 0

    inner_limit = _inner_limit("truth_library", alloc)
    corpus = "\n".join(
        part
        for part in (
            _one_line(chapter.outline_brief) if chapter is not None else "",
            _one_line(selection_text),
            _match_corpus_tail(chapter),
        )
        if part
    )
    tiers = _select_entities(entities, chapter, corpus)

    header = "## 按需真相库与两级术语"
    usable = max(0, inner_limit - estimate_tokens(header) - 1)
    entity_budget = int(usable * ENTITY_SHARE_IN_LIBRARY)
    cards_text, card_ids = _render_entity_cards(tiers, entity_budget)
    used = estimate_tokens(cards_text) if cards_text else 0
    glossary_budget = max(0, usable - used)
    glossary_text, glossary_ids, glossary_count = _render_glossary(
        merged_glossary,
        entities,
        corpus,
        glossary_budget,
    )

    parts = [header]
    if cards_text:
        parts.append(cards_text)
    if glossary_text:
        parts.append(glossary_text)
    if len(parts) == 1:
        return "", [], [], 0
    return (
        _wrap_layer("truth_library", "\n".join(parts), alloc),
        card_ids,
        glossary_ids,
        glossary_count,
    )


# ---------------------------------------------------------------------------
# 第 5 层:绑定素材与引用句柄
# ---------------------------------------------------------------------------


def _citation_entry_for(source: BookChapterSource) -> CitationEntry:
    reference = source.citation_key
    fallback = f"book-source-{source.id}"
    chunk_id = str(source.source_ref_id or reference or fallback)
    document_id = str(reference or source.source_ref_id or fallback)
    return CitationEntry(
        source=str(source.source_type or "book_source"),
        chunk_id=chunk_id,
        document_id=document_id,
        title=str(source.title or ""),
        reference=reference,
        locator=source.locator if isinstance(source.locator, dict) else None,
    )


def _render_source_block(
    source: BookChapterSource,
    handle: str,
    *,
    with_excerpt: bool = True,
) -> str:
    lines = [f"### [citation:{handle}] {_one_line(source.title)}"]
    lines.append(
        f"- 来源: {_one_line(source.source_type)};用途: {_one_line(source.usage_role)}"
    )
    if source.citation_key:
        lines.append(f"- 引用键: {_one_line(source.citation_key)}")
    if source.locator:
        lines.append(f"- 位置: {_format_attribute('locator', source.locator)}")
    if with_excerpt:
        excerpt = _one_line(source.excerpt)
        if excerpt:
            lines.append(f"- 摘录: {excerpt}")
    if source.author_note:
        lines.append(f"- 作者批注: {_one_line(source.author_note)}")
    return "\n".join(lines)


def _build_sources(
    sources: list[BookChapterSource],
    alloc: int,
    registry: CitationRegistry,
) -> tuple[str, list[int]]:
    if not sources or alloc <= 0:
        return "", []
    inner_limit = _inner_limit("bound_sources", alloc)
    lines = ["## 本章绑定素材"]
    used = estimate_tokens(lines[0])
    included: list[int] = []

    for source in sources:
        remaining = inner_limit - used
        if remaining <= 8:
            break
        # 先用占位句柄判断最小块是否放得下,避免注册无法渲染的引用。
        minimal = _render_source_block(source, "zk-0", with_excerpt=False)
        if estimate_tokens(minimal) > remaining:
            break
        handle = registry.register(_citation_entry_for(source))
        block = _render_source_block(source, handle)
        if estimate_tokens(block) > remaining:
            block = _clip_head(block, remaining)
        if not block:
            continue
        lines.append(block)
        used += estimate_tokens(block)
        included.append(int(source.id))

    if not included:
        return "", []
    return _wrap_layer("bound_sources", "\n".join(lines), alloc), included


# ---------------------------------------------------------------------------
# 组装入口
# ---------------------------------------------------------------------------


async def assemble_book_context(
    session: AsyncSession,
    *,
    book: Book,
    chapter: BookChapter | None = None,
    selection_text: str | None = None,
    max_tokens: int | None = None,
    citation_registry: CitationRegistry | None = None,
) -> AssembledBookContext:
    """Assemble the five-layer writing prompt for ``book`` / ``chapter``.

    ``max_tokens`` defaults to ``max(1200, int(LLM_CONTEXT_WINDOW * 0.55))``.
    The fixed-anchor layer is always emitted in full; later layers borrow unused
    upstream budget and are truncated from the least relevant content first.
    """
    budget = (
        int(max_tokens)
        if max_tokens is not None
        else max(
            MIN_DEFAULT_BUDGET,
            int(config.LLM_CONTEXT_WINDOW * DEFAULT_BUDGET_RATIO),
        )
    )
    registry = (
        citation_registry if citation_registry is not None else CitationRegistry()
    )

    chapters = await _load_chapters(session, book.id)
    entities = await list_entities(session, int(book.id)) if book.id is not None else []
    if book.search_space_id is not None:
        merged_glossary = await list_merged_glossary(
            session,
            search_space_id=int(book.search_space_id),
            book_id=int(book.id),
        )
    else:
        merged_glossary = []
    sources = await _load_sources(session, book.id, chapter)

    sections = [_build_anchor(book, chapters, chapter)]
    remaining = budget - estimate_tokens(sections[0]) - BUDGET_RESERVE_TOKENS
    carry = 0

    blueprint_alloc = _layer_alloc(remaining, budget, BLUEPRINT_SHARE, carry)
    blueprint = _build_blueprint(chapter, selection_text, blueprint_alloc)
    spent = estimate_tokens(blueprint)
    remaining -= spent
    carry = blueprint_alloc - spent
    if blueprint:
        sections.append(blueprint)

    previous_alloc = _layer_alloc(remaining, budget, SUMMARY_SHARE, carry)
    previous_text, previous_ids = _build_previous(chapters, chapter, previous_alloc)
    spent = estimate_tokens(previous_text)
    remaining -= spent
    carry = previous_alloc - spent
    if previous_text:
        sections.append(previous_text)

    library_alloc = _layer_alloc(remaining, budget, LIBRARY_SHARE, carry)
    library_text, card_ids, glossary_ids, glossary_count = _build_library(
        entities,
        merged_glossary,
        chapter,
        selection_text,
        library_alloc,
    )
    spent = estimate_tokens(library_text)
    remaining -= spent
    carry = library_alloc - spent
    if library_text:
        sections.append(library_text)

    sources_alloc = _layer_alloc(remaining, budget, SOURCES_SHARE, carry)
    sources_text, source_ids = _build_sources(sources, sources_alloc, registry)
    if sources_text:
        sections.append(sources_text)

    included_entity_ids: list[int] = []
    for entity_id in [*card_ids, *glossary_ids]:
        if entity_id not in included_entity_ids:
            included_entity_ids.append(entity_id)

    body = "\n\n".join(sections)
    book_id = book.id if book.id is not None else ""
    book_type = book.book_type or "nonfiction"
    prompt_text = (
        f'<book_context book_id="{book_id}" book_type="{book_type}">\n'
        f"{body}\n"
        "</book_context>"
    )

    return AssembledBookContext(
        prompt_text=prompt_text,
        estimated_tokens=estimate_tokens(prompt_text),
        budget_tokens=budget,
        included_entity_ids=included_entity_ids,
        included_glossary_count=glossary_count,
        included_source_ids=source_ids,
        previous_chapter_ids=previous_ids,
        citations=registry.to_dict(),
    )
