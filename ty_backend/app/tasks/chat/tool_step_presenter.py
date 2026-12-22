"""Tool step presentation and SSE output formatting for chat streaming.

Separates per-tool UI progress rendering and output sanitization from the
main LangGraph streaming loop in ``stream_new_chat.py``. Each in-flight tool
call keeps its own ``ToolStepState`` keyed by ``run_id`` so parallel tool
calls never clobber each other's titles or items.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.agents.new_chat.tools.zenkb import ZENKB_TOOL_NAMES
from app.services.new_streaming_service import VercelStreamingService


@dataclass
class ToolStepState:
    """Isolated UI step state for a single in-flight tool invocation."""

    step_id: str
    tool_name: str
    title: str
    items: list[str] = field(default_factory=list)
    completed: bool = False
    suppressed: bool = False


def extract_todos_from_deepagents(command_output: Any) -> dict[str, Any]:
    """Extract todos from deepagents' TodoListMiddleware Command output."""
    todos_data: Any = []
    if isinstance(command_output, dict):
        if "todos" in command_output:
            todos_data = command_output.get("todos", [])
        elif "update" in command_output and isinstance(command_output["update"], dict):
            todos_data = command_output["update"].get("todos", [])
    elif hasattr(command_output, "update"):
        update = command_output.update
        if isinstance(update, dict):
            todos_data = update.get("todos", [])

    return {"todos": todos_data}


def normalize_tool_output(tool_name: str, raw_output: Any) -> dict[str, Any]:
    """Convert raw LangGraph ToolMessage / Command outputs to a JSON-safe dict."""
    if tool_name == "write_todos" and hasattr(raw_output, "update"):
        return extract_todos_from_deepagents(raw_output)
    if hasattr(raw_output, "content"):
        content = raw_output.content
        if isinstance(content, str):
            try:
                parsed = json.loads(content)
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            except (json.JSONDecodeError, TypeError):
                return {"result": content}
        if isinstance(content, dict):
            return content
        return {"result": str(content)}
    if isinstance(raw_output, dict):
        return raw_output
    return {"result": str(raw_output) if raw_output else "completed"}


def _truncate(text: str, limit: int) -> str:
    return f"{text[:limit]}..." if len(text) > limit else text


def _str_arg(tool_input: Any, key: str, default: str = "") -> str:
    if isinstance(tool_input, dict):
        value = tool_input.get(key, default)
        return str(value) if value is not None else default
    return str(tool_input) if default == "" else default


