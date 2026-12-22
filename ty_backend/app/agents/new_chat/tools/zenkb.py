"""Read-only ZenKB knowledge tools with scope enforcement and short citation handles."""

from __future__ import annotations

from html import escape
from typing import Any
from uuid import UUID

from langchain.tools import ToolRuntime, tool

from app.agents.new_chat.context import (
    CitationEntry,
    CitationRegistry,
    TaiyiContext,
)
from app.agents.new_chat.progress_events import emit_custom_event
from app.config import config
from app.services.zenkb_scope import (
    ZenKBScopeViolationError,
    intersect_requested_collections,
)

ZENKB_TOOL_NAMES = frozenset(
    {"search_zenkb", "expand_zenkb_chunk", "read_zenkb_document"}
)


def _escape_attr(value: Any) -> str:
    return escape(str(value), quote=True)


def _escape_cdata(value: Any) -> str:
    return str(value).replace("]]>", "]]]]><![CDATA[>")


def _attr(name: str, value: Any) -> str:
    if value is None:
        return ""
    return f" {name}='{_escape_attr(value)}'"


def _format_locator_attrs(locator: dict[str, Any] | None) -> str:
    """Render a ZenKB locator as single-quoted page and line attributes."""
    if not isinstance(locator, dict):
        return ""

    attrs: list[str] = []
    page_start = locator.get("page_start")
    page_end = locator.get("page_end")
    if page_start is not None:
        page = (
            str(page_start)
            if page_end is None or page_end == page_start
            else f"{page_start}-{page_end}"
        )
        attrs.append(f"page='{_escape_attr(page)}'")

    start_line = locator.get("start_line")
    end_line = locator.get("end_line")
    if start_line is not None:
        lines = (
            str(start_line)
            if end_line is None or end_line == start_line
            else f"{start_line}-{end_line}"
        )
        attrs.append(f"lines='{_escape_attr(lines)}'")

    return f" {' '.join(attrs)}" if attrs else ""


def _format_warnings(warnings: Any, *, degraded: bool) -> list[str]:
    lines: list[str] = []
    if isinstance(warnings, list | tuple):
        for warning in warnings:
            code: Any = None
            if isinstance(warning, dict):
                code = warning.get("code")
                message = (
                    warning.get("message")
                    or warning.get("detail")
                    or code
                    or str(warning)
                )
            else:
                message = str(warning)
            code_attr = _attr("code", code)
            lines.append(
                f"  <zenkb_warning{code_attr}><![CDATA[{_escape_cdata(message)}]]>"
                "</zenkb_warning>"
            )
    if degraded and not lines:
        lines.append(
            "  <zenkb_warning><![CDATA[ZenKB returned degraded results; "
            "ranking quality may be reduced.]]></zenkb_warning>"
        )
    return lines


def _entry_from_hit(
    hit: dict[str, Any], result: dict[str, Any]
) -> CitationEntry | None:
    raw_chunk_id = hit.get("chunk_id")
    if raw_chunk_id is None or not str(raw_chunk_id).strip():
        return None

    citation = hit.get("citation")
    if isinstance(citation, dict):
        reference = citation.get("reference")
    elif isinstance(citation, str):
        reference = citation
    else:
        reference = hit.get("reference")

    locator = hit.get("locator")
    raw_score = hit.get("score")
    if raw_score is None:
        raw_score = hit.get("fusion_score")
    try:
        score = float(raw_score) if raw_score is not None else None
    except (TypeError, ValueError):
        score = None

    request_id = result.get("request_id")
    ranking_method = hit.get("ranking_method") or result.get("ranking_method")
    collection_id = hit.get("collection_id")
    revision_id = hit.get("revision_id")
    return CitationEntry(
        source="zenkb",
        chunk_id=str(raw_chunk_id).strip(),
        document_id=str(hit.get("document_id") or ""),
        revision_id=str(revision_id) if revision_id is not None else None,
        collection_id=str(collection_id) if collection_id is not None else None,
        title=str(hit.get("title") or "Untitled ZenKB document"),
        reference=str(reference) if reference is not None else None,
        locator=dict(locator) if isinstance(locator, dict) else None,
        request_id=str(request_id) if request_id is not None else None,
        ranking_method=str(ranking_method) if ranking_method is not None else None,
        score=score,
    )


def _emit_custom(runtime: Any, payload: dict[str, Any]) -> None:
    """Emit a structured custom stream event when running inside LangGraph."""
    emit_custom_event(runtime, payload)


