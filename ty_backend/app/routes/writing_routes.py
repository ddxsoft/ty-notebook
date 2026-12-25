"""M1 REST surface for the book writing studio: /api/v1/books/*."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import config
from app.db import (
    Book,
    BookChapter,
    BookChapterSnapshot,
    Permission,
    User,
    get_async_session,
)
from app.schemas.writing import (
    BibleGraphResponse,
    BibleTimelineResponse,
    BookCitationAuditResponse,
    BookCreate,
    BookEntityCreate,
    BookEntityRead,
    BookEntityUpdate,
    BookListResponse,
    BookPublishToReaderRequest,
    BookPublishToReaderResponse,
    BookRead,
    BookSourceCreate,
    BookSourceRead,
    BookSourceUpdate,
    BookTemplateRead,
    BookUpdate,
    ChapterCreate,
    ChapterOutlineItem,
    ChapterRead,
    ChapterReorderRequest,
    ChapterUpdate,
    ChatToBookDraftRequest,
    ChatToBookDraftResponse,
    ChatToBookSourcesRequest,
    FromResearchApplyRequest,
    FromResearchApplyResponse,
    FromResearchPreviewRequest,
    FromResearchPreviewResponse,
    MergedGlossaryTermRead,
    ProposalApplyRequest,
    ProposalApplyResponse,
    ProposalListResponse,
    ProposalRead,
    ProposalRejectRequest,
    SnapshotCreate,
    SnapshotDiffResponse,
    SnapshotRead,
    SnapshotRestoreResponse,
    WritingStatusResponse,
)
from app.services.writing.book_service import (
    OutlineValidationError,
    VersionConflictError,
    create_book_with_optional_template,
    create_chapter,
    delete_chapter,
    reorder_chapters,
    update_chapter,
)
from app.services.writing.entity_service import (
    DuplicateEntityError,
    build_bible_graph,
    build_bible_timeline,
    create_entity,
    delete_entity,
    list_entities,
    list_merged_glossary,
    update_entity,
)
from app.services.writing.exporter.citation_resolver import audit_book_citations
from app.services.writing.exporter.export_service import (
    list_available_export_formats,
)
from app.services.writing.exporter.models import ExportOptions
from app.services.writing.exporter.templates import normalize_export_preset
from app.services.writing.proposal_service import (
    ProposalConflictError,
    ProposalNotFoundError,
    ProposalStateError,
    apply_proposal,
    list_proposals,
    reject_proposal,
)
from app.services.writing.reader_publish_service import (
    ReaderDisabledError,
    publish_book_to_reader,
)
from app.services.writing.research_import_service import (
    apply_book_from_research,
    create_draft_chapter_from_chat,
    import_chat_sources,
    preview_book_from_research,
)
from app.services.writing.snapshot_service import (
    build_line_diff,
    create_chapter_snapshot,
    restore_chapter_from_snapshot,
)
from app.services.writing.source_service import (
    SourceNotFoundError,
    SourceValidationError,
    create_source,
    delete_source,
    list_sources,
    update_source,
)
from app.services.writing.templates import get_book_template, list_book_templates
from app.users import current_active_user
from app.utils.rbac import check_permission

_READ_MESSAGE = "You don't have permission to read this book"
_CREATE_MESSAGE = "You don't have permission to create books in this search space"
_UPDATE_MESSAGE = "You don't have permission to edit this book"
_DELETE_MESSAGE = "You don't have permission to delete this book"


async def _require_writing_enabled() -> None:
    if not config.WRITING_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing is disabled")


async def _require_reader_enabled() -> None:
    if not config.READER_ENABLED:
        raise HTTPException(status_code=503, detail="Reader is disabled")


router = APIRouter(prefix="/books", tags=["books"])
writing_router = router


async def _load_book(session: AsyncSession, book_id: int) -> Book:
    result = await session.execute(select(Book).where(Book.id == book_id))
    book = result.scalar_one_or_none()
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


async def _load_chapter(
    session: AsyncSession, book: Book, chapter_id: int
) -> BookChapter:
    result = await session.execute(
        select(BookChapter).where(
            BookChapter.id == chapter_id,
            BookChapter.book_id == book.id,
        )
    )
    chapter = result.scalar_one_or_none()
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    return chapter


async def _load_book_with_permission(
    session: AsyncSession,
    user: User,
    book_id: int,
    permission: Permission,
    message: str,
) -> Book:
    book = await _load_book(session, book_id)
    await check_permission(
        session,
        user,
        book.search_space_id,
        permission.value,
        message,
    )
    return book


async def _load_chapters(session: AsyncSession, book: Book) -> list[BookChapter]:
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book.id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    return list(result.scalars().all())


def _build_outline_tree(chapters: list[BookChapter]) -> list[ChapterOutlineItem]:
    ordered = sorted(
        chapters,
        key=lambda chapter: (chapter.order_index or 0, chapter.id or 0),
    )
    items = {
        chapter.id: ChapterOutlineItem.model_validate(chapter) for chapter in ordered
    }
    roots: list[ChapterOutlineItem] = []
    for chapter in ordered:
        item = items[chapter.id]
        parent = items.get(chapter.parent_id) if chapter.parent_id else None
        if parent is None:
            roots.append(item)
        else:
            parent.children.append(item)
    return roots


def _conflict_error(exc: VersionConflictError) -> HTTPException:
    updated_at = exc.current_updated_at
    return HTTPException(
        status_code=409,
        detail={
            "message": str(exc),
            "current_version": exc.current_version,
            "current_updated_at": (
                updated_at.isoformat()
                if isinstance(updated_at, datetime)
                else updated_at
            ),
        },
    )


def _validation_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc) or "Invalid request")


def _template_read(spec) -> BookTemplateRead:
    return BookTemplateRead(
        key=spec.key,
        name=spec.name,
        description=spec.description,
        style_guide=spec.style_guide,
        enabled_entity_types=list(spec.enabled_entity_types),
        default_target_word_count=spec.default_target_word_count,
        initial_chapters=[_seed_to_dict(node) for node in spec.initial_chapters],
    )


def _seed_to_dict(node: dict[str, Any]) -> dict[str, Any]:
    data = {key: value for key, value in node.items() if key != "children"}
    data["children"] = [_seed_to_dict(child) for child in node.get("children") or ()]
    return data


@router.get("/status", response_model=WritingStatusResponse)
async def get_writing_status(
    user: User = Depends(current_active_user),
):
    """Always readable so the frontend can render a graceful degraded state."""
    enabled = bool(config.WRITING_ENABLED)
    return WritingStatusResponse(
        enabled=enabled,
        ai_enabled=enabled and bool(config.WRITING_AI_ENABLED),
        export_enabled=enabled and bool(config.WRITING_EXPORT_ENABLED),
        writing_model=config.LLM_WRITING_MODEL or config.LLM_MODEL or "",
        temperature=float(config.WRITING_TEMPERATURE),
        max_snapshots_per_chapter=int(config.WRITING_MAX_SNAPSHOTS_PER_CHAPTER),
        export_formats=list_available_export_formats() if enabled else [],
    )


@router.get(
    "/templates",
    response_model=list[BookTemplateRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book_templates(
    user: User = Depends(current_active_user),
):
    return [_template_read(spec) for spec in list_book_templates()]


@router.get(
    "",
    response_model=BookListResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_books(
    search_space_id: int = Query(..., ge=1),
    book_type: str | None = Query(default=None),
    query: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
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
    filters = [Book.search_space_id == search_space_id]
    if book_type:
        try:
            filters.append(Book.book_type == get_book_template(book_type).key)
        except ValueError as exc:
            raise _validation_error(exc) from exc
    if query:
        filters.append(Book.title.ilike(f"%{query.strip()}%"))

    total = (
        await session.execute(
            select(func.count()).select_from(select(Book.id).where(*filters).subquery())
        )
    ).scalar() or 0
    result = await session.execute(
        select(Book)
        .where(*filters)
        .order_by(Book.updated_at.desc(), Book.id.desc())
        .offset(offset)
        .limit(limit)
    )
    books = list(result.scalars().all())
    return BookListResponse(
        items=[BookRead.model_validate(book) for book in books],
        total=int(total),
    )


@router.post(
    "",
    response_model=BookRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_book(
    payload: BookCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_CREATE.value,
        _CREATE_MESSAGE,
    )
    data = payload.model_dump(exclude_unset=False)
    data.pop("search_space_id", None)
    try:
        book = await create_book_with_optional_template(
            session,
            search_space_id=payload.search_space_id,
            user_id=user.id,
            payload=data,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BookRead.model_validate(book)


@router.get(
    "/{book_id}",
    response_model=BookRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book(
    book_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    return BookRead.model_validate(book)


@router.put(
    "/{book_id}",
    response_model=BookRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def update_book(
    book_id: int,
    payload: BookUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    data = payload.model_dump(exclude_unset=True)
    if "title" in data:
        title = str(data.pop("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="Book title must not be empty")
        book.title = title
    if "cover_config" in data and isinstance(data["cover_config"], dict):
        cover_cfg = dict(data["cover_config"])
        if "export_preset" in cover_cfg and cover_cfg["export_preset"] is not None:
            try:
                cover_cfg["export_preset"] = normalize_export_preset(
                    cover_cfg["export_preset"],
                    strict=True,
                    book_type=str(data.get("book_type") or book.book_type),
                )
            except ValueError as exc:
                raise _validation_error(exc) from exc
        data["cover_config"] = cover_cfg
    for field in (
        "subtitle",
        "author",
        "book_type",
        "language",
        "status",
        "description",
        "target_audience",
        "target_word_count",
        "style_guide",
        "source_scope",
        "cover_config",
    ):
        if field in data:
            setattr(book, field, data[field])
    book.updated_at = datetime.now(UTC)
    await session.commit()
    return BookRead.model_validate(book)


@router.delete(
    "/{book_id}",
    dependencies=[Depends(_require_writing_enabled)],
)
async def delete_book(
    book_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_DELETE, _DELETE_MESSAGE
    )
    await session.delete(book)
    await session.commit()
    return {"message": "Book deleted", "book_id": book_id}


@router.get(
    "/{book_id}/chapters",
    response_model=list[ChapterOutlineItem],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_chapters(
    book_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    return _build_outline_tree(await _load_chapters(session, book))


@router.post(
    "/{book_id}/chapters",
    response_model=ChapterRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_book_chapter(
    book_id: int,
    payload: ChapterCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        chapter = await create_chapter(session, book, payload.model_dump())
    except (OutlineValidationError, ValueError) as exc:
        raise _validation_error(exc) from exc
    return ChapterRead.model_validate(chapter)


@router.put(
    "/{book_id}/chapters/reorder",
    response_model=list[ChapterOutlineItem],
    dependencies=[Depends(_require_writing_enabled)],
)
async def reorder_book_chapters(
    book_id: int,
    payload: ChapterReorderRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        chapters = await reorder_chapters(
            session,
            book,
            [item.model_dump() for item in payload.items],
        )
    except OutlineValidationError as exc:
        raise _validation_error(exc) from exc
    return _build_outline_tree(chapters)


@router.get(
    "/{book_id}/chapters/{chapter_id}",
    response_model=ChapterRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book_chapter(
    book_id: int,
    chapter_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    return ChapterRead.model_validate(chapter)


@router.put(
    "/{book_id}/chapters/{chapter_id}",
    response_model=ChapterRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def update_book_chapter(
    book_id: int,
    chapter_id: int,
    payload: ChapterUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    try:
        chapter = await update_chapter(
            session,
            book,
            chapter,
            payload.model_dump(exclude_unset=True),
            user_id=user.id,
        )
    except VersionConflictError as exc:
        raise _conflict_error(exc) from exc
    except (OutlineValidationError, ValueError) as exc:
        raise _validation_error(exc) from exc
    return ChapterRead.model_validate(chapter)


@router.delete(
    "/{book_id}/chapters/{chapter_id}",
    dependencies=[Depends(_require_writing_enabled)],
)
async def delete_book_chapter(
    book_id: int,
    chapter_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    try:
        deleted = await delete_chapter(session, book, chapter)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "message": "Chapter deleted",
        "chapter_id": chapter_id,
        "deleted_chapter_ids": [item.id for item in deleted],
        "total_chapters": book.total_chapters,
        "total_word_count": book.total_word_count,
    }


@router.get(
    "/{book_id}/chapters/{chapter_id}/snapshots",
    response_model=list[SnapshotRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_chapter_snapshots(
    book_id: int,
    chapter_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    result = await session.execute(
        select(BookChapterSnapshot)
        .where(BookChapterSnapshot.chapter_id == chapter.id)
        .order_by(
            BookChapterSnapshot.created_at.desc(),
            BookChapterSnapshot.id.desc(),
        )
    )
    return [
        SnapshotRead.model_validate(snapshot) for snapshot in result.scalars().all()
    ]


@router.post(
    "/{book_id}/chapters/{chapter_id}/snapshots",
    response_model=SnapshotRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_snapshot(
    book_id: int,
    chapter_id: int,
    payload: SnapshotCreate | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    snapshot = await create_chapter_snapshot(
        session,
        chapter,
        trigger="manual",
        label=payload.label if payload else None,
        created_by_id=user.id,
    )
    await session.commit()
    return SnapshotRead.model_validate(snapshot)


async def _load_snapshot(
    session: AsyncSession,
    book: Book,
    chapter: BookChapter,
    snapshot_id: int,
) -> BookChapterSnapshot:
    result = await session.execute(
        select(BookChapterSnapshot).where(
            BookChapterSnapshot.id == snapshot_id,
            BookChapterSnapshot.chapter_id == chapter.id,
            BookChapterSnapshot.book_id == book.id,
        )
    )
    snapshot = result.scalar_one_or_none()
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return snapshot


@router.get(
    "/{book_id}/chapters/{chapter_id}/snapshots/{snapshot_id}/diff",
    response_model=SnapshotDiffResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_snapshot_diff(
    book_id: int,
    chapter_id: int,
    snapshot_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    snapshot = await _load_snapshot(session, book, chapter, snapshot_id)
    diff = build_line_diff(snapshot.content_md, chapter.content_md)
    return SnapshotDiffResponse(
        snapshot_id=snapshot.id,
        chapter_id=chapter.id,
        snapshot_version=int(snapshot.version or 1),
        current_version=int(chapter.version or 1),
        added_lines=diff["added_lines"],
        removed_lines=diff["removed_lines"],
        old_word_count=diff["old_word_count"],
        new_word_count=diff["new_word_count"],
        word_delta=diff["word_delta"],
        lines=diff["lines"],
    )


@router.post(
    "/{book_id}/chapters/{chapter_id}/snapshots/{snapshot_id}/restore",
    response_model=SnapshotRestoreResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def restore_snapshot(
    book_id: int,
    chapter_id: int,
    snapshot_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    chapter = await _load_chapter(session, book, chapter_id)
    try:
        chapter = await restore_chapter_from_snapshot(
            session, book, chapter, snapshot_id, user_id=user.id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SnapshotRestoreResponse(
        snapshot_id=snapshot_id,
        chapter=ChapterRead.model_validate(chapter),
    )


def _entity_conflict_error(exc: DuplicateEntityError) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


@router.get(
    "/{book_id}/entities",
    response_model=list[BookEntityRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_book_entities(
    book_id: int,
    entity_type: str | None = Query(default=None),
    chapter_id: int | None = Query(default=None, ge=1),
    query: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    try:
        entities = await list_entities(
            session,
            book.id,
            entity_type=entity_type,
            chapter_id=chapter_id,
            query=query,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return [BookEntityRead.model_validate(entity) for entity in entities]


@router.post(
    "/{book_id}/entities",
    response_model=BookEntityRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_book_entity(
    book_id: int,
    payload: BookEntityCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        entity = await create_entity(session, book.id, payload.model_dump())
    except DuplicateEntityError as exc:
        raise _entity_conflict_error(exc) from exc
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BookEntityRead.model_validate(entity)


@router.put(
    "/{book_id}/entities/{entity_id}",
    response_model=BookEntityRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def update_book_entity(
    book_id: int,
    entity_id: int,
    payload: BookEntityUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        entity = await update_entity(
            session,
            book.id,
            entity_id,
            payload.model_dump(exclude_unset=True),
        )
    except DuplicateEntityError as exc:
        raise _entity_conflict_error(exc) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BookEntityRead.model_validate(entity)


@router.delete(
    "/{book_id}/entities/{entity_id}",
    dependencies=[Depends(_require_writing_enabled)],
)
async def delete_book_entity(
    book_id: int,
    entity_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        await delete_entity(session, book.id, entity_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"message": "Entity deleted", "entity_id": entity_id}


@router.get(
    "/{book_id}/glossary",
    response_model=list[MergedGlossaryTermRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book_glossary(
    book_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    items = await list_merged_glossary(
        session,
        search_space_id=book.search_space_id,
        book_id=book.id,
    )
    return [MergedGlossaryTermRead.model_validate(item) for item in items]


@router.get(
    "/{book_id}/sources",
    response_model=list[BookSourceRead],
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_book_sources(
    book_id: int,
    chapter_id: int | None = Query(default=None, ge=1),
    include_book_wide: bool = Query(default=True),
    usage_role: str | None = Query(default=None),
    query: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    try:
        sources = await list_sources(
            session,
            book.id,
            chapter_id=chapter_id,
            include_book_wide=include_book_wide,
            usage_role=usage_role,
            query=query,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return [BookSourceRead.model_validate(source) for source in sources]


@router.post(
    "/{book_id}/sources",
    response_model=BookSourceRead,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_book_source(
    book_id: int,
    payload: BookSourceCreate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        source = await create_source(
            session,
            book.id,
            payload.model_dump(),
        )
    except SourceValidationError as exc:
        raise _validation_error(exc) from exc
    return BookSourceRead.model_validate(source)


@router.delete(
    "/{book_id}/sources/{source_id}",
    dependencies=[Depends(_require_writing_enabled)],
)
async def delete_book_source(
    book_id: int,
    source_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        await delete_source(session, book.id, source_id)
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"message": "Source deleted", "source_id": source_id}


@router.get(
    "/{book_id}/proposals",
    response_model=ProposalListResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def list_book_proposals(
    book_id: int,
    status: str | None = Query(default=None),
    chapter_id: int | None = Query(default=None, ge=1),
    proposal_type: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    try:
        items, pending_count = await list_proposals(
            session,
            book.id,
            status=status,
            chapter_id=chapter_id,
            proposal_type=proposal_type,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return ProposalListResponse(
        items=[ProposalRead.model_validate(item) for item in items],
        pending_count=pending_count,
    )


@router.post(
    "/{book_id}/proposals/{proposal_id}/apply",
    response_model=ProposalApplyResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def apply_book_proposal(
    book_id: int,
    proposal_id: int,
    payload: ProposalApplyRequest | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    request = payload or ProposalApplyRequest()
    try:
        result = await apply_proposal(
            session,
            book,
            proposal_id,
            user_id=user.id,
            payload_override=request.payload_override,
            expected_version=request.expected_version,
            summary_is_manual=request.summary_is_manual,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ProposalStateError, ProposalConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ProposalApplyResponse(
        proposal=ProposalRead.model_validate(result["proposal"]),
        chapter=(
            ChapterRead.model_validate(result["chapter"])
            if result.get("chapter") is not None
            else None
        ),
        entity=(
            BookEntityRead.model_validate(result["entity"])
            if result.get("entity") is not None
            else None
        ),
        created_chapter_ids=result.get("created_chapter_ids", []),
    )


@router.post(
    "/{book_id}/proposals/{proposal_id}/reject",
    response_model=ProposalRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def reject_book_proposal(
    book_id: int,
    proposal_id: int,
    payload: ProposalRejectRequest | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        proposal = await reject_proposal(
            session,
            book,
            proposal_id,
            user_id=user.id,
        )
    except ProposalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProposalStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ProposalRead.model_validate(proposal)


@router.post(
    "/{book_id}/publish-to-reader",
    response_model=BookPublishToReaderResponse,
    dependencies=[
        Depends(_require_writing_enabled),
        Depends(_require_reader_enabled),
    ],
)
async def publish_book_to_reader_endpoint(
    book_id: int,
    payload: BookPublishToReaderRequest | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Create or losslessly resync the Reader copy of this book draft."""
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    request = payload or BookPublishToReaderRequest()
    options = ExportOptions(
        include_statuses=(
            tuple(request.include_statuses) if request.include_statuses else None
        ),
        auto_number_chapters=request.auto_number_chapters,
        normalize_typography=request.normalize_typography,
        citation_mode=request.citation_mode,
    )
    try:
        result = await publish_book_to_reader(session, book, options=options)
    except ReaderDisabledError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BookPublishToReaderResponse(**result)


