"""Celery tasks for document processing."""

from app.celery_app import celery_app
from app.services.import_handler import _process_file_upload


@celery_app.task(name="process_file_upload", bind=True)
def process_file_upload_task(
    self,
    file_path: str,
    filename: str,
    search_space_id: int,
    user_id: str,
    expected_generation: str | None = None,
    instance_id: str | None = None,
    request_id: str | None = None,
):
    """
    Celery task to process uploaded file.

    Args:
        file_path: Path to the uploaded file
        filename: Original filename
        search_space_id: ID of the search space
        user_id: ID of the user
    """
    import asyncio

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(
            _process_file_upload(
                file_path,
                filename,
                search_space_id,
                user_id,
                expected_generation=expected_generation,
                instance_id=instance_id,
                request_id=request_id,
            )
        )
    finally:
        loop.close()
