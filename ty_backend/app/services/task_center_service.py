"""Read-only projection of existing business jobs and Local deliveries."""

import json
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select, text

from app.config import config
from app.db import (
    Book,
    BookJob,
    Document,
    Log,
    LogStatus,
    Permission,
    Podcast,
    ReaderItem,
    SearchSpaceMembership,
    TranslationJob,
    has_permission,
)
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.utils.rbac import get_user_permissions

NAMES = {
    "document_import": "process_file_upload",
    "document_reindex": "reindex_document",
    "reader_parse": "parse_reader_item_task",
    "translation": "translate_reader_item_task",
    "writing": "writing.run_book_job",
    "podcast": "generate_content_podcast",
}
TASK_DOMAINS = tuple(NAMES)
ACCESS = {
    "document_import": (Permission.DOCUMENTS_READ, Permission.DOCUMENTS_UPDATE),
    "document_reindex": (Permission.DOCUMENTS_READ, Permission.DOCUMENTS_UPDATE),
    "reader_parse": (Permission.READER_READ, Permission.READER_UPDATE),
    "translation": (Permission.READER_READ, Permission.READER_UPDATE),
    "writing": (Permission.BOOKS_READ, Permission.BOOKS_UPDATE),
    "podcast": (Permission.PODCASTS_READ, Permission.PODCASTS_CREATE),
}
ACTIVE = ("queued", "running", "cancelling", "pending_reconcile")
RANK = {"pending_reconcile": 0, "running": 1, "cancelling": 1, "queued": 2}


class TaskCenterItem(BaseModel):
    id: str
    domain: str
    title: str
    subtitle: str
    search_space_id: int
    status: str
    progress: int | None
    queue_position: int | None
    created_at: datetime
    updated_at: datetime
    error_message: str | None
    is_paid: bool
    can_cancel: bool
    can_retry_paid: bool
    can_dismiss: bool
    target_href: str
    action_ref: dict[str, int | str]
    execution_state: str | None
    external_pending: bool


class TaskCenterResponse(BaseModel):
    items: list[TaskCenterItem]
    summary: dict[str, int]
    profile: str


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _deliveries(session):
    if not config.is_local:
        return []
    return (
        await session.execute(
            text("""
        SELECT e.*,i.search_space_id AS import_space FROM local_executions e
        LEFT JOIN local_import_jobs i ON e.name='process_file_upload'
        AND i.instance_id=e.instance_id AND i.request_id=json_extract(e.payload,'$[1].request_id')
        WHERE e.instance_id=:instance AND (e.state IN ('queued','running','cancelling','pending_reconcile')
        OR (e.state IN ('completed','failed','cancelled') AND e.rowid IN
        (SELECT rowid FROM local_executions WHERE instance_id=:instance ORDER BY rowid DESC LIMIT 500)))
        ORDER BY e.rowid
    """),
            {"instance": runtime_task_namespace().instance_id},
        )
    ).all()


