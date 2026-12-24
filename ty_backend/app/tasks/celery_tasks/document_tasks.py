"""Celery tasks for document processing."""

import logging
from contextlib import AsyncExitStack

from app.celery_app import celery_app
from app.infrastructure.database.engine import task_session
from app.services.task_logging_service import TaskLoggingService

logger = logging.getLogger(__name__)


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


async def _process_file_upload(
    file_path: str,
    filename: str,
    search_space_id: int,
    user_id: str,
    expected_generation: str | None = None,
    instance_id: str | None = None,
    request_id: str | None = None,
):
    """Process file upload with new session."""
    from pathlib import Path

    from sqlalchemy import text

    from app.config import config
    from app.tasks.document_processors.file_processors import process_file_in_background

    async with task_session() as session, AsyncExitStack() as stack:
        if config.is_local:
            from app.db import Permission
            from app.services.local_document_write import (
                claim_local_import,
                current_instance_id,
                finish_local_import_job,
                validate_local_import_actor,
            )

            if not instance_id or not request_id:
                raise RuntimeError(
                    "Local import message is missing its instance or request id"
                )
            if await current_instance_id(session) != instance_id:
                raise RuntimeError("Local import message belongs to another instance")
            from app.infrastructure.tasks.namespace import runtime_task_namespace

            namespace = runtime_task_namespace()
            if namespace.instance_id != instance_id:
                raise RuntimeError("Local import message namespace differs")
            await validate_local_import_actor(
                session, user_id, search_space_id, Permission.DOCUMENTS_CREATE.value
            )
            job = (
                (
                    await session.execute(
                        text(
                            "SELECT search_space_id, user_id, staged_path, "
                            "expected_generation, status FROM local_import_jobs "
                            "WHERE request_id=:request AND instance_id=:instance"
                        ),
                        {"request": request_id, "instance": instance_id},
                    )
                )
                .mappings()
                .first()
            )
            if job is None or job["status"] not in ("pending", "dispatched"):
                return  # Duplicate delivery after claim or completion.
            if (
                int(job["search_space_id"]) != search_space_id
                or str(job["user_id"]) != str(user_id)
                or job["expected_generation"] != expected_generation
            ):
                raise RuntimeError("Local import job ownership or version changed")
            root = namespace.file_root
            stage_root = (root / "imports").resolve()
            staged = (root / job["staged_path"]).resolve()
            supplied = Path(file_path)
            if not supplied.is_absolute():
                supplied = root / supplied
            if (
                not staged.is_relative_to(stage_root)
                or supplied.resolve() != staged
            ):
                raise RuntimeError("Local import path does not match its staged record")
            if not await stack.enter_async_context(
                claim_local_import(session, request_id, instance_id)
            ):
                return

        task_logger = TaskLoggingService(session, search_space_id)

        log_entry = await task_logger.log_task_start(
            task_name="process_file_upload",
            source="document_processor",
            message=f"Starting file processing for: {filename}",
            metadata={
                "document_type": "FILE",
                "filename": filename,
                "file_path": file_path,
                "user_id": user_id,
            },
        )

        try:
            await process_file_in_background(
                file_path,
                filename,
                search_space_id,
                user_id,
                session,
                task_logger,
                log_entry,
                expected_generation=expected_generation,
                instance_id=instance_id,
            )
            if config.is_local:
                await finish_local_import_job(session, request_id, instance_id)
        except Exception as e:
            # Import here to avoid circular dependencies
            from fastapi import HTTPException

            from app.services.page_limit_service import PageLimitExceededError

            # For page limit errors, use the detailed message from the exception
            if isinstance(e, PageLimitExceededError):
                error_message = str(e)
            elif isinstance(e, HTTPException) and "page limit" in str(e.detail).lower():
                error_message = str(e.detail)
            else:
                error_message = f"Failed to process file: {filename}"

            await task_logger.log_task_failure(
                log_entry,
                error_message,
                str(e),
                {"error_type": type(e).__name__},
            )
            logger.error(error_message)
            raise
