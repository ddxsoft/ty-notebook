"""
Taiyi deep agent factory and compiled graph cache.

The compiled graph is stateless with respect to request-scoped data; per-request
values (`search_space_id`, `user_id`, `session_maker`, `citation_registry`, etc.)
are passed at invocation time via `context=TaiyiContext(...)`.
"""

from collections.abc import Sequence
from typing import Any

from deepagents import create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore
from langgraph.types import Checkpointer

from app.agents.new_chat.backends import (
    SKILLS_MOUNT_PREFIX,
    build_taiyi_backend,
    build_taiyi_permissions,
)
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import (
    TaiyiDynamicPromptMiddleware,
    ZenKBResilienceMiddleware,
)
from app.agents.new_chat.subagents import (
    WRITING_SUBAGENT_NAMES,
    ZENKB_RESEARCHER_NAME,
    SubagentToolProgressMiddleware,
    build_taiyi_subagents,
)
from app.agents.new_chat.system_prompt import build_taiyi_system_prompt
from app.agents.new_chat.tools import build_tools
from app.config import config

_agent_cache: dict[tuple[Any, ...], Any] = {}


def _llm_cache_key(llm: BaseChatModel) -> tuple[str, str]:
    model_name = (
        getattr(llm, "model_name", None) or getattr(llm, "model", None) or repr(llm)
    )
    return (type(llm).__qualname__, str(model_name))


def _resolve_feature_flags(
    *,
    enable_subagents: bool | None,
    enable_skills: bool | None,
    enable_memories: bool | None,
) -> tuple[bool, bool, bool]:
    return (
        config.DEEPAGENT_SUBAGENT_ENABLED
        if enable_subagents is None
        else enable_subagents,
        config.SKILLS_ENABLED if enable_skills is None else enable_skills,
        config.LONG_TERM_MEMORY_ENABLED if enable_memories is None else enable_memories,
    )


def create_taiyi_deep_agent(
    llm: BaseChatModel,
    checkpointer: Checkpointer,
    *,
    enabled_tools: list[str] | None = None,
    disabled_tools: list[str] | None = None,
    additional_tools: Sequence[BaseTool] | None = None,
    middleware: Sequence[Any] | None = None,
    backend: Any | None = None,
    store: BaseStore | None = None,
    research_llm: BaseChatModel | None = None,
    subagents: Sequence[Any] | None = None,
    enable_subagents: bool | None = None,
    enable_skills: bool | None = None,
    enable_memories: bool | None = None,
):
    """Create a compiled Taiyi deep agent with M4 routes and optional features."""
    subagent_enabled, skills_enabled, memories_enabled = _resolve_feature_flags(
        enable_subagents=enable_subagents,
        enable_skills=enable_skills,
        enable_memories=enable_memories,
    )
    tools = build_tools(
        enabled_tools=enabled_tools,
        disabled_tools=disabled_tools,
        additional_tools=list(additional_tools) if additional_tools else None,
    )

    system_prompt = build_taiyi_system_prompt()

    resolved_middleware: list[Any] = list(middleware) if middleware else []
    include_memory_prompt = memories_enabled and store is not None
    if subagents is not None:
        resolved_subagents = list(subagents) if subagent_enabled else []
    else:
        resolved_subagents = build_taiyi_subagents(
            main_llm=llm,
            research_llm=research_llm,
            enabled=subagent_enabled,
        )
    # The continuity reviewer is a writing-only capability: it must not keep
    # "task" alive on home chat when ZenKB is unavailable. Only genuinely
    # general-purpose non-ZenKB subagents widen the home-chat tool surface.
    subagent_names = [
        str(spec.get("name")) for spec in resolved_subagents if isinstance(spec, dict)
    ]
    has_non_zenkb_subagents = any(
        name != ZENKB_RESEARCHER_NAME and name not in WRITING_SUBAGENT_NAMES
        for name in subagent_names
    )
    has_writing_subagents = any(
        name in WRITING_SUBAGENT_NAMES for name in subagent_names
    )
    if not any(
        isinstance(m, TaiyiDynamicPromptMiddleware) for m in resolved_middleware
    ):
        resolved_middleware.append(
            TaiyiDynamicPromptMiddleware(
                include_memory_prompt=include_memory_prompt,
                has_non_zenkb_subagents=has_non_zenkb_subagents,
                has_writing_subagents=has_writing_subagents,
            )
        )
    for required_middleware in (
        ZenKBResilienceMiddleware,
        TodoListMiddleware,
    ):
        if not any(isinstance(m, required_middleware) for m in resolved_middleware):
            resolved_middleware.append(required_middleware())

    tracked_subagents = frozenset(
        str(spec["name"])
        for spec in resolved_subagents
        if isinstance(spec, dict) and spec.get("name")
    )
    if tracked_subagents:
        resolved_middleware.append(SubagentToolProgressMiddleware(tracked_subagents))

    resolved_backend = (
        backend
        if backend is not None
        else build_taiyi_backend(
            include_skills=skills_enabled,
            include_memories=memories_enabled and store is not None,
            store=store,
        )
    )

    return create_deep_agent(
        model=llm,
        tools=tools,
        system_prompt=system_prompt,
        context_schema=TaiyiContext,
        checkpointer=checkpointer,
        middleware=resolved_middleware,
        backend=resolved_backend,
        subagents=resolved_subagents,
        skills=[SKILLS_MOUNT_PREFIX] if skills_enabled else None,
        permissions=build_taiyi_permissions(),
        store=store,
    )


def get_or_create_taiyi_deep_agent(
    llm: BaseChatModel,
    checkpointer: Checkpointer,
    *,
    enabled_tools: list[str] | None = None,
    disabled_tools: list[str] | None = None,
    store: BaseStore | None = None,
    research_llm: BaseChatModel | None = None,
    subagents: Sequence[Any] | None = None,
    enable_subagents: bool | None = None,
    enable_skills: bool | None = None,
    enable_memories: bool | None = None,
):
    """Return a cached compiled DeepAgent keyed by all behavior-affecting inputs."""
    subagent_enabled, skills_enabled, memories_enabled = _resolve_feature_flags(
        enable_subagents=enable_subagents,
        enable_skills=enable_skills,
        enable_memories=enable_memories,
    )
    cache_key = (
        _llm_cache_key(llm),
        id(checkpointer),
        tuple(enabled_tools) if enabled_tools is not None else None,
        tuple(disabled_tools) if disabled_tools is not None else None,
        id(store),
        _llm_cache_key(research_llm) if research_llm is not None else None,
        subagent_enabled,
        skills_enabled,
        memories_enabled,
        tuple(id(spec) for spec in subagents) if subagents is not None else None,
    )
    cached = _agent_cache.get(cache_key)
    if cached is None:
        cached = create_taiyi_deep_agent(
            llm=llm,
            checkpointer=checkpointer,
            enabled_tools=enabled_tools,
            disabled_tools=disabled_tools,
            store=store,
            research_llm=research_llm,
            subagents=subagents,
            enable_subagents=subagent_enabled,
            enable_skills=skills_enabled,
            enable_memories=memories_enabled,
        )
        _agent_cache[cache_key] = cached
    return cached


def clear_agent_cache() -> None:
    """Clear compiled agent cache (used during shutdown and tests)."""
    _agent_cache.clear()
