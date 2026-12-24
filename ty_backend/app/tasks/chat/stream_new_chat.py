"""
Streaming task for the new Taiyi deep agent chat.

This module streams responses from the deep agent using the Vercel AI SDK
Data Stream Protocol (SSE format).

LLM configuration is loaded from .env settings.
"""

from __future__ import annotations

import asyncio
import logging
from uuid import uuid4
from app.agents.new_chat.thread_identity import (
    ThreadIdentity,
    StaleThreadError as StaleThreadError,
)
from collections.abc import AsyncGenerator, Iterator
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.agents.new_chat.chat_deepagent import get_or_create_taiyi_deep_agent
from app.agents.new_chat.checkpointer import get_checkpointer
from app.agents.new_chat.turn_recovery import (
    completed_checkpoint,
    reconcile_turn,
    HistoryConflict,
)
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.memory_store import get_memory_store
from app.config import config
from app.db import (
    Book,
    BookChapter,
    Document,
    NewChatMessage,
    NewChatMessageRole,
    NewChatThread,
    SearchSpace,
    async_session_maker,
)
from app.schemas.new_chat import ChatAttachment
from app.services.llm_service import get_agent_llm, get_research_llm
from app.services.new_streaming_service import VercelStreamingService
from app.services.writing.context_assembler import assemble_book_context
from app.services.writing.llm_factory import get_writing_llm
from app.services.zenkb_client import get_zenkb_client
from app.services.zenkb_scope import resolve_space_zenkb_scope
from app.tasks.chat.tool_step_presenter import (
    ToolStepState,
    build_tool_end_step,
    build_tool_output_sse_frames,
    build_tool_start_step,
    extract_todos_from_deepagents,
    normalize_tool_output,
)

logger = logging.getLogger(__name__)

__all__ = [
    "extract_todos_from_deepagents",
    "format_attachments_as_context",
    "format_mentioned_documents_as_context",
    "format_zenkb_metrics_summary",
    "persist_chat_turn",
    "stream_new_chat",
]


def format_attachments_as_context(attachments: list[ChatAttachment]) -> str:
    """Format attachments as context for the agent."""
    if not attachments:
        return ""

    context_parts = ["<user_attachments>"]
    for i, attachment in enumerate(attachments, 1):
        context_parts.append(
            f"<attachment index='{i}' name='{attachment.name}' type='{attachment.type}'>"
        )
        context_parts.append(f"<![CDATA[{attachment.content}]]>")
        context_parts.append("</attachment>")
    context_parts.append("</user_attachments>")

    return "\n".join(context_parts)


def format_mentioned_documents_as_context(documents: list[Document]) -> str:
    """Format mentioned documents as context for the agent."""
    if not documents:
        return ""

    context_parts = ["<mentioned_documents>"]
    context_parts.append(
        "The user has explicitly mentioned the following documents from their knowledge base. "
        "These documents are directly relevant to the query and should be prioritized as primary sources."
    )
    for i, doc in enumerate(documents, 1):
        context_parts.append(
            f"<document index='{i}' id='{doc.id}' title='{doc.title}' type='{doc.document_type.value}'>"
        )
        context_parts.append(f"<![CDATA[{doc.content}]]>")
        context_parts.append("</document>")
    context_parts.append("</mentioned_documents>")

    return "\n".join(context_parts)


def _format_milliseconds(value: Any) -> str | None:
    try:
        return f"{float(value):.0f} ms"
    except (TypeError, ValueError):
        return None


def format_zenkb_metrics_summary(metrics: dict[str, Any]) -> str:
    """Format a compact Chinese summary of ZenKB retrieval telemetry."""
    parts: list[str] = []
    hits = metrics.get("hits")
    if hits is not None:
        parts.append(f"命中 {hits} 条")

    status = str(metrics.get("status") or "")
    ranking_method = metrics.get("ranking_method")
    if status == "degraded":
        parts.append("已降级 RRF")
    else:
        reranker_model = metrics.get("reranker_model")
        if reranker_model:
            parts.append(f"重排模型 {reranker_model}")
        elif ranking_method:
            ranking_text = (
                "RRF" if str(ranking_method).lower() == "rrf" else str(ranking_method)
            )
            parts.append(f"排序 {ranking_text}")

    stage_timings = metrics.get("stage_timings_ms")
    rerank_ms = (
        stage_timings.get("rerank_ms") if isinstance(stage_timings, dict) else None
    )
    if rerank_ms is None:
        rerank_ms = metrics.get("rerank_ms")
    rerank_text = _format_milliseconds(rerank_ms)
    if rerank_text:
        parts.append(f"重排耗时 {rerank_text}")
    duration_text = _format_milliseconds(metrics.get("duration_ms"))
    if duration_text:
        parts.append(f"总耗时 {duration_text}")

    return " · ".join(parts) if parts else "ZenKB 检索完成"


