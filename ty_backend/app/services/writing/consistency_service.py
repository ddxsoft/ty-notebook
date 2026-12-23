"""Cross-chapter consistency audit for the v0.4.0 book writing studio (M3-3a).

The audit is deliberately hybrid: a deterministic Python rule layer always runs
and catches forbidden phrases, glossary drift and dangling citations with zero
LLM dependency; an optional low-temperature LLM pass adds semantic conflicts
(timeline, character, argument). Results are persisted as one immutable
``BookConsistencyReport`` for the review UI.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import (
    Book,
    BookChapter,
    BookChapterSource,
    BookConsistencyReport,
    BookEntity,
    BookProposal,
)
from app.services.writing.ai_json import extract_json_payload
from app.services.writing.callbacks import maybe_await
from app.services.writing.entity_service import list_merged_glossary
from app.services.writing.llm_factory import get_writing_llm

CITATION_RE = re.compile(r"\[citation:([^\]\s]+)\]")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
ISSUE_SEVERITIES = ("error", "warning", "info")
MAX_EXCERPT_CONTEXT = 120


def _iter_term_indices(content: str, term: str) -> list[int]:
    """Return all match start indices (substring for CJK, word-bounded for Latin)."""
    if not content or not term:
        return []
    if _CJK_RE.search(term):
        indices: list[int] = []
        start = 0
        while True:
            pos = content.find(term, start)
            if pos < 0:
                break
            indices.append(pos)
            start = pos + len(term)
        return indices
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])"
    return [match.start() for match in re.finditer(pattern, content)]


def _find_term_index(content: str, term: str) -> int:
    """Match CJK terms as substrings and Latin terms on ASCII word boundaries."""
    indices = _iter_term_indices(content, term)
    return indices[0] if indices else -1


def _paragraph_around(content: str, index: int) -> str:
    start = content.rfind("\n\n", 0, index)
    start = 0 if start < 0 else start + 2
    end = content.find("\n\n", index)
    return content[start:] if end < 0 else content[start:end]


def _issue_id(
    *, category: str, chapter_id: int | None, excerpt: str, detail: str
) -> str:
    raw = f"{category}|{chapter_id}|{excerpt}|{detail}".encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _excerpt_around(content: str, index: int, match: str) -> str:
    start = max(0, index - MAX_EXCERPT_CONTEXT // 2)
    end = min(len(content), index + len(match) + MAX_EXCERPT_CONTEXT // 2)
    return " ".join(content[start:end].split())


def _issue(
    *,
    category: str,
    severity: str,
    chapter: BookChapter,
    excerpt: str,
    conflict_with: str,
    description: str,
    suggested_fix: str,
) -> dict[str, Any]:
    return {
        "id": _issue_id(
            category=category,
            chapter_id=chapter.id,
            excerpt=excerpt,
            detail=conflict_with,
        ),
        "severity": severity,
        "category": category,
        "chapter_id": chapter.id,
        "chapter_title": chapter.title,
        "excerpt": excerpt,
        "conflict_with": conflict_with,
        "description": description,
        "suggested_fix": suggested_fix,
        "resolved": False,
    }


def _style_guide(book: Book) -> dict[str, Any]:
    value = book.style_guide if isinstance(book.style_guide, dict) else {}
    return value


def _valid_citation_keys(
    chapter: BookChapter,
    sources: list[BookChapterSource],
) -> set[str]:
    keys = {
        str(key)
        for key in (
            chapter.citations_json if isinstance(chapter.citations_json, dict) else {}
        )
    }
    keys.update(str(source.citation_key) for source in sources if source.citation_key)
    return keys


def run_rule_consistency_checks(
    book: Book,
    chapters: list[BookChapter],
    merged_glossary: list[dict[str, Any]],
    entities: list[BookEntity],
    sources: list[BookChapterSource],
) -> list[dict[str, Any]]:
    """Deterministic checks that must work without any LLM configured."""
    issues: list[dict[str, Any]] = []
    guides = _style_guide(book)
    forbidden_phrases = [
        str(item).strip()
        for item in guides.get("forbidden_phrases", [])
        if str(item).strip()
    ]

    glossary_rules: list[tuple[str, str, bool]] = []
    for entity in entities:
        if entity.entity_type != "glossary":
            continue
        attributes = entity.attributes if isinstance(entity.attributes, dict) else {}
        target = attributes.get("target_term")
        forbidden = attributes.get("forbidden_translations")
        if not isinstance(target, str) or not target.strip():
            continue
        if isinstance(forbidden, list):
            for raw in forbidden:
                if isinstance(raw, str) and raw.strip():
                    glossary_rules.append((raw.strip(), target.strip(), True))
    for term in merged_glossary:
        target = term.get("target_term")
        if not isinstance(target, str) or not target.strip():
            continue
        source_term = term.get("source_term")
        if isinstance(source_term, str) and source_term.strip():
            glossary_rules.append((source_term.strip(), target.strip(), False))

    for chapter in chapters:
        content = chapter.content_md or ""

        for phrase in forbidden_phrases:
            index = _find_term_index(content, phrase)
            if index < 0:
                continue
            issues.append(
                _issue(
                    category="forbidden_phrase",
                    severity="warning",
                    chapter=chapter,
                    excerpt=_excerpt_around(content, index, phrase),
                    conflict_with=phrase,
                    description=f"命中文风指南禁用短语「{phrase}」，会削弱作者个人文风。",
                    suggested_fix=f"改写包含「{phrase}」的句子，删除套话式总结。",
                )
            )

        seen_glossary: set[tuple[str, str]] = set()
        for forbidden, target, is_forbidden_translation in glossary_rules:
            if forbidden == target or (forbidden, target) in seen_glossary:
                continue
            match_index = -1
            for candidate in _iter_term_indices(content, forbidden):
                # Allow first-mention bilingual annotations such as
                # 「有限元方法（Finite Element）」 when the canonical target term
                # already appears in the same paragraph.
                if not is_forbidden_translation:
                    paragraph = _paragraph_around(content, candidate)
                    if _find_term_index(paragraph, target) >= 0:
                        continue
                match_index = candidate
                break
            if match_index < 0:
                continue
            seen_glossary.add((forbidden, target))
            issues.append(
                _issue(
                    category="glossary",
                    severity="warning",
                    chapter=chapter,
                    excerpt=_excerpt_around(content, match_index, forbidden),
                    conflict_with=target,
                    description=f"术语「{forbidden}」与真相库统一译法「{target}」不一致。",
                    suggested_fix=f"将「{forbidden}」统一替换为「{target}」。",
                )
            )

        valid_keys = _valid_citation_keys(chapter, sources)
        for match in CITATION_RE.finditer(content):
            key = match.group(1).strip()
            if key in valid_keys:
                continue
            issues.append(
                _issue(
                    category="citation",
                    severity="error",
                    chapter=chapter,
                    excerpt=match.group(0),
                    conflict_with=key,
                    description=(
                        f"引用 [{match.group(0)}] 既不在本章 citations_json，"
                        "也不在素材箱中，属于悬空引用。"
                    ),
                    suggested_fix="补充可验签来源，或删除该悬空引用。",
                )
            )

    return issues


def _chapters_for_scope(
    chapters: list[BookChapter],
    chapter_ids: list[int] | None,
) -> list[BookChapter]:
    if not chapter_ids:
        return list(chapters)
    wanted = {int(item) for item in chapter_ids}
    return [chapter for chapter in chapters if int(chapter.id) in wanted]


def _build_prompt(
    book: Book,
    chapters: list[BookChapter],
    entities: list[BookEntity],
) -> str:
    style = _style_guide(book)
    lines = [
        "你是严谨的学术书稿一致性审校员。只输出 JSON，不要解释。",
        f"书稿：《{book.title}》",
        "写作要求：",
        f"- 语气：{style.get('tone') or '未指定'}",
        f"- 禁用词：{style.get('forbidden_phrases') or []}",
        "真相库实体：",
    ]
    for entity in entities[:40]:
        lines.append(f"- [{entity.entity_type}] {entity.name}: {entity.summary or ''}")
    lines.append("待审章节：")
    for chapter in chapters:
        body = (chapter.content_md or "")[:4000]
        lines.append(f"## 章节 {chapter.id} · {chapter.title}\n{body}")
    lines.append(
        "找出跨章语义冲突（逻辑、人物/术语、时间线、论证缺口），返回："
        '{"issues": [{"severity": "error|warning|info", "category": "...", '
        '"chapter_id": 1, "excerpt": "原文精确摘录", "conflict_with": "...", '
        '"description": "...", "suggested_fix": "..."}]}。'
        'excerpt 必须逐字来自正文；没有问题时返回 {"issues": []}。'
    )
    return "\n".join(lines)


def _message_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    content = getattr(result, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text") or ""))
            else:
                parts.append(str(block))
        return "".join(parts)
    return str(content)


def _normalize_llm_issues(
    payload: Any,
    chapters: list[BookChapter],
) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        raw_items = payload.get("issues")
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raw_items = None
    if not isinstance(raw_items, list):
        return []

    by_id = {int(chapter.id): chapter for chapter in chapters}
    by_title = {str(chapter.title): chapter for chapter in chapters}
    issues: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        chapter = None
        raw_chapter_id = raw.get("chapter_id")
        if raw_chapter_id is not None:
            try:
                chapter = by_id.get(int(raw_chapter_id))
            except (TypeError, ValueError):
                chapter = None
        if chapter is None and raw.get("chapter_title"):
            chapter = by_title.get(str(raw["chapter_title"]))
        if chapter is None:
            chapter = chapters[0] if chapters else None
        if chapter is None:
            continue
        excerpt = str(raw.get("excerpt") or "").strip()
        if not excerpt:
            continue
        severity = str(raw.get("severity") or "warning").lower()
        if severity not in ISSUE_SEVERITIES:
            severity = "warning"
        category = str(raw.get("category") or "semantic").strip() or "semantic"
        conflict_with = str(raw.get("conflict_with") or "").strip()
        description = str(raw.get("description") or "跨章语义冲突").strip()
        suggested_fix = str(raw.get("suggested_fix") or "").strip()
        issues.append(
            {
                "id": _issue_id(
                    category=category,
                    chapter_id=chapter.id,
                    excerpt=excerpt,
                    detail=conflict_with,
                ),
                "severity": severity,
                "category": category,
                "chapter_id": chapter.id,
                "chapter_title": chapter.title,
                "excerpt": excerpt,
                "conflict_with": conflict_with,
                "description": description,
                "suggested_fix": suggested_fix or "人工复核该处并统一前后表述。",
                "resolved": False,
            }
        )
    return issues


def _dedupe_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for issue in issues:
        key = str(issue["id"])
        if key in seen:
            continue
        seen.add(key)
        merged.append(issue)
    return merged


async def _load_chapters(session: AsyncSession, book_id: int) -> list[BookChapter]:
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    return list(result.scalars().all())


async def run_consistency_check(
    session: AsyncSession,
    *,
    book: Book,
    scope: str = "chapter",
    chapter_ids: list[int] | None = None,
    job_id: int | None = None,
    auto_propose_fixes: bool = False,
    progress_callback: Any = None,
    is_cancelled: Any = None,
) -> BookConsistencyReport | None:
    """Run rules + optional LLM review, persist one report, return it."""
    chapters = _chapters_for_scope(
        await _load_chapters(session, int(book.id)), chapter_ids
    )
    entity_result = await session.execute(
        select(BookEntity)
        .where(BookEntity.book_id == book.id)
        .order_by(BookEntity.sort_order, BookEntity.id)
    )
    entities = list(entity_result.scalars().all())
    source_result = await session.execute(
        select(BookChapterSource).where(BookChapterSource.book_id == book.id)
    )
    sources = list(source_result.scalars().all())
    merged_glossary = await list_merged_glossary(
        session,
        search_space_id=int(book.search_space_id),
        book_id=int(book.id),
    )

    if progress_callback:
        await maybe_await(progress_callback(1, 3, "运行规则一致性检查"))
    rule_issues = run_rule_consistency_checks(
        book, chapters, merged_glossary, entities, sources
    )

    if is_cancelled and await maybe_await(is_cancelled()):
        return None

    semantic_issues: list[dict[str, Any]] = []
    if chapters:
        if progress_callback:
            await maybe_await(progress_callback(2, 3, "运行 LLM 语义复核"))
        model = await get_writing_llm(temperature=0.1)
        if model is not None:
            prompt = _build_prompt(book, chapters, entities)
            try:
                response = await model.ainvoke(prompt)
                payload = extract_json_payload(_message_text(response))
                semantic_issues = _normalize_llm_issues(payload, chapters)
            except Exception:
                semantic_issues = []

    if is_cancelled and await maybe_await(is_cancelled()):
        return None

    issues = _dedupe_issues([*rule_issues, *semantic_issues])
    error_count = sum(1 for issue in issues if issue["severity"] == "error")
    warning_count = sum(1 for issue in issues if issue["severity"] == "warning")
    report = BookConsistencyReport(
        book_id=book.id,
        scope=scope or "chapter",
        target_chapter_ids=[int(chapter.id) for chapter in chapters],
        summary=(
            f"共发现 {len(issues)} 处问题：{error_count} 个错误、"
            f"{warning_count} 个警告。"
        ),
        issues=issues,
        error_count=error_count,
        warning_count=warning_count,
        job_id=job_id,
    )
    session.add(report)

    if auto_propose_fixes:
        chapter_by_id = {int(chapter.id): chapter for chapter in chapters}
        for issue in issues:
            if issue["severity"] != "error":
                continue
            chapter = chapter_by_id.get(int(issue["chapter_id"]))
            if chapter is None:
                continue
            excerpt = str(issue["excerpt"])
            if not excerpt or excerpt not in (chapter.content_md or ""):
                continue
            replacement = str(issue.get("suggested_fix") or "").strip() or excerpt
            session.add(
                BookProposal(
                    book_id=book.id,
                    chapter_id=chapter.id,
                    proposal_type="chapter_patch",
                    title=f"一致性修复：{str(issue['description'])[:80]}",
                    rationale="跨章一致性体检发现的高置信度错误。",
                    payload={
                        "mode": "replace_excerpt",
                        "original_excerpt": excerpt,
                        "replacement_text": replacement,
                        "issue_id": issue["id"],
                    },
                    status="pending",
                    source_job_id=job_id,
                )
            )

    if progress_callback:
        await maybe_await(progress_callback(3, 3, "写入一致性报告"))
    await session.commit()
    return report


__all__ = [
    "CITATION_RE",
    "run_consistency_check",
    "run_rule_consistency_checks",
]
