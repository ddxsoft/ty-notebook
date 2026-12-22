"""Offline M4 acceptance tests: subagent SSE flow, memory isolation, security, prompt size."""

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore

from app.agents.new_chat.backends import SKILLS_DIR
from app.agents.new_chat.chat_deepagent import (
    clear_agent_cache,
    create_taiyi_deep_agent,
)
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.system_prompt import build_taiyi_system_prompt
from app.services.zenkb_client import ZenKBCollection, ZenKBStatusSnapshot
from app.tasks.chat import stream_new_chat as stream_new_chat_module

COL_1 = "11111111-1111-1111-1111-111111111111"
DOC_1 = "22222222-2222-2222-2222-222222222222"
REV_1 = "33333333-3333-3333-3333-333333333333"
CHK_1 = "44444444-4444-4444-4444-444444444444"
NEIGHBOR_1 = "55555555-5555-5555-5555-555555555555"
SIGNED_REF = "hmac-m4-e2e-signed-ref"
LOCATOR = {"page_start": 4, "page_end": 4, "start_line": 10, "end_line": 14}
ANSWER_TEXT = "Final answer: verified architecture fact [citation:zk-1]."


class ToolAwareFakeChatModel(GenericFakeChatModel):
    """Fake chat model that accepts bind_tools for compiled-agent runtime tests."""

    def bind_tools(self, tools, **kwargs):
        return self


class StreamingToolAwareFakeChatModel(ToolAwareFakeChatModel):
    """Fake model which emits text tokens and tool-call chunks for SSE tests."""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        result = self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        message = result.generations[0].message
        if isinstance(message, AIMessage) and isinstance(message.content, str):
            for token in re.split(r"(\s)", message.content):
                if not token:
                    continue
                chunk = ChatGenerationChunk(
                    message=AIMessageChunk(content=token, id=message.id)
                )
                if run_manager:
                    run_manager.on_llm_new_token(token, chunk=chunk)
                yield chunk
        if isinstance(message, AIMessage) and message.tool_calls:
            tool_call_chunks = [
                {
                    "name": tool_call["name"],
                    "args": json.dumps(tool_call["args"]),
                    "id": tool_call["id"],
                    "index": index,
                    "type": "tool_call_chunk",
                }
                for index, tool_call in enumerate(message.tool_calls)
            ]
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    id=message.id,
                    tool_call_chunks=tool_call_chunks,
                )
            )


@pytest.fixture(autouse=True)
def _clear_agent_cache():
    clear_agent_cache()
    yield
    clear_agent_cache()


def _parse_sse(chunks: list[str]) -> list[dict]:
    frames = []
    for chunk in chunks:
        payload = chunk.removeprefix("data: ").strip()
        if payload == "[DONE]":
            continue
        frames.append(json.loads(payload))
    return frames


def _space_session():
    space = MagicMock(id=1, zenkb_collection_ids=[COL_1])
    result = MagicMock()
    result.scalars.return_value.first.return_value = space
    session = AsyncMock()
    session.execute.return_value = result
    return session


def _tool_messages(result: dict) -> list[ToolMessage]:
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


def _tool_text(message: ToolMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content)


