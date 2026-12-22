"""Tests for explicit OpenAI-compatible LLM credentials and provider routing."""

from unittest.mock import MagicMock

import pytest

from app.config import config
from app.services import llm_service

DEEPSEEK_MODEL = "deepseek-v4.1-flash-1214"
DEEPSEEK_BASE_URL = "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
DEEPSEEK_TEST_KEY = "sk-deepseek-test-only"


def test_openai_builder_uses_explicit_llm_credentials_without_touching_embedding_env(
    monkeypatch,
):
    mock_chat_openai = MagicMock()
    monkeypatch.setattr(llm_service, "ChatOpenAI", mock_chat_openai)
    monkeypatch.setattr(config, "LLM_MODEL", DEEPSEEK_MODEL)
    monkeypatch.setattr(config, "LLM_API_KEY", DEEPSEEK_TEST_KEY)
    monkeypatch.setattr(config, "LLM_BASE_URL", DEEPSEEK_BASE_URL)
    monkeypatch.setenv("OPENAI_API_KEY", "ollama")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")

    model = llm_service._build_openai_chat_model(
        config.LLM_MODEL,
        temperature=0.2,
        streaming=True,
    )

    assert model is mock_chat_openai.return_value
    mock_chat_openai.assert_called_once_with(
        model=DEEPSEEK_MODEL,
        temperature=0.2,
        streaming=True,
        api_key=DEEPSEEK_TEST_KEY,
        base_url=DEEPSEEK_BASE_URL,
    )
    assert llm_service.os.environ["OPENAI_API_KEY"] == "ollama"
    assert llm_service.os.environ["OPENAI_BASE_URL"] == "http://localhost:11434/v1"


@pytest.mark.asyncio
async def test_get_agent_llm_uses_deepseek_openai_compatible_when_anthropic_disabled(
    monkeypatch,
):
    mock_chat_openai = MagicMock()
    monkeypatch.setattr(llm_service, "ChatOpenAI", mock_chat_openai)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "ANTHROPIC_MODEL", None)
    monkeypatch.setattr(config, "LLM_MODEL", DEEPSEEK_MODEL)
    monkeypatch.setattr(config, "LLM_API_KEY", DEEPSEEK_TEST_KEY)
    monkeypatch.setattr(config, "LLM_BASE_URL", DEEPSEEK_BASE_URL)
    monkeypatch.setattr(config, "LLM_TEMPERATURE", 0.2)
    monkeypatch.setenv("OPENAI_API_KEY", "ollama")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")

    model = await llm_service.get_agent_llm()

    assert model is mock_chat_openai.return_value
    mock_chat_openai.assert_called_once_with(
        model=DEEPSEEK_MODEL,
        temperature=0.2,
        streaming=True,
        api_key=DEEPSEEK_TEST_KEY,
        base_url=DEEPSEEK_BASE_URL,
    )
