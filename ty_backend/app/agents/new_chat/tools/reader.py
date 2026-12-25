"""Read-only Reader Library & Annotation tools for Taiyi DeepAgent (v0.7.0 M2).

Every call opens its own short session from ``context.session_maker`` and
strictly filters by ``ctx.search_space_id`` and ``ReaderItem.parse_status == "ready"``.
Returned passages and annotations are registered into ``ctx.citation_registry``
under the ``rd`` prefix (e.g. ``[citation:rd-1]``).
"""

from __future__ import annotations

import re
from html import escape
from typing import Any

from langchain.tools import ToolRuntime, tool
from sqlalchemy import or_, select

from app.agents.new_chat.context import CitationEntry, TaiyiContext
from app.db import (
    BlockTranslation,
    ReaderAnnotation,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
)

READER_TOOL_NAMES = frozenset({"search_reader_library", "read_reader_blocks"})

_NO_SESSION_MESSAGE = "当前运行环境缺少数据库会话，阅读器检索工具不可用。"
_TOKEN_SPLIT_RE = re.compile(r"[\s,，。；;、：:!?！？()（）\[\]【】\"'“”‘’/\\|]+")


def _escape_attr(value: Any) -> str:
    return escape(str(value), quote=True)


def _escape_cdata(value: Any) -> str:
    return str(value).replace("]]>", "]]]]><![CDATA[>")


def _split_terms(query: str) -> list[str]:
    raw = str(query or "").strip()
    if not raw:
        return []
    parts = [part.strip() for part in _TOKEN_SPLIT_RE.split(raw) if part.strip()]
    terms: list[str] = []
    seen: set[str] = set()
    for part in parts:
        key = part.casefold()
        if key not in seen:
            seen.add(key)
            terms.append(part)
        if len(terms) >= 6:
            break
    if not terms:
        terms.append(raw)
    return terms


def _score_text(text: str, terms: list[str], weight: float = 1.0) -> float:
    if not text:
        return 0.0
    lowered = text.casefold()
    hits = sum(1 for term in terms if term.casefold() in lowered)
    return hits * weight


