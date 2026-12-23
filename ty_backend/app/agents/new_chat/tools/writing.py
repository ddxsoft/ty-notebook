"""Read-mostly writing tools for the Taiyi book studio (M2-3).

Every tool is scoped to ``TaiyiContext``: it only ever reads/writes the book bound
to the current run (``book_id``) inside the current search space, and all writes
go through the human-in-the-loop ``book_proposals`` queue. Chapter bodies and
truth-library entities are never mutated directly by the agent.

Each call opens its own short session from ``context.session_maker`` so parallel
tool calls inside one agent turn never share a conflicting AsyncSession.
"""

from __future__ import annotations

from typing import Any

from langchain.tools import ToolRuntime, tool
from sqlalchemy import select

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.progress_events import emit_custom_event
from app.db import Book, BookChapter, BookChapterSource, BookEntity, BookProposal
from app.services.writing.entity_service import (
    DuplicateEntityError,
    list_entities,
    list_merged_glossary,
)

WRITING_TOOL_NAMES = frozenset(
    {
        "get_book_overview",
        "read_book_chapter",
        "search_book_entities",
        "list_chapter_sources",
        "propose_book_update",
    }
)

PROPOSAL_TYPES = frozenset(
    {
        "entity_create",
        "entity_update",
        "summary_update",
        "chapter_patch",
        "outline_update",
    }
)

_UNBOUND_MESSAGE = (
    "当前对话未绑定书稿(book_id 为空),写作工具不可用。"
    "请在写作台或带 book_id 的会话中使用。"
)
_NO_SESSION_MESSAGE = "当前运行环境缺少数据库会话,写作工具不可用。"


class _ScopeError(Exception):
    """Raised when the bound book is unreachable from the current context."""


def _one_line(value: Any, limit: int = 0) -> str:
    text = " ".join(str(value or "").split())
    if limit and len(text) > limit:
        return f"{text[:limit]}…"
    return text


async def _load_scoped_book(db: Any, ctx: TaiyiContext) -> Book:
    """Load ``ctx.book_id`` and assert it belongs to ``ctx.search_space_id``."""
    if ctx.book_id is None:
        raise _ScopeError(_UNBOUND_MESSAGE)
    book = await db.get(Book, int(ctx.book_id))
    if book is None:
        raise _ScopeError(f"书稿 #{ctx.book_id} 不存在或已被删除,写作工具不可用。")
    if int(book.search_space_id) != int(ctx.search_space_id):
        raise _ScopeError(
            f"书稿 #{ctx.book_id} 不属于当前空间,无权访问该书的任何内容。"
        )
    return book


async def _load_scoped_chapter(db: Any, book: Book, chapter_id: int) -> BookChapter:
    chapter = await db.get(BookChapter, int(chapter_id))
    if chapter is None or int(chapter.book_id) != int(book.id):
        raise _ScopeError(f"章节 #{chapter_id} 不属于本书稿,写作工具不可用。")
    return chapter


def _format_style_guide(style: dict[str, Any]) -> list[str]:
    if not isinstance(style, dict):
        return []
    lines: list[str] = []
    for keys, label in (
        (("pov", "perspective"), "视角"),
        (("tone",), "语气"),
        (("tense",), "时态"),
        (("citation_style",), "引用规范"),
        (("sample_prose", "sample_paragraph"), "样例段落"),
        (("custom_instructions", "custom_instruction"), "自定义指令"),
    ):
        raw = next((style.get(k) for k in keys if style.get(k)), None)
        value = _one_line(raw, 300)
        if value:
            lines.append(f"- {label}: {value}")
    forbidden = style.get("forbidden_phrases")
    if isinstance(forbidden, list) and forbidden:
        lines.append(
            "- 禁用 AI 高频词: " + "、".join(_one_line(item) for item in forbidden)
        )
    rules = style.get("formatting_rules")
    if isinstance(rules, list) and rules:
        lines.append("- 排版规则: " + "; ".join(_one_line(item) for item in rules))
    return lines


def _format_toc(
    chapters: list[BookChapter], current_chapter_id: int | None
) -> list[str]:
    lines: list[str] = []
    for node in chapters:
        depth = max(0, int(node.level or 1) - 1)
        marker = " (当前章)" if current_chapter_id == node.id else ""
        brief = _one_line(node.outline_brief, 40)
        suffix = f" — {brief}" if brief else ""
        lines.append(
            f"{'  ' * depth}- [{node.chapter_key}] {node.title}{marker}{suffix}"
        )
    return lines


