"""Unit tests for two-tier three-state ZenKB collection scope resolution."""

import pytest

from app.services.zenkb_client import ZenKBCollection
from app.services.zenkb_scope import (
    ZenKBScopeViolationError,
    intersect_requested_collections,
    resolve_space_zenkb_scope,
)

C1 = ZenKBCollection(id="11111111-1111-1111-1111-111111111111", title="Product")
C2 = ZenKBCollection(id="22222222-2222-2222-2222-222222222222", title="Engineering")
C3 = ZenKBCollection(
    id="33333333-3333-3333-3333-333333333333", title="Archive", state="archived"
)


def test_disabled_globally_or_client_not_ready():
    res = resolve_space_zenkb_scope(
        zenkb_enabled=False,
        client_ready=True,
        space_collection_ids=None,
        default_collection_ids=(),
        authorized_collections=(C1, C2),
    )
    assert res.enabled is False
    assert res.allowed_ids == ()

    res2 = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=False,
        space_collection_ids=None,
        default_collection_ids=(),
        authorized_collections=(C1, C2),
    )
    assert res2.enabled is False


def test_explicit_empty_list_disables_zenkb_for_space():
    res = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=True,
        space_collection_ids=[],
        default_collection_ids=(C1.id,),
        authorized_collections=(C1, C2),
    )
    assert res.enabled is False
    assert res.reason == "disabled_for_space"
    assert res.allowed_ids == ()


def test_none_inherits_global_or_all_active_authorized():
    # Global default configured
    res_global = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=True,
        space_collection_ids=None,
        default_collection_ids=(C2.id,),
        authorized_collections=(C1, C2, C3),
    )
    assert res_global.enabled is True
    assert res_global.allowed_ids == (C2.id,)

    # Global default empty -> all active authorized collections
    res_all = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=True,
        space_collection_ids=None,
        default_collection_ids=(),
        authorized_collections=(C1, C2, C3),
    )
    assert res_all.enabled is True
    assert res_all.allowed_ids == (C1.id, C2.id)


def test_space_binding_intersects_with_active_authorized_and_filters_stale_ids():
    stale_id = "99999999-9999-9999-9999-999999999999"
    res = resolve_space_zenkb_scope(
        zenkb_enabled=True,
        client_ready=True,
        space_collection_ids=[C1.id, stale_id],
        default_collection_ids=(C2.id,),
        authorized_collections=(C1, C2),
    )
    assert res.enabled is True
    assert res.allowed_ids == (C1.id,)


def test_intersect_requested_collections_enforces_subset_and_blocks_out_of_scope():
    allowed = (C1.id, C2.id)
    assert intersect_requested_collections(None, allowed) == allowed
    assert intersect_requested_collections([], allowed) == allowed
    assert intersect_requested_collections([C2.id], allowed) == (C2.id,)

    with pytest.raises(ZenKBScopeViolationError):
        intersect_requested_collections(
            ["99999999-9999-9999-9999-999999999999"], allowed
        )
