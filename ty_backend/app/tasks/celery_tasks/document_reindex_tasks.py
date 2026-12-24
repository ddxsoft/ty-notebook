"""Celery tasks for reindexing edited documents."""

import logging

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.celery_app import celery_app
from app.db import Document
from app.infrastructure.database.engine import task_session
from app.services.llm_service import get_document_summary_llm
from app.services.task_logging_service import TaskLoggingService
from app.utils.blocknote_converter import convert_blocknote_to_markdown
from app.utils.document_converters import (
    create_document_chunks,
    generate_document_summary,
)

logger = logging.getLogger(__name__)


@celery_app.task(name="reindex_document", bind=True)
def reindex_document_task(
    self,
    document_id: int,
    user_id: str,
    expected_generation: str | None = None,
    instance_id: str | None = None,
):
    """
    Celery task to reindex a document after editing.

    Args:
        document_id: ID of document to reindex
        user_id: ID of user who edited the document
    """
    import asyncio

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(
            _reindex_document(
                document_id,
                user_id,
                expected_generation=expected_generation,
                instance_id=instance_id,
            )
        )
    finally:
        loop.close()


async def _reindex_document(
    document_id: int,
    user_id: str,
    expected_generation: str | None = None,
    instance_id: str | None = None,
):
    """Async function to reindex a document."""
    from app.config import config

    async with task_session() as session:
        # First, get the document to get search_space_id for logging
        result = await session.execute(
            select(Document)
            .options(selectinload(Document.chunks))
            .where(Document.id == document_id)
        )
        document = result.scalars().first()

        if not document:
            logger.error(f"Document {document_id} not found")
            return

        if config.is_local:
            from app.services.local_document_write import (
                current_generation,
                current_instance_id,
            )

            if not expected_generation or not instance_id:
                logger.warning("Rejected versionless legacy reindex message")
                return False
            if (
                await current_instance_id(session) != instance_id
                or await current_generation(session, document_id) != expected_generation
            ):
                logger.warning("Rejected stale reindex message for %s", document_id)
                return False
            # Local saves already persisted chunks and the projection atomically.
            return True

        # Initialize task logger
        task_logger = TaskLoggingService(session, document.search_space_id)

        # Log task start
        log_entry = await task_logger.log_task_start(
            task_name="document_reindex",
            source="editor",
            message=f"Starting reindex for document: {document.title}",
            metadata={
                "document_id": document_id,
                "document_type": document.document_type.value,
                "title": document.title,
                "user_id": user_id,
            },
        )

        try:
            if not document.blocknote_document:
                await task_logger.log_task_failure(
                    log_entry,
                    f"Document {document_id} has no BlockNote content to reindex",
                    "No BlockNote content",
                    {"error_type": "NoBlockNoteContent"},
                )
                return

            logger.info(f"Reindexing document {document_id} ({document.title})")

            # 1. Convert BlockNote → Markdown
            markdown_content = await convert_blocknote_to_markdown(
                document.blocknote_document
            )

            if not markdown_content:
                await task_logger.log_task_failure(
                    log_entry,
                    f"Failed to convert document {document_id} to markdown",
                    "Markdown conversion failed",
                    {"error_type": "ConversionError"},
                )
                return

            # 2. Delete old chunks explicitly
            from app.db import Chunk

            await session.execute(delete(Chunk).where(Chunk.document_id == document_id))
            await session.flush()  # Ensure old chunks are deleted

            # 3. Create new chunks
            new_chunks = await create_document_chunks(markdown_content)

            # 4. Add new chunks to session
            for chunk in new_chunks:
                chunk.document_id = document_id
                session.add(chunk)

            logger.info(f"Created {len(new_chunks)} chunks for document {document_id}")

            # 5. Regenerate summary
            user_llm = await get_document_summary_llm(session, document.search_space_id)
            if not user_llm:
                raise RuntimeError(
                    f"LLM is not configured for search space {document.search_space_id}"
                )

            document_metadata = {
                "title": document.title,
                "document_type": document.document_type.value,
            }

            summary_content, summary_embedding = await generate_document_summary(
                markdown_content, user_llm, document_metadata
            )

            # 6. Update document
            document.content = summary_content
            document.embedding = summary_embedding
            document.content_needs_reindexing = False

            await session.commit()

            # Log success
            await task_logger.log_task_success(
                log_entry,
                f"Successfully reindexed document: {document.title}",
                {
                    "chunks_created": len(new_chunks),
                    "document_id": document_id,
                },
            )

            logger.info(f"Successfully reindexed document {document_id}")

        except SQLAlchemyError as db_error:
            await session.rollback()
            await task_logger.log_task_failure(
                log_entry,
                f"Database error during reindex for document {document_id}",
                str(db_error),
                {"error_type": "SQLAlchemyError"},
            )
            logger.error(
                f"Database error reindexing document {document_id}: {db_error}",
                exc_info=True,
            )
            raise

        except Exception as e:
            await session.rollback()
            await task_logger.log_task_failure(
                log_entry,
                f"Failed to reindex document: {document.title}",
                str(e),
                {"error_type": type(e).__name__},
            )
            logger.error(f"Error reindexing document {document_id}: {e}", exc_info=True)
            raise
