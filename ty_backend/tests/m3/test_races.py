"""T5: stale deliveries and duplicate imports cannot overwrite current content."""


def test_stale_result_cannot_restore_text(probe) -> None:
    probe(
        r"""
import asyncio
from sqlalchemy import select, text
from app import db
from app.infrastructure.database.local_search import probe_search
from app.services.local_document_text import projection_text
from app.services.local_document_write import (
    apply_if_current,
    current_generation,
    persist_local_import,
)
from app.services.knowledge_base_service import KnowledgeBaseService
from app.utils.document_converters import generate_content_hash, generate_unique_identifier_hash
from app.db import DocumentType

async def run():
    async with db.async_session_maker() as session:
        user = db.User(email="race@example.invalid", hashed_password="x", is_active=True, is_verified=True)
        session.add(user)
        await session.flush()
        a = db.SearchSpace(name="A", user_id=user.id)
        b = db.SearchSpace(name="B", user_id=user.id)
        session.add_all([a, b])
        await session.commit()
        uid, space_a, space_b = str(user.id), a.id, b.id

    async def persist(session, name, body):
        return await persist_local_import(
            session, title=name, body=body, search_space_id=space_a,
            metadata={"FILE_NAME": name},
            content_hash=generate_content_hash(body, space_a),
            unique_identifier_hash=generate_unique_identifier_hash(DocumentType.FILE, name, space_a),
        )

    async with db.async_session_maker() as session:
        original = await persist(session, "同名.md", "古琴谱旧版正文")
        doc_id = original.id
        generation_1 = await current_generation(session, doc_id)
        assert generation_1
        duplicate = await persist(session, "同名.md", "古琴谱旧版正文")
        assert duplicate.id == doc_id
    async with db.async_session_maker() as session:
        assert await session.scalar(text("SELECT count(*) FROM documents WHERE unique_identifier_hash IS NOT NULL")) == 1
        assert await apply_if_current(session, doc_id, space_a, generation_1, "新琴曲正文")
        await session.commit()
    async with db.async_session_maker() as session:
        generation_2 = await current_generation(session, doc_id)
        assert generation_2 != generation_1
        # The old task arrives after the edit: rejected without replacing chunks or projection.
        assert not await apply_if_current(session, doc_id, space_a, generation_1, "古琴谱旧词复活")
        await session.commit()
    async with db.async_session_maker() as session:
        assert await KnowledgeBaseService(session).search_documents("新琴曲", space_a)
        assert not await KnowledgeBaseService(session).search_documents("旧词复活", space_a)
        assert await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id}) == generation_2
        # Wrong authorization space cannot be updated even with the current version.
        assert not await apply_if_current(session, doc_id, space_b, generation_2, "越权覆盖")
        await session.commit()
    async with db.async_session_maker() as session:
        from app.services.local_document_write import StaleLocalImportError
        import pytest
        with pytest.raises(StaleLocalImportError):
            await persist(session, "同名.md", "迟到首次导入")
        # Deleted ID is reused: old-generation work must not touch the new document.
        await session.execute(text("DELETE FROM documents WHERE id=:id"), {"id": doc_id})
        await session.commit()
    async with db.async_session_maker() as session:
        with pytest.raises(StaleLocalImportError):
            await persist_local_import(session,title="同名.md",body="迟到更新",search_space_id=space_a,
                metadata={},content_hash="late",unique_identifier_hash=generate_unique_identifier_hash(DocumentType.FILE,"同名.md",space_a),
                expected_generation=generation_2)
        assert not await session.scalar(select(db.Document))
        reused = db.Document(
            id=doc_id, search_space_id=space_a, title="复用ID的新文档",
            document_type=DocumentType.NOTE, content="", content_hash="reuse-new",
            blocknote_document=[], embedding=None,
        )
        session.add(reused)
        await session.flush()
        from app.infrastructure.database.local_search import sync_projection
        await sync_projection(session, reused, "新文档专属正文")
        await session.commit()
        new_generation = await current_generation(session, doc_id)
        assert new_generation and new_generation != generation_2
    async with db.async_session_maker() as session:
        assert not await apply_if_current(session, doc_id, space_a, generation_2, "迟到旧任务")
        await session.commit()
    async with db.async_session_maker() as session:
        hits = await KnowledgeBaseService(session).search_documents("新文档专属", space_a)
        assert [hit["document_id"] for hit in hits] == [doc_id]
        assert not await KnowledgeBaseService(session).search_documents("迟到旧任务", space_a)

asyncio.run(run())
"""
    )


