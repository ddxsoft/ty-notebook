"""Style-aware translation prompts with glossary and context guards."""

from __future__ import annotations

from app.services.translation.base import TranslationRequest

STYLE_PROMPTS: dict[str, str] = {
    "standard": (
        "使用标准翻译风格: 译文流畅自然, 忠实原文, 段落结构与原文一一对应, "
        "适合书籍与文章的通读。"
    ),
    "academic": (
        "使用学术翻译风格: 保持学术严谨性与术语一致性, 自然转换被动语态, "
        "关键英文缩写首次出现时可保留英文并加括号注记。"
    ),
    "literal": (
        "使用直译风格: 尽量贴近原句结构与词序, 保留修辞和语气, 便于精读对照和逐句学习。"
    ),
}

_PLACEHOLDER_GUARD = (
    "占位符保护规则: 原文中的 [[PH_0]], [[PH_1]] 等 LLM 占位符或 "
    '<x id="0"/> 等 XML 占位符代表公式、代码或链接目标。'
    "必须原样保留每一个占位符, 不翻译、不改写、不删除、不重排; "
    "不得臆测或泄漏被占位符保护的内容。只输出译文, 不要解释、总结或添加标题。"
)


def _selected_style(style: str) -> str:
    return style if style in STYLE_PROMPTS else "standard"


def build_system_prompt(
    style: str = "standard",
    glossary: list | None = None,
    context_pairs: list[tuple[str, str]] | None = None,
) -> str:
    chosen = _selected_style(style)
    sections = [
        "你是专业的双语翻译引擎。",
        f"风格标识: {chosen}。{STYLE_PROMPTS[chosen]}",
        _PLACEHOLDER_GUARD,
    ]
    if glossary:
        lines = ["术语表(必须严格遵守; 书籍级术语已覆盖空间级):"]
        for entry in glossary[:30]:
            note = f"; 备注: {entry.notes}" if getattr(entry, "notes", None) else ""
            lines.append(f"- {entry.source_term} → {entry.target_term}{note}")
        sections.append("\n".join(lines))
    if context_pairs:
        lines = ["前文参考上下文(仅作指代和语气衔接, 不要翻译或重复输出):"]
        for source_text, translated_text in context_pairs[-2:]:
            lines.append(f"原文: {source_text}\n译文: {translated_text}")
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def build_translation_messages(req: TranslationRequest) -> list[dict[str, str]]:
    system_prompt = build_system_prompt(
        style=req.style,
        glossary=req.glossary,
        context_pairs=req.context_pairs,
    )
    user_prompt = (
        f"请将以下 {req.source_lang or 'auto'} 文本翻译为 {req.target_lang}。"
        f"只输出译文并完整保留占位符:\n\n{req.text}"
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
