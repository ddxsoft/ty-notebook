"""Authenticated proxy routes for ZenKB status, citation resolution, and feedback."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy import and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.config import config
from app.db import (
    BlockTranslation,
    Permission,
    ReaderBlock,
    ReaderItem,
    ReadingProgress,
    SearchSpace,
    User,
    get_async_session,
)
from app.schemas.zenkb import (
    ZenKBCitationResolveRequest,
    ZenKBCollectionItem,
    ZenKBDocumentItem,
    ZenKBDocumentListResponse,
    ZenKBFeedbackRequest,
    ZenKBStatusResponse,
)
from app.services.zenkb_client import (
    ZenKBAuthError,
    ZenKBError,
    ZenKBTimeoutError,
    ZenKBUnavailableError,
    get_zenkb_client,
)
from app.services.zenkb_scope import (
    ZenKBScopeViolationError,
    intersect_requested_collections,
    resolve_space_zenkb_scope,
)
from app.users import current_active_user
from app.utils.rbac import check_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/zenkb", tags=["zenkb"])

_DOCUMENTS_CACHE_TTL_SECONDS = 30.0
_DOCUMENTS_CACHE_MAX_ENTRIES = 256


class _ZenKBDocumentsCache:
    """Small async-safe-enough in-memory TTL cache with oldest-write eviction."""

    def __init__(
        self,
        *,
        ttl_seconds: float = _DOCUMENTS_CACHE_TTL_SECONDS,
        max_entries: int = _DOCUMENTS_CACHE_MAX_ENTRIES,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = (
            OrderedDict()
        )

    def get(self, key: tuple[Any, ...], *, now: float | None = None) -> Any:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        current = time.monotonic() if now is None else now
        if current >= expires_at:
            self._entries.pop(key, None)
            return None
        return value

    def put(
        self, key: tuple[Any, ...], value: dict[str, Any], *, now: float | None = None
    ) -> None:
        current = time.monotonic() if now is None else now
        self._entries.pop(key, None)
        while len(self._entries) >= max(1, self.max_entries):
            self._entries.popitem(last=False)
        self._entries[key] = (current + self.ttl_seconds, value)

    def clear(self) -> None:
        self._entries.clear()


_zenkb_documents_cache = _ZenKBDocumentsCache()


def clear_zenkb_documents_cache() -> None:
    _zenkb_documents_cache.clear()


def _http_error(exc: ZenKBError) -> HTTPException:
    if isinstance(exc, ZenKBTimeoutError):
        status_code = 504
    elif isinstance(exc, ZenKBUnavailableError):
        status_code = 503
    elif isinstance(exc, ZenKBAuthError):
        status_code = 502
    else:
        status_code = 400
    return HTTPException(status_code=status_code, detail=exc.message)


def _get_client_or_503() -> Any:
    if not config.ZENKB_ENABLED:
        raise HTTPException(status_code=503, detail="ZenKB is disabled")
    client = get_zenkb_client()
    if client is None:
        raise HTTPException(status_code=503, detail="ZenKB client is not initialized")
    return client


async def _load_search_space(
    session: AsyncSession, search_space_id: int
) -> SearchSpace:
    result = await session.execute(
        select(SearchSpace).filter(SearchSpace.id == search_space_id)
    )
    space = result.scalars().first()
    if space is None:
        raise HTTPException(status_code=404, detail="Search space not found")
    return space


def _optional_non_negative_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _normalize_source_kind(
    raw_kind: Any, media_type: str | None, page_count: int | None
) -> str:
    if isinstance(raw_kind, str):
        kind = raw_kind.strip().lower()
        if kind in {"book", "article"}:
            return kind
    if media_type == "application/epub+zip" or (
        page_count is not None and page_count >= 50
    ):
        return "book"
    return "article"


def _hydrate_document_page(
    data: dict[str, Any],
    *,
    snapshot: Any,
    scope: Any,
) -> ZenKBDocumentListResponse:
    """Only whitelisted public fields leave the proxy; scope is re-checked."""
    allowed_by_id = {
        collection.id.lower(): collection for collection in scope.allowed_collections
    }
    raw_items = data.get("items")
    items: list[ZenKBDocumentItem] = []
    for raw in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(raw, dict):
            continue
        collection_id = str(raw.get("collection_id") or "").strip().lower()
        collection = allowed_by_id.get(collection_id)
        if collection is None:
            logger.warning(
                "Dropped out-of-scope ZenKB document %r for search space scope %s",
                raw.get("document_id"),
                list(scope.allowed_ids),
            )
            continue
        document_id = str(raw.get("document_id") or raw.get("id") or "").strip()
        if not document_id:
            logger.warning("Dropped ZenKB document list item without document_id")
            continue
        media_type = raw.get("media_type")
        if not isinstance(media_type, str):
            media_type = None
        page_count = _optional_non_negative_int(raw.get("page_count"))
        tags_raw = raw.get("tags")
        tags = (
            [tag for tag in tags_raw if isinstance(tag, str)]
            if isinstance(tags_raw, list)
            else []
        )
        revision_id = raw.get("revision_id")
        if not isinstance(revision_id, str):
            revision_id = None
        updated_at = raw.get("updated_at")
        if not isinstance(updated_at, str):
            updated_at = None
        payload = {
            "document_id": document_id,
            "revision_id": revision_id,
            "collection_id": collection_id,
            "collection_title": str(
                raw.get("collection_title") or collection.title or collection_id
            ),
            "title": str(raw.get("title") or ""),
            "media_type": media_type,
            "source_kind": _normalize_source_kind(
                raw.get("source_kind"), media_type, page_count
            ),
            "page_count": page_count,
            "char_count": _optional_non_negative_int(raw.get("char_count")),
            "tags": tags,
            "updated_at": updated_at,
        }
        try:
            items.append(ZenKBDocumentItem(**payload))
        except ValidationError:
            logger.warning("Dropped malformed ZenKB document list item %r", document_id)

    next_cursor_value = data.get("next_cursor")
    next_cursor = (
        next_cursor_value
        if isinstance(next_cursor_value, str) and next_cursor_value
        else None
    )
    total_value = data.get("total")
    total = (
        total_value
        if isinstance(total_value, int)
        and not isinstance(total_value, bool)
        and total_value >= 0
        else None
    )
    return ZenKBDocumentListResponse(
        supported=True,
        reason="ok",
        contract_version=snapshot.contract_version,
        items=items,
        next_cursor=next_cursor,
        total=total,
        allowed_collection_ids=list(scope.allowed_ids),
        collections=[
            ZenKBCollectionItem(id=item.id, title=item.title, state=item.state)
            for item in scope.allowed_collections
        ],
    )


@router.get("/status", response_model=ZenKBStatusResponse)
async def get_zenkb_status(
    search_space_id: int | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Return ZenKB readiness, active collections, and the space's effective scope."""
    space_collection_ids: list[str] | None = None
    if search_space_id is not None:
        await check_permission(
            session,
            user,
            search_space_id,
            Permission.DOCUMENTS_READ.value,
            "You don't have permission to read this search space",
        )
        space = await _load_search_space(session, search_space_id)
        space_collection_ids = space.zenkb_collection_ids

    enabled = bool(config.ZENKB_ENABLED)
    client = get_zenkb_client() if enabled else None
    if client is None:
        scope = resolve_space_zenkb_scope(
            zenkb_enabled=enabled,
            client_ready=False,
            space_collection_ids=space_collection_ids,
            default_collection_ids=config.ZENKB_COLLECTION_IDS,
            authorized_collections=(),
        )
        return ZenKBStatusResponse(
            enabled=enabled,
            ready=False,
            reason="disabled_globally" if not enabled else "client_not_initialized",
            scope_reason=scope.reason,
            space_enabled=False,
            space_collection_ids=space_collection_ids,
            allowed_collection_ids=[],
            collections=[],
        )

    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _http_error(exc) from exc

    scope = resolve_space_zenkb_scope(
        zenkb_enabled=enabled,
        client_ready=snapshot.ready,
        space_collection_ids=space_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    collections = [
        ZenKBCollectionItem(id=item.id, title=item.title, state=item.state)
        for item in snapshot.collections
        if item.state == "active"
    ]
    return ZenKBStatusResponse(
        enabled=enabled,
        ready=snapshot.ready,
        contract_version=snapshot.contract_version,
        supports_documents_list=snapshot.supports_documents_list,
        reason=snapshot.reason,
        scope_reason=scope.reason,
        space_enabled=scope.enabled,
        space_collection_ids=space_collection_ids,
        allowed_collection_ids=list(scope.allowed_ids),
        collections=collections,
    )


@router.get("/documents", response_model=ZenKBDocumentListResponse)
async def list_zenkb_documents(
    search_space_id: int = Query(...),
    collection_id: str | None = Query(default=None),
    query: str | None = Query(default=None, max_length=200),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    target_lang: str = Query(default="zh-CN", min_length=2, max_length=16),
    style: str = Query(default="standard", pattern="^(standard|academic|literal)$"),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """List scoped read-only ZenKB documents with graceful 3.1/offline degradation."""
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.DOCUMENTS_READ.value,
        "You don't have permission to read this search space",
    )
    space = await _load_search_space(session, search_space_id)

    enabled = bool(config.ZENKB_ENABLED)
    client = get_zenkb_client() if enabled else None
    if not enabled or client is None:
        return ZenKBDocumentListResponse(
            supported=False,
            reason="disabled_globally" if not enabled else "client_not_ready",
        )

    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _http_error(exc) from exc

    scope = resolve_space_zenkb_scope(
        zenkb_enabled=enabled,
        client_ready=snapshot.ready,
        space_collection_ids=space.zenkb_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    if not scope.enabled:
        return ZenKBDocumentListResponse(
            supported=False,
            reason=scope.reason,
            contract_version=snapshot.contract_version,
        )

    allowed_ids = list(scope.allowed_ids)
    allowed_collections = [
        ZenKBCollectionItem(id=item.id, title=item.title, state=item.state)
        for item in scope.allowed_collections
    ]
    if not snapshot.supports_documents_list:
        return ZenKBDocumentListResponse(
            supported=False,
            reason="unsupported_contract",
            contract_version=snapshot.contract_version,
            allowed_collection_ids=allowed_ids,
            collections=allowed_collections,
        )

    target_ids: tuple[str, ...] = tuple(allowed_ids)
    if collection_id is not None:
        try:
            canonical_collection_id = str(UUID(collection_id.strip()))
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(
                status_code=422, detail="collection_id must be a valid UUID"
            ) from None
        try:
            target_ids = intersect_requested_collections(
                [canonical_collection_id], scope.allowed_ids
            )
        except ZenKBScopeViolationError:
            raise HTTPException(
                status_code=403,
                detail="Requested ZenKB collection is not authorized for this search space",
            ) from None

    normalized_query = (query or "").strip() or None
    cache_key = (
        search_space_id,
        tuple(
            sorted(
                collection_identifier.lower() for collection_identifier in allowed_ids
            )
        ),
        tuple(
            sorted(
                collection_identifier.lower() for collection_identifier in target_ids
            )
        ),
        normalized_query or "",
        cursor or "",
        limit,
    )
    data = _zenkb_documents_cache.get(cache_key)
    if data is None:
        try:
            raw = await client.list_documents(
                collection_ids=list(target_ids),
                query=normalized_query,
                cursor=cursor,
                limit=limit,
            )
        except ZenKBError as exc:
            raise _http_error(exc) from exc
        data = raw if isinstance(raw, dict) else {}
        _zenkb_documents_cache.put(cache_key, data)

    page = _hydrate_document_page(data, snapshot=snapshot, scope=scope)
    if page.items:
        document_ids = [item.document_id for item in page.items]
        progress_statement = (
            select(
                ReaderItem.id,
                ReaderItem.source_id,
                ReadingProgress.progress_percent,
            )
            .outerjoin(
                ReadingProgress,
                and_(
                    ReadingProgress.reader_item_id == ReaderItem.id,
                    ReadingProgress.user_id == user.id,
                ),
            )
            .where(
                ReaderItem.search_space_id == search_space_id,
                ReaderItem.source_type == "zenkb",
                ReaderItem.source_id.in_(document_ids),
            )
        )
        progress_result = await session.execute(progress_statement)
        reader_state: dict[str, tuple[int, float | None]] = {}
        for row in progress_result.all() or []:
            try:
                reader_item_id, source_id, progress_value = row[0], row[1], row[2]
            except (IndexError, KeyError, TypeError):
                reader_item_id = getattr(row, "id", None)
                source_id = getattr(row, "source_id", None)
                progress_value = getattr(row, "progress_percent", None)
            if source_id is None or reader_item_id is None:
                continue
            reader_state[str(source_id)] = (
                int(reader_item_id),
                float(progress_value) if progress_value is not None else None,
            )
        translation_statuses: dict[int, str] = {}
        linked_reader_ids = [
            reader_item_id for reader_item_id, _ in reader_state.values()
        ]
        if linked_reader_ids:
            translation_statement = (
                select(
                    ReaderItem.id,
                    func.count(ReaderBlock.id),
                    func.count(BlockTranslation.id),
                )
                .outerjoin(
                    ReaderBlock,
                    and_(
                        ReaderBlock.reader_item_id == ReaderItem.id,
                        ReaderBlock.translatable.is_(True),
                    ),
                )
                .outerjoin(
                    BlockTranslation,
                    and_(
                        BlockTranslation.block_id == ReaderBlock.id,
                        BlockTranslation.target_lang == target_lang,
                        BlockTranslation.style == style,
                        BlockTranslation.content_hash == ReaderBlock.content_hash,
                    ),
                )
                .where(ReaderItem.id.in_(linked_reader_ids))
                .group_by(ReaderItem.id)
            )
            status_result = await session.execute(translation_statement)
            for row in status_result.all() or []:
                try:
                    linked_id, total_count, translated_count = row[0], row[1], row[2]
                except (IndexError, KeyError, TypeError):
                    linked_id = getattr(row, "id", None)
                    total_count = getattr(row, "total", None)
                    translated_count = getattr(row, "translated", None)
                if linked_id is None:
                    continue
                total_value = int(total_count or 0)
                translated_value = int(translated_count or 0)
                if total_value > 0 and translated_value >= total_value:
                    translation_statuses[int(linked_id)] = "done"
                elif translated_value > 0:
                    translation_statuses[int(linked_id)] = "partial"
                else:
                    translation_statuses[int(linked_id)] = "none"
        for item in page.items:
            state = reader_state.get(item.document_id)
            if state is not None:
                item.reader_item_id, item.reading_progress_percent = state
                item.translation_status = translation_statuses.get(state[0], "none")
    return page


@router.post("/citations/resolve")
async def resolve_zenkb_citation(
    payload: ZenKBCitationResolveRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Resolve a signed ZenKB citation after verifying it belongs to the space scope."""
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_READ.value,
        "You don't have permission to read this search space",
    )
    client = _get_client_or_503()
    space = await _load_search_space(session, payload.search_space_id)

    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _http_error(exc) from exc

    scope = resolve_space_zenkb_scope(
        zenkb_enabled=config.ZENKB_ENABLED,
        client_ready=snapshot.ready,
        space_collection_ids=space.zenkb_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    allowed_ids = {collection_id.lower() for collection_id in scope.allowed_ids}
    if not scope.enabled or not allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="ZenKB is not enabled for this search space",
        )

    try:
        resolved = await client.resolve_citation(
            reference=payload.reference,
            before=payload.before,
            after=payload.after,
        )
    except ZenKBError as exc:
        raise _http_error(exc) from exc

    resolved_collection = (
        str(resolved.get("collection_id") or "").lower()
        if isinstance(resolved, dict)
        else ""
    )
    if resolved_collection not in allowed_ids:
        logger.warning(
            "Blocked out-of-scope ZenKB citation resolution for space %s",
            payload.search_space_id,
        )
        raise HTTPException(
            status_code=403,
            detail=(
                "Citation does not belong to a ZenKB collection authorized "
                "for this search space"
            ),
        )
    return resolved


@router.post("/feedback")
async def submit_zenkb_feedback(
    payload: ZenKBFeedbackRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Forward a citation relevance vote to ZenKB after checking space scope."""
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.CHATS_CREATE.value,
        "You don't have permission to submit feedback in this search space",
    )
    client = _get_client_or_503()
    space = await _load_search_space(session, payload.search_space_id)

    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _http_error(exc) from exc

    scope = resolve_space_zenkb_scope(
        zenkb_enabled=config.ZENKB_ENABLED,
        client_ready=snapshot.ready,
        space_collection_ids=space.zenkb_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    if not scope.enabled:
        raise HTTPException(
            status_code=403,
            detail="ZenKB is not enabled for this search space",
        )

    try:
        return await client.submit_feedback(
            request_id=payload.request_id,
            chunk_id=payload.chunk_id,
            relevance=payload.relevance,
        )
    except ZenKBError as exc:
        raise _http_error(exc) from exc
