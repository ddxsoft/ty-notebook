"""
Tools registry for Taiyi deep agent.

This module provides a registry pattern for managing tools in the Taiyi agent.
It makes it easy for OSS contributors to add new tools by:
1. Creating a tool factory function in a new file in this directory
2. Registering the tool in the BUILTIN_TOOLS list below

Example of adding a new tool:
------------------------------
1. Create your tool file (e.g., `tools/my_tool.py`):

    from langchain.tools import ToolRuntime, tool
    from app.agents.new_chat.context import TaiyiContext

    def create_my_tool():
        @tool
        async def my_tool(param: str, runtime: ToolRuntime[TaiyiContext]) -> dict:
            '''My tool description.'''
            # Read per-run dependencies from runtime.context as needed
            return {"result": "success"}
        return my_tool

2. Import and register in this file:

    from .my_tool import create_my_tool

    # Add to BUILTIN_TOOLS list:
    ToolDefinition(
        name="my_tool",
        description="Description of what your tool does",
        factory=lambda deps: create_my_tool(),
        requires=[],
    ),
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool

from .display_image import create_display_image_tool
from .knowledge_base import create_search_knowledge_base_tool
from .link_preview import create_link_preview_tool
from .podcast import create_generate_podcast_tool
from .reader import (
    create_read_reader_blocks_tool,
    create_search_reader_library_tool,
)
from .scrape_webpage import create_scrape_webpage_tool
from .writing import (
    create_get_book_overview_tool,
    create_list_chapter_sources_tool,
    create_propose_book_update_tool,
    create_read_book_chapter_tool,
    create_search_book_entities_tool,
)
from .zenkb import (
    create_expand_zenkb_chunk_tool,
    create_read_zenkb_document_tool,
    create_search_zenkb_tool,
)

# =============================================================================
# Tool Definition
# =============================================================================


@dataclass
class ToolDefinition:
    """
    Definition of a tool that can be added to the agent.

    Attributes:
        name: Unique identifier for the tool
        description: Human-readable description of what the tool does
        factory: Callable that creates the tool. Receives a dict of dependencies.
        requires: Optional static dependency names this tool needs at build time.
        enabled_by_default: Whether the tool is enabled when no explicit config is provided
    """

    name: str
    description: str
    factory: Callable[[dict[str, Any]], BaseTool]
    requires: list[str] = field(default_factory=list)
    enabled_by_default: bool = True


# =============================================================================
# Built-in Tools Registry
# =============================================================================

# Registry of all built-in tools
# Contributors: Add your new tools here!
BUILTIN_TOOLS: list[ToolDefinition] = [
    # Core tool - searches the user's knowledge base
    ToolDefinition(
        name="search_knowledge_base",
        description="Search the user's personal knowledge base for relevant information",
        factory=lambda deps: create_search_knowledge_base_tool(),
        requires=[],
    ),
    # Podcast generation tool
    ToolDefinition(
        name="generate_podcast",
        description="Generate an audio podcast from provided content",
        factory=lambda deps: create_generate_podcast_tool(),
        requires=[],
    ),
    # Link preview tool - fetches Open Graph metadata for URLs
    ToolDefinition(
        name="link_preview",
        description="Fetch metadata for a URL to display a rich preview card",
        factory=lambda deps: create_link_preview_tool(),
        requires=[],
    ),
    # Display image tool - shows images in the chat
    ToolDefinition(
        name="display_image",
        description="Display an image in the chat with metadata",
        factory=lambda deps: create_display_image_tool(),
        requires=[],
    ),
    # Web scraping tool - extracts content from webpages
    ToolDefinition(
        name="scrape_webpage",
        description="Scrape and extract the main content from a webpage",
        factory=lambda deps: create_scrape_webpage_tool(),
        requires=[],
    ),
    # ZenKB read-only tools - dynamically hidden when ZenKB is disabled for a space
    ToolDefinition(
        name="search_zenkb",
        description="Search authorized ZenKB collections for high-precision document evidence",
        factory=lambda deps: create_search_zenkb_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="expand_zenkb_chunk",
        description="Expand a ZenKB citation handle with neighboring source chunks",
        factory=lambda deps: create_expand_zenkb_chunk_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="read_zenkb_document",
        description="Read a ZenKB document page by page using a citation handle",
        factory=lambda deps: create_read_zenkb_document_tool(),
        requires=[],
    ),
    # Reader library read-only tools - hidden when READER_ENABLED is false
    ToolDefinition(
        name="search_reader_library",
        description="Search ready books, translations, and highlight annotations in the current space's reader library",
        factory=lambda deps: create_search_reader_library_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="read_reader_blocks",
        description="Expand neighboring paragraphs around a reader citation handle or read a chapter slice",
        factory=lambda deps: create_read_reader_blocks_tool(),
        requires=[],
    ),
    # Book writing tools - hidden by TaiyiDynamicPromptMiddleware outside writing mode
    ToolDefinition(
        name="get_book_overview",
        description="Read the bound book's metadata, style guide and outline skeleton",
        factory=lambda deps: create_get_book_overview_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="read_book_chapter",
        description="Read a chapter's outline, beats, summary and body by character range",
        factory=lambda deps: create_read_book_chapter_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="search_book_entities",
        description="Search the book truth library and the merged book/space glossary",
        factory=lambda deps: create_search_book_entities_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="list_chapter_sources",
        description="List the evidence sources bound to a chapter or the whole book",
        factory=lambda deps: create_list_chapter_sources_tool(),
        requires=[],
    ),
    ToolDefinition(
        name="propose_book_update",
        description="Queue a pending proposal for author review instead of editing directly",
        factory=lambda deps: create_propose_book_update_tool(),
        requires=[],
    ),
    # Note: write_todos is now provided by TodoListMiddleware from deepagents
    # =========================================================================
    # ADD YOUR CUSTOM TOOLS BELOW
    # =========================================================================
    # Example:
    # ToolDefinition(
    #     name="my_custom_tool",
    #     description="What my tool does",
    #     factory=lambda deps: create_my_custom_tool(...),
    #     requires=["search_space_id"],
    # ),
]


# =============================================================================
# Registry Functions
# =============================================================================


def get_tool_by_name(name: str) -> ToolDefinition | None:
    """Get a tool definition by its name."""
    for tool_def in BUILTIN_TOOLS:
        if tool_def.name == name:
            return tool_def
    return None


def get_all_tool_names() -> list[str]:
    """Get names of all registered tools."""
    return [tool_def.name for tool_def in BUILTIN_TOOLS]


def get_default_enabled_tools() -> list[str]:
    """Get names of tools that are enabled by default."""
    return [tool_def.name for tool_def in BUILTIN_TOOLS if tool_def.enabled_by_default]


def build_tools(
    dependencies: dict[str, Any] | None = None,
    enabled_tools: list[str] | None = None,
    disabled_tools: list[str] | None = None,
    additional_tools: list[BaseTool] | None = None,
) -> list[BaseTool]:
    """
    Build the list of tools for the agent.

    Args:
        dependencies: Optional static dependencies for tools whose factories
            require build-time values. Per-request dependencies are supplied via
            ToolRuntime instead.
        enabled_tools: Explicit list of tool names to enable. If None, uses defaults.
        disabled_tools: List of tool names to disable (applied after enabled_tools).
        additional_tools: Extra tools to add (e.g., custom tools not in registry).

    Returns:
        List of configured tool instances ready for the agent.

    Example:
        # Use all default tools
        tools = build_tools()

        # Use only specific tools
        tools = build_tools(enabled_tools=["search_knowledge_base", "link_preview"])

        # Use defaults but disable podcast
        tools = build_tools(disabled_tools=["generate_podcast"])

        # Add custom tools
        tools = build_tools(additional_tools=[my_custom_tool])
    """
    deps = dependencies or {}

    # Determine which tools to enable
    if enabled_tools is not None:
        tool_names_to_use = set(enabled_tools)
    else:
        tool_names_to_use = set(get_default_enabled_tools())

    # Apply disabled list
    if disabled_tools:
        tool_names_to_use -= set(disabled_tools)

    # Build the tools
    tools: list[BaseTool] = []
    for tool_def in BUILTIN_TOOLS:
        if tool_def.name not in tool_names_to_use:
            continue

        # Check that all required dependencies are provided
        missing_deps = [dep for dep in tool_def.requires if dep not in deps]
        if missing_deps:
            raise ValueError(
                f"Tool '{tool_def.name}' requires dependencies: {missing_deps}"
            )

        # Create the tool
        tool = tool_def.factory(deps)
        tools.append(tool)

    # Add any additional custom tools
    if additional_tools:
        tools.extend(additional_tools)

    return tools
