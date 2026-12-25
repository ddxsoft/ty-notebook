"""Reader Layer REST API: library, imports, TOC/blocks and reading progress."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import config
from app.db import (
    BlockTranslation,
    Document,
    Permission,
    ReaderAnnotation,
    ReaderBlock,
    ReaderChapter,
    ReaderItem,
    ReadingProgress,
    SearchSpace,
    TranslationJob,
    User,
    get_async_session,
)
from app.infrastructure.tasks.dispatcher import TaskDispatcher, get_task_dispatcher
from app.schemas.reader import (
    ReaderAnnotationCreate,
    ReaderAnnotationListResponse,
    ReaderAnnotationRead,
    ReaderAnnotationUpdate,
    ReaderBlockRead,
    ReaderChapterBlocksResponse,
    ReaderChapterNode,
    ReaderCitationResolveResponse,
    ReaderDeleteResponse,
    ReaderImportUrlRequest,
    ReaderItemListResponse,
    ReaderItemRead,
    ReaderOpenRequest,
    ReaderOpenResponse,
    ReaderSyncResponse,
    ReaderTocResponse,
    ReadingProgressRead,
    ReadingProgressUpdate,
)
from app.schemas.translation import BlockTranslationRead, TranslationStyle
from app.services.local_maintenance import file_write_guard
from app.services.reader.annotation_service import (
    AnnotationNotFoundError,
    AnnotationValidationError,
    can_manage_annotation,
    create_annotation,
    delete_annotation,
    hydrate_annotation_dicts,
    list_item_annotations,
    list_space_annotations,
    resolve_reader_citation,
    update_annotation,
)
from app.services.reader.file_parser import (
    SUPPORTED_FILE_EXTENSIONS,
    normalize_format_hint,
    parse_uploaded_file,
)
from app.services.reader.local_doc_parser import parse_local_document
from app.services.reader.locator import resolve_reader_position
from app.services.reader.persistence import persist_parsed_book
from app.services.reader.sync_service import (
    check_zenkb_item_staleness,
    sync_reader_item_revision,
)
from app.services.reader.web_parser import (
    _validate_public_http_url,
    parse_web_article,
)
from app.services.reader.zenkb_parser import parse_zenkb_document
from app.services.zenkb_client import (
    ZenKBAuthError,
    ZenKBError,
    ZenKBTimeoutError,
    ZenKBUnavailableError,
    get_zenkb_client,
)
from app.services.zenkb_scope import resolve_space_zenkb_scope
from app.users import current_active_user
from app.utils.rbac import check_permission

logger = logging.getLogger(__name__)


async def _require_reader_enabled() -> None:
    if not config.READER_ENABLED:
        raise HTTPException(status_code=503, detail="Reader is disabled")


router = APIRouter(
    prefix="/reader",
    tags=["reader"],
    dependencies=[Depends(_require_reader_enabled)],
)
reader_router = router

_READ_MESSAGE = "You don't have permission to read this reader item"
_CREATE_MESSAGE = (
    "You don't have permission to import reader items in this search space"
)
_DELETE_MESSAGE = "You don't have permission to delete this reader item"


def _error_text(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:4000]


def _zenkb_http_error(exc: ZenKBError) -> HTTPException:
    if isinstance(exc, ZenKBTimeoutError):
        status_code = 504
    elif isinstance(exc, ZenKBUnavailableError):
        status_code = 503
    elif isinstance(exc, ZenKBAuthError):
        status_code = 502
    else:
        status_code = 400
    return HTTPException(status_code=status_code, detail=exc.message)


def _open_response(
    item: ReaderItem,
    *,
    initial_chapter_id: int | None = None,
    initial_block_id: int | None = None,
) -> ReaderOpenResponse:
    return ReaderOpenResponse(
        item_id=item.id,
        parse_status=item.parse_status,
        parse_error=item.parse_error,
        initial_chapter_id=initial_chapter_id,
        initial_block_id=initial_block_id,
    )


def _has_position_hints(payload: ReaderOpenRequest) -> bool:
    return any(
        (
            payload.page is not None,
            payload.start_line is not None,
            bool(payload.chunk_id),
            bool((payload.quote or "").strip()),
        )
    )


async def _open_response_with_position(
    session: AsyncSession,
    item: ReaderItem,
    payload: ReaderOpenRequest,
) -> ReaderOpenResponse:
    initial_chapter_id = initial_block_id = None
    if _has_position_hints(payload):
        initial_chapter_id, initial_block_id = await resolve_reader_position(
            session,
            item,
            page=payload.page,
            start_line=payload.start_line,
            chunk_id=payload.chunk_id,
            quote=payload.quote,
        )
    return _open_response(
        item,
        initial_chapter_id=initial_chapter_id,
        initial_block_id=initial_block_id,
    )


async def _load_item(session: AsyncSession, item_id: int) -> ReaderItem:
    result = await session.execute(select(ReaderItem).where(ReaderItem.id == item_id))
    item = result.scalars().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Reader item not found")
    return item


async def _find_reader_item(
    session: AsyncSession,
    search_space_id: int,
    source_type: str,
    source_id: str,
) -> ReaderItem | None:
    result = await session.execute(
        select(ReaderItem).where(
            ReaderItem.search_space_id == search_space_id,
            ReaderItem.source_type == source_type,
            ReaderItem.source_id == source_id,
        )
    )
    return result.scalars().first()


async def _mark_failed(
    session: AsyncSession, item: ReaderItem, exc: BaseException
) -> None:
    item.parse_status = "failed"
    item.parse_error = _error_text(exc)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("Failed to persist failure status for reader item %s", item.id)


def _normalize_open_source(value: str) -> str:
    source = (value or "").strip().lower()
    if source in {"local", "local_document"}:
        return "local_document"
    if source == "zenkb":
        return "zenkb"
    raise HTTPException(status_code=400, detail="Unsupported reader source")


def _normalize_zenkb_kind(
    raw_kind: Any, media_type: str | None, page_count: int | None
) -> str:
    if isinstance(raw_kind, str) and raw_kind.strip().lower() in {"book", "article"}:
        return raw_kind.strip().lower()
    if media_type == "application/epub+zip" or (
        isinstance(page_count, int) and page_count >= 50
    ):
        return "book"
    return "article"


async def _resolve_zenkb_metadata(
    client: Any, document_id: str, allowed_ids: list[str]
) -> dict[str, Any]:
    metadata: dict[str, Any] | None = None
    metadata_error: ZenKBError | None = None
    try:
        raw = await client.get_document_metadata(document_id=document_id)
        if isinstance(raw, dict):
            nested = raw.get("document")
            metadata = nested if isinstance(nested, dict) else raw
    except ZenKBError as exc:
        metadata_error = exc
    if isinstance(metadata, dict) and metadata.get("collection_id"):
        return metadata

    try:
        listed = await client.list_documents(
            collection_ids=sorted(allowed_ids), limit=200
        )
    except ZenKBError as exc:
        if metadata_error is not None:
            raise metadata_error from exc
        raise
    items = listed.get("items") if isinstance(listed, dict) else None
    if isinstance(items, list):
        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            candidate_id = raw_item.get("document_id") or raw_item.get("id")
            if str(candidate_id or "") != document_id:
                continue
            if metadata:
                return {**metadata, **raw_item}
            return raw_item
    if metadata is not None and metadata.get("collection_id") is None:
        if len(allowed_ids) == 1:
            return {**metadata, "collection_id": allowed_ids[0]}
        metadata_error = ZenKBError(
            "not_found", "ZenKB document was not found in authorized collections"
        )
    if metadata_error is not None:
        raise metadata_error
    raise ZenKBError(
        "not_found", "ZenKB document was not found in authorized collections"
    )


async def _open_local_document(
    payload: ReaderOpenRequest,
    session: AsyncSession,
) -> ReaderOpenResponse:
    source_id = payload.source_id.strip()
    existing = await _find_reader_item(
        session, payload.search_space_id, "local_document", source_id
    )
    if existing is not None and existing.parse_status == "ready":
        return await _open_response_with_position(session, existing, payload)
    try:
        document_id = int(source_id)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="Local document id must be an integer"
        ) from None
    if document_id <= 0:
        raise HTTPException(
            status_code=400, detail="Local document id must be positive"
        )
    result = await session.execute(
        select(Document)
        .options(selectinload(Document.chunks))
        .where(
            Document.id == document_id,
            Document.search_space_id == payload.search_space_id,
        )
    )
    document = result.scalars().first()
    if document is None:
        raise HTTPException(status_code=404, detail="Local document not found")

    revision = str(getattr(document, "content_hash", "") or "")[:128] or None
    base_metadata = {"source_document_id": document_id}
    if existing is None:
        existing = ReaderItem(
            search_space_id=payload.search_space_id,
            source_type="local_document",
            source_id=str(document_id),
            source_revision_id=revision,
            title=str(getattr(document, "title", None) or "Untitled")[:500],
            kind="article",
            format="markdown",
            source_lang="auto",
            parse_status="parsing",
            parse_error=None,
            total_chapters=0,
            total_blocks=0,
            item_metadata=base_metadata,
        )
        session.add(existing)
        await session.flush()
    else:
        existing.source_revision_id = revision
        existing.title = str(getattr(document, "title", None) or existing.title)[:500]
        existing.parse_status = "parsing"
        existing.parse_error = None
        existing.item_metadata = {**(existing.item_metadata or {}), **base_metadata}

    try:
        parsed = parse_local_document(document)
        parsed.metadata = {
            **(existing.item_metadata or {}),
            **(parsed.metadata or {}),
        }
        await persist_parsed_book(session, existing, parsed)
    except Exception as exc:
        logger.exception("Failed to parse local Reader document %s", document_id)
        await _mark_failed(session, existing, exc)
        return _open_response(existing)
    return await _open_response_with_position(session, existing, payload)


async def _open_zenkb_document(
    payload: ReaderOpenRequest, session: AsyncSession
) -> ReaderOpenResponse:
    source_id = payload.source_id.strip()
    if not source_id:
        raise HTTPException(status_code=400, detail="ZenKB document_id is required")
    existing = await _find_reader_item(
        session, payload.search_space_id, "zenkb", source_id
    )
    if not config.ZENKB_ENABLED:
        raise HTTPException(status_code=503, detail="ZenKB is disabled")
    client = get_zenkb_client()
    if client is None:
        raise HTTPException(status_code=503, detail="ZenKB client is not initialized")
    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _zenkb_http_error(exc) from exc
    space_result = await session.execute(
        select(SearchSpace).where(SearchSpace.id == payload.search_space_id)
    )
    space = space_result.scalars().first()
    if space is None:
        raise HTTPException(status_code=404, detail="Search space not found")
    scope = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=snapshot.ready,
        space_collection_ids=space.zenkb_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    allowed_ids = [str(identifier).lower() for identifier in scope.allowed_ids]
    if not scope.enabled or not allowed_ids:
        raise HTTPException(
            status_code=403, detail="ZenKB is not enabled for this search space"
        )

    requested_revision = (payload.revision_id or "").strip() or None
    if (
        existing is not None
        and existing.parse_status == "ready"
        and (
            requested_revision is None
            or requested_revision == existing.source_revision_id
        )
    ):
        existing_collection = (existing.source_collection_id or "").lower()
        if existing_collection and existing_collection not in allowed_ids:
            raise HTTPException(
                status_code=403,
                detail="ZenKB document is outside the authorized search-space scope",
            )
        return await _open_response_with_position(session, existing, payload)

    try:
        metadata = await _resolve_zenkb_metadata(client, source_id, sorted(allowed_ids))
    except ZenKBError as exc:
        raise _zenkb_http_error(exc) from exc

    collection_id = str(metadata.get("collection_id") or "").strip().lower()
    if collection_id not in allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="ZenKB document is outside the authorized search-space scope",
        )
    revision = (
        metadata.get("revision_id")
        or metadata.get("current_revision_id")
        or requested_revision
        or (existing.source_revision_id if existing is not None else None)
    )
    if not revision:
        raise HTTPException(
            status_code=400, detail="ZenKB document revision_id is required"
        )
    revision = str(revision)[:128]
    if (
        existing is not None
        and existing.parse_status == "ready"
        and existing.source_revision_id == revision
    ):
        return await _open_response_with_position(session, existing, payload)

    media_type = (
        metadata.get("media_type")
        if isinstance(metadata.get("media_type"), str)
        else None
    )
    page_count = (
        metadata.get("page_count")
        if isinstance(metadata.get("page_count"), int)
        else None
    )
    metadata_fields: dict[str, Any] = {
        "document_id": source_id,
        "collection_id": collection_id,
    }
    for key in (
        "collection_title",
        "media_type",
        "tags",
        "page_count",
        "char_count",
        "source_kind",
    ):
        if metadata.get(key) is not None:
            metadata_fields[key] = metadata[key]
    if existing is not None:
        metadata_fields = {**(existing.item_metadata or {}), **metadata_fields}
    title = str(
        metadata.get("title") or (existing.title if existing else "ZenKB Document")
    )[:500]
    kind = _normalize_zenkb_kind(metadata.get("source_kind"), media_type, page_count)
    author = metadata.get("author") if isinstance(metadata.get("author"), str) else None

    if existing is None:
        existing = ReaderItem(
            search_space_id=payload.search_space_id,
            source_type="zenkb",
            source_id=source_id,
            source_collection_id=collection_id,
            source_revision_id=revision,
            title=title,
            author=author[:300] if author else None,
            kind=kind,
            format="zenkb_text",
            source_lang="auto",
            parse_status="parsing",
            parse_error=None,
            total_chapters=0,
            total_blocks=0,
            item_metadata=metadata_fields,
        )
        session.add(existing)
        await session.flush()
    else:
        existing.source_collection_id = collection_id
        existing.source_revision_id = revision
        existing.title = title
        existing.author = author[:300] if author else None
        existing.kind = kind
        existing.format = "zenkb_text"
        existing.parse_status = "parsing"
        existing.parse_error = None
        existing.item_metadata = metadata_fields

    try:
        parsed = await parse_zenkb_document(
            client,
            document_id=source_id,
            revision_id=revision,
            title=title,
            kind=kind,
            metadata=dict(existing.item_metadata or {}),
        )
        parsed.metadata = {
            **(existing.item_metadata or {}),
            **(parsed.metadata or {}),
        }
        await persist_parsed_book(session, existing, parsed)
    except Exception as exc:
        logger.exception("Failed to materialize ZenKB Reader document %s", source_id)
        await _mark_failed(session, existing, exc)
        return _open_response(existing)

    return await _open_response_with_position(session, existing, payload)


@router.post("/open", response_model=ReaderOpenResponse)
async def open_reader_item(
    payload: ReaderOpenRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Open (or materialize) a local document or scoped ZenKB document."""

    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    source_type = _normalize_open_source(payload.source_type)
    if source_type == "zenkb":
        return await _open_zenkb_document(payload, session)
    return await _open_local_document(payload, session)


