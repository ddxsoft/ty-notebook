import asyncio

from app.celery_app import celery_app
from app.services.reader_handler import _parse_reader_item_async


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