# ---------------------------------------------------------------------------
# Chat -> Book Ingestion & AI Outline Synthesis (v0.7.0 M2)
# ---------------------------------------------------------------------------


async def _require_writing_ai_enabled() -> None:
    if not config.WRITING_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing studio is disabled")
    if not config.WRITING_AI_ENABLED:
        raise HTTPException(status_code=503, detail="Writing AI features are disabled")


@router.post(
    "/{book_id}/from-chat/sources",
    response_model=list[BookSourceRead],
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def import_chat_to_book_sources_endpoint(
    book_id: int,
    payload: ChatToBookSourcesRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        sources = await import_chat_sources(
            session,
            book,
            title=payload.title,
            content_md=payload.content_md,
            chapter_id=payload.chapter_id,
            usage_role=payload.usage_role,
            author_note=payload.author_note,
            include_citations=payload.include_citations,
            citations=payload.citations,
            source_ref_id=payload.source_ref_id,
        )
    except (SourceValidationError, ValueError) as exc:
        raise _validation_error(exc) from exc
    return [BookSourceRead.model_validate(s) for s in sources]


@router.post(
    "/{book_id}/from-chat/draft-chapter",
    response_model=ChatToBookDraftResponse,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def create_chapter_draft_from_chat_endpoint(
    book_id: int,
    payload: ChatToBookDraftRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        chapter, sources = await create_draft_chapter_from_chat(
            session,
            book,
            title=payload.title,
            content_md=payload.content_md,
            parent_id=payload.parent_id,
            node_kind=payload.node_kind,
            status=payload.status,
            citations=payload.citations,
        )
    except (SourceValidationError, ValueError) as exc:
        raise _validation_error(exc) from exc
    return ChatToBookDraftResponse(
        chapter=ChapterRead.model_validate(chapter),
        sources=[BookSourceRead.model_validate(s) for s in sources],
    )


@router.post(
    "/from-research/preview",
    response_model=FromResearchPreviewResponse,
    dependencies=[Depends(_require_writing_ai_enabled)],
)
async def preview_book_from_research_endpoint(
    payload: FromResearchPreviewRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    await check_permission(
        session,
        user,
        payload.search_space_id,
        Permission.DOCUMENTS_CREATE.value,
        _CREATE_MESSAGE,
    )
    target_title: str | None = None
    if payload.target_book_id is not None:
        target_book = await _load_book_with_permission(
            session,
            user,
            payload.target_book_id,
            Permission.DOCUMENTS_READ,
            _READ_MESSAGE,
        )
        if int(target_book.search_space_id) != int(payload.search_space_id):
            raise HTTPException(
                status_code=403, detail="Target book does not belong to this space"
            )
        target_title = target_book.title

    preview = await preview_book_from_research(
        research_text=payload.research_text,
        citations=payload.citations,
        book_type=payload.book_type,
        target_book_title=target_title,
    )
    return FromResearchPreviewResponse.model_validate(preview)


@router.post(
    "/from-research/apply",
    response_model=FromResearchApplyResponse,
    status_code=201,
    dependencies=[Depends(_require_writing_enabled)],
)
async def apply_book_from_research_endpoint(
    payload: FromResearchApplyRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    target_book: Book | None = None
    if payload.mode == "append":
        if payload.target_book_id is None:
            raise HTTPException(
                status_code=400, detail="target_book_id is required for append mode"
            )
        target_book = await _load_book_with_permission(
            session,
            user,
            payload.target_book_id,
            Permission.DOCUMENTS_UPDATE,
            _UPDATE_MESSAGE,
        )
        if int(target_book.search_space_id) != int(payload.search_space_id):
            raise HTTPException(
                status_code=403, detail="Target book does not belong to this space"
            )
    else:
        await check_permission(
            session,
            user,
            payload.search_space_id,
            Permission.DOCUMENTS_CREATE.value,
            _CREATE_MESSAGE,
        )

    try:
        result = await apply_book_from_research(
            session,
            user,
            search_space_id=payload.search_space_id,
            mode=payload.mode,
            title=payload.title,
            chapters=[ch.model_dump() for ch in payload.chapters],
            research_text=payload.research_text,
            citations=payload.citations,
            book_type=payload.book_type,
            description=payload.description,
            target_book=target_book,
        )
    except (SourceValidationError, ValueError) as exc:
        raise _validation_error(exc) from exc
    return FromResearchApplyResponse.model_validate(result)


# ---------------------------------------------------------------------------
# Dual-Mode Truth Library Graph & Timeline Views (v0.7.0 M3)
# ---------------------------------------------------------------------------


@router.get(
    "/{book_id}/bible/graph",
    response_model=BibleGraphResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book_bible_graph_endpoint(
    book_id: int,
    entity_type: str | None = Query(default=None),
    chapter_id: int | None = Query(default=None, ge=1),
    q: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    try:
        data = await build_bible_graph(
            session,
            int(book.id),
            entity_type=entity_type,
            chapter_id=chapter_id,
            query=q,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BibleGraphResponse.model_validate(data)


@router.get(
    "/{book_id}/bible/timeline",
    response_model=BibleTimelineResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def get_book_bible_timeline_endpoint(
    book_id: int,
    axis: Literal["chronological", "chapter"] = Query(default="chronological"),
    entity_type: str | None = Query(default=None),
    lane: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    try:
        data = await build_bible_timeline(
            session,
            int(book.id),
            axis=axis,
            entity_type=entity_type,
            lane=lane,
        )
    except ValueError as exc:
        raise _validation_error(exc) from exc
    return BibleTimelineResponse.model_validate(data)


# ---------------------------------------------------------------------------
# Real-Time Citation Audit & Source Update (v0.7.0 M3)
# ---------------------------------------------------------------------------


@router.get(
    "/{book_id}/citations/audit",
    response_model=BookCitationAuditResponse,
    dependencies=[Depends(_require_writing_enabled)],
)
async def audit_book_citations_endpoint(
    book_id: int,
    chapter_id: int | None = Query(default=None, ge=1),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_READ, _READ_MESSAGE
    )
    chapters = await _load_chapters(session, book)
    sources = await list_sources(session, int(book.id))
    report = audit_book_citations(chapters, sources, chapter_id=chapter_id)
    return BookCitationAuditResponse.model_validate(report)


@router.put(
    "/{book_id}/sources/{source_id}",
    response_model=BookSourceRead,
    dependencies=[Depends(_require_writing_enabled)],
)
async def update_book_source_endpoint(
    book_id: int,
    source_id: int,
    payload: BookSourceUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    book = await _load_book_with_permission(
        session, user, book_id, Permission.DOCUMENTS_UPDATE, _UPDATE_MESSAGE
    )
    try:
        updated = await update_source(
            session,
            int(book.id),
            source_id,
            payload.model_dump(exclude_unset=True),
        )
    except SourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceValidationError as exc:
        raise _validation_error(exc) from exc
    return BookSourceRead.model_validate(updated)
