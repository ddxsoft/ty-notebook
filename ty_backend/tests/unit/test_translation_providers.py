"""Unit tests for independent translation providers and factory wiring."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.config import config
from app.services.translation.anthropic_provider import AnthropicTranslationProvider
from app.services.translation.base import (
    GlossaryEntry,
    TranslationConfigError,
    TranslationRateLimitError,
    TranslationRequest,
)
from app.services.translation.deepl_provider import DeepLTranslationProvider
from app.services.translation.factory import (
    get_translation_provider,
    get_translation_status,
)
from app.services.translation.openai_provider import OpenAICompatibleTranslationProvider
from app.services.translation.prompts import build_translation_messages


def _request(**overrides) -> TranslationRequest:
    values = {
        "text": "Energy is conserved.",
        "source_lang": "en",
        "target_lang": "zh-CN",
        "style": "standard",
        "glossary": [],
        "context_pairs": [],
    }
    values.update(overrides)
    return TranslationRequest(**values)


def _sse(*payloads: str) -> bytes:
    return "".join(payloads).encode()


@pytest.mark.asyncio
async def test_openai_compatible_provider_streams_local_ollama_chunks():
    frames = [
        'data: {"choices":[{"delta":{"content":"能量"}}]}\n\n',
        'data: {"choices":[{"delta":{"content":"守恒。"}}]}\n\n',
        "data: [DONE]\n\n",
    ]
    with respx.mock(assert_all_called=True) as router:
        route = router.post("http://127.0.0.1:11434/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse(*frames),
            )
        )
        provider = OpenAICompatibleTranslationProvider(
            base_url="http://127.0.0.1:11434/v1",
            model="qwen2.5:14b",
            api_key="ollama",
        )
        chunks = [chunk async for chunk in provider.translate_stream(_request())]

    assert chunks == ["能量", "守恒。"]
    assert "".join(chunks) == "能量守恒。"
    assert route.called
    payload = json.loads(route.calls[0].request.content)
    assert payload["model"] == "qwen2.5:14b"
    assert payload["stream"] is True


@pytest.mark.asyncio
async def test_deepl_provider_routes_free_vs_pro_and_uses_xml_tag_protection():
    response_body = {"translations": [{"text": '能量 <x id="0"/> 守恒。'}]}
    with respx.mock(assert_all_called=True) as router:
        free_route = router.post("https://api-free.deepl.com/v2/translate").mock(
            return_value=httpx.Response(200, json=response_body)
        )
        pro_route = router.post("https://api.deepl.com/v2/translate").mock(
            return_value=httpx.Response(200, json=response_body)
        )
        demand = _request(
            text='能量 <x id="0"/> 守恒。',
            glossary=[GlossaryEntry("energy", "能量")],
        )
        free_provider = DeepLTranslationProvider(api_key="secret:fx")
        free_result = await free_provider.translate_once(demand)
        pro_provider = DeepLTranslationProvider(api_key="secret")
        pro_result = await pro_provider.translate_once(demand)
        rate_limited = router.post("https://api.deepl.com/v2/translate").mock(
            return_value=httpx.Response(429, json={"message": "Too many requests"})
        )
        with pytest.raises(TranslationRateLimitError):
            await pro_provider.translate_once(demand)

    assert free_route.called
    assert pro_route.called
    assert rate_limited.called
    assert free_provider.placeholder_mode == "xml"
    assert free_result.text == response_body["translations"][0]["text"]
    assert free_result.provider == "deepl"
    assert pro_result.model_name == "deepl-pro"
    free_payload = json.loads(free_route.calls[0].request.content)
    assert free_payload["text"] == ['能量 <x id="0"/> 守恒。']
    assert free_payload["target_lang"] == "ZH-HANS"
    assert free_payload["tag_handling"] == "xml"
    assert free_payload["ignore_tags"] == ["x"]
    assert free_route.calls[0].request.headers["authorization"] == (
        "DeepL-Auth-Key secret:fx"
    )


@pytest.mark.asyncio
async def test_anthropic_provider_streams_text_deltas():
    frames = [
        "event: message_start\n"
        'data: {"type":"message_start","message":{"model":"claude-sonnet"}}\n\n',
        "event: content_block_delta\n"
        'data: {"type":"content_block_delta","index":0,'
        '"delta":{"type":"text_delta","text":"能量"}}\n\n',
        "event: content_block_delta\n"
        'data: {"type":"content_block_delta","index":0,'
        '"delta":{"type":"text_delta","text":"守恒。"}}\n\n',
        'event: message_stop\ndata: {"type":"message_stop"}\n\n',
    ]
    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse(*frames),
            )
        )
        provider = AnthropicTranslationProvider(
            api_key="anthropic-secret",
            model="claude-sonnet",
            base_url="https://api.anthropic.com",
        )
        chunks = [chunk async for chunk in provider.translate_stream(_request())]

    assert chunks == ["能量", "守恒。"]
    assert route.calls[0].request.headers["x-api-key"] == "anthropic-secret"
    payload = json.loads(route.calls[0].request.content)
    assert payload["stream"] is True
    assert payload["model"] == "claude-sonnet"


def test_factory_falls_back_to_main_llm_when_translation_model_unset(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_PROVIDER", "openai_compatible")
    monkeypatch.setattr(config, "LLM_TRANSLATION_MODEL", "")
    monkeypatch.setattr(config, "TRANSLATION_BASE_URL", "")
    monkeypatch.setattr(config, "TRANSLATION_API_KEY", "")
    monkeypatch.setattr(config, "LLM_MODEL", "main-model")
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(config, "LLM_API_KEY", "main-key")
    provider = get_translation_provider()
    status = get_translation_status()

    assert isinstance(provider, OpenAICompatibleTranslationProvider)
    assert provider.model == "main-model"
    assert provider.base_url == "http://127.0.0.1:11434/v1"
    assert provider.api_key == "main-key"
    assert status["ready"] is True
    assert status["provider"] == "openai_compatible"
    assert status["model_name"] == "main-model"


def test_factory_reports_unready_status_when_disabled_or_missing_key(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_ENABLED", False)
    disabled = get_translation_status()
    assert disabled["ready"] is False
    assert "disabled" in disabled["reason"].lower()
    with pytest.raises(TranslationConfigError):
        get_translation_provider()

    monkeypatch.setattr(config, "TRANSLATION_ENABLED", True)
    monkeypatch.setattr(config, "TRANSLATION_PROVIDER", "deepl")
    monkeypatch.setattr(config, "DEEPL_API_KEY", "")
    missing = get_translation_status()
    assert missing["ready"] is False
    assert "deepl" in missing["reason"].lower()
    assert "key" in missing["reason"].lower()


def test_prompts_inject_style_glossary_and_context_without_leaking_placeholders():
    demand = _request(
        text="Energy [[PH_0]] is conserved.",
        glossary=[
            GlossaryEntry("energy", "能量", "physics"),
            GlossaryEntry("conserved", "守恒"),
        ],
        context_pairs=[("Previous source.", "前文译文。")],
    )
    prompts = {
        style: "\n".join(
            str(message["content"])
            for message in build_translation_messages(
                _request(
                    text=demand.text,
                    style=style,
                    glossary=demand.glossary,
                    context_pairs=demand.context_pairs,
                )
            )
        )
        for style in ("standard", "academic", "literal")
    }
    for style, prompt in prompts.items():
        assert "[[PH_0]]" in prompt
        assert "占位符" in prompt
        assert "energy" in prompt.lower() and "能量" in prompt
        assert "conserved" in prompt.lower() and "守恒" in prompt
        assert "Previous source." in prompt and "前文译文。" in prompt
        assert style in prompt.lower()
    assert len(set(prompts.values())) == 3
    assert "学术" in prompts["academic"]
    assert "直译" in prompts["literal"]
    assert "流畅" in prompts["standard"]
    # Protected material must never be emitted as real prompt content.
    assert "无泄漏" not in prompts["standard"]


async def test_openai_provider_reuses_pooled_client_and_closes():
    provider = OpenAICompatibleTranslationProvider(
        base_url="http://127.0.0.1:11434/v1",
        model="qwen2.5:14b",
        api_key="ollama",
    )
    first = provider._get_http_client(provider.timeout)
    second = provider._get_http_client(provider.timeout)
    assert first is second
    assert not first.is_closed
    await provider.aclose()
    assert first.is_closed
    assert provider._http_client is None