def _render_search_result(
    result: dict[str, Any],
    registry: CitationRegistry,
) -> tuple[str, dict[str, dict[str, Any]]]:
    status = str(result.get("status") or "unknown")
    raw_hits = result.get("hits")
    hits = raw_hits if isinstance(raw_hits, list) else []
    root_attrs = (
        _attr("status", status)
        + _attr("request_id", result.get("request_id"))
        + _attr("ranking_method", result.get("ranking_method"))
        + _attr("duration_ms", result.get("duration_ms"))
    )

    existing_handles = set(registry.to_dict())
    grouped: dict[str, dict[str, Any]] = {}
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        entry = _entry_from_hit(hit, result)
        if entry is None:
            continue
        handle = registry.register(entry)
        group = grouped.get(entry.document_id)
        if group is None:
            group = {"entry": entry, "chunks": []}
            grouped[entry.document_id] = group
        text = hit.get("text")
        if text is None:
            text = hit.get("content") or ""
        group["chunks"].append((handle, entry, str(text)))

    lines = [f"<zenkb_search{root_attrs}>"]
    lines.extend(
        _format_warnings(result.get("warnings"), degraded=status == "degraded")
    )

    if not grouped:
        lines.append(
            "  <message><![CDATA[No matching ZenKB content was found. Try broader "
            "keywords, remove restrictive filters, or search your local knowledge "
            "base.]]></message>"
        )
        lines.append("</zenkb_search>")
        return "\n".join(lines), {}

    for group in grouped.values():
        entry = group["entry"]
        lines.append("  <document>")
        lines.append("    <document_metadata>")
        lines.append(f"      <document_id>{escape(entry.document_id)}</document_id>")
        if entry.revision_id:
            lines.append(
                f"      <revision_id>{escape(entry.revision_id)}</revision_id>"
            )
        if entry.collection_id:
            lines.append(
                f"      <collection_id>{escape(entry.collection_id)}</collection_id>"
            )
        lines.append(f"      <title><![CDATA[{_escape_cdata(entry.title)}]]></title>")
        lines.append("    </document_metadata>")
        lines.append("    <document_content>")
        for handle, chunk_entry, text in group["chunks"]:
            locator_attrs = _format_locator_attrs(chunk_entry.locator)
            lines.append(
                f"      <chunk id='{_escape_attr(handle)}'{locator_attrs}>"
                f"<![CDATA[{_escape_cdata(text)}]]></chunk>"
            )
        lines.append("    </document_content>")
        lines.append("  </document>")

    if result.get("truncated"):
        lines.append(
            "  <zenkb_notice><![CDATA[The ZenKB result set was truncated; refine the "
            "query or read the full document for more context.]]></zenkb_notice>"
        )
    lines.append("</zenkb_search>")
    new_entries = {
        key: value
        for key, value in registry.to_dict().items()
        if key not in existing_handles
    }
    return "\n".join(lines), new_entries


def _normalize_citation_key(citation_key: str) -> str:
    key = str(citation_key or "").strip()
    if key.startswith("[citation:") and key.endswith("]"):
        key = key[len("[citation:") : -1].strip()
    return key


def _scope_denied_message() -> str:
    return (
        "ZenKB scope error: no ZenKB collections are permitted for this search space. "
        "Use search_knowledge_base for local documents."
    )


def _entry_in_scope(entry: CitationEntry, allowed_ids: set[str]) -> bool:
    return not entry.collection_id or entry.collection_id.lower() in allowed_ids


def _render_expanded_chunk(
    payload: dict[str, Any],
    *,
    handle: str,
    entry: CitationEntry | None,
) -> str:
    locator_attrs = _format_locator_attrs(payload.get("locator"))
    superseded = bool(payload.get("superseded"))
    target_id = payload.get("chunk_id") or payload.get("id") or ""
    target_text = payload.get("text")
    if target_text is None:
        target_text = payload.get("content") or ""

    attrs = _attr("citation_key", handle) + _attr(
        "request_id", payload.get("request_id")
    )
    lines = [f"<zenkb_chunk_context{attrs}>"]
    if entry is not None:
        lines.append(
            f"  <document_title><![CDATA[{_escape_cdata(entry.title)}]]></document_title>"
        )
    lines.append(
        f"  <target_chunk{_attr('id', target_id)}{locator_attrs}"
        f"{_attr('superseded', 'true' if superseded else 'false')}>"
        f"<![CDATA[{_escape_cdata(target_text)}]]></target_chunk>"
    )

    raw_neighbors = payload.get("neighbors")
    if isinstance(raw_neighbors, list):
        neighbor_lines: list[str] = []
        for neighbor in raw_neighbors:
            if not isinstance(neighbor, dict):
                continue
            neighbor_locator = _format_locator_attrs(neighbor.get("locator"))
            neighbor_id = neighbor.get("chunk_id") or neighbor.get("id")
            neighbor_text = neighbor.get("text")
            if neighbor_text is None:
                neighbor_text = neighbor.get("content") or ""
            neighbor_lines.append(
                f"    <neighbor{_attr('id', neighbor_id)}{neighbor_locator}>"
                f"<![CDATA[{_escape_cdata(neighbor_text)}]]></neighbor>"
            )
        if neighbor_lines:
            lines.append("  <neighbors>")
            lines.extend(neighbor_lines)
            lines.append("  </neighbors>")

    if superseded:
        lines.append(
            "  <zenkb_notice><![CDATA[This chunk is marked superseded by a newer "
            "document revision. Prefer current sources and qualify any use of this "
            "outdated passage.]]></zenkb_notice>"
        )
    lines.append("</zenkb_chunk_context>")
    return "\n".join(lines)


