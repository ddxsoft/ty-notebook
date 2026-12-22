"""Anthropic Messages API translation provider with SSE streaming."""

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


class AnthropicTranslationProvider(TranslationProvider):
    provider_name = "anthropic"
    placeholder_mode = "llm"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: float = 120.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/messages"):
            return self.base_url
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/messages"
        return f"{self.base_url}/v1/messages"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def _payload(self, req: TranslationRequest, *, stream: bool) -> dict:
        messages = build_translation_messages(req)
        system = "\n\n".join(
            str(message["content"])
            for message in messages
            if message["role"] == "system"
        )
        conversation = [
            {"role": message["role"], "content": message["content"]}
            for message in messages
            if message["role"] != "system"
        ]
        return {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "system": system,
            "messages": conversation,
            "stream": stream,
        }

    @staticmethod
    def _raise_for_status(status_code: int, body: str) -> None:
        if status_code < 400:
            return
        if status_code == 429:
            raise TranslationRateLimitError(
                f"Anthropic rate limited the request: {body[:500]}"
            )
        raise TranslationProviderError(
            f"Anthropic returned HTTP {status_code}: {body[:500]}"
        )

    async def translate_stream(self, req: TranslationRequest) -> AsyncIterator[str]:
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
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        frame = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(frame, dict):
                        continue
                    if frame.get("type") == "error":
                        raise TranslationProviderError(
                            f"Anthropic stream error: {frame.get('error')}"
                        )
                    if frame.get("type") != "content_block_delta":
                        continue
                    delta = frame.get("delta") or {}
                    if delta.get("type") not in {None, "text_delta"}:
                        continue
                    text = delta.get("text")
                    if isinstance(text, str) and text:
                        yield text
        except asyncio.CancelledError:
            raise
        except httpx.TimeoutException as exc:
            raise TranslationTimeoutError(
                f"Anthropic request timed out: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranslationProviderError(f"Anthropic request failed: {exc}") from exc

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
                f"Anthropic request timed out: {exc}"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranslationProviderError(f"Anthropic request failed: {exc}") from exc
        self._raise_for_status(response.status_code, response.text)
        try:
            data = response.json()
            text = "".join(
                str(block.get("text") or "")
                for block in data.get("content", [])
                if isinstance(block, dict) and block.get("type") == "text"
            )
        except (ValueError, AttributeError, TypeError) as exc:
            raise TranslationProviderError(
                "Anthropic returned a malformed response"
            ) from exc
        return TranslationResult(
            text=text,
            provider=self.provider_name,
            model_name=str(data.get("model") or self.model_name),
        )