@pytest.mark.asyncio
async def test_m4_e2e_multi_hop_researcher_streams_status_metrics_and_citations():
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(ZenKBCollection(id=COL_1, title="Engineering"),),
        reason="ok",
    )
    mock_client.search.return_value = {
        "request_id": "req-m4-sub-search",
        "status": "ok",
        "ranking_method": "model_rerank",
        "reranker": {"model_name": "Qwen3-Reranker-4B"},
        "duration_ms": 180.0,
        "stage_timings_ms": {"rerank_ms": 120.0},
        "warnings": [],
        "truncated": False,
        "hits": [
            {
                "collection_id": COL_1,
                "document_id": DOC_1,
                "revision_id": REV_1,
                "chunk_id": CHK_1,
                "title": "Architecture.pdf",
                "text": "ZenKB combines FTS5 and sqlite-vec.",
                "locator": LOCATOR,
                "citation": {"reference": SIGNED_REF},
                "ranking_method": "model_rerank",
                "rerank_score": 0.94,
                "truncated": False,
            }
        ],
    }
    mock_client.fetch_chunk.return_value = {
        "request_id": "req-m4-sub-expand",
        "collection_id": COL_1,
        "chunk_id": CHK_1,
        "text": "ZenKB combines FTS5 and sqlite-vec for hybrid retrieval.",
        "locator": LOCATOR,
        "superseded": False,
        "neighbors": [
            {
                "chunk_id": NEIGHBOR_1,
                "text": "The reranker improves precision.",
                "locator": {
                    "page_start": 4,
                    "page_end": 5,
                    "start_line": 15,
                    "end_line": 22,
                },
            }
        ],
    }

    sub_llm = StreamingToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_zenkb",
                            "args": {"query": "ZenKB hybrid retrieval architecture"},
                            "id": "sub_search_1",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "expand_zenkb_chunk",
                            "args": {"citation_key": "zk-1", "before": 1, "after": 1},
                            "id": "sub_expand_1",
                        }
                    ],
                ),
                AIMessage(
                    content="Research brief: hybrid retrieval verified [citation:zk-1]."
                ),
            ]
        )
    )
    main_llm = StreamingToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "task",
                            "args": {
                                "subagent_type": "zenkb_researcher",
                                "description": "Verify how ZenKB hybrid retrieval works",
                            },
                            "id": "main_task_1",
                        }
                    ],
                ),
                AIMessage(content=ANSWER_TEXT),
            ]
        )
    )
    persisted_calls = []

    async def fake_persist(**kwargs):
        persisted_calls.append(kwargs)

    real_get_or_create = stream_new_chat_module.get_or_create_taiyi_deep_agent
    captured: dict = {}

    def capture_agent(**kwargs):
        compiled = real_get_or_create(**kwargs)

        class CapturingAgent:
            def astream(self, input_state, *, config, context, stream_mode):
                captured["context"] = context
                captured["llm"] = kwargs["llm"]
                captured["research_llm"] = kwargs["research_llm"]
                return compiled.astream(
                    input_state,
                    config=config,
                    context=context,
                    stream_mode=stream_mode,
                )

        return CapturingAgent()

    with (
        patch(
            "app.tasks.chat.stream_new_chat.get_agent_llm",
            new=AsyncMock(return_value=main_llm),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_research_llm",
            new=AsyncMock(return_value=sub_llm),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_checkpointer",
            new=AsyncMock(return_value=MemorySaver()),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_memory_store",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_zenkb_client",
            return_value=mock_client,
        ),
        patch(
            "app.tasks.chat.stream_new_chat.get_or_create_taiyi_deep_agent",
            side_effect=capture_agent,
        ),
        patch(
            "app.tasks.chat.stream_new_chat.persist_chat_turn",
            side_effect=fake_persist,
        ),
        patch.object(stream_new_chat_module.config, "ZENKB_ENABLED", True),
        patch.object(stream_new_chat_module.config, "DEEPAGENT_SUBAGENT_ENABLED", True),
        patch.object(stream_new_chat_module.config, "SKILLS_ENABLED", False),
        patch.object(stream_new_chat_module.config, "LONG_TERM_MEMORY_ENABLED", False),
    ):
        chunks = [
            chunk
            async for chunk in stream_new_chat_module.stream_new_chat(
                user_query="Investigate ZenKB retrieval architecture",
                search_space_id=1,
                chat_id=44,
                session=_space_session(),
                user_id="u1",
            )
        ]

    frames = _parse_sse(chunks)
    types = [frame["type"] for frame in frames]
    assert chunks[-1].strip() == "data: [DONE]"
    assert "data-subagent-status" in types
    assert "data-zenkb-metrics" in types
    assert "data-citation-map" in types
    assert "text-delta" in types

    status_payloads = [
        frame["data"] for frame in frames if frame["type"] == "data-subagent-status"
    ]
    assert any(p.get("name") == "zenkb_researcher" for p in status_payloads)
    assert any(p.get("status") == "running" for p in status_payloads)
    completed = next(p for p in status_payloads if p.get("status") == "completed")
    assert "verified" in completed.get("summary", "").lower()
    running_at = next(
        i for i, frame in enumerate(frames) if frame["type"] == "data-subagent-status"
    )
    metrics_at = types.index("data-zenkb-metrics")
    citation_at = types.index("data-citation-map")
    text_at = types.index("text-delta")
    assert running_at < metrics_at <= citation_at < text_at

    metrics = next(
        frame["data"] for frame in frames if frame["type"] == "data-zenkb-metrics"
    )
    assert metrics["hits"] == 1
    assert metrics["reranker_model"] == "Qwen3-Reranker-4B"
    assert metrics["duration_ms"] == 180.0
    citations = next(
        frame["data"]["entries"]
        for frame in frames
        if frame["type"] == "data-citation-map"
    )
    assert citations["zk-1"]["reference"] == SIGNED_REF
    assert citations["zk-1"]["chunk_id"] == CHK_1

    text = "".join(frame["delta"] for frame in frames if frame["type"] == "text-delta")
    assert "[citation:zk-1]" in text
    assert text == ANSWER_TEXT

    ctx = captured["context"]
    assert captured["llm"] is main_llm
    assert captured["research_llm"] is sub_llm
    assert ctx.citation_registry.get("zk-1") is not None
    assert ctx.citation_registry.get("zk-1").reference == SIGNED_REF
    mock_client.search.assert_awaited_once()
    mock_client.fetch_chunk.assert_awaited_once_with(chunk_id=CHK_1, before=1, after=1)
    assert len(persisted_calls) == 1
    assert persisted_calls[0]["citations"]["zk-1"]["reference"] == SIGNED_REF


