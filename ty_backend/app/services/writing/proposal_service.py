"""HITL proposal approval queue for the v0.4.0 book writing studio (M3-2).

Every structural change an AI job or agent wants to make is first queued as a
``BookProposal`` with ``status="pending"``. Only an explicit author approval
applies it. Chapter-body patches always write an ``ai_pre_apply`` snapshot
before mutating the chapter, so no AI write is unrecoverable.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, inspect, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookEntity, BookProposal
from app.services.writing.entity_service import (
    DuplicateEntityError,
    create_entity,
    update_entity,
)
from app.services.writing.snapshot_service import create_chapter_snapshot
from app.services.writing.stats import recalculate_book_stats
from app.services.writing.word_count import compute_content_hash, count_book_words

PROPOSAL_STATUSES = frozenset({"pending", "approved", "rejected"})
PROPOSAL_TYPES = frozenset(
    {
        "entity_create",
        "entity_update",
        "summary_update",
        "chapter_patch",
        "outline_update",
    }
)
PATCH_MODES = frozenset({"replace_excerpt", "append", "replace_all"})

AI_PRE_APPLY_LABEL = "AI 写入前(采纳提案)"


class ProposalStateError(Exception):
    """Raised when a proposal is no longer pending (HTTP 409)."""


class ProposalConflictError(Exception):
    """Raised when applying a proposal would corrupt book state (HTTP 409)."""


class ProposalNotFoundError(LookupError):
    """Raised when a proposal is not reachable from the supplied book."""


def _now() -> datetime:
    return datetime.now(UTC)


def _merge_payload(payload: dict[str, Any], override: dict[str, Any] | None):
    merged = dict(payload or {})
    if override:
        for key, value in override.items():
            if key in {"expected_version", "summary_is_manual"}:
                continue
            merged[key] = value
    return merged


async def _load_proposal(
    session: AsyncSession, book_id: int, proposal_id: int
) -> BookProposal:
    result = await session.execute(
        select(BookProposal).where(
            BookProposal.id == proposal_id,
            BookProposal.book_id == book_id,
        )
    )
    proposal = result.scalar_one_or_none()
    if proposal is None:
        raise ProposalNotFoundError(
            f"Proposal {proposal_id} does not belong to book {book_id}"
        )
    return proposal


def _ensure_pending(proposal: BookProposal) -> None:
    if proposal.status != "pending":
        raise ProposalStateError(f"Proposal {proposal.id} is already {proposal.status}")


async def _load_proposal_chapter(
    session: AsyncSession, book: Book, proposal: BookProposal
) -> BookChapter:
    if proposal.chapter_id is None:
        raise ProposalConflictError(
            f"Proposal {proposal.id} needs a chapter but none is bound"
        )
    chapter = await session.get(BookChapter, int(proposal.chapter_id))
    if chapter is None or int(chapter.book_id) != int(book.id):
        raise ProposalConflictError(
            f"Chapter {proposal.chapter_id} does not belong to book {book.id}"
        )
    return chapter


def _approved(proposal: BookProposal, user_id: UUID | None) -> None:
    proposal.status = "approved"
    proposal.reviewed_by_id = user_id
    proposal.reviewed_at = _now()


async def _apply_entity_create(
    session: AsyncSession,
    book: Book,
    proposal: BookProposal,
    payload: dict[str, Any],
    user_id: UUID | None,
) -> dict[str, Any]:
    try:
        entity = await create_entity(session, book.id, payload, commit=False)
    except DuplicateEntityError as exc:
        raise ProposalConflictError(str(exc)) from exc
    _approved(proposal, user_id)
    await session.commit()
    return {"proposal": proposal, "entity": entity}


async def _apply_entity_update(
    session: AsyncSession,
    book: Book,
    proposal: BookProposal,
    payload: dict[str, Any],
    user_id: UUID | None,
) -> dict[str, Any]:
    target_id = proposal.target_id or payload.get("target_id")
    if target_id is None:
        raise ProposalConflictError("entity_update proposal needs target_id")
    entity = await session.get(BookEntity, int(target_id))
    if entity is None or int(entity.book_id) != int(book.id):
        raise ProposalConflictError(
            f"Entity {target_id} does not belong to book {book.id}"
        )

    update: dict[str, Any] = {}
    for key in (
        "entity_type",
        "name",
        "aliases",
        "summary",
        "chapter_ids",
        "is_always_inject",
        "sort_order",
        "source_refs",
    ):
        if key in payload:
            update[key] = payload[key]
    if "attributes" in payload:
        # Merge rather than replace: proposals only carry the changed fields.
        merged = dict(entity.attributes or {})
        incoming = payload.get("attributes")
        if not isinstance(incoming, dict):
            raise ProposalConflictError("attributes must be an object")
        merged.update(incoming)
        update["attributes"] = merged
    try:
        updated = await update_entity(
            session, book.id, int(target_id), update, commit=False
        )
    except DuplicateEntityError as exc:
        raise ProposalConflictError(str(exc)) from exc
    except LookupError as exc:
        raise ProposalConflictError(str(exc)) from exc
    _approved(proposal, user_id)
    await session.commit()
    return {"proposal": proposal, "entity": updated}


async def _apply_summary_update(
    session: AsyncSession,
    book: Book,
    proposal: BookProposal,
    payload: dict[str, Any],
    user_id: UUID | None,
    *,
    summary_is_manual: bool | None = None,
) -> dict[str, Any]:
    chapter = await _load_proposal_chapter(session, book, proposal)
    summary = payload.get("summary")
    if summary is None:
        raise ProposalConflictError("summary_update proposal needs a summary")
    chapter.summary = str(summary)
    flag = payload.get("summary_is_manual")
    if flag is None:
        flag = summary_is_manual
    if flag is not None:
        chapter.summary_is_manual = bool(flag)
    chapter.updated_at = _now()
    _approved(proposal, user_id)
    await session.commit()
    return {"proposal": proposal, "chapter": chapter}


def _patch_content(payload: dict[str, Any]) -> str:
    for key in ("replacement_text", "content_md", "content"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    raise ProposalConflictError("chapter_patch proposal needs replacement text")


async def _apply_chapter_patch(
    session: AsyncSession,
    book: Book,
    proposal: BookProposal,
    payload: dict[str, Any],
    user_id: UUID | None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    chapter = await _load_proposal_chapter(session, book, proposal)
    chapter_id = int(chapter.id)
    current_version = int(chapter.version or 1)
    if expected_version is not None and int(expected_version) != current_version:
        raise ProposalConflictError(
            f"Chapter is at version {current_version}, not {expected_version}"
        )

    mode = str(payload.get("mode") or "append").strip().lower()
    if mode not in PATCH_MODES:
        raise ProposalConflictError(f"Unknown chapter patch mode: {mode!r}")

    original_content = chapter.content_md or ""
    replacement = _patch_content(payload)
    if mode == "replace_excerpt":
        excerpt = str(payload.get("original_excerpt") or "")
        if not excerpt:
            raise ProposalConflictError(
                "replace_excerpt proposal needs original_excerpt"
            )
        if excerpt not in original_content:
            raise ProposalConflictError(
                "Original excerpt was not found in the chapter body"
            )
        new_content = original_content.replace(excerpt, replacement, 1)
    elif mode == "append":
        separator = "" if original_content.endswith("\n") else "\n\n"
        new_content = f"{original_content}{separator}{replacement}"
    else:
        new_content = replacement

    # HITL iron rule: snapshot the original body before any AI-applied change.
    await create_chapter_snapshot(
        session,
        chapter,
        trigger="ai_pre_apply",
        label=AI_PRE_APPLY_LABEL,
        created_by_id=user_id,
    )

    values: dict[str, Any] = {
        "content_md": new_content,
        "content_hash": compute_content_hash(new_content),
        "word_count": count_book_words(new_content),
        "version": current_version + 1,
        "updated_at": _now(),
    }
    citations = payload.get("citations")
    if isinstance(citations, dict) and citations:
        merged = dict(chapter.citations_json or {})
        merged.update(citations)
        values["citations_json"] = merged

    result = await session.execute(
        update(BookChapter)
        .where(
            BookChapter.id == chapter_id,
            BookChapter.version == current_version,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await session.rollback()
        raise ProposalConflictError("Chapter version changed while applying proposal")
    await session.refresh(chapter)
    await recalculate_book_stats(session, book)
    _approved(proposal, user_id)
    await session.commit()
    return {"proposal": proposal, "chapter": chapter}


async def _apply_outline_update(
    session: AsyncSession,
    book: Book,
    proposal: BookProposal,
    payload: dict[str, Any],
    user_id: UUID | None,
) -> dict[str, Any]:
    entries = payload.get("chapters")
    if not isinstance(entries, list) or not entries:
        raise ProposalConflictError("outline_update proposal needs chapters")

    append_only = str(payload.get("mode") or "").strip().lower() == "append"
    result = await session.execute(
        select(BookChapter)
        .where(BookChapter.book_id == book.id)
        .order_by(BookChapter.order_index, BookChapter.id)
    )
    chapters = list(result.scalars().all())
    by_key = {chapter.chapter_key: chapter for chapter in chapters}
    next_order = len(chapters)
    created_ids: list[int] = []
    remapped_keys: dict[str, str] = {}
    new_chapters_by_orig_key: dict[str, BookChapter] = {}

    for entry in entries:
        if not isinstance(entry, dict):
            raise ProposalConflictError("outline_update chapters must be objects")
        orig_key = str(entry.get("chapter_key") or "").strip()
        if not orig_key:
            raise ProposalConflictError("outline_update chapter needs chapter_key")

        if not append_only and orig_key in by_key:
            existing = by_key[orig_key]
            if "outline_brief" in entry:
                existing.outline_brief = entry.get("outline_brief")
            if "beat_sheet" in entry:
                existing.beat_sheet = list(entry.get("beat_sheet") or [])
            if "title" in entry and str(entry.get("title") or "").strip():
                existing.title = str(entry["title"]).strip()
            if "status" in entry and entry.get("status"):
                existing.status = str(entry["status"])
            existing.updated_at = _now()
            continue

        # In append mode, auto-remap colliding chapter_key instead of overwriting.
        chapter_key = orig_key
        if chapter_key in by_key:
            suffix = 2
            while f"{orig_key}-{suffix}" in by_key:
                suffix += 1
            chapter_key = f"{orig_key}-{suffix}"
        remapped_keys[orig_key] = chapter_key

        raw_parent_key = str(entry.get("parent_key") or "").strip() or None
        parent_chapter: BookChapter | None = None
        if raw_parent_key:
            mapped_parent = remapped_keys.get(raw_parent_key, raw_parent_key)
            parent_chapter = by_key.get(mapped_parent)

        title = str(entry.get("title") or chapter_key).strip()
        level = int(
            entry.get("level")
            or (parent_chapter.level + 1 if parent_chapter is not None else 1)
        )
        chapter = BookChapter(
            book_id=book.id,
            parent_id=int(parent_chapter.id) if parent_chapter is not None else None,
            chapter_key=chapter_key,
            node_kind=str(entry.get("node_kind") or "chapter"),
            order_index=next_order,
            level=level,
            title=title,
            status=str(entry.get("status") or ("outlined" if append_only else "idea")),
            outline_brief=entry.get("outline_brief"),
            beat_sheet=list(entry.get("beat_sheet") or []),
            content_md="",
            summary=None,
            summary_is_manual=False,
            citations_json={},
            word_count=0,
            target_word_count=entry.get("target_word_count"),
            content_hash="",
            version=1,
        )
        session.add(chapter)
        await session.flush()
        by_key[chapter_key] = chapter
        new_chapters_by_orig_key[orig_key] = chapter
        created_ids.append(chapter.id)
        next_order += 1

    # Persist deferred sources_to_create in the same transaction on approval.
    raw_sources = payload.get("sources_to_create")
    if isinstance(raw_sources, list):
        from app.db import BookChapterSource

        for src in raw_sources:
            if not isinstance(src, dict):
                continue
            bind_orig_key = src.get("chapter_key")
            bind_ch = (
                new_chapters_by_orig_key.get(str(bind_orig_key))
                if bind_orig_key
                else None
            )
            ch_id = int(bind_ch.id) if bind_ch is not None else None
            src_type = str(src.get("source_type") or "manual_snippet")
            src_ref = src.get("source_ref_id")
            if src_ref:
                dup_stmt = select(BookChapterSource).where(
                    BookChapterSource.book_id == book.id,
                    BookChapterSource.source_type == src_type,
                    BookChapterSource.source_ref_id == str(src_ref),
                )
                if ch_id is None:
                    dup_stmt = dup_stmt.where(BookChapterSource.chapter_id.is_(None))
                else:
                    dup_stmt = dup_stmt.where(BookChapterSource.chapter_id == ch_id)
                if (await session.execute(dup_stmt)).scalar_one_or_none() is not None:
                    continue
            new_src = BookChapterSource(
                book_id=book.id,
                chapter_id=ch_id,
                source_type=src_type,
                source_ref_id=str(src_ref) if src_ref is not None else None,
                citation_key=src.get("citation_key"),
                title=str(src.get("title") or "研究素材")[:500],
                excerpt=str(src.get("excerpt") or ""),
                locator=src.get("locator")
                if isinstance(src.get("locator"), dict)
                else None,
                usage_role=str(src.get("usage_role") or "evidence"),
                author_note=src.get("author_note"),
            )
            session.add(new_src)
            await session.flush()
            if not new_src.citation_key:
                new_src.citation_key = f"src-{new_src.id}"

    await recalculate_book_stats(session, book)
    _approved(proposal, user_id)
    await session.commit()
    return {
        "proposal": proposal,
        "created_chapter_ids": created_ids,
    }


async def list_proposals(
    session: AsyncSession,
    book_id: int,
    *,
    status: str | None = None,
    chapter_id: int | None = None,
    proposal_type: str | None = None,
) -> tuple[list[BookProposal], int]:
    """Return the filtered queue plus the book's total pending count."""
    if status is not None and status not in PROPOSAL_STATUSES:
        raise ValueError(f"Unknown proposal status: {status!r}")
    if proposal_type is not None and proposal_type not in PROPOSAL_TYPES:
        raise ValueError(f"Unknown proposal type: {proposal_type!r}")

    filters = [BookProposal.book_id == book_id]
    if status is not None:
        filters.append(BookProposal.status == status)
    if chapter_id is not None:
        filters.append(BookProposal.chapter_id == int(chapter_id))
    if proposal_type is not None:
        filters.append(BookProposal.proposal_type == proposal_type)

    result = await session.execute(
        select(BookProposal)
        .where(*filters)
        .order_by(BookProposal.created_at.desc(), BookProposal.id.desc())
    )
    items = list(result.scalars().all())

    pending_count = (
        await session.execute(
            select(func.count()).select_from(
                select(BookProposal.id)
                .where(
                    BookProposal.book_id == book_id,
                    BookProposal.status == "pending",
                )
                .subquery()
            )
        )
    ).scalar() or 0
    return items, int(pending_count)


