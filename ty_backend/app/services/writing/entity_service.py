"""双模真相库实体 CRUD 与「本书覆盖空间」两级术语融合(M2-1)。

设计约束:
- 实体类型覆盖非虚构 5 类与兼容小说的 5 类,统一落在 ``book_entities``;
- 章节绑定必须属于当前书,禁止跨书脏绑定;
- 同书同类型重名由数据库唯一约束兜底,服务层转为 ``DuplicateEntityError``;
- ``attributes`` 仅校验各类型已约定了结构字段的类型,未知扩展字段原样保留;
- 合并术语以 ``name.lower()`` 为键,本书术语优先覆盖空间全局术语。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import BookChapter, BookEntity, ReaderGlossaryTerm

NONFICTION_ENTITY_TYPES = (
    "glossary",
    "concept",
    "argument",
    "case",
    "figure_formula",
)
FICTION_ENTITY_TYPES = (
    "character",
    "world_rule",
    "location",
    "faction",
    "timeline",
)
ALL_ENTITY_TYPES = NONFICTION_ENTITY_TYPES + FICTION_ENTITY_TYPES

_ALL_ENTITY_TYPE_SET = frozenset(ALL_ENTITY_TYPES)

_CREATE_FIELDS = frozenset(
    {
        "entity_type",
        "name",
        "aliases",
        "summary",
        "attributes",
        "chapter_ids",
        "is_always_inject",
        "sort_order",
        "source_refs",
    }
)
_UPDATE_FIELDS = _CREATE_FIELDS

_ATTRIBUTE_STRING_FIELDS: dict[str, tuple[str, ...]] = {
    "glossary": ("target_term", "definition", "preferred_usage"),
    "argument": ("claim", "evidence_status", "chapter_anchor"),
    "case": ("subject", "takeaway"),
    "figure_formula": ("ref_label", "latex_or_caption", "first_chapter_key"),
    "character": (
        "role",
        "appearance",
        "personality",
        "motivation",
        "flaw",
        "voice_notes",
    ),
    "world_rule": ("domain", "constraint", "cost_or_limit"),
    "timeline": ("chapter_key",),
}
_ATTRIBUTE_STRING_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "glossary": ("forbidden_translations",),
    "argument": ("counter_arguments",),
    "timeline": ("participants",),
}
_ATTRIBUTE_OBJECT_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "character": ("arc_stages", "relations"),
}
_ATTRIBUTE_INT_FIELDS: dict[str, tuple[str, ...]] = {
    "timeline": ("timeline_order",),
}
_ATTRIBUTE_STRING_OR_STRING_LIST_FIELDS: dict[str, tuple[str, ...]] = {
    "world_rule": ("exceptions",),
    "timeline": ("consequences",),
}
_ATTRIBUTE_STRING_OR_NUMBER_FIELDS: dict[str, tuple[str, ...]] = {
    "case": ("year_or_period",),
    "timeline": ("story_time",),
}
_ATTRIBUTE_JSON_VALUE_FIELDS: dict[str, tuple[str, ...]] = {
    "case": ("key_data",),
}


class DuplicateEntityError(Exception):
    """Raised when the same book/type/name already exists."""


def _clean_entity_type(value: Any) -> str:
    entity_type = str(value or "").strip().lower()
    if entity_type not in _ALL_ENTITY_TYPE_SET:
        raise ValueError(f"Unknown entity type: {value!r}")
    return entity_type


def _clean_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        raise ValueError("Entity name must not be empty")
    if len(name) > 300:
        raise ValueError("Entity name must be at most 300 characters")
    return name


def _clean_aliases(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        raise ValueError("aliases must be a list of strings")
    aliases: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str):
            raise ValueError("aliases must contain only strings")
        alias = raw.strip()
        if not alias:
            continue
        key = alias.casefold()
        if key in seen:
            continue
        seen.add(key)
        aliases.append(alias)
    return aliases


def _clean_summary(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _validate_attributes(entity_type: str, attributes: dict[str, Any]) -> None:
    for field in _ATTRIBUTE_STRING_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"attributes.{field} must be a string")

    for field in _ATTRIBUTE_STRING_LIST_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise ValueError(f"attributes.{field} must be a list of strings")

    for field in _ATTRIBUTE_OBJECT_LIST_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if not isinstance(value, list) or not all(
            isinstance(item, dict) for item in value
        ):
            raise ValueError(f"attributes.{field} must be a list of objects")

    for field in _ATTRIBUTE_INT_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"attributes.{field} must be an integer")

    for field in _ATTRIBUTE_STRING_OR_STRING_LIST_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if isinstance(value, str):
            continue
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            continue
        raise ValueError(f"attributes.{field} must be a string or a list of strings")

    for field in _ATTRIBUTE_STRING_OR_NUMBER_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if isinstance(value, str):
            continue
        if isinstance(value, int | float) and not isinstance(value, bool):
            continue
        raise ValueError(f"attributes.{field} must be a string or number")

    for field in _ATTRIBUTE_JSON_VALUE_FIELDS.get(entity_type, ()):
        value = attributes.get(field)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(
            value, str | int | float | list | dict
        ):
            raise ValueError(
                f"attributes.{field} must be a JSON scalar, array or object"
            )

    if "timeline_order" in attributes and attributes["timeline_order"] is not None:
        val = attributes["timeline_order"]
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValueError("attributes.timeline_order must be an integer")
    if "timeline_label" in attributes and attributes["timeline_label"] is not None:
        val = attributes["timeline_label"]
        if not isinstance(val, str) or len(val) > 120:
            raise ValueError(
                "attributes.timeline_label must be a string of at most 120 chars"
            )
    if "timeline_lane" in attributes and attributes["timeline_lane"] is not None:
        val = attributes["timeline_lane"]
        if not isinstance(val, str) or len(val) > 64:
            raise ValueError(
                "attributes.timeline_lane must be a string of at most 64 chars"
            )

    relations = attributes.get("relations")
    if relations is not None:
        if not isinstance(relations, list):
            raise ValueError("attributes.relations must be a list of objects")
        if len(relations) > 50:
            raise ValueError("attributes.relations allows at most 50 entries")
        for index, relation in enumerate(relations):
            if not isinstance(relation, dict):
                raise ValueError(f"attributes.relations[{index}] must be an object")
            target_id = relation.get("target_entity_id")
            if target_id is not None and (
                isinstance(target_id, bool) or not isinstance(target_id, int)
            ):
                raise ValueError(
                    f"attributes.relations[{index}].target_entity_id must be an integer"
                )
            direction = relation.get("direction")
            if direction is not None and direction not in {"directed", "bidirectional"}:
                raise ValueError(
                    f"attributes.relations[{index}].direction must be directed or bidirectional"
                )
            strength = relation.get("strength")
            if strength is not None and strength not in {"primary", "secondary"}:
                raise ValueError(
                    f"attributes.relations[{index}].strength must be primary or secondary"
                )
            rel_ch = relation.get("chapter_id")
            if rel_ch is not None and (
                isinstance(rel_ch, bool) or not isinstance(rel_ch, int)
            ):
                raise ValueError(
                    f"attributes.relations[{index}].chapter_id must be an integer"
                )
            for field in ("relation_type", "target_name", "note"):
                value = relation.get(field)
                if value is not None and not isinstance(value, str):
                    raise ValueError(
                        f"attributes.relations[{index}].{field} must be a string"
                    )

    if entity_type == "character":
        arc_stages = attributes.get("arc_stages")
        if isinstance(arc_stages, list):
            for index, stage in enumerate(arc_stages):
                if not isinstance(stage, dict):
                    continue
                for field in ("chapter_key", "state"):
                    value = stage.get(field)
                    if value is not None and not isinstance(value, str):
                        raise ValueError(
                            f"attributes.arc_stages[{index}].{field} must be a string"
                        )
                    if value is not None and not isinstance(value, str):
                        raise ValueError(
                            f"attributes.relations[{index}].{field} must be a string"
                        )


def _clean_attributes(entity_type: str, value: Any) -> dict[str, Any]:
    if value is None:
        attributes: dict[str, Any] = {}
    elif isinstance(value, dict):
        attributes = dict(value)
    else:
        raise ValueError("attributes must be an object")
    _validate_attributes(entity_type, attributes)
    return attributes


def _clean_chapter_ids(value: Any) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        raise ValueError("chapter_ids must be a list of integers")
    chapter_ids: list[int] = []
    seen: set[int] = set()
    for raw in value:
        if isinstance(raw, bool):
            raise ValueError("chapter_ids must contain only integers")
        try:
            chapter_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("chapter_ids must contain only integers") from exc
        if chapter_id in seen:
            continue
        seen.add(chapter_id)
        chapter_ids.append(chapter_id)
    return chapter_ids


async def _validate_chapter_ids(
    session: AsyncSession,
    book_id: int,
    chapter_ids: list[int],
) -> None:
    if not chapter_ids:
        return
    result = await session.execute(
        select(BookChapter.id).where(
            BookChapter.book_id == book_id,
            BookChapter.id.in_(chapter_ids),
        )
    )
    found = {int(item) for item in result.scalars().all()}
    missing = [chapter_id for chapter_id in chapter_ids if chapter_id not in found]
    if missing:
        raise ValueError(
            "Chapter ids do not belong to this book: "
            + ", ".join(str(item) for item in missing)
        )


def _clean_sort_order(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError("sort_order must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("sort_order must be an integer") from exc


def _clean_source_refs(value: Any) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list | tuple):
        raise ValueError("source_refs must be a list")
    return list(value)


def _validate_fields(payload: dict[str, Any]) -> None:
    unknown = set(payload) - _UPDATE_FIELDS
    if unknown:
        raise ValueError(f"Unsupported entity fields: {sorted(unknown)}")


def _is_duplicate_integrity_error(exc: IntegrityError) -> bool:
    original = exc.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(
        getattr(original, "__cause__", None), "sqlstate", None
    )
    if sqlstate == "23505":
        return True
    message = str(original)
    return (
        "uq_book_entity_name" in message
        or "UNIQUE constraint failed: book_entities" in message
    )


def _duplicate_message(*, book_id: int, entity_type: str, name: str) -> str:
    return f"Entity {name!r} of type {entity_type!r} already exists in book {book_id}"


async def list_entities(
    session: AsyncSession,
    book_id: int,
    *,
    entity_type: str | None = None,
    chapter_id: int | None = None,
    query: str | None = None,
) -> list[BookEntity]:
    """List one book's entities with type/chapter/keyword filters.

    Keyword matching is case-insensitive across name, aliases and summary.
    JSONB array membership and alias text matching are applied in Python so
    the same semantics hold for the PostgreSQL runtime and lightweight tests.
    """
    normalized_type = (
        _clean_entity_type(entity_type) if entity_type is not None else None
    )
    result = await session.execute(
        select(BookEntity)
        .where(BookEntity.book_id == book_id)
        .order_by(BookEntity.sort_order.asc(), BookEntity.id.asc())
    )
    entities = list(result.scalars().all())

    if normalized_type is not None:
        entities = [
            entity for entity in entities if entity.entity_type == normalized_type
        ]

    if chapter_id is not None:
        target_chapter_id = int(chapter_id)
        entities = [
            entity
            for entity in entities
            if target_chapter_id
            in {
                int(item)
                for item in (entity.chapter_ids or [])
                if not isinstance(item, bool)
            }
        ]

    needle = (query or "").strip().casefold()
    if needle:
        matched: list[BookEntity] = []
        for entity in entities:
            aliases = entity.aliases if isinstance(entity.aliases, list) else []
            haystacks = [
                entity.name or "",
                entity.summary or "",
                *(str(alias) for alias in aliases),
            ]
            if any(needle in text.casefold() for text in haystacks):
                matched.append(entity)
        entities = matched

    return entities


async def create_entity(
    session: AsyncSession,
    book_id: int,
    payload: dict[str, Any],
    *,
    commit: bool = True,
) -> BookEntity:
    """Create one truth-library entity after validating its chapter bindings."""
    _validate_fields(payload)
    entity_type = _clean_entity_type(payload.get("entity_type"))
    name = _clean_name(payload.get("name"))
    aliases = _clean_aliases(payload.get("aliases", []))
    summary = _clean_summary(payload.get("summary", ""))
    attributes = _clean_attributes(entity_type, payload.get("attributes", {}))
    await _validate_and_normalize_relations(
        session, book_id, attributes, self_entity_id=None
    )
    chapter_ids = _clean_chapter_ids(payload.get("chapter_ids", []))
    await _validate_chapter_ids(session, book_id, chapter_ids)
    sort_order = _clean_sort_order(payload.get("sort_order", 0))
    source_refs = _clean_source_refs(payload.get("source_refs", []))

    entity = BookEntity(
        book_id=book_id,
        entity_type=entity_type,
        name=name,
        aliases=aliases,
        summary=summary,
        attributes=attributes,
        chapter_ids=chapter_ids,
        is_always_inject=bool(payload.get("is_always_inject", False)),
        sort_order=sort_order,
        source_refs=source_refs,
    )
    session.add(entity)
    try:
        await session.flush()
        if commit:
            await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if _is_duplicate_integrity_error(exc):
            raise DuplicateEntityError(
                _duplicate_message(
                    book_id=book_id,
                    entity_type=entity_type,
                    name=name,
                )
            ) from exc
        raise
    return entity


async def _load_entity(
    session: AsyncSession, book_id: int, entity_id: int
) -> BookEntity:
    result = await session.execute(
        select(BookEntity).where(
            BookEntity.id == entity_id,
            BookEntity.book_id == book_id,
        )
    )
    entity = result.scalar_one_or_none()
    if entity is None:
        raise LookupError(f"Entity {entity_id} not found in book {book_id}")
    return entity


async def update_entity(
    session: AsyncSession,
    book_id: int,
    entity_id: int,
    payload: dict[str, Any],
    *,
    commit: bool = True,
) -> BookEntity:
    """Apply a partial entity update, keeping chapter/type invariants intact."""
    _validate_fields(payload)
    entity = await _load_entity(session, book_id, entity_id)

    entity_type = entity.entity_type
    if "entity_type" in payload:
        entity_type = _clean_entity_type(payload.get("entity_type"))
    name = entity.name
    if "name" in payload:
        name = _clean_name(payload.get("name"))

    values: dict[str, Any] = {
        "entity_type": entity_type,
        "name": name,
    }
    if "aliases" in payload:
        values["aliases"] = _clean_aliases(payload.get("aliases"))
    if "summary" in payload:
        values["summary"] = _clean_summary(payload.get("summary"))
    if "attributes" in payload:
        cleaned_attrs = _clean_attributes(entity_type, payload.get("attributes"))
        await _validate_and_normalize_relations(
            session, book_id, cleaned_attrs, self_entity_id=int(entity.id)
        )
        values["attributes"] = cleaned_attrs
    elif "entity_type" in payload:
        _validate_attributes(
            entity_type,
            entity.attributes if isinstance(entity.attributes, dict) else {},
        )
    if "chapter_ids" in payload:
        chapter_ids = _clean_chapter_ids(payload.get("chapter_ids"))
        await _validate_chapter_ids(session, book_id, chapter_ids)
        values["chapter_ids"] = chapter_ids
    if "is_always_inject" in payload:
        values["is_always_inject"] = bool(payload.get("is_always_inject"))
    if "sort_order" in payload:
        values["sort_order"] = _clean_sort_order(payload.get("sort_order"))
    if "source_refs" in payload:
        values["source_refs"] = _clean_source_refs(payload.get("source_refs"))

    for field, value in values.items():
        setattr(entity, field, value)

    try:
        await session.flush()
        if commit:
            await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if _is_duplicate_integrity_error(exc):
            raise DuplicateEntityError(
                _duplicate_message(
                    book_id=book_id,
                    entity_type=entity_type,
                    name=name,
                )
            ) from exc
        raise
    return entity


async def delete_entity(
    session: AsyncSession,
    book_id: int,
    entity_id: int,
) -> BookEntity:
    """Delete one entity scoped to its owning book."""
    entity = await _load_entity(session, book_id, entity_id)
    await session.delete(entity)
    await session.commit()
    return entity


def _merged_notes(entity: BookEntity, attributes: dict[str, Any]) -> str | None:
    for candidate in (
        attributes.get("notes"),
        attributes.get("definition"),
        entity.summary,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


async def list_merged_glossary(
    session: AsyncSession,
    *,
    search_space_id: int,
    book_id: int,
) -> list[dict[str, Any]]:
    """Merge space-wide glossary terms with this book's glossary entities.

    Both sources are keyed case-insensitively by source term; a book entity
    replaces the space entry (keeping the space row only as an override flag).
    """
    space_result = await session.execute(
        select(ReaderGlossaryTerm)
        .where(
            ReaderGlossaryTerm.search_space_id == search_space_id,
            ReaderGlossaryTerm.reader_item_id.is_(None),
        )
        .order_by(ReaderGlossaryTerm.id.asc())
    )
    book_result = await session.execute(
        select(BookEntity)
        .where(
            BookEntity.book_id == book_id,
            BookEntity.entity_type == "glossary",
        )
        .order_by(BookEntity.sort_order.asc(), BookEntity.id.asc())
    )

    merged: dict[str, dict[str, Any]] = {}
    for term in space_result.scalars().all():
        key = (term.source_term or "").strip().lower()
        if not key:
            continue
        merged[key] = {
            "source_term": term.source_term,
            "target_term": term.target_term,
            "notes": term.notes,
            "scope": "space",
            "entity_id": None,
            "overrides_space": False,
        }

    space_keys = set(merged)
    for entity in book_result.scalars().all():
        key = (entity.name or "").strip().lower()
        if not key:
            continue
        attributes = entity.attributes if isinstance(entity.attributes, dict) else {}
        target_term = attributes.get("target_term")
        overrides_space = key in space_keys
        merged[key] = {
            "source_term": entity.name,
            "target_term": target_term if isinstance(target_term, str) else "",
            "notes": _merged_notes(entity, attributes),
            "scope": "book",
            "entity_id": entity.id,
            "overrides_space": overrides_space,
        }

    return [merged[key] for key in sorted(merged)]


async def _validate_and_normalize_relations(
    session: AsyncSession,
    book_id: int,
    attributes: dict[str, Any],
    *,
    self_entity_id: int | None,
) -> None:
    relations = attributes.get("relations")
    if not isinstance(relations, list) or not relations:
        return

    target_ids: list[int] = []
    rel_chapter_ids: list[int] = []
    for idx, rel in enumerate(relations):
        if not isinstance(rel, dict):
            continue
        t_id = rel.get("target_entity_id")
        if t_id is not None:
            if self_entity_id is not None and int(t_id) == int(self_entity_id):
                raise ValueError(
                    f"attributes.relations[{idx}].target_entity_id cannot reference self"
                )
            target_ids.append(int(t_id))
        c_id = rel.get("chapter_id")
        if c_id is not None:
            rel_chapter_ids.append(int(c_id))

    target_names: dict[int, str] = {}
    if target_ids:
        res = await session.execute(
            select(BookEntity.id, BookEntity.name).where(
                BookEntity.book_id == book_id,
                BookEntity.id.in_(sorted(set(target_ids))),
            )
        )
        target_names = {int(row[0]): str(row[1]) for row in res.all()}
        missing = sorted(set(target_ids) - set(target_names))
        if missing:
            raise ValueError(
                f"Relation target entities {missing} do not belong to book {book_id}"
            )

    if rel_chapter_ids:
        await _validate_chapter_ids(session, book_id, sorted(set(rel_chapter_ids)))

    normalized: list[dict[str, Any]] = []
    for rel in relations:
        if not isinstance(rel, dict):
            continue
        item = dict(rel)
        t_id = item.get("target_entity_id")
        if t_id is not None:
            item["target_name"] = target_names[int(t_id)]
        normalized.append(item)
    attributes["relations"] = normalized


def _extract_timeline_label(attributes: dict[str, Any]) -> str | None:
    for key in ("timeline_label", "story_time", "year_or_period"):
        raw = attributes.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return None


def _normalize_relation_entry(
    raw: dict[str, Any],
    *,
    source_id: int,
    index: int,
    entities_by_id: dict[int, BookEntity],
    entities_by_name: dict[str, BookEntity],
) -> dict[str, Any] | None:
    raw_target_id = raw.get("target_entity_id")
    target_id: int | None = (
        int(raw_target_id)
        if isinstance(raw_target_id, int) and not isinstance(raw_target_id, bool)
        else None
    )
    target_name = str(
        raw.get("target_name") or raw.get("target") or raw.get("name") or ""
    ).strip()
    relation_type = str(
        raw.get("relation_type") or raw.get("relation") or raw.get("type") or "关联"
    ).strip()

    resolved_target: BookEntity | None = None
    if target_id is not None:
        resolved_target = entities_by_id.get(target_id)
        if resolved_target is not None:
            target_name = resolved_target.name
    elif target_name:
        resolved_target = entities_by_name.get(target_name.casefold())
        if resolved_target is not None:
            target_id = int(resolved_target.id)
            target_name = resolved_target.name

    if not target_name and target_id is None:
        return None

    direction = (
        raw.get("direction")
        if raw.get("direction") in {"directed", "bidirectional"}
        else "directed"
    )
    strength = (
        raw.get("strength")
        if raw.get("strength") in {"primary", "secondary"}
        else "primary"
    )
    ch_id = raw.get("chapter_id")
    return {
        "id": f"e-{source_id}-{target_id or 'ext'}-{index}",
        "source_id": source_id,
        "target_id": target_id if resolved_target is not None else None,
        "target_name": target_name or f"实体 #{target_id}",
        "is_unresolved_target": resolved_target is None,
        "relation_type": relation_type,
        "direction": direction,
        "strength": strength,
        "note": str(raw.get("note") or ""),
        "chapter_id": int(ch_id) if isinstance(ch_id, int) else None,
    }


async def build_bible_graph(
    session: AsyncSession,
    book_id: int,
    *,
    entity_type: str | None = None,
    chapter_id: int | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    all_entities = await list_entities(session, book_id)
    visible = await list_entities(
        session,
        book_id,
        entity_type=entity_type,
        chapter_id=chapter_id,
        query=query,
    )
    entities_by_id = {int(e.id): e for e in all_entities}
    entities_by_name = {e.name.casefold(): e for e in all_entities if e.name}
    visible_ids = {int(e.id) for e in visible}

    in_deg: dict[int, int] = {eid: 0 for eid in visible_ids}
    out_deg: dict[int, int] = {eid: 0 for eid in visible_ids}
    edges: list[dict[str, Any]] = []

    for entity in visible:
        attrs = entity.attributes if isinstance(entity.attributes, dict) else {}
        rels = attrs.get("relations")
        if not isinstance(rels, list):
            continue
        for idx, raw in enumerate(rels):
            if not isinstance(raw, dict):
                continue
            edge = _normalize_relation_entry(
                raw,
                source_id=int(entity.id),
                index=idx,
                entities_by_id=entities_by_id,
                entities_by_name=entities_by_name,
            )
            if edge is None:
                continue
            out_deg[int(entity.id)] = out_deg.get(int(entity.id), 0) + 1
            if edge["target_id"] is not None and edge["target_id"] in visible_ids:
                in_deg[edge["target_id"]] = in_deg.get(edge["target_id"], 0) + 1
            edges.append(edge)

    nodes: list[dict[str, Any]] = []
    for entity in visible:
        attrs = entity.attributes if isinstance(entity.attributes, dict) else {}
        ch_ids = [
            int(cid) for cid in (entity.chapter_ids or []) if isinstance(cid, int)
        ]
        t_order = attrs.get("timeline_order")
        nodes.append(
            {
                "id": int(entity.id),
                "entity_type": entity.entity_type,
                "name": entity.name,
                "aliases": list(entity.aliases or []),
                "summary": entity.summary or "",
                "chapter_ids": ch_ids,
                "chapter_count": len(ch_ids),
                "in_degree": in_deg.get(int(entity.id), 0),
                "out_degree": out_deg.get(int(entity.id), 0),
                "is_always_inject": bool(entity.is_always_inject),
                "timeline_order": int(t_order)
                if isinstance(t_order, int) and not isinstance(t_order, bool)
                else None,
                "timeline_label": _extract_timeline_label(attrs),
                "timeline_lane": str(attrs["timeline_lane"]).strip()
                if attrs.get("timeline_lane")
                else None,
            }
        )

    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "unresolved_edge_count": sum(
                1 for e in edges if e["is_unresolved_target"]
            ),
        },
    }


async def build_bible_timeline(
    session: AsyncSession,
    book_id: int,
    *,
    axis: str = "chronological",
    entity_type: str | None = None,
    lane: str | None = None,
) -> dict[str, Any]:
    entities = await list_entities(session, book_id, entity_type=entity_type)

    def _to_item(entity: BookEntity) -> dict[str, Any]:
        attrs = entity.attributes if isinstance(entity.attributes, dict) else {}
        t_order = attrs.get("timeline_order")
        return {
            "id": int(entity.id),
            "entity_type": entity.entity_type,
            "name": entity.name,
            "summary": entity.summary or "",
            "timeline_order": int(t_order)
            if isinstance(t_order, int) and not isinstance(t_order, bool)
            else None,
            "timeline_label": _extract_timeline_label(attrs),
            "timeline_lane": str(attrs["timeline_lane"]).strip()
            if attrs.get("timeline_lane")
            else None,
            "chapter_ids": [
                int(cid) for cid in (entity.chapter_ids or []) if isinstance(cid, int)
            ],
        }

    if axis == "chapter":
        ch_res = await session.execute(
            select(BookChapter)
            .where(BookChapter.book_id == book_id)
            .order_by(BookChapter.order_index.asc(), BookChapter.id.asc())
        )
        chapters = list(ch_res.scalars().all())
        by_chapter: dict[int, list[dict[str, Any]]] = {
            int(ch.id): [] for ch in chapters
        }
        unscheduled: list[dict[str, Any]] = []
        for entity in entities:
            item = _to_item(entity)
            if not item["chapter_ids"]:
                unscheduled.append(item)
            else:
                for cid in item["chapter_ids"]:
                    if cid in by_chapter:
                        by_chapter[cid].append(item)
        lanes = [
            {
                "lane": ch.title,
                "chapter_id": int(ch.id),
                "chapter_title": ch.title,
                "items": by_chapter[int(ch.id)],
            }
            for ch in chapters
        ]
        return {
            "axis": "chapter",
            "lanes": lanes,
            "unscheduled_count": len(unscheduled),
            "unscheduled_entities": unscheduled,
        }

    # Chronological axis
    scheduled: list[dict[str, Any]] = []
    unscheduled = []
    for entity in entities:
        item = _to_item(entity)
        if item["timeline_order"] is None:
            unscheduled.append(item)
        else:
            if lane and (item["timeline_lane"] or "默认脉络") != lane:
                continue
            scheduled.append(item)

    scheduled.sort(key=lambda x: (x["timeline_order"], x["id"]))
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in scheduled:
        lane_name = item["timeline_lane"] or "默认脉络"
        grouped.setdefault(lane_name, []).append(item)

    lanes = [
        {
            "lane": lane_name,
            "chapter_id": None,
            "chapter_title": None,
            "items": lane_items,
        }
        for lane_name, lane_items in grouped.items()
    ]
    return {
        "axis": "chronological",
        "lanes": lanes,
        "unscheduled_count": len(unscheduled),
        "unscheduled_entities": unscheduled,
    }


__all__ = [
    "ALL_ENTITY_TYPES",
    "FICTION_ENTITY_TYPES",
    "NONFICTION_ENTITY_TYPES",
    "DuplicateEntityError",
    "build_bible_graph",
    "build_bible_timeline",
    "create_entity",
    "delete_entity",
    "list_entities",
    "list_merged_glossary",
    "update_entity",
]
