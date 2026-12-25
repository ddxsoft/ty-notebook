"""Local editor persistence shared by notes, editor and document routes."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import delete, null, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Chunk, Document, DocumentType


class StaleLocalImportError(RuntimeError):
    """A queued Local write no longer matches its captured source generation."""


def mark_local_content(document: Document, source: str) -> None:
    """Record whether BlockNote content came from the editor or was generated."""
    metadata = dict(document.document_metadata or {})
    metadata["_local_content_source"] = source
    document.document_metadata = metadata


async def save_local_text(session: AsyncSession, document: Document, body: str) -> None:
    """Replace chunks only on real changes and sync the projection before commit."""
    from app.infrastructure.database.local_search import sync_projection
    from app.utils.document_converters import create_document_chunks

    body = body or ""
    if document.id is None:
        await session.flush()
    if "chunks" in document.__dict__:
        existing = list(document.chunks)
    elif document.id is not None:
        existing = list(
            (
                await session.scalars(
                    select(Chunk)
                    .where(Chunk.document_id == document.id)
                    .order_by(Chunk.id)
                )
            ).all()
        )
    else:
        existing = []
    existing.sort(key=lambda chunk: (chunk.id is None, chunk.id or 0))
    unchanged = "".join(chunk.content or "" for chunk in existing) == body
    if not unchanged:
        await session.execute(delete(Chunk).where(Chunk.document_id == document.id))
        for chunk in await create_document_chunks(body):
            chunk.document_id = document.id
            session.add(chunk)
    document.content = body[:512]
    document.updated_at = datetime.now(UTC)
    document.content_needs_reindexing = False
    await session.flush()
    await sync_projection(session, document, body)


async def current_generation(session: AsyncSession, document_id: int) -> str | None:
    return await session.scalar(
        text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"),
        {"id": document_id},
    )


async def current_instance_id(session: AsyncSession) -> str:
    instance_id = await session.scalar(text("SELECT instance_id FROM local_instance"))
    if not instance_id:
        raise RuntimeError("Local instance binding is missing")
    return str(instance_id)


async def validate_local_import_actor(
    session: AsyncSession, user_id: str, search_space_id: int, permission: str
) -> None:
    """Revalidate trusted identity, space ownership and permission before parsing."""
    from app.db import SearchSpace, User
    from app.utils.rbac import check_permission

    try:
        user = await session.get(User, UUID(str(user_id)))
    except (ValueError, TypeError) as exc:
        raise PermissionError("invalid local import actor") from exc
    if user is None or not user.is_active:
        raise PermissionError("inactive local import actor")
    if await session.get(SearchSpace, search_space_id) is None:
        raise PermissionError("unknown local import search space")
    await check_permission(
        session, user, search_space_id, permission, "local import is not authorized"
    )


@asynccontextmanager
async def claim_local_import(session: AsyncSession, request_id: str, instance_id: str):
    """Fence retries with the exact processing timestamp assigned by this worker."""
    owner = {
        "request": request_id,
        "instance": instance_id,
        "lease": datetime.now(UTC).isoformat(timespec="microseconds"),
    }
    claimed = await session.execute(
        text(
            "UPDATE local_import_jobs SET status='processing', updated_at=:lease "
            "WHERE request_id=:request AND instance_id=:instance "
            "AND status IN ('pending','dispatched')"
        ),
        owner,
    )
    await session.commit()
    if not claimed.rowcount:
        yield False
        return
    session.info["local_import_owner"] = owner
    try:
        yield True
    except BaseException:
        await session.rollback()
        await session.execute(
            text("UPDATE local_import_jobs SET status='failed' WHERE " + _OWNED_JOB),
            owner,
        )
        await session.commit()
        raise
    finally:
        session.info.pop("local_import_owner", None)


_OWNED_JOB = (
    "request_id=:request AND instance_id=:instance "
    "AND status='processing' AND updated_at=:lease"
)


async def revalidate_local_import(
    session: AsyncSession,
    user_id: str,
    search_space_id: int,
    instance_id: str | None,
) -> None:
    """Recheck instance, actor and ownership immediately before parsed data lands."""
    if instance_id is None:
        return
    owner = session.info.get("local_import_owner")
    if owner:
        # Hold the SQLite write lock through the business transaction.
        locked = await session.execute(
            text(
                "UPDATE local_import_jobs SET status='processing' WHERE " + _OWNED_JOB
            ),
            owner,
        )
        if not locked.rowcount:
            raise StaleLocalImportError("Local import lease expired")
        if execution_id := session.info.get("local_execution_id"):
            # Commit the terminal state with the document, so late cancellation loses.
            saved = await session.execute(
                text("""UPDATE local_executions
                SET state='completed' WHERE task_id=:id AND instance_id=:instance
                AND state='running'"""),
                {"id": execution_id, "instance": instance_id},
            )
            if not saved.rowcount:
                raise StaleLocalImportError("Local delivery was cancelled")
    if await current_instance_id(session) != instance_id:
        raise RuntimeError("Local import instance changed while parsing")
    await validate_local_import_actor(
        session, user_id, search_space_id, "documents:create"
    )


async def finish_local_import_job(
    session: AsyncSession, request_id: str, instance_id: str
) -> bool:
    """Remove compensation state and staged bytes only after successful commit."""
    from app.infrastructure.tasks.namespace import runtime_task_namespace

    owner = session.info["local_import_owner"]
    if owner["request"] != request_id or owner["instance"] != instance_id:
        raise StaleLocalImportError("Local import owner changed")
    stored = await session.scalar(
        text("SELECT staged_path FROM local_import_jobs WHERE " + _OWNED_JOB),
        owner,
    )
    if stored is None:
        await session.rollback()
        return False
    namespace = runtime_task_namespace()
    root = (namespace.file_root / "imports").resolve()
    candidate = Path(stored)
    if not candidate.is_absolute():
        candidate = namespace.file_root / candidate
    candidate = candidate.resolve()
    cleanup_failed = not candidate.is_relative_to(root)
    if not cleanup_failed:
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            cleanup_failed = True
    if cleanup_failed:
        # Leave the exact relative path in the isolated job table for an
        # operator or later maintenance command to find and remove.
        await session.execute(
            text(
                "UPDATE local_import_jobs SET status='cleanup_failed', "
                "updated_at=:now WHERE " + _OWNED_JOB
            ),
            {**owner, "now": datetime.now(UTC).isoformat()},
        )
        await session.commit()
        return False
    deleted = await session.execute(
        text("DELETE FROM local_import_jobs WHERE " + _OWNED_JOB),
        owner,
    )
    await session.commit()
    return bool(deleted.rowcount)


async def apply_if_current(
    session: AsyncSession,
    document_id: int,
    space_id: int,
    expected_generation: str,
    body: str,
    *,
    metadata: dict | None = None,
) -> bool:
    """Apply parsed content only when ID, space and generation are all current."""
    if not expected_generation:
        return False
    from app.utils.document_converters import generate_content_hash

    body = body or ""
    result = await session.execute(
        update(Document)
        .where(
            Document.id == document_id,
            Document.search_space_id == space_id,
            text(
                "EXISTS (SELECT 1 FROM documents_fts_content_map m "
                "WHERE m.document_id=documents.id AND m.generation=:expected)"
            ).bindparams(expected=expected_generation),
        )
        .values(
            content=body[:512],
            content_hash=generate_content_hash(body, space_id),
            updated_at=datetime.now(UTC),
            content_needs_reindexing=False,
            blocknote_document=null(),
            embedding=None,
        )
        .execution_options(synchronize_session="fetch")
    )
    if result.rowcount != 1:
        return False
    await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    from app.utils.document_converters import create_document_chunks

    for chunk in await create_document_chunks(body):
        chunk.document_id = document_id
        session.add(chunk)
    await session.flush()
    document = await session.get(Document, document_id)
    if document is None:
        return False
    if metadata is not None:
        document.document_metadata = {**(document.document_metadata or {}), **metadata}
    mark_local_content(document, "generated")
    from app.infrastructure.database.local_search import sync_projection

    await sync_projection(session, document, body)
    return True


async def persist_local_import(
    session: AsyncSession,
    *,
    title: str,
    body: str,
    search_space_id: int,
    metadata: dict,
    content_hash: str,
    unique_identifier_hash: str,
    expected_generation: str | None = None,
) -> Document | None:
    """Create/update a parsed file in Local mode without any model call."""
    from sqlalchemy.exc import IntegrityError

    existing = await session.scalar(
        select(Document).where(
            Document.unique_identifier_hash == unique_identifier_hash
        )
    )
    if existing is not None:
        current = await current_generation(session, existing.id)
        if expected_generation is not None and current != expected_generation:
            raise StaleLocalImportError(
                f"document {existing.id} changed before import completed"
            )
        # Older imports may still have the hash of a previous revision.
        if (
            existing.content_hash == content_hash
            and await session.scalar(
                text(
                    "SELECT body FROM documents_fts_content_map WHERE document_id=:id"
                ),
                {"id": existing.id},
            )
            == body
        ):
            if existing.content_needs_reindexing:
                existing.content_needs_reindexing = False
                await session.commit()
            return existing
        # A first upload has no captured generation. Never promote it to
        # an update of a source created while the parser was running.
        if not expected_generation or not await apply_if_current(
            session,
            existing.id,
            search_space_id,
            expected_generation,
            body,
            metadata=metadata,
        ):
            raise StaleLocalImportError("Local import target changed")
        await session.commit()
        return await session.get(Document, existing.id)

    if expected_generation is not None:
        raise StaleLocalImportError("Local import target was deleted")

    document = Document(
        search_space_id=search_space_id,
        title=title,
        document_type=DocumentType.FILE,
        document_metadata=metadata,
        content="",
        embedding=None,
        content_hash=content_hash,
        unique_identifier_hash=unique_identifier_hash,
        blocknote_document=null(),
        content_needs_reindexing=False,
    )
    session.add(document)
    try:
        await session.flush()
    except IntegrityError:
        # Another worker inserted the same source concurrently; only an equal
        # imported body is a deduplicated success, never an unconditional overwrite.
        await session.rollback()
        existing = await session.scalar(
            select(Document).where(
                Document.unique_identifier_hash == unique_identifier_hash
            )
        )
        if existing is not None and existing.content_hash == content_hash:
            return existing
        raise StaleLocalImportError("Conflicting local import") from None
    await save_local_text(session, document, body)
    await session.commit()
    await session.refresh(document)
    return document
