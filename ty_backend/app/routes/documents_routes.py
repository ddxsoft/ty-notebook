# Force asyncio to use standard event loop before unstructured imports

import hashlib
import os
import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.db import (
    Chunk,
    Document,
    DocumentType,
    Permission,
    ReaderItem,
    SearchSpace,
    SearchSpaceMembership,
    User,
    get_async_session,
)
from app.schemas import (
    DocumentRawRead,
    DocumentRead,
    DocumentUpdate,
    DocumentWithChunksRead,
    PaginatedResponse,
)
from app.users import current_active_user
from app.utils.rbac import check_permission

os.environ["UNSTRUCTURED_HAS_PATCHED_LOOP"] = "1"


router = APIRouter()


def _safe_upload_suffix(filename: str) -> str:
    suffix = os.path.splitext(filename or "")[1]
    return suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix) else ""


async def _queue_local_upload(
    session: AsyncSession,
    *,
    filename: str,
    content: bytes,
    search_space_id: int,
    user: User,
) -> dict:
    """Stage one upload and commit its compensation record before dispatch."""
    from sqlalchemy import text

    from app.bootstrap import bootstrap, current_settings
    from app.services.local_document_write import (
        current_generation,
        current_instance_id,
    )
    from app.tasks.celery_tasks.document_tasks import process_file_upload_task
    from app.utils.document_converters import generate_unique_identifier_hash

    uid = str(user.id)
    unique_hash = generate_unique_identifier_hash(
        DocumentType.FILE, filename, search_space_id
    )
    raw_hash = hashlib.sha256(f"{search_space_id}:".encode() + content).hexdigest()
    source_key = f"{unique_hash}:{raw_hash}"
    settings = current_settings() or bootstrap()
    if settings.database_path is None:
        raise RuntimeError("Local import target is unavailable")
    stage_root = (settings.database_path.parent / "imports").resolve()
    instance_id = await current_instance_id(session)
    existing = await session.scalar(
        select(Document).where(Document.unique_identifier_hash == unique_hash)
    )
    expected_generation = (
        await current_generation(session, existing.id) if existing is not None else None
    )
    if existing is not None and not expected_generation:
        return {
            "filename": filename,
            "status": "retry",
            "detail": "Projection metadata is missing; run search_index rebuild and retry",
        }

    job = (
        (
            await session.execute(
                text(
                    "SELECT request_id, staged_path, expected_generation, status "
                    "FROM local_import_jobs WHERE instance_id=:instance "
                    "AND search_space_id=:space AND user_id=:user "
                    "AND source_key=:key AND status IN ('pending','dispatched','processing','failed') "
                    "ORDER BY created_at LIMIT 1"
                ),
                {
                    "instance": instance_id,
                    "space": search_space_id,
                    "user": uid,
                    "key": source_key,
                },
            )
        )
        .mappings()
        .first()
    )
    if job is not None and job["expected_generation"] != expected_generation:
        await session.execute(
            text(
                "UPDATE local_import_jobs SET status='stale', updated_at=:now "
                "WHERE request_id=:request"
            ),
            {"now": datetime.now(UTC).isoformat(), "request": job["request_id"]},
        )
        await session.commit()
        job = None
    if job is not None and job["status"] != "pending":
        # A crashed worker or lost delivery can be reclaimed on re-upload.
        reclaimed = await session.execute(
            text(
                "UPDATE local_import_jobs SET status='pending', updated_at=:now "
                "WHERE request_id=:request AND status=:status AND "
                "(status='failed' OR julianday(coalesce(updated_at, created_at)) "
                "<= julianday('now', '-1 hour'))"
            ),
            {
                "request": job["request_id"],
                "status": job["status"],
                "now": datetime.now(UTC).isoformat(),
            },
        )
        await session.commit()
        if not reclaimed.rowcount:
            return {
                "filename": filename,
                "status": "already_processing",
                "request_id": job["request_id"],
            }

    created_job = False
    if job is None:
        request_id = str(uuid.uuid4())
        relative_path = f"imports/{request_id}{_safe_upload_suffix(filename)}"
        expected_generation_arg = expected_generation
        created_job = True
    else:
        request_id = job["request_id"]
        relative_path = job["staged_path"]
        expected_generation_arg = job["expected_generation"]
    stage_path = (settings.database_path.parent / relative_path).resolve()
    if not stage_path.is_relative_to(stage_root):
        raise RuntimeError("Invalid staged import path")
    stage_path.parent.mkdir(parents=True, exist_ok=True)
    if not stage_path.is_file():
        stage_path.write_bytes(content)

    if created_job:
        now = datetime.now(UTC).isoformat()
        try:
            if existing is not None:
                existing.content_needs_reindexing = True
            await session.execute(
                text(
                    "INSERT INTO local_import_jobs(request_id, instance_id, "
                    "search_space_id, user_id, source_key, staged_path, "
                    "expected_generation, status, created_at) VALUES (:request, "
                    ":instance, :space, :user, :key, :path, :generation, "
                    "'pending', :created)"
                ),
                {
                    "request": request_id,
                    "instance": instance_id,
                    "space": search_space_id,
                    "user": uid,
                    "key": source_key,
                    "path": relative_path,
                    "generation": expected_generation_arg,
                    "created": now,
                },
            )
            # Existing documents commit their pending-reindex flag before dispatch.
            await session.commit()
        except Exception:
            await session.rollback()
            stage_path.unlink(missing_ok=True)
            raise

    try:
        process_file_upload_task.delay(
            str(stage_path),
            filename,
            search_space_id,
            uid,
            expected_generation=expected_generation_arg,
            instance_id=instance_id,
            request_id=request_id,
        )
    except Exception:
        await session.rollback()
        return {
            "filename": filename,
            "status": "retry",
            "request_id": request_id,
            "detail": "Task dispatch failed; the staged upload is retained for retry",
        }
    try:
        await session.execute(
            text(
                "UPDATE local_import_jobs SET status='dispatched', updated_at=:now "
                "WHERE request_id=:request AND instance_id=:instance AND status='pending'"
            ),
            {
                "now": datetime.now(UTC).isoformat(),
                "request": request_id,
                "instance": instance_id,
            },
        )
        await session.commit()
    except Exception:
        await session.rollback()
        # The pending record remains and a retry can dispatch it idempotently.
        return {
            "filename": filename,
            "status": "retry",
            "request_id": request_id,
            "detail": "Dispatch acknowledgement was not saved; retry is safe",
        }
    return {
        "filename": filename,
        "status": "accepted",
        "request_id": request_id,
        "retry": False,
    }


