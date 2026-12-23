"""Shared contracts for translation providers."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx


class TranslationError(Exception):
    """Base error for the independent translation engine."""


class TranslationConfigError(TranslationError):
    """The selected provider is disabled or missing required configuration."""


class TranslationRateLimitError(TranslationError):
    """The upstream provider rejected a request because of rate limiting."""


class TranslationTimeoutError(TranslationError):
    """The upstream provider did not respond within the configured timeout."""


class TranslationProviderError(TranslationError):
    """The upstream provider returned an invalid or unsuccessful response."""


@dataclass(frozen=True)
class GlossaryEntry:
    source_term: str
    target_term: str
    notes: str | None = None


@dataclass
class TranslationRequest:
    text: str
    source_lang: str = "auto"
    target_lang: str = "zh-CN"
    style: str = "standard"
    glossary: list[GlossaryEntry] = field(default_factory=list)
    context_pairs: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class TranslationResult:
    text: str
    provider: str
    model_name: str


class TranslationProvider(ABC):
    """Streaming provider contract. ``placeholder_mode`` selects the mask syntax."""

    provider_name: str = "unknown"
    model_name: str = ""
    placeholder_mode: str = "llm"

    _http_client: httpx.AsyncClient | None = None
    _http_client_loop: asyncio.AbstractEventLoop | None = None

    def _get_http_client(self, timeout: float = 120.0) -> httpx.AsyncClient:
        """Return a pooled AsyncClient bound to the current event loop."""
        loop = asyncio.get_running_loop()
        client = getattr(self, "_http_client", None)
        client_loop = getattr(self, "_http_client_loop", None)
        if client is not None and not client.is_closed and client_loop is loop:
            return client
        client = httpx.AsyncClient(
            timeout=timeout,
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self._http_client = client
        self._http_client_loop = loop
        return client

    async def aclose(self) -> None:
        """Close any pooled HTTP connections held by this provider."""
        client = getattr(self, "_http_client", None)
        client_loop = getattr(self, "_http_client_loop", None)
        self._http_client = None
        self._http_client_loop = None
        if client is None or client.is_closed:
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if client_loop is None or client_loop is running_loop:
            await client.aclose()

    @abstractmethod
    async def translate_stream(self, req: TranslationRequest) -> AsyncIterator[str]:
        """Yield translated text deltas in order."""
        raise NotImplementedError
        yield ""  # pragma: no cover - makes this an async generator contract

    async def translate_once(self, req: TranslationRequest) -> TranslationResult:
        """Collect a full translation, reusing the provider's streaming call."""
        chunks: list[str] = []
        async for chunk in self.translate_stream(req):
            chunks.append(chunk)
        return TranslationResult(
            text="".join(chunks),
            provider=self.provider_name,
            model_name=self.model_name,
        )
