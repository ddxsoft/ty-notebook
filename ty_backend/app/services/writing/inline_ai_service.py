"""Inline AI rewriting and outline suggestion services for the book studio (M2-4).

Two streaming workflows share one shape: an ``(event_name, payload)`` async
generator that the HTTP layer serialises as SSE. Keeping the transport out of the
service means the stream can be unit tested, cancelled from a disconnecting
client, and reused by future Celery tasks.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Any, Literal, get_args

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.new_chat.context import CitationEntry, CitationRegistry
from app.agents.new_chat.tools.knowledge_base import search_knowledge_base_async
from app.config import config
from app.db import Book, BookChapter, SearchSpace
from app.services.writing.context_assembler import (
    AssembledBookContext,
    assemble_book_context,
)
from app.services.writing.llm_factory import get_writing_llm
from app.services.writing.snapshot_service import build_line_diff
from app.services.zenkb_client import get_zenkb_client
from app.services.zenkb_scope import resolve_space_zenkb_scope

logger = logging.getLogger(__name__)

InlineEditAction = Literal[
    "expand",
    "condense",
    "rewrite_academic",
    "rewrite_accessible",
    "add_evidence",
    "de_ai",
    "custom",
]

INLINE_EDIT_ACTIONS: tuple[str, ...] = get_args(InlineEditAction)

INLINE_ACTION_LABELS: dict[str, str] = {
    "expand": "扩写",
    "condense": "精简",
    "rewrite_academic": "学术化",
    "rewrite_accessible": "通俗化",
    "add_evidence": "补证据",
    "de_ai": "去 AI 味",
    "custom": "自定义",
}

INLINE_ACTION_INSTRUCTIONS: dict[str, str] = {
    "expand": (
        "扩写选中文字: 补充具体细节、机制解释或例证, 篇幅约为原文的 1.6-2.2 倍。"
        "不要引入新的事实性断言; 需要新数据时保留 TODO 占位。"
    ),
    "condense": (
        "精简选中文字: 保留全部关键信息与判断, 删除冗余修饰与重复表述,"
        " 篇幅压缩到原文的 40%-65%。"
    ),
    "rewrite_academic": (
        "学术化改写: 使用客观第三人称与严谨限定语, 明确概念边界与适用范围,"
        " 避免口语化表达与绝对化断言; 结论与证据分离表述。"
    ),
    "rewrite_accessible": (
        "通俗化改写: 用读者熟悉的日常表达替换术语堆砌, 必要的专业词首次出现时"
        "给出简短解释, 保持事实准确, 不降低信息密度。"
    ),
    "add_evidence": (
        "补证据改写: 为选中文字中的关键论断补充可核验的依据, 只能引用上下文或"
        "检索结果中真实存在的句柄 [citation:...]; 无可用证据时保留原文并插入"
        " HTML 注释占位 <!-- TODO: 需补充 主题 的原始依据 -->。"
    ),
    "de_ai": (
        "去 AI 味润色: 删除机械过渡词(总而言之/值得注意的是/不仅如此/首先其次最后)"
        "与空洞总结句, 打散对称排比, 让句长有节奏, 用具体名词替换抽象大词,"
        " 保持原意与事实不变。"
    ),
    "custom": "严格按照用户自定义指令改写选中文字, 其余要求(文风/术语/引用)不变。",
}

_EVIDENCE_QUERY_CHARS = 200

_DOCUMENT_BLOCK_RE = re.compile(r"<document>(.*?)</document>", re.DOTALL)
_TAG_RE = {
    "id": re.compile(r"<id>(.*?)</id>", re.DOTALL),
    "title": re.compile(r"<title>(.*?)</title>", re.DOTALL),
    "content": re.compile(r"<content>(.*?)</content>", re.DOTALL),
}


def validate_inline_action(
    action: str, custom_instruction: str | None
) -> tuple[str | None, str | None]:
    """Return ``(normalised_action, error_message)`` for one inline request."""
    normalized = (action or "").strip().lower()
    if normalized not in INLINE_ACTION_LABELS:
        return None, (
            f"不支持的改写动作 {action!r}; 仅支持 {', '.join(INLINE_EDIT_ACTIONS)}。"
        )
    if normalized == "custom" and not (custom_instruction or "").strip():
        return None, "custom 动作必须提供 custom_instruction。"
    return normalized, None


def _parse_document_blocks(payload: str) -> list[dict[str, str]]:
    """Parse the local knowledge-base XML string into document dicts."""
    documents: list[dict[str, str]] = []
    for block in _DOCUMENT_BLOCK_RE.findall(payload or ""):
        document: dict[str, str] = {}
        for key, pattern in _TAG_RE.items():
            match = pattern.search(block)
            document[key] = match.group(1).strip() if match else ""
        if document.get("id") or document.get("content"):
            documents.append(document)
    return documents


def _evidence_prompt_block(
    documents: list[dict[str, str]],
    zenkb_items: list[tuple[str, str, str]] | None = None,
) -> str:
    if not documents and not zenkb_items:
        return ""
    lines = ["## 可用于补证据的检索结果"]
    for document in documents:
        doc_id = document.get("id") or ""
        title = document.get("title") or "未命名文档"
        content = " ".join((document.get("content") or "").split())
        lines.append(f"### [citation:{doc_id}] {title}")
        lines.append(content[:600])
    for handle, title, content in zenkb_items or []:
        lines.append(f"### [citation:{handle}] {title} (ZenKB)")
        lines.append(" ".join((content or "").split())[:600])
    return "\n".join(lines)


async def _collect_zenkb_evidence(
    session: AsyncSession,
    *,
    search_space_id: int,
    query: str,
    citation_registry: CitationRegistry,
) -> tuple[list[tuple[str, str, str]], dict[str, dict[str, Any]]]:
    if not config.ZENKB_ENABLED:
        return [], {}
    zenkb_client = get_zenkb_client()
    if zenkb_client is None:
        return [], {}
    try:
        space_result = await session.execute(
            select(SearchSpace).where(SearchSpace.id == int(search_space_id))
        )
        space = space_result.scalars().first()
        zenkb_status = await zenkb_client.refresh_status()
        scope = resolve_space_zenkb_scope(
            zenkb_enabled=config.ZENKB_ENABLED,
            client_ready=zenkb_status.ready,
            space_collection_ids=space.zenkb_collection_ids if space else None,
            default_collection_ids=config.ZENKB_COLLECTION_IDS,
            authorized_collections=zenkb_status.collections,
        )
        if not scope.enabled:
            return [], {}
        response = await zenkb_client.search(
            query=query,
            top_k=4,
            collection_ids=list(scope.allowed_ids) or None,
        )
    except Exception as exc:
        logger.warning("Inline ZenKB evidence lookup failed: %s", exc, exc_info=True)
        return [], {}

    items: list[tuple[str, str, str]] = []
    citations: dict[str, dict[str, Any]] = {}
    hits = getattr(response, "hits", None) or (
        response.get("hits", []) if isinstance(response, dict) else []
    )
    for hit in hits:
        if isinstance(hit, dict):
            chunk_id = str(hit.get("chunk_id") or "")
            document_id = str(hit.get("document_id") or "")
            title = str(hit.get("title") or hit.get("document_title") or "ZenKB 文档")
            text = str(hit.get("text") or hit.get("content") or "")
            revision_id = hit.get("revision_id")
            collection_id = hit.get("collection_id")
            reference = hit.get("reference")
            locator = hit.get("locator")
        else:
            chunk_id = str(getattr(hit, "chunk_id", "") or "")
            document_id = str(getattr(hit, "document_id", "") or "")
            title = str(
                getattr(hit, "title", None)
                or getattr(hit, "document_title", None)
                or "ZenKB 文档"
            )
            text = str(getattr(hit, "text", None) or getattr(hit, "content", "") or "")
            revision_id = getattr(hit, "revision_id", None)
            collection_id = getattr(hit, "collection_id", None)
            reference = getattr(hit, "reference", None)
            locator = getattr(hit, "locator", None)
        if not chunk_id or not text.strip():
            continue
        entry = CitationEntry(
            source="zenkb",
            chunk_id=chunk_id,
            document_id=document_id,
            title=title,
            revision_id=str(revision_id) if revision_id else None,
            collection_id=str(collection_id) if collection_id else None,
            reference=str(reference) if reference else None,
            locator=locator if isinstance(locator, dict) else None,
        )
        handle = citation_registry.register(entry)
        citations[handle] = entry.to_dict()
        items.append((handle, title, text))
    return items, citations


async def _collect_evidence(
    session: AsyncSession,
    *,
    search_space_id: int,
    selected_text: str,
    citation_registry: CitationRegistry,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Retrieve local + optional ZenKB evidence for ``add_evidence``; degrade silently."""
    query = " ".join((selected_text or "").split())[:_EVIDENCE_QUERY_CHARS]
    if not query:
        return "", {}

    documents: list[dict[str, str]] = []
    citations: dict[str, dict[str, Any]] = {}
    try:
        raw = await search_knowledge_base_async(
            query=query,
            search_space_id=int(search_space_id),
            db_session=session,
            top_k=5,
        )
        documents = _parse_document_blocks(raw)
        for document in documents:
            doc_id = document.get("id")
            if not doc_id:
                continue
            entry = CitationEntry(
                source="local",
                chunk_id=str(doc_id),
                document_id=str(doc_id),
                title=document.get("title") or "未命名文档",
            )
            citations[str(doc_id)] = entry.to_dict()
    except Exception as exc:
        logger.warning("Inline local evidence lookup failed: %s", exc, exc_info=True)

    zenkb_items, zenkb_citations = await _collect_zenkb_evidence(
        session,
        search_space_id=search_space_id,
        query=query,
        citation_registry=citation_registry,
    )
    citations.update(zenkb_citations)
    return _evidence_prompt_block(documents, zenkb_items), citations


