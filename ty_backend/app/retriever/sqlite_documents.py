"""Local document retrieval over SQLite FTS5 or literal matching."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    bindparam,
    case,
    func,
    literal_column,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.services.local_document_text import projection_text

from app.db import Chunk, Document, DocumentType
from app.infrastructure.database.local_search import (
    SEARCH_CONTENT_MAP_TABLE,
    search_status,
)

_DOCUMENTS_FTS = Table(
    "documents_fts",
    MetaData(),
    Column("rowid", Integer),
    Column("title", String),
    Column("body", String),
)


class SQLiteDocumentRetriever:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def hybrid_search(
        self,
        query_text: str,
        top_k: int = 10,
        search_space_id: int = 0,
        document_type: str | DocumentType | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[dict]:
        query = (query_text or "").strip()
        if not query or top_k <= 0:
            return []
        if document_type is not None:
            if isinstance(document_type, DocumentType):
                resolved_type = document_type
            elif isinstance(document_type, str):
                try:
                    resolved_type = DocumentType(document_type)
                except ValueError:
                    return []
            else:
                return []
        else:
            resolved_type = None

        effective_date = func.coalesce(Document.updated_at, Document.created_at)
        conditions = [Document.search_space_id == search_space_id]
        if resolved_type is not None:
            conditions.append(Document.document_type == resolved_type)
        if start_date is not None:
            conditions.append(effective_date >= start_date)
        if end_date is not None:
            conditions.append(effective_date <= end_date)

        status = await search_status(self.session)
        if status.mode == "fts" and len(query) >= 3:
            phrase = '"' + query.replace('"', '""') + '"'
            rank = literal_column("bm25(documents_fts)")
            statement = (
                select(
                    Document,
                    SEARCH_CONTENT_MAP_TABLE.c.body.label("projected_body"),
                    rank.label("rank"),
                )
                .select_from(
                    Document.__table__.join(
                        SEARCH_CONTENT_MAP_TABLE,
                        SEARCH_CONTENT_MAP_TABLE.c.document_id == Document.id,
                    ).join(
                        _DOCUMENTS_FTS,
                        _DOCUMENTS_FTS.c.rowid == Document.id,
                    )
                )
                .where(
                    literal_column("documents_fts").op("MATCH")(
                        bindparam("fts_query", value=phrase)
                    ),
                    *conditions,
                )
                .order_by(rank.asc(), Document.id.asc())
                .limit(top_k)
            )
            rows = (await self.session.execute(statement)).all()
            ordered = [(row[0], row[1], -float(row[2])) for row in rows]
        else:
            mapped_title = func.coalesce(
                SEARCH_CONTENT_MAP_TABLE.c.title, Document.title
            )
            mapped_body = func.coalesce(
                SEARCH_CONTENT_MAP_TABLE.c.body, Document.content, ""
            )
            needle = bindparam("needle", value=query.lower())
            title_match = case(
                (func.instr(func.lower(mapped_title), needle) > 0, 1),
                else_=0,
            )
            statement = (
                select(
                    Document,
                    mapped_body.label("projected_body"),
                    title_match.label("title_match"),
                )
                .select_from(
                    Document.__table__.join(
                        SEARCH_CONTENT_MAP_TABLE,
                        SEARCH_CONTENT_MAP_TABLE.c.document_id == Document.id,
                    )
                )
                .where(
                    or_(
                        title_match == 1,
                        func.instr(func.lower(mapped_body), needle) > 0,
                    ),
                    *conditions,
                )
                .order_by(title_match.desc(), Document.id.asc())
                .limit(top_k)
            )
            rows = (await self.session.execute(statement)).all()
            ordered = [(row[0], row[1], float(row[2])) for row in rows]
            if status.mode != "fts":
                # Only unmapped rows need reconstruction. Apply the same filters
                # before loading chunks and rank both sources before truncating.
                missing = (
                    select(Document)
                    .outerjoin(
                        SEARCH_CONTENT_MAP_TABLE,
                        SEARCH_CONTENT_MAP_TABLE.c.document_id == Document.id,
                    )
                    .where(
                        *conditions, SEARCH_CONTENT_MAP_TABLE.c.document_id.is_(None)
                    )
                    .order_by(Document.id)
                    .options(selectinload(Document.chunks))
                    .execution_options(yield_per=64)
                )
                candidates = await self.session.stream_scalars(missing)
                async for document in candidates:
                    body = await projection_text(document, list(document.chunks))
                    title_hit = query.lower() in (document.title or "").lower()
                    if title_hit or query.lower() in body.lower():
                        ordered.append((document, body, float(title_hit)))
                        ordered.sort(key=lambda item: (-item[2], item[0].id))
                        del ordered[top_k:]

        if not ordered:
            return []
        document_ids = [document.id for document, _, _ in ordered]
        chunks = (
            await self.session.scalars(
                select(Chunk)
                .where(Chunk.document_id.in_(document_ids))
                .order_by(Chunk.document_id, Chunk.id)
            )
        ).all()
        by_document: dict[int, list[dict]] = {doc_id: [] for doc_id in document_ids}
        for chunk in chunks:
            if chunk.document_id in by_document:
                by_document[chunk.document_id].append(
                    {"chunk_id": chunk.id, "content": chunk.content}
                )

        results: list[dict] = []
        for document, body, score in ordered:
            document_chunks = by_document.get(document.id, [])
            content = (
                "\n\n".join(
                    chunk["content"] for chunk in document_chunks if chunk["content"]
                )
                if document_chunks
                else (body or "")
            )
            document_type_value = document.document_type.value
            results.append(
                {
                    "document_id": document.id,
                    "content": content,
                    "score": score,
                    "chunks": document_chunks,
                    "document": {
                        "id": document.id,
                        "title": document.title,
                        "document_type": document_type_value,
                        "metadata": document.document_metadata or {},
                    },
                    "source": document_type_value,
                }
            )
        return results