async def _fetch_chapters(db: Any, book_id: int) -> list[BookChapter]:
    result = await db.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book_id)
        .order_by(BookChapter.order_index.asc(), BookChapter.id.asc())
    )
    return list(result.scalars().all())


def create_get_book_overview_tool():
    @tool
    async def get_book_overview(runtime: ToolRuntime[TaiyiContext]) -> str:
        """读取当前书稿的元信息、文风规范与精简目录骨架(不含正文)。"""
        ctx = runtime.context
        if ctx.book_id is None:
            return _UNBOUND_MESSAGE
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE
        try:
            async with ctx.session_maker() as db:
                book = await _load_scoped_book(db, ctx)
                chapters = await _fetch_chapters(db, int(book.id))
        except _ScopeError as exc:
            return str(exc)

        lines = [
            f"<book_overview book_id='{book.id}'>",
            f"- 书名: {book.title}",
        ]
        if book.subtitle:
            lines.append(f"- 副标题: {book.subtitle}")
        if book.author:
            lines.append(f"- 作者: {book.author}")
        lines.append(
            f"- 书型: {book.book_type} | 语言: {book.language} | 状态: {book.status}"
        )
        if book.target_audience:
            lines.append(f"- 目标读者: {book.target_audience}")
        lines.append(
            f"- 目标字数: {book.target_word_count} | 当前字数: {book.total_word_count}"
            f" | 章节数: {book.total_chapters}"
        )
        if book.description:
            lines.append(f"- 简介: {_one_line(book.description, 400)}")
        style_lines = _format_style_guide(book.style_guide or {})
        if style_lines:
            lines.append("## 文风规范")
            lines.extend(style_lines)
        lines.append("## 目录骨架")
        lines.extend(_format_toc(chapters, ctx.chapter_id))
        lines.append("</book_overview>")
        return "\n".join(lines)

    return get_book_overview


def create_read_book_chapter_tool():
    @tool
    async def read_book_chapter(
        runtime: ToolRuntime[TaiyiContext],
        chapter_id: int | None = None,
        offset: int = 0,
        limit: int = 4000,
    ) -> str:
        """按字符区间分页精读同书章节;默认读取当前章的细纲、节拍、摘要与正文。"""
        ctx = runtime.context
        if ctx.book_id is None:
            return _UNBOUND_MESSAGE
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE
        start = max(0, int(offset or 0))
        window = max(200, min(int(limit or 4000), 8000))
        target_id = int(chapter_id) if chapter_id is not None else ctx.chapter_id
        try:
            async with ctx.session_maker() as db:
                book = await _load_scoped_book(db, ctx)
                if target_id is None:
                    chapters = await _fetch_chapters(db, int(book.id))
                    if not chapters:
                        return "本书稿尚无章节。"
                    chapter = chapters[0]
                else:
                    chapter = await _load_scoped_chapter(db, book, target_id)
        except _ScopeError as exc:
            return str(exc)

        content = chapter.content_md or ""
        end = min(len(content), start + window)
        snippet = content[start:end]
        lines = [
            f"<chapter id='{chapter.id}' key='{chapter.chapter_key}'"
            f" version='{chapter.version}'>",
            f"## {chapter.title}({chapter.status},{chapter.word_count} 字)",
        ]
        if chapter.target_word_count:
            lines.append(f"- 目标字数: {chapter.target_word_count}")
        if chapter.outline_brief:
            lines.append(f"## 细纲\n{_one_line(chapter.outline_brief)}")
        beats = chapter.beat_sheet if isinstance(chapter.beat_sheet, list) else []
        if beats:
            beat_lines: list[str] = []
            for index, beat in enumerate(beats, start=1):
                if isinstance(beat, dict):
                    heading = _one_line(
                        beat.get("heading") or beat.get("title") or beat.get("name")
                    )
                    detail = _one_line(
                        beat.get("goal") or beat.get("detail") or beat.get("summary")
                    )
                    status_tag = "[已完成]" if beat.get("done") else "[待写]"
                    target_words = beat.get("target_words")
                    words_tag = f" ({target_words}字)" if target_words else ""
                    text = (
                        f"{heading}: {detail}"
                        if heading and detail and detail != heading
                        else (heading or detail)
                    )
                    if text:
                        text = f"{status_tag} {text}{words_tag}"
                else:
                    text = _one_line(beat)
                if text:
                    beat_lines.append(f"{index}. {text}")
            if beat_lines:
                lines.append("## 节拍\n" + "\n".join(beat_lines))
        if chapter.summary:
            lines.append(f"## 章节摘要\n{_one_line(chapter.summary)}")
        if snippet:
            lines.append(f"## 正文(字符 {start}-{end} / 共 {len(content)})\n{snippet}")
        elif content:
            lines.append(f"## 正文\n(该区间为空,正文共 {len(content)} 字符)")
        else:
            lines.append("## 正文\n(尚未写作)")
        lines.append("</chapter>")
        return "\n".join(lines)

    return read_book_chapter


