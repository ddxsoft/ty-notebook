"""Read-only checks and explicit Local projection rebuilds."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.bootstrap import bootstrap
from app.infrastructure.database.local import (
    LocalDatabaseError,
    _maintenance_lock,
    _require_local,
    make_engine,
    verified_instance_id,
)

logger = logging.getLogger(__name__)


async def _documents(session, space_id: int | None):
    from sqlalchemy.orm import selectinload

    from app.db import Document

    statement = (
        select(Document).options(selectinload(Document.chunks)).order_by(Document.id)
    )
    if space_id is not None:
        statement = statement.where(Document.search_space_id == space_id)
    return list((await session.scalars(statement)).unique().all())


async def check_local_index(settings, space_id: int | None) -> tuple[dict, int]:
    """Return a text-free report and 0=consistent, 1=degraded/inconsistent."""
    engine = make_engine(settings)
    try:
        from app.infrastructure.database.local_search import search_status
        from app.services.local_document_text import projection_text

        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            if space_id is not None and not await session.scalar(
                text("SELECT 1 FROM searchspaces WHERE id=:id"), {"id": space_id}
            ):
                raise LocalDatabaseError(f"未知空间 {space_id}")
            status = await search_status(session)
            docs = await _documents(session, space_id)
            maps = {
                row[0]: row
                for row in (
                    await session.execute(
                        text(
                            "SELECT document_id, title, body, generation, dirty "
                            "FROM documents_fts_content_map"
                        )
                    )
                ).all()
            }
            pending_sql = "SELECT document_id FROM documents_fts_pending_delete " + (
                "ORDER BY document_id"
                if space_id is None
                else "WHERE space_id=:space ORDER BY document_id"
            )
            pending = list(
                (
                    await session.execute(
                        text(pending_sql),
                        {} if space_id is None else {"space": space_id},
                    )
                ).scalars()
            )
            missing = stale = dirty = 0
            for document in docs:
                mapped = maps.get(document.id)
                if mapped is None:
                    missing += 1
                    continue
                body = await projection_text(document, list(document.chunks))
                if mapped[1] != document.title or mapped[2] != body or not mapped[3]:
                    stale += 1
                if mapped[4]:
                    dirty += 1
            fts_rows = {}
            if status.mode == "fts":
                fts_rows = {
                    row[0]: (row[1], row[2])
                    for row in (
                        await session.execute(
                            text("SELECT rowid, title, body FROM documents_fts")
                        )
                    ).all()
                }
                for document in docs:
                    body = await projection_text(document, list(document.chunks))
                    if (
                        fts_rows.get(document.id) != (document.title, body)
                        and maps.get(document.id) is not None
                        and (maps[document.id][1], maps[document.id][2])
                        == (document.title, body)
                    ):
                        # Avoid double-counting the map comparison; a wrong FTS
                        # row alone still counts as a repairable mismatch.
                        stale += 1
            existing_ids = set(
                (await session.scalars(text("SELECT id FROM documents"))).all()
            )
            orphan = sum(
                1
                for row_id in fts_rows
                if row_id not in existing_ids and row_id not in pending
            )
            report = {
                "space_id": space_id,
                "total": len(docs),
                "missing": missing,
                "stale": stale,
                "orphan": orphan,
                "dirty": dirty,
                "pending_delete": len(pending),
                "mode": status.mode,
                "reason": status.reason,
                "pending_repairs": missing + stale + orphan + len(pending) + dirty,
            }
            bad = status.mode != "fts" or missing or stale or orphan or pending or dirty
            return report, 1 if bad else 0
    finally:
        await engine.dispose()


async def rebuild_local_index(settings, space_id: int | None) -> tuple[dict, int]:
    """Rebuild one space (or explicitly all derived data) under the maintenance lock."""
    settings = _require_local()
    with _maintenance_lock(settings):
        await verified_instance_id(settings)
        from app.infrastructure.database.local_search import (
            _trigram_capability,
            sync_projection,
        )
        from app.services.local_document_text import projection_text

        capability = _trigram_capability()
        engine = make_engine(settings)
        try:
            maker = async_sessionmaker(engine, expire_on_commit=False)
            async with maker() as session:
                if space_id is not None:
                    exists = await session.scalar(
                        text("SELECT 1 FROM searchspaces WHERE id=:id"),
                        {"id": space_id},
                    )
                    if not exists:
                        raise LocalDatabaseError(f"未知空间 {space_id}")
                if space_id is None and capability is not None:
                    await session.execute(
                        text("DELETE FROM documents_fts_pending_delete")
                    )
                    await session.execute(
                        text("UPDATE documents_fts_content_map SET dirty=1")
                    )
                    await session.commit()
                    raise LocalDatabaseError(
                        f"缺少 SQLite FTS5 trigram，无法恢复：{capability}"
                    )
                if space_id is None:
                    await session.execute(text("DROP TABLE IF EXISTS documents_fts"))
                    await session.execute(
                        text(
                            "CREATE VIRTUAL TABLE documents_fts USING fts5("
                            "title, body, tokenize='trigram')"
                        )
                    )
                    await session.execute(
                        text("DELETE FROM documents_fts_pending_delete")
                    )
                    docs = await _documents(session, None)
                else:
                    docs = await _documents(session, space_id)

                fts_ready = capability is None and bool(
                    await session.scalar(
                        text(
                            "SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='documents_fts'"
                        )
                    )
                )
                if space_id is not None:
                    # Deleted IDs with no surviving document are safe to forget;
                    # a reused ID always belongs to the owning document rebuild.
                    for row in (
                        await session.execute(
                            text(
                                "SELECT document_id FROM documents_fts_pending_delete "
                                "WHERE space_id=:space"
                            ),
                            {"space": space_id},
                        )
                    ).scalars():
                        owner = await session.scalar(
                            text("SELECT search_space_id FROM documents WHERE id=:id"),
                            {"id": row},
                        )
                        if owner is None:
                            if not fts_ready:
                                continue
                            await session.execute(
                                text("DELETE FROM documents_fts WHERE rowid=:id"),
                                {"id": row},
                            )
                            await session.execute(
                                text(
                                    "DELETE FROM documents_fts_pending_delete "
                                    "WHERE document_id=:id AND space_id=:space"
                                ),
                                {"id": row, "space": space_id},
                            )
                    await session.commit()

                unrepairable = False
                verified_candidates: list[tuple[int, int]] = []
                for document in docs:
                    body = await projection_text(document, list(document.chunks))
                    cross = bool(
                        await session.scalar(
                            text(
                                "SELECT 1 FROM documents_fts_pending_delete "
                                "WHERE document_id=:id AND space_id<>:space LIMIT 1"
                            ),
                            {"id": document.id, "space": document.search_space_id},
                        )
                    )
                    if cross:
                        unrepairable = True
                    await sync_projection(session, document, body)
                    if not fts_ready or cross:
                        continue
                    verified_candidates.append((document.id, document.search_space_id))
                await session.commit()
                for document_id, owner_space in verified_candidates:
                    try:
                        mapped_row = (
                            await session.execute(
                                text(
                                    "SELECT title, body FROM documents_fts_content_map "
                                    "WHERE document_id=:id"
                                ),
                                {"id": document_id},
                            )
                        ).first()
                        fts_row = (
                            await session.execute(
                                text(
                                    "SELECT title, body FROM documents_fts "
                                    "WHERE rowid=:id"
                                ),
                                {"id": document_id},
                            )
                        ).first()
                    except Exception:
                        await session.rollback()
                        break
                    if (
                        mapped_row is not None
                        and fts_row is not None
                        and tuple(mapped_row) == tuple(fts_row)
                    ):
                        await session.execute(
                            text(
                                "UPDATE documents_fts_content_map SET dirty=0 "
                                "WHERE document_id=:id"
                            ),
                            {"id": document_id},
                        )
                        await session.execute(
                            text(
                                "DELETE FROM documents_fts_pending_delete "
                                "WHERE document_id=:id AND space_id=:space"
                            ),
                            {"id": document_id, "space": owner_space},
                        )
                await session.commit()
        finally:
            await engine.dispose()
        report, code = await check_local_index(settings, space_id)
        if unrepairable:
            report["reason"] = "存在跨空间 ID 复用，请执行 rebuild --all"
            code = 1
        return report, code


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.infrastructure.database.search_index"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("check", "rebuild"):
        cmd = sub.add_parser(name)
        group = cmd.add_mutually_exclusive_group(required=True)
        group.add_argument("--space-id", type=int)
        if name == "rebuild":
            group.add_argument("--all", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        if args.space_id is not None and args.space_id <= 0:
            print("space-id 必须是正整数", file=sys.stderr)
            return 2
        if args.action == "check" and not hasattr(args, "all"):
            args.all = False
        settings = bootstrap(required="local")
        _require_local()
        asyncio.run(verified_instance_id(settings))
        if args.action == "check":
            report, code = asyncio.run(check_local_index(settings, args.space_id))
        else:
            report, code = asyncio.run(
                rebuild_local_index(settings, None if args.all else args.space_id)
            )
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return code
    except Exception as exc:
        print(f"search index error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
