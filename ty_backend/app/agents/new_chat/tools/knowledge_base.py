"""
Knowledge base search tool for the Taiyi agent.

This module provides:
- Document type constants and normalization
- Async knowledge base search across local documents
- Document formatting for LLM context
- Tool factory for creating search_knowledge_base tools
"""

import json
from datetime import datetime
from typing import Any

from langchain.tools import ToolRuntime, tool
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.new_chat.context import TaiyiContext
from app.services.knowledge_base_service import KnowledgeBaseService

# =============================================================================
# Document Type Constants and Normalization
# =============================================================================

# Canonical document types supported by local ingestion
_ALL_DOCUMENT_TYPES: list[str] = [
    "FILE",
    "NOTE",
]


def _normalize_document_types(document_types: list[str] | None) -> list[str]:
    """
    Normalize document types provided by the model.

    - Drops unknown values.
    - If None/empty, defaults to searching across all known document types.
    """
    if not document_types:
        return list(_ALL_DOCUMENT_TYPES)

    normalized: list[str] = []
    for raw in document_types:
        t = (raw or "").strip().upper()
        if not t:
            continue
        normalized.append(t)

    # de-dupe while preserving order + filter unknown
    seen: set[str] = set()
    out: list[str] = []
    for t in normalized:
        if t in seen:
            continue
        if t not in _ALL_DOCUMENT_TYPES:
            continue
        seen.add(t)
        out.append(t)
    return out if out else list(_ALL_DOCUMENT_TYPES)


# =============================================================================
# Document Formatting
# =============================================================================


def format_documents_for_context(documents: list[dict[str, Any]]) -> str:
    """
    Format retrieved documents into a readable context string for the LLM.

    Args:
        documents: List of document dictionaries from knowledge base search

    Returns:
        Formatted string with document contents and metadata
    """
    if not documents:
        return ""

    # Group chunks by document id (preferred) to produce the XML structure.
    #
    # IMPORTANT: Knowledge base search returns document-grouped results of the form:
    #   {
    #     "document": {...},
    #     "chunks": [{"chunk_id": 123, "content": "..."}, ...],
    #     "source": "FILE" | "NOTE"
    #   }
    #
    # We must preserve chunk_id so citations like [citation:123] are possible.
    grouped: dict[str, dict[str, Any]] = {}

    for doc in documents:
        document_info = (doc.get("document") or {}) if isinstance(doc, dict) else {}
        metadata = (
            (document_info.get("metadata") or {})
            if isinstance(document_info, dict)
            else {}
        )
        if not metadata and isinstance(doc, dict):
            # Some result shapes may place metadata at the top level.
            metadata = doc.get("metadata") or {}

        source = (
            (doc.get("source") if isinstance(doc, dict) else None)
            or metadata.get("document_type")
            or "UNKNOWN"
        )

        # Document identity (prefer document_id; otherwise fall back to type+title+url)
        document_id_val = document_info.get("id")
        title = (
            document_info.get("title") or metadata.get("title") or "Untitled Document"
        )
        url = (
            metadata.get("url")
            or metadata.get("source")
            or metadata.get("page_url")
            or ""
        )

        doc_key = (
            str(document_id_val)
            if document_id_val is not None
            else f"{source}::{title}::{url}"
        )

        if doc_key not in grouped:
            grouped[doc_key] = {
                "document_id": document_id_val
                if document_id_val is not None
                else doc_key,
                "document_type": metadata.get("document_type") or source,
                "title": title,
                "url": url,
                "metadata": metadata,
                "chunks": [],
            }

        # Prefer document-grouped chunks if available
        chunks_list = doc.get("chunks") if isinstance(doc, dict) else None
        if isinstance(chunks_list, list) and chunks_list:
            for ch in chunks_list:
                if not isinstance(ch, dict):
                    continue
                chunk_id = ch.get("chunk_id") or ch.get("id")
                content = (ch.get("content") or "").strip()
                if not content:
                    continue
                grouped[doc_key]["chunks"].append(
                    {"chunk_id": chunk_id, "content": content}
                )
            continue

        # Fallback: treat this as a flat chunk-like object
        if not isinstance(doc, dict):
            continue
        chunk_id = doc.get("chunk_id") or doc.get("id")
        content = (doc.get("content") or "").strip()
        if not content:
            continue
        grouped[doc_key]["chunks"].append({"chunk_id": chunk_id, "content": content})

    # Render XML expected by citation instructions
    parts: list[str] = []
    for g in grouped.values():
        metadata_json = json.dumps(g["metadata"], ensure_ascii=False)

        parts.append("<document>")
        parts.append("<document_metadata>")
        parts.append(f"  <document_id>{g['document_id']}</document_id>")
        parts.append(f"  <document_type>{g['document_type']}</document_type>")
        parts.append(f"  <title><![CDATA[{g['title']}]]></title>")
        parts.append(f"  <url><![CDATA[{g['url']}]]></url>")
        parts.append(f"  <metadata_json><![CDATA[{metadata_json}]]></metadata_json>")
        parts.append("</document_metadata>")
        parts.append("")
        parts.append("<document_content>")

        for ch in g["chunks"]:
            ch_content = ch["content"]
            ch_id = ch["chunk_id"]
            if ch_id is None:
                parts.append(f"  <chunk><![CDATA[{ch_content}]]></chunk>")
            else:
                parts.append(f"  <chunk id='{ch_id}'><![CDATA[{ch_content}]]></chunk>")

        parts.append("</document_content>")
        parts.append("</document>")
        parts.append("")

    return "\n".join(parts).strip()