def build_tool_start_step(
    tool_name: str,
    tool_input: Any,
    *,
    write_todos_call_count: int = 0,
) -> tuple[str, list[str], bool]:
    """Return ``(title, items, suppressed)`` for a tool start thinking step.

    Subagent delegations via ``task`` emit dedicated ``data-subagent-status``
    frames, so their generic thinking step is marked ``suppressed=True`` to
    prevent duplicate cards in the UI.
    """
    if tool_name == "task":
        return ("Delegating task", [], True)

    if tool_name == "search_knowledge_base":
        query = _str_arg(tool_input, "query")
        return ("Searching knowledge base", [f"Query: {_truncate(query, 100)}"], False)

    if tool_name == "link_preview":
        url = _str_arg(tool_input, "url")
        return ("Fetching link preview", [f"URL: {_truncate(url, 80)}"], False)

    if tool_name == "display_image":
        src = _str_arg(tool_input, "src")
        title = _str_arg(tool_input, "title", "")
        display = title or src
        return ("Analyzing the image", [f"Analyzing: {_truncate(display, 50)}"], False)

    if tool_name == "scrape_webpage":
        url = _str_arg(tool_input, "url")
        return ("Scraping webpage", [f"URL: {_truncate(url, 80)}"], False)

    if tool_name == "search_zenkb":
        query = _str_arg(tool_input, "query")
        return ("Searching ZenKB", [f"Query: {_truncate(query, 100)}"], False)

    if tool_name == "expand_zenkb_chunk":
        citation_key = _str_arg(tool_input, "citation_key")
        return ("Expanding ZenKB context", [f"Citation: {citation_key[:100]}"], False)

    if tool_name == "read_zenkb_document":
        citation_key = _str_arg(tool_input, "citation_key")
        return ("Reading ZenKB document", [f"Citation: {citation_key[:100]}"], False)

    if tool_name == "write_todos":
        todos = tool_input.get("todos", []) if isinstance(tool_input, dict) else []
        todo_count = len(todos) if isinstance(todos, list) else 0
        if write_todos_call_count <= 1:
            return ("Creating plan", [f"Defining {todo_count} tasks..."], False)

        in_progress_count = (
            sum(
                1
                for t in todos
                if isinstance(t, dict) and t.get("status") == "in_progress"
            )
            if isinstance(todos, list)
            else 0
        )
        completed_count = (
            sum(
                1
                for t in todos
                if isinstance(t, dict) and t.get("status") == "completed"
            )
            if isinstance(todos, list)
            else 0
        )
        items = (
            [
                f"Progress: {completed_count}/{todo_count} completed",
                f"In progress: {in_progress_count} tasks",
            ]
            if completed_count > 0
            else [f"Working on {todo_count} tasks"]
        )
        return ("Updating progress", items, False)

    if tool_name == "generate_podcast":
        podcast_title = _str_arg(tool_input, "podcast_title", "Taiyi Podcast")
        content_len = len(
            tool_input.get("source_content", "") if isinstance(tool_input, dict) else ""
        )
        return (
            "Generating podcast",
            [
                f"Title: {podcast_title}",
                f"Content: {content_len:,} characters",
                "Preparing audio generation...",
            ],
            False,
        )

    return (f"Using {tool_name.replace('_', ' ')}", [], False)


