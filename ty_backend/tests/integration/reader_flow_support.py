"""In-memory relational test double for offline Reader v0.3.0 E2E flows.

It evaluates the small SQLAlchemy predicate subset used by the real Reader,
translation and sync routes so tests exercise production orchestration rather
than scripting every query result by hand.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.db import (
    BlockTranslation,
    Chunk,
    Document,
    ReaderBlock,
    ReaderChapter,
    ReaderGlossaryTerm,
    ReaderItem,
    ReadingProgress,
    SearchSpace,
    TranslationJob,
)

_MODEL_NAME = {
    ReaderItem: "items",
    ReaderChapter: "chapters",
    ReaderBlock: "blocks",
    BlockTranslation: "translations",
    ReadingProgress: "progresses",
    ReaderGlossaryTerm: "glossary_terms",
    TranslationJob: "jobs",
    SearchSpace: "spaces",
    Document: "documents",
    Chunk: "chunks",
}


class ScalarCollection:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)

    def first(self):
        return self._values[0] if self._values else None

    def unique(self):
        return self

    def scalar_one_or_none(self):
        return self.first()


class QueryResult:
    def __init__(self, *, scalars=None, rows=None):
        self._scalars = list(scalars or [])
        self._rows = list(rows or [])

    def scalars(self):
        return ScalarCollection(self._scalars)

    def all(self):
        return list(self._rows)

    def scalar(self):
        return self._scalars[0] if self._scalars else None

    def scalar_one_or_none(self):
        return self.scalar()


class ReaderFlowSession:
    """Transaction-aware in-memory session covering v0.3.0 reader workflows."""

    def __init__(
        self,
        *,
        items=None,
        chapters=None,
        blocks=None,
        translations=None,
        progresses=None,
        glossary_terms=None,
        jobs=None,
        spaces=None,
        documents=None,
        chunks=None,
    ):
        supplied = {
            ReaderItem: items,
            ReaderChapter: chapters,
            ReaderBlock: blocks,
            BlockTranslation: translations,
            ReadingProgress: progresses,
            ReaderGlossaryTerm: glossary_terms,
            TranslationJob: jobs,
            SearchSpace: spaces,
            Document: documents,
            Chunk: chunks,
        }
        self._tables: dict[type, list[Any]] = {
            model: list(values or []) for model, values in supplied.items()
        }
        known_ids = [
            obj.id
            for values in self._tables.values()
            for obj in values
            if getattr(obj, "id", None) is not None
        ]
        self._next_id = max(known_ids, default=1000) + 1
        self._committed = {
            model: list(values) for model, values in self._tables.items()
        }
        self.commits = 0
        self.rollbacks = 0

    def _values(self, model):
        return list(self._tables.get(model, []))

    @property
    def items(self):
        return self._values(ReaderItem)

    @property
    def chapters(self):
        return self._values(ReaderChapter)

    @property
    def blocks(self):
        return self._values(ReaderBlock)

    @property
    def translations(self):
        return self._values(BlockTranslation)

    @property
    def progresses(self):
        return self._values(ReadingProgress)

    @property
    def glossary_terms(self):
        return self._values(ReaderGlossaryTerm)

    @property
    def jobs(self):
        return self._values(TranslationJob)

    @staticmethod
    def _operand(expr, obj):
        name = type(expr).__name__
        if name == "Null":
            return None
        if name == "True_":
            return True
        if name == "False_":
            return False
        if hasattr(expr, "value") and name in {"BindParameter", "Literal"}:
            return expr.value
        if name == "Grouping":
            return ReaderFlowSession._operand(expr.element, obj)
        if hasattr(expr, "key") and hasattr(expr, "table"):
            return getattr(obj, expr.key)
        if hasattr(expr, "clauses") and hasattr(expr, "name"):
            function_name = str(expr.name).lower()
            arguments = [
                ReaderFlowSession._operand(argument, obj) for argument in expr.clauses
            ]
            if function_name == "lower":
                return str(arguments[0]).lower() if arguments[0] is not None else None
            if function_name == "upper":
                return str(arguments[0]).upper() if arguments[0] is not None else None
        if hasattr(expr, "value"):
            return expr.value
        raise AssertionError(f"unsupported SQL operand: {expr!r}")

    @staticmethod
    def _matches(expr, obj) -> bool:
        if expr is None:
            return True
        name = type(expr).__name__
        if name == "Grouping":
            return ReaderFlowSession._matches(expr.element, obj)
        if name == "BooleanClauseList":
            operator_name = getattr(expr.operator, "__name__", "")
            clauses = [
                ReaderFlowSession._matches(clause, obj) for clause in expr.clauses
            ]
            return all(clauses) if operator_name == "and_" else any(clauses)
        if name == "True_":
            return True
        if name == "False_":
            return False
        if name == "BinaryExpression":
            operator_name = getattr(expr.operator, "__name__", "")
            left = ReaderFlowSession._operand(expr.left, obj)
            right = ReaderFlowSession._operand(expr.right, obj)
            if operator_name == "eq":
                return left == right
            if operator_name == "ne":
                return left != right
            if operator_name == "in_op":
                return right is not None and left in right
            if operator_name == "not_in_op":
                return right is None or left not in right
            if operator_name == "is_":
                return left is right
            if operator_name == "is_not":
                return left is not right
            if operator_name == "lt":
                return left < right
            if operator_name == "le":
                return left <= right
            if operator_name == "gt":
                return left > right
            if operator_name == "ge":
                return left >= right
            if operator_name == "like_op":
                return str(right).strip("%") in str(left)
            raise AssertionError(f"unsupported SQL operator: {operator_name}")
        raise AssertionError(f"unsupported SQL predicate: {expr!r}")

    @staticmethod
    def _ordered(values, clauses):
        ordered = list(values)
        for clause in reversed(tuple(clauses or ())):
            modifier = getattr(getattr(clause, "modifier", None), "__name__", "")
            expression = clause.element if modifier in {"desc_op", "asc_op"} else clause
            try:
                ordered.sort(
                    key=lambda obj: ReaderFlowSession._operand(expression, obj),
                    reverse=modifier == "desc_op",
                )
            except (AttributeError, TypeError):
                return list(values)
        return ordered

    @staticmethod
    def _is_translation_count_query(raw_columns, entities) -> bool:
        if not (ReaderBlock in entities and BlockTranslation in entities):
            return False
        for column in raw_columns:
            if str(getattr(column, "name", "")).lower() == "count":
                return True
            if "count(" in str(column).lower():
                return True
        return False

    def _translation_count_rows(self, statement):
        blocks = [
            block
            for block in self._tables[ReaderBlock]
            if self._matches(statement.whereclause, block)
        ]
        grouped: dict[int, list[int]] = {}
        for block in blocks:
            counts = grouped.setdefault(block.chapter_id, [0, 0])
            counts[0] += 1
            matching_translations = [
                translation
                for translation in self._tables[BlockTranslation]
                if translation.block_id == block.id
            ]
            if matching_translations:
                counts[1] += 1
        return [
            (chapter_id, counts[0], counts[1])
            for chapter_id, counts in sorted(grouped.items())
        ]

    async def execute(self, statement):
        if statement.is_delete:
            table_name = statement.table.name
            model = next(
                candidate
                for candidate in _MODEL_NAME
                if candidate.__tablename__ == table_name
            )
            removed = [
                obj
                for obj in self._tables[model]
                if self._matches(statement.whereclause, obj)
            ]
            removed_ids = {obj.id for obj in removed}
            self._tables[model] = [
                obj for obj in self._tables[model] if obj.id not in removed_ids
            ]
            if model is ReaderBlock:
                self._tables[BlockTranslation] = [
                    translation
                    for translation in self._tables[BlockTranslation]
                    if translation.block_id not in removed_ids
                ]
            if model is ReaderChapter:
                self._tables[TranslationJob] = [
                    job
                    for job in self._tables[TranslationJob]
                    if job.chapter_id not in removed_ids
                ]
            return QueryResult()

        raw_columns = list(statement._raw_columns)
        descriptions = list(statement.column_descriptions)
        entities = [
            description.get("entity")
            for description in descriptions
            if description.get("entity") is not None
        ]
        if self._is_translation_count_query(raw_columns, entities):
            return QueryResult(rows=self._translation_count_rows(statement))
        if len(set(entities)) != 1:
            # The only multi-table select is the optional previous-context row
            # query; an empty context is valid for these fresh translation flows.
            return QueryResult(rows=[])
        model = entities[0]
        if model not in self._tables:
            raise AssertionError(f"unsupported select model: {model!r}")
        values = self._tables[model]
        if statement.whereclause is not None:
            values = [
                obj for obj in values if self._matches(statement.whereclause, obj)
            ]
        values = self._ordered(values, statement._order_by_clauses)
        if (
            len(raw_columns) == 1
            and type(raw_columns[0]).__name__ == "count"
            and getattr(raw_columns[0], "name", "").lower() == "count"
        ):
            return QueryResult(scalars=[len(values)], rows=[(len(values),)])
        offset_val = getattr(statement, "_offset", None)
        limit_val = getattr(statement, "_limit", None)
        if isinstance(offset_val, int) and offset_val > 0:
            values = values[offset_val:]
        if isinstance(limit_val, int) and limit_val >= 0:
            values = values[:limit_val]
        is_full_model = (
            len(descriptions) == 1
            and descriptions[0].get("expr") is model
            and descriptions[0].get("entity") is model
        )
        if is_full_model:
            return QueryResult(scalars=values)
        rows = [
            tuple(self._operand(column, obj) for column in raw_columns)
            for obj in values
        ]
        return QueryResult(rows=rows)

    def add(self, obj):
        model = type(obj)
        if model not in self._tables:
            raise AssertionError(f"unsupported add type: {model!r}")
        self._tables[model] = [*self._tables[model], obj]

    def add_all(self, objects):
        for obj in objects:
            self.add(obj)

    async def flush(self):
        now = datetime.now(UTC)
        for values in self._tables.values():
            for obj in values:
                if getattr(obj, "id", None) is None:
                    obj.id = self._next_id
                    self._next_id += 1
                for timestamp_name in ("created_at", "updated_at", "last_read_at"):
                    if getattr(obj, timestamp_name, None) is None and hasattr(
                        type(obj), timestamp_name
                    ):
                        setattr(obj, timestamp_name, now)

    async def commit(self):
        await self.flush()
        self._committed = {
            model: list(values) for model, values in self._tables.items()
        }
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1
        self._tables = {
            model: list(values) for model, values in self._committed.items()
        }

    async def delete(self, obj):
        model = type(obj)
        self._tables[model] = [
            candidate for candidate in self._tables[model] if candidate is not obj
        ]


class MutableZenKBClient:
    """ZenKB 3.2 double whose metadata and pages can move to a new revision."""

    def __init__(
        self,
        *,
        collection_id: str,
        document_id: str,
        title: str,
        pages_by_revision: dict[str, list[dict[str, Any]]],
        initial_revision: str,
    ):
        self.collection_id = collection_id
        self.document_id = document_id
        self.title = title
        self.pages_by_revision = pages_by_revision
        self.current_revision = initial_revision
        self.metadata_calls = 0
        self.refresh_calls = 0
        self.snapshot = ZenKBStatusSnapshotFactory.ready(collection_id)

    async def refresh_status(self):
        self.refresh_calls += 1
        return self.snapshot

    async def get_document_metadata(self, *, document_id: str):
        assert document_id == self.document_id
        self.metadata_calls += 1
        return {
            "document_id": self.document_id,
            "collection_id": self.collection_id,
            "revision_id": self.current_revision,
            "title": self.title,
            "source_kind": "book",
            "page_count": len(self.pages_by_revision[self.current_revision]),
        }

    async def iter_document_content(
        self,
        *,
        document_id: str,
        revision_id: str,
        max_pages: int = 200,
        text_budget_bytes: int = 32_768,
    ):
        assert document_id == self.document_id
        for page in self.pages_by_revision[revision_id][:max_pages]:
            yield page

    def switch_revision(self, revision_id: str) -> None:
        assert revision_id in self.pages_by_revision
        self.current_revision = revision_id


class ZenKBStatusSnapshotFactory:
    @staticmethod
    def ready(*collection_ids: str):
        from app.services.zenkb_client import (
            ZenKBCollection,
            ZenKBStatusSnapshot,
        )

        return ZenKBStatusSnapshot(
            ready=True,
            contract_version="3.2",
            collections=tuple(
                ZenKBCollection(id=collection, title=f"Collection {collection}")
                for collection in collection_ids
            ),
            reason="ok",
            supports_documents_list=True,
        )
