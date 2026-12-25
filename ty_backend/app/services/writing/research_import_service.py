"""Chat-to-Book ingestion, collision-free citation rewriting, and AI outline synthesis (v0.7.0 M2)."""

from __future__ import annotations

import hashlib
import re
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookChapterSource, BookProposal, User
from app.services.writing.ai_json import extract_json_payload
from app.services.writing.book_service import create_chapter
from app.services.writing.llm_factory import get_writing_llm
from app.services.writing.source_service import create_source
from app.services.writing.stats import recalculate_book_stats
from app.services.writing.word_count import count_book_words

_CITATION_TOKEN_RE = re.compile(r"\[citation:([A-Za-z0-9_-]+)\]")


def stable_citation_key(
    source_type: str,
    *,
    source_ref_id: str | None = None,
    locator: dict[str, Any] | None = None,
    chunk_id: str | None = None,
    document_id: str | None = None,
    fallback_key: str | None = None,
) -> str:
    """Compute a deterministic, book-wide collision-free citation key."""
    loc = locator if isinstance(locator, dict) else {}
    stype = (source_type or "").strip().lower()

    if stype == "reader_annotation":
        ann_id = loc.get("annotation_id") or source_ref_id
        if ann_id is None and chunk_id and chunk_id.startswith("ra:"):
            ann_id = chunk_id[3:]
        if ann_id is not None and str(ann_id).strip():
            raw = str(ann_id).strip()
            return raw if raw.startswith("ra-") else f"ra-{raw}"

    if stype == "reader_block":
        block_id = loc.get("block_id") or source_ref_id
        if block_id is None and chunk_id and chunk_id.startswith("rb:"):
            block_id = chunk_id[3:]
        if block_id is not None and str(block_id).strip():
            raw = str(block_id).strip()
            return raw if raw.startswith("rd-") else f"rd-{raw}"

    if stype in {"zenkb", "zenkb_chunk"}:
        seed = f"{document_id or ''}:{chunk_id or source_ref_id or fallback_key or ''}"
        digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
        return f"zk-{digest}"

    if stype in {"local_document", "local_note"}:
        ref = str(
            source_ref_id or chunk_id or document_id or fallback_key or ""
        ).strip()
        if ref:
            return ref

    if fallback_key and str(fallback_key).strip():
        return str(fallback_key).strip()
    digest = hashlib.sha256(
        f"{stype}:{document_id}:{chunk_id}:{source_ref_id}".encode()
    ).hexdigest()[:8]
    return f"src-{digest}"


def _entry_to_source_payload(
    stable_key: str,
    entry: dict[str, Any],
) -> dict[str, Any]:
    raw_source = str(entry.get("source") or entry.get("source_type") or "").lower()
    loc = entry.get("locator") if isinstance(entry.get("locator"), dict) else {}
    chunk_id = str(entry.get("chunk_id") or "").strip() or None
    document_id = str(entry.get("document_id") or "").strip() or None

    if raw_source in {"zenkb", "zenkb_chunk"}:
        source_type = "zenkb_chunk"
        source_ref_id = chunk_id or document_id or stable_key
    elif raw_source == "reader_annotation":
        source_type = "reader_annotation"
        ann_id = loc.get("annotation_id")
        if ann_id is None and chunk_id and chunk_id.startswith("ra:"):
            ann_id = chunk_id[3:]
        source_ref_id = str(ann_id) if ann_id is not None else stable_key
    elif raw_source == "reader_block":
        source_type = "reader_block"
        blk_id = loc.get("block_id")
        if blk_id is None and chunk_id and chunk_id.startswith("rb:"):
            blk_id = chunk_id[3:]
        source_ref_id = str(blk_id) if blk_id is not None else stable_key
    elif raw_source == "local_note":
        source_type = "local_note"
        source_ref_id = document_id or chunk_id or stable_key
    else:
        source_type = "local_document"
        source_ref_id = chunk_id or document_id or stable_key

    title = str(
        entry.get("title") or entry.get("document_title") or f"来源 {stable_key}"
    ).strip()[:500]
    excerpt = str(entry.get("excerpt") or entry.get("snippet") or "")
    locator_payload = dict(loc)
    if entry.get("reference"):
        locator_payload["reference"] = entry["reference"]
    if document_id and "document_id" not in locator_payload:
        locator_payload["document_id"] = document_id
    if chunk_id and "chunk_id" not in locator_payload:
        locator_payload["chunk_id"] = chunk_id

    return {
        "source_type": source_type,
        "source_ref_id": source_ref_id,
        "citation_key": stable_key,
        "title": title,
        "excerpt": excerpt,
        "locator": locator_payload or None,
        "usage_role": "evidence",
    }


