"""M2 Task 2 单测:独立写作模型工厂与分层 Token 预算上下文组装器。

覆盖 6 个关键场景:
1. 写作模型工厂的独立配置、温度覆盖与 ``get_agent_llm`` 回退;
2. 五层上下文分段、两级术语覆盖与实体优先级;
3. 小预算截断、固定锚点永不丢失、术语 30 条上限与尾部窗口;
4. 英文别名/简称命中(如 ``FEM``)而非中文主名;
5. 空书稿/首章无前文时结构干净且不报错;
6. 小说书型下人物卡、世界规则与时间线的格式化。
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import config
from app.db import (
    Book,
    BookChapter,
    BookChapterSource,
    BookEntity,
    ReaderGlossaryTerm,
)

SPACE_ID = 5
USER_ID = UUID("11111111-1111-1111-1111-111111111111")

_SCHEMA_DDL = (
    """
    CREATE TABLE books (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        created_by_id CHAR(32),
        title VARCHAR(500) NOT NULL,
        subtitle VARCHAR(500),
        author VARCHAR(300),
        book_type VARCHAR(32) NOT NULL,
        language VARCHAR(16) NOT NULL,
        status VARCHAR(32) NOT NULL,
        description TEXT,
        target_audience VARCHAR(500),
        target_word_count INTEGER NOT NULL,
        style_guide JSON NOT NULL,
        source_scope JSON NOT NULL,
        cover_config JSON NOT NULL,
        linked_reader_item_id INTEGER,
        total_chapters INTEGER NOT NULL,
        total_word_count INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_chapters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        parent_id INTEGER,
        chapter_key VARCHAR(128) NOT NULL,
        node_kind VARCHAR(16) NOT NULL,
        order_index INTEGER NOT NULL,
        level INTEGER NOT NULL,
        title VARCHAR(500) NOT NULL,
        status VARCHAR(32) NOT NULL,
        outline_brief TEXT,
        beat_sheet JSON NOT NULL,
        content_md TEXT NOT NULL,
        summary TEXT,
        summary_is_manual BOOLEAN NOT NULL,
        citations_json JSON NOT NULL,
        word_count INTEGER NOT NULL,
        target_word_count INTEGER,
        content_hash VARCHAR(64) NOT NULL,
        version INTEGER NOT NULL,
        updated_at DATETIME NOT NULL
    )
    """,
    """
    CREATE TABLE book_entities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        entity_type VARCHAR(32) NOT NULL,
        name VARCHAR(300) NOT NULL,
        aliases JSON NOT NULL,
        summary TEXT NOT NULL,
        attributes JSON NOT NULL,
        chapter_ids JSON NOT NULL,
        is_always_inject BOOLEAN NOT NULL,
        sort_order INTEGER NOT NULL,
        source_refs JSON NOT NULL,
        updated_at DATETIME NOT NULL,
        UNIQUE (book_id, entity_type, name)
    )
    """,
    """
    CREATE TABLE reader_glossary_terms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        search_space_id INTEGER NOT NULL,
        reader_item_id INTEGER,
        source_term VARCHAR(500) NOT NULL,
        target_term VARCHAR(500) NOT NULL,
        notes TEXT
    )
    """,
    """
    CREATE TABLE book_chapter_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at DATETIME NOT NULL,
        book_id INTEGER NOT NULL,
        chapter_id INTEGER,
        source_type VARCHAR(32) NOT NULL,
        source_ref_id VARCHAR(255),
        citation_key VARCHAR(64),
        title VARCHAR(500) NOT NULL,
        excerpt TEXT NOT NULL,
        locator JSON,
        usage_role VARCHAR(32) NOT NULL,
        author_note TEXT
    )
    """,
)


@pytest.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for ddl in _SCHEMA_DDL:
            await conn.execute(text(ddl))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


def _book(book_id: int = 1, **overrides) -> Book:
    now = datetime.now(UTC)
    values = {
        "id": book_id,
        "search_space_id": SPACE_ID,
        "created_by_id": USER_ID,
        "title": "测试书稿",
        "subtitle": None,
        "author": "太一",
        "book_type": "nonfiction",
        "language": "zh-CN",
        "status": "drafting",
        "description": None,
        "target_audience": "研究生读者",
        "target_word_count": 60000,
        "style_guide": {},
        "source_scope": {},
        "cover_config": {},
        "linked_reader_item_id": None,
        "total_chapters": 0,
        "total_word_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return Book(**values)


def _chapter(chapter_id: int, **overrides) -> BookChapter:
    now = datetime.now(UTC)
    values = {
        "id": chapter_id,
        "book_id": 1,
        "parent_id": None,
        "chapter_key": f"ch-{chapter_id:02d}",
        "node_kind": "chapter",
        "order_index": chapter_id - 1,
        "level": 1,
        "title": f"第 {chapter_id} 章",
        "status": "drafting",
        "outline_brief": "",
        "beat_sheet": [],
        "content_md": "",
        "summary": None,
        "summary_is_manual": False,
        "citations_json": {},
        "word_count": 0,
        "target_word_count": None,
        "content_hash": "",
        "version": 1,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookChapter(**values)


def _entity(**overrides) -> BookEntity:
    now = datetime.now(UTC)
    values = {
        "book_id": 1,
        "entity_type": "concept",
        "name": "示例实体",
        "aliases": [],
        "summary": "",
        "attributes": {},
        "chapter_ids": [],
        "is_always_inject": False,
        "sort_order": 0,
        "source_refs": [],
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return BookEntity(**values)


def _source(**overrides) -> BookChapterSource:
    now = datetime.now(UTC)
    values = {
        "book_id": 1,
        "chapter_id": None,
        "source_type": "reader_excerpt",
        "source_ref_id": None,
        "citation_key": None,
        "title": "素材标题",
        "excerpt": "",
        "locator": None,
        "usage_role": "evidence",
        "author_note": None,
        "created_at": now,
    }
    values.update(overrides)
    return BookChapterSource(**values)


# ---------------------------------------------------------------------------
# 场景 1:写作模型工厂
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_writing_llm_uses_dedicated_config_and_falls_back_to_agent_llm(
    monkeypatch,
):
    from app.services.writing import llm_factory

    mock_chat_openai = MagicMock()
    monkeypatch.setattr(llm_factory, "ChatOpenAI", mock_chat_openai)
    monkeypatch.setattr(config, "LLM_WRITING_MODEL", "writing-model-v1")
    monkeypatch.setattr(config, "WRITING_BASE_URL", "https://writing.example.com/v1")
    monkeypatch.setattr(config, "WRITING_API_KEY", "sk-writing-test")
    monkeypatch.setattr(config, "WRITING_TEMPERATURE", 0.4)
    # 主环境必须是完全不同的模型与端点,以证明写作模型独立构造。
    monkeypatch.setattr(config, "LLM_MODEL", "main-chat-model")
    monkeypatch.setattr(config, "LLM_API_KEY", "sk-main-test")
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://main.example.com/v1")

    model = await llm_factory.get_writing_llm()

    assert model is mock_chat_openai.return_value
    mock_chat_openai.assert_called_once_with(
        model="writing-model-v1",
        base_url="https://writing.example.com/v1",
        api_key="sk-writing-test",
        temperature=0.4,
        streaming=True,
    )

    # 大纲/审校等任务显式传入 temperature 时覆盖默认写作温度。
    mock_chat_openai.reset_mock()
    model = await llm_factory.get_writing_llm(streaming=False, temperature=0.1)
    assert model is mock_chat_openai.return_value
    mock_chat_openai.assert_called_once_with(
        model="writing-model-v1",
        base_url="https://writing.example.com/v1",
        api_key="sk-writing-test",
        temperature=0.1,
        streaming=False,
    )

    # 仅配置独立 API Key(无 base_url)时仍构造独立 ChatOpenAI。
    mock_chat_openai.reset_mock()
    monkeypatch.setattr(config, "WRITING_BASE_URL", "")
    model = await llm_factory.get_writing_llm()
    assert model is mock_chat_openai.return_value
    mock_chat_openai.assert_called_once_with(
        model="writing-model-v1",
        api_key="sk-writing-test",
        temperature=0.4,
        streaming=True,
    )

    # 未配置独立 OpenAI 兼容端点且主环境走 Anthropic 时复用 Anthropic 构造器。
    mock_chat_openai.reset_mock()
    monkeypatch.setattr(config, "WRITING_API_KEY", "")
    anthropic_model = MagicMock()
    mock_anthropic_builder = MagicMock(return_value=anthropic_model)
    monkeypatch.setattr(
        llm_factory, "_build_anthropic_chat_model", mock_anthropic_builder
    )
    monkeypatch.setattr(llm_factory, "_use_anthropic", lambda: True)

    model = await llm_factory.get_writing_llm(temperature=0.2)

    assert model is anthropic_model
    mock_anthropic_builder.assert_called_once_with(
        "writing-model-v1",
        temperature=0.2,
        streaming=True,
    )
    mock_chat_openai.assert_not_called()

    # LLM_WRITING_MODEL 为空时平滑回退到既有 get_agent_llm()。
    fallback_model = MagicMock()
    mock_get_agent_llm = AsyncMock(return_value=fallback_model)
    monkeypatch.setattr(llm_factory, "get_agent_llm", mock_get_agent_llm)
    monkeypatch.setattr(config, "LLM_WRITING_MODEL", "")

    model = await llm_factory.get_writing_llm()

    assert model is fallback_model
    mock_get_agent_llm.assert_awaited_once_with()


# ---------------------------------------------------------------------------
# 场景 2:五层结构与优先级
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_assembler_builds_all_five_layers_with_precedence(db_session):
    from app.agents.new_chat.context import CitationRegistry
    from app.services.writing.context_assembler import (
        assemble_book_context,
        estimate_tokens,
    )

    session = db_session
    book = _book(
        title="结构化写作:从证据到论证",
        target_audience="研究生读者",
        style_guide={
            "pov": "第三人称",
            "tone": "清晰晓畅、论证严密",
            "tense": "现在时",
            "citation_style": "footnote",
            "forbidden_phrases": ["总而言之", "值得注意的是"],
            "custom_instructions": "观点要么有证据,要么明确标注为作者推断。",
        },
    )
    chapters = [
        _chapter(
            1,
            title="第 1 章 研究背景",
            order_index=0,
            summary="第一章摘要:交代研究背景与问题边界。",
        ),
        _chapter(
            2,
            title="第 2 章 关键证据",
            order_index=1,
            summary="第二章摘要:用证据检验核心命题。",
        ),
        _chapter(
            3,
            title="第 3 章 收敛性分析",
            order_index=2,
            outline_brief=(
                "围绕 FEM benchmark 与 Finite Element 的收敛性展开,"
                "elasticity 是本章的分析工具。"
            ),
            content_md="已写正文:本节给出有限元方法的误差界估计。",
        ),
        _chapter(
            4,
            title="第 4 章 结论",
            order_index=3,
            outline_brief="总结全文并给出适用边界。",
        ),
    ]
    always_entity = _entity(
        entity_type="argument",
        name="核心论点",
        summary="结构决定性质",
        attributes={"claim": "结构决定性质", "evidence_status": "supported"},
        is_always_inject=True,
        sort_order=0,
    )
    bound_entity = _entity(
        entity_type="concept",
        name="收敛性",
        summary="迭代收敛的判定标准",
        attributes={"definition": "误差随迭代单调下降"},
        chapter_ids=[3],
        sort_order=1,
    )
    alias_entity = _entity(
        entity_type="case",
        name="有限元基准算例",
        aliases=["FEM benchmark"],
        summary="悬臂梁基准算例",
        attributes={"subject": "悬臂梁", "takeaway": "误差随网格细化下降"},
        sort_order=2,
    )
    glossary_entity = _entity(
        entity_type="glossary",
        name="elasticity",
        attributes={
            "target_term": "弹性理论",
            "definition": "材料抵抗变形的能力",
        },
        sort_order=3,
    )
    space_terms = [
        ReaderGlossaryTerm(
            search_space_id=SPACE_ID,
            reader_item_id=None,
            source_term="Elasticity",
            target_term="弹性力学",
            notes="空间默认译法",
        ),
        ReaderGlossaryTerm(
            search_space_id=SPACE_ID,
            reader_item_id=None,
            source_term="Finite Element",
            target_term="有限元",
            notes="空间工程术语",
        ),
    ]
    session.add_all(
        [
            book,
            *chapters,
            always_entity,
            bound_entity,
            alias_entity,
            glossary_entity,
            *space_terms,
        ]
    )
    await session.commit()

    chapter_source = _source(
        chapter_id=3,
        source_type="reader_excerpt",
        source_ref_id="reader-3301",
        citation_key="reader-3301",
        title="《有限元方法》第 3 章摘录",
        excerpt="误差估计采用 Céa 引理。",
        usage_role="evidence",
    )
    book_source = _source(
        chapter_id=None,
        source_type="note",
        title="作者批注:收敛性判定",
        excerpt="注意网格尺度与迭代次数。",
        author_note="需要补一张收敛曲线。",
    )
    session.add_all([chapter_source, book_source])
    await session.commit()

    registry = CitationRegistry()
    result = await assemble_book_context(
        session,
        book=book,
        chapter=chapters[2],
        selection_text="请把这段关于 FEM benchmark 的论述改写得更严谨。",
        max_tokens=4000,
        citation_registry=registry,
    )
    prompt = result.prompt_text

    # 五层分段齐全。
    for tag in (
        "<book_anchor>",
        "<current_chapter>",
        "<previous_chapters>",
        "<truth_library>",
        "<bound_sources>",
    ):
        assert tag in prompt, tag

    # 预算与估算自洽。
    assert result.budget_tokens == 4000
    assert result.estimated_tokens == estimate_tokens(prompt)
    assert result.estimated_tokens <= result.budget_tokens

    # 固定锚点:书名、文风禁用词、完整精简目录。
    assert "结构化写作:从证据到论证" in prompt
    assert "总而言之" in prompt
    for chapter in chapters:
        assert chapter.title in prompt

    # 当前章蓝图与细纲。
    assert "FEM benchmark" in prompt
    assert "已写正文" in prompt

    # 前 2 章滚动摘要按顺序出现。
    assert result.previous_chapter_ids == [chapters[0].id, chapters[1].id]
    assert prompt.index("第一章摘要") < prompt.index("第二章摘要")

    # 两级术语:本书术语覆盖同键的空间术语,空间独有术语正常继承。
    assert "弹性理论" in prompt
    assert "弹性力学" not in prompt
    assert "有限元" in prompt
    assert result.included_glossary_count == 2

    # 实体优先级:is_always_inject > 显式绑定 > 别名命中。
    assert always_entity.id in result.included_entity_ids
    assert bound_entity.id in result.included_entity_ids
    assert alias_entity.id in result.included_entity_ids
    assert glossary_entity.id in result.included_entity_ids
    assert prompt.index("[argument] 核心论点") < prompt.index("[concept] 收敛性")
    assert prompt.index("[concept] 收敛性") < prompt.index("[case] 有限元基准算例")

    # 素材层:本章绑定优先于全书级素材,并注册引用句柄。
    assert result.included_source_ids == [chapter_source.id, book_source.id]
    assert set(result.citations) == {"zk-1", "zk-2"}
    assert result.citations == registry.to_dict()
    assert result.citations["zk-1"]["title"].startswith("《有限元方法》")
    assert "[citation:zk-1]" in prompt
    assert "[citation:zk-2]" in prompt
    assert "需要补一张收敛曲线" in prompt


# ---------------------------------------------------------------------------
# 场景 3:预算截断与固定锚点
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_assembler_respects_token_budget_and_never_drops_fixed_anchor(
    db_session,
):
    from app.services.writing.context_assembler import (
        assemble_book_context,
        estimate_tokens,
    )

    # Token 估算不依赖外部 tokenizer:中文按 0.7、英文词按 1.3、向上取整。
    assert estimate_tokens("") == 0
    assert estimate_tokens("汉" * 100) == 70
    assert estimate_tokens("中文 test") == 4

    session = db_session
    book = _book(
        title="超长书稿的预算锚点",
        style_guide={"forbidden_phrases": ["总而言之", "宛如一把双刃剑"]},
    )
    glossary_names = [f"术语T{index:02d}" for index in range(1, 41)]
    tail_block = "本章术语:" + " ".join(glossary_names) + "。"
    long_body = (
        "开头标记" + ("正文内容" * 4950) + "中部过渡。" + tail_block + "尾部标记。"
    )
    assert len(long_body) >= 20000

    chapters = [
        _chapter(1, title="第 1 章 起点", order_index=0, summary="第一章摘要。"),
        _chapter(2, title="第 2 章 推进", order_index=1, summary="第二章摘要。"),
        _chapter(
            3,
            title="第 3 章 长文",
            order_index=2,
            outline_brief="在既有推导上继续收紧误差界。",
            content_md=long_body,
        ),
        _chapter(4, title="第 4 章 收束", order_index=3, outline_brief="收束全文。"),
    ]

    entities: list[BookEntity] = []
    for index in range(1, 4):
        entities.append(
            _entity(
                entity_type="concept",
                name=f"必注入实体{index:02d}",
                summary="必须在任何预算下保留的核心概念说明。" * 3,
                is_always_inject=True,
                sort_order=index,
            )
        )
    for index in range(1, 20):
        entities.append(
            _entity(
                entity_type="argument",
                name=f"绑定实体{index:02d}",
                summary=f"绑定章节的长摘要{index:02d}。" * 4,
                attributes={"claim": f"绑定论点{index:02d}"},
                chapter_ids=[3],
                sort_order=10 + index,
            )
        )
    for index in range(1, 59):
        entities.append(
            _entity(
                entity_type="case",
                name=f"低相关实体{index:02d}",
                summary=f"低相关摘要{index:02d}。",
                sort_order=100 + index,
            )
        )
    assert len(entities) == 80

    space_terms = [
        ReaderGlossaryTerm(
            search_space_id=SPACE_ID,
            reader_item_id=None,
            source_term=name,
            target_term=f"译名{index:02d}",
            notes="预算测试术语",
        )
        for index, name in enumerate(glossary_names, start=1)
    ]
    session.add_all([book, *chapters, *entities, *space_terms])
    await session.commit()

    always_ids = {entity.id for entity in entities if entity.is_always_inject}
    bound_ids = {entity.id for entity in entities if entity.chapter_ids}
    assert len(always_ids) == 3
    assert len(bound_ids) == 19

    small = await assemble_book_context(
        session, book=book, chapter=chapters[2], max_tokens=1500
    )
    small_prompt = small.prompt_text

    assert small.budget_tokens == 1500
    assert small.estimated_tokens == estimate_tokens(small_prompt)
    assert small.estimated_tokens <= 1500

    # 固定锚点层完整保留:书名 + 文风禁用词 + 精简目录。
    assert "超长书稿的预算锚点" in small_prompt
    assert "总而言之" in small_prompt
    for chapter in chapters:
        assert chapter.title in small_prompt

    # 当前章正文只截取尾部窗口,头部 20,000 字不入上下文。
    assert "开头标记" not in small_prompt
    assert "尾部标记" in small_prompt

    # 术语上限 30 条,且小预算下确实按预算少注入。
    assert 0 < small.included_glossary_count <= 30
    assert small.included_glossary_count < 30

    # is_always_inject 实体永不因预算被丢弃,低优先级实体被截断。
    assert always_ids <= set(small.included_entity_ids)
    assert len(bound_ids & set(small.included_entity_ids)) < len(bound_ids)
    assert "低相关实体01" not in small_prompt

    # 预算充足时术语严格封顶 30 条,但总 token 仍不超预算。
    large = await assemble_book_context(
        session, book=book, chapter=chapters[2], max_tokens=9000
    )
    large_prompt = large.prompt_text
    assert large.budget_tokens == 9000
    assert large.estimated_tokens == estimate_tokens(large_prompt)
    assert large.estimated_tokens <= 9000
    assert large.included_glossary_count == 30
    assert always_ids <= set(large.included_entity_ids)
    assert "低相关实体01" not in large_prompt


# ---------------------------------------------------------------------------
# 场景 4:英文别名/简称命中
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_assembler_matches_glossary_and_entities_by_aliases(db_session):
    from app.services.writing.context_assembler import assemble_book_context

    session = db_session
    book = _book(title="别名命中的书稿")
    chapter = _chapter(
        1,
        title="第 1 章 方法",
        order_index=0,
        outline_brief="FEM方法的收敛性证明需要更严谨的推导。",
        content_md="上一节讨论了 FEM 方法在工程中的普及。",
    )
    glossary_entity = _entity(
        entity_type="glossary",
        name="有限元方法",
        aliases=["FEM", "finite element method"],
        attributes={
            "target_term": "有限元方法",
            "definition": "把连续域离散为有限单元的数值方法。",
        },
    )
    concept_entity = _entity(
        entity_type="concept",
        name="有限元方法",
        aliases=["FEM"],
        summary="工程数值分析的核心方法。",
        attributes={"definition": "工程数值分析的核心方法。"},
    )
    unrelated_entity = _entity(
        entity_type="concept",
        name="谱方法",
        aliases=["spectral method"],
        summary="与本章无关的方法。",
        attributes={"definition": "用正交多项式展开近似解。"},
    )
    session.add_all([book, chapter, glossary_entity, concept_entity, unrelated_entity])
    await session.commit()

    result = await assemble_book_context(
        session,
        book=book,
        chapter=chapter,
        selection_text="请把 FEM 的段落改写得更严谨。",
        max_tokens=3000,
    )
    prompt = result.prompt_text

    # 正文/细纲只出现英文别名 FEM,仍命中中文主名实体与术语。
    assert glossary_entity.id in result.included_entity_ids
    assert concept_entity.id in result.included_entity_ids
    assert unrelated_entity.id not in result.included_entity_ids
    assert result.included_glossary_count == 1
    assert "有限元方法" in prompt
    assert "FEM" in prompt
    assert "谱方法" not in prompt


# ---------------------------------------------------------------------------
# 场景 5:空书稿与首章
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_assembler_handles_empty_book_and_first_chapter_gracefully(
    db_session, monkeypatch
):
    from app.services.writing.context_assembler import (
        assemble_book_context,
        estimate_tokens,
    )

    monkeypatch.setattr(config, "LLM_CONTEXT_WINDOW", 8000)
    session = db_session
    book = _book(title="空白书稿")
    chapter = _chapter(1, title="第 1 章 开篇", order_index=0)
    session.add_all([book, chapter])
    await session.commit()

    result = await assemble_book_context(session, book=book, chapter=chapter)
    prompt = result.prompt_text

    # 默认预算 = max(1200, int(LLM_CONTEXT_WINDOW * 0.55))。
    assert result.budget_tokens == max(1200, int(8000 * 0.55))
    assert result.estimated_tokens == estimate_tokens(prompt)
    assert result.estimated_tokens <= result.budget_tokens

    assert "<book_anchor>" in prompt
    assert "空白书稿" in prompt
    assert "第 1 章 开篇" in prompt
    # 空层不生成空分段,结构干净。
    for tag in (
        "<current_chapter>",
        "<previous_chapters>",
        "<truth_library>",
        "<bound_sources>",
    ):
        assert tag not in prompt, tag
    assert "None" not in prompt
    assert "\n\n\n" not in prompt
    assert prompt.strip() == prompt

    assert result.included_entity_ids == []
    assert result.included_glossary_count == 0
    assert result.included_source_ids == []
    assert result.previous_chapter_ids == []
    assert result.citations == {}

    # 不传 chapter(整书级上下文)时同样安全,只输出固定锚点。
    book_only = await assemble_book_context(session, book=book)
    assert "<book_context" in book_only.prompt_text
    assert "空白书稿" in book_only.prompt_text
    assert "<current_chapter>" not in book_only.prompt_text
    assert "<previous_chapters>" not in book_only.prompt_text
    assert "<truth_library>" not in book_only.prompt_text
    assert "<bound_sources>" not in book_only.prompt_text


# ---------------------------------------------------------------------------
# 场景 6:小说书型格式化
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_context_assembler_fiction_mode_injects_character_arc_and_world_rules(
    db_session,
):
    from app.services.writing.context_assembler import assemble_book_context

    session = db_session
    book = _book(book_type="fiction", title="长夜将明", style_guide={})
    chapters = [
        _chapter(
            1,
            title="第 1 章 序幕",
            order_index=0,
            summary="林鹤在旧港城发现第一处异常。",
        ),
        _chapter(
            2,
            title="第 2 章 异变",
            order_index=1,
            outline_brief="异常升级,林鹤第一次选择付出代价。",
            content_md="雨落在码头的铁皮棚上。",
        ),
    ]
    character = _entity(
        entity_type="character",
        name="林鹤",
        aliases=["鹤"],
        summary="旧港城的年轻测绘师。",
        attributes={
            "role": "主角",
            "appearance": "短发、左手有旧疤",
            "personality": "克制",
            "motivation": "寻找失踪的导师",
            "flaw": "多疑",
            "voice_notes": "语速慢",
            "arc_stages": [
                {"chapter_key": "ch-01", "state": "启程"},
                {"chapter_key": "ch-02", "state": "动摇"},
            ],
            "relations": [
                {
                    "target_entity_id": 9,
                    "relation_type": "导师",
                    "note": "亦师亦友",
                }
            ],
        },
        is_always_inject=True,
        sort_order=0,
    )
    world_rule = _entity(
        entity_type="world_rule",
        name="等价交换",
        summary="潮汐能不可无偿取用。",
        attributes={
            "domain": "潮汐能",
            "constraint": "不可逆转",
            "cost_or_limit": "每次消耗一年寿命",
            "exceptions": ["月圆之夜"],
        },
        chapter_ids=[2],
        sort_order=1,
    )
    timeline = _entity(
        entity_type="timeline",
        name="第三年冬的封印",
        summary="封印在第三年冬出现松动。",
        attributes={
            "story_time": "第三年冬",
            "timeline_order": 3,
            "participants": ["林鹤", "导师"],
            "consequences": "封印松动",
            "chapter_key": "ch-02",
        },
        chapter_ids=[2],
        sort_order=2,
    )
    session.add_all([book, *chapters, character, world_rule, timeline])
    await session.commit()

    result = await assemble_book_context(
        session, book=book, chapter=chapters[1], max_tokens=3000
    )
    prompt = result.prompt_text

    for tag in (
        "<book_anchor>",
        "<current_chapter>",
        "<previous_chapters>",
        "<truth_library>",
    ):
        assert tag in prompt, tag

    # 小说书型模板风格自动合并(禁用词来自 fiction 预设)。
    assert "不由得" in prompt

    # character:外貌 / 动机 / 弧光 / 关系摘要。
    assert "[character] 林鹤" in prompt
    assert "外貌" in prompt
    assert "短发、左手有旧疤" in prompt
    assert "动机" in prompt
    assert "寻找失踪的导师" in prompt
    assert "人物弧光" in prompt
    assert "启程" in prompt
    assert "动摇" in prompt
    assert "人物关系" in prompt
    assert "导师" in prompt
    assert "亦师亦友" in prompt

    # world_rule:约束与代价。
    assert "[world_rule] 等价交换" in prompt
    assert "不可逆转" in prompt
    assert "每次消耗一年寿命" in prompt
    assert "月圆之夜" in prompt

    # timeline:故事时间 / 参与者 / 后果。
    assert "[timeline] 第三年冬的封印" in prompt
    assert "第三年冬" in prompt
    assert "参与者" in prompt
    assert "封印松动" in prompt

    assert {character.id, world_rule.id, timeline.id} <= set(result.included_entity_ids)
    # is_always_inject 人物卡先于按章绑定实体。
    assert prompt.index("[character] 林鹤") < prompt.index("[world_rule] 等价交换")
