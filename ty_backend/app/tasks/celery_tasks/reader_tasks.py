"""Celery task for asynchronous Reader Layer parsing of large books."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from sqlalchemy.future import select

from app.celery_app import celery_app
from app.db import ReaderItem
from app.infrastructure.database.engine import (
    dispose_session_maker,
    make_task_session_maker,
)
from app.services.reader.file_parser import parse_uploaded_file
from app.services.reader.persistence import persist_parsed_book

logger = logging.getLogger(__name__)

# 兼容既有调用与测试注入：任务专用 session maker（自持引擎）。
get_celery_session_maker = make_task_session_maker


def _set_parse_state(item: ReaderItem, state: dict) -> None:
    metadata = dict(item.item_metadata or {})
    metadata["_local_parse"] = state
    item.item_metadata = metadata


async def _validated_local_parse_path(
    session,
    item: ReaderItem,
    file_path: str,
    instance_id: str | None,
    request_id: str | None,
) -> tuple[Path, dict]:
    from app.infrastructure.tasks.namespace import runtime_task_namespace
    from app.services.local_document_write import current_instance_id

    namespace = runtime_task_namespace()
    if not instance_id or not request_id:
        raise RuntimeError("Local Reader parse is missing instance or request id")
    if (
        namespace.instance_id != instance_id
        or await current_instance_id(session) != instance_id
    ):
        raise RuntimeError("Reader parse message belongs to another instance")
    metadata = item.item_metadata if isinstance(item.item_metadata, dict) else {}
    state = metadata.get("_local_parse")
    if not isinstance(state, dict):
        raise RuntimeError("Reader parse staging record is missing")
    if (
        state.get("instance_id") != instance_id
        or state.get("request_id") != request_id
    ):
        raise RuntimeError("Reader parse ownership changed")
    root = namespace.file_root
    allowed = (root / "reader-imports").resolve()
    candidate = Path(file_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(allowed):
        raise RuntimeError("Reader parse path escapes the instance root")
    recorded = root / str(state.get("staged_path") or "")
    if recorded.resolve() != candidate:
        raise RuntimeError("Reader parse path does not match its staged record")
    return candidate, dict(state)


async def _cleanup_local_parse(
    session,
    item: ReaderItem,
    path: Path,
    state: dict,
) -> None:
    cleanup_error = None
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        cleanup_error = type(exc).__name__
    metadata = dict(item.item_metadata or {})
    if cleanup_error is not None:
        state = dict(state)
        state["status"] = "cleanup_failed"
        state["cleanup_error"] = cleanup_error
        metadata["_local_parse"] = state
        logger.warning(
            "Reader parse staged file cleanup failed for item %s (%s)",
            item.id,
            cleanup_error,
        )
    else:
        metadata.pop("_local_parse", None)
    item.item_metadata = metadata
    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("Could not record Reader parse cleanup for item %s", item.id)


async def _parse_reader_item_async(
    reader_item_id: int,
    file_path: str,
    format_hint: str,
    *,
    instance_id: str | None = None,
    request_id: str | None = None,
) -> bool:
    from app.config import config

    maker = get_celery_session_maker()
    is_local = config.is_local
    try:
        async with maker() as session:
            result = await session.execute(
                select(ReaderItem).where(ReaderItem.id == reader_item_id)
            )
            item = result.scalars().first()
            if item is None:
                logger.warning(
                    "Reader parse task could not find reader item %s", reader_item_id
                )
                return False

            local_path: Path | None = None
            local_state: dict | None = None
            if is_local:
                metadata = item.item_metadata if isinstance(item.item_metadata, dict) else {}
                if not metadata.get("_local_parse") and item.parse_status == "ready":
                    # A duplicate delivery after successful cleanup is harmless.
                    return True
                local_path, local_state = await _validated_local_parse_path(
                    session, item, file_path, instance_id, request_id
                )
                local_state["status"] = "parsing"
                _set_parse_state(item, local_state)

            item.parse_status = "parsing"
            item.parse_error = None
            await session.commit()
            try:
                source_path = local_path if is_local else Path(file_path)
                parsed = parse_uploaded_file(
                    str(source_path), format_hint, title=item.title or None
                )
                base_metadata = (
                    dict(item.item_metadata)
                    if isinstance(item.item_metadata, dict)
                    else {}
                )
                parsed.metadata = {**base_metadata, **dict(parsed.metadata or {})}
                await persist_parsed_book(session, item, parsed)
                if is_local and local_path is not None and local_state is not None:
                    latest = (
                        (item.item_metadata or {}).get("_local_parse") or local_state
                    )
                    local_state = {**dict(latest), "status": "completed"}
                    _set_parse_state(item, local_state)
                    await session.commit()
                    await _cleanup_local_parse(session, item, local_path, local_state)
                return True
            except Exception as exc:
                logger.exception(
                    "Failed to parse Reader item %s (%s)", reader_item_id, format_hint
                )
                item.parse_status = "failed"
                item.parse_error = (str(exc) or type(exc).__name__)[:4000]
                try:
                    if is_local and local_path is not None and local_state is not None:
                        local_state["status"] = "failed"
                        _set_parse_state(item, local_state)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception(
                        "Could not persist failed status for Reader item %s",
                        reader_item_id,
                    )
                    return False
                if is_local and local_path is not None and local_state is not None:
                    await _cleanup_local_parse(session, item, local_path, local_state)
                return False
    finally:
        await dispose_session_maker(maker)
        if not is_local:
            with suppress(OSError):
                Path(file_path).unlink(missing_ok=True)


@celery_app.task(name="parse_reader_item_task", bind=True)
def parse_reader_item_task(
    self,
    reader_item_id: int,
    file_path: str,
    format_hint: str,
    instance_id: str | None = None,
    request_id: str | None = None,
) -> bool:
    """Parse a large uploaded book in a fresh asyncio event loop."""

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            _parse_reader_item_async(
                reader_item_id,
                file_path,
                format_hint,
                instance_id=instance_id,
                request_id=request_id,
            )
        )
    finally:
        loop.close()
