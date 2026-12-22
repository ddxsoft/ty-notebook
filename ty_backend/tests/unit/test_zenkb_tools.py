"""Unit tests for ZenKB tools (search, expand chunk, read document) and short handles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.tools.registry import build_tools
from app.agents.new_chat.tools.zenkb import (
    create_expand_zenkb_chunk_tool,
    create_read_zenkb_document_tool,
    create_search_zenkb_tool,
)

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHK_1 = "44444444-4444-4444-4444-444444444444"


def test_zenkb_tools_registered_and_hide_runtime_in_schema():
    tools = {t.name: t for t in build_tools()}
    for name in ("search_zenkb", "expand_zenkb_chunk", "read_zenkb_document"):
        assert name in tools
        props = tools[name].args_schema.model_json_schema()["properties"]
        assert "runtime" not in props


@pytest.mark.asyncio
async def test_search_zenkb_registers_short_handles_and_formats_xml():
    mock_client = AsyncMock()
    mock_client.search.return_value = {
        "request_id": "req-1",
        "status": "degraded",
        "ranking_method": "rrf",
        "duration_ms": 88.2,
        "warnings": [{"code": "rerank_skipped", "message": "Fallback to RRF"}],
        "truncated": False,
        "hits": [
            {
                "collection_id": COL_1,
                "document_id": DOC_1,
                "revision_id": REV_1,
                "chunk_id": CHK_1,
                "title": "Architecture.pdf",
                "text": "ZenKB uses SQLite FTS5 and sqlite-vec.",
                "locator": {
                    "page_start": 4,
                    "page_end": 4,
                    "start_line": 10,
                    "end_line": 14,
                },
                "citation": {"reference": "signed-hmac-ref-1"},
                "ranking_method": "rrf",
                "fusion_score": 0.77,
                "truncated": False,
            }
        ],
    }

    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_enabled_for_space=True,
    )
    runtime = SimpleNamespace(context=ctx)

    tool = create_search_zenkb_tool()
    output = await tool.coroutine(query="SQLite FTS5", top_k=5, runtime=runtime)

    assert "zk-1" in output
    assert "Architecture.pdf" in output
    assert "page='4'" in output
    assert "Fallback to RRF" in output

    entry = ctx.citation_registry.get("zk-1")
    assert entry is not None
    assert entry.chunk_id == CHK_1
    assert entry.reference == "signed-hmac-ref-1"
    mock_client.search.assert_awaited_once()
    _, kwargs = mock_client.search.call_args
    assert kwargs["collection_ids"] == (COL_1,)


@pytest.mark.asyncio
async def test_expand_chunk_and_read_document_resolve_via_citation_key():
    mock_client = AsyncMock()
    mock_client.fetch_chunk.return_value = {
        "chunk_id": CHK_1,
        "text": "Target passage.",
        "locator": {"page_start": 4, "page_end": 4, "start_line": 10, "end_line": 14},
        "superseded": False,
        "neighbors": [
            {
                "chunk_id": "55555555-5555-5555-5555-555555555555",
                "text": "Following passage.",
                "locator": {
                    "page_start": 4,
                    "page_end": 5,
                    "start_line": 15,
                    "end_line": 22,
                },
            }
        ],
    }
    mock_client.get_document_content.return_value = {
        "document_id": DOC_1,
        "revision_id": REV_1,
        "text": "Full document page 1 content...",
        "next_cursor": "cursor_abc",
        "truncated": False,
    }

    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_enabled_for_space=True,
    )
    from app.agents.new_chat.context import CitationEntry

    key = ctx.citation_registry.register(
        CitationEntry(
            source="zenkb",
            chunk_id=CHK_1,
            document_id=DOC_1,
            revision_id=REV_1,
            collection_id=COL_1,
            title="Architecture.pdf",
            reference="signed-hmac-ref-1",
        )
    )
    runtime = SimpleNamespace(context=ctx)

    expand_tool = create_expand_zenkb_chunk_tool()
    expanded = await expand_tool.coroutine(
        citation_key=key, before=1, after=1, runtime=runtime
    )
    assert "Target passage." in expanded
    assert "Following passage." in expanded
    mock_client.fetch_chunk.assert_awaited_once_with(chunk_id=CHK_1, before=1, after=1)

    read_tool = create_read_zenkb_document_tool()
    page = await read_tool.coroutine(citation_key=key, runtime=runtime)
    assert "Full document page 1 content..." in page
    assert "cursor_abc" in page
    mock_client.get_document_content.assert_awaited_once_with(
        document_id=DOC_1, revision_id=REV_1, cursor=None
    )


@pytest.mark.asyncio
async def test_search_zenkb_blocks_out_of_scope_collection_id():
    mock_client = AsyncMock()
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_enabled_for_space=True,
    )
    runtime = SimpleNamespace(context=ctx)
    tool = create_search_zenkb_tool()

    output = await tool.coroutine(
        query="secret",
        collection_ids=["99999999-9999-9999-9999-999999999999"],
        runtime=runtime,
    )
    assert "not permitted" in output.lower() or "scope" in output.lower()
    mock_client.search.assert_not_awaited()


@pytest.mark.asyncio
async def test_expand_chunk_raw_uuid_fails_closed_when_collection_missing_or_out_of_scope():
    mock_client = AsyncMock()
    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="t1",
        session_maker=None,
        zenkb_client=mock_client,
        zenkb_allowed_collections=(COL_1,),
        zenkb_enabled_for_space=True,
    )
    runtime = SimpleNamespace(context=ctx)
    expand_tool = create_expand_zenkb_chunk_tool()

    # Missing collection_id on raw UUID lookup must fail closed
    mock_client.fetch_chunk.return_value = {
        "chunk_id": CHK_1,
        "text": "Unscoped passage.",
    }
    missing_res = await expand_tool.coroutine(
        citation_key=CHK_1, before=0, after=0, runtime=runtime
    )
    assert "scope error" in missing_res.lower()
    assert "Unscoped passage." not in missing_res

    # Out-of-scope collection_id must also fail closed
    mock_client.fetch_chunk.return_value = {
        "chunk_id": CHK_1,
        "collection_id": "99999999-9999-9999-9999-999999999999",
        "text": "Forbidden passage.",
    }
    forbidden_res = await expand_tool.coroutine(
        citation_key=CHK_1, before=0, after=0, runtime=runtime
    )
    assert "scope error" in forbidden_res.lower()
    assert "Forbidden passage." not in forbidden_res
