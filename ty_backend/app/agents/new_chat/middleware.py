"""LangChain AgentMiddleware for Taiyi dynamic prompting and ZenKB resilience."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelRequest,
    ToolCallRequest,
)
from langchain_core.messages import SystemMessage, ToolMessage

from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.progress_events import emit_custom_event
from app.agents.new_chat.system_prompt import build_zenkb_prompt_addendum
from app.agents.new_chat.tools.zenkb import ZENKB_TOOL_NAMES
from app.config import config
from app.services.zenkb_client import ZenKBError

logger = logging.getLogger(__name__)

LONG_TERM_MEMORY_PROMPT_ADDENDUM = """
<long_term_memory>
Long-term memory is enabled at /memories/ for the current search space and user.
Before relying on remembered context, inspect relevant files under /memories/ with
ls/read_file. When the user explicitly shares a stable long-term research preference,
terminology convention, or recurring project fact, save or update a concise note under
/memories/ (for example /memories/preferences.md). Never store passwords, API keys,
tokens, credentials, or sensitive personal data. Do not attempt to access another
space or user's memory, and do not claim to remember something that is absent from
/memories/ and the current conversation.
</long_term_memory>
""".strip()


def _tool_name(tool_obj: Any) -> str:
    if isinstance(tool_obj, dict):
        return str(
            tool_obj.get("name") or tool_obj.get("function", {}).get("name") or ""
        )
    return str(getattr(tool_obj, "name", ""))


def _emit_zenkb_warning(
    request: ToolCallRequest, tool_name: str, exc: ZenKBError
) -> None:
    runtime = getattr(request, "runtime", None)
    emit_custom_event(
        runtime,
        {
            "type": "zenkb_warning",
            "tool": tool_name,
            "code": exc.code,
            "message": exc.message,
        },
    )


class TaiyiDynamicPromptMiddleware(AgentMiddleware):
    """Dynamically toggles ZenKB tools and prompt instructions per TaiyiContext."""

    def __init__(self, *, include_memory_prompt: bool | None = None) -> None:
        super().__init__()
        self._include_memory_prompt = include_memory_prompt

    def _apply(self, request: ModelRequest) -> ModelRequest:
        runtime = getattr(request, "runtime", None)
        ctx = getattr(runtime, "context", None) if runtime is not None else None
        if not isinstance(ctx, TaiyiContext):
            return request

        update_kwargs: dict[str, Any] = {}
        addenda: list[str] = []

        if not ctx.zenkb_enabled_for_space:
            # The only specialized subagent is ZenKB-backed. Hide delegation when
            # ZenKB is unavailable for this space so the model cannot hand work to
            # a researcher that has no usable evidence tools.
            hidden_tool_names = {*ZENKB_TOOL_NAMES, "task"}
            filtered_tools = [
                t for t in request.tools if _tool_name(t) not in hidden_tool_names
            ]
            update_kwargs["tools"] = filtered_tools
        else:
            addenda.append(build_zenkb_prompt_addendum(ctx.zenkb_collection_catalog))

        memory_prompt_enabled = (
            config.LONG_TERM_MEMORY_ENABLED
            if self._include_memory_prompt is None
            else self._include_memory_prompt
        )
        if memory_prompt_enabled:
            addenda.append(LONG_TERM_MEMORY_PROMPT_ADDENDUM)

        if addenda:
            base_text = request.system_prompt or ""
            combined = "\n\n".join(part for part in [base_text, *addenda] if part)
            update_kwargs["system_message"] = SystemMessage(content=combined)

        return request.override(**update_kwargs) if update_kwargs else request

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Any],
    ):
        return handler(self._apply(request))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[Any]],
    ):
        return await handler(self._apply(request))


class ZenKBResilienceMiddleware(AgentMiddleware):
    """Catches ZenKB tool failures and returns a fallback ToolMessage instead of crashing."""

    @staticmethod
    def _fallback_message(
        tool_name: str,
        tool_call_id: str,
        exc: ZenKBError,
    ) -> ToolMessage:
        logger.warning(
            "ZenKB tool '%s' failed (%s): %s", tool_name, exc.code, exc.message
        )
        content = (
            f"ZenKB tool '{tool_name}' is currently unavailable "
            f"({exc.code}: {exc.message}). Do not retry immediately; fall back to "
            "`search_knowledge_base` for local documents or answer based on already "
            "gathered evidence and inform the user briefly if needed."
        )
        return ToolMessage(content=content, tool_call_id=tool_call_id, name=tool_name)

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Any],
    ):
        name = str(request.tool_call.get("name", ""))
        if name not in ZENKB_TOOL_NAMES:
            return handler(request)
        try:
            return handler(request)
        except ZenKBError as exc:
            _emit_zenkb_warning(request, name, exc)
            return self._fallback_message(
                name, str(request.tool_call.get("id", "")), exc
            )

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[Any]],
    ):
        name = str(request.tool_call.get("name", ""))
        if name not in ZENKB_TOOL_NAMES:
            return await handler(request)
        try:
            return await handler(request)
        except ZenKBError as exc:
            _emit_zenkb_warning(request, name, exc)
            return self._fallback_message(
                name, str(request.tool_call.get("id", "")), exc
            )
