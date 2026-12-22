"""Unit tests for M4 feature flags and dedicated research subagent LLM selection."""

from unittest.mock import MagicMock, patch

import pytest

from app.config import Config
from app.services import llm_service


def test_config_exposes_m4_feature_flags_with_safe_defaults():
    assert hasattr(Config, "DEEPAGENT_SUBAGENT_ENABLED")
    assert hasattr(Config, "LLM_RESEARCH_MODEL")
    assert hasattr(Config, "LLM_RESEARCH_TEMPERATURE")
    assert hasattr(Config, "LONG_TERM_MEMORY_ENABLED")
    assert hasattr(Config, "SKILLS_ENABLED")
    assert isinstance(Config.DEEPAGENT_SUBAGENT_ENABLED, bool)
    assert isinstance(Config.LONG_TERM_MEMORY_ENABLED, bool)
    assert isinstance(Config.SKILLS_ENABLED, bool)


@pytest.mark.asyncio
async def test_get_research_llm_returns_none_when_unset_and_builds_model_when_set():
    with patch.object(llm_service.config, "LLM_RESEARCH_MODEL", ""):
        assert await llm_service.get_research_llm() is None

    fake_model = MagicMock(name="research_model")
    with (
        patch.object(llm_service.config, "LLM_RESEARCH_MODEL", "gpt-4o-mini"),
        patch.object(llm_service.config, "LLM_RESEARCH_TEMPERATURE", 0.1),
        patch.object(llm_service, "_use_anthropic", return_value=False),
        patch.object(
            llm_service, "_build_openai_chat_model", return_value=fake_model
        ) as mock_build,
    ):
        model = await llm_service.get_research_llm()
        assert model is fake_model
        mock_build.assert_called_once_with(
            "gpt-4o-mini",
            temperature=0.1,
            streaming=True,
        )


@pytest.mark.asyncio
async def test_get_research_llm_uses_anthropic_builder_when_provider_is_anthropic():
    fake_model = MagicMock(name="anthropic_research_model")
    with (
        patch.object(llm_service.config, "LLM_RESEARCH_MODEL", "claude-research"),
        patch.object(llm_service.config, "LLM_RESEARCH_TEMPERATURE", 0.25),
        patch.object(llm_service, "_use_anthropic", return_value=True),
        patch.object(
            llm_service, "_build_anthropic_chat_model", return_value=fake_model
        ) as mock_build,
    ):
        assert await llm_service.get_research_llm() is fake_model
        mock_build.assert_called_once_with(
            "claude-research",
            temperature=0.25,
            streaming=True,
        )
