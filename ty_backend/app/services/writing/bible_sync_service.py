"""Truth-library synchronisation for the v0.4.0 book writing studio (M3-3a).

The service reads the selected chapters, queries the existing truth library and
only *proposes* a rolling summary plus high-value entity changes. Deduplication
is case-insensitive across names and aliases, so a proposed ``弹性力学`` becomes
an ``entity_update`` of the existing ``Elasticity`` alias instead of a duplicate.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookEntity, BookProposal
from app.services.writing.ai_json import extract_json_payload
from app.services.writing.callbacks import maybe_await
from app.services.writing.entity_service import ALL_ENTITY_TYPES
from app.services.writing.llm_factory import get_writing_llm

MAX_ENTITY_PROPOSALS_PER_CHAPTER = 5
MANUAL_SUMMARY_HINT = "该章摘要已人工锁定，采纳后会覆盖人工摘要，请先确认。"


def _message_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    content = getattr(result, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text") or "") if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content)


async def _load_chapters(
    session: AsyncSession, book_id: int, chapter_ids: list[int] | None
) -> list[BookChapter]:
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    chapters = list(result.scalars().all())
    if not chapter_ids:
        return chapters
    wanted = {int(item) for item in chapter_ids}
    return [chapter for chapter in chapters if int(chapter.id) in wanted]


async def _load_entities(session: AsyncSession, book_id: int) -> list[BookEntity]:
    result = await session.execute(
        select(BookEntity)
        .where(BookEntity.book_id == book_id)
        .order_by(BookEntity.sort_order, BookEntity.id)
    )
    return list(result.scalars().all())


def _entity_index(entities: list[BookEntity]) -> dict[str, BookEntity]:
    index: dict[str, BookEntity] = {}
    for entity in entities:
        name = (entity.name or "").strip().casefold()
        if name:
            index.setdefault(name, entity)
        aliases = entity.aliases if isinstance(entity.aliases, list) else []
        for alias in aliases:
            key = str(alias).strip().casefold()
            if key:
                index.setdefault(key, entity)
    return index


def _build_prompt(chapters: list[BookChapter], entities: list[BookEntity]) -> str:
    lines = [
        "你是书稿真相库维护员。只输出 JSON，不要解释。",
        "已有真相库实体（不要重复创建，撞名/撞别名请改为更新）：",
    ]
    for entity in entities[:60]:
        aliases = entity.aliases if isinstance(entity.aliases, list) else []
        lines.append(
            f"- [{entity.entity_type}] {entity.name} | aliases={aliases} | "
            f"summary={entity.summary or ''}"
        )
    lines.append("目标章节正文：")
    for chapter in chapters:
        lines.append(
            f"## 章节 {chapter.id} · {chapter.title}\n"
            f"{(chapter.content_md or '')[:5000]}"
        )
    lines.append(
        "请输出："
        '{"summary": "四段式滚动摘要（背景/问题/方法/结论）", '
        '"entities": [{"entity_type": "glossary|concept|argument|case|'
        'figure_formula|character|world_rule|location|faction|timeline", '
        '"name": "...", "aliases": [], "summary": "...", '
        '"attributes": {}, "chapter_id": 1}]}。'
        f"每章最多 {MAX_ENTITY_PROPOSALS_PER_CHAPTER} 个实体；"
        "没有新增内容时返回空数组。"
    )
    return "\n".join(lines)


def _clean_entity_type(value: Any) -> str | None:
    candidate = str(value or "").strip().lower()
    return candidate if candidate in ALL_ENTITY_TYPES else None


def _merge_aliases(existing: BookEntity, proposed: Any) -> list[str]:
    current = [
        str(item).strip()
        for item in (existing.aliases if isinstance(existing.aliases, list) else [])
        if str(item).strip()
    ]
    seen = {alias.casefold() for alias in current}
    seen.add((existing.name or "").casefold())
    if isinstance(proposed, list):
        for raw in proposed:
            alias = str(raw).strip()
            if alias and alias.casefold() not in seen:
                current.append(alias)
                seen.add(alias.casefold())
    return current


def _merge_attributes(existing: BookEntity, proposed: Any) -> dict[str, Any]:
    merged = dict(existing.attributes if isinstance(existing.attributes, dict) else {})
    if isinstance(proposed, dict):
        merged.update(proposed)
    return merged


async def run_bible_sync(
    session: AsyncSession,
    *,
    book: Book,
    chapter_ids: list[int] | None = None,
    job_id: int | None = None,
    progress_callback: Any = None,
    is_cancelled: Any = None,
) -> list[BookProposal]:
    """Read chapters, dedupe entities, and queue summary/entity proposals."""
    chapters = await _load_chapters(session, int(book.id), chapter_ids)
    if not chapters:
        return []
    entities = await _load_entities(session, int(book.id))
    if is_cancelled and await maybe_await(is_cancelled()):
        return []

    if progress_callback:
        await maybe_await(progress_callback(1, 3, "读取章节与现有真相库"))
    model = await get_writing_llm(temperature=0.2)
    if model is None:
        return []
    response = await model.ainvoke(_build_prompt(chapters, entities))
    payload = extract_json_payload(_message_text(response))
    if not isinstance(payload, dict):
        payload = {}
    if is_cancelled and await maybe_await(is_cancelled()):
        return []

    if progress_callback:
        await maybe_await(progress_callback(2, 3, "去重并生成提案"))

    index = _entity_index(entities)
    created: list[BookProposal] = []
    per_chapter: dict[int, int] = {}
    default_chapter_id = int(chapters[0].id)
    chapter_by_id = {int(chapter.id): chapter for chapter in chapters}

    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list):
        raw_entities = []
    for raw in raw_entities:
        if not isinstance(raw, dict):
            continue
        entity_type = _clean_entity_type(raw.get("entity_type"))
        name = str(raw.get("name") or "").strip()
        if entity_type is None or not name:
            continue
        try:
            chapter_id = int(raw.get("chapter_id") or default_chapter_id)
        except (TypeError, ValueError):
            chapter_id = default_chapter_id
        if chapter_id not in chapter_by_id:
            chapter_id = default_chapter_id
        if per_chapter.get(chapter_id, 0) >= MAX_ENTITY_PROPOSALS_PER_CHAPTER:
            continue
        per_chapter[chapter_id] = per_chapter.get(chapter_id, 0) + 1

        existing = index.get(name.casefold())
        if existing is not None:
            if existing.id is None:
                # Duplicate of a brand-new entity already queued in this batch.
                continue
            aliases = _merge_aliases(existing, raw.get("aliases"))
            attributes = _merge_attributes(existing, raw.get("attributes"))
            chapter_ids_value = list(
                existing.chapter_ids if isinstance(existing.chapter_ids, list) else []
            )
            if chapter_id not in chapter_ids_value:
                chapter_ids_value.append(chapter_id)
            proposal = BookProposal(
                book_id=book.id,
                chapter_id=chapter_id,
                proposal_type="entity_update",
                target_id=existing.id,
                title=f"更新实体：{existing.name}",
                rationale=f"真相库同步在章节 {chapter_id} 命中已有实体/别名。",
                payload={
                    "name": existing.name,
                    "entity_type": existing.entity_type,
                    "aliases": aliases,
                    "summary": str(raw.get("summary") or existing.summary or ""),
                    "attributes": attributes,
                    "chapter_ids": chapter_ids_value,
                },
                status="pending",
                source_job_id=job_id,
            )
        else:
            proposal = BookProposal(
                book_id=book.id,
                chapter_id=chapter_id,
                proposal_type="entity_create",
                title=f"新增实体：{name}",
                rationale=f"真相库同步在章节 {chapter_id} 发现高价值设定。",
                payload={
                    "entity_type": entity_type,
                    "name": name,
                    "aliases": [
                        str(item).strip()
                        for item in (raw.get("aliases") or [])
                        if str(item).strip()
                    ],
                    "summary": str(raw.get("summary") or ""),
                    "attributes": (
                        raw.get("attributes")
                        if isinstance(raw.get("attributes"), dict)
                        else {}
                    ),
                    "chapter_ids": [chapter_id],
                },
                status="pending",
                source_job_id=job_id,
            )
        session.add(proposal)
        created.append(proposal)
        # Keep the in-request index current so duplicate names/aliases in the
        # same LLM response are skipped instead of producing target_id=None updates.
        if existing is None:
            placeholder = BookEntity(
                book_id=book.id,
                entity_type=entity_type,
                name=name,
                aliases=proposal.payload.get("aliases", []),
                summary=proposal.payload.get("summary", ""),
                attributes={},
                chapter_ids=[chapter_id],
                is_always_inject=False,
                sort_order=0,
                source_refs=[],
            )
            index[name.casefold()] = placeholder
            for alias in proposal.payload.get("aliases") or []:
                alias_key = str(alias).strip().casefold()
                if alias_key:
                    index.setdefault(alias_key, placeholder)

    summary_text = str(payload.get("summary") or "").strip()
    if summary_text:
        for chapter in chapters:
            rationale = f"由真相库同步为《{chapter.title}》生成滚动摘要。"
            if bool(chapter.summary_is_manual):
                rationale = f"{rationale}{MANUAL_SUMMARY_HINT}"
            summary_proposal = BookProposal(
                book_id=book.id,
                chapter_id=chapter.id,
                proposal_type="summary_update",
                title=f"更新摘要：{chapter.title}",
                rationale=rationale,
                payload={"summary": summary_text},
                status="pending",
                source_job_id=job_id,
            )
            session.add(summary_proposal)
            created.append(summary_proposal)

    if is_cancelled and await maybe_await(is_cancelled()):
        await session.rollback()
        return []
    if progress_callback:
        await maybe_await(progress_callback(3, 3, "写入提案队列"))
    await session.commit()
    return created


__all__ = [
    "MANUAL_SUMMARY_HINT",
    "MAX_ENTITY_PROPOSALS_PER_CHAPTER",
    "run_bible_sync",
]
