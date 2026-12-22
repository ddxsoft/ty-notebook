"""Smoke tests verifying upgraded deepagents/langgraph/langchain imports."""

import inspect


def test_upgraded_framework_imports():
    from deepagents import create_deep_agent
    from deepagents.backends import StateBackend
    from langchain.agents.middleware import TodoListMiddleware
    from langchain.tools import ToolRuntime
    from psycopg_pool import AsyncConnectionPool

    sig = inspect.signature(create_deep_agent)
    assert "context_schema" in sig.parameters
    assert "middleware" in sig.parameters
    assert "backend" in sig.parameters
    assert StateBackend is not None
    assert TodoListMiddleware is not None
    assert ToolRuntime is not None
    assert AsyncConnectionPool is not None