def _extract_text_from_content(content: object | None) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            text = _extract_text_from_content(part)
            if text:
                parts.append(text)
        return "".join(parts)
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
        text = content.get("content")
        if isinstance(text, str):
            return text

    text_attr = getattr(content, "text", None)
    if isinstance(text_attr, str):
        return text_attr
    content_attr = getattr(content, "content", None)
    if isinstance(content_attr, str):
        return content_attr
    return ""


def _extract_assistant_text(event_data: dict[str, Any] | None) -> str | None:
    if not event_data or not isinstance(event_data, dict):
        return None

    output = event_data.get("output")
    if hasattr(output, "update"):
        update = output.update
        if isinstance(update, dict):
            output = update
    if isinstance(output, str) and output.strip():
        return output

    if isinstance(output, dict):
        for key in ("response", "text", "output"):
            value = output.get(key)
            if isinstance(value, str) and value.strip():
                return value

        messages = output.get("messages")
        if hasattr(messages, "value"):
            messages = messages.value
        if not isinstance(messages, list):
            messages = [messages] if messages is not None else []

        for msg in reversed(messages):
            if isinstance(msg, dict):
                role = msg.get("role") or msg.get("type")
                content = msg.get("content")
                has_tool_calls = bool(msg.get("tool_calls"))
            else:
                role = getattr(msg, "role", None) or getattr(msg, "type", None)
                content = getattr(msg, "content", None)
                has_tool_calls = bool(getattr(msg, "tool_calls", None))

            if role in ("assistant", "ai") and not has_tool_calls:
                text = _extract_text_from_content(content)
                if text.strip():
                    return text

    return None


def _iter_update_events(
    payload: Any, pending_tool_names: dict[str, str]
) -> Iterator[dict[str, Any]]:
    """Translate one LangGraph ``updates`` payload into internal event dicts."""
    if not isinstance(payload, dict) and hasattr(payload, "update"):
        payload = payload.update
    if not isinstance(payload, dict):
        return

    for raw_value in payload.values():
        value = (
            raw_value.update
            if not isinstance(raw_value, dict) and hasattr(raw_value, "update")
            else raw_value
        )
        if not isinstance(value, dict):
            continue

        raw_messages = value.get("messages")
        if hasattr(raw_messages, "value"):
            raw_messages = raw_messages.value
        if isinstance(raw_messages, list | tuple):
            messages = list(raw_messages)
        elif raw_messages is None:
            messages = []
        else:
            messages = [raw_messages]

        for message in messages:
            if isinstance(message, AIMessage):
                for tool_call in message.tool_calls or []:
                    tool_name = str(tool_call.get("name") or "unknown_tool")
                    call_id = str(tool_call.get("id") or "")
                    if not call_id:
                        call_id = f"tool-call-{len(pending_tool_names) + 1}"
                    pending_tool_names[call_id] = tool_name
                    tool_input = tool_call.get("args")
                    if tool_input is None:
                        tool_input = {}
                    yield {
                        "event": "on_tool_start",
                        "name": tool_name,
                        "run_id": call_id,
                        "data": {"input": tool_input},
                    }
                yield {
                    "event": "on_chat_model_end",
                    "data": {"output": {"messages": [message]}},
                }
            elif isinstance(message, ToolMessage):
                call_id = str(message.tool_call_id or "")
                tool_name = (
                    message.name or pending_tool_names.get(call_id) or "unknown_tool"
                )
                tool_output: Any = message
                if tool_name == "write_todos" and "todos" in value:
                    tool_output = {
                        "todos": value.get("todos") or [],
                        "result": message.content,
                    }
                yield {
                    "event": "on_tool_end",
                    "name": tool_name,
                    "run_id": call_id,
                    "data": {"output": tool_output},
                }