def _source_filter_value(source_type: str | None, source: str | None) -> str | None:
    value = (source_type or source or "").strip().lower()
    if not value or value == "all":
        return None
    if value == "local":
        return "local"
    return value


async def _progress_for_items(
    session: AsyncSession, user_id: Any, item_ids: list[int]
) -> dict[int, ReadingProgress]:
    if not item_ids:
        return {}
    result = await session.execute(
        select(ReadingProgress).where(
            ReadingProgress.user_id == user_id,
            ReadingProgress.reader_item_id.in_(item_ids),
        )
    )
    progress_rows = result.scalars().all()
    return {progress.reader_item_id: progress for progress in progress_rows}


@router.get("/items", response_model=ReaderItemListResponse)
async def list_reader_items(
    search_space_id: int = Query(...),
    source_type: str | None = Query(default=None),
    source: str | None = Query(default=None),
    kind: str | None = Query(default=None),
    query: str | None = Query(default=None, max_length=200),
    recent: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session, user, search_space_id, Permission.DOCUMENTS_READ.value, _READ_MESSAGE
    )
    conditions = [ReaderItem.search_space_id == search_space_id]
    filter_value = _source_filter_value(source_type, source)
    if filter_value:
        if filter_value == "local":
            conditions.append(ReaderItem.source_type != "zenkb")
        else:
            conditions.append(ReaderItem.source_type == filter_value)
    normalized_kind = (kind or "").strip().lower()
    if normalized_kind and normalized_kind != "all":
        conditions.append(ReaderItem.kind == normalized_kind)
    normalized_query = (query or "").strip()
    if normalized_query:
        pattern = f"%{normalized_query}%"
        conditions.append(
            or_(ReaderItem.title.ilike(pattern), ReaderItem.author.ilike(pattern))
        )

    count_statement = select(func.count(ReaderItem.id)).where(*conditions)
    page_statement = select(ReaderItem).where(*conditions)
    if recent:
        progress_join = and_(
            ReadingProgress.reader_item_id == ReaderItem.id,
            ReadingProgress.user_id == user.id,
        )
        count_statement = count_statement.join(ReadingProgress, progress_join)
        page_statement = page_statement.join(ReadingProgress, progress_join).order_by(
            ReadingProgress.last_read_at.desc(), ReaderItem.id.desc()
        )
    else:
        page_statement = page_statement.order_by(
            ReaderItem.updated_at.desc(), ReaderItem.id.desc()
        )

    page_statement = page_statement.offset(offset).limit(limit)
    count_result = await session.execute(count_statement)
    total = int(count_result.scalar() or 0)
    result = await session.execute(page_statement)
    page_items = list(result.scalars().all())
    progress_by_item = await _progress_for_items(
        session, user.id, [item.id for item in page_items]
    )

    chapter_ids = [
        progress.last_chapter_id
        for progress in progress_by_item.values()
        if progress.last_chapter_id is not None
    ]
    chapter_titles: dict[int, str] = {}
    if chapter_ids:
        titles_result = await session.execute(
            select(ReaderChapter.id, ReaderChapter.title).where(
                ReaderChapter.id.in_(chapter_ids)
            )
        )
        for row in titles_result.all() or []:
            if hasattr(row, "id"):
                chapter_titles[row.id] = row.title
            else:
                chapter_titles[row[0]] = row[1]

    items: list[ReaderItemRead] = []
    for item in page_items:
        progress = progress_by_item.get(item.id)
        item_read = ReaderItemRead.model_validate(item)
        if progress is not None:
            item_read = item_read.model_copy(
                update={
                    "reading_progress_percent": progress.progress_percent,
                    "progress_percent": progress.progress_percent,
                    "last_chapter_id": progress.last_chapter_id,
                    "last_block_id": progress.last_block_id,
                    "last_chapter_title": chapter_titles.get(progress.last_chapter_id),
                    "last_read_at": progress.last_read_at,
                }
            )
        items.append(item_read)
    return ReaderItemListResponse(items=items, total=total)