def create_search_book_entities_tool():
    @tool
    async def search_book_entities(
        runtime: ToolRuntime[TaiyiContext],
        entity_type: str | None = None,
        query: str | None = None,
    ) -> str:
        """查询本书真相库实体(可按类型/关键词过滤)以及「本书覆盖空间」的两级术语表。"""
        ctx = runtime.context
        if ctx.book_id is None:
            return _UNBOUND_MESSAGE
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE
        try:
            async with ctx.session_maker() as db:
                book = await _load_scoped_book(db, ctx)
                entities = await list_entities(
                    db,
                    int(book.id),
                    entity_type=entity_type,
                    query=query,
                )
                glossary: list[dict[str, Any]] = []
                if book.search_space_id is not None:
                    glossary = await list_merged_glossary(
                        db,
                        search_space_id=int(book.search_space_id),
                        book_id=int(book.id),
                    )
        except _ScopeError as exc:
            return str(exc)
        except (DuplicateEntityError, ValueError) as exc:
            return f"查询参数不合法:{exc}"

        lines = [f"<book_entities book_id='{ctx.book_id}'>"]
        if not entities:
            lines.append("(无匹配实体)")
        for entity in entities:
            flags = []
            if entity.is_always_inject:
                flags.append("强制注入")
            if entity.chapter_ids:
                flags.append(
                    "关联章节:" + ",".join(str(item) for item in entity.chapter_ids)
                )
            header = f"### [{entity.entity_type}] {entity.name}"
            if flags:
                header += f"({';'.join(flags)})"
            lines.append(header)
            if entity.aliases:
                lines.append("- 别名: " + "、".join(str(a) for a in entity.aliases))
            if entity.summary:
                lines.append(f"- 摘要: {_one_line(entity.summary, 400)}")
            attributes = (
                entity.attributes if isinstance(entity.attributes, dict) else {}
            )
            for key, value in attributes.items():
                if value in (None, "", [], {}):
                    continue
                lines.append(f"- {key}: {_one_line(value, 300)}")
        glossary_needle = (query or "").strip().lower()
        if glossary:
            matched = [
                entry
                for entry in glossary
                if not glossary_needle
                or glossary_needle
                in f"{entry.get('source_term', '')} {entry.get('target_term', '')}".lower()
            ]
            if matched:
                lines.append("## 两级术语表")
                for entry in matched[:30]:
                    scope = "本书" if entry.get("scope") == "book" else "空间继承"
                    lines.append(
                        f"- {entry.get('source_term')} → {entry.get('target_term')}"
                        f"({scope})"
                    )
        lines.append("</book_entities>")
        return "\n".join(lines)

    return search_book_entities