async def list_unified_tasks(
    session, user, *, search_space_id=None, domain=None, status=None, limit=50
) -> TaskCenterResponse:
    if domain and domain not in NAMES:
        raise HTTPException(422, "unknown_domain")
    query = select(SearchSpaceMembership.search_space_id).where(
        SearchSpaceMembership.user_id == user.id
    )
    if search_space_id is not None:
        query = query.where(SearchSpaceMembership.search_space_id == search_space_id)
    permissions = {
        sid: await get_user_permissions(session, user.id, sid)
        for sid in (await session.scalars(query)).all()
    }
    if search_space_id is not None and not permissions:
        raise HTTPException(403, "space_access_required")

    def spaces(kind):
        return [
            sid
            for sid, p in permissions.items()
            if (not domain or domain == kind)
            and has_permission(p, ACCESS[kind][0].value)
        ]

    rows = await _deliveries(session)
    positions = {}
    by_task = {}
    by_reader = {}
    linked_podcasts = set()
    for row in rows:
        if row.state == "queued":
            positions[row.task_id] = len(positions) + 1
        by_task[row.task_id] = row
        if row.name == NAMES["reader_parse"]:
            by_reader[json.loads(row.payload)[0][0]] = row
        if row.name == NAMES["podcast"]:
            linked_podcasts.add(
                (row.space_id, json.loads(row.payload)[1].get("podcast_id"))
            )
    items = []

    def add(
        kind,
        sid,
        key,
        title,
        state,
        created,
        href,
        *,
        delivery=None,
        updated=None,
        subtitle="",
        error=None,
        progress=None,
        paid=False,
        **ref,
    ):
        if sid not in spaces(kind):
            return
        write = has_permission(permissions[sid], ACCESS[kind][1].value)
        job = kind in ("writing", "translation")
        business_state = state
        if delivery:
            if not job or state not in ("completed", "cancelled", "failed"):
                state = delivery.state
            ref["task_id"] = delivery.task_id
        if state not in ACTIVE and state not in ("cancelled", "completed", "failed"):
            state = "failed"
        if (
            status
            and status != state
            and not (
                status == "active" and state in ("queued", "running", "cancelling")
            )
        ):
            return
        pending = bool(
            delivery
            and state == "pending_reconcile"
            and (not job or business_state == "pending_reconcile")
            and write
            and kind in ("writing", "translation", "podcast")
        )
        delegate = not job or has_permission(
            permissions[sid], Permission.DOCUMENTS_UPDATE.value
        )
        items.append(
            TaskCenterItem(
                id=f"{kind}:{key}",
                domain=kind,
                search_space_id=sid,
                title=title,
                subtitle=subtitle,
                status=state,
                created_at=_utc(created),
                updated_at=_utc(updated or created),
                target_href=href,
                action_ref=ref,
                progress=100 if state == "completed" else progress,
                error_message=error,
                is_paid=paid,
                queue_position=positions.get(ref.get("task_id"))
                if state == "queued"
                else None,
                execution_state=delivery.state if delivery else None,
                external_pending=bool(delivery and delivery.external_pending),
                can_cancel=bool(
                    write
                    and delegate
                    and state in ("queued", "running")
                    and (job or delivery)
                ),
                can_retry_paid=pending and paid and delegate,
                can_dismiss=pending,
            )
        )

    for kind, model, parent, fk in (
        ("translation", TranslationJob, ReaderItem, TranslationJob.reader_item_id),
        ("writing", BookJob, Book, BookJob.book_id),
    ):
        ids = spaces(kind)
        if not ids:
            continue
        query = (
            select(model, parent.title)
            .join(
                parent,
                (parent.id == fk) & (parent.search_space_id == model.search_space_id),
            )
            .where(model.search_space_id.in_(ids))
        )
        recent = (
            select(model.id)
            .where(model.search_space_id.in_(ids))
            .order_by(model.updated_at.desc())
            .limit(100)
        )
        for job, title in await session.execute(
            query.where(or_(model.status.in_(ACTIVE), model.id.in_(recent)))
        ):
            translation = kind == "translation"
            total = job.total_blocks if translation else job.progress_total
            done = (
                job.completed_blocks + job.skipped_blocks
                if translation
                else job.progress_current
            )
            ref = (
                {"item_id": job.reader_item_id}
                if translation
                else {"book_id": job.book_id}
            )
            delivery = by_task.get(job.celery_task_id)
            if delivery and (
                delivery.name != NAMES[kind]
                or json.loads(delivery.payload)[0] != [job.id]
            ):
                delivery = None
            add(
                kind,
                job.search_space_id,
                job.id,
                title,
                job.status,
                job.created_at,
                f"/reader/{job.reader_item_id}"
                if translation
                else f"/books/{job.book_id}",
                updated=job.updated_at,
                delivery=delivery,
                job_id=job.id,
                **ref,
                subtitle=job.target_lang
                if translation
                else job.progress_message or job.job_type,
                progress=min(100, max(0, done * 100 // total)) if total else None,
                error=job.error_message,
                paid=translation or job.job_type != "export_book",
            )

    ids = spaces("reader_parse")
    if ids:
        recent = (
            select(ReaderItem.id)
            .where(ReaderItem.search_space_id.in_(ids))
            .order_by(ReaderItem.updated_at.desc())
            .limit(100)
        )
        query = select(ReaderItem).where(
            ReaderItem.search_space_id.in_(ids),
            or_(
                ReaderItem.parse_status.in_(("pending", "parsing")),
                ReaderItem.id.in_(recent),
                ReaderItem.id.in_(by_reader.keys()),
            ),
        )
        for item in await session.scalars(query):
            state = {
                "pending": "queued",
                "parsing": "running",
                "ready": "completed",
            }.get(item.parse_status, item.parse_status)
            add(
                "reader_parse",
                item.search_space_id,
                item.id,
                item.title,
                state,
                item.created_at,
                f"/reader/{item.id}",
                delivery=by_reader.get(item.id),
                updated=item.updated_at,
                error=item.parse_error,
                item_id=item.id,
            )
    ids = spaces("podcast")
    if ids:
        query = (
            select(
                Podcast.id,
                Podcast.search_space_id,
                Podcast.title,
                Podcast.created_at,
                Podcast.file_location,
            )
            .where(Podcast.search_space_id.in_(ids))
            .order_by(Podcast.created_at.desc())
            .limit(100)
        )
        for pod in await session.execute(query):
            if (pod.search_space_id, pod.id) not in linked_podcasts:
                add(
                    "podcast",
                    pod.search_space_id,
                    f"record-{pod.id}",
                    pod.title,
                    "completed" if pod.file_location else "running",
                    pod.created_at,
                    "/podcasts",
                    paid=True,
                )

    docs = {
        json.loads(r.payload)[0][0] for r in rows if r.name == NAMES["document_reindex"]
    }
    lookup = {}
    if docs:
        lookup = {
            d.id: d
            for d in await session.execute(
                select(Document.id, Document.search_space_id, Document.title).where(
                    Document.id.in_(docs),
                    Document.search_space_id.in_(spaces("document_reindex")),
                )
            )
        }
    covered_documents = set()
    for row in rows:
        if row.name == NAMES["podcast"]:
            kwargs = json.loads(row.payload)[1]
            add(
                "podcast",
                row.space_id,
                row.task_id,
                kwargs.get("podcast_title") or "播客生成",
                row.state,
                row.created_at,
                "/podcasts",
                delivery=row,
                paid=True,
            )
        elif row.name == NAMES["document_import"]:
            args = json.loads(row.payload)[0]
            if row.import_space is not None and row.import_space != args[2]:
                continue
            covered_documents.add((args[2], "document_import", args[1]))
            add(
                "document_import",
                row.import_space or args[2],
                row.task_id,
                args[1],
                row.state,
                row.created_at,
                "/",
                delivery=row,
            )
        elif row.name == NAMES["document_reindex"]:
            doc = lookup.get(json.loads(row.payload)[0][0])
            if doc:
                covered_documents.add((doc.search_space_id, "document_reindex", doc.id))
                add(
                    "document_reindex",
                    doc.search_space_id,
                    row.task_id,
                    doc.title,
                    row.state,
                    row.created_at,
                    "/",
                    delivery=row,
                )

    if not domain or domain in ("document_import", "document_reindex"):
        ids = [
            sid
            for sid, p in permissions.items()
            if has_permission(p, Permission.LOGS_READ.value)
            and has_permission(p, Permission.DOCUMENTS_READ.value)
        ]
        query = (
            select(Log)
            .where(
                Log.search_space_id.in_(ids),
                Log.source.in_(("editor", "document_processor")),
            )
            .order_by(Log.created_at.desc())
            .limit(200)
        )
        for log in await session.scalars(query):
            kind = {
                "process_file_upload": "document_import",
                "document_reindex": "document_reindex",
                "reindex_document": "document_reindex",
            }.get((log.log_metadata or {}).get("task_name"))
            if kind:
                metadata = log.log_metadata or {}
                identity = metadata.get(
                    "filename" if kind == "document_import" else "document_id"
                )
                if (log.search_space_id, kind, identity) in covered_documents:
                    continue
                state = {
                    LogStatus.IN_PROGRESS: "running",
                    LogStatus.SUCCESS: "completed",
                    LogStatus.FAILED: "failed",
                }[log.status]
                add(
                    kind,
                    log.search_space_id,
                    f"log-{log.id}",
                    metadata.get("filename") or metadata.get("title") or log.message,
                    state,
                    log.created_at,
                    "/",
                )
    items.sort(
        key=lambda i: (
            RANK.get(i.status, 3),
            i.queue_position or 10**12,
            -i.updated_at.timestamp(),
        )
    )
    cutoff = datetime.now(UTC) - timedelta(days=1)
    summary = {
        "running": sum(i.status in ("running", "cancelling") for i in items),
        "queued": sum(i.status == "queued" for i in items),
        "pending_reconcile": sum(i.status == "pending_reconcile" for i in items),
        "failed_recent": sum(
            i.status == "failed" and i.updated_at >= cutoff for i in items
        ),
    }
    return TaskCenterResponse(
        items=items[:limit],
        summary=summary,
        profile="local" if config.is_local else "server",
    )
