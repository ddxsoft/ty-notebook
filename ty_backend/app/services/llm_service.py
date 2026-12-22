import logging
import os

from langchain_core.language_models.chat_models import BaseChatModel

try:
    from langchain_anthropic import ChatAnthropic
except ModuleNotFoundError:  # pragma: no cover - optional dependency
    ChatAnthropic = None
from langchain_openai import ChatOpenAI

from app.config import config

logger = logging.getLogger(__name__)


def _ensure_anthropic_env() -> None:
    if config.ANTHROPIC_API_KEY and not os.getenv("ANTHROPIC_API_KEY"):
        os.environ["ANTHROPIC_API_KEY"] = config.ANTHROPIC_API_KEY
    if config.ANTHROPIC_BASE_URL:
        os.environ.setdefault("ANTHROPIC_BASE_URL", config.ANTHROPIC_BASE_URL)
        os.environ.setdefault("ANTHROPIC_API_URL", config.ANTHROPIC_BASE_URL)


def _build_anthropic_chat_model(
    model_name: str | None,
    *,
    temperature: float,
    streaming: bool,
) -> BaseChatModel | None:
    if not model_name or not config.ANTHROPIC_API_KEY:
        logger.error("ANTHROPIC_MODEL/ANTHROPIC_API_KEY are not configured.")
        return None
    if ChatAnthropic is None:
        logger.error("langchain-anthropic is not installed.")
        return None

    _ensure_anthropic_env()
    return ChatAnthropic(
        model=model_name,
        temperature=temperature,
        streaming=streaming,
    )


def _build_openai_chat_model(
    model_name: str | None,
    *,
    temperature: float,
    streaming: bool,
) -> BaseChatModel | None:
    if not model_name or not config.LLM_API_KEY:
        logger.error("LLM_MODEL/LLM_API_KEY are not configured.")
        return None

    # Pass chat credentials explicitly: OPENAI_API_KEY / OPENAI_BASE_URL are
    # reserved for the embedding client (for example a local Ollama endpoint).
    if config.LLM_BASE_URL:
        return ChatOpenAI(
            model=model_name,
            temperature=temperature,
            streaming=streaming,
            api_key=config.LLM_API_KEY,
            base_url=config.LLM_BASE_URL,
        )
    return ChatOpenAI(
        model=model_name,
        temperature=temperature,
        streaming=streaming,
        api_key=config.LLM_API_KEY,
    )


def _use_anthropic() -> bool:
    return bool(config.ANTHROPIC_API_KEY or config.ANTHROPIC_MODEL)


async def get_agent_llm(*_args, **_kwargs) -> BaseChatModel | None:
    if _use_anthropic():
        return _build_anthropic_chat_model(
            config.ANTHROPIC_MODEL,
            temperature=config.LLM_TEMPERATURE,
            streaming=True,
        )

    return _build_openai_chat_model(
        config.LLM_MODEL,
        temperature=config.LLM_TEMPERATURE,
        streaming=True,
    )


async def get_research_llm(*_args, **_kwargs) -> BaseChatModel | None:
    """Return the optional lightweight model dedicated to research subagents."""
    if not config.LLM_RESEARCH_MODEL:
        return None

    if _use_anthropic():
        return _build_anthropic_chat_model(
            config.LLM_RESEARCH_MODEL,
            temperature=config.LLM_RESEARCH_TEMPERATURE,
            streaming=True,
        )

    return _build_openai_chat_model(
        config.LLM_RESEARCH_MODEL,
        temperature=config.LLM_RESEARCH_TEMPERATURE,
        streaming=True,
    )


async def get_document_summary_llm(*_args, **_kwargs) -> BaseChatModel | None:
    if _use_anthropic():
        return _build_anthropic_chat_model(
            config.ANTHROPIC_MODEL,
            temperature=config.LLM_SUMMARY_TEMPERATURE,
            streaming=False,
        )

    return _build_openai_chat_model(
        config.LLM_SUMMARY_MODEL,
        temperature=config.LLM_SUMMARY_TEMPERATURE,
        streaming=False,
    )
