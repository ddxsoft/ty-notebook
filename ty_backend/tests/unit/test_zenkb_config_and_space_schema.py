"""Unit tests for ZenKB config defaults and SearchSpace three-state collection schema."""

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.config import Config
from app.db import SearchSpace
from app.schemas.search_space import (
    SearchSpaceCreate,
    SearchSpaceRead,
    SearchSpaceUpdate,
)


def test_config_exposes_zenkb_settings_with_safe_defaults():
    assert hasattr(Config, "ZENKB_ENABLED")
    assert hasattr(Config, "ZENKB_BASE_URL")
    assert hasattr(Config, "ZENKB_API_TOKEN")
    assert hasattr(Config, "ZENKB_COLLECTION_IDS")
    assert hasattr(Config, "ZENKB_SEARCH_DEADLINE_MS")
    assert hasattr(Config, "ZENKB_ALLOW_DEGRADED")
    assert isinstance(Config.ZENKB_COLLECTION_IDS, tuple)
    assert 1000 <= Config.ZENKB_SEARCH_DEADLINE_MS <= 30000


def test_search_space_model_has_nullable_zenkb_collection_ids_column():
    col = SearchSpace.__table__.columns["zenkb_collection_ids"]
    assert col.nullable is True


def test_search_space_schema_supports_three_states_and_validates_uuids():
    u1, u2 = str(uuid4()), str(uuid4())

    # State 1: None (inherit global)
    c_inherit = SearchSpaceCreate(name="Default")
    assert c_inherit.zenkb_collection_ids is None

    # State 2: [] (explicitly disabled)
    u_disabled = SearchSpaceUpdate(zenkb_collection_ids=[])
    assert u_disabled.zenkb_collection_ids == []

    # State 3: deduplicated normalized UUIDs
    u_bound = SearchSpaceUpdate(zenkb_collection_ids=[u1.upper(), u2, u1])
    assert u_bound.zenkb_collection_ids == [u1.lower(), u2.lower()]

    # Invalid UUID rejected
    with pytest.raises(ValidationError):
        SearchSpaceUpdate(zenkb_collection_ids=["not-a-uuid"])

    assert "zenkb_collection_ids" in SearchSpaceRead.model_fields


def test_alembic_migration_revises_init_baseline():
    migrations_dir = Path("alembic/versions")
    matches = list(migrations_dir.glob("*add_searchspace_zenkb_collection_ids.py"))
    assert len(matches) == 1
    source = matches[0].read_text(encoding="utf-8")
    assert "down_revision" in source
    assert "86ef51dfe776" in source
    assert "zenkb_collection_ids" in source
