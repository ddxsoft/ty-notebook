"""独立写作模型工厂(M2-2)。

写作任务默认使用 ``LLM_WRITING_MODEL`` 专用模型与 ``WRITING_TEMPERATURE``,
从而让长篇起草与通用问答的模型、端点、成本解耦;未配置专用模型时平滑回退
到既有 ``get_agent_llm()``,保证任何部署都能工作。
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from app.config import config
from app.services.llm_service import (
    _build_anthropic_chat_model,
    _build_openai_chat_model,
    _use_anthropic,
    get_agent_llm,
)

__all__ = ["get_writing_llm"]


async def get_writing_llm(
    *,
    streaming: bool = True,
    temperature: float | None = None,
) -> BaseChatModel | None:
    """Return the dedicated writing chat model, or fall back to the agent LLM.

    Routing rules (first match wins):
    1. ``WRITING_BASE_URL`` set -> independent ``ChatOpenAI`` on that endpoint;
    2. ``WRITING_API_KEY`` set -> independent ``ChatOpenAI`` with that key;
    3. main environment is Anthropic -> Anthropic builder with the writing model;
    4. otherwise -> OpenAI-compatible builder with the writing model.

    ``temperature`` overrides ``WRITING_TEMPERATURE`` for outline/review tasks.
    """
    temp = config.WRITING_TEMPERATURE if temperature is None else temperature
    model_name = (config.LLM_WRITING_MODEL or "").strip()
    if not model_name:
        return await get_agent_llm()

    base_url = (config.WRITING_BASE_URL or "").strip()
    writing_api_key = (config.WRITING_API_KEY or "").strip()
    # 写作端点优先使用专用 Key;缺省时回退到主 LLM_API_KEY。
    api_key = writing_api_key or (config.LLM_API_KEY or "").strip()

    if base_url or writing_api_key:
        kwargs: dict[str, Any] = {
            "model": model_name,
            "temperature": temp,
            "streaming": streaming,
        }
        if base_url:
            kwargs["base_url"] = base_url
        if api_key:
            kwargs["api_key"] = api_key
        return ChatOpenAI(**kwargs)

    if _use_anthropic():
        return _build_anthropic_chat_model(
            model_name,
            temperature=temp,
            streaming=streaming,
        )

    return _build_openai_chat_model(
        model_name,
        temperature=temp,
        streaming=streaming,
    )
