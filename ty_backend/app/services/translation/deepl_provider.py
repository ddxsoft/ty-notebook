"""DeepL text translation provider with XML placeholder protection."""

from __future__ import annotations

import asyncio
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

_TARGET_LANG_MAP = {
    "zh-cn": "ZH-HANS",
    "zh": "ZH-HANS",
    "zh-hans": "ZH-HANS",
    "en": "EN-US",
    "en-us": "EN-US",
    "en-gb": "EN-GB",
}
_SOURCE_LANG_MAP = {"zh-cn": "ZH", "zh": "ZH", "en-us": "EN", "en-gb": "EN"}


def _deepl_target_lang(lang: str) -> str:
    raw = (lang or "zh-CN").strip()
    return _TARGET_LANG_MAP.get(raw.lower(), raw.upper())


def _deepl_source_lang(lang: str | None) -> str | None:
    if not lang or lang.strip().lower() in {"auto", "unknown"}:
        return None
    raw = lang.strip()
    return _SOURCE_LANG_MAP.get(raw.lower(), raw.upper())


class DeepLTranslationProvider(TranslationProvider):
    provider_name = "deepl"
    placeholder_mode = "xml"

    def __init__(
        self,
        *,
        api_key: str,
        api_url: str = "",
        timeout: float = 120.0,
    ) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.plan = "free" if api_key.endswith(":fx") else "pro"
        self.model_name = f"deepl-{self.plan}"
        if api_url.strip():
            url = api_url.strip().rstrip("/")
            self.base_url = (
                url if url.endswith("/v2/translate") else f"{url}/v2/translate"
            )
        elif api_key.endswith(":fx"):
            self.base_url = "https://api-free.deepl.com/v2/translate"
        else:
            self.base_url = "https://api.deepl.com/v2/translate"

    @property
    def endpoint(self) -> str:
        return self.base_url

    def _payload(self, req: TranslationRequest) -> dict:
        payload: dict = {
            "text": [req.text],
            "target_lang": _deepl_target_lang(req.target_lang),
            "tag_handling": "xml",
            "ignore_tags": ["x"],
        }
        source_lang = _deepl_source_lang(req.source_lang)
        if source_lang:
            payload["source_lang"] = source_lang
        context_lines: list[str] = []
        if req.glossary:
            context_lines.append(
                "Glossary (use these term mappings): "
                + "; ".join(
                    f"{entry.source_term} => {entry.target_term}"
                    for entry in req.glossary[:30]
                )
            )
        for source_text, translated_text in req.context_pairs[-2:]:
            context_lines.append(
                f"Previous source: {source_text}\nPrevious translation: {translated_text}"
            )
        if context_lines:
            payload["context"] = "\n".join(context_lines)
        return payload

    async def translate_once(self, req: TranslationRequest) -> TranslationResult:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, trust_env=False
            ) as client:
                response = await client.post(
                    self.endpoint,
                    headers={
                        "Authorization": f"DeepL-Auth-Key {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=self._payload(req),
                )
        except httpx.TimeoutException as exc:
            raise TranslationTimeoutError(f"DeepL request timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise TranslationProviderError(f"DeepL request failed: {exc}") from exc
        if response.status_code == 429:
            raise TranslationRateLimitError("DeepL rate limit exceeded (HTTP 429)")
        if response.status_code >= 400:
            raise TranslationProviderError(
                f"DeepL returned HTTP {response.status_code}: {response.text[:500]}"
            )
        try:
            data = response.json()
            text = data["translations"][0]["text"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise TranslationProviderError(
                "DeepL returned a malformed response"
            ) from exc
        if not isinstance(text, str):
            raise TranslationProviderError("DeepL returned non-text content")
        return TranslationResult(
            text=text, provider=self.provider_name, model_name=self.model_name
        )

    async def translate_stream(self, req: TranslationRequest) -> AsyncIterator[str]:
        try:
            result = await self.translate_once(req)
            if result.text:
                yield result.text
        except asyncio.CancelledError:
            raise
