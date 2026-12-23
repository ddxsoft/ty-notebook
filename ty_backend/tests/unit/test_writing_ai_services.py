"""Unit tests for the M3 continuity subagent and the three background AI services."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import SystemMessage
from sqlalchemy import select

from app.agents.new_chat.chat_deepagent import create_taiyi_deep_agent
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import TaiyiDynamicPromptMiddleware
from app.agents.new_chat.subagents import (
    BOOK_CONTINUITY_REVIEWER_NAME,
    WRITING_SUBAGENT_NAMES,
    build_taiyi_subagents,
)
from app.agents.new_chat.tools.writing import WRITING_TOOL_NAMES
from app.db import (
    BookChapter,
    BookConsistencyReport,
    BookEntity,
    BookProposal,
)
from app.services.writing.bible_sync_service import run_bible_sync
from app.services.writing.chapter_draft_service import (
    ChapterDraftCancelledError,
    run_chapter_draft,
)
from app.services.writing.consistency_service import (
    run_consistency_check,
    run_rule_consistency_checks,
)
from app.services.writing.context_assembler import AssembledBookContext
from tests.writing_m3_support import (
    SPACE_ID,
    USER_ID,
    build_m3_session_maker,
    make_book,
    make_chapter,
    make_entity,
    make_source,
)


@pytest.fixture
async def session_maker():
    maker, dispose = await build_m3_session_maker()
    yield maker
    await dispose()


class _FakeChatModel:
    def __init__(self, content: str):
        self.content = content
        self.calls: list[object] = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content=self.content)


def _request(tools, ctx) -> ModelRequest:
    return ModelRequest(
        model=SimpleNamespace(),
        messages=[],
        system_message=SystemMessage(content="BASE_PROMPT"),
        tools=[*tools, SimpleNamespace(name="task")],
        runtime=SimpleNamespace(context=ctx),
    )


async def _apply(mw: TaiyiDynamicPromptMiddleware, request: ModelRequest):
    seen: dict[str, ModelRequest] = {}

    async def handler(r):
        seen["request"] = r
        return "ok"

    await mw.awrap_model_call(request, handler)
    return seen["request"]


def test_book_continuity_reviewer_subagent_is_read_only_and_registered():
    assert BOOK_CONTINUITY_REVIEWER_NAME == "book_continuity_reviewer"
    assert frozenset({BOOK_CONTINUITY_REVIEWER_NAME}) == WRITING_SUBAGENT_NAMES
    fake_agent = MagicMock(name="compiled")
    with patch(
        "app.agents.new_chat.subagents.create_agent", return_value=fake_agent
    ) as create_agent:
        specs = build_taiyi_subagents(main_llm=MagicMock(), enabled=True)

    assert [spec["name"] for spec in specs] == [
        "zenkb_researcher",
        BOOK_CONTINUITY_REVIEWER_NAME,
    ]
    reviewer_call = next(
        call
        for call in create_agent.call_args_list
        if "book_continuity_reviewer" in call.kwargs["system_prompt"]
    )
    tool_names = {tool.name for tool in reviewer_call.kwargs["tools"]}
    assert {
        "get_book_overview",
        "read_book_chapter",
        "search_book_entities",
        "list_chapter_sources",
    }.issubset(tool_names)
    assert "propose_book_update" not in tool_names
    assert "search_zenkb" in tool_names
    assert "expand_zenkb_chunk" in tool_names
    assert "read_zenkb_document" in tool_names


async def test_middleware_hides_task_on_home_chat_but_keeps_it_in_writing_mode():
    base_ctx = TaiyiContext(
        search_space_id=SPACE_ID,
        user_id=str(USER_ID),
        thread_id="t1",
        session_maker=None,
        book_id=1,
        writing_mode=True,
        zenkb_enabled_for_space=False,
    )
    tools = [SimpleNamespace(name=name) for name in sorted(WRITING_TOOL_NAMES)]

    writing_mw = TaiyiDynamicPromptMiddleware(has_writing_subagents=True)
    writing_request = await _apply(writing_mw, _request(tools, base_ctx))
    assert "task" in {tool.name for tool in writing_request.tools}

    home_ctx = TaiyiContext(
        search_space_id=SPACE_ID,
        user_id=str(USER_ID),
        thread_id="t1",
        session_maker=None,
        book_id=1,
        writing_mode=False,
        zenkb_enabled_for_space=False,
    )
    home_request = await _apply(writing_mw, _request(tools, home_ctx))
    assert "task" not in {tool.name for tool in home_request.tools}

    general_mw = TaiyiDynamicPromptMiddleware(has_non_zenkb_subagents=True)
    general_request = await _apply(general_mw, _request(tools, home_ctx))
    assert "task" in {tool.name for tool in general_request.tools}


def test_chat_deepagent_separates_general_and_writing_subagent_capabilities():
    fake_llm = MagicMock()
    fake_llm.model_name = "test-model"
    specs = [
        {"name": "zenkb_researcher", "description": "", "runnable": MagicMock()},
        {
            "name": BOOK_CONTINUITY_REVIEWER_NAME,
            "description": "",
            "runnable": MagicMock(),
        },
    ]
    with (
        patch(
            "app.agents.new_chat.chat_deepagent.build_taiyi_subagents",
            return_value=specs,
        ),
        patch(
            "app.agents.new_chat.chat_deepagent.create_deep_agent",
            return_value=MagicMock(),
        ) as create,
    ):
        create_taiyi_deep_agent(
            llm=fake_llm,
            checkpointer=MagicMock(),
            enable_subagents=True,
            enable_skills=False,
            enable_memories=False,
        )

    _, kwargs = create.call_args
    middleware = next(
        item
        for item in kwargs["middleware"]
        if isinstance(item, TaiyiDynamicPromptMiddleware)
    )
    assert middleware._has_writing_subagents is True
    assert middleware._has_non_zenkb_subagents is False


def test_consistency_rule_checks_detect_forbidden_phrases_glossary_and_dangling_citations():
    book = make_book()
    chapter = make_chapter(
        1,
        content_md=(
            "总而言之，弹性系数决定了结构响应。"
            "这一段引用有效[citation:zk-1]，但下一处悬空[citation:999]。"
        ),
    )
    entity = make_entity()
    source = make_source()
    issues = run_rule_consistency_checks(
        book,
        [chapter],
        [],
        [entity],
        [source],
    )
    categories = {issue["category"] for issue in issues}
    assert {"forbidden_phrase", "glossary", "citation"}.issubset(categories)

    for issue in issues:
        assert issue["id"]
        assert issue["severity"] in {"error", "warning", "info"}
        assert issue["category"]
        assert issue["chapter_id"] == 1
        assert issue["chapter_title"] == "第 1 章"
        assert issue["excerpt"]
        assert "conflict_with" in issue
        assert issue["description"]
        assert issue["suggested_fix"]
        assert issue["resolved"] is False

    citation_issue = next(issue for issue in issues if issue["category"] == "citation")
    assert "999" in citation_issue["excerpt"]
    assert citation_issue["severity"] == "error"

    # Stable ids let the UI toggle the same issue after a refresh.
    again = run_rule_consistency_checks(book, [chapter], [], [entity], [source])
    assert [item["id"] for item in issues] == [item["id"] for item in again]


async def test_consistency_service_merges_llm_semantic_issues_and_persists_report(
    session_maker,
):
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(
            1,
            content_md=(
                "总而言之，弹性系数决定了结构响应。"
                "第二章的实验时间线与第一章冲突[citation:zk-1]。"
            ),
        )
        chapter_two = make_chapter(2, content_md="另一章正文。")
        session.add(book)
        session.add(chapter)
        session.add(chapter_two)
        session.add(make_entity())
        session.add(make_source())
        await session.commit()

        llm = _FakeChatModel(
            """```json
            {"issues": [
              {"severity": "error", "category": "timeline",
               "chapter_id": 1, "excerpt": "第二章的实验时间线与第一章冲突",
               "conflict_with": "第一章时间线",
               "description": "时间线前后矛盾",
               "suggested_fix": "统一实验发生时间"},
              {"severity": "warning", "category": "logic",
               "chapter_id": 1, "excerpt": "总而言之",
               "conflict_with": "论证顺序",
               "description": "结论先行缺少铺垫",
               "suggested_fix": "先给证据再下结论"}
            ]}
            ```"""
        )
        with patch(
            "app.services.writing.consistency_service.get_writing_llm",
            new=AsyncMock(return_value=llm),
        ):
            report = await run_consistency_check(
                session,
                book=book,
                scope="chapter",
                chapter_ids=[1],
                auto_propose_fixes=True,
            )

        assert report is not None
        assert report.error_count >= 1
        assert report.warning_count >= 1
        persisted = await session.get(BookConsistencyReport, report.id)
        assert persisted is not None
        categories = {issue["category"] for issue in persisted.issues}
        assert {"forbidden_phrase", "glossary", "timeline"}.issubset(categories)

        proposals = (await session.execute(select(BookProposal))).scalars().all()
        assert proposals
        assert all(item.proposal_type == "chapter_patch" for item in proposals)
        assert all(item.status == "pending" for item in proposals)
        assert any(
            item.payload.get("original_excerpt") == "第二章的实验时间线与第一章冲突"
            for item in proposals
        )


async def test_consistency_service_handles_malformed_llm_json_gracefully(
    session_maker,
):
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(1, content_md="总而言之，只有规则层能发现问题。")
        session.add(book)
        session.add(chapter)
        await session.commit()

        llm = _FakeChatModel("这不是 JSON，只是一段自由文本。")
        with patch(
            "app.services.writing.consistency_service.get_writing_llm",
            new=AsyncMock(return_value=llm),
        ):
            report = await run_consistency_check(session, book=book, chapter_ids=[1])

        assert report is not None
        assert report.error_count == 0
        assert report.warning_count >= 1
        assert any(issue["category"] == "forbidden_phrase" for issue in report.issues)


async def test_bible_sync_deduplicates_against_existing_entities_and_queues_proposals(
    session_maker,
):
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(
            1,
            content_md="弹性力学与收敛阶是本章的两个核心概念。",
            summary_is_manual=True,
        )
        session.add(book)
        session.add(chapter)
        session.add(make_entity())
        await session.commit()

        llm = _FakeChatModel(
            """{
              "summary": "背景：交代问题。问题：弹性力学边界。方法：实验。结论：收敛阶。",
              "entities": [
                {"entity_type": "concept", "name": "弹性力学",
                 "aliases": ["弹性理论"], "summary": "新的说明",
                 "chapter_id": 1},
                {"entity_type": "concept", "name": "收敛阶",
                 "aliases": [], "summary": "误差收敛速度",
                 "attributes": {"claim": "二阶收敛"}, "chapter_id": 1}
              ]
            }"""
        )
        progress: list[tuple] = []
        with patch(
            "app.services.writing.bible_sync_service.get_writing_llm",
            new=AsyncMock(return_value=llm),
        ):
            proposals = await run_bible_sync(
                session,
                book=book,
                chapter_ids=[1],
                progress_callback=lambda *args: progress.append(args),
            )

        types = [item.proposal_type for item in proposals]
        assert "summary_update" in types
        assert "entity_create" in types
        assert "entity_update" in types
        assert progress

        update = next(
            item for item in proposals if item.proposal_type == "entity_update"
        )
        create = next(
            item for item in proposals if item.proposal_type == "entity_create"
        )
        summary = next(
            item for item in proposals if item.proposal_type == "summary_update"
        )
        existing = (await session.execute(select(BookEntity))).scalars().all()
        existing_entity = next(item for item in existing if item.name == "Elasticity")
        assert update.target_id == existing_entity.id
        assert create.payload["name"] == "收敛阶"
        assert "人工" in summary.rationale or "锁定" in summary.rationale
        assert all(item.status == "pending" for item in proposals)
        refreshed = await session.get(BookChapter, 1)
        # HITL: the body and summary are not mutated, only proposed.
        assert refreshed.summary == "旧摘要"
        assert "弹性力学与收敛阶" in refreshed.content_md


async def test_chapter_draft_service_drafts_unfinished_beats_and_queues_patch(
    session_maker,
):
    async with session_maker() as session:
        book = make_book()
        beats = [
            {"id": "b1", "heading": "开场", "goal": "引入", "done": True},
            {"id": "b2", "heading": "证据", "goal": "给数据", "done": False},
            {"id": "b3", "heading": "结论", "goal": "收束", "done": False},
        ]
        chapter = make_chapter(
            1,
            beat_sheet=beats,
            content_md="已有开头。",
            word_count=4,
        )
        session.add(book)
        session.add(chapter)
        await session.commit()
        before_content = chapter.content_md

        llm = _FakeChatModel("生成的一节正文。")
        progress: list[tuple] = []
        context = AssembledBookContext(
            prompt_text="<book_context>上下文</book_context>",
            estimated_tokens=10,
            budget_tokens=1000,
            citations={"zk-1": {"source": "zenkb", "chunk_id": "c1"}},
        )
        with (
            patch(
                "app.services.writing.chapter_draft_service.get_writing_llm",
                new=AsyncMock(return_value=llm),
            ),
            patch(
                "app.services.writing.chapter_draft_service.assemble_book_context",
                new=AsyncMock(return_value=context),
            ) as assemble,
        ):
            proposal = await run_chapter_draft(
                session,
                book=book,
                chapter=chapter,
                progress_callback=lambda *args: progress.append(args),
            )

        assert assemble.await_count == 2
        assert len(llm.calls) == 2
        assert [step[0] for step in progress] == [1, 2]
        assert all(step[1] == 2 for step in progress)
        assert proposal is not None
        assert proposal.proposal_type == "chapter_patch"
        assert proposal.status == "pending"
        assert proposal.payload["mode"] == "append"
        assert "生成的一节正文。" in proposal.payload["replacement_text"]
        assert proposal.payload["citations"]["zk-1"]["chunk_id"] == "c1"

        refreshed = await session.get(BookChapter, 1)
        assert refreshed.content_md == before_content
        assert refreshed.version == chapter.version


async def test_chapter_draft_service_respects_cancellation_between_beats(
    session_maker,
):
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(
            1,
            content_md="已有开头。",
            beat_sheet=[
                {"id": "b1", "heading": "第一节", "done": False},
                {"id": "b2", "heading": "第二节", "done": False},
            ],
        )
        session.add(book)
        session.add(chapter)
        await session.commit()

        llm = _FakeChatModel("本应只生成一次。")
        checks = {"count": 0}

        def _is_cancelled() -> bool:
            checks["count"] += 1
            return checks["count"] > 1

        context = AssembledBookContext(
            prompt_text="ctx", estimated_tokens=1, budget_tokens=100
        )
        with (
            patch(
                "app.services.writing.chapter_draft_service.get_writing_llm",
                new=AsyncMock(return_value=llm),
            ),
            patch(
                "app.services.writing.chapter_draft_service.assemble_book_context",
                new=AsyncMock(return_value=context),
            ),
            pytest.raises(ChapterDraftCancelledError),
        ):
            await run_chapter_draft(
                session,
                book=book,
                chapter=chapter,
                is_cancelled=_is_cancelled,
            )

        assert len(llm.calls) == 1
        proposals = (await session.execute(select(BookProposal))).scalars().all()
        assert proposals == []
        refreshed = await session.get(BookChapter, 1)
        assert refreshed.content_md == "已有开头。"


async def test_bible_sync_skips_in_batch_duplicate_new_entities(
    session_maker,
) -> None:
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(1, content_md="本构模型与 Constitutive Model 的推导。")
        session.add(book)
        session.add(chapter)
        await session.commit()

        llm = _FakeChatModel(
            """```json
            {
              "entities": [
                {
                  "entity_type": "concept",
                  "name": "本构模型",
                  "aliases": ["Constitutive Model"],
                  "summary": "描述应力应变关系的数学模型。",
                  "attributes": {"domain": "mechanics"}
                },
                {
                  "entity_type": "concept",
                  "name": "本构模型",
                  "aliases": [],
                  "summary": "重复抽取条目。",
                  "attributes": {}
                },
                {
                  "entity_type": "concept",
                  "name": "Constitutive Model",
                  "aliases": [],
                  "summary": "别名重复抽取条目。",
                  "attributes": {}
                }
              ]
            }
            ```"""
        )
        with patch(
            "app.services.writing.bible_sync_service.get_writing_llm",
            new=AsyncMock(return_value=llm),
        ):
            proposals = await run_bible_sync(session, book=book, chapter_ids=[1])

        entity_proposals = [
            item
            for item in proposals
            if item.proposal_type in {"entity_create", "entity_update"}
        ]
        assert len(entity_proposals) == 1
        assert entity_proposals[0].proposal_type == "entity_create"
        assert entity_proposals[0].target_id is None
        assert entity_proposals[0].payload["name"] == "本构模型"


def test_consistency_rules_respect_word_boundaries_and_bilingual_annotations() -> None:
    book = make_book()
    chapter = make_chapter(
        1,
        content_md=(
            "本文讨论 MAIN 算法在 FAIL 场景下的表现。\n\n"
            "有限元方法（Finite Element）是核心数值工具。\n\n"
            "下一段仅写 Finite Element 而不带规范译名。"
        ),
    )
    merged_glossary = [
        {"source_term": "AI", "target_term": "人工智能"},
        {"source_term": "Finite Element", "target_term": "有限元方法"},
    ]

    issues = run_rule_consistency_checks(book, [chapter], merged_glossary, [], [])
    # "AI" must not match inside "MAIN" or "FAIL"
    assert not any("AI" in item["description"] for item in issues)
    # Bilingual first-mention paragraph with canonical target_term is allowed,
    # while the later paragraph with bare "Finite Element" is flagged once.
    fe_issues = [item for item in issues if "Finite Element" in item["description"]]
    assert len(fe_issues) == 1
    assert "下一段仅写" in fe_issues[0]["excerpt"]


async def test_chapter_draft_falls_back_to_outline_brief_and_errors_when_empty(
    session_maker,
) -> None:
    async with session_maker() as session:
        book = make_book()
        chapter = make_chapter(
            1,
            outline_brief="本章概述能量守恒的基本推导。",
            beat_sheet=[],
            content_md="",
        )
        session.add(book)
        session.add(chapter)
        await session.commit()

        context = AssembledBookContext(
            prompt_text="<book_context>上下文</book_context>",
            estimated_tokens=10,
            budget_tokens=1000,
            citations={},
        )

        # 1) Unconfigured LLM raises RuntimeError
        with (
            patch(
                "app.services.writing.chapter_draft_service.get_writing_llm",
                new=AsyncMock(return_value=None),
            ),
            pytest.raises(RuntimeError, match="写作模型未配置"),
        ):
            await run_chapter_draft(session, book=book, chapter=chapter)

        # 2) No beats, but outline_brief exists -> falls back to 1 synthesized beat
        llm = _FakeChatModel("能量守恒推导正文。")
        with (
            patch(
                "app.services.writing.chapter_draft_service.get_writing_llm",
                new=AsyncMock(return_value=llm),
            ),
            patch(
                "app.services.writing.chapter_draft_service.assemble_book_context",
                new=AsyncMock(return_value=context),
            ),
        ):
            proposal = await run_chapter_draft(session, book=book, chapter=chapter)

        assert proposal is not None
        assert len(llm.calls) == 1
        assert "能量守恒推导正文。" in proposal.payload["replacement_text"]

        # 3) Neither unfinished beats nor outline_brief -> raises ValueError
        chapter.outline_brief = ""
        await session.commit()
        with (
            patch(
                "app.services.writing.chapter_draft_service.get_writing_llm",
                new=AsyncMock(return_value=llm),
            ),
            pytest.raises(ValueError, match="没有未完成的节拍或细纲"),
        ):
            await run_chapter_draft(session, book=book, chapter=chapter)