# =============================================================================
# Knowledge Base Search
# =============================================================================


async def search_knowledge_base_async(
    query: str,
    search_space_id: int,
    db_session: AsyncSession,
    document_types: list[str] | None = None,
    top_k: int = 10,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    user_id: Any | None = None,
) -> str:
    """
    Search the user's knowledge base for relevant documents.

    This is the async implementation that searches across local document types.

    Args:
        query: The search query
        search_space_id: The user's search space ID
        db_session: Database session
        document_types: Optional list of document types to search. If omitted, searches all.
        top_k: Number of results to retrieve per document type
        start_date: Optional start datetime (UTC) for filtering documents
        end_date: Optional end datetime (UTC) for filtering documents

    Returns:
        Formatted string with search results
    """
    if user_id is not None:
        # Authorization happens before any retriever/LLM/tool work and outside
        # the per-type catch below, so a denial never becomes an empty result.
        from app.db import Permission, User
        from app.utils.rbac import check_permission

        user = await db_session.get(User, user_id)
        if user is None or not user.is_active:
            raise PermissionError("inactive user")
        await check_permission(
            db_session,
            user,
            search_space_id,
            Permission.DOCUMENTS_READ.value,
            "You don't have permission to read documents in this search space",
        )

    all_documents = []

    # Resolve date range (default last 2 years)
    from app.agents.new_chat.utils import resolve_date_range

    resolved_start_date, resolved_end_date = resolve_date_range(
        start_date=start_date,
        end_date=end_date,
    )

    document_types = _normalize_document_types(document_types)
    kb_service = KnowledgeBaseService(db_session)

    for doc_type in document_types:
        try:
            documents = await kb_service.search_documents(
                query_text=query,
                search_space_id=search_space_id,
                top_k=top_k,
                document_type=doc_type,
                start_date=resolved_start_date,
                end_date=resolved_end_date,
            )
            all_documents.extend(documents)
        except Exception as e:
            from fastapi import HTTPException

            if isinstance(e, HTTPException) and e.status_code in (401, 403):
                raise
            print(f"Error searching document type {doc_type}: {e}")
            continue

    # Stable document ID is the only dedup key: equal text from different
    # sources must retain both citations.
    seen_doc_ids: set[Any] = set()
    deduplicated: list[dict[str, Any]] = []
    for doc in all_documents:
        doc_id = doc.get("document_id") or (doc.get("document", {}) or {}).get("id")
        if doc_id is not None and doc_id in seen_doc_ids:
            continue
        if doc_id is not None:
            seen_doc_ids.add(doc_id)
        deduplicated.append(doc)

    return format_documents_for_context(deduplicated)


def create_search_knowledge_base_tool():
    """
    Factory function to create the runtime-injected search_knowledge_base tool.

    Returns:
        A configured tool function
    """

    @tool
    async def search_knowledge_base(
        query: str,
        runtime: ToolRuntime[TaiyiContext],
        top_k: int = 10,
        start_date: str | None = None,
        end_date: str | None = None,
        document_types: list[str] | None = None,
    ) -> str:
        """
        Search the user's personal knowledge base for relevant information.

        Use this tool to find documents and notes
        that may help answer the user's question.

        IMPORTANT:
        - If the user requests a specific source type (e.g. "my notes", "uploaded files"),
          pass `document_types=[...]` using the enums below.
        - If `document_types` is omitted/empty, the system will search broadly.

        ## Available enums for `document_types`

        - FILE: "User-uploaded documents (PDFs, Word, etc.)"
        - NOTE: "Taiyi Notes" (notes created inside Taiyi)

        Args:
            query: The search query - be specific and include key terms
            top_k: Number of results to retrieve (default: 10)
            start_date: Optional ISO date/datetime (e.g. "2025-12-12" or "2025-12-12T00:00:00+00:00")
            end_date: Optional ISO date/datetime (e.g. "2025-12-19" or "2025-12-19T23:59:59+00:00")
            document_types: Optional list of document type enums to search. If omitted, searches all.

        Returns:
            Formatted string with relevant documents and their content
        """
        from app.agents.new_chat.utils import parse_date_or_datetime

        parsed_start: datetime | None = (
            parse_date_or_datetime(start_date) if start_date else None
        )
        parsed_end: datetime | None = (
            parse_date_or_datetime(end_date) if end_date else None
        )

        ctx = runtime.context
        async with ctx.session_maker() as db_session:
            return await search_knowledge_base_async(
                query=query,
                search_space_id=ctx.search_space_id,
                db_session=db_session,
                document_types=document_types,
                top_k=top_k,
                start_date=parsed_start,
                end_date=parsed_end,
                user_id=ctx.user_id,
            )

    # LangChain 1.7 keeps injected runtime args on ``args_schema``; expose only
    # model-facing fields so Pydantic can serialize the tool schema.
    search_knowledge_base.args_schema = search_knowledge_base.tool_call_schema
    return search_knowledge_base
