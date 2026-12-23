"""Celery task for asynchronous Reader Layer parsing of large books."""

from __future__ import annotations

import asyncio
import logging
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


async def _parse_reader_item_async(
    reader_item_id: int, file_path: str, format_hint: str
) -> bool:
    maker = get_celery_session_maker()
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

            item.parse_status = "parsing"
            item.parse_error = None
            await session.commit()
            try:
                parsed = parse_uploaded_file(
                    file_path, format_hint, title=item.title or None
                )
                base_metadata = (
                    dict(item.item_metadata)
                    if isinstance(item.item_metadata, dict)
                    else {}
                )
                parsed.metadata = {**base_metadata, **dict(parsed.metadata or {})}
                await persist_parsed_book(session, item, parsed)
                return True
            except Exception as exc:
                logger.exception(
                    "Failed to parse Reader item %s (%s)", reader_item_id, format_hint
                )
                item.parse_status = "failed"
                item.parse_error = (str(exc) or type(exc).__name__)[:4000]
                try:
                    await session.commit()
                except Exception:
                    await session.rollback()
                    logger.exception(
                        "Could not persist failed status for Reader item %s",
                        reader_item_id,
                    )
                return False
    finally:
        await dispose_session_maker(maker)
        # The upload route hands ownership of this temporary file to the task.
        Path(file_path).unlink(missing_ok=True)


@celery_app.task(name="parse_reader_item_task", bind=True)
def parse_reader_item_task(
    self, reader_item_id: int, file_path: str, format_hint: str
) -> bool:
    """Parse a large uploaded book in a fresh asyncio event loop."""

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            _parse_reader_item_async(reader_item_id, file_path, format_hint)
        )
    finally:
        loop.close()
        Path(file_path).unlink(missing_ok=True)