async def _iter_agent_stream_events(
    agent_stream: Any,
) -> AsyncGenerator[dict[str, Any], None]:
    """Adapt LangGraph multi-mode ``astream`` output into internal event dicts."""
    pending_tool_names: dict[str, str] = {}
    async for item in agent_stream:
        if not (isinstance(item, tuple) and len(item) == 2):
            continue
        mode, payload = item
        if mode == "messages":
            message = payload
            if isinstance(payload, tuple | list) and len(payload) == 2:
                message = payload[0]
            if isinstance(message, AIMessageChunk | AIMessage):
                yield {
                    "event": "on_chat_model_stream",
                    "data": {"chunk": message},
                }
        elif mode == "updates":
            for event in _iter_update_events(payload, pending_tool_names):
                yield event
        elif mode == "custom" and isinstance(payload, dict):
            yield {"event": "on_zenkb_custom", "data": payload}


async def _load_pre_stream_db_context(
    *,
    search_space_id: int,
    mentioned_document_ids: list[int] | None,
    need_space: bool,
    session: AsyncSession | None = None,
    session_maker: Any = None,
) -> tuple[SearchSpace | None, list[Document]]:
    """Load SearchSpace and mentioned documents using a short-lived DB session."""
    if not need_space and not mentioned_document_ids:
        return None, []

    async def _query(db: AsyncSession) -> tuple[SearchSpace | None, list[Document]]:
        space: SearchSpace | None = None
        if need_space:
            space_result = await db.execute(
                select(SearchSpace).where(SearchSpace.id == search_space_id)
            )
            space = space_result.scalars().first()

        mentioned_documents: list[Document] = []
        if mentioned_document_ids:
            doc_result = await db.execute(
                select(Document).filter(
                    Document.id.in_(mentioned_document_ids),
                    Document.search_space_id == search_space_id,
                )
            )
            mentioned_documents = list(doc_result.scalars().all())
        return space, mentioned_documents

    if session is not None:
        return await _query(session)

    maker = session_maker or async_session_maker
    async with maker() as db:
        return await _query(db)


WRITING_CONTEXT_BUDGET_RATIO = 0.35


class WritingBindingError(Exception):
    """A book/chapter binding that cannot be used for this chat turn."""

    def __init__(self, message: str, *, status: int) -> None:
        super().__init__(message)
        self.status = status


async def _prepare_writing_context(
    *,
    search_space_id: int,
    book_id: int,
    chapter_id: int | None,
    session: AsyncSession | None = None,
    session_maker: Any = None,
) -> tuple[Book, BookChapter | None, str]:
    """Load the bound book/chapter and assemble a compact writing context."""

    async def _query(db: AsyncSession) -> tuple[Book, BookChapter | None, str]:
        result = await db.execute(select(Book).where(Book.id == book_id))
        book = result.scalars().first()
        if book is None:
            raise WritingBindingError("Book not found", status=404)
        if int(book.search_space_id) != int(search_space_id):
            raise WritingBindingError(
                "Book does not belong to this search space (403)", status=403
            )

        chapter: BookChapter | None = None
        if chapter_id is not None:
            chapter_result = await db.execute(
                select(BookChapter).where(
                    BookChapter.id == chapter_id,
                    BookChapter.book_id == book.id,
                )
            )
            chapter = chapter_result.scalars().first()
            if chapter is None:
                raise WritingBindingError("Chapter not found", status=404)

        assembled = await assemble_book_context(
            db,
            book=book,
            chapter=chapter,
            max_tokens=max(
                1200, int(config.LLM_CONTEXT_WINDOW * WRITING_CONTEXT_BUDGET_RATIO)
            ),
        )
        return book, chapter, assembled.prompt_text

    if session is not None:
        return await _query(session)
    maker = session_maker or async_session_maker
    async with maker() as db:
        return await _query(db)