async def apply_proposal(
    session: AsyncSession,
    book: Book,
    proposal_id: int,
    *,
    user_id: UUID | None,
    payload_override: dict[str, Any] | None = None,
    expected_version: int | None = None,
    summary_is_manual: bool | None = None,
) -> dict[str, Any]:
    """Apply one pending proposal atomically, rolling back on any conflict."""
    # Routes pass an attached Book, but callers/tests may pass a detached one
    # (possibly expired after a failed attempt). Read the identity without
    # triggering a lazy load, then reload so aggregate counters persist.
    identity = inspect(book).identity
    book_id = int(identity[0]) if identity else int(book.id)
    attached = await session.get(Book, book_id)
    if attached is not None:
        book = attached
    proposal = await _load_proposal(session, book_id, proposal_id)
    _ensure_pending(proposal)
    if proposal.proposal_type not in PROPOSAL_TYPES:
        raise ProposalConflictError(
            f"Unknown proposal type: {proposal.proposal_type!r}"
        )

    payload = _merge_payload(proposal.payload, payload_override)

    try:
        if proposal.proposal_type == "entity_create":
            return await _apply_entity_create(session, book, proposal, payload, user_id)
        if proposal.proposal_type == "entity_update":
            return await _apply_entity_update(session, book, proposal, payload, user_id)
        if proposal.proposal_type == "summary_update":
            return await _apply_summary_update(
                session,
                book,
                proposal,
                payload,
                user_id,
                summary_is_manual=summary_is_manual,
            )
        if proposal.proposal_type == "chapter_patch":
            return await _apply_chapter_patch(
                session,
                book,
                proposal,
                payload,
                user_id,
                expected_version=expected_version,
            )
        return await _apply_outline_update(session, book, proposal, payload, user_id)
    except (ProposalConflictError, ProposalNotFoundError, ProposalStateError):
        await session.rollback()
        raise


async def reject_proposal(
    session: AsyncSession,
    book: Book,
    proposal_id: int,
    *,
    user_id: UUID | None,
) -> BookProposal:
    """Reject one pending proposal without touching book state."""
    proposal = await _load_proposal(session, book.id, proposal_id)
    _ensure_pending(proposal)
    proposal.status = "rejected"
    proposal.reviewed_by_id = user_id
    proposal.reviewed_at = _now()
    await session.commit()
    return proposal


__all__ = [
    "AI_PRE_APPLY_LABEL",
    "PATCH_MODES",
    "PROPOSAL_STATUSES",
    "PROPOSAL_TYPES",
    "ProposalConflictError",
    "ProposalNotFoundError",
    "ProposalStateError",
    "apply_proposal",
    "list_proposals",
    "reject_proposal",
]
