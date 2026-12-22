"""
Tools module for Taiyi deep agent.

This module contains all the tools available to the Taiyi agent.
To add a new tool, see the documentation in registry.py.

Available tools:
- search_knowledge_base: Search the user's personal knowledge base
- generate_podcast: Generate audio podcasts from content
- link_preview: Fetch rich previews for URLs
- display_image: Display images in chat
- scrape_webpage: Extract content from webpages
- search_zenkb / expand_zenkb_chunk / read_zenkb_document: Read-only ZenKB evidence tools
"""

# Registry exports
# Tool factory exports (for direct use)
from .display_image import create_display_image_tool
from .knowledge_base import (
    create_search_knowledge_base_tool,
    format_documents_for_context,
    search_knowledge_base_async,
)
from .link_preview import create_link_preview_tool
from .podcast import create_generate_podcast_tool
from .registry import (
    BUILTIN_TOOLS,
    ToolDefinition,
    build_tools,
    get_all_tool_names,
    get_default_enabled_tools,
    get_tool_by_name,
)
from .scrape_webpage import create_scrape_webpage_tool
from .zenkb import (
    ZENKB_TOOL_NAMES,
    create_expand_zenkb_chunk_tool,
    create_read_zenkb_document_tool,
    create_search_zenkb_tool,
)

__all__ = [
    # Registry
    "BUILTIN_TOOLS",
    "ZENKB_TOOL_NAMES",
    "ToolDefinition",
    "build_tools",
    # Tool factories
    "create_display_image_tool",
    "create_expand_zenkb_chunk_tool",
    "create_generate_podcast_tool",
    "create_link_preview_tool",
    "create_read_zenkb_document_tool",
    "create_scrape_webpage_tool",
    "create_search_knowledge_base_tool",
    "create_search_zenkb_tool",
    # Knowledge base utilities
    "format_documents_for_context",
    "get_all_tool_names",
    "get_default_enabled_tools",
    "get_tool_by_name",
    "search_knowledge_base_async",
]
