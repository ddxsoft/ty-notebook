"""Resolve translation provider configuration and report readiness."""

from __future__ import annotations

from urllib.parse import urlparse

from app.config import config
from app.services.translation.anthropic_provider import AnthropicTranslationProvider
from app.services.translation.base import (
    TranslationConfigError,
    TranslationProvider,
)
from app.services.translation.deepl_provider import DeepLTranslationProvider
from app.services.translation.openai_provider import OpenAICompatibleTranslationProvider

_PROVIDERS = {"openai_compatible", "deepl", "anthropic"}
_DEFAULT_OPENAI_URL = "https://api.openai.com/v1"
_DEFAULT_ANTHROPIC_URL = "https://api.anthropic.com"


def _clean(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _is_loopback(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def _openai_config() -> tuple[str, str, str]:
    model = _clean(config.LLM_TRANSLATION_MODEL) or _clean(config.LLM_MODEL)
    base_url = (
        _clean(config.TRANSLATION_BASE_URL)
        or _clean(config.LLM_BASE_URL)
        or _DEFAULT_OPENAI_URL
    )
    api_key = _clean(config.TRANSLATION_API_KEY) or _clean(config.LLM_API_KEY)
    return model, base_url, api_key


def _anthropic_config() -> tuple[str, str, str]:
    model = (
        _clean(config.LLM_TRANSLATION_MODEL)
        or _clean(getattr(config, "ANTHROPIC_MODEL", ""))
        or _clean(config.LLM_MODEL)
    )
    base_url = (
        _clean(config.TRANSLATION_BASE_URL)
        or _clean(getattr(config, "ANTHROPIC_BASE_URL", ""))
        or _DEFAULT_ANTHROPIC_URL
    )
    api_key = _clean(config.TRANSLATION_API_KEY) or _clean(
        getattr(config, "ANTHROPIC_API_KEY", "")
    )
    return model, base_url, api_key


def get_translation_status() -> dict:
    """Return a JSON-serializable, side-effect-free readiness snapshot."""
    provider = _clean(config.TRANSLATION_PROVIDER).lower() or "openai_compatible"
    enabled = bool(config.TRANSLATION_ENABLED)
    status = {
        "enabled": enabled,
        "ready": False,
        "provider": provider,
        "model_name": "",
        "reason": "",
    }
    if not enabled:
        status["reason"] = "translation_disabled"
        return status
    if provider not in _PROVIDERS:
        status["reason"] = (
            f"unsupported_translation_provider: {provider} "
            "(expected openai_compatible, deepl, or anthropic)"
        )
        return status
    if provider == "deepl":
        api_key = _clean(config.DEEPL_API_KEY)
        status["model_name"] = "deepl-free" if api_key.endswith(":fx") else "deepl-pro"
        if not api_key:
            status["reason"] = "DEEPL_API_KEY is required for the deepl provider"
            return status
        status["ready"] = True
        status["reason"] = "ok"
        return status
    if provider == "anthropic":
        model, _base_url, api_key = _anthropic_config()
        status["model_name"] = model
        if not model:
            status["reason"] = (
                "translation_model_missing: set LLM_TRANSLATION_MODEL or LLM_MODEL"
            )
            return status
        if not api_key:
            status["reason"] = (
                "TRANSLATION_API_KEY or ANTHROPIC_API_KEY is required for anthropic"
            )
            return status
        status["ready"] = True
        status["reason"] = "ok"
        return status

    model, base_url, api_key = _openai_config()
    status["model_name"] = model
    if not model:
        status["reason"] = (
            "translation_model_missing: set LLM_TRANSLATION_MODEL or LLM_MODEL"
        )
        return status
    if not api_key and not _is_loopback(base_url):
        status["reason"] = (
            "TRANSLATION_API_KEY or LLM_API_KEY is required for a remote "
            "openai_compatible endpoint"
        )
        return status
    status["ready"] = True
    status["reason"] = "ok"
    return status


def get_translation_provider() -> TranslationProvider:
    status = get_translation_status()
    if not status["ready"]:
        raise TranslationConfigError(status["reason"])
    provider = status["provider"]
    temperature = float(config.TRANSLATION_TEMPERATURE)
    if provider == "deepl":
        return DeepLTranslationProvider(
            api_key=config.DEEPL_API_KEY,
            api_url=config.DEEPL_API_URL,
        )
    if provider == "anthropic":
        model, base_url, api_key = _anthropic_config()
        return AnthropicTranslationProvider(
            api_key=api_key,
            model=model,
            base_url=base_url,
            temperature=temperature,
        )
    model, base_url, api_key = _openai_config()
    return OpenAICompatibleTranslationProvider(
        base_url=base_url,
        model=model,
        api_key=api_key,
        temperature=temperature,
    )