def _render_document_page(
    payload: dict[str, Any],
    *,
    handle: str,
    entry: CitationEntry,
) -> str:
    attrs = (
        _attr("citation_key", handle)
        + _attr("request_id", payload.get("request_id"))
        + _attr("document_id", payload.get("document_id") or entry.document_id)
        + _attr("revision_id", payload.get("revision_id") or entry.revision_id)
        + _attr("truncated", payload.get("truncated"))
    )
    text = payload.get("text")
    if text is None:
        text = payload.get("content") or ""

    lines = [
        f"<zenkb_document{attrs}>",
        f"  <document_title><![CDATA[{_escape_cdata(entry.title)}]]></document_title>",
        f"  <document_content><![CDATA[{_escape_cdata(text)}]]></document_content>",
    ]
    next_cursor = payload.get("next_cursor")
    if next_cursor:
        lines.append(
            f"  <next_cursor><![CDATA[{_escape_cdata(next_cursor)}]]></next_cursor>"
        )
    else:
        lines.append(
            "  <zenkb_notice><![CDATA[End of document; no further pages are "
            "available.]]></zenkb_notice>"
        )
    lines.append("</zenkb_document>")
    return "\n".join(lines)


def create_search_zenkb_tool():
    """Create the search_zenkb tool."""

    @tool
    async def search_zenkb(
        query: str,
        runtime: ToolRuntime[TaiyiContext],
        top_k: int = 8,
        collection_ids: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Search the authorized ZenKB knowledge base with hybrid retrieval and reranking.

        Use this for high-precision search over organization documents. Results are
        returned as XML with per-document groups and short ``zk-N`` chunk handles.
        Cite relevant chunks as ``[citation:zk-N]`` exactly as shown in the XML.

        Args:
            query: A specific search query with key terms; Chinese and English are supported.
            top_k: Maximum number of hits to return (1-30, default 8).
            collection_ids: Optional UUID subset of collections available in this space.
                Omit to search every permitted collection.
            tags: Optional tag filters to narrow the search.
        """
        ctx = runtime.context
        if not ctx.zenkb_enabled_for_space or ctx.zenkb_client is None:
            return (
                "ZenKB is not enabled for this search space. Use search_knowledge_base "
                "for local documents."
            )
        if not ctx.zenkb_allowed_collections:
            return _scope_denied_message()

        try:
            scoped_collection_ids = intersect_requested_collections(
                collection_ids, ctx.zenkb_allowed_collections
            )
        except ZenKBScopeViolationError as exc:
            return f"ZenKB scope error: {exc}"

        search_kwargs: dict[str, Any] = {
            "query": query,
            "collection_ids": scoped_collection_ids,
            "top_k": top_k,
            "allow_degraded": config.ZENKB_ALLOW_DEGRADED,
        }
        if tags:
            search_kwargs["tags"] = list(tags)
        result = await ctx.zenkb_client.search(**search_kwargs)
        xml_text, new_entries = _render_search_result(result, ctx.citation_registry)

        raw_hits = result.get("hits")
        hits = raw_hits if isinstance(raw_hits, list) else []
        reranker = result.get("reranker")
        reranker_model = (
            reranker.get("model_name") if isinstance(reranker, dict) else None
        )
        _emit_custom(
            runtime,
            {
                "type": "zenkb_metrics",
                "query": query,
                "request_id": result.get("request_id"),
                "status": result.get("status"),
                "hits": len(hits),
                "ranking_method": result.get("ranking_method"),
                "reranker_model": reranker_model,
                "duration_ms": result.get("duration_ms"),
                "stage_timings_ms": result.get("stage_timings_ms"),
                "warnings": result.get("warnings") or [],
            },
        )
        if new_entries:
            _emit_custom(
                runtime,
                {"type": "citation_map", "entries": new_entries},
            )
        return xml_text

    search_zenkb.args_schema = search_zenkb.tool_call_schema
    return search_zenkb


def create_expand_zenkb_chunk_tool():
    """Create the expand_zenkb_chunk tool."""

    @tool
    async def expand_zenkb_chunk(
        citation_key: str,
        runtime: ToolRuntime[TaiyiContext],
        before: int = 1,
        after: int = 1,
    ) -> str:
        """Expand a ZenKB citation with neighboring chunks for additional context.

        Pass a ``zk-N`` handle received from ``search_zenkb``. A raw chunk UUID is
        also accepted. The result includes the target passage, its locator, and
        neighboring passages. Continue citing the target with ``[citation:zk-N]``.

        Args:
            citation_key: Short handle such as ``zk-1`` or a chunk UUID.
            before: Number of preceding neighbor chunks to include (0-2, default 1).
            after: Number of following neighbor chunks to include (0-2, default 1).
        """
        ctx = runtime.context
        if not ctx.zenkb_enabled_for_space or ctx.zenkb_client is None:
            return (
                "ZenKB is not enabled for this search space. Use search_knowledge_base "
                "for local documents."
            )
        if not ctx.zenkb_allowed_collections:
            return _scope_denied_message()

        allowed_ids = {cid.lower() for cid in ctx.zenkb_allowed_collections}
        handle = _normalize_citation_key(citation_key)
        entry = ctx.citation_registry.get(handle)
        if entry is not None:
            if entry.source != "zenkb":
                return "ZenKB scope error: this citation key does not refer to ZenKB content."
            if not _entry_in_scope(entry, allowed_ids):
                return _scope_denied_message()
            chunk_id = entry.chunk_id
        else:
            try:
                chunk_id = str(UUID(handle))
            except (AttributeError, TypeError, ValueError):
                return (
                    f"Unknown ZenKB citation key '{citation_key}'. Use a zk-N handle "
                    "returned by search_zenkb or a valid chunk UUID."
                )

        payload = await ctx.zenkb_client.fetch_chunk(
            chunk_id=chunk_id, before=before, after=after
        )
        response_collection = payload.get("collection_id")
        if entry is None:
            if (
                not response_collection
                or str(response_collection).lower() not in allowed_ids
            ):
                return _scope_denied_message()
        elif (
            response_collection and str(response_collection).lower() not in allowed_ids
        ):
            return _scope_denied_message()
        return _render_expanded_chunk(payload, handle=handle, entry=entry)

    expand_zenkb_chunk.args_schema = expand_zenkb_chunk.tool_call_schema
    return expand_zenkb_chunk


def create_read_zenkb_document_tool():
    """Create the read_zenkb_document tool."""

    @tool
    async def read_zenkb_document(
        citation_key: str,
        runtime: ToolRuntime[TaiyiContext],
        cursor: str | None = None,
    ) -> str:
        """Read a ZenKB document page by page using an existing citation handle.

        Use this after ``search_zenkb`` or ``expand_zenkb_chunk`` when a snippet is
        insufficient. Pass the ``next_cursor`` from the previous page to continue.
        Cite facts from the returned page with the same ``[citation:zk-N]`` handle.

        Args:
            citation_key: Short ``zk-N`` handle returned by ``search_zenkb``.
            cursor: Optional pagination cursor returned by the previous page.
        """
        ctx = runtime.context
        if not ctx.zenkb_enabled_for_space or ctx.zenkb_client is None:
            return (
                "ZenKB is not enabled for this search space. Use search_knowledge_base "
                "for local documents."
            )
        if not ctx.zenkb_allowed_collections:
            return _scope_denied_message()

        allowed_ids = {cid.lower() for cid in ctx.zenkb_allowed_collections}
        handle = _normalize_citation_key(citation_key)
        entry = ctx.citation_registry.get(handle)
        if entry is None or entry.source != "zenkb":
            return (
                f"Unknown ZenKB citation key '{citation_key}'. Call search_zenkb first "
                "and use the zk-N handle shown in its XML."
            )
        if not _entry_in_scope(entry, allowed_ids):
            return _scope_denied_message()
        if not entry.document_id or not entry.revision_id:
            return (
                f"ZenKB citation '{handle}' lacks the document revision needed for "
                "full-document reading. Search again for a current result."
            )

        payload = await ctx.zenkb_client.get_document_content(
            document_id=entry.document_id,
            revision_id=entry.revision_id,
            cursor=cursor,
        )
        return _render_document_page(payload, handle=handle, entry=entry)

    read_zenkb_document.args_schema = read_zenkb_document.tool_call_schema
    return read_zenkb_document