def create_search_reader_library_tool():
    @tool
    async def search_reader_library(
        runtime: ToolRuntime[TaiyiContext],
        query: str,
        scope: str = "all",
        reader_item_id: int | None = None,
        kind: str | None = None,
        tag: str | None = None,
        limit: int = 8,
    ) -> str:
        """检索当前空间的阅读器书籍、双语译文与高亮批注卡片，返回可验证的 [citation:rd-N] 句柄。"""
        ctx = runtime.context
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE

        terms = _split_terms(query)
        if not terms and not kind and not tag:
            return "请提供检索关键词、批注分类或标签。"

        normalized_scope = (scope or "all").strip().lower()
        if normalized_scope not in {"all", "blocks", "annotations"}:
            normalized_scope = "all"
        top_n = max(1, min(int(limit or 8), 15))

        candidates: list[tuple[float, dict[str, Any]]] = []

        async with ctx.session_maker() as db:
            item_stmt = select(ReaderItem).where(
                ReaderItem.search_space_id == int(ctx.search_space_id),
                ReaderItem.parse_status == "ready",
            )
            if reader_item_id is not None:
                item_stmt = item_stmt.where(ReaderItem.id == int(reader_item_id))
            ready_items = list((await db.execute(item_stmt)).scalars().all())
            if not ready_items:
                return "<reader_results count='0'>当前空间尚无已解析就绪的阅读书籍或文章。</reader_results>"

            items_by_id = {int(item.id): item for item in ready_items}
            ready_ids = list(items_by_id.keys())

            chapters_res = await db.execute(
                select(ReaderChapter).where(ReaderChapter.reader_item_id.in_(ready_ids))
            )
            chapters_by_id = {int(c.id): c for c in chapters_res.scalars().all()}

            # 1) Search annotations
            if normalized_scope in {"all", "annotations"}:
                ann_stmt = select(ReaderAnnotation).where(
                    ReaderAnnotation.search_space_id == int(ctx.search_space_id),
                    ReaderAnnotation.reader_item_id.in_(ready_ids),
                )
                if kind:
                    ann_stmt = ann_stmt.where(
                        ReaderAnnotation.kind == kind.strip().lower()
                    )
                ann_rows = list((await db.execute(ann_stmt)).scalars().all())
                tag_needle = tag.strip().casefold() if tag else None
                for ann in ann_rows:
                    if tag_needle and not any(
                        str(t).strip().casefold() == tag_needle
                        for t in (ann.tags or [])
                    ):
                        continue
                    item = items_by_id.get(int(ann.reader_item_id))
                    if item is None:
                        continue
                    chapter = (
                        chapters_by_id.get(int(ann.chapter_id))
                        if ann.chapter_id is not None
                        else None
                    )
                    score = 0.0
                    if terms:
                        score += _score_text(ann.quote_text, terms, 1.5)
                        score += _score_text(ann.note_text, terms, 1.8)
                        score += _score_text(
                            " ".join(str(t) for t in (ann.tags or [])), terms, 1.4
                        )
                        score += _score_text(item.title, terms, 0.8)
                        if score <= 0:
                            continue
                    else:
                        score = 1.5
                    # Slight boost for curated annotations
                    score += 0.35
                    candidates.append(
                        (
                            score,
                            {
                                "source": "reader_annotation",
                                "chunk_id": f"ra:{ann.id}",
                                "item": item,
                                "chapter": chapter,
                                "block_id": ann.block_id,
                                "annotation": ann,
                                "source_text": ann.quote_text,
                                "translated_text": None,
                            },
                        )
                    )

            # 2) Search blocks & translations
            if normalized_scope in {"all", "blocks"} and terms and not kind and not tag:
                block_conds = [ReaderBlock.source_text.ilike(f"%{t}%") for t in terms]
                matched_blocks_res = await db.execute(
                    select(ReaderBlock)
                    .where(
                        ReaderBlock.reader_item_id.in_(ready_ids),
                        or_(*block_conds),
                    )
                    .limit(top_n * 6)
                )
                blocks_map: dict[int, ReaderBlock] = {
                    int(b.id): b for b in matched_blocks_res.scalars().all()
                }

                trans_conds = [
                    BlockTranslation.translated_text.ilike(f"%{t}%") for t in terms
                ]
                matched_trans_res = await db.execute(
                    select(BlockTranslation)
                    .where(
                        BlockTranslation.reader_item_id.in_(ready_ids),
                        or_(*trans_conds),
                    )
                    .limit(top_n * 6)
                )
                trans_by_block: dict[int, BlockTranslation] = {}
                missing_block_ids: set[int] = set()
                for tr in matched_trans_res.scalars().all():
                    b_id = int(tr.block_id)
                    existing_tr = trans_by_block.get(b_id)
                    if existing_tr is None or (
                        tr.is_user_edited and not existing_tr.is_user_edited
                    ):
                        trans_by_block[b_id] = tr
                    if b_id not in blocks_map:
                        missing_block_ids.add(b_id)

                if missing_block_ids:
                    extra_res = await db.execute(
                        select(ReaderBlock).where(
                            ReaderBlock.id.in_(sorted(missing_block_ids))
                        )
                    )
                    for b in extra_res.scalars().all():
                        blocks_map[int(b.id)] = b

                # Hydrate translations for blocks that matched only on source_text
                unhydrated = [
                    b_id for b_id in blocks_map if b_id not in trans_by_block
                ]
                if unhydrated:
                    tr_res = await db.execute(
                        select(BlockTranslation)
                        .where(BlockTranslation.block_id.in_(unhydrated))
                        .order_by(BlockTranslation.is_user_edited.desc())
                    )
                    for tr in tr_res.scalars().all():
                        trans_by_block.setdefault(int(tr.block_id), tr)

                for b_id, block in blocks_map.items():
                    item = items_by_id.get(int(block.reader_item_id))
                    if item is None:
                        continue
                    chapter = chapters_by_id.get(int(block.chapter_id))
                    tr = trans_by_block.get(b_id)
                    score = _score_text(block.source_text, terms, 1.2)
                    if tr is not None:
                        score += _score_text(tr.translated_text, terms, 1.2)
                    score += _score_text(item.title, terms, 0.5)
                    if chapter is not None:
                        score += _score_text(chapter.title, terms, 0.5)
                    if score <= 0:
                        continue
                    candidates.append(
                        (
                            score,
                            {
                                "source": "reader_block",
                                "chunk_id": f"rb:{block.id}",
                                "item": item,
                                "chapter": chapter,
                                "block_id": int(block.id),
                                "order_index": int(block.order_index),
                                "annotation": None,
                                "source_text": block.source_text,
                                "translated_text": tr.translated_text if tr else None,
                                "locator_extra": block.locator
                                if isinstance(block.locator, dict)
                                else {},
                            },
                        )
                    )

        candidates.sort(key=lambda pair: pair[0], reverse=True)
        selected = candidates[:top_n]
        if not selected:
            return "<reader_results count='0'>未在当前空间阅读书库或批注中找到匹配内容。</reader_results>"

        lines = [f"<reader_results count='{len(selected)}'>"]
        for score, hit in selected:
            item: ReaderItem = hit["item"]
            chapter: ReaderChapter | None = hit["chapter"]
            ann: ReaderAnnotation | None = hit["annotation"]
            locator: dict[str, Any] = {
                "reader_item_id": int(item.id),
                "chapter_id": int(chapter.id) if chapter is not None else None,
                "chapter_title": chapter.title if chapter is not None else None,
                "block_id": hit["block_id"],
                "order_index": hit.get("order_index"),
                "annotation_id": int(ann.id) if ann is not None else None,
                "target_side": ann.target_side if ann is not None else "source",
                **(hit.get("locator_extra") or {}),
            }
            entry = CitationEntry(
                source=hit["source"],
                chunk_id=hit["chunk_id"],
                document_id=str(item.id),
                title=item.title,
                locator=locator,
                score=round(score, 3),
            )
            handle = ctx.citation_registry.register(entry, prefix="rd")
            chapter_attr = (
                f" chapter='{_escape_attr(chapter.title)}'"
                if chapter is not None
                else ""
            )
            kind_attr = f" kind='{_escape_attr(ann.kind)}'" if ann is not None else ""
            lines.append(
                f"  <reader_hit citation='[citation:{handle}]' source='{_escape_attr(hit['source'])}'"
                f" book='{_escape_attr(item.title)}'{chapter_attr}{kind_attr}>"
            )
            lines.append(
                f"    <excerpt><![CDATA[{_escape_cdata((hit['source_text'] or '')[:800])}]]></excerpt>"
            )
            if hit.get("translated_text"):
                lines.append(
                    f"    <translation><![CDATA[{_escape_cdata(str(hit['translated_text'])[:800])}]]></translation>"
                )
            if ann is not None and ann.note_text:
                lines.append(
                    f"    <annotation_note><![CDATA[{_escape_cdata(ann.note_text[:600])}]]></annotation_note>"
                )
            lines.append("  </reader_hit>")
        lines.append("</reader_results>")
        return "\n".join(lines)

    return search_reader_library


