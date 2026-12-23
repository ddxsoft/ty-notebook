"""Compiled research subagents and their progress event middleware."""

from __future__ import annotations

from typing import Any

from deepagents.middleware import CompiledSubAgent
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import (
    TaiyiDynamicPromptMiddleware,
    ZenKBResilienceMiddleware,
)
from app.agents.new_chat.progress_events import (
    bridged_stream_writer,
    emit_custom_event,
    get_active_stream_writer,
)
from app.agents.new_chat.tools.writing import (
    create_get_book_overview_tool,
    create_list_chapter_sources_tool,
    create_read_book_chapter_tool,
    create_search_book_entities_tool,
)
from app.agents.new_chat.tools.zenkb import (
    create_expand_zenkb_chunk_tool,
    create_read_zenkb_document_tool,
    create_search_zenkb_tool,
)

ZENKB_RESEARCHER_NAME = "zenkb_researcher"
ZENKB_RESEARCHER_DESCRIPTION = (
    "Isolated-context research specialist for multi-hop ZenKB questions. "
    "Delegate focused sub-questions that need multiple searches, expanded "
    "chunk context, or conflict/history checks. It returns a concise evidence "
    "brief with verified [citation:zk-N] handles and never chats with the user."
)
ZENKB_RESEARCHER_SYSTEM_PROMPT = """
You are zenkb_researcher, a focused read-only research subagent for Taiyi.
Decompose the assigned question into verifiable sub-questions, search ZenKB for each,
and expand truncated or incomplete snippets before trusting them. Cross-check
conflicting evidence and version history; explicitly label superseded material as a
historical version. Use only evidence returned by the ZenKB tools. Return a concise,
structured brief with no greeting or filler, and preserve exact short handles such as
[citation:zk-1]. Never invent handles or collection IDs. If evidence is unavailable,
say so plainly and suggest what remains uncertain.
""".strip()

BOOK_CONTINUITY_REVIEWER_NAME = "book_continuity_reviewer"
WRITING_SUBAGENT_NAMES = frozenset({BOOK_CONTINUITY_REVIEWER_NAME})
BOOK_CONTINUITY_REVIEWER_DESCRIPTION = (
    "Read-only continuity editor for one book in the Taiyi writing studio. "
    "Delegate cross-chapter consistency questions: timeline conflicts, "
    "character/terminology drift, dangling citations and argument gaps. It only "
    "reads the bound book and ZenKB evidence, then returns a prioritized issue "
    "brief; it never edits the manuscript."
)
BOOK_CONTINUITY_REVIEWER_SYSTEM_PROMPT = """
You are book_continuity_reviewer, a read-only continuity editor for Taiyi.
You are bound to exactly one book. Never ask for a book id, never reach another
book or search space, and never attempt to rewrite, overwrite or save anything.

Review the assigned chapters for cross-chapter consistency:
- timeline and factual contradictions;
- terminology drift against the truth library and merged glossary;
- character/world-rule inconsistencies;
- dangling or unverifiable [citation:...] handles;
- argument gaps and unsupported claims.

Use only the book tools and verified ZenKB evidence. For every issue return:
severity (error/warning/info), category, chapter identifier, an exact short
excerpt copied from the manuscript, what it conflicts with, a concise
description, and a concrete suggested fix. If you find nothing, say so plainly.
Never invent citations or excerpts.
""".strip()


def _subagent_status_event(
    name: str,
    status: str,
    *,
    summary: str | None = None,
    call_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "subagent_status",
        "name": name,
        "status": status,
    }
    if call_id:
        payload["call_id"] = call_id
    if summary:
        payload["summary"] = summary
    return payload


def _compact_summary(text: str, *, limit: int = 240) -> str | None:
    compact = " ".join(text.split())
    if not compact:
        return None
    return compact[:limit] + ("…" if len(compact) > limit else "")