def rewrite_chat_citations(
    content_md: str,
    citations_map: dict[str, dict[str, Any]] | None,
) -> tuple[str, dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Rewrite ephemeral chat handles (`zk-1`, `rd-1`) into book-wide stable keys."""
    raw_map = citations_map if isinstance(citations_map, dict) else {}
    handle_remap: dict[str, str] = {}
    rewritten_citations: dict[str, dict[str, Any]] = {}
    source_payloads: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for old_key, raw_entry in raw_map.items():
        if not isinstance(raw_entry, dict):
            continue
        raw_source = str(
            raw_entry.get("source") or raw_entry.get("source_type") or ""
        ).lower()
        new_key = stable_citation_key(
            raw_source,
            source_ref_id=str(raw_entry.get("source_ref_id") or "") or None,
            locator=raw_entry.get("locator")
            if isinstance(raw_entry.get("locator"), dict)
            else None,
            chunk_id=str(raw_entry.get("chunk_id") or "") or None,
            document_id=str(raw_entry.get("document_id") or "") or None,
            fallback_key=old_key,
        )
        handle_remap[old_key] = new_key
        rewritten_citations[new_key] = dict(raw_entry)
        if new_key not in seen_keys:
            seen_keys.add(new_key)
            source_payloads.append(_entry_to_source_payload(new_key, raw_entry))

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        mapped = handle_remap.get(key, key)
        return f"[citation:{mapped}]"

    rewritten_md = _CITATION_TOKEN_RE.sub(_replace, content_md or "")
    return rewritten_md, rewritten_citations, source_payloads


async def import_chat_sources(
    session: AsyncSession,
    book: Book,
    *,
    title: str,
    content_md: str,
    chapter_id: int | None = None,
    usage_role: str = "evidence",
    author_note: str | None = None,
    include_citations: bool = True,
    citations: dict[str, dict[str, Any]] | None = None,
    source_ref_id: str | None = None,
) -> list[BookChapterSource]:
    """Persist a chat synthesis (and optionally its cited sources) into the book."""
    rewritten_md, _, cited_payloads = rewrite_chat_citations(content_md, citations)
    created: list[BookChapterSource] = []

    synthesis = await create_source(
        session,
        int(book.id),
        {
            "chapter_id": chapter_id,
            "source_type": "chat_synthesis",
            "source_ref_id": source_ref_id,
            "title": title,
            "excerpt": rewritten_md[:4000],
            "usage_role": usage_role,
            "author_note": author_note,
        },
    )
    created.append(synthesis)

    if include_citations:
        for payload in cited_payloads:
            src = await create_source(
                session,
                int(book.id),
                {**payload, "chapter_id": chapter_id},
            )
            created.append(src)
    return created


async def create_draft_chapter_from_chat(
    session: AsyncSession,
    book: Book,
    *,
    title: str,
    content_md: str,
    parent_id: int | None = None,
    node_kind: str = "chapter",
    status: str = "drafting",
    citations: dict[str, dict[str, Any]] | None = None,
) -> tuple[BookChapter, list[BookChapterSource]]:
    """Create a brand-new draft chapter with collision-free citations and sources."""
    rewritten_md, rewritten_citations, cited_payloads = rewrite_chat_citations(
        content_md, citations
    )
    chapter = await create_chapter(
        session,
        book,
        {
            "title": title,
            "parent_id": parent_id,
            "node_kind": node_kind,
            "status": status,
            "content_md": rewritten_md,
        },
    )
    chapter.citations_json = rewritten_citations
    chapter.word_count = count_book_words(rewritten_md)
    await session.flush()
    await recalculate_book_stats(session, book)
    await session.commit()
    await session.refresh(chapter)

    sources: list[BookChapterSource] = []
    for payload in cited_payloads:
        src = await create_source(
            session,
            int(book.id),
            {**payload, "chapter_id": int(chapter.id)},
        )
        sources.append(src)
    return chapter, sources


def _fallback_outline_preview(
    research_text: str,
    book_type: str,
    citation_keys: list[str],
) -> dict[str, Any]:
    lines = [
        line.strip() for line in (research_text or "").splitlines() if line.strip()
    ]
    headings = [line.lstrip("#").strip() for line in lines if line.startswith("#")]
    title = headings[0][:120] if headings else "研究综合书稿"
    chapters: list[dict[str, Any]] = []
    if len(headings) >= 2:
        for idx, heading in enumerate(headings[:8], start=1):
            chapters.append(
                {
                    "chapter_key": f"ch-{idx:02d}",
                    "parent_key": None,
                    "node_kind": "chapter",
                    "level": 1,
                    "title": heading[:200],
                    "outline_brief": "",
                    "beat_sheet": [],
                    "citation_keys": citation_keys if idx == 1 else [],
                }
            )
    else:
        chapters.append(
            {
                "chapter_key": "ch-01",
                "parent_key": None,
                "node_kind": "chapter",
                "level": 1,
                "title": title,
                "outline_brief": (research_text or "")[:300],
                "beat_sheet": [],
                "citation_keys": citation_keys,
            }
        )
    return {
        "title": title,
        "book_type": book_type,
        "description": (research_text or "")[:400],
        "chapters": chapters,
    }


async def preview_book_from_research(
    *,
    research_text: str,
    citations: dict[str, dict[str, Any]] | None = None,
    book_type: str = "nonfiction",
    target_book_title: str | None = None,
) -> dict[str, Any]:
    """Use the writing LLM to propose a structured multi-level outline without writing to DB."""
    rewritten_md, rewritten_citations, _ = rewrite_chat_citations(
        research_text, citations
    )
    citation_keys = list(rewritten_citations.keys())
    prompt = (
        "你是专业图书策划编辑。请根据下方研究综合内容，提炼一份结构清晰的书稿/章节大纲，"
        "严格返回一个 JSON 对象（不要包含 Markdown 代码块之外的多余文字），格式如下：\n"
        '{"title": "建议书名", "book_type": "nonfiction|technical|academic|fiction", '
        '"description": "一句话简介", "chapters": [{"chapter_key": "p-01", "parent_key": null, '
        '"node_kind": "part|chapter|section", "level": 1, "title": "标题", '
        '"outline_brief": "细纲", "beat_sheet": [], "citation_keys": []}]}\n'
        f"偏好书型: {book_type}\n"
        + (
            f"目标已有书名（将作为追加大纲）: {target_book_title}\n"
            if target_book_title
            else ""
        )
        + (f"可用持久引用键: {', '.join(citation_keys)}\n" if citation_keys else "")
        + f"\n研究内容:\n{rewritten_md[:8000]}"
    )

    llm = get_writing_llm()
    if llm is None:
        return _fallback_outline_preview(rewritten_md, book_type, citation_keys)

    try:
        response = await llm.ainvoke(prompt)
        raw_content = getattr(response, "content", str(response))
        if isinstance(raw_content, list):
            raw_content = "\n".join(str(part) for part in raw_content)
        parsed = extract_json_payload(str(raw_content))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("chapters"), list):
            return _fallback_outline_preview(rewritten_md, book_type, citation_keys)
        return {
            "title": str(parsed.get("title") or target_book_title or "研究综合书稿")[
                :500
            ],
            "book_type": str(parsed.get("book_type") or book_type),
            "description": str(parsed.get("description") or "")[:1000],
            "chapters": parsed["chapters"],
        }
    except Exception:
        return _fallback_outline_preview(rewritten_md, book_type, citation_keys)


async def apply_book_from_research(
    session: AsyncSession,
    user: User,
    *,
    search_space_id: int,
    mode: str,
    title: str,
    chapters: list[dict[str, Any]],
    research_text: str = "",
    citations: dict[str, dict[str, Any]] | None = None,
    book_type: str = "nonfiction",
    description: str | None = None,
    target_book: Book | None = None,
) -> dict[str, Any]:
    """Create a new book or submit a strict HITL append-only proposal to an existing book."""
    rewritten_md, _, cited_payloads = rewrite_chat_citations(research_text, citations)

    # Map chapter_key -> list of citation_keys for source binding
    sources_to_create: list[dict[str, Any]] = []
    if rewritten_md.strip():
        sources_to_create.append(
            {
                "source_type": "chat_synthesis",
                "title": f"研究综述 · {title}"[:500],
                "excerpt": rewritten_md[:4000],
                "usage_role": "background",
                "chapter_key": None,
            }
        )

    citation_to_chapter_key: dict[str, str | None] = {}
    for ch in chapters:
        ch_key = str(ch.get("chapter_key") or "").strip()
        for ck in ch.get("citation_keys") or []:
            citation_to_chapter_key.setdefault(str(ck), ch_key or None)

    for payload in cited_payloads:
        ck = str(payload.get("citation_key") or "")
        sources_to_create.append(
            {
                **payload,
                "chapter_key": citation_to_chapter_key.get(ck),
            }
        )

    if mode == "append":
        if target_book is None:
            raise ValueError("target_book_id is required when mode is 'append'")
        proposal = BookProposal(
            book_id=int(target_book.id),
            chapter_id=None,
            proposal_type="outline_update",
            target_id=None,
            title=f"从研究结论追加大纲：{title}"[:300],
            rationale="由首页研究结论提炼生成，采纳后将仅追加新章节与关联素材，不覆盖既有章节。",
            payload={
                "mode": "append",
                "chapters": chapters,
                "sources_to_create": sources_to_create,
            },
            status="pending",
        )
        session.add(proposal)
        await session.commit()
        await session.refresh(proposal)
        return {
            "mode": "append",
            "book_id": int(target_book.id),
            "proposal_id": int(proposal.id),
            "created_chapter_ids": [],
        }

    # mode == "create_new"
    new_book = Book(
        search_space_id=int(search_space_id),
        created_by_id=user.id,
        title=title.strip()[:500],
        book_type=book_type,
        language="zh-CN",
        status="planning",
        description=description or "",
        style_guide={},
        source_scope={},
        cover_config={},
    )
    session.add(new_book)
    await session.flush()

    key_to_chapter: dict[str, BookChapter] = {}
    created_ids: list[int] = []
    for idx, entry in enumerate(chapters):
        ch_key = str(entry.get("chapter_key") or f"ch-{idx + 1:02d}").strip()
        parent_key = str(entry.get("parent_key") or "").strip() or None
        parent_obj = key_to_chapter.get(parent_key) if parent_key else None
        chapter = BookChapter(
            book_id=int(new_book.id),
            parent_id=int(parent_obj.id) if parent_obj is not None else None,
            chapter_key=ch_key,
            node_kind=str(entry.get("node_kind") or "chapter"),
            order_index=idx,
            level=int(
                entry.get("level") or (parent_obj.level + 1 if parent_obj else 1)
            ),
            title=str(entry.get("title") or ch_key).strip()[:500],
            status="outlined",
            outline_brief=entry.get("outline_brief"),
            beat_sheet=list(entry.get("beat_sheet") or []),
            content_md="",
            summary=None,
            summary_is_manual=False,
            citations_json={},
            word_count=0,
            content_hash="",
            version=1,
        )
        session.add(chapter)
        await session.flush()
        key_to_chapter[ch_key] = chapter
        created_ids.append(int(chapter.id))

    await recalculate_book_stats(session, new_book)
    await session.commit()

    for src_payload in sources_to_create:
        bind_key = src_payload.get("chapter_key")
        bind_ch = key_to_chapter.get(bind_key) if bind_key else None
        clean_payload = {k: v for k, v in src_payload.items() if k != "chapter_key"}
        clean_payload["chapter_id"] = int(bind_ch.id) if bind_ch is not None else None
        await create_source(session, int(new_book.id), clean_payload)

    return {
        "mode": "create_new",
        "book_id": int(new_book.id),
        "proposal_id": None,
        "created_chapter_ids": created_ids,
    }