def build_tool_end_step(
    tool_name: str,
    state: ToolStepState | None,
    tool_output: Any,
) -> tuple[str, list[str]]:
    """Return ``(title, completed_items)`` for a completed tool thinking step."""
    base_items = list(state.items) if state is not None else []
    base_title = (
        state.title if state is not None else f"Using {tool_name.replace('_', ' ')}"
    )

    if tool_name == "search_knowledge_base":
        result_info = "Search completed"
        if isinstance(tool_output, dict):
            result_len = tool_output.get("result_length", 0)
            if result_len > 0:
                result_info = f"Found relevant information ({result_len} chars)"
        return ("Searching knowledge base", [*base_items, result_info])

    if tool_name == "link_preview":
        if isinstance(tool_output, dict):
            title = str(tool_output.get("title", "Link"))
            domain = str(tool_output.get("domain", ""))
            if "error" in tool_output:
                items = [
                    *base_items,
                    f"Error: {tool_output.get('error', 'Failed to fetch')}",
                ]
            else:
                items = [
                    *base_items,
                    f"Title: {_truncate(title, 60)}",
                    f"Domain: {domain}" if domain else "Preview loaded",
                ]
        else:
            items = [*base_items, "Preview loaded"]
        return ("Fetching link preview", items)

    if tool_name == "display_image":
        if isinstance(tool_output, dict):
            display_name = str(
                tool_output.get("title") or tool_output.get("alt") or "Image"
            )
            items = [*base_items, f"Analyzed: {_truncate(display_name, 50)}"]
        else:
            items = [*base_items, "Image analyzed"]
        return ("Analyzing the image", items)

    if tool_name == "scrape_webpage":
        if isinstance(tool_output, dict):
            title = str(tool_output.get("title", "Webpage"))
            word_count = tool_output.get("word_count", 0)
            if "error" in tool_output:
                error_text = str(tool_output.get("error", "Failed to scrape"))
                items = [*base_items, f"Error: {error_text[:50]}"]
            else:
                items = [
                    *base_items,
                    f"Title: {_truncate(title, 50)}",
                    f"Extracted: {word_count:,} words",
                ]
        else:
            items = [*base_items, "Content extracted"]
        return ("Scraping webpage", items)

    if tool_name == "search_zenkb":
        return ("Searching ZenKB", [*base_items, "ZenKB search completed"])

    if tool_name == "expand_zenkb_chunk":
        return ("Expanding ZenKB context", [*base_items, "Context expanded"])

    if tool_name == "read_zenkb_document":
        return ("Reading ZenKB document", [*base_items, "Document page loaded"])

    if tool_name == "generate_podcast":
        podcast_status = (
            tool_output.get("status", "unknown")
            if isinstance(tool_output, dict)
            else "unknown"
        )
        podcast_title = (
            tool_output.get("title", "Podcast")
            if isinstance(tool_output, dict)
            else "Podcast"
        )
        if podcast_status == "processing":
            items = [
                f"Title: {podcast_title}",
                "Audio generation started",
                "Processing in background...",
            ]
        elif podcast_status == "already_generating":
            items = [
                f"Title: {podcast_title}",
                "Podcast already in progress",
                "Please wait for it to complete",
            ]
        elif podcast_status == "error":
            error_msg = str(
                tool_output.get("error", "Unknown error")
                if isinstance(tool_output, dict)
                else "Unknown error"
            )
            items = [f"Title: {podcast_title}", f"Error: {error_msg[:50]}"]
        else:
            items = base_items
        return ("Generating podcast", items)

    if tool_name == "write_todos":
        if isinstance(tool_output, dict):
            todos = tool_output.get("todos", [])
            todo_count = len(todos) if isinstance(todos, list) else 0
            completed_count = (
                sum(
                    1
                    for t in todos
                    if isinstance(t, dict) and t.get("status") == "completed"
                )
                if isinstance(todos, list)
                else 0
            )
            in_progress_count = (
                sum(
                    1
                    for t in todos
                    if isinstance(t, dict) and t.get("status") == "in_progress"
                )
                if isinstance(todos, list)
                else 0
            )
            if base_title == "Creating plan":
                items = [f"Created {todo_count} tasks"]
            else:
                items = [f"Progress: {completed_count}/{todo_count} completed"]
                if in_progress_count > 0:
                    in_progress_task = next(
                        (
                            t.get("content", "")[:40]
                            for t in todos
                            if isinstance(t, dict) and t.get("status") == "in_progress"
                        ),
                        None,
                    )
                    if in_progress_task:
                        items.append(f"Current: {in_progress_task}...")
        else:
            items = ["Plan updated"]
        return (base_title, items)

    if tool_name == "ls":
        if isinstance(tool_output, dict):
            result = str(tool_output.get("result", ""))
        elif isinstance(tool_output, str):
            result = tool_output
        else:
            result = str(tool_output) if tool_output else ""

        file_names: list[str] = []
        for line in result.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            name = line.rstrip("/").split("/")[-1]
            if name:
                file_names.append(name if len(name) <= 40 else f"{name[:37]}...")

        if file_names:
            if len(file_names) <= 5:
                items = [f"[{name}]" for name in file_names]
            else:
                items = [f"[{name}]" for name in file_names[:4]]
                items.append(f"(+{len(file_names) - 4} more)")
        else:
            items = ["No files found"]
        return ("Exploring files", items)

    return (base_title, base_items)