def _summary_from_tool_result(result: Any) -> str | None:
    message: ToolMessage | None = None
    if isinstance(result, ToolMessage):
        message = result
    elif isinstance(result, Command):
        update = result.update
        if isinstance(update, dict):
            messages = update.get("messages")
            if isinstance(messages, list | tuple):
                message = next(
                    (item for item in messages if isinstance(item, ToolMessage)),
                    None,
                )
    if message is None:
        return None
    content = message.content
    if isinstance(content, str):
        return _compact_summary(content)
    if isinstance(content, list):
        text = "".join(
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in content
        )
        return _compact_summary(text)
    return None


class SubagentProgressMiddleware(AgentMiddleware):
    """Emit structured running/completed status events through the parent stream."""

    def __init__(self, subagent_name: str) -> None:
        super().__init__()
        self.subagent_name = subagent_name

    @staticmethod
    def _emit(runtime: Any, payload: dict[str, Any]) -> None:
        # When the parent task bridge is active it already emits status events
        # and forwards our custom events, avoiding duplicate SSE frames.
        if get_active_stream_writer() is not None:
            return
        emit_custom_event(runtime, payload)

    @staticmethod
    def _completion_summary(state: dict[str, Any]) -> str | None:
        messages = state.get("messages") if isinstance(state, dict) else None
        if not isinstance(messages, list | tuple):
            return None
        for message in reversed(messages):
            if not isinstance(message, AIMessage):
                continue
            text = getattr(message, "text", None)
            if not isinstance(text, str) or not text.strip():
                content = message.content
                text = content if isinstance(content, str) else ""
            compact = " ".join(text.split())
            if compact:
                return compact[:240] + ("…" if len(compact) > 240 else "")
        return None

    def before_agent(self, state: Any, runtime: Any) -> None:
        self._emit(
            runtime,
            _subagent_status_event(self.subagent_name, "running"),
        )

    async def abefore_agent(self, state: Any, runtime: Any) -> None:
        self.before_agent(state, runtime)

    def after_agent(self, state: Any, runtime: Any) -> None:
        self._emit(
            runtime,
            _subagent_status_event(
                self.subagent_name,
                "completed",
                summary=self._completion_summary(state),
            ),
        )

    async def aafter_agent(self, state: Any, runtime: Any) -> None:
        self.after_agent(state, runtime)


class SubagentToolProgressMiddleware(AgentMiddleware):
    """Track task lifecycle and bridge nested custom events to the parent stream.

    DeepAgents runs compiled subagents with only ``values``/``checkpoints``
    stream modes, so a child's ``runtime.stream_writer`` does not reach the
    parent. The parent's task tool call has the exact same lifecycle and does
    have the parent stream writer. Binding that writer for the task scope lets
    nested ZenKB telemetry and citation-map events reach the real-time SSE UI.
    """

    def __init__(self, subagent_names: set[str] | frozenset[str]) -> None:
        super().__init__()
        self.subagent_names = frozenset(subagent_names)

    def _target(self, request: Any) -> str | None:
        tool_call = getattr(request, "tool_call", None)
        if not isinstance(tool_call, dict) or tool_call.get("name") != "task":
            return None
        args = tool_call.get("args")
        if not isinstance(args, dict):
            return None
        target = args.get("subagent_type")
        return (
            target
            if isinstance(target, str) and target in self.subagent_names
            else None
        )

    @staticmethod
    def _emit(request: Any, payload: dict[str, Any]) -> None:
        runtime = getattr(request, "runtime", None)
        writer = getattr(runtime, "stream_writer", None)
        if callable(writer):
            writer(payload)

    @staticmethod
    def _call_id(request: Any) -> str | None:
        tool_call = getattr(request, "tool_call", None)
        if not isinstance(tool_call, dict):
            return None
        raw_id = tool_call.get("id")
        return str(raw_id) if raw_id else None

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        target = self._target(request)
        if target is None:
            return handler(request)
        call_id = self._call_id(request)
        self._emit(request, _subagent_status_event(target, "running", call_id=call_id))
        writer = getattr(getattr(request, "runtime", None), "stream_writer", None)
        with bridged_stream_writer(writer):
            try:
                result = handler(request)
            except Exception:
                self._emit(
                    request,
                    _subagent_status_event(
                        target,
                        "completed",
                        summary="Research subagent ended before returning a brief.",
                        call_id=call_id,
                    ),
                )
                raise
        self._emit(
            request,
            _subagent_status_event(
                target,
                "completed",
                summary=_summary_from_tool_result(result),
                call_id=call_id,
            ),
        )
        return result

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        target = self._target(request)
        if target is None:
            return await handler(request)
        call_id = self._call_id(request)
        self._emit(request, _subagent_status_event(target, "running", call_id=call_id))
        writer = getattr(getattr(request, "runtime", None), "stream_writer", None)
        with bridged_stream_writer(writer):
            try:
                result = await handler(request)
            except Exception:
                self._emit(
                    request,
                    _subagent_status_event(
                        target,
                        "completed",
                        summary="Research subagent ended before returning a brief.",
                        call_id=call_id,
                    ),
                )
                raise
        self._emit(
            request,
            _subagent_status_event(
                target,
                "completed",
                summary=_summary_from_tool_result(result),
                call_id=call_id,
            ),
        )
        return result