def create_list_chapter_sources_tool():
    @tool
    async def list_chapter_sources(
        runtime: ToolRuntime[TaiyiContext],
        chapter_id: int | None = None,
    ) -> str:
        """列出本章绑定的参考素材(阅读器摘录、笔记、ZenKB 片段)与全书公共素材。"""
        ctx = runtime.context
        if ctx.book_id is None:
            return _UNBOUND_MESSAGE
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE
        target_id = int(chapter_id) if chapter_id is not None else ctx.chapter_id
        try:
            async with ctx.session_maker() as db:
                book = await _load_scoped_book(db, ctx)
                if target_id is not None:
                    await _load_scoped_chapter(db, book, target_id)
                result = await db.execute(
                    select(BookChapterSource)
                    .where(BookChapterSource.book_id == int(book.id))
                    .order_by(BookChapterSource.id.asc())
                )
                sources = list(result.scalars().all())
        except _ScopeError as exc:
            return str(exc)

        scoped = [
            source
            for source in sources
            if source.chapter_id is None
            or target_id is None
            or int(source.chapter_id) == target_id
        ]
        lines = [f"<chapter_sources book_id='{ctx.book_id}'>"]
        if not scoped:
            lines.append("(本章尚未绑定素材)")
        for source in scoped:
            handle = f"[citation:{source.citation_key}]" if source.citation_key else ""
            scope = "本章" if source.chapter_id is not None else "全书"
            lines.append(
                f"### {handle} {source.title}({scope} / {source.source_type}"
                f" / {source.usage_role})"
            )
            if source.excerpt:
                lines.append(_one_line(source.excerpt, 800))
            if source.author_note:
                lines.append(f"- 作者批注: {_one_line(source.author_note, 200)}")
        lines.append("</chapter_sources>")
        return "\n".join(lines)

    return list_chapter_sources


def create_propose_book_update_tool():
    @tool
    async def propose_book_update(
        runtime: ToolRuntime[TaiyiContext],
        proposal_type: str,
        title: str,
        rationale: str,
        payload: dict[str, Any],
        chapter_id: int | None = None,
        target_id: int | None = None,
    ) -> str:
        """向待审队列提交设定/摘要/正文修订提案(绝不直接改写正文或已有实体)。"""
        ctx = runtime.context
        if ctx.book_id is None:
            return _UNBOUND_MESSAGE
        if ctx.session_maker is None:
            return _NO_SESSION_MESSAGE

        normalized_type = (proposal_type or "").strip().lower()
        if normalized_type not in PROPOSAL_TYPES:
            return (
                f"不支持的提案类型 {proposal_type!r};"
                f"仅支持 {', '.join(sorted(PROPOSAL_TYPES))}。"
            )
        clean_title = _one_line(title, 300)
        if not clean_title:
            return "提案标题不能为空。"
        if not isinstance(payload, dict):
            return "提案 payload 必须是对象。"

        try:
            async with ctx.session_maker() as db:
                book = await _load_scoped_book(db, ctx)
                resolved_chapter_id = (
                    chapter_id if chapter_id is not None else ctx.chapter_id
                )
                if resolved_chapter_id is not None:
                    chapter = await _load_scoped_chapter(
                        db, book, int(resolved_chapter_id)
                    )
                    resolved_chapter_id = int(chapter.id)
                if target_id is not None and normalized_type in {
                    "entity_update",
                    "entity_delete",
                }:
                    entity = await db.get(BookEntity, int(target_id))
                    if entity is None or int(entity.book_id) != int(book.id):
                        return f"目标实体 #{target_id} 不属于本书稿,提案未提交。"
                proposal = BookProposal(
                    book_id=int(book.id),
                    chapter_id=resolved_chapter_id,
                    proposal_type=normalized_type,
                    target_id=int(target_id) if target_id is not None else None,
                    title=clean_title,
                    rationale=_one_line(rationale, 4000),
                    payload=payload,
                    status="pending",
                )
                db.add(proposal)
                await db.flush()
                proposal_id = int(proposal.id)
                await db.commit()
        except _ScopeError as exc:
            return str(exc)

        emit_custom_event(
            runtime,
            {
                "type": "book_proposal_created",
                "proposal_id": proposal_id,
                "title": clean_title,
                "proposal_type": normalized_type,
                "chapter_id": resolved_chapter_id,
            },
        )
        return (
            f"已提交提案 #{proposal_id}:{clean_title}"
            f"({normalized_type},状态 pending,等待作者在待审队列确认)。"
        )

    return propose_book_update


__all__ = [
    "PROPOSAL_TYPES",
    "WRITING_TOOL_NAMES",
    "create_get_book_overview_tool",
    "create_list_chapter_sources_tool",
    "create_propose_book_update_tool",
    "create_read_book_chapter_tool",
    "create_search_book_entities_tool",
]
