"""Unit tests for cached DeepAgent compilation, TodoListMiddleware, and StateBackend."""

from unittest.mock import MagicMock, patch

from deepagents.backends import CompositeBackend, StateBackend
from langchain.agents.middleware import TodoListMiddleware
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore

from app.agents.new_chat.chat_deepagent import (
    clear_agent_cache,
    create_taiyi_deep_agent,
    get_or_create_taiyi_deep_agent,
)
from app.agents.new_chat.context import TaiyiContext
from app.agents.new_chat.middleware import (
    TaiyiDynamicPromptMiddleware,
    ZenKBResilienceMiddleware,
)


def test_create_taiyi_deep_agent_configures_context_backend_and_todo_middleware():
    fake_llm = MagicMock()
    fake_llm.model_name = "test-model"
    checkpointer = MemorySaver()

    with patch(
        "app.agents.new_chat.chat_deepagent.create_deep_agent",
        return_value=MagicMock(name="compiled_graph"),
    ) as mock_create:
        agent = create_taiyi_deep_agent(
            llm=fake_llm,
            checkpointer=checkpointer,
            enable_skills=False,
            enable_subagents=False,
        )

    assert agent is mock_create.return_value
    _, kwargs = mock_create.call_args
    assert kwargs["context_schema"] is TaiyiContext
    assert kwargs["checkpointer"] is checkpointer
    assert isinstance(kwargs["backend"], StateBackend)
    assert any(isinstance(m, TodoListMiddleware) for m in kwargs["middleware"])


def test_create_taiyi_deep_agent_wires_m4_routes_skills_subagents_and_store():
    fake_llm = MagicMock()
    fake_llm.model_name = "main-model"
    research_llm = MagicMock()
    research_llm.model_name = "research-model"
    checkpointer = MemorySaver()
    store = InMemoryStore()
    subagent_spec = {
        "name": "zenkb_researcher",
        "description": "test",
        "runnable": MagicMock(),
    }

    with (
        patch(
            "app.agents.new_chat.chat_deepagent.build_taiyi_subagents",
            return_value=[subagent_spec],
        ) as mock_build_subagents,
        patch(
            "app.agents.new_chat.chat_deepagent.create_deep_agent",
            return_value=MagicMock(name="compiled_graph"),
        ) as mock_create,
    ):
        create_taiyi_deep_agent(
            llm=fake_llm,
            checkpointer=checkpointer,
            store=store,
            research_llm=research_llm,
            enable_subagents=True,
            enable_skills=True,
            enable_memories=True,
        )

    mock_build_subagents.assert_called_once_with(
        main_llm=fake_llm,
        research_llm=research_llm,
        enabled=True,
    )
    _, kwargs = mock_create.call_args
    assert isinstance(kwargs["backend"], CompositeBackend)
    assert "/skills/" in kwargs["backend"].routes
    assert "/memories/" in kwargs["backend"].routes
    assert kwargs["skills"] == ["/skills/"]
    assert kwargs["store"] is store
    assert kwargs["subagents"] == [subagent_spec]
    assert kwargs["permissions"][0].mode == "deny"
    assert kwargs["permissions"][0].paths == ["/skills/**"]


def test_get_or_create_taiyi_deep_agent_caches_by_llm_and_checkpointer():
    clear_agent_cache()
    fake_llm = MagicMock()
    fake_llm.model_name = "gpt-test"
    cp1 = MemorySaver()
    cp2 = MemorySaver()

    with patch(
        "app.agents.new_chat.chat_deepagent.create_deep_agent",
        side_effect=[MagicMock(name="g1"), MagicMock(name="g2")],
    ) as mock_create:
        g1a = get_or_create_taiyi_deep_agent(fake_llm, cp1)
        g1b = get_or_create_taiyi_deep_agent(fake_llm, cp1)
        g2 = get_or_create_taiyi_deep_agent(fake_llm, cp2)

    assert g1a is g1b
    assert g1a is not g2
    assert mock_create.call_count == 2
    clear_agent_cache()


def test_create_taiyi_deep_agent_attaches_required_middleware_by_type_once():
    fake_llm = MagicMock()
    fake_llm.model_name = "middleware-test-model"
    checkpointer = MemorySaver()

    with patch(
        "app.agents.new_chat.chat_deepagent.create_deep_agent",
        return_value=MagicMock(name="compiled_graph"),
    ) as mock_create:
        create_taiyi_deep_agent(llm=fake_llm, checkpointer=checkpointer)

    middleware = mock_create.call_args.kwargs["middleware"]
    for middleware_type in (
        TaiyiDynamicPromptMiddleware,
        ZenKBResilienceMiddleware,
        TodoListMiddleware,
    ):
        assert sum(isinstance(m, middleware_type) for m in middleware) == 1

    custom_dynamic = TaiyiDynamicPromptMiddleware()
    custom_todo = TodoListMiddleware()
    with patch(
        "app.agents.new_chat.chat_deepagent.create_deep_agent",
        return_value=MagicMock(name="compiled_graph"),
    ) as mock_create:
        create_taiyi_deep_agent(
            llm=fake_llm,
            checkpointer=checkpointer,
            middleware=[custom_dynamic, custom_todo],
        )

    middleware = mock_create.call_args.kwargs["middleware"]
    assert middleware[0] is custom_dynamic
    assert middleware[1] is custom_todo
    assert sum(isinstance(m, TaiyiDynamicPromptMiddleware) for m in middleware) == 1
    assert sum(isinstance(m, ZenKBResilienceMiddleware) for m in middleware) == 1
    assert sum(isinstance(m, TodoListMiddleware) for m in middleware) == 1


def test_get_or_create_taiyi_deep_agent_cache_key_tracks_m4_options():
    clear_agent_cache()
    fake_llm = MagicMock()
    fake_llm.model_name = "gpt-test"
    research_llm = MagicMock()
    research_llm.model_name = "research-mini"
    other_research_llm = MagicMock()
    other_research_llm.model_name = "research-other"
    checkpointer = MemorySaver()
    store_a = InMemoryStore()
    store_b = InMemoryStore()
    base = {
        "store": store_a,
        "research_llm": research_llm,
        "enable_subagents": True,
        "enable_skills": True,
        "enable_memories": True,
    }

    with (
        patch(
            "app.agents.new_chat.chat_deepagent.build_taiyi_subagents",
            return_value=[],
        ),
        patch(
            "app.agents.new_chat.chat_deepagent.create_deep_agent",
            side_effect=[MagicMock(name=f"graph-{i}") for i in range(7)],
        ) as mock_create,
    ):
        first = get_or_create_taiyi_deep_agent(fake_llm, checkpointer, **base)
        again = get_or_create_taiyi_deep_agent(fake_llm, checkpointer, **base)
        other_store = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "store": store_b}
        )
        other_research = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "research_llm": other_research_llm}
        )
        no_research = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "research_llm": None}
        )
        no_skills = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "enable_skills": False}
        )
        no_memory = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "enable_memories": False}
        )
        no_subagents = get_or_create_taiyi_deep_agent(
            fake_llm, checkpointer, **{**base, "enable_subagents": False}
        )

    assert first is again
    assert mock_create.call_count == 7
    assert (
        len(
            {
                id(first),
                id(other_store),
                id(other_research),
                id(no_research),
                id(no_skills),
                id(no_memory),
                id(no_subagents),
            }
        )
        == 7
    )
    clear_agent_cache()
