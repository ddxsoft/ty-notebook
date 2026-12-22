"""Two-tier, three-state ZenKB collection scope resolution and enforcement."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.services.zenkb_client import ZenKBCollection


class ZenKBScopeViolationError(ValueError):
    """Raised when a requested collection_ids list has no overlap with allowed scope."""


@dataclass(frozen=True, slots=True)
class ZenKBScopeDecision:
    enabled: bool
    allowed_collections: tuple[ZenKBCollection, ...]
    allowed_ids: tuple[str, ...]
    reason: str


def resolve_space_zenkb_scope(
    *,
    zenkb_enabled: bool,
    client_ready: bool,
    space_collection_ids: Sequence[str] | None,
    default_collection_ids: Sequence[str],
    authorized_collections: Sequence[ZenKBCollection],
) -> ZenKBScopeDecision:
    """Resolve effective ZenKB collections for a SearchSpace.

    Three-state semantics for `space_collection_ids`:
    - `None`: inherit global `default_collection_ids` (or all active authorized if empty)
    - `[]`: explicitly disable ZenKB for this space
    - `[uuid, ...]`: restrict to the intersection with active authorized collections
    """
    if not zenkb_enabled:
        return ZenKBScopeDecision(False, (), (), "disabled_globally")
    if not client_ready:
        return ZenKBScopeDecision(False, (), (), "client_not_ready")

    active_by_id = {
        c.id.lower(): c for c in authorized_collections if c.state == "active"
    }
    if not active_by_id:
        return ZenKBScopeDecision(False, (), (), "no_authorized_collections")

    if space_collection_ids is not None:
        if len(space_collection_ids) == 0:
            return ZenKBScopeDecision(False, (), (), "disabled_for_space")
        candidates = [
            cid.strip().lower() for cid in space_collection_ids if cid.strip()
        ]
    elif default_collection_ids:
        candidates = [
            cid.strip().lower() for cid in default_collection_ids if cid.strip()
        ]
    else:
        candidates = list(active_by_id.keys())

    resolved: list[ZenKBCollection] = []
    seen: set[str] = set()
    for cid in candidates:
        col = active_by_id.get(cid)
        if col is not None and cid not in seen:
            seen.add(cid)
            resolved.append(col)

    if not resolved:
        return ZenKBScopeDecision(False, (), (), "no_matching_collections")

    return ZenKBScopeDecision(
        enabled=True,
        allowed_collections=tuple(resolved),
        allowed_ids=tuple(c.id for c in resolved),
        reason="ok",
    )


def intersect_requested_collections(
    requested: Sequence[str] | None,
    allowed_ids: Sequence[str],
) -> tuple[str, ...]:
    """Converge LLM-requested collection IDs to a strict subset of `allowed_ids`."""
    allowed_tuple = tuple(cid.strip().lower() for cid in allowed_ids if cid.strip())
    if not requested:
        return allowed_tuple

    allowed_set = set(allowed_tuple)
    filtered: list[str] = []
    seen: set[str] = set()
    for raw in requested:
        cid = str(raw).strip().lower()
        if cid in allowed_set and cid not in seen:
            seen.add(cid)
            filtered.append(cid)

    if not filtered:
        raise ZenKBScopeViolationError(
            "None of the requested collection_ids are permitted in this search space."
        )
    return tuple(filtered)