@router.post("/documents/fileupload")
async def create_documents_file_upload(
    files: list[UploadFile],
    search_space_id: int = Form(...),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Upload files as documents.
    Requires DOCUMENTS_CREATE permission.
    """
    try:
        # Check permission
        await check_permission(
            session,
            user,
            search_space_id,
            Permission.DOCUMENTS_CREATE.value,
            "You don't have permission to create documents in this search space",
        )

        if not files:
            raise HTTPException(status_code=400, detail="No files provided")

        from app.config import config

        if config.is_local:
            results = []
            for file in files:
                try:
                    content = await file.read()
                    result = await _queue_local_upload(
                        session,
                        filename=file.filename or "upload.bin",
                        content=content,
                        search_space_id=search_space_id,
                        user=user,
                    )
                except Exception:
                    await session.rollback()
                    result = {
                        "filename": file.filename,
                        "status": "retry",
                        "retry": True,
                        "detail": "Upload was not staged; retry is safe",
                    }
                result.setdefault("retry", result.get("status") == "retry")
                results.append(result)
            return {"message": "Files uploaded for processing", "files": results}

        for file in files:
            try:
                # Save file to a temporary location to avoid stream issues
                import os
                import tempfile

                # Create temp file
                with tempfile.NamedTemporaryFile(
                    delete=False, suffix=os.path.splitext(file.filename)[1]
                ) as temp_file:
                    temp_path = temp_file.name

                # Write uploaded file to temp file
                content = await file.read()
                with open(temp_path, "wb") as f:
                    f.write(content)

                from app.tasks.celery_tasks.document_tasks import (
                    process_file_upload_task,
                )

                process_file_upload_task.delay(
                    temp_path, file.filename, search_space_id, str(user.id)
                )
            except Exception as e:
                raise HTTPException(
                    status_code=422,
                    detail=f"Failed to process file {file.filename}: {e!s}",
                ) from e

        await session.commit()
        return {"message": "Files uploaded for processing"}
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(
            status_code=500, detail=f"Failed to upload files: {e!s}"
        ) from e


@router.get("/documents", response_model=PaginatedResponse[DocumentRead])
async def read_documents(
    skip: int | None = None,
    page: int | None = None,
    page_size: int = 50,
    search_space_id: int | None = None,
    document_types: str | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    List documents the user has access to, with optional filtering and pagination.
    Requires DOCUMENTS_READ permission for the search space(s).

    Args:
        skip: Absolute number of items to skip from the beginning. If provided, it takes precedence over 'page'.
        page: Zero-based page index used when 'skip' is not provided.
        page_size: Number of items per page (default: 50). Use -1 to return all remaining items after the offset.
        search_space_id: If provided, restrict results to a specific search space.
        document_types: Comma-separated list of document types to filter by (e.g., "FILE,NOTE").
        session: Database session (injected).
        user: Current authenticated user (injected).

    Returns:
        PaginatedResponse[DocumentRead]: Paginated list of documents visible to the user.

    Notes:
        - If both 'skip' and 'page' are provided, 'skip' is used.
        - Results are scoped to documents in search spaces the user has membership in.
    """
    try:
        from sqlalchemy import func

        # If specific search_space_id, check permission
        if search_space_id is not None:
            await check_permission(
                session,
                user,
                search_space_id,
                Permission.DOCUMENTS_READ.value,
                "You don't have permission to read documents in this search space",
            )
            query = select(Document).filter(Document.search_space_id == search_space_id)
            count_query = (
                select(func.count())
                .select_from(Document)
                .filter(Document.search_space_id == search_space_id)
            )
        else:
            # Get documents from all search spaces user has membership in
            query = (
                select(Document)
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
            )
            count_query = (
                select(func.count())
                .select_from(Document)
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
            )

        # Filter by document_types if provided
        if document_types is not None and document_types.strip():
            type_list = [t.strip() for t in document_types.split(",") if t.strip()]
            if type_list:
                query = query.filter(Document.document_type.in_(type_list))
                count_query = count_query.filter(Document.document_type.in_(type_list))

        total_result = await session.execute(count_query)
        total = total_result.scalar() or 0

        # Calculate offset
        offset = 0
        if skip is not None:
            offset = skip
        elif page is not None:
            offset = page * page_size

        # Get paginated results
        if page_size == -1:
            result = await session.execute(query.offset(offset))
        else:
            result = await session.execute(query.offset(offset).limit(page_size))

        db_documents = result.scalars().all()

        # Convert database objects to API-friendly format
        api_documents = []
        for doc in db_documents:
            api_documents.append(
                DocumentRead(
                    id=doc.id,
                    title=doc.title,
                    document_type=doc.document_type,
                    document_metadata=doc.document_metadata,
                    content=doc.content,
                    content_hash=doc.content_hash,
                    unique_identifier_hash=doc.unique_identifier_hash,
                    created_at=doc.created_at,
                    updated_at=doc.updated_at,
                    search_space_id=doc.search_space_id,
                )
            )

        # Calculate pagination info
        actual_page = (
            page if page is not None else (offset // page_size if page_size > 0 else 0)
        )
        has_more = (offset + len(api_documents)) < total if page_size > 0 else False

        return PaginatedResponse(
            items=api_documents,
            total=total,
            page=actual_page,
            page_size=page_size,
            has_more=has_more,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to fetch documents: {e!s}"
        ) from e


@router.get("/documents/search", response_model=PaginatedResponse[DocumentRead])
async def search_documents(
    title: str,
    skip: int | None = None,
    page: int | None = None,
    page_size: int = 50,
    search_space_id: int | None = None,
    document_types: str | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Search documents by title substring, optionally filtered by search_space_id and document_types.
    Requires DOCUMENTS_READ permission for the search space(s).

    Args:
        title: Case-insensitive substring to match against document titles. Required.
        skip: Absolute number of items to skip from the beginning. If provided, it takes precedence over 'page'. Default: None.
        page: Zero-based page index used when 'skip' is not provided. Default: None.
        page_size: Number of items per page. Use -1 to return all remaining items after the offset. Default: 50.
        search_space_id: Filter results to a specific search space. Default: None.
        document_types: Comma-separated list of document types to filter by (e.g., "FILE,NOTE").
        session: Database session (injected).
        user: Current authenticated user (injected).

    Returns:
        PaginatedResponse[DocumentRead]: Paginated list of documents matching the query and filter.

    Notes:
        - Title matching uses ILIKE (case-insensitive).
        - If both 'skip' and 'page' are provided, 'skip' is used.
    """
    try:
        from sqlalchemy import func

        # If specific search_space_id, check permission
        if search_space_id is not None:
            await check_permission(
                session,
                user,
                search_space_id,
                Permission.DOCUMENTS_READ.value,
                "You don't have permission to read documents in this search space",
            )
            query = select(Document).filter(Document.search_space_id == search_space_id)
            count_query = (
                select(func.count())
                .select_from(Document)
                .filter(Document.search_space_id == search_space_id)
            )
        else:
            # Get documents from all search spaces user has membership in
            query = (
                select(Document)
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
            )
            count_query = (
                select(func.count())
                .select_from(Document)
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
            )

        # Only search by title (case-insensitive). Local treats % and _ literally.
        from app.config import config

        if config.is_local:
            escaped = (
                title.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            title_condition = Document.title.ilike(f"%{escaped}%", escape="\\")
        else:
            title_condition = Document.title.ilike(f"%{title}%")
        query = query.filter(title_condition)
        count_query = count_query.filter(title_condition)

        # Filter by document_types if provided
        if document_types is not None and document_types.strip():
            type_list = [t.strip() for t in document_types.split(",") if t.strip()]
            if type_list:
                query = query.filter(Document.document_type.in_(type_list))
                count_query = count_query.filter(Document.document_type.in_(type_list))

        total_result = await session.execute(count_query)
        total = total_result.scalar() or 0

        # Calculate offset
        offset = 0
        if skip is not None:
            offset = skip
        elif page is not None:
            offset = page * page_size

        # Get paginated results
        if page_size == -1:
            result = await session.execute(query.offset(offset))
        else:
            result = await session.execute(query.offset(offset).limit(page_size))

        db_documents = result.scalars().all()

        # Convert database objects to API-friendly format
        api_documents = []
        for doc in db_documents:
            api_documents.append(
                DocumentRead(
                    id=doc.id,
                    title=doc.title,
                    document_type=doc.document_type,
                    document_metadata=doc.document_metadata,
                    content=doc.content,
                    content_hash=doc.content_hash,
                    unique_identifier_hash=doc.unique_identifier_hash,
                    created_at=doc.created_at,
                    updated_at=doc.updated_at,
                    search_space_id=doc.search_space_id,
                )
            )

        # Calculate pagination info
        actual_page = (
            page if page is not None else (offset // page_size if page_size > 0 else 0)
        )
        has_more = (offset + len(api_documents)) < total if page_size > 0 else False

        return PaginatedResponse(
            items=api_documents,
            total=total,
            page=actual_page,
            page_size=page_size,
            has_more=has_more,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to search documents: {e!s}"
        ) from e


@router.get("/documents/type-counts")
async def get_document_type_counts(
    search_space_id: int | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Get counts of documents by type for search spaces the user has access to.
    Requires DOCUMENTS_READ permission for the search space(s).

    Args:
        search_space_id: If provided, restrict counts to a specific search space.
        session: Database session (injected).
        user: Current authenticated user (injected).

    Returns:
        Dict mapping document types to their counts.
    """
    try:
        from sqlalchemy import func

        if search_space_id is not None:
            # Check permission for specific search space
            await check_permission(
                session,
                user,
                search_space_id,
                Permission.DOCUMENTS_READ.value,
                "You don't have permission to read documents in this search space",
            )
            query = (
                select(Document.document_type, func.count(Document.id))
                .filter(Document.search_space_id == search_space_id)
                .group_by(Document.document_type)
            )
        else:
            # Get counts from all search spaces user has membership in
            query = (
                select(Document.document_type, func.count(Document.id))
                .join(SearchSpace)
                .join(SearchSpaceMembership)
                .filter(SearchSpaceMembership.user_id == user.id)
                .group_by(Document.document_type)
            )

        result = await session.execute(query)
        type_counts = dict(result.all())

        return type_counts
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to fetch document type counts: {e!s}"
        ) from e


@router.get("/documents/by-chunk/{chunk_id}", response_model=DocumentWithChunksRead)
async def get_document_by_chunk_id(
    chunk_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Retrieves a document based on a chunk ID, including all its chunks ordered by creation time.
    Requires DOCUMENTS_READ permission for the search space.
    The document's embedding and chunk embeddings are excluded from the response.
    """
    try:
        # First, get the chunk and verify it exists
        chunk_result = await session.execute(select(Chunk).filter(Chunk.id == chunk_id))
        chunk = chunk_result.scalars().first()

        if not chunk:
            raise HTTPException(
                status_code=404, detail=f"Chunk with id {chunk_id} not found"
            )

        # Get the associated document
        document_result = await session.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .filter(Document.id == chunk.document_id)
        )
        document = document_result.scalars().first()

        if not document:
            raise HTTPException(
                status_code=404,
                detail="Document not found",
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            document.search_space_id,
            Permission.DOCUMENTS_READ.value,
            "You don't have permission to read documents in this search space",
        )

        # Sort chunks by creation time
        sorted_chunks = sorted(document.chunks, key=lambda x: x.created_at)

        # Return the document with its chunks
        return DocumentWithChunksRead(
            id=document.id,
            title=document.title,
            document_type=document.document_type,
            document_metadata=document.document_metadata,
            content=document.content,
            content_hash=document.content_hash,
            unique_identifier_hash=document.unique_identifier_hash,
            created_at=document.created_at,
            updated_at=document.updated_at,
            search_space_id=document.search_space_id,
            chunks=sorted_chunks,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to retrieve document: {e!s}"
        ) from e


@router.get("/documents/{document_id}", response_model=DocumentRead)
async def read_document(
    document_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Get a specific document by ID.
    Requires DOCUMENTS_READ permission for the search space.
    """
    try:
        result = await session.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .filter(Document.id == document_id)
        )
        document = result.scalars().first()

        if not document:
            raise HTTPException(
                status_code=404, detail=f"Document with id {document_id} not found"
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            document.search_space_id,
            Permission.DOCUMENTS_READ.value,
            "You don't have permission to read documents in this search space",
        )

        # Convert database object to API-friendly format
        return DocumentRead(
            id=document.id,
            title=document.title,
            document_type=document.document_type,
            document_metadata=document.document_metadata,
            content=document.content,
            content_hash=document.content_hash,
            unique_identifier_hash=document.unique_identifier_hash,
            created_at=document.created_at,
            updated_at=document.updated_at,
            search_space_id=document.search_space_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to fetch document: {e!s}"
        ) from e


def _extract_blocknote_text(
    blocknote_document: list[dict] | dict,
) -> str:
    if isinstance(blocknote_document, dict):
        blocks = blocknote_document.get("content") or []
    else:
        blocks = blocknote_document

    lines: list[str] = []

    def flatten_block(block: dict) -> str:
        parts: list[str] = []
        for item in block.get("content", []) or []:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        line = "".join(parts).strip()

        child_lines = []
        for child in block.get("children", []) or []:
            child_text = flatten_block(child)
            if child_text:
                child_lines.append(child_text)

        if child_lines:
            if line:
                return "\n".join([line, *child_lines])
            return "\n".join(child_lines)
        return line

    for block in blocks or []:
        if isinstance(block, dict):
            line = flatten_block(block)
            if line:
                lines.append(line)

    return "\n".join(lines)


@router.get("/documents/{document_id}/raw", response_model=DocumentRawRead)
async def read_document_raw(
    document_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Get a specific document by ID with reconstructed raw content.
    Requires DOCUMENTS_READ permission for the search space.
    """
    try:
        result = await session.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .filter(Document.id == document_id)
        )
        document = result.scalars().first()

        if not document:
            raise HTTPException(
                status_code=404, detail=f"Document with id {document_id} not found"
            )

        await check_permission(
            session,
            user,
            document.search_space_id,
            Permission.DOCUMENTS_READ.value,
            "You don't have permission to read documents in this search space",
        )

        raw_content = ""
        if document.chunks:
            ordered_chunks = sorted(document.chunks, key=lambda chunk: chunk.id)
            raw_content = "\n\n".join(
                chunk.content for chunk in ordered_chunks if chunk.content
            )
        elif document.blocknote_document:
            raw_content = _extract_blocknote_text(document.blocknote_document)

        return DocumentRawRead(
            id=document.id,
            title=document.title,
            document_type=document.document_type,
            document_metadata=document.document_metadata,
            content=document.content,
            raw_content=raw_content or None,
            content_hash=document.content_hash,
            unique_identifier_hash=document.unique_identifier_hash,
            created_at=document.created_at,
            updated_at=document.updated_at,
            search_space_id=document.search_space_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to fetch document: {e!s}"
        ) from e


@router.put("/documents/{document_id}", response_model=DocumentRead)
async def update_document(
    document_id: int,
    document_update: DocumentUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Update a document.
    Requires DOCUMENTS_UPDATE permission for the search space.
    """
    try:
        result = await session.execute(
            select(Document).filter(Document.id == document_id)
        )
        db_document = result.scalars().first()

        if not db_document:
            raise HTTPException(
                status_code=404, detail=f"Document with id {document_id} not found"
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            db_document.search_space_id,
            Permission.DOCUMENTS_UPDATE.value,
            "You don't have permission to update documents in this search space",
        )

        update_data = document_update.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(db_document, key, value)
        from app.config import config

        if config.is_local:
            from app.services.local_document_write import (
                mark_local_content,
                save_local_text,
            )

            if "content" in update_data:
                body = update_data["content"] or ""
                # The generic content edit supersedes any generated BlockNote copy.
                db_document.blocknote_document = None
                mark_local_content(db_document, "generated")
            else:
                from app.services.local_document_text import projection_text

                body = await projection_text(db_document, list(db_document.chunks))
            await save_local_text(session, db_document, body)
        await session.commit()
        await session.refresh(db_document)

        # Convert to DocumentRead for response
        return DocumentRead(
            id=db_document.id,
            title=db_document.title,
            document_type=db_document.document_type,
            document_metadata=db_document.document_metadata,
            content=db_document.content,
            content_hash=db_document.content_hash,
            unique_identifier_hash=db_document.unique_identifier_hash,
            created_at=db_document.created_at,
            updated_at=db_document.updated_at,
            search_space_id=db_document.search_space_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(
            status_code=500, detail=f"Failed to update document: {e!s}"
        ) from e


@router.delete("/documents/{document_id}", response_model=dict)
async def delete_document(
    document_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """
    Delete a document.
    Requires DOCUMENTS_DELETE permission for the search space.
    """
    try:
        result = await session.execute(
            select(Document).filter(Document.id == document_id)
        )
        document = result.scalars().first()

        if not document:
            raise HTTPException(
                status_code=404, detail=f"Document with id {document_id} not found"
            )

        # Check permission for the search space
        await check_permission(
            session,
            user,
            document.search_space_id,
            Permission.DOCUMENTS_DELETE.value,
            "You don't have permission to delete documents in this search space",
        )

        reader_result = await session.execute(
            select(ReaderItem).where(
                ReaderItem.search_space_id == document.search_space_id,
                ReaderItem.source_type == "local_document",
                ReaderItem.source_id == str(document.id),
            )
        )
        for reader_item in reader_result.scalars().all():
            await session.delete(reader_item)

        from app.config import config

        if config.is_local:
            from app.infrastructure.database.local_search import remove_projection

            await remove_projection(session, document.id)
        await session.delete(document)
        await session.commit()
        return {"message": "Document deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        raise HTTPException(
            status_code=500, detail=f"Failed to delete document: {e!s}"
        ) from e