def create_read_reader_blocks_tool():
    @tool
    async def read_reader_blocks(
        runtime: ToolRuntime[TaiyiContext],
        citation_handle: str | None = None,
        reader_item_id: int | None = None,
        chapter_id: int | None = None,
        block_id: int | None = None,
        window: int = 3,
    ) -> str:
        """按 [citation:rd-N] 句柄或书目/章节/段落 ID 精读相邻上下文（含译文与批注）。"""
        ctx = runtime.context
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE

        span = max(0, min(int(window or 3), 8))
        target_item_id = reader_item_id
        target_chapter_id = chapter_id
        target_block_id = block_id

        if citation_handle:
            cleaned = citation_handle.strip()
            if cleaned.startswith("[citation:") and cleaned.endswith("]"):
                cleaned = cleaned[len("[citation:") : -1].strip()
            entry = ctx.citation_registry.get(cleaned)
            if entry is None:
                return f"未在当前会话中找到引用句柄 {citation_handle!r}。"
            loc = entry.locator if isinstance(entry.locator, dict) else {}
            if target_item_id is None and loc.get("reader_item_id") is not None:
                target_item_id = int(loc["reader_item_id"])
            if target_chapter_id is None and loc.get("chapter_id") is not None:
                target_chapter_id = int(loc["chapter_id"])
            if target_block_id is None and loc.get("block_id") is not None:
                target_block_id = int(loc["block_id"])

        if target_item_id is None:
            return "请提供 citation_handle 或 reader_item_id。"

        async with ctx.session_maker() as db:
            item = await db.get(ReaderItem, int(target_item_id))
            if (
                item is None
                or int(item.search_space_id) != int(ctx.search_space_id)
                or item.parse_status != "ready"
            ):
                return f"无权访问或阅读项 #{target_item_id} 不存在/尚未就绪。"

            anchor: ReaderBlock | None = None
            if target_block_id is not None:
                anchor = await db.get(ReaderBlock, int(target_block_id))
                if anchor is None or int(anchor.reader_item_id) != int(item.id):
                    return f"段落 #{target_block_id} 不属于阅读项 #{item.id}。"
                target_chapter_id = int(anchor.chapter_id)

            if target_chapter_id is None:
                first_ch = (
                    await db.execute(
                        select(ReaderChapter)
                        .where(ReaderChapter.reader_item_id == int(item.id))
                        .order_by(ReaderChapter.order_index.asc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if first_ch is None:
                    return "该书目尚无章节内容。"
                target_chapter_id = int(first_ch.id)

            chapter = await db.get(ReaderChapter, int(target_chapter_id))
            if chapter is None or int(chapter.reader_item_id) != int(item.id):
                return f"章节 #{target_chapter_id} 不属于阅读项 #{item.id}。"

            blk_stmt = select(ReaderBlock).where(
                ReaderBlock.chapter_id == int(chapter.id)
            )
            if anchor is not None:
                blk_stmt = blk_stmt.where(
                    ReaderBlock.order_index >= int(anchor.order_index) - span,
                    ReaderBlock.order_index <= int(anchor.order_index) + span,
                )
            blk_stmt = blk_stmt.order_by(ReaderBlock.order_index.asc()).limit(
                span * 2 + 1
            )
            blocks = list((await db.execute(blk_stmt)).scalars().all())
            if not blocks:
                return "该章节区间内没有段落内容。"

            block_ids = [int(b.id) for b in blocks]
            trans_map: dict[int, BlockTranslation] = {}
            tr_res = await db.execute(
                select(BlockTranslation)
                .where(BlockTranslation.block_id.in_(block_ids))
                .order_by(BlockTranslation.is_user_edited.desc())
            )
            for tr in tr_res.scalars().all():
                trans_map.setdefault(int(tr.block_id), tr)

            ann_map: dict[int, list[ReaderAnnotation]] = {}
            ann_res = await db.execute(
                select(ReaderAnnotation).where(
                    ReaderAnnotation.block_id.in_(block_ids),
                    ReaderAnnotation.search_space_id == int(ctx.search_space_id),
                )
            )
            for ann in ann_res.scalars().all():
                if ann.block_id is not None:
                    ann_map.setdefault(int(ann.block_id), []).append(ann)

        lines = [
            f"<reader_passage book='{_escape_attr(item.title)}' chapter='{_escape_attr(chapter.title)}'>"
        ]
        for blk in blocks:
            b_id = int(blk.id)
            locator: dict[str, Any] = {
                "reader_item_id": int(item.id),
                "chapter_id": int(chapter.id),
                "chapter_title": chapter.title,
                "block_id": b_id,
                "order_index": int(blk.order_index),
                **(blk.locator if isinstance(blk.locator, dict) else {}),
            }
            handle = ctx.citation_registry.register(
                CitationEntry(
                    source="reader_block",
                    chunk_id=f"rb:{b_id}",
                    document_id=str(item.id),
                    title=item.title,
                    locator=locator,
                ),
                prefix="rd",
            )
            lines.append(
                f"  <block citation='[citation:{handle}]' order='{blk.order_index}'>"
            )
            lines.append(
                f"    <source><![CDATA[{_escape_cdata(blk.source_text)}]]></source>"
            )
            tr = trans_map.get(b_id)
            if tr is not None:
                lines.append(
                    f"    <translation><![CDATA[{_escape_cdata(tr.translated_text)}]]></translation>"
                )
            for ann in ann_map.get(b_id, []):
                lines.append(
                    f"    <annotation kind='{_escape_attr(ann.kind)}'><![CDATA[{_escape_cdata(ann.note_text or ann.quote_text)}]]></annotation>"
                )
            lines.append("  </block>")
        lines.append("</reader_passage>")
        return "\n".join(lines)

    return read_reader_blocks


__all__ = [
    "READER_TOOL_NAMES",
    "create_read_reader_blocks_tool",
    "create_search_reader_library_tool",
]
