"""
Taiyi New Chat Agent Module.

This module provides the Taiyi deep agent with configurable tools
for knowledge base search, podcast generation, and more.

Directory Structure:
- tools/: All agent tools (knowledge_base, podcast, link_preview, etc.)
- chat_deepagent.py: Main agent factory
- system_prompt.py: System prompts and instructions
- context.py: Context schema for the agent
- checkpointer.py: LangGraph checkpointer setup
- utils.py: Shared utilities
"""

# Agent factory
from .backends import (
    MEMORIES_MOUNT_PREFIX,
    SKILLS_DIR,
    SKILLS_MOUNT_PREFIX,
    ReadOnlySkillsBackend,
    build_taiyi_backend,
    build_taiyi_permissions,
)
from .chat_deepagent import (
    clear_agent_cache,
    create_taiyi_deep_agent,
    get_or_create_taiyi_deep_agent,
)

# Context
from .context import (
    CitationEntry,
    CitationRegistry,
    TaiyiContext,
    TaiyiContextSchema,
)

# M4 subagents
from .subagents import (
    SubagentProgressMiddleware,
    SubagentToolProgressMiddleware,
    build_taiyi_subagents,
    build_zenkb_researcher_subagent,
)

# System prompt
from .system_prompt import (
    TAIYI_CITATION_INSTRUCTIONS,
    TAIYI_SYSTEM_PROMPT,
    build_taiyi_system_prompt,
)

# Tools - registry exports
# Tools - factory exports (for direct use)
# Tools - knowledge base utilities
from .tools import (
    BUILTIN_TOOLS,
    ToolDefinition,
    build_tools,
    create_display_image_tool,
    create_generate_podcast_tool,
    create_link_preview_tool,
    create_scrape_webpage_tool,
    create_search_knowledge_base_tool,
    format_documents_for_context,
    get_all_tool_names,
    get_default_enabled_tools,
    get_tool_by_name,
    search_knowledge_base_async,
)

__all__ = [
    # Tools registry
    "BUILTIN_TOOLS",
    "MEMORIES_MOUNT_PREFIX",
    "SKILLS_DIR",
    "SKILLS_MOUNT_PREFIX",
    # System prompt
    "TAIYI_CITATION_INSTRUCTIONS",
    "TAIYI_SYSTEM_PROMPT",
    # Context
    "CitationEntry",
    "CitationRegistry",
    "ReadOnlySkillsBackend",
    "SubagentProgressMiddleware",
    "SubagentToolProgressMiddleware",
    "TaiyiContext",
    "TaiyiContextSchema",
    "ToolDefinition",
    "build_taiyi_backend",
    "build_taiyi_permissions",
    "build_taiyi_subagents",
    "build_taiyi_system_prompt",
    "build_tools",
    "build_zenkb_researcher_subagent",
    "clear_agent_cache",
    # Tool factories
    "create_display_image_tool",
    "create_generate_podcast_tool",
    "create_link_preview_tool",
    "create_scrape_webpage_tool",
    "create_search_knowledge_base_tool",
    # Agent factory
    "create_taiyi_deep_agent",
    # Knowledge base utilities
    "format_documents_for_context",
    "get_all_tool_names",
    "get_default_enabled_tools",
    "get_or_create_taiyi_deep_agent",
    "get_tool_by_name",
    "search_knowledge_base_async",
]
