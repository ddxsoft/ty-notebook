"""Pydantic schemas for the Reader translation API (v0.3.0 M3)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

TranslationStyle = Literal["standard", "academic", "literal"]


class BlockTranslationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    translated_text: str
    target_lang: str
    style: str
    provider: str
    model_name: str
    is_user_edited: bool = False
    updated_at: datetime | None = None


class TranslateStreamRequest(BaseModel):
    block_ids: list[int] = Field(min_length=1)
    target_lang: str = Field(default="zh-CN", min_length=2, max_length=16)
    style: TranslationStyle = "standard"
    force: bool = False


class SaveBlockTranslationRequest(BaseModel):
    translated_text: str = Field(min_length=1)
    target_lang: str = Field(default="zh-CN", min_length=2, max_length=16)
    style: TranslationStyle = "standard"

    @field_validator("translated_text")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("translated_text must not be blank")
        return value


class TranslationStatusResponse(BaseModel):
    enabled: bool
    ready: bool
    provider: str
    model_name: str = ""
    reason: str = ""


class GlossaryTermCreate(BaseModel):
    search_space_id: int
    reader_item_id: int | None = None
    source_term: str = Field(min_length=1, max_length=500)
    target_term: str = Field(min_length=1, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)

    @field_validator("source_term", "target_term")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("glossary term must not be blank")
        return cleaned

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class GlossaryTermRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    search_space_id: int
    reader_item_id: int | None = None
    source_term: str
    target_term: str
    notes: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class TranslationJobCreateRequest(BaseModel):
    chapter_id: int | None = None
    target_lang: str = Field(default="zh-CN", min_length=2, max_length=16)
    style: TranslationStyle = "standard"
    skip_references: bool = True
    skip_user_edited: bool = True
    dry_run: bool = False


class TranslationJobRead(BaseModel):
    can_retry_paid: bool = False
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    search_space_id: int
    reader_item_id: int
    chapter_id: int | None = None
    target_lang: str
    style: str
    status: str
    total_blocks: int = 0
    completed_blocks: int = 0
    skipped_blocks: int = 0
    failed_blocks: int = 0
    celery_task_id: str | None = None
    error_message: str | None = None
    created_by_id: UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    estimated_chars: int = 0


class TranslationJobEstimate(BaseModel):
    dry_run: bool = True
    total_blocks: int = 0
    estimated_chars: int = 0
