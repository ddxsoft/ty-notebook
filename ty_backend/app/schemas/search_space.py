import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from .base import IDModel, TimestampModel


def _normalize_zenkb_collection_ids(
    value: list[str] | None,
) -> list[str] | None:
    if value is None:
        return None
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in value:
        canonical = str(uuid.UUID(str(raw).strip())).lower()
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)
    return normalized


class SearchSpaceBase(BaseModel):
    name: str
    description: str | None = None


class SearchSpaceCreate(SearchSpaceBase):
    # Optional on create, will use defaults if not provided
    citations_enabled: bool = True
    qna_custom_instructions: str | None = None
    zenkb_collection_ids: list[str] | None = None

    @field_validator("zenkb_collection_ids")
    @classmethod
    def normalize_zenkb_collection_ids(
        cls, value: list[str] | None
    ) -> list[str] | None:
        return _normalize_zenkb_collection_ids(value)


class SearchSpaceUpdate(BaseModel):
    # All fields optional on update - only send what you want to change
    name: str | None = None
    description: str | None = None
    citations_enabled: bool | None = None
    qna_custom_instructions: str | None = None
    zenkb_collection_ids: list[str] | None = None

    @field_validator("zenkb_collection_ids")
    @classmethod
    def normalize_zenkb_collection_ids(
        cls, value: list[str] | None
    ) -> list[str] | None:
        return _normalize_zenkb_collection_ids(value)


class SearchSpaceRead(SearchSpaceBase, IDModel, TimestampModel):
    id: int
    created_at: datetime
    user_id: uuid.UUID
    # QnA configuration
    citations_enabled: bool
    qna_custom_instructions: str | None = None
    zenkb_collection_ids: list[str] | None = None

    model_config = ConfigDict(from_attributes=True)


class SearchSpaceWithStats(SearchSpaceRead):
    """Extended search space info with member count and ownership status."""

    member_count: int = 1
    is_owner: bool = False
