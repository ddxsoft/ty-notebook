from app.celery_app import celery_app
from app.services.document_reindex_handler import _reindex_document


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
