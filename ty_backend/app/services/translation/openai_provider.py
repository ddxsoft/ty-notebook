"""OpenAI-compatible chat completions provider (Ollama / vLLM / llama.cpp)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx

from app.services.translation.base import (
    TranslationProvider,
    TranslationProviderError,
    TranslationRateLimitError,
    TranslationRequest,
    TranslationResult,
    TranslationTimeoutError,
)
from app.services.translation.prompts import build_translation_messages


class OpenAICompatibleTranslationProvider(TranslationProvider):
    provider_name = "openai_compatible"
    placeholder_mode = "llm"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        temperature: float = 0.1,
        timeout: float = 120.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.model_name = model
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(self, req: TranslationRequest, *, stream: bool) -> dict:
        return {
            "model": self.model,
            "messages": build_translation_messages(req),
            "temperature": self.temperature,
            "stream": stream,
        }

    @staticmethod
    def _raise_for_status(status_code: int, body: str) -> None:
        if status_code < 400:
            return
        excerpt = (body or "")[:500]
        if status_code == 429:
            raise TranslationRateLimitError(
                f"OpenAI-compatible provider rate limited the request: {excerpt}"
            )
        raise TranslationProviderError(
            f"OpenAI-compatible provider returned HTTP {status_code}: {excerpt}"
        )

    async def translate_stream(self, req: TranslationRequest) -> AsyncIterator[str]:
        # trust_env=False bypasses corporate/system proxies for loopback model servers.
        try:
            async with (
                httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client,
                client.stream(
                    "POST",
                    self.endpoint,
                    headers=self._headers(),
                    json=self._payload(req, stream=True),
                ) as response,
            ):
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    self._raise_for_status(response.status_code, body)
                async for line in response.aiter_lines():
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data:
                        continue
                    if data == "[DONE]":
                        break
                    try:
                        frame = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = frame.get("choices") if isinstance(frame, dict) else None
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        yield content
        except asyncio.CancelledError:
            # Exiting the stream context closes the HTTP response immediately.
            raise
        except httpx.TimeoutException as exc:
            raise TranslationTimeoutError(
                f"OpenAI-compatible provider timed out: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranslationProviderError(
                f"OpenAI-compatible provider request failed: {exc}"
            ) from exc

    async def translate_once(self, req: TranslationRequest) -> TranslationResult:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, trust_env=False
            ) as client:
                response = await client.post(
                    self.endpoint,
                    headers=self._headers(),
                    json=self._payload(req, stream=False),
                )
        except httpx.TimeoutException as exc:
            raise TranslationTimeoutError(
                f"OpenAI-compatible provider timed out: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranslationProviderError(
                f"OpenAI-compatible provider request failed: {exc}"
            ) from exc
        self._raise_for_status(response.status_code, response.text)
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise TranslationProviderError(
                "OpenAI-compatible provider returned a malformed completion"
            ) from exc
        if not isinstance(content, str):
            raise TranslationProviderError(
                "OpenAI-compatible provider returned non-text content"
            )
        return TranslationResult(
            text=content, provider=self.provider_name, model_name=self.model_name
        )
