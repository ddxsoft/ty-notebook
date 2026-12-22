"""Async REST client for ZenKB v2.1.0+ (Consumer Contract 3.x)."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.config import config

logger = logging.getLogger(__name__)

_MAX_RESPONSE_BYTES = 524_288
_CONTRACT_RE = re.compile(r"3\.[0-9]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9._~+/\-]+={0,2}")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ZenKBError(Exception):
    """Base error for ZenKB client failures (safe for logs/messages)."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ZenKBAuthError(ZenKBError):
    def __init__(self, message: str = "ZenKB authentication or scope rejected") -> None:
        super().__init__("auth_error", message, retryable=False)


class ZenKBContractError(ZenKBError):
    def __init__(
        self, message: str = "ZenKB consumer contract 3.x is required"
    ) -> None:
        super().__init__("contract_mismatch", message, retryable=False)


class ZenKBTimeoutError(ZenKBError):
    def __init__(self, message: str = "ZenKB request timed out") -> None:
        super().__init__("timeout", message, retryable=True)


class ZenKBUnavailableError(ZenKBError):
    def __init__(self, message: str = "ZenKB service is unavailable") -> None:
        super().__init__("unavailable", message, retryable=True)


@dataclass(frozen=True, slots=True)
class ZenKBCollection:
    id: str
    title: str
    state: str = "active"


@dataclass(frozen=True, slots=True)
class ZenKBStatusSnapshot:
    ready: bool
    contract_version: str | None = None
    collections: tuple[ZenKBCollection, ...] = ()
    reason: str = "uninitialized"
    checked_at: float = 0.0
    supports_documents_list: bool = False


def _supports_documents_list(version: str, cap_data: dict[str, Any]) -> bool:
    """Detect Contract 3.2 ``documents_list`` from features, else the minor version."""
    features = cap_data.get("features")
    if isinstance(features, list):
        return "documents_list" in features
    if isinstance(features, dict) and "documents_list" in features:
        state = features["documents_list"]
        if isinstance(state, dict):
            return bool(state.get("implemented", True)) and bool(
                state.get("ready", True)
            )
        return bool(state)
    try:
        minor = int(str(version).split(".", 1)[1])
    except (IndexError, ValueError):
        return False
    return minor >= 2


def _normalize_base_url(base_url: str) -> str:
    raw = (base_url or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 or ch in "\\?#" for ch in raw):
        raise ValueError("ZenKB base URL must use HTTPS or loopback HTTP")
    parsed = urlsplit(raw)
    path = parsed.path.rstrip("/")
    if (
        not parsed.hostname
        or parsed.port == 0
        or parsed.username is not None
        or parsed.password is not None
        or path not in ("", "/api/v1")
    ):
        raise ValueError("ZenKB base URL must use HTTPS or loopback HTTP")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS
    ):
        raise ValueError("ZenKB base URL must use HTTPS or loopback HTTP")
    return f"{parsed.scheme}://{parsed.netloc}"


def _validate_token(api_token: str) -> str:
    token = (api_token or "").strip()
    if not token or len(token) > 8192 or not _TOKEN_RE.fullmatch(token):
        raise ValueError("ZenKB API token is missing or invalid")
    return token