def _build_initial_thinking_step(
    *,
    step_id: str,
    user_query: str,
    attachments: list[ChatAttachment] | None,
    mentioned_documents: list[Document],
) -> ToolStepState:
    if attachments and mentioned_documents:
        title = "Analyzing your content"
        action_verb = "Reading"
    elif attachments:
        title = "Reading your content"
        action_verb = "Reading"
    elif mentioned_documents:
        title = "Analyzing referenced content"
        action_verb = "Analyzing"
    else:
        title = "Understanding your request"
        action_verb = "Processing"

    processing_parts: list[str] = [
        user_query[:80] + ("..." if len(user_query) > 80 else "")
    ]

    if attachments:
        names = [
            f"{att.name[:27]}..." if len(att.name) > 30 else att.name
            for att in attachments
        ]
        processing_parts.append(
            f"[{names[0]}]" if len(names) == 1 else f"[{len(names)} files]"
        )

    if mentioned_documents:
        titles = [
            f"{doc.title[:27]}..." if len(doc.title) > 30 else doc.title
            for doc in mentioned_documents
        ]
        processing_parts.append(
            f"[{titles[0]}]" if len(titles) == 1 else f"[{len(titles)} documents]"
        )

    return ToolStepState(
        step_id=step_id,
        tool_name="__initial__",
        title=title,
        items=[f"{action_verb}: {' '.join(processing_parts)}"],
    )


async def persist_chat_turn(
    *,
    identity: ThreadIdentity,
    turn_id: str,
    checkpoint_id: str | None,
    user_query: str,
    assistant_text: str,
    citations: dict[str, Any],
    zenkb_metrics: list[dict[str, Any]],
    session_maker: Any = async_session_maker,
) -> None:
    async with session_maker() as db:
        if not turn_id or not checkpoint_id:
            raise HistoryConflict("Missing turn metadata")
        await identity.claim(db, user_query)
        content = {
            "text": assistant_text,
            "citations": citations,
            "zenkb_metrics": zenkb_metrics,
        }
        db.add_all(
            [
                NewChatMessage(
                    thread_id=identity.chat_id,
                    role=NewChatMessageRole.USER,
                    content=user_query,
                ),
                NewChatMessage(
                    thread_id=identity.chat_id,
                    role=NewChatMessageRole.ASSISTANT,
                    content={
                        **content,
                        "_ty_turn": {
                            "turn_id": turn_id,
                            "checkpoint_id": checkpoint_id,
                            "shape": "object"
                            if citations or zenkb_metrics
                            else "string",
                        },
                    },
                ),
            ]
        )
        await db.commit()


async def stream_new_chat(*, identity=None, **kwargs):
    from contextlib import aclosing
    from app.agents.new_chat.streams import active_stream
    from app.agents.new_chat.thread_identity import hold_thread

    if identity is None:
        if config.is_local:
            raise ValueError("Local requires a trusted thread identity")
        async with aclosing(_stream_new_chat(**kwargs)) as stream:
            async for frame in stream:
                yield frame
        return
    try:
        async with active_stream(), hold_thread(identity.saver_key):
            async with async_session_maker() as db:
                await identity.authorize(db)
            async with aclosing(
                _stream_new_chat(
                    identity=identity,
                    chat_id=identity.chat_id,
                    search_space_id=identity.search_space_id,
                    user_id=str(identity.user_id),
                    **kwargs,
                )
            ) as stream:
                async for frame in stream:
                    yield frame
    except Exception:
        service = VercelStreamingService()
        yield service.format_error("Chat unavailable")
        yield service.format_done()


