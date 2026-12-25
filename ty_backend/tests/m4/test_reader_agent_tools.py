"""Tests for v0.7.0 M2 Task 2.1: Multi-prefix CitationRegistry and Reader Agent tools."""

from __future__ import annotations

from types import SimpleNamespace


def test_citation_registry_supports_independent_zk_and_rd_counters() -> None:
    from app.agents.new_chat.context import CitationEntry, CitationRegistry

    registry = CitationRegistry()
    e_zk1 = CitationEntry(source="zenkb", chunk_id="c1", document_id="d1", title="Z1")
    e_rd1 = CitationEntry(
        source="reader_block", chunk_id="rb:10", document_id="1", title="R1"
    )
    e_zk2 = CitationEntry(source="zenkb", chunk_id="c2", document_id="d2", title="Z2")
    e_rd2 = CitationEntry(
        source="reader_annotation", chunk_id="ra:5", document_id="1", title="R1"
    )

    assert registry.register(e_zk1) == "zk-1"
    assert registry.register(e_rd1, prefix="rd") == "rd-1"
    assert registry.register(e_zk2) == "zk-2"
    assert registry.register(e_rd2, prefix="rd") == "rd-2"
    # Dedupe preserves existing handle
    assert registry.register(e_rd1, prefix="rd") == "rd-1"
    assert registry.register(e_zk1) == "zk-1"
    assert len(registry) == 4


def test_reader_agent_tools_search_expand_and_cross_space_isolation(probe) -> None:
    probe(
        """
from types import SimpleNamespace
from app import db
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.tools.reader import (
    create_read_reader_blocks_tool,
    create_search_reader_library_tool,
)
from app.services.local_identity import initialize_local_owner
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space1 = (await s.execute(select(db.SearchSpace))).scalar_one()
        space2 = db.SearchSpace(name="Other Space", user_id=owner.id)
        s.add(space2)
        await s.flush()

        # Ready book in space1
        item1 = db.ReaderItem(
            search_space_id=space1.id,
            source_type="upload",
            source_id="book-ready",
            title="Variational Mechanics",
            kind="book",
            format="epub",
            parse_status="ready",
            total_chapters=1,
            total_blocks=3,
        )
        # Unready book in space1 (must be skipped)
        item_unready = db.ReaderItem(
            search_space_id=space1.id,
            source_type="upload",
            source_id="book-parsing",
            title="Unready Mechanics",
            kind="book",
            format="epub",
            parse_status="parsing",
            total_chapters=1,
            total_blocks=1,
        )
        # Ready book in space2 (must be isolated)
        item_other = db.ReaderItem(
            search_space_id=space2.id,
            source_type="upload",
            source_id="book-other",
            title="Secret Space2 Mechanics",
            kind="book",
            format="epub",
            parse_status="ready",
            total_chapters=1,
            total_blocks=1,
        )
        s.add_all([item1, item_unready, item_other])
        await s.flush()

        ch1 = db.ReaderChapter(reader_item_id=item1.id, chapter_key="c1", order_index=0, level=1, title="Ch.1 Action")
        ch_u = db.ReaderChapter(reader_item_id=item_unready.id, chapter_key="cu", order_index=0, level=1, title="Ch.U")
        ch_o = db.ReaderChapter(reader_item_id=item_other.id, chapter_key="co", order_index=0, level=1, title="Ch.O")
        s.add_all([ch1, ch_u, ch_o])
        await s.flush()

        b0 = db.ReaderBlock(reader_item_id=item1.id, chapter_id=ch1.id, order_index=0, source_text="Intro context before action.", content_hash="hb0")
        b1 = db.ReaderBlock(reader_item_id=item1.id, chapter_id=ch1.id, order_index=1, source_text="Hamilton principle with tricky ]]> sequence.", content_hash="hb1")
        b2 = db.ReaderBlock(reader_item_id=item1.id, chapter_id=ch1.id, order_index=2, source_text="Subsequent Euler derivation.", content_hash="hb2")
        b_u = db.ReaderBlock(reader_item_id=item_unready.id, chapter_id=ch_u.id, order_index=0, source_text="Hamilton unready text.", content_hash="hbu")
        b_o = db.ReaderBlock(reader_item_id=item_other.id, chapter_id=ch_o.id, order_index=0, source_text="Hamilton secret space2 text.", content_hash="hbo")
        s.add_all([b0, b1, b2, b_u, b_o])
        await s.flush()

        s.add(
            db.BlockTranslation(
                block_id=b1.id,
                reader_item_id=item1.id,
                chapter_id=ch1.id,
                content_hash="hb1",
                target_lang="zh-CN",
                style="standard",
                translated_text="哈密顿原理与特殊序列。",
                provider="openai_compatible",
                model_name="test",
                is_user_edited=False,
            )
        )
        s.add(
            db.ReaderAnnotation(
                search_space_id=space1.id,
                reader_item_id=item1.id,
                chapter_id=ch1.id,
                block_id=b1.id,
                created_by_id=owner.id,
                target_side="source",
                quote_text="Hamilton principle",
                content_hash="hb1",
                color="amber",
                kind="evidence",
                note_text="关键力学公理批注",
                tags=["力学"],
            )
        )
        await s.commit()
        space1_id, user_id, item_other_id, b_o_id = space1.id, str(owner.id), item_other.id, b_o.id

    ctx = TaiyiContext(
        search_space_id=space1_id,
        user_id=user_id,
        thread_id="t-1",
        session_maker=db.async_session_maker,
    )
    runtime = SimpleNamespace(context=ctx)

    search_tool = create_search_reader_library_tool()
    read_tool = create_read_reader_blocks_tool()

    # Search by English & Chinese translation/annotation
    res = await search_tool.coroutine(query="Hamilton", runtime=runtime)
    assert "[citation:rd-1]" in res, res
    assert "Unready Mechanics" not in res
    assert "Secret Space2" not in res
    assert "]]]]><![CDATA[>" in res  # CDATA escaped safely
    assert len(ctx.citation_registry) >= 1

    # Search by Chinese annotation note
    res_zh = await search_tool.coroutine(query="力学公理", scope="annotations", runtime=runtime)
    assert "关键力学公理批注" in res_zh, res_zh

    # Expand neighboring blocks by rd-1 handle
    expanded = await read_tool.coroutine(citation_handle="rd-1", window=1, runtime=runtime)
    assert "Intro context before action." in expanded, expanded
    assert "Subsequent Euler derivation." in expanded, expanded

    # Cross-space access rejected
    denied = await read_tool.coroutine(reader_item_id=item_other_id, block_id=b_o_id, runtime=runtime)
    assert "无权" in denied or "不存在" in denied, denied
    assert "Secret Space2" not in denied

asyncio.run(main())
"""
    )