def test_dispatch_failure_and_retry(probe) -> None:
    probe(
        r"""
import asyncio
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import select, text

from seed_data import seed
from app import db
from app.app import app
from app.bootstrap import bootstrap
from app.infrastructure.tasks.dispatcher import DispatchUnavailable, get_task_dispatcher
from app.services.knowledge_base_service import KnowledgeBaseService
from app.tasks.celery_tasks.blocknote_migration_tasks import _populate_blocknote_for_documents
from app.tasks.celery_tasks.document_tasks import _process_file_upload
from app.tasks.celery_tasks.document_reindex_tasks import _reindex_document
from app.users import get_jwt_strategy

dispatch_calls = []
fail_names = set()

class RecordingDispatcher:
    async def submit(self, name, args, kwargs, *, task_id):
        if "*" in fail_names or (len(args) > 1 and args[1] in fail_names):
            raise DispatchUnavailable("Task execution service is unavailable")
        dispatch_calls.append((args, kwargs))
        return task_id
    async def revoke(self, task_id, *, terminate=False):
        return None
    async def state(self, task_id):
        raise AssertionError("not used")

dispatcher = RecordingDispatcher()
app.dependency_overrides[get_task_dispatcher] = lambda: dispatcher

async def main():
    settings = bootstrap()
    async with app.router.lifespan_context(app):
        identity, _ = await seed()
        async with db.async_session_maker() as session:
            owner = await session.get(db.User, identity.user_id)
            auth = {"Authorization": "Bearer " + await get_jwt_strategy().write_token(owner)}
        space_id = identity.search_space_id
        db_path = settings.database_path
        stage_root = db_path.parent / "imports"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test/api/v1/") as client:
            original = "古琴谱导入初稿\n\n| A | B |\n|---|---|\n| 表格尾部词 | 乙 |".encode()
            async def upload(name, content):
                return await client.post(
                    "documents/fileupload", headers=auth,
                    data={"search_space_id": str(space_id)},
                    files=[("files", (name, content, "text/markdown"))],
                )

            fail_names.add("*")
            failed = await upload("离线导入.md", original)
            assert failed.status_code == 200, failed.text
            first = failed.json()["files"][0]
            assert first["status"] == "retry" and first["retry"] is True and first["request_id"]
            request_id = first["request_id"]
            async with db.async_session_maker() as session:
                job = (await session.execute(text("SELECT request_id, staged_path, expected_generation, status FROM local_import_jobs"))).one()
                assert tuple(job)[0] == request_id and job.status == "pending" and job.expected_generation is None
                assert (await session.execute(text("SELECT count(*) FROM documents"))).scalar_one() == 0
            staged = db_path.parent / job.staged_path
            assert staged.is_file()
            assert Path(job.staged_path).is_absolute() is False

            fail_names.clear()
            retried = await upload("离线导入.md", original)
            second = retried.json()["files"][0]
            assert retried.status_code == 200 and second["status"] == "accepted", retried.text
            assert second["request_id"] == request_id and len(dispatch_calls) == 1
            duplicate = await upload("离线导入.md", original)
            assert duplicate.json()["files"][0]["status"] == "already_processing"
            assert len(dispatch_calls) == 1
            async with db.async_session_maker() as session:
                assert (await session.execute(text("SELECT count(*) FROM local_import_jobs"))).scalar_one() == 1
                assert (await session.execute(text("SELECT status FROM local_import_jobs"))).scalar_one() == "dispatched"

            create_args, create_kwargs = dispatch_calls[0]
            await _process_file_upload(*create_args, **create_kwargs)
            async with db.async_session_maker() as session:
                doc = await session.scalar(select(db.Document))
                doc_id = doc.id
                generation_one = await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})
                assert (await session.execute(text("SELECT count(*) FROM local_import_jobs"))).scalar_one() == 0
                assert doc.title == "离线导入.md"
                assert "表格尾部词" in doc.content
                hits = await KnowledgeBaseService(session).search_documents("表格尾部词", space_id)
                assert [hit["document_id"] for hit in hits] == [doc_id]
                assert "表格尾部词" in hits[0]["content"]
            assert not staged.exists(), "staged input must be removed only after successful persistence"

            # Existing document: publish pending flag, fail dispatch, then retry same upload.
            fail_names.add("*")
            updated_body = "# 修订标题\n\n古琴谱修订尾段".encode()
            pending = await upload("离线导入.md", updated_body)
            pending_item = pending.json()["files"][0]
            assert pending_item["status"] == "retry" and pending_item["request_id"] != request_id
            update_request = pending_item["request_id"]
            async with db.async_session_maker() as session:
                current = await session.get(db.Document, doc_id)
                assert current.content_needs_reindexing is True
                job = (await session.execute(text("SELECT expected_generation, status, staged_path FROM local_import_jobs WHERE request_id=:id"), {"id": update_request})).one()
                assert job.expected_generation == generation_one and job.status == "pending"
                hits = await KnowledgeBaseService(session).search_documents("表格尾部词", space_id)
                assert [hit["document_id"] for hit in hits] == [doc_id]
            update_staged = db_path.parent / job.staged_path
            assert update_staged.is_file()

            fail_names.clear()
            retried_update = await upload("离线导入.md", updated_body)
            assert retried_update.json()["files"][0]["request_id"] == update_request
            assert retried_update.json()["files"][0]["status"] == "accepted"
            assert len(dispatch_calls) == 2
            update_args, update_kwargs = dispatch_calls[1]
            await _process_file_upload(*update_args, **update_kwargs)
            async with db.async_session_maker() as session:
                current = await session.get(db.Document, doc_id)
                assert current.content_needs_reindexing is False
                assert "修订尾段" in current.content
                generation_two = await session.scalar(text("SELECT generation FROM documents_fts_content_map WHERE document_id=:id"), {"id": doc_id})
                assert generation_two != generation_one
                assert [hit["document_id"] for hit in await KnowledgeBaseService(session).search_documents("修订尾段", space_id)] == [doc_id]
                assert await KnowledgeBaseService(session).search_documents("表格尾部词", space_id) == []
                assert (await session.execute(text("SELECT count(*) FROM local_import_jobs"))).scalar_one() == 0
            assert not update_staged.exists()

            # A versionless legacy Local message is rejected without creating a document.
            try:
                await _process_file_upload(str(update_staged), "legacy.md", space_id, str(identity.user_id))
            except RuntimeError as exc:
                assert "missing" in str(exc).lower()
            else:
                raise AssertionError("legacy Local message was accepted")

            # Legacy reindex/BlockNote messages cannot apply without current version.
            instance_id = create_kwargs["instance_id"]
            assert await _reindex_document(doc_id, str(identity.user_id)) is False
            assert await _reindex_document(doc_id, str(identity.user_id), expected_generation="stale", instance_id=instance_id) is False
            await _populate_blocknote_for_documents([doc_id], expected_generations={doc_id: "stale"})
            async with db.async_session_maker() as session:
                assert (await session.get(db.Document, doc_id)).blocknote_document is None
            await _populate_blocknote_for_documents([doc_id], expected_generations={doc_id: generation_two})
            async with db.async_session_maker() as session:
                current = await session.get(db.Document, doc_id)
                assert current.blocknote_document is not None
                assert current.document_metadata.get("_local_content_source") == "generated"

            # Returning to the initial file must not be mistaken for a duplicate.
            from app.utils.document_converters import generate_content_hash
            async with db.async_session_maker() as session:
                assert (await session.get(db.Document, doc_id)).content_hash == generate_content_hash(updated_body.decode(), space_id)
            previous_ids = None
            for expected in (original, original):
                await upload("离线导入.md", expected)
                args, kwargs = dispatch_calls[-1]
                await _process_file_upload(*args, **kwargs)
                async with db.async_session_maker() as session:
                    restored = await session.get(db.Document, doc_id)
                    assert restored.content == original.decode()
                    assert restored.content_hash == generate_content_hash(original.decode(), space_id)
                    assert not await KnowledgeBaseService(session).search_documents("修订尾段", space_id)
                    ids = list(await session.scalars(select(db.Chunk.id).where(db.Chunk.document_id == doc_id)))
                    if previous_ids is not None:
                        assert ids == previous_ids
                    previous_ids = ids

            # A failed worker must release the same staged request for retry.
            import pytest
            from app.services.local_document_write import (
                StaleLocalImportError, claim_local_import, finish_local_import_job,
                revalidate_local_import,
            )

            async def upload_worker():
                return (await upload("worker.md", b"worker content")).json()["files"][0]

            item = await upload_worker()
            request_id = item["request_id"]
            args, kwargs = dispatch_calls[-1]
            with patch("app.tasks.document_processors.file_processors.process_file_in_background",
                       side_effect=RuntimeError("parser unavailable")):
                with pytest.raises(RuntimeError, match="parser unavailable"):
                    await _process_file_upload(*args, **kwargs)
            assert Path(args[0]).exists()
            retried = await upload_worker()
            assert retried["status"] == "accepted" and retried["request_id"] == request_id, retried

            # Simulate a stalled parser that wakes up after another delivery takes over.
            async with db.async_session_maker() as old:
                async with claim_local_import(old, request_id, instance_id) as claimed:
                    assert claimed
                    assert (await upload_worker())["status"] == "already_processing"
                    async with db.async_session_maker() as session:
                        await session.execute(text(
                            "UPDATE local_import_jobs SET updated_at='2000-01-01' WHERE request_id=:id"
                        ), {"id": request_id})
                        await session.commit()
                    reclaimed = await upload_worker()
                    assert reclaimed["status"] == "accepted" and reclaimed["request_id"] == request_id
                    with pytest.raises(StaleLocalImportError):
                        await revalidate_local_import(old, str(identity.user_id), space_id, instance_id)
                    assert not await finish_local_import_job(old, request_id, instance_id)
                    assert Path(args[0]).exists()
            args, kwargs = dispatch_calls[-1]
            await asyncio.gather(_process_file_upload(*args, **kwargs), _process_file_upload(*args, **kwargs))
            assert not Path(args[0]).exists()
            async with db.async_session_maker() as session:
                assert await session.scalar(text("SELECT count(*) FROM documents WHERE title='worker.md'")) == 1
                assert await session.scalar(text(
                    "SELECT count(*) FROM local_import_jobs WHERE request_id=:id"
                ), {"id": request_id}) == 0

            # Batch result is per item: one queued, one retryable, neither aborts the other.
            fail_names.add("失败项.md")
            batch = await client.post(
                "documents/fileupload", headers=auth,
                data={"search_space_id": str(space_id)},
                files=[
                    ("files", ("成功项.md", b"batch success", "text/markdown")),
                    ("files", ("失败项.md", b"batch retry", "text/markdown")),
                ],
            )
            assert batch.status_code == 200, batch.text
            statuses = {item["filename"]: item["status"] for item in batch.json()["files"]}
            assert statuses == {"成功项.md": "accepted", "失败项.md": "retry"}, statuses

asyncio.run(main())
"""
    )