async def _stream_new_chat(
    user_query: str,
    search_space_id: int,
    chat_id: int,
    session: AsyncSession | None = None,
    attachments: list[ChatAttachment] | None = None,
    mentioned_document_ids: list[int] | None = None,
    user_id: str = "anonymous",
    identity=None,
    book_id: int | None = None,
    chapter_id: int | None = None,
) -> AsyncGenerator[str, None]:
    """Stream chat responses from the Taiyi deep agent using Vercel AI SDK SSE.

    The internal saver key is independent of business lookups.
    When ``session`` is ``None`` (the production FastAPI route), pre-stream
    database reads run inside a short-lived session so no SQLAlchemy connection
    is held open across the lifetime of the SSE stream.
    """
    streaming_service = VercelStreamingService()
    current_text_id: str | None = None

    try:
        writing_prompt = ""
        writing_book: Book | None = None
        writing_chapter: BookChapter | None = None
        if book_id is not None:
            if not (config.WRITING_ENABLED and config.WRITING_AI_ENABLED):
                yield streaming_service.format_error(
                    "Book writing AI is disabled (503: WRITING_AI_ENABLED=FALSE)."
                )
                yield streaming_service.format_done()
                return
            try:
                (
                    writing_book,
                    writing_chapter,
                    writing_prompt,
                ) = await _prepare_writing_context(
                    search_space_id=search_space_id,
                    book_id=book_id,
                    chapter_id=chapter_id,
                    session=session,
                    session_maker=async_session_maker,
                )
            except WritingBindingError as exc:
                yield streaming_service.format_error(f"{exc.status}: {exc}")
                yield streaming_service.format_done()
                return

        writing_mode = writing_book is not None
        llm = await get_agent_llm(session, search_space_id)
        if writing_mode:
            writing_llm = await get_writing_llm()
            if writing_llm is not None:
                llm = writing_llm
        if not llm:
            yield streaming_service.format_error(
                "LLM is not configured. Set ANTHROPIC_MODEL/ANTHROPIC_API_KEY "
                "or LLM_MODEL/LLM_API_KEY."
            )
            yield streaming_service.format_done()
            return

        checkpointer = await get_checkpointer()
        memory_store = await get_memory_store()
        research_llm = await get_research_llm()

        agent = get_or_create_taiyi_deep_agent(
            llm=llm,
            checkpointer=checkpointer,
            store=memory_store,
            research_llm=research_llm,
        )

        zenkb_client = get_zenkb_client() if config.ZENKB_ENABLED else None
        need_space = bool(config.ZENKB_ENABLED and zenkb_client is not None)
        space, mentioned_documents = await _load_pre_stream_db_context(
            search_space_id=search_space_id,
            mentioned_document_ids=mentioned_document_ids,
            need_space=need_space,
            session=session,
        )

        zenkb_collection_ids: tuple[str, ...] = ()
        zenkb_enabled_for_space = False
        zenkb_collection_catalog: tuple[tuple[str, str], ...] = ()
        if need_space and zenkb_client is not None:
            zenkb_status = await zenkb_client.refresh_status()
            zenkb_scope = resolve_space_zenkb_scope(
                zenkb_enabled=config.ZENKB_ENABLED,
                client_ready=zenkb_status.ready,
                space_collection_ids=space.zenkb_collection_ids if space else None,
                default_collection_ids=config.ZENKB_COLLECTION_IDS,
                authorized_collections=zenkb_status.collections,
            )
            zenkb_enabled_for_space = zenkb_scope.enabled
            zenkb_collection_ids = zenkb_scope.allowed_ids
            zenkb_collection_catalog = tuple(
                (collection.id, collection.title)
                for collection in zenkb_scope.allowed_collections
            )

        taiyi_context = TaiyiContext(
            search_space_id=search_space_id,
            user_id=user_id,
            thread_id=str(chat_id),
            session_maker=async_session_maker,
            zenkb_client=zenkb_client,
            zenkb_allowed_collections=zenkb_collection_ids,
            zenkb_enabled_for_space=zenkb_enabled_for_space,
            zenkb_collection_catalog=zenkb_collection_catalog,
            book_id=int(writing_book.id) if writing_book is not None else None,
            chapter_id=(
                int(writing_chapter.id) if writing_chapter is not None else chapter_id
            ),
            writing_mode=writing_mode,
            writing_context_prompt=writing_prompt,
        )

        context_parts: list[str] = []
        if attachments:
            context_parts.append(format_attachments_as_context(attachments))
        if mentioned_documents:
            context_parts.append(
                format_mentioned_documents_as_context(mentioned_documents)
            )
        final_query = (
            f"{'\n\n'.join(context_parts)}\n\n<user_query>{user_query}</user_query>"
            if context_parts
            else user_query
        )

        turn_id = str(uuid4())
        history = await reconcile_turn(identity, agent) if identity else []
        input_state = {"messages": [*history, HumanMessage(content=final_query)]}
        run_config = {
            "metadata": {"turn_id": turn_id},
            "configurable": {
                "thread_id": identity.saver_key if identity else str(chat_id)
            },
            "recursion_limit": 80,
        }

        yield streaming_service.format_message_start()
        yield streaming_service.format_start_step()

        accumulated_text = ""
        final_response_text: str | None = None
        collected_citation_entries: dict[str, dict[str, Any]] = {}
        zenkb_metrics: list[dict[str, Any]] = []

        thinking_step_counter = 0
        tool_steps: dict[str, ToolStepState] = {}
        write_todos_call_count = 0

        def next_thinking_step_id() -> str:
            nonlocal thinking_step_counter
            thinking_step_counter += 1
            return f"thinking-{thinking_step_counter}"

        initial_step = _build_initial_thinking_step(
            step_id=next_thinking_step_id(),
            user_query=user_query,
            attachments=attachments,
            mentioned_documents=mentioned_documents,
        )

        def complete_step(step: ToolStepState) -> str | None:
            if step.completed or step.suppressed:
                return None
            step.completed = True
            return streaming_service.format_thinking_step(
                step_id=step.step_id,
                title=step.title,
                status="completed",
                items=step.items if step.items else None,
            )

        def active_metrics_target() -> ToolStepState | None:
            for step in reversed(list(tool_steps.values())):
                if not step.completed and not step.suppressed:
                    return step
            if not initial_step.completed:
                return initial_step
            return None

        yield streaming_service.format_thinking_step(
            step_id=initial_step.step_id,
            title=initial_step.title,
            status="in_progress",
            items=initial_step.items,
        )

        agent_stream = agent.astream(
            input_state,
            config=run_config,
            context=taiyi_context,
            stream_mode=["messages", "updates", "custom"],
        )
        try:
            async for event in _iter_agent_stream_events(agent_stream):
                event_type = event.get("event", "")

                if event_type == "on_chat_model_stream":
                    chunk = event.get("data", {}).get("chunk")
                    if chunk and hasattr(chunk, "content"):
                        text_delta = _extract_text_from_content(chunk.content)
                        if text_delta:
                            if current_text_id is None:
                                completion = complete_step(initial_step)
                                if completion:
                                    yield completion
                                current_text_id = streaming_service.generate_text_id()
                                yield streaming_service.format_text_start(
                                    current_text_id
                                )
                            yield streaming_service.format_text_delta(
                                current_text_id, text_delta
                            )
                            accumulated_text += text_delta

                elif event_type == "on_chat_model_end":
                    candidate = _extract_assistant_text(event.get("data"))
                    if candidate:
                        final_response_text = candidate

                elif event_type == "on_tool_start":
                    tool_name = event.get("name", "unknown_tool")
                    run_id = event.get("run_id", "")
                    tool_input = event.get("data", {}).get("input", {})

                    if current_text_id is not None:
                        yield streaming_service.format_text_end(current_text_id)
                        current_text_id = None

                    completion = complete_step(initial_step)
                    if completion:
                        yield completion

                    if tool_name == "write_todos":
                        write_todos_call_count += 1

                    title, items, suppressed = build_tool_start_step(
                        tool_name,
                        tool_input,
                        write_todos_call_count=write_todos_call_count,
                    )
                    step_state = ToolStepState(
                        step_id=next_thinking_step_id(),
                        tool_name=tool_name,
                        title=title,
                        items=items,
                        suppressed=suppressed,
                    )
                    tool_steps[run_id] = step_state

                    if not step_state.suppressed:
                        yield streaming_service.format_thinking_step(
                            step_id=step_state.step_id,
                            title=step_state.title,
                            status="in_progress",
                            items=step_state.items if step_state.items else None,
                        )

                    tool_call_id = (
                        f"call_{run_id[:32]}"
                        if run_id
                        else streaming_service.generate_tool_call_id()
                    )
                    yield streaming_service.format_tool_input_start(
                        tool_call_id, tool_name
                    )
                    yield streaming_service.format_tool_input_available(
                        tool_call_id,
                        tool_name,
                        tool_input
                        if isinstance(tool_input, dict)
                        else {"input": tool_input},
                    )

                elif event_type == "on_tool_end":
                    run_id = event.get("run_id", "")
                    tool_name = event.get("name", "unknown_tool")
                    raw_output = event.get("data", {}).get("output", "")
                    tool_output = normalize_tool_output(tool_name, raw_output)
                    tool_call_id = f"call_{run_id[:32]}" if run_id else "call_unknown"

                    step_state = tool_steps.get(run_id)
                    if step_state is None:
                        step_state = ToolStepState(
                            step_id=f"thinking-unknown-{run_id[:8]}",
                            tool_name=tool_name,
                            title=f"Using {tool_name.replace('_', ' ')}",
                            suppressed=(tool_name == "task"),
                        )
                        tool_steps[run_id] = step_state

                    step_state.completed = True
                    if not step_state.suppressed:
                        end_title, end_items = build_tool_end_step(
                            tool_name, step_state, tool_output
                        )
                        step_state.title = end_title
                        step_state.items = end_items
                        yield streaming_service.format_thinking_step(
                            step_id=step_state.step_id,
                            title=end_title,
                            status="completed",
                            items=end_items,
                        )

                    for frame in build_tool_output_sse_frames(
                        streaming_service, tool_name, tool_call_id, tool_output
                    ):
                        yield frame

                elif event_type == "on_zenkb_custom":
                    custom_payload = event.get("data") or {}
                    custom_type = custom_payload.get("type")
                    if custom_type == "zenkb_metrics":
                        zenkb_metrics.append(custom_payload)
                        yield streaming_service.format_zenkb_metrics(custom_payload)
                        target_step = active_metrics_target()
                        if target_step is not None:
                            summary = format_zenkb_metrics_summary(custom_payload)
                            summary_item = f"检索摘要: {summary}"
                            if summary_item not in target_step.items:
                                target_step.items.append(summary_item)
                                yield streaming_service.format_thinking_step(
                                    step_id=target_step.step_id,
                                    title=target_step.title,
                                    status="in_progress",
                                    items=target_step.items,
                                )
                    elif custom_type == "citation_map":
                        entries = custom_payload.get("entries")
                        if isinstance(entries, dict) and entries:
                            collected_citation_entries.update(entries)
                            yield streaming_service.format_citation_map(entries)
                    elif custom_type == "zenkb_warning":
                        warning_text = (
                            custom_payload.get("message")
                            or custom_payload.get("code")
                            or "ZenKB 检索告警"
                        )
                        yield streaming_service.format_terminal_info(
                            f"ZenKB 告警: {warning_text}", "warning"
                        )
                    elif custom_type == "subagent_status":
                        yield streaming_service.format_subagent_status(custom_payload)

        except asyncio.CancelledError:
            logger.info("Chat stream cancelled; closing underlying agent stream")
            raise
        finally:
            aclose = getattr(agent_stream, "aclose", None)
            if callable(aclose):
                await aclose()

        if not accumulated_text and final_response_text:
            current_text_id = streaming_service.generate_text_id()
            yield streaming_service.format_text_start(current_text_id)
            yield streaming_service.format_text_delta(
                current_text_id, final_response_text
            )
            yield streaming_service.format_text_end(current_text_id)
            current_text_id = None
            accumulated_text = final_response_text

        if current_text_id is not None:
            yield streaming_service.format_text_end(current_text_id)
            current_text_id = None

        completion = complete_step(initial_step)
        if completion:
            yield completion
        for step in tool_steps.values():
            completion = complete_step(step)
            if completion:
                yield completion

        persisted_citations = {
            **taiyi_context.citation_registry.to_dict(),
            **collected_citation_entries,
        }
        await persist_chat_turn(
            identity=identity,
            turn_id=turn_id,
            checkpoint_id=await completed_checkpoint(identity, agent, turn_id)
            if identity
            else None,
            user_query=user_query,
            assistant_text=accumulated_text,
            citations=persisted_citations,
            zenkb_metrics=zenkb_metrics,
        )

        yield streaming_service.format_finish_step()
        yield streaming_service.format_finish()
        yield streaming_service.format_done()

    except HistoryConflict:
        yield streaming_service.format_error(
            "Unable to verify chat history. Start a new conversation."
        )
        yield streaming_service.format_done()
    except Exception:
        logger.error("Chat stream failed for thread %s", chat_id, exc_info=True)
        if current_text_id is not None:
            yield streaming_service.format_text_end(current_text_id)
        yield streaming_service.format_error(
            "Chat failed. Please check conversation history."
        )
        yield streaming_service.format_done()