def build_tool_output_sse_frames(
    streaming_service: VercelStreamingService,
    tool_name: str,
    tool_call_id: str,
    tool_output: Any,
) -> list[str]:
    """Build ``tool-output-available`` and ``terminal-info`` SSE frames for a tool."""
    frames: list[str] = []

    if tool_name == "generate_podcast":
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                tool_output
                if isinstance(tool_output, dict)
                else {"result": tool_output},
            )
        )
        if isinstance(tool_output, dict) and tool_output.get("status") == "success":
            frames.append(
                streaming_service.format_terminal_info(
                    f"Podcast generated successfully: {tool_output.get('title', 'Podcast')}",
                    "success",
                )
            )
        else:
            error_msg = (
                tool_output.get("error", "Unknown error")
                if isinstance(tool_output, dict)
                else "Unknown error"
            )
            frames.append(
                streaming_service.format_terminal_info(
                    f"Podcast generation failed: {error_msg}",
                    "error",
                )
            )
        return frames

    if tool_name == "link_preview":
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                tool_output
                if isinstance(tool_output, dict)
                else {"result": tool_output},
            )
        )
        if isinstance(tool_output, dict) and "error" not in tool_output:
            title = str(tool_output.get("title", "Link"))
            frames.append(
                streaming_service.format_terminal_info(
                    f"Link preview loaded: {_truncate(title, 50)}",
                    "success",
                )
            )
        else:
            error_msg = (
                tool_output.get("error", "Failed to fetch")
                if isinstance(tool_output, dict)
                else "Failed to fetch"
            )
            frames.append(
                streaming_service.format_terminal_info(
                    f"Link preview failed: {error_msg}",
                    "error",
                )
            )
        return frames

    if tool_name == "display_image":
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                tool_output
                if isinstance(tool_output, dict)
                else {"result": tool_output},
            )
        )
        if isinstance(tool_output, dict):
            title = str(tool_output.get("title") or tool_output.get("alt") or "Image")
            frames.append(
                streaming_service.format_terminal_info(
                    f"Image analyzed: {_truncate(title, 40)}",
                    "success",
                )
            )
        return frames

    if tool_name == "scrape_webpage":
        if isinstance(tool_output, dict):
            display_output = {k: v for k, v in tool_output.items() if k != "content"}
            if "content" in tool_output:
                content = str(tool_output.get("content", ""))
                display_output["content_preview"] = _truncate(content, 500)
            frames.append(
                streaming_service.format_tool_output_available(
                    tool_call_id, display_output
                )
            )
        else:
            frames.append(
                streaming_service.format_tool_output_available(
                    tool_call_id, {"result": tool_output}
                )
            )
        if isinstance(tool_output, dict) and "error" not in tool_output:
            title = str(tool_output.get("title", "Webpage"))
            word_count = tool_output.get("word_count", 0)
            frames.append(
                streaming_service.format_terminal_info(
                    f"Scraped: {_truncate(title, 40)} ({word_count:,} words)",
                    "success",
                )
            )
        else:
            error_msg = (
                tool_output.get("error", "Failed to scrape")
                if isinstance(tool_output, dict)
                else "Failed to scrape"
            )
            frames.append(
                streaming_service.format_terminal_info(
                    f"Scrape failed: {error_msg}",
                    "error",
                )
            )
        return frames

    if tool_name == "search_knowledge_base":
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                {"status": "completed", "result_length": len(str(tool_output))},
            )
        )
        frames.append(
            streaming_service.format_terminal_info(
                "Knowledge base search completed", "success"
            )
        )
        return frames

    if tool_name == "write_todos":
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                tool_output
                if isinstance(tool_output, dict)
                else {"result": tool_output},
            )
        )
        if isinstance(tool_output, dict):
            todos = tool_output.get("todos", [])
            todo_count = len(todos) if isinstance(todos, list) else 0
            frames.append(
                streaming_service.format_terminal_info(
                    f"Plan created ({todo_count} tasks)", "success"
                )
            )
        else:
            frames.append(
                streaming_service.format_terminal_info("Plan created", "success")
            )
        return frames

    if tool_name in ZENKB_TOOL_NAMES:
        # ZenKB XML is model-facing evidence; emit metadata only so raw snippets,
        # locators, and signed references never leak to the SSE UI.
        frames.append(
            streaming_service.format_tool_output_available(
                tool_call_id,
                {"status": "completed", "result_length": len(str(tool_output))},
            )
        )
        frames.append(
            streaming_service.format_terminal_info(
                "ZenKB evidence retrieved", "success"
            )
        )
        return frames

    frames.append(
        streaming_service.format_tool_output_available(
            tool_call_id,
            {"status": "completed", "result_length": len(str(tool_output))},
        )
    )
    frames.append(
        streaming_service.format_terminal_info(f"Tool {tool_name} completed", "success")
    )
    return frames