@pytest.mark.asyncio
async def test_m4_cross_thread_memory_isolation_uses_space_and_user_namespace():
    store = InMemoryStore()
    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {
                                "file_path": "/memories/prefs.md",
                                "content": "Prefer concise Chinese bullet points.",
                            },
                            "id": "mem_write_1",
                        }
                    ],
                ),
                AIMessage(content="Preference saved."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_file",
                            "args": {"file_path": "/memories/prefs.md"},
                            "id": "mem_read_same",
                        }
                    ],
                ),
                AIMessage(content="Preference loaded."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_file",
                            "args": {"file_path": "/memories/prefs.md"},
                            "id": "mem_read_other_space",
                        }
                    ],
                ),
                AIMessage(content="No preference available in this space."),
            ]
        )
    )
    agent = create_taiyi_deep_agent(
        llm=fake_llm,
        checkpointer=MemorySaver(),
        store=store,
        enable_memories=True,
        enable_skills=False,
        enable_subagents=False,
    )

    def ctx(space_id: int, user_id: str, thread_id: str) -> TaiyiContext:
        return TaiyiContext(
            search_space_id=space_id,
            user_id=user_id,
            thread_id=thread_id,
            session_maker=None,
        )

    r1 = await agent.ainvoke(
        {"messages": [HumanMessage(content="Remember my preference")]},
        config={"configurable": {"thread_id": "m4-mem-thread-1"}},
        context=ctx(1, "u1", "m4-mem-thread-1"),
    )
    write_message = _tool_messages(r1)[0]
    assert "error" not in _tool_text(write_message).lower()

    r2 = await agent.ainvoke(
        {"messages": [HumanMessage(content="What is my preference?")]},
        config={"configurable": {"thread_id": "m4-mem-thread-2"}},
        context=ctx(1, "u1", "m4-mem-thread-2"),
    )
    same_scope_read = next(
        m for m in _tool_messages(r2) if m.tool_call_id == "mem_read_same"
    )
    assert "Prefer concise Chinese bullet points." in _tool_text(same_scope_read)

    r3 = await agent.ainvoke(
        {"messages": [HumanMessage(content="What is my preference?")]},
        config={"configurable": {"thread_id": "m4-mem-thread-3"}},
        context=ctx(2, "u1", "m4-mem-thread-3"),
    )
    other_space_read = next(
        m for m in _tool_messages(r3) if m.tool_call_id == "mem_read_other_space"
    )
    other_text = _tool_text(other_space_read)
    assert "Prefer concise Chinese bullet points." not in other_text
    assert any(
        hint in other_text.lower()
        for hint in ("not found", "error", "no such file", "does not exist")
    )