def _format_context(context: AssembledBookContext | None) -> str:
    if context is None:
        return ""
    return context.prompt_text or ""


def _build_inline_messages(
    *,
    action: str,
    selected_text: str,
    custom_instruction: str | None,
    context_text: str,
    evidence_text: str,
) -> list[dict[str, str]]:
    system_parts = [
        "你是 Taiyi 书籍写作台的行内改写引擎。",
        "只输出改写后的正文本身: 不要解释、不要 Markdown 代码块围栏、"
        "不要重复原文、不要写前言后记。",
        "严格遵守书稿的文风规范、禁用词清单与统一术语; 术语一律使用术语表中的统一译法。",
        "不要编造文献、数据或案例。",
    ]
    if context_text:
        system_parts.append(context_text)
    if evidence_text:
        system_parts.append(evidence_text)

    instruction = INLINE_ACTION_INSTRUCTIONS[action]
    user_parts = [f"## 改写要求\n{instruction}"]
    if action == "custom":
        user_parts.append(f"## 作者自定义指令\n{custom_instruction.strip()}")
    user_parts.append(f"## 待改写文字\n{selected_text}")
    return [
        {"role": "system", "content": "\n\n".join(system_parts)},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


async def _stream_llm_text(
    llm: Any, messages: list[dict[str, str]]
) -> AsyncIterator[str]:
    """Yield plain text deltas from any LangChain chat model."""
    stream = (
        llm.astream(messages)
        if hasattr(llm, "astream")
        else llm.ainvoke(messages)  # pragma: no cover - defensive for chat doubles
    )
    if hasattr(stream, "__aiter__"):
        async with aclosing(stream) as chunks:
            async for chunk in chunks:
                text = getattr(chunk, "content", None)
                if isinstance(text, str) and text:
                    yield text
                elif isinstance(text, list):
                    for part in text:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            yield part["text"]
        return
    response = await stream
    text = getattr(response, "content", None)
    if isinstance(text, str) and text:
        yield text


async def prepare_inline_edit_inputs(
    session: AsyncSession,
    *,
    book: Book,
    chapter: BookChapter | None,
    selected_text: str,
    action: str,
    citation_registry: CitationRegistry | None = None,
) -> tuple[AssembledBookContext, str, dict[str, dict[str, Any]]]:
    """Run all DB reads (context assembly + optional evidence) before SSE starts."""
    registry = (
        citation_registry if citation_registry is not None else CitationRegistry()
    )
    assembled = await assemble_book_context(
        session,
        book=book,
        chapter=chapter,
        selection_text=selected_text,
        citation_registry=registry,
    )
    evidence_text = ""
    evidence_citations: dict[str, dict[str, Any]] = {}
    if action == "add_evidence":
        evidence_text, evidence_citations = await _collect_evidence(
            session,
            search_space_id=int(book.search_space_id),
            selected_text=selected_text,
            citation_registry=registry,
        )
    return assembled, evidence_text, evidence_citations


async def stream_inline_edit(
    session: AsyncSession | None,
    *,
    book: Book,
    chapter: BookChapter | None,
    selected_text: str,
    action: str,
    custom_instruction: str | None = None,
    citation_registry: CitationRegistry | None = None,
    preassembled: AssembledBookContext | None = None,
    precollected_evidence: tuple[str, dict[str, dict[str, Any]]] | None = None,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Stream one inline rewrite as ``(event, payload)`` pairs."""
    normalized, error = validate_inline_action(action, custom_instruction)
    if error is not None:
        yield "error", {"message": error, "code": "invalid_action"}
        return

    yield (
        "start",
        {
            "action": normalized,
            "book_id": int(book.id),
            "chapter_id": int(chapter.id) if chapter is not None else None,
        },
    )

    registry = (
        citation_registry if citation_registry is not None else CitationRegistry()
    )
    try:
        llm = await get_writing_llm(temperature=config.WRITING_TEMPERATURE)
        if llm is None:
            yield (
                "error",
                {
                    "message": "写作模型未配置, 无法进行行内改写。",
                    "code": "llm_unavailable",
                },
            )
            return

        if preassembled is not None:
            assembled = preassembled
            evidence_text, evidence_citations = precollected_evidence or ("", {})
        else:
            if session is None:
                raise RuntimeError("session or preassembled context is required")
            (
                assembled,
                evidence_text,
                evidence_citations,
            ) = await prepare_inline_edit_inputs(
                session,
                book=book,
                chapter=chapter,
                selected_text=selected_text,
                action=normalized,
                citation_registry=registry,
            )

        if evidence_citations:
            yield "citation_map", {"citations": evidence_citations}

        merged_citations: dict[str, dict[str, Any]] = {}
        if assembled is not None and assembled.citations:
            merged_citations.update(assembled.citations)
        merged_citations.update(evidence_citations)

        messages = _build_inline_messages(
            action=normalized,
            selected_text=selected_text,
            custom_instruction=custom_instruction,
            context_text=_format_context(assembled),
            evidence_text=evidence_text,
        )

        chunks: list[str] = []
        async with aclosing(_stream_llm_text(llm, messages)) as deltas:
            async for delta in deltas:
                chunks.append(delta)
                yield "delta", {"text": delta}

        replacement = "".join(chunks).strip()
        yield (
            "done",
            {
                "replacement_text": replacement,
                "diff": build_line_diff(selected_text, replacement),
                "citations": merged_citations,
            },
        )
    except Exception as exc:
        logger.warning("Inline edit failed: %s", exc, exc_info=True)
        yield (
            "error",
            {
                "message": (str(exc) or type(exc).__name__)[:500],
                "code": "inline_edit_failed",
            },
        )


async def stream_outline_suggest(
    session: AsyncSession | None,
    *,
    book: Book,
    topic: str,
    chapter: BookChapter | None = None,
    citation_registry: CitationRegistry | None = None,
    preassembled: AssembledBookContext | None = None,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Stream two structured outline directions for a book."""
    yield (
        "start",
        {
            "book_id": int(book.id),
            "chapter_id": int(chapter.id) if chapter is not None else None,
        },
    )

    registry = (
        citation_registry if citation_registry is not None else CitationRegistry()
    )
    try:
        llm = await get_writing_llm(temperature=0.1)
        if llm is None:
            yield (
                "error",
                {
                    "message": "写作模型未配置, 无法推导大纲。",
                    "code": "llm_unavailable",
                },
            )
            return

        if preassembled is not None:
            assembled = preassembled
        else:
            if session is None:
                raise RuntimeError("session or preassembled context is required")
            assembled = await assemble_book_context(
                session,
                book=book,
                chapter=chapter,
                selection_text=topic,
                citation_registry=registry,
            )
        system = (
            "你是 Taiyi 书籍架构师。基于书稿上下文给出两套递进目录方案: "
            "方案 A 问题驱动型, 方案 B 体系递进型。"
            "每套方案给出章节清单(标题 + 一句话目标 + 建议字数), 最后列出证据空白清单。"
            "不要编造文献或数据。"
        )
        user = "\n\n".join(
            part
            for part in [
                f"## 选题\n{topic}",
                f"## 书稿上下文\n{assembled.prompt_text}" if assembled else "",
            ]
            if part
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

        chunks: list[str] = []
        async with aclosing(_stream_llm_text(llm, messages)) as deltas:
            async for delta in deltas:
                chunks.append(delta)
                yield "delta", {"text": delta}

        outline_text = "".join(chunks).strip()
        yield "done", {"outline_text": outline_text}
    except Exception as exc:
        logger.warning("Outline suggest failed: %s", exc, exc_info=True)
        yield (
            "error",
            {
                "message": (str(exc) or type(exc).__name__)[:500],
                "code": "outline_suggest_failed",
            },
        )


def format_sse(event: str, payload: dict[str, Any]) -> str:
    """Serialise one ``(event, payload)`` pair in the project's SSE convention."""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


__all__ = [
    "INLINE_ACTION_LABELS",
    "INLINE_EDIT_ACTIONS",
    "InlineEditAction",
    "format_sse",
    "prepare_inline_edit_inputs",
    "stream_inline_edit",
    "stream_outline_suggest",
    "validate_inline_action",
]
