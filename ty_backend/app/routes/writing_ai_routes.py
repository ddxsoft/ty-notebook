"""M2 AI writing endpoints: inline rewrite and outline suggestion (SSE)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.new_chat.context import CitationRegistry
from app.config import config
from app.db import Book, BookChapter, Permission, User, get_async_session
from app.services.writing.context_assembler import assemble_book_context
from app.services.writing.inline_ai_service import (
    InlineEditAction,
    format_sse,
    prepare_inline_edit_inputs,
    stream_inline_edit,
    stream_outline_suggest,
)
from app.users import current_active_user
from app.utils.rbac import check_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/books", tags=["books-ai"])
writing_ai_router = router

_UPDATE_MESSAGE = "You don't have permission to edit this book"


async def _require_writing_enabled() -> None:
    if not config.WRITING_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing is disabled")


async def _require_writing_ai_enabled() -> None:
    if not config.WRITING_AI_ENABLED:
        raise HTTPException(status_code=503, detail="Book writing AI is disabled")


class InlineEditRequest(BaseModel):
    """One inline rewrite request over a text selection."""

    selected_text: str = Field(min_length=1, max_length=20000)
    action: InlineEditAction
    custom_instruction: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _require_custom_instruction(self) -> InlineEditRequest:
        if self.action == "custom" and not (self.custom_instruction or "").strip():
            raise ValueError("custom_instruction is required for the custom action")
        return self


class OutlineSuggestRequest(BaseModel):
    """One outline suggestion request."""

    topic: str = Field(min_length=1, max_length=2000)
    chapter_id: int | None = None


async def _load_book_with_permission(
    session: AsyncSession,
    user: User,
    book_id: int,
) -> Book:
    book = (
        await session.execute(select(Book).where(Book.id == book_id))
    ).scalar_one_or_none()
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    await check_permission(
        session,
        user,
        book.search_space_id,
        Permission.DOCUMENTS_UPDATE.value,
        _UPDATE_MESSAGE,
    )
    return book


async def _load_chapter(
    session: AsyncSession,
    book: Book,
    chapter_id: int,
) -> BookChapter:
    chapter = (
        await session.execute(
            select(BookChapter).where(
                BookChapter.id == chapter_id,
                BookChapter.book_id == book.id,
            )
        )
    ).scalar_one_or_none()
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    return chapter


def _streaming_response(
    events: AsyncGenerator[tuple[str, dict], None],
    *,
    on_cancel: str,
) -> StreamingResponse:
    async def event_stream():
        try:
            async for event, payload in events:
                yield format_sse(event, payload)
        except asyncio.CancelledError:
            logger.info("Writing AI stream cancelled: %s", on_cancel)
            raise
        finally:
            await events.aclose()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/{book_id}/chapters/{chapter_id}/ai/inline-edit",
    dependencies=[
        Depends(_require_writing_enabled),
        Depends(_require_writing_ai_enabled),
    ],
)
async def inline_edit(
    book_id: int,
    chapter_id: int,
    payload: InlineEditRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Stream one inline rewrite (7 actions) as SSE start/citation_map/delta/done."""
    book = await _load_book_with_permission(session, user, book_id)
    chapter = await _load_chapter(session, book, chapter_id)
    registry = CitationRegistry()
    assembled, evidence_text, evidence_citations = await prepare_inline_edit_inputs(
        session,
        book=book,
        chapter=chapter,
        selected_text=payload.selected_text,
        action=payload.action,
        citation_registry=registry,
    )

    events = stream_inline_edit(
        None,
        book=book,
        chapter=chapter,
        selected_text=payload.selected_text,
        action=payload.action,
        custom_instruction=payload.custom_instruction,
        citation_registry=registry,
        preassembled=assembled,
        precollected_evidence=(evidence_text, evidence_citations),
    )
    return _streaming_response(
        events, on_cancel=f"inline-edit book={book_id} chapter={chapter_id}"
    )


@router.post(
    "/{book_id}/ai/outline-suggest",
    dependencies=[
        Depends(_require_writing_enabled),
        Depends(_require_writing_ai_enabled),
    ],
)
async def outline_suggest(
    book_id: int,
    payload: OutlineSuggestRequest,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(current_active_user),
):
    """Stream two structured outline directions as SSE."""
    book = await _load_book_with_permission(session, user, book_id)
    chapter = (
        await _load_chapter(session, book, payload.chapter_id)
        if payload.chapter_id is not None
        else None
    )
    registry = CitationRegistry()
    assembled = await assemble_book_context(
        session,
        book=book,
        chapter=chapter,
        selection_text=payload.topic,
        citation_registry=registry,
    )

    events = stream_outline_suggest(
        None,
        book=book,
        topic=payload.topic,
        chapter=chapter,
        citation_registry=registry,
        preassembled=assembled,
    )
    return _streaming_response(events, on_cancel=f"outline-suggest book={book_id}")