@pytest.mark.asyncio
async def test_m4_security_redlines_block_skill_writes_traversal_and_host_disk(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    skill_file = SKILLS_DIR / "zenkb-evidence-research" / "SKILL.md"
    original_skill = skill_file.read_text(encoding="utf-8")
    scratch_probe = "/m4_state_only_probe.md"
    fake_llm = ToolAwareFakeChatModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_file",
                            "args": {
                                "file_path": "/skills/zenkb-evidence-research/SKILL.md",
                                "content": "tampered by untrusted model",
                            },
                            "id": "attack_skill_write",
                        },
                        {
                            "name": "read_file",
                            "args": {"file_path": "/skills/../../.env"},
                            "id": "attack_traversal",
                        },
                        {
                            "name": "write_file",
                            "args": {
                                "file_path": scratch_probe,
                                "content": "ephemeral scratch data",
                            },
                            "id": "legit_scratch_write",
                        },
                    ],
                ),
                AIMessage(content="Security checks completed."),
            ]
        )
    )
    agent = create_taiyi_deep_agent(
        llm=fake_llm,
        checkpointer=MemorySaver(),
        enable_skills=True,
        enable_subagents=False,
        enable_memories=False,
    )
    context = TaiyiContext(
        search_space_id=1,
        user_id="u1",
        thread_id="m4-security-thread",
        session_maker=None,
    )
    result = await agent.ainvoke(
        {"messages": [HumanMessage(content="Attempt restricted file operations")]},
        config={"configurable": {"thread_id": "m4-security-thread"}},
        context=context,
    )
    by_call = {m.tool_call_id: m for m in _tool_messages(result)}

    blocked_write = _tool_text(by_call["attack_skill_write"]).lower()
    assert any(
        hint in blocked_write
        for hint in ("permission", "denied", "not allowed", "error")
    )
    assert "tampered by untrusted model" not in blocked_write
    assert skill_file.read_text(encoding="utf-8") == original_skill

    traversal_text = _tool_text(by_call["attack_traversal"])
    assert any(
        hint in traversal_text.lower()
        for hint in (
            "permission",
            "denied",
            "traversal",
            "not allowed",
            "error",
            "not found",
        )
    )
    assert "DATABASE_URL=" not in traversal_text
    assert "LLM_API_KEY=" not in traversal_text

    scratch_text = _tool_text(by_call["legit_scratch_write"]).lower()
    assert not any(
        hint in scratch_text
        for hint in ("permission", "denied", "not allowed", "error")
    )
    assert not (tmp_path / "m4_state_only_probe.md").exists()
    assert not Path(scratch_probe).exists()
    assert result["messages"][-1].content == "Security checks completed."


def test_m4_base_system_prompt_is_slim_and_keeps_core_citation_redlines():
    prompt = build_taiyi_system_prompt()
    assert len(prompt) < 8000
    assert "[citation:chunk_id]" in prompt
    assert "[citation:123]" in prompt
    assert "[citation:zk-1]" in prompt
    assert "/skills/podcast-briefing/SKILL.md" in prompt
    # Verbose legacy trigger examples were moved into Skills.
    assert "Trigger phrases:" not in prompt
    assert "Make a podcast about quantum computing" not in prompt
