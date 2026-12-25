"""Pydantic schemas for the Reader Layer REST API (v0.3.0 M2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.translation import BlockTranslationRead


class ReaderItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_space_id: int
    source_type: str
    source_id: str
    source_collection_id: str | None = None
    source_revision_id: str | None = None
    title: str
    author: str | None = None
    kind: str
    format: str
    source_lang: str = "auto"
    parse_status: str
    parse_error: str | None = None
    total_chapters: int = 0
    total_blocks: int = 0
    item_metadata: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # User-specific values hydrated from reading_progress by list/get handlers.
    reading_progress_percent: float | None = None
    progress_percent: float | None = None
    last_chapter_id: int | None = None
    last_block_id: int | None = None
    last_chapter_title: str | None = None
    last_read_at: datetime | None = None


class ReaderItemListResponse(BaseModel):
    items: list[ReaderItemRead] = Field(default_factory=list)
    total: int = 0


class ReaderOpenRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    search_space_id: int
    source_type: str
    source_id: str
    revision_id: str | None = None
    page: int | None = Field(default=None, ge=1)
    start_line: int | None = Field(default=None, ge=1)
    chunk_id: str | None = None
    quote: str | None = Field(default=None, max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _accept_frontend_aliases(cls, data: Any) -> Any:
        """Accept both API names and compact query names from ``/reader/open``."""

        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        if "source_type" not in normalized and "source" in normalized:
            normalized["source_type"] = normalized["source"]
        if "source_id" not in normalized and "doc_id" in normalized:
            normalized["source_id"] = normalized["doc_id"]
        if "revision_id" not in normalized and "rev" in normalized:
            normalized["revision_id"] = normalized["rev"]
        if "start_line" not in normalized and "line" in normalized:
            normalized["start_line"] = normalized["line"]
        return normalized


class ReaderOpenResponse(BaseModel):
    item_id: int
    parse_status: str
    initial_chapter_id: int | None = None
    initial_block_id: int | None = None
    parse_error: str | None = None


class ReaderImportUrlRequest(BaseModel):
    search_space_id: int
    url: str = Field(min_length=1, max_length=2048)
    also_index_to_kb: bool = False


class ReaderChapterNode(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reader_item_id: int
    parent_id: int | None = None
    chapter_key: str
    order_index: int
    level: int
    title: str
    locator: dict[str, Any] | None = None
    block_count: int = 0
    char_count: int = 0
    translation_status: str | None = None
    children: list[ReaderChapterNode] = Field(default_factory=list)


ReaderChapterNode.model_rebuild()


class ReaderTocResponse(BaseModel):
    item_id: int
    chapters: list[ReaderChapterNode] = Field(default_factory=list)
    total_chapters: int = 0
    stale: bool = False
    latest_revision_id: str | None = None


class ReaderSyncResponse(BaseModel):
    item_id: int
    synced: bool = True
    source_revision_id: str | None = None
    latest_revision_id: str | None = None
    inherited_translations: int = 0
    preserved_user_edits: int = 0
    preserved_annotations: int = 0
    orphaned_annotations: int = 0
    total_chapters: int = 0
    total_blocks: int = 0


class ReaderBlockRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    reader_item_id: int
    chapter_id: int
    order_index: int
    block_type: str
    source_text: str
    content_hash: str
    locator: dict[str, Any] | None = None
    translatable: bool = True
    translation: BlockTranslationRead | None = None


class ReaderChapterBlocksResponse(BaseModel):
    item_id: int
    chapter_id: int
    chapter_title: str
    blocks: list[ReaderBlockRead] = Field(default_factory=list)
    prev_chapter_id: int | None = None
    next_chapter_id: int | None = None
    prev_chapter_title: str | None = None
    next_chapter_title: str | None = None


class ReadingProgressRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    reader_item_id: int
    last_chapter_id: int | None = None
    last_block_id: int | None = None
    progress_percent: float = 0.0
    bookmarks: list[dict[str, Any]] = Field(default_factory=list)
    view_prefs: dict[str, Any] = Field(default_factory=dict)
    last_read_at: datetime | None = None


class ReadingProgressUpdate(BaseModel):
    last_chapter_id: int | None = None
    last_block_id: int | None = None
    progress_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    bookmarks: list[dict[str, Any]] | None = None
    view_prefs: dict[str, Any] | None = None


class ReaderDeleteResponse(BaseModel):
    message: str
    item_id: int


class ReaderAnnotationCreate(BaseModel):
    block_id: int
    target_side: str = "source"
    target_lang: str | None = None
    translation_style: str | None = None
    quote_text: str = Field(min_length=1, max_length=4000)
    start_offset: int | None = None
    end_offset: int | None = None
    color: str = "amber"
    kind: str = "note"
    note_text: str = Field(default="", max_length=8000)
    tags: list[str] = Field(default_factory=list)


class ReaderAnnotationUpdate(BaseModel):
    color: str | None = None
    kind: str | None = None
    note_text: str | None = Field(default=None, max_length=8000)
    tags: list[str] | None = None
    quote_text: str | None = Field(default=None, min_length=1, max_length=4000)


class ReaderAnnotationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_space_id: int
    reader_item_id: int
    chapter_id: int | None = None
    block_id: int | None = None
    created_by_id: str | None = None
    target_side: str = "source"
    target_lang: str | None = None
    translation_style: str | None = None
    quote_text: str
    content_hash: str
    start_offset: int | None = None
    end_offset: int | None = None
    color: str = "amber"
    kind: str = "note"
    note_text: str = ""
    tags: list[str] = Field(default_factory=list)
    is_orphaned: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None
    item_title: str | None = None
    item_source_type: str | None = None
    chapter_title: str | None = None
    locator: dict[str, Any] | None = None


class ReaderAnnotationListResponse(BaseModel):
    items: list[ReaderAnnotationRead] = Field(default_factory=list)
    total: int = 0


class ReaderCitationNeighbor(BaseModel):
    block_id: int
    order_index: int
    source_text: str


class ReaderCitationResolveResponse(BaseModel):
    reader_item_id: int
    item_title: str
    item_author: str | None = None
    source_type: str
    format: str
    chapter_id: int | None = None
    chapter_title: str | None = None
    block_id: int | None = None
    order_index: int | None = None
    source_text: str
    translation: BlockTranslationRead | None = None
    neighbors: list[ReaderCitationNeighbor] = Field(default_factory=list)
    annotations: list[ReaderAnnotationRead] = Field(default_factory=list)
    locator: dict[str, Any] = Field(default_factory=dict)
    is_orphaned: bool = False