class ZenKBClient:
    """Lifespan-managed async REST client for ZenKB read-only consumer endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        api_token: str,
        connect_timeout: float = 1.5,
        default_deadline_ms: int = 12_000,
        status_cache_ttl_seconds: float = 30.0,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = _normalize_base_url(base_url)
        token = _validate_token(api_token)
        self.connect_timeout = connect_timeout
        self.default_deadline_ms = max(1000, min(30_000, default_deadline_ms))
        self.status_cache_ttl_seconds = status_cache_ttl_seconds
        self.circuit_failure_threshold = circuit_failure_threshold
        self.circuit_cooldown_seconds = circuit_cooldown_seconds

        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            timeout=httpx.Timeout(
                timeout=(self.default_deadline_ms / 1000.0) + 2.0,
                connect=self.connect_timeout,
            ),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._status_snapshot: ZenKBStatusSnapshot | None = None

    @property
    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    @property
    def cached_status(self) -> ZenKBStatusSnapshot | None:
        return self._status_snapshot

    async def aclose(self) -> None:
        await self._client.aclose()

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.circuit_failure_threshold:
            self._circuit_open_until = time.monotonic() + self.circuit_cooldown_seconds
            logger.warning(
                "ZenKB circuit breaker opened for %.0fs after %d consecutive failures",
                self.circuit_cooldown_seconds,
                self._consecutive_failures,
            )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        read_timeout: float | None = None,
        bypass_circuit: bool = False,
    ) -> dict[str, Any]:
        if not bypass_circuit and self.is_circuit_open:
            raise ZenKBUnavailableError("ZenKB circuit breaker is open")

        timeout = (
            httpx.Timeout(timeout=read_timeout, connect=self.connect_timeout)
            if read_timeout is not None
            else None
        )
        try:
            response = await self._client.request(
                method,
                path,
                params=params,
                json=json_body,
                timeout=timeout,
            )
        except httpx.TimeoutException as exc:
            self._record_failure()
            raise ZenKBTimeoutError() from exc
        except httpx.HTTPError as exc:
            self._record_failure()
            raise ZenKBUnavailableError("ZenKB connection failed") from exc

        if response.status_code in (401, 403):
            raise ZenKBAuthError(f"ZenKB returned HTTP {response.status_code}")
        if response.status_code == 504:
            self._record_failure()
            raise ZenKBTimeoutError("ZenKB search deadline exceeded")
        if response.status_code >= 500:
            self._record_failure()
            raise ZenKBUnavailableError(f"ZenKB returned HTTP {response.status_code}")
        if not response.is_success:
            raise ZenKBError(
                "request_error",
                f"ZenKB returned HTTP {response.status_code}",
                retryable=False,
            )

        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise ZenKBError("response_too_large", "ZenKB response exceeded 512 KiB")

        try:
            payload = response.json()
        except ValueError as exc:
            raise ZenKBError("invalid_json", "ZenKB returned invalid JSON") from exc

        if not isinstance(payload, dict):
            raise ZenKBError("invalid_response", "ZenKB response must be a JSON object")

        self._record_success()
        return payload

    async def refresh_status(
        self,
        *,
        force: bool = False,
        strict: bool = False,
    ) -> ZenKBStatusSnapshot:
        now = time.monotonic()
        if (
            not force
            and self._status_snapshot is not None
            and (now - self._status_snapshot.checked_at) < self.status_cache_ttl_seconds
        ):
            return self._status_snapshot

        if not force and self.is_circuit_open:
            self._status_snapshot = ZenKBStatusSnapshot(
                ready=False, reason="circuit_open", checked_at=now
            )
            return self._status_snapshot

        try:
            ready_data = await self._request(
                "GET", "/health/ready", read_timeout=3.0, bypass_circuit=force
            )
            if not ready_data.get("ready"):
                snap = ZenKBStatusSnapshot(
                    ready=False,
                    reason=str(ready_data.get("reason") or "not_ready"),
                    checked_at=now,
                )
                self._status_snapshot = snap
                return snap

            cap_data = await self._request(
                "GET", "/api/v1/capabilities", read_timeout=3.0, bypass_circuit=force
            )
            version = cap_data.get("contract_version")
            if not isinstance(version, str) or not _CONTRACT_RE.fullmatch(version):
                raise ZenKBContractError(
                    f"Unsupported ZenKB consumer contract version: {version!r}"
                )

            collections = await self.list_collections()
            snap = ZenKBStatusSnapshot(
                ready=True,
                contract_version=version,
                collections=collections,
                reason="ok",
                checked_at=now,
                supports_documents_list=_supports_documents_list(version, cap_data),
            )
            self._status_snapshot = snap
            return snap
        except ZenKBError as exc:
            self._status_snapshot = ZenKBStatusSnapshot(
                ready=False, reason=exc.code, checked_at=now
            )
            if strict:
                raise
            logger.warning(
                "ZenKB status refresh failed (%s): %s", exc.code, exc.message
            )
            return self._status_snapshot

    async def list_collections(self) -> tuple[ZenKBCollection, ...]:
        items: list[ZenKBCollection] = []
        cursor: str | None = None
        for _ in range(10):
            params: dict[str, Any] = {"limit": 200}
            if cursor:
                params["cursor"] = cursor
            data = await self._request(
                "GET", "/api/v1/collections", params=params, read_timeout=5.0
            )
            for raw in data.get("items") or []:
                cid = str(raw.get("id", "")).strip().lower()
                if cid:
                    items.append(
                        ZenKBCollection(
                            id=cid,
                            title=str(raw.get("title") or cid),
                            state=str(raw.get("state") or "active"),
                        )
                    )
            cursor = data.get("next_cursor")
            if not cursor:
                break
        return tuple(items)

    async def search(
        self,
        *,
        query: str,
        collection_ids: list[str] | tuple[str, ...] | None = None,
        top_k: int = 8,
        tags: list[str] | None = None,
        document_ids: list[str] | None = None,
        deadline_ms: int | None = None,
        allow_degraded: bool = True,
        text_budget_bytes: int = 262_144,
    ) -> dict[str, Any]:
        resolved_deadline = max(
            1000, min(30_000, deadline_ms or self.default_deadline_ms)
        )
        body: dict[str, Any] = {
            "query": query,
            "top_k": max(1, min(30, int(top_k))),
            "deadline_ms": resolved_deadline,
            "allow_degraded": bool(allow_degraded),
            "text_budget_bytes": max(1, min(262_144, int(text_budget_bytes))),
        }
        if collection_ids:
            body["collection_ids"] = list(collection_ids)
        filters: dict[str, Any] = {}
        if tags:
            filters["tags"] = list(tags)
        if document_ids:
            filters["document_ids"] = list(document_ids)
        if filters:
            body["filters"] = filters

        return await self._request(
            "POST",
            "/api/v1/search",
            json_body=body,
            read_timeout=(resolved_deadline / 1000.0) + 2.0,
        )

    async def fetch_chunk(
        self,
        *,
        chunk_id: str,
        before: int = 1,
        after: int = 1,
        text_budget_bytes: int = 32_768,
    ) -> dict[str, Any]:
        canonical_id = str(UUID(str(chunk_id).strip()))
        params = {
            "before": max(0, min(2, int(before))),
            "after": max(0, min(2, int(after))),
            "text_budget_bytes": max(1, min(65_536, int(text_budget_bytes))),
        }
        return await self._request(
            "GET",
            f"/api/v1/chunks/{canonical_id}",
            params=params,
            read_timeout=6.0,
        )

    async def get_document_content(
        self,
        *,
        document_id: str,
        revision_id: str,
        cursor: str | None = None,
        text_budget_bytes: int = 32_768,
    ) -> dict[str, Any]:
        doc_uuid = str(UUID(str(document_id).strip()))
        rev_uuid = str(UUID(str(revision_id).strip()))
        params: dict[str, Any] = {
            "revision_id": rev_uuid,
            "text_budget_bytes": max(1, min(65_536, int(text_budget_bytes))),
        }
        if cursor:
            params["cursor"] = cursor
        return await self._request(
            "GET",
            f"/api/v1/documents/{doc_uuid}/content",
            params=params,
            read_timeout=6.0,
        )

    async def list_documents(
        self,
        *,
        collection_ids: list[str] | tuple[str, ...] | None = None,
        query: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": max(1, min(200, int(limit)))}
        normalized_ids: list[str] = []
        for raw in collection_ids or ():
            canonical = str(UUID(str(raw).strip()))
            if canonical not in normalized_ids:
                normalized_ids.append(canonical)
        if normalized_ids:
            params["collection_ids"] = normalized_ids
        text = (query or "").strip()[:200]
        if text:
            params["query"] = text
        cursor_value = (cursor or "").strip()
        if cursor_value:
            params["cursor"] = cursor_value
        return await self._request(
            "GET", "/api/v1/documents", params=params, read_timeout=6.0
        )

    async def get_document_metadata(self, *, document_id: str) -> dict[str, Any]:
        doc_uuid = str(UUID(str(document_id).strip()))
        return await self._request(
            "GET", f"/api/v1/documents/{doc_uuid}", read_timeout=5.0
        )

    async def iter_document_content(
        self,
        *,
        document_id: str,
        revision_id: str,
        max_pages: int = 200,
        text_budget_bytes: int = 32_768,
    ) -> AsyncIterator[dict[str, Any]]:
        canonical_doc = str(UUID(str(document_id).strip()))
        canonical_rev = str(UUID(str(revision_id).strip()))
        seen_cursors: set[str] = set()
        cursor: str | None = None
        page_limit = max(1, int(max_pages))
        for page_number in range(page_limit):
            page = await self.get_document_content(
                document_id=canonical_doc,
                revision_id=canonical_rev,
                cursor=cursor,
                text_budget_bytes=text_budget_bytes,
            )
            yield page
            next_cursor = page.get("next_cursor")
            if not next_cursor:
                return
            if next_cursor in seen_cursors:
                raise ZenKBError(
                    "invalid_cursor", "ZenKB returned a repeated pagination cursor"
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor
            if page_number + 1 >= page_limit:
                logger.warning(
                    "ZenKB document content pagination stopped at max_pages=%d "
                    "for document %s",
                    page_limit,
                    canonical_doc,
                )
                return

    async def resolve_citation(
        self,
        *,
        reference: str,
        before: int = 0,
        after: int = 0,
        text_budget_bytes: int = 32_768,
    ) -> dict[str, Any]:
        body = {
            "reference": reference,
            "before": max(0, min(2, int(before))),
            "after": max(0, min(2, int(after))),
            "text_budget_bytes": max(1, min(65_536, int(text_budget_bytes))),
        }
        return await self._request(
            "POST", "/api/v1/citations/resolve", json_body=body, read_timeout=6.0
        )

    async def submit_feedback(
        self,
        *,
        request_id: str,
        chunk_id: str,
        relevance: str,
    ) -> dict[str, Any]:
        body = {
            "request_id": request_id,
            "chunk_id": str(UUID(str(chunk_id).strip())),
            "relevance": relevance,
        }
        return await self._request(
            "POST", "/api/v1/feedback", json_body=body, read_timeout=5.0
        )


_zenkb_client: ZenKBClient | None = None


async def init_zenkb_client() -> ZenKBClient | None:
    """Initialize global ZenKBClient during FastAPI lifespan startup (non-fatal if offline)."""
    global _zenkb_client
    if not config.ZENKB_ENABLED:
        _zenkb_client = None
        return None
    try:
        client = ZenKBClient(
            base_url=config.ZENKB_BASE_URL,
            api_token=config.ZENKB_API_TOKEN,
            default_deadline_ms=config.ZENKB_SEARCH_DEADLINE_MS,
        )
    except ValueError as exc:
        logger.error("ZenKB enabled but configuration is invalid: %s", exc)
        _zenkb_client = None
        return None

    _zenkb_client = client
    snap = await client.refresh_status(force=True, strict=False)
    print(
        f"[ZenKB] initialized (ready={snap.ready}, contract={snap.contract_version}, "
        f"collections={len(snap.collections)}, reason={snap.reason})"
    )
    return _zenkb_client


def get_zenkb_client() -> ZenKBClient | None:
    return _zenkb_client


async def close_zenkb_client() -> None:
    global _zenkb_client
    if _zenkb_client is not None:
        await _zenkb_client.aclose()
        _zenkb_client = None
        print("[ZenKB] client closed")