@router.get("/items/{item_id}", response_model=ReaderItemRead)
async def get_reader_item(
    item_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    return ReaderItemRead.model_validate(item)


@router.delete("/items/{item_id}", response_model=ReaderDeleteResponse)
async def delete_reader_item(
    item_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_DELETE.value,
        _DELETE_MESSAGE,
    )
    await session.delete(item)
    await session.commit()
    return ReaderDeleteResponse(message="Reader item deleted", item_id=item_id)


async def _detect_zenkb_item_staleness(
    session: AsyncSession, item: ReaderItem
) -> tuple[bool, str | None]:
    """Best-effort staleness probe for TOC rendering; never fails the TOC."""

    if item.source_type != "zenkb" or not config.ZENKB_ENABLED:
        return False, None
    try:
        client = get_zenkb_client()
        if client is None:
            return False, None
        snapshot = await client.refresh_status()
        if not snapshot.ready or not snapshot.supports_documents_list:
            return False, None
        space_result = await session.execute(
            select(SearchSpace).where(SearchSpace.id == item.search_space_id)
        )
        space = space_result.scalars().first()
        if space is None:
            return False, None
        scope = resolve_space_zenkb_scope(
            zenkb_enabled=True,
            client_ready=True,
            space_collection_ids=space.zenkb_collection_ids,
            default_collection_ids=config.ZENKB_COLLECTION_IDS,
            authorized_collections=snapshot.collections,
        )
        if not scope.enabled or not scope.allowed_ids:
            return False, None
        return await check_zenkb_item_staleness(client, item, list(scope.allowed_ids))
    except Exception:
        logger.debug(
            "Non-fatal ZenKB staleness probe failed for reader item %s",
            item.id,
            exc_info=True,
        )
        return False, None


@router.get("/items/{item_id}/toc", response_model=ReaderTocResponse)
async def get_reader_toc(
    item_id: int,
    target_lang: str | None = Query(default=None),
    style: TranslationStyle = Query(default="standard"),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    result = await session.execute(
        select(ReaderChapter)
        .where(ReaderChapter.reader_item_id == item_id)
        .order_by(ReaderChapter.order_index, ReaderChapter.id)
    )
    chapters = list(result.scalars().all())
    translation_statuses: dict[int, str] = {}
    if target_lang:
        counts_result = await session.execute(
            select(
                ReaderBlock.chapter_id,
                func.count(ReaderBlock.id),
                func.count(BlockTranslation.id),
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
            .where(
                ReaderBlock.reader_item_id == item_id,
                ReaderBlock.translatable.is_(True),
            )
            .group_by(ReaderBlock.chapter_id)
        )
        for row in counts_result.all() or []:
            try:
                chapter_id_value, total_value, translated_value = (
                    row[0],
                    row[1],
                    row[2],
                )
            except (IndexError, KeyError, TypeError):
                chapter_id_value = getattr(row, "chapter_id", None)
                total_value = getattr(row, "total", None)
                translated_value = getattr(row, "translated", None)
            if chapter_id_value is None:
                continue
            total_count = int(total_value or 0)
            translated_count = int(translated_value or 0)
            if total_count > 0 and translated_count >= total_count:
                status = "done"
            elif translated_count > 0:
                status = "partial"
            else:
                status = "none"
            translation_statuses[int(chapter_id_value)] = status
    nodes: dict[int, ReaderChapterNode] = {}
    for chapter in chapters:
        node = ReaderChapterNode.model_validate(chapter)
        if target_lang:
            node.translation_status = translation_statuses.get(chapter.id, "none")
        nodes[chapter.id] = node
    roots: list[ReaderChapterNode] = []
    for chapter in chapters:
        node = nodes[chapter.id]
        parent = nodes.get(chapter.parent_id) if chapter.parent_id is not None else None
        if parent is not None:
            parent.children.append(node)
        else:
            roots.append(node)
    stale, latest_revision_id = await _detect_zenkb_item_staleness(session, item)
    return ReaderTocResponse(
        item_id=item_id,
        chapters=roots,
        total_chapters=len(chapters),
        stale=stale,
        latest_revision_id=latest_revision_id,
    )


@router.post("/items/{item_id}/sync", response_model=ReaderSyncResponse)
async def sync_reader_item(
    item_id: int,
    force: bool = Query(default=False),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Rebuild a ZenKB reader item while preserving unchanged translation work."""

    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    if item.source_type != "zenkb":
        raise HTTPException(
            status_code=400,
            detail="Only ZenKB reader items can be synchronized with a source revision",
        )
    if not config.ZENKB_ENABLED:
        raise HTTPException(status_code=503, detail="ZenKB is disabled")
    client = get_zenkb_client()
    if client is None:
        raise HTTPException(status_code=503, detail="ZenKB client is not initialized")
    try:
        snapshot = await client.refresh_status()
    except ZenKBError as exc:
        raise _zenkb_http_error(exc) from exc
    if not snapshot.ready:
        raise HTTPException(status_code=503, detail="ZenKB is not ready")
    if not snapshot.supports_documents_list:
        raise HTTPException(
            status_code=503,
            detail="ZenKB contract does not support document revision sync",
        )

    space_result = await session.execute(
        select(SearchSpace).where(SearchSpace.id == item.search_space_id)
    )
    space = space_result.scalars().first()
    if space is None:
        raise HTTPException(status_code=404, detail="Search space not found")
    scope = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=True,
        space_collection_ids=space.zenkb_collection_ids,
        default_collection_ids=config.ZENKB_COLLECTION_IDS,
        authorized_collections=snapshot.collections,
    )
    allowed_ids = [str(identifier).lower() for identifier in scope.allowed_ids]
    if not scope.enabled or not allowed_ids:
        raise HTTPException(
            status_code=403, detail="ZenKB is not enabled for this search space"
        )
    item_collection = (item.source_collection_id or "").strip().lower()
    if item_collection and item_collection not in allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="ZenKB document is outside the authorized search-space scope",
        )

    try:
        metadata = await _resolve_zenkb_metadata(
            client, item.source_id, sorted(allowed_ids)
        )
    except ZenKBError as exc:
        raise _zenkb_http_error(exc) from exc
    collection_id = str(metadata.get("collection_id") or "").strip().lower()
    if collection_id not in allowed_ids:
        raise HTTPException(
            status_code=403,
            detail="ZenKB document is outside the authorized search-space scope",
        )
    latest_raw = (
        metadata.get("revision_id")
        or metadata.get("current_revision_id")
        or metadata.get("latest_revision_id")
    )
    latest_revision_id = str(latest_raw).strip()[:128] if latest_raw else ""
    if not latest_revision_id:
        raise HTTPException(
            status_code=400, detail="ZenKB document revision_id is required"
        )
    if not force and latest_revision_id == item.source_revision_id:
        return ReaderSyncResponse(
            item_id=item.id,
            synced=False,
            source_revision_id=item.source_revision_id,
            latest_revision_id=latest_revision_id,
            inherited_translations=0,
            preserved_user_edits=0,
            total_chapters=item.total_chapters,
            total_blocks=item.total_blocks,
        )

    active_job_result = await session.execute(
        select(TranslationJob).where(
            TranslationJob.reader_item_id == item.id,
            TranslationJob.status.in_(("queued", "running", "paused")),
        )
    )
    active_job = active_job_result.scalars().first()
    if active_job is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Cannot synchronize revision while a translation job is active; "
                    "cancel the active job first"
                ),
                "job_id": active_job.id,
            },
        )

    metadata_fields: dict[str, Any] = {
        **(item.item_metadata or {}),
        "document_id": item.source_id,
        "collection_id": collection_id,
        "source_revision_id": latest_revision_id,
    }
    for key in (
        "collection_title",
        "media_type",
        "tags",
        "page_count",
        "char_count",
        "source_kind",
    ):
        if metadata.get(key) is not None:
            metadata_fields[key] = metadata[key]
    title = str(metadata.get("title") or item.title or "ZenKB Document")[:500]
    author_value = metadata.get("author")
    author = author_value[:300] if isinstance(author_value, str) else item.author
    kind = _normalize_zenkb_kind(
        metadata.get("source_kind"),
        metadata.get("media_type")
        if isinstance(metadata.get("media_type"), str)
        else None,
        metadata.get("page_count")
        if isinstance(metadata.get("page_count"), int)
        else None,
    )
    try:
        parsed = await parse_zenkb_document(
            client,
            document_id=item.source_id,
            revision_id=latest_revision_id,
            title=title,
            kind=kind,
            author=author,
            metadata=dict(metadata_fields),
        )
        parsed.metadata = {
            **metadata_fields,
            **(parsed.metadata or {}),
        }
        stats = await sync_reader_item_revision(
            session, item, parsed, latest_revision_id
        )
    except ZenKBError as exc:
        raise _zenkb_http_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to sync Reader item %s", item_id)
        raise HTTPException(
            status_code=500, detail="Failed to synchronize reader item"
        ) from exc
    return ReaderSyncResponse(
        item_id=item.id,
        synced=True,
        source_revision_id=item.source_revision_id,
        latest_revision_id=latest_revision_id,
        **stats,
    )


@router.get(
    "/items/{item_id}/chapters/{chapter_id}/blocks",
    response_model=ReaderChapterBlocksResponse,
)
async def get_reader_chapter_blocks(
    item_id: int,
    chapter_id: int,
    target_lang: str | None = Query(default=None),
    style: TranslationStyle = Query(default="standard"),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    chapters_result = await session.execute(
        select(ReaderChapter)
        .where(ReaderChapter.reader_item_id == item_id)
        .order_by(ReaderChapter.order_index, ReaderChapter.id)
    )
    chapters = list(chapters_result.scalars().all())
    chapter_index = next(
        (index for index, chapter in enumerate(chapters) if chapter.id == chapter_id),
        None,
    )
    if chapter_index is None:
        raise HTTPException(status_code=404, detail="Reader chapter not found")
    chapter = chapters[chapter_index]
    blocks_result = await session.execute(
        select(ReaderBlock)
        .where(ReaderBlock.chapter_id == chapter_id)
        .order_by(ReaderBlock.order_index, ReaderBlock.id)
    )
    raw_blocks = list(blocks_result.scalars().all())
    blocks = [ReaderBlockRead.model_validate(block) for block in raw_blocks]
    if target_lang and raw_blocks:
        translations_result = await session.execute(
            select(BlockTranslation).where(
                BlockTranslation.block_id.in_([block.id for block in raw_blocks]),
                BlockTranslation.target_lang == target_lang,
                BlockTranslation.style == style,
            )
        )
        translations = {
            translation.block_id: translation
            for translation in translations_result.scalars().all()
        }
        for block_read in blocks:
            translation = translations.get(block_read.id)
            if (
                translation is not None
                and getattr(translation, "content_hash", None)
                == block_read.content_hash
            ):
                block_read.translation = BlockTranslationRead.model_validate(
                    translation
                )
    previous_chapter = chapters[chapter_index - 1] if chapter_index > 0 else None
    next_chapter = (
        chapters[chapter_index + 1] if chapter_index + 1 < len(chapters) else None
    )
    return ReaderChapterBlocksResponse(
        item_id=item_id,
        chapter_id=chapter.id,
        chapter_title=chapter.title,
        blocks=blocks,
        prev_chapter_id=previous_chapter.id if previous_chapter else None,
        next_chapter_id=next_chapter.id if next_chapter else None,
        prev_chapter_title=previous_chapter.title if previous_chapter else None,
        next_chapter_title=next_chapter.title if next_chapter else None,
    )


async def _load_progress(
    session: AsyncSession, user_id: Any, item_id: int
) -> ReadingProgress | None:
    result = await session.execute(
        select(ReadingProgress).where(
            ReadingProgress.user_id == user_id,
            ReadingProgress.reader_item_id == item_id,
        )
    )
    return result.scalars().first()


@router.get("/items/{item_id}/progress", response_model=ReadingProgressRead)
async def get_reading_progress(
    item_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    progress = await _load_progress(session, user.id, item_id)
    if progress is None:
        return ReadingProgressRead(reader_item_id=item_id)
    return ReadingProgressRead.model_validate(progress)


@router.put("/items/{item_id}/progress", response_model=ReadingProgressRead)
async def save_reading_progress(
    item_id: int,
    payload: ReadingProgressUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await _load_item(session, item_id)
    await check_permission(
        session,
        user,
        item.search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    progress = await _load_progress(session, user.id, item_id)
    if progress is None:
        progress = ReadingProgress(
            user_id=user.id,
            reader_item_id=item_id,
            progress_percent=0.0,
            bookmarks=[],
            view_prefs={},
        )
        session.add(progress)
    fields = payload.model_fields_set
    if "last_chapter_id" in fields and payload.last_chapter_id is not None:
        chapter_check = await session.execute(
            select(ReaderChapter).where(
                ReaderChapter.id == payload.last_chapter_id,
                ReaderChapter.reader_item_id == item_id,
            )
        )
        if chapter_check.scalars().first() is None:
            raise HTTPException(
                status_code=400,
                detail="last_chapter_id does not belong to this reader item",
            )
    if "last_block_id" in fields and payload.last_block_id is not None:
        block_check = await session.execute(
            select(ReaderBlock).where(
                ReaderBlock.id == payload.last_block_id,
                ReaderBlock.reader_item_id == item_id,
            )
        )
        block_row = block_check.scalars().first()
        if block_row is None:
            raise HTTPException(
                status_code=400,
                detail="last_block_id does not belong to this reader item",
            )
        if (
            "last_chapter_id" in fields
            and payload.last_chapter_id is not None
            and getattr(block_row, "chapter_id", None) != payload.last_chapter_id
        ):
            raise HTTPException(
                status_code=400,
                detail="last_block_id does not belong to last_chapter_id",
            )
    if "last_chapter_id" in fields:
        progress.last_chapter_id = payload.last_chapter_id
    if "last_block_id" in fields:
        progress.last_block_id = payload.last_block_id
    if "progress_percent" in fields and payload.progress_percent is not None:
        progress.progress_percent = float(payload.progress_percent)
    if "bookmarks" in fields and payload.bookmarks is not None:
        progress.bookmarks = [dict(bookmark) for bookmark in payload.bookmarks]
    if "view_prefs" in fields and payload.view_prefs is not None:
        progress.view_prefs = dict(payload.view_prefs)
    progress.last_read_at = datetime.now(UTC)
    await session.commit()
    return ReadingProgressRead.model_validate(progress)


def _render_parsed_book_markdown(parsed: Any) -> str:
    sections: list[str] = []
    for chapter in getattr(parsed, "chapters", None) or []:
        chapter_title = str(getattr(chapter, "title", "") or "").strip()
        level = max(1, min(6, int(getattr(chapter, "level", 1) or 1)))
        if chapter_title:
            sections.append(f"{'#' * level} {chapter_title}")
        for block in getattr(chapter, "blocks", None) or []:
            text = str(getattr(block, "source_text", "") or "").strip()
            if text:
                sections.append(text)
    return "\n\n".join(sections)


def _markdown_index_filename(title: str) -> str:
    safe_stem = (
        "".join(
            ch if ch.isalnum() or ch in ("-", "_", " ") else "_"
            for ch in (title or "web_article")
        ).strip()[:80]
        or "web_article"
    )
    return f"{safe_stem}.md"


async def _record_reader_index_state(
    session: AsyncSession, item: ReaderItem, result: dict
) -> dict:
    metadata = dict(item.item_metadata or {})
    metadata["knowledge_index"] = {
        "status": result.get("status"),
        "request_id": result.get("request_id"),
        "detail": result.get("detail"),
    }
    item.item_metadata = metadata
    await session.commit()
    return result


async def _index_reader_content(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    item: ReaderItem,
    *,
    filename: str,
    content: bytes,
    search_space_id: int,
    user_id: Any,
) -> dict:
    if not content:
        return {"filename": filename, "status": "skipped"}
    if config.is_local:
        from app.services.file_import_dispatch import queue_file_import

        result = await queue_file_import(
            session,
            dispatcher,
            filename=filename,
            content=content,
            search_space_id=search_space_id,
            user_id=str(user_id),
        )
    else:
        await session.commit()
        suffix = Path(filename).suffix or ".bin"
        descriptor, index_path = tempfile.mkstemp(suffix=suffix)
        os.close(descriptor)
        Path(index_path).write_bytes(content)
        delivery_id = str(uuid4())
        try:
            await dispatcher.submit(
                "process_file_upload",
                (index_path, filename, search_space_id, str(user_id)),
                {},
                task_id=delivery_id,
            )
        except Exception as exc:
            Path(index_path).unlink(missing_ok=True)
            logger.warning(
                "Knowledge-base indexing could not be queued for %s (%s)",
                filename,
                type(exc).__name__,
            )
            result = {
                "filename": filename,
                "status": "retry",
                "detail": "Task dispatch failed; retry is safe",
            }
        else:
            result = {
                "filename": filename,
                "status": "accepted",
                "task_id": delivery_id,
            }
    return await _record_reader_index_state(session, item, result)


@router.post(
    "/import/file",
    dependencies=[Depends(file_write_guard)],
    response_model=ReaderOpenResponse,
)
async def import_reader_file(
    file: UploadFile = File(...),
    search_space_id: int = Form(...),
    also_index_to_kb: bool = Form(default=False),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.DOCUMENTS_CREATE.value,
        _CREATE_MESSAGE,
    )
    filename = Path(file.filename or "").name
    extension = Path(filename).suffix.lower()
    if not filename or extension not in SUPPORTED_FILE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Allowed: EPUB, PDF, Markdown, TXT",
        )
    max_bytes = config.READER_MAX_UPLOAD_MB * 1024 * 1024
    temp_path: str | None = None
    try:
        descriptor, temp_path = tempfile.mkstemp(suffix=extension)
        os.close(descriptor)
        size = 0
        hasher = hashlib.sha256()
        with open(temp_path, "wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {config.READER_MAX_UPLOAD_MB}MB upload limit",
                    )
                hasher.update(chunk)
                output.write(chunk)

        source_id = hasher.hexdigest()
        existing = await _find_reader_item(
            session, search_space_id, "uploaded_book", source_id
        )
        base_metadata = {
            "original_filename": filename,
            "file_size": size,
            "also_index_to_kb": bool(also_index_to_kb),
        }
        if existing is not None and existing.parse_status == "ready":
            if also_index_to_kb:
                await _index_reader_content(
                    session,
                    dispatcher,
                    existing,
                    filename=filename,
                    content=Path(temp_path).read_bytes(),
                    search_space_id=search_space_id,
                    user_id=user.id,
                )
            return _open_response(existing)

        format_value = normalize_format_hint(extension)
        if existing is None:
            existing = ReaderItem(
                search_space_id=search_space_id,
                source_type="uploaded_book",
                source_id=source_id,
                source_revision_id=source_id[:128],
                title=Path(filename).stem[:500] or "Untitled",
                kind="book" if format_value in {"epub", "pdf"} else "article",
                format=format_value,
                source_lang="auto",
                parse_status="parsing",
                parse_error=None,
                total_chapters=0,
                total_blocks=0,
                item_metadata=base_metadata,
            )
            session.add(existing)
            await session.flush()
        else:
            existing.parse_status = "parsing"
            existing.parse_error = None
            existing.item_metadata = {**(existing.item_metadata or {}), **base_metadata}
        if size > config.READER_ASYNC_PARSE_THRESHOLD_BYTES:
            await session.commit()
            if config.is_local:
                from app.infrastructure.tasks.namespace import runtime_task_namespace
                from app.services.local_document_write import current_instance_id

                namespace = runtime_task_namespace()
                local_id = await current_instance_id(session)
                if local_id != namespace.instance_id:
                    raise RuntimeError("Reader session belongs to another instance")
                request_id = str(uuid4())
                relative_path = f"reader-imports/{request_id}{extension}"
                reader_root = (namespace.file_root / "reader-imports").resolve()
                staged = (namespace.file_root / relative_path).resolve()
                if not staged.is_relative_to(reader_root):
                    raise RuntimeError("Invalid Reader staging path")
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(temp_path, staged)
                state = {
                    "instance_id": local_id,
                    "request_id": request_id,
                    "staged_path": relative_path,
                    "status": "dispatched",
                }
                existing.item_metadata = {
                    **(existing.item_metadata or {}),
                    "_local_parse": state,
                }
                from functools import partial

                from app.infrastructure.tasks.local_dispatcher import (
                    LocalTaskDispatcher,
                )

                local_queue = isinstance(dispatcher, LocalTaskDispatcher)
                if not local_queue:
                    await session.commit()
                try:
                    submit = (
                        partial(dispatcher.enqueue, session)
                        if local_queue
                        else dispatcher.submit
                    )
                    await submit(
                        "parse_reader_item_task",
                        (existing.id, relative_path, format_value),
                        {"instance_id": local_id, "request_id": request_id},
                        task_id=str(uuid4()),
                    )
                    if local_queue:
                        await session.commit()
                except Exception as exc:
                    logger.warning(
                        "Unable to enqueue Reader parse for item %s (%s)",
                        existing.id,
                        type(exc).__name__,
                    )
                    staged.unlink(missing_ok=True)
                    existing.parse_status = "failed"
                    existing.parse_error = "Reader parse queue is unavailable"
                    existing.item_metadata = {
                        **(existing.item_metadata or {}),
                        "_local_parse": {**state, "status": "dispatch_failed"},
                    }
                    await session.commit()
                    raise HTTPException(
                        status_code=503, detail="Reader parse queue is unavailable"
                    ) from None
                if also_index_to_kb:
                    await _index_reader_content(
                        session,
                        dispatcher,
                        existing,
                        filename=filename,
                        content=Path(temp_path).read_bytes(),
                        search_space_id=search_space_id,
                        user_id=user.id,
                    )
                return _open_response(existing)

            owned_path = temp_path
            index_content = Path(owned_path).read_bytes() if also_index_to_kb else b""
            try:
                await dispatcher.submit(
                    "parse_reader_item_task",
                    (existing.id, owned_path, format_value),
                    {},
                    task_id=str(uuid4()),
                )
            except Exception as exc:
                logger.warning(
                    "Unable to enqueue Reader parse for item %s (%s)",
                    existing.id,
                    type(exc).__name__,
                )
                Path(owned_path).unlink(missing_ok=True)
                existing.parse_status = "failed"
                existing.parse_error = "Reader parse queue is unavailable"
                await session.commit()
                raise HTTPException(
                    status_code=503, detail="Reader parse queue is unavailable"
                ) from None
            temp_path = None
            if also_index_to_kb:
                await _index_reader_content(
                    session,
                    dispatcher,
                    existing,
                    filename=filename,
                    content=index_content,
                    search_space_id=search_space_id,
                    user_id=user.id,
                )
            return _open_response(existing)

        try:
            parsed = parse_uploaded_file(
                temp_path, format_value, title=Path(filename).stem or None
            )
            parsed.metadata = {
                **(existing.item_metadata or {}),
                **(parsed.metadata or {}),
                **base_metadata,
            }
            await persist_parsed_book(session, existing, parsed)
        except Exception as exc:
            logger.exception("Failed to parse uploaded Reader file %s", filename)
            await _mark_failed(session, existing, exc)
        else:
            if also_index_to_kb:
                await _index_reader_content(
                    session,
                    dispatcher,
                    existing,
                    filename=filename,
                    content=Path(temp_path).read_bytes(),
                    search_space_id=search_space_id,
                    user_id=user.id,
                )
        return _open_response(existing)
    finally:
        with suppress(Exception):
            await file.close()
        if temp_path:
            Path(temp_path).unlink(missing_ok=True)


@router.post("/import/url", response_model=ReaderOpenResponse)
async def import_reader_url(
    payload: ReaderImportUrlRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
    dispatcher: TaskDispatcher = Depends(get_task_dispatcher),
):
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_CREATE.value,
        _CREATE_MESSAGE,
    )
    url = payload.url.strip()
    try:
        _validate_public_http_url(url)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    source_id = hashlib.sha256(url.encode("utf-8")).hexdigest()
    existing = await _find_reader_item(
        session, payload.search_space_id, "web_url", source_id
    )
    if existing is not None and existing.parse_status == "ready":
        return _open_response(existing)

    try:
        parsed = await parse_web_article(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to fetch web article %s", url)
        raise HTTPException(
            status_code=502, detail="Unable to fetch the web article"
        ) from exc

    base_metadata = {
        "source_url": (parsed.metadata or {}).get("source_url") or url,
        "also_index_to_kb": bool(payload.also_index_to_kb),
    }
    if existing is None:
        existing = ReaderItem(
            search_space_id=payload.search_space_id,
            source_type="web_url",
            source_id=source_id,
            source_revision_id=source_id[:128],
            title=str(parsed.title or "Web Article")[:500],
            author=parsed.author[:300] if parsed.author else None,
            kind="article",
            format=parsed.format or "html",
            source_lang=parsed.source_lang or "auto",
            parse_status="parsing",
            parse_error=None,
            total_chapters=0,
            total_blocks=0,
            item_metadata=base_metadata,
        )
        session.add(existing)
        await session.flush()
    else:
        existing.parse_status = "parsing"
        existing.parse_error = None
        existing.item_metadata = {**(existing.item_metadata or {}), **base_metadata}
    try:
        parsed.metadata = {
            **(existing.item_metadata or {}),
            **(parsed.metadata or {}),
            **base_metadata,
        }
        await persist_parsed_book(session, existing, parsed)
        if payload.also_index_to_kb:
            markdown = _render_parsed_book_markdown(parsed)
            await _index_reader_content(
                session,
                dispatcher,
                existing,
                filename=_markdown_index_filename(existing.title),
                content=markdown.encode("utf-8"),
                search_space_id=payload.search_space_id,
                user_id=user.id,
            )
    except Exception as exc:
        logger.exception("Failed to persist web article %s", url)
        await _mark_failed(session, existing, exc)
    return _open_response(existing)


# ---------------------------------------------------------------------------
# Reader Highlight Annotations & Citation Resolve (v0.7.0 M1)
# ---------------------------------------------------------------------------


@router.get("/annotations", response_model=ReaderAnnotationListResponse)
async def get_space_annotations(
    search_space_id: int = Query(..., ge=1),
    reader_item_id: int | None = Query(default=None, ge=1),
    kind: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    q: str | None = Query(default=None),
    include_orphaned: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    items, total = await list_space_annotations(
        session,
        search_space_id=search_space_id,
        reader_item_id=reader_item_id,
        kind=kind,
        tag=tag,
        q=q,
        include_orphaned=include_orphaned,
        limit=limit,
        offset=offset,
    )
    return ReaderAnnotationListResponse(
        items=[ReaderAnnotationRead.model_validate(item) for item in items],
        total=total,
    )


@router.get("/items/{item_id}/annotations", response_model=ReaderAnnotationListResponse)
async def get_item_annotations(
    item_id: int,
    chapter_id: int | None = Query(default=None, ge=1),
    kind: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    q: str | None = Query(default=None),
    include_orphaned: bool = Query(default=True),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await session.get(ReaderItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Reader item not found")
    await check_permission(
        session,
        user,
        int(item.search_space_id),
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    items, total = await list_item_annotations(
        session,
        item_id=item_id,
        chapter_id=chapter_id,
        kind=kind,
        tag=tag,
        q=q,
        include_orphaned=include_orphaned,
    )
    return ReaderAnnotationListResponse(
        items=[ReaderAnnotationRead.model_validate(item) for item in items],
        total=total,
    )


@router.post(
    "/items/{item_id}/annotations",
    response_model=ReaderAnnotationRead,
    status_code=201,
)
async def create_item_annotation(
    item_id: int,
    payload: ReaderAnnotationCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    item = await session.get(ReaderItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Reader item not found")
    await check_permission(
        session,
        user,
        int(item.search_space_id),
        Permission.DOCUMENTS_CREATE.value,
        _CREATE_MESSAGE,
    )
    try:
        annotation = await create_annotation(
            session,
            item=item,
            user_id=user.id,
            block_id=payload.block_id,
            target_side=payload.target_side,
            target_lang=payload.target_lang,
            translation_style=payload.translation_style,
            quote_text=payload.quote_text,
            start_offset=payload.start_offset,
            end_offset=payload.end_offset,
            color=payload.color,
            kind=payload.kind,
            note_text=payload.note_text,
            tags=payload.tags,
        )
    except AnnotationValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    hydrated = await hydrate_annotation_dicts(session, [annotation])
    return ReaderAnnotationRead.model_validate(hydrated[0])


@router.patch(
    "/annotations/{annotation_id}",
    response_model=ReaderAnnotationRead,
)
async def patch_reader_annotation(
    annotation_id: int,
    payload: ReaderAnnotationUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    annotation = await session.get(ReaderAnnotation, annotation_id)
    if annotation is None:
        raise HTTPException(status_code=404, detail="Reader annotation not found")
    await check_permission(
        session,
        user,
        int(annotation.search_space_id),
        Permission.DOCUMENTS_UPDATE.value,
        "You don't have permission to update annotations in this search space",
    )
    if not await can_manage_annotation(session, user, annotation):
        raise HTTPException(
            status_code=403,
            detail="Only the annotation creator or a space manager can edit it",
        )
    try:
        updated = await update_annotation(
            session,
            annotation=annotation,
            color=payload.color,
            kind=payload.kind,
            note_text=payload.note_text,
            tags=payload.tags,
            quote_text=payload.quote_text,
        )
    except AnnotationValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    hydrated = await hydrate_annotation_dicts(session, [updated])
    return ReaderAnnotationRead.model_validate(hydrated[0])


@router.delete("/annotations/{annotation_id}", status_code=204)
async def remove_reader_annotation(
    annotation_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    annotation = await session.get(ReaderAnnotation, annotation_id)
    if annotation is None:
        raise HTTPException(status_code=404, detail="Reader annotation not found")
    await check_permission(
        session,
        user,
        int(annotation.search_space_id),
        Permission.DOCUMENTS_DELETE.value,
        "You don't have permission to delete annotations in this search space",
    )
    if not await can_manage_annotation(session, user, annotation):
        raise HTTPException(
            status_code=403,
            detail="Only the annotation creator or a space manager can delete it",
        )
    await delete_annotation(session, annotation)
    return None


@router.get("/citations/resolve", response_model=ReaderCitationResolveResponse)
async def resolve_reader_citation_endpoint(
    search_space_id: int = Query(..., ge=1),
    reader_item_id: int = Query(..., ge=1),
    block_id: int | None = Query(default=None, ge=1),
    annotation_id: int | None = Query(default=None, ge=1),
    target_lang: str | None = Query(default=None),
    translation_style: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        search_space_id,
        Permission.DOCUMENTS_READ.value,
        _READ_MESSAGE,
    )
    try:
        resolved = await resolve_reader_citation(
            session,
            search_space_id=search_space_id,
            reader_item_id=reader_item_id,
            block_id=block_id,
            annotation_id=annotation_id,
            target_lang=target_lang,
            translation_style=translation_style,
        )
    except AnnotationValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AnnotationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ReaderCitationResolveResponse.model_validate(resolved)
