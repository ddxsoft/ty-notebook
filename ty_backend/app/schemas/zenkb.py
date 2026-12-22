"""Pydantic schemas for the Taiyi ZenKB proxy routes."""

from typing import Literal

from pydantic import BaseModel, Field


class ZenKBCollectionItem(BaseModel):
    id: str
    title: str
    state: str = "active"


class ZenKBStatusResponse(BaseModel):
    enabled: bool
    ready: bool
    contract_version: str | None = None
    supports_documents_list: bool = False
    reason: str | None = None
    scope_reason: str | None = None
    space_enabled: bool = False
    space_collection_ids: list[str] | None = None
    allowed_collection_ids: list[str] = Field(default_factory=list)
    collections: list[ZenKBCollectionItem] = Field(default_factory=list)


class ZenKBDocumentItem(BaseModel):
    document_id: str
    revision_id: str | None = None
    collection_id: str
    collection_title: str | None = None
    title: str
    media_type: str | None = None
    source_kind: str = "article"
    page_count: int | None = None
    char_count: int | None = None
    tags: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    # M2 placeholder fields (fixed to None in M1 for forward-compatible API)
    reader_item_id: int | None = None
    reading_progress_percent: float | None = None
    translation_status: str | None = None


class ZenKBDocumentListResponse(BaseModel):
    supported: bool
    reason: str = "ok"
    contract_version: str | None = None
    items: list[ZenKBDocumentItem] = Field(default_factory=list)
    next_cursor: str | None = None
    total: int | None = None
    allowed_collection_ids: list[str] = Field(default_factory=list)
    collections: list[ZenKBCollectionItem] = Field(default_factory=list)


class ZenKBCitationResolveRequest(BaseModel):
    search_space_id: int
    reference: str = Field(min_length=1)
    before: int = Field(default=0, ge=0, le=2)
    after: int = Field(default=0, ge=0, le=2)


class ZenKBFeedbackRequest(BaseModel):
    search_space_id: int
    request_id: str = Field(min_length=1)
    chunk_id: str = Field(min_length=1)
    relevance: Literal["relevant", "irrelevant"]