def test_middleware_toggles_reader_tools_by_reader_enabled(monkeypatch) -> None:
    from app.agents.new_chat.context import TaiyiContext
    from app.agents.new_chat.middleware import TaiyiDynamicPromptMiddleware
    from app.agents.new_chat.tools.reader import READER_TOOL_NAMES
    from app.agents.new_chat.tools.registry import build_tools
    from app.config import config

    tools = build_tools()
    tool_names = {t.name for t in tools}
    assert READER_TOOL_NAMES.issubset(tool_names)

    ctx = TaiyiContext(
        search_space_id=1,
        user_id="u-1",
        thread_id="t-1",
        session_maker=None,
    )
    runtime = SimpleNamespace(context=ctx)

    class _FakeRequest:
        def __init__(self, req_tools):
            self.runtime = runtime
            self.tools = req_tools
            self.system_prompt = "Base prompt"

        def override(self, **kwargs):
            out = _FakeRequest(kwargs.get("tools", self.tools))
            out.system_message = kwargs.get("system_message")
            return out

    mw = TaiyiDynamicPromptMiddleware(include_memory_prompt=False)

    monkeypatch.setattr(config, "READER_ENABLED", False)
    applied_off = mw._apply(_FakeRequest(tools))
    assert not ({t.name for t in applied_off.tools} & READER_TOOL_NAMES)

    monkeypatch.setattr(config, "READER_ENABLED", True)
    applied_on = mw._apply(_FakeRequest(tools))
    assert READER_TOOL_NAMES.issubset({t.name for t in applied_on.tools})
