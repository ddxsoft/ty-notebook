"""四种书型预设模板:默认文风、真相库维度与初始大纲骨架。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ChapterSeed = dict[str, Any]


@dataclass(frozen=True, slots=True)
class BookTemplateSpec:
    """A ready-to-use preset for one book type."""

    key: str
    name: str
    description: str
    style_guide: dict[str, Any] = field(default_factory=dict)
    enabled_entity_types: tuple[str, ...] = ()
    default_target_word_count: int = 50000
    initial_chapters: tuple[ChapterSeed, ...] = ()


def _style_guide(
    *,
    pov: str,
    tone: str,
    tense: str,
    citation_style: str,
    formatting_rules: tuple[str, ...],
    forbidden_phrases: tuple[str, ...],
    sample_prose: str,
    custom_instructions: str,
) -> dict[str, Any]:
    return {
        "pov": pov,
        "tone": tone,
        "tense": tense,
        "citation_style": citation_style,
        "formatting_rules": list(formatting_rules),
        "forbidden_phrases": list(forbidden_phrases),
        "sample_prose": sample_prose,
        "custom_instructions": custom_instructions,
    }


def _node(
    chapter_key: str,
    node_kind: str,
    level: int,
    title: str,
    outline_brief: str,
    children: tuple[ChapterSeed, ...] = (),
) -> ChapterSeed:
    node: ChapterSeed = {
        "chapter_key": chapter_key,
        "node_kind": node_kind,
        "level": level,
        "title": title,
        "outline_brief": outline_brief,
    }
    if children:
        node["children"] = children
    return node


_NONFICTION = BookTemplateSpec(
    key="nonfiction",
    name="非虚构专著",
    description="研究驱动型专著、深度报告与科普读物:论证严密、事实优先挂接引用。",
    enabled_entity_types=("glossary", "argument", "concept", "case"),
    default_target_word_count=60000,
    style_guide=_style_guide(
        pov="第三人称",
        tone="清晰晓畅、论证严密、克制可靠",
        tense="现在时",
        citation_style="footnote",
        formatting_rules=(
            "每章开头用一段话交代本章要解决的读者疑问",
            "事实性论断优先绑定 [citation:...] 溯源",
            "最多两级小标题,避免碎片化",
        ),
        forbidden_phrases=("总而言之", "值得注意的是", "宛如一把双刃剑"),
        sample_prose="先给出可检验的判断,再用证据与反例把判断收紧。",
        custom_instructions="禁止空洞套话;观点要么有证据,要么明确标注为作者推断。",
    ),
    initial_chapters=(
        _node(
            "front-01", "frontmatter", 1, "序言", "说明写作缘起、读者对象与全书路线图。"
        ),
        _node(
            "part-01",
            "part",
            1,
            "第一部分 提出问题",
            "界定问题边界,建立全书的核心张力。",
            children=(
                _node(
                    "ch-01",
                    "chapter",
                    2,
                    "第 1 章 核心命题与背景",
                    "提出本书主张并交代研究背景。",
                ),
                _node(
                    "ch-02",
                    "chapter",
                    2,
                    "第 2 章 关键证据与分析",
                    "用证据检验核心命题,给出反例与边界。",
                ),
            ),
        ),
    ),
)

_TECHNICAL = BookTemplateSpec(
    key="technical",
    name="技术与工程书",
    description="架构手册、实战指南与工程方法论:精准简洁、示例完整、中英文混排规范。",
    enabled_entity_types=("glossary", "concept", "figure_formula", "case"),
    default_target_word_count=80000,
    style_guide=_style_guide(
        pov="第二人称",
        tone="精准简洁、以可运行示例推进",
        tense="现在时",
        citation_style="inline",
        formatting_rules=(
            "每个概念先给最小可运行示例,再解释原理",
            "代码块必须标注语言并可直接运行",
            "中英文与数字之间保留一个半角空格",
        ),
        forbidden_phrases=("众所周知", "简单来说就是", "只要一行代码即可"),
        sample_prose="先跑通最小示例,再逐层替换其中的抽象。",
        custom_instructions="API 与基准数据必须给出版本与来源;不确定的接口不要编造。",
    ),
    initial_chapters=(
        _node(
            "front-01",
            "frontmatter",
            1,
            "前言",
            "说明目标读者、环境准备与示例代码获取方式。",
        ),
        _node(
            "ch-01",
            "chapter",
            1,
            "第 1 章 架构总览",
            "建立整体架构心智模型与关键取舍。",
        ),
        _node(
            "ch-02",
            "chapter",
            1,
            "第 2 章 核心原理与实战",
            "从原理推进到可落地的工程实践。",
        ),
    ),
)

_ACADEMIC = BookTemplateSpec(
    key="academic",
    name="学术专著 / 教材",
    description="学术专著、教材与论文型书稿:学术规范、客观第三人称、文献引用自动汇总。",
    enabled_entity_types=("glossary", "argument", "figure_formula", "concept"),
    default_target_word_count=50000,
    style_guide=_style_guide(
        pov="第三人称",
        tone="学术、客观、术语一致",
        tense="现在时",
        citation_style="numeric",
        formatting_rules=(
            "公式使用 LaTeX 并全书统一符号",
            "图表必须编号并在正文中被引用",
            "文献引用统一使用 [citation:...] 由导出器汇总",
        ),
        forbidden_phrases=("笔者认为非常", "毫无疑问", "显然易见"),
        sample_prose="在该假设下,模型退化为经典线性形式(式 2-3)。",
        custom_instructions="结论强度必须与证据强度匹配,避免绝对化断言。",
    ),
    initial_chapters=(
        _node(
            "front-01", "frontmatter", 1, "摘要与导论", "凝练研究问题、方法与主要贡献。"
        ),
        _node("ch-01", "chapter", 1, "第 1 章 文献综述", "梳理已有工作与尚存空白。"),
        _node(
            "ch-02",
            "chapter",
            1,
            "第 2 章 理论模型与方法",
            "给出模型假设、符号体系与推导。",
        ),
        _node(
            "ch-03", "chapter", 1, "第 3 章 实验与讨论", "报告实验设置、结果与局限性。"
        ),
    ),
)

_FICTION = BookTemplateSpec(
    key="fiction",
    name="虚构 / 小说",
    description="长篇与中短篇小说:展示而非告知、去 AI 腔、锁定视角与人设时间线。",
    enabled_entity_types=("character", "world_rule", "timeline", "location", "faction"),
    default_target_word_count=100000,
    style_guide=_style_guide(
        pov="第三人称限知",
        tone="展示而非告知、场景化、去 AI 腔",
        tense="过去时",
        citation_style="none",
        formatting_rules=(
            "对话独立成段并使用全角引号",
            "每场戏至少包含一个具体感官细节",
            "视角锁定,不进入非视角人物内心",
        ),
        forbidden_phrases=("不由得", "心中一凛", "宛如一把双刃剑"),
        sample_prose="他没有回头,只把门带上,楼道里的声控灯亮了一层又一层。",
        custom_instructions="人物言行必须符合人物卡设定;时间线冲突时以真相库为准。",
    ),
    initial_chapters=(
        _node(
            "part-01",
            "part",
            1,
            "第一卷 启程",
            "建立主角处境、核心冲突与世界观的第一印象。",
            children=(
                _node(
                    "ch-01",
                    "chapter",
                    2,
                    "第 1 章 序幕",
                    "用一个具体场景抛出日常中的异常。",
                ),
                _node(
                    "ch-02",
                    "chapter",
                    2,
                    "第 2 章 异变",
                    "让异常升级,迫使主角做出第一次选择。",
                ),
            ),
        ),
    ),
)

_TEMPLATES: tuple[BookTemplateSpec, ...] = (
    _NONFICTION,
    _TECHNICAL,
    _ACADEMIC,
    _FICTION,
)

_BY_KEY: dict[str, BookTemplateSpec] = {spec.key: spec for spec in _TEMPLATES}


def list_book_templates() -> tuple[BookTemplateSpec, ...]:
    """Return all book presets in a stable display order."""
    return _TEMPLATES


def get_book_template(book_type: str) -> BookTemplateSpec:
    """Resolve one preset, raising ValueError for an unknown book type."""
    spec = _BY_KEY.get((book_type or "").strip().lower())
    if spec is None:
        raise ValueError(f"Unknown book type: {book_type!r}")
    return spec


def merge_style_guide(
    book_type: str, override: dict[str, Any] | None
) -> dict[str, Any]:
    """Merge an author override on top of the preset style guide (nested dicts merge)."""
    merged = dict(get_book_template(book_type).style_guide)
    for key, value in (override or {}).items():
        base_value = merged.get(key)
        if isinstance(value, dict) and isinstance(base_value, dict):
            merged[key] = {**base_value, **value}
        else:
            merged[key] = value
    return merged