def build_zenkb_researcher_subagent(*, model: BaseChatModel) -> CompiledSubAgent:
    """Compile the isolated ZenKB research subagent with Taiyi context schema."""
    compiled = create_agent(
        model=model,
        tools=[
            create_search_zenkb_tool(),
            create_expand_zenkb_chunk_tool(),
            create_read_zenkb_document_tool(),
        ],
        system_prompt=ZENKB_RESEARCHER_SYSTEM_PROMPT,
        middleware=[
            TaiyiDynamicPromptMiddleware(include_memory_prompt=False),
            ZenKBResilienceMiddleware(),
            SubagentProgressMiddleware(ZENKB_RESEARCHER_NAME),
        ],
        context_schema=TaiyiContext,
    )
    return {
        "name": ZENKB_RESEARCHER_NAME,
        "description": ZENKB_RESEARCHER_DESCRIPTION,
        "runnable": compiled,
    }


def build_book_continuity_reviewer_subagent(
    *, model: BaseChatModel
) -> CompiledSubAgent:
    """Compile the isolated, strictly read-only continuity reviewer subagent."""
    compiled = create_agent(
        model=model,
        tools=[
            create_get_book_overview_tool(),
            create_read_book_chapter_tool(),
            create_search_book_entities_tool(),
            create_list_chapter_sources_tool(),
            create_search_zenkb_tool(),
            create_expand_zenkb_chunk_tool(),
            create_read_zenkb_document_tool(),
        ],
        system_prompt=BOOK_CONTINUITY_REVIEWER_SYSTEM_PROMPT,
        middleware=[
            TaiyiDynamicPromptMiddleware(include_memory_prompt=False),
            ZenKBResilienceMiddleware(),
            SubagentProgressMiddleware(BOOK_CONTINUITY_REVIEWER_NAME),
        ],
        context_schema=TaiyiContext,
    )
    return {
        "name": BOOK_CONTINUITY_REVIEWER_NAME,
        "description": BOOK_CONTINUITY_REVIEWER_DESCRIPTION,
        "runnable": compiled,
    }


def build_taiyi_subagents(
    *,
    main_llm: BaseChatModel,
    research_llm: BaseChatModel | None = None,
    enabled: bool = True,
) -> list[CompiledSubAgent]:
    """Build enabled Taiyi subagent specs, preferring the lighter research model."""
    if not enabled:
        return []
    return [
        build_zenkb_researcher_subagent(model=research_llm or main_llm),
        build_book_continuity_reviewer_subagent(model=research_llm or main_llm),
    ]
