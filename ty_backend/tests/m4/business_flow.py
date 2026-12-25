"""Shared deterministic business scenario injected into Local/Server test processes."""

from __future__ import annotations

import copy
import hashlib
import zipfile
from pathlib import Path


async def exercise_business_flow(stack: dict) -> dict:
    from sqlalchemy import func, select

    from app import db
    from app.config import config
    from app.services import translation_job
    from app.services.reader.file_parser import parse_uploaded_file
    from app.services.reader.persistence import persist_parsed_book
    from app.services.translation.base import TranslationResult
    from app.services.translation.service import upsert_block_translation
    from app.services.writing import reader_publish_service
    from app.services.writing.exporter.export_service import run_book_export
    from app.services.writing.proposal_service import apply_proposal
    from app.services.writing.source_service import create_source

    export_dir = Path(stack["export_dir"])
    export_dir.mkdir(parents=True, exist_ok=True)
    config.WRITING_EXPORT_DIR = str(export_dir)
    config.WRITING_ENABLED = True
    config.WRITING_AI_ENABLED = True
    config.WRITING_EXPORT_ENABLED = True
    config.READER_ENABLED = True

    async with db.async_session_maker() as session:
        user = db.User(
            email="m4-flow@example.com",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        space = db.SearchSpace(name="M4 Shared Flow", user_id=user.id)
        session.add(space)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                user_id=user.id, search_space_id=space.id, is_owner=True
            )
        )
        outsider = db.User(
            email="m4-outsider@example.com",
            hashed_password="x",
            is_active=True,
            is_verified=True,
        )
        session.add(outsider)
        await session.flush()
        other_space = db.SearchSpace(name="M4 Outsider Space", user_id=outsider.id)
        session.add(other_space)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                user_id=outsider.id,
                search_space_id=other_space.id,
                is_owner=True,
            )
        )
        await session.commit()
        user_id, space_id = user.id, space.id
        outsider_id, other_space_id = outsider.id, other_space.id

    sample = Path(stack["sample_path"])
    sample.write_text("# 共享场景\n\n青竹与松风的阅读摘录正文。\n", encoding="utf-8")
    async with db.async_session_maker() as session:
        item = db.ReaderItem(
            search_space_id=space_id,
            source_type="uploaded_book",
            source_id="m4-shared-reader",
            title="Shared Reader",
            kind="book",
            format="markdown",
            source_lang="auto",
            parse_status="parsing",
        )
        session.add(item)
        await session.flush()
        parsed = parse_uploaded_file(sample, "markdown", title="Shared Reader")
        parsed.metadata = {"original_filename": sample.name}
        await persist_parsed_book(session, item, parsed)
        chapter = await session.scalar(
            select(db.ReaderChapter).where(db.ReaderChapter.reader_item_id == item.id)
        )
        block = await session.scalar(
            select(db.ReaderBlock).where(db.ReaderBlock.reader_item_id == item.id)
        )
        assert chapter is not None and block is not None
        locator = {
            "reader_item_id": item.id,
            "chapter_id": chapter.id,
            "block_id": block.id,
        }
        progress = db.ReadingProgress(
            user_id=user_id,
            reader_item_id=item.id,
            last_chapter_id=chapter.id,
            last_block_id=block.id,
            progress_percent=37.5,
            bookmarks=[
                {"id": "import-bm", "chapter_id": chapter.id, "block_id": block.id}
            ],
            view_prefs={"fontSize": 18},
        )
        session.add(progress)
        job = db.TranslationJob(
            search_space_id=space_id,
            reader_item_id=item.id,
            target_lang="zh-CN",
            style="standard",
            status="queued",
            total_blocks=1,
            celery_task_id="flow-translation-1",
            created_by_id=user_id,
        )
        session.add(job)
        await session.commit()
        item_id, chapter_id, block_id, job_id, locator = (
            item.id,
            chapter.id,
            block.id,
            job.id,
            locator,
        )
        bookmark_before = copy.deepcopy(progress.bookmarks)

    calls = []

    class Provider:
        provider_name = "deterministic"
        model_name = "flow-model"
        placeholder_mode = "llm"

        async def translate_once(self, request):
            calls.append(request.text)
            return TranslationResult(
                text="自动译文初稿", provider="deterministic", model_name="flow-model"
            )

    provider = Provider()
    async with db.async_session_maker() as session:
        if config.is_local:
            from unittest.mock import patch

            from app.infrastructure.tasks.local_dispatcher import LocalTaskDispatcher
            from app.infrastructure.tasks.local_runner import run_once

            dispatcher = LocalTaskDispatcher()
            await dispatcher.submit(
                "translate_reader_item_task",
                (job_id,),
                {},
                task_id="flow-translation-1",
            )
            with patch.object(
                translation_job, "get_translation_provider", return_value=provider
            ):
                assert await run_once()
            assert (await dispatcher.state("flow-translation-1")).state == "COMPLETED"
        else:
            assert await translation_job._run_translation_job(
                session, job_id, provider=provider, task_id="flow-translation-1"
            )
        saved = await upsert_block_translation(
            session,
            await session.get(db.ReaderBlock, block_id),
            "zh-CN",
            "standard",
            "人工改写译文",
            "user",
            "manual",
            is_user_edited=True,
            overwrite_user_edited=False,
        )
        await session.commit()
        assert saved.translated_text == "人工改写译文"
        job2 = db.TranslationJob(
            search_space_id=space_id,
            reader_item_id=item_id,
            target_lang="zh-CN",
            style="standard",
            status="queued",
            total_blocks=1,
            celery_task_id="flow-translation-2",
            created_by_id=user_id,
        )
        session.add(job2)
        await session.commit()
        job2_id = job2.id
    async with db.async_session_maker() as session:
        assert await translation_job._run_translation_job(
            session, job2_id, provider=provider, task_id="flow-translation-2"
        )
        manual = await session.scalar(
            select(db.BlockTranslation).where(db.BlockTranslation.block_id == block_id)
        )
        assert manual.is_user_edited is True
        assert manual.translated_text == "人工改写译文"
        saved_progress = await session.get(db.ReadingProgress, progress.id)
        assert saved_progress.bookmarks == bookmark_before
        assert len(calls) == 1

    async with db.async_session_maker() as session:
        book = db.Book(
            search_space_id=space_id,
            created_by_id=user_id,
            title="Shared Business Flow",
            book_type="nonfiction",
            language="zh-CN",
            status="drafting",
            style_guide={},
            source_scope={},
            cover_config={},
        )
        session.add(book)
        await session.flush()
        chapter = db.BookChapter(
            book_id=book.id,
            chapter_key="flow-chapter",
            node_kind="chapter",
            order_index=0,
            level=1,
            title="Flow Chapter",
            status="final",
            content_md="已有正文。",
            citations_json={},
            beat_sheet=[],
            word_count=4,
            content_hash=hashlib.sha256("已有正文。".encode()).hexdigest(),
            version=1,
        )
        session.add(chapter)
        await session.flush()
        source = await create_source(
            session,
            book.id,
            {
                "chapter_id": chapter.id,
                "source_type": "reader_block",
                "source_ref_id": str(block_id),
                "title": "阅读摘录",
                "excerpt": "青竹与松风的阅读摘录正文。",
                "locator": locator,
                "usage_role": "evidence",
            },
        )
        assert source.locator == locator
        proposal = db.BookProposal(
            book_id=book.id,
            chapter_id=chapter.id,
            proposal_type="chapter_patch",
            title="补充共享链路段落",
            payload={
                "mode": "append",
                "replacement_text": "提案审批后的新增段落。",
            },
            status="pending",
        )
        session.add(proposal)
        await session.commit()
        book_id, chapter_id, proposal_id = book.id, chapter.id, proposal.id
        old_version = chapter.version

    async with db.async_session_maker() as session:
        book = await session.get(db.Book, book_id)
        chapter = await session.get(db.BookChapter, chapter_id)
        approved = await apply_proposal(
            session,
            book,
            proposal_id,
            user_id=user_id,
            expected_version=old_version,
        )
        assert approved["proposal"].status == "approved"
        assert approved["chapter"].version == old_version + 1
        snapshots = int(
            await session.scalar(
                select(func.count())
                .select_from(db.BookChapterSnapshot)
                .where(
                    db.BookChapterSnapshot.chapter_id == chapter_id,
                    db.BookChapterSnapshot.trigger == "ai_pre_apply",
                )
            )
        )
        assert snapshots == 1
        if config.is_local:
            export = db.BookJob(
                search_space_id=space_id,
                book_id=book.id,
                job_type="export_book",
                params={"format": "markdown_zip"},
                created_by_id=user_id,
                celery_task_id="flow-export",
            )
            session.add(export)
            await session.commit()
            await dispatcher.submit(
                "writing.run_book_job", (export.id,), {}, task_id="flow-export"
            )
            assert await run_once()
            await session.refresh(export)
            assert export.status == "completed", export.error_message
            artifact_path = export_dir / export.artifact_path
        else:
            artifact = await run_book_export(
                session,
                book=book,
                export_format="markdown_zip",
                user_id=user_id,
            )
            artifact_path = artifact.path
        assert artifact_path.is_file() and artifact_path.stat().st_size > 0
        with zipfile.ZipFile(artifact_path) as archive:
            exported_text = "\n".join(
                archive.read(name).decode("utf-8", "replace")
                for name in archive.namelist()
                if not name.endswith("/")
            )
        assert "已有正文" in exported_text
        assert "提案审批后的新增段落" in exported_text
        published = await reader_publish_service.publish_book_to_reader(session, book)
        assert published["created"] is True
        reader_id = published["reader_item_id"]

    async with db.async_session_maker() as session:
        pub_chapter = await session.scalar(
            select(db.ReaderChapter).where(db.ReaderChapter.reader_item_id == reader_id)
        )
        pub_block = await session.scalar(
            select(db.ReaderBlock)
            .where(db.ReaderBlock.reader_item_id == reader_id)
            .order_by(db.ReaderBlock.order_index)
        )
        published_progress = db.ReadingProgress(
            user_id=user_id,
            reader_item_id=reader_id,
            last_chapter_id=pub_chapter.id,
            last_block_id=pub_block.id,
            progress_percent=42.0,
            bookmarks=[
                {
                    "id": "published-bm",
                    "chapter_id": pub_chapter.id,
                    "block_id": pub_block.id,
                }
            ],
            view_prefs={"fontSize": 20},
        )
        session.add(published_progress)
        await session.commit()
        published_bookmark_before = copy.deepcopy(published_progress.bookmarks)
        book = await session.get(db.Book, book_id)
        synced = await reader_publish_service.publish_book_to_reader(session, book)
        assert synced["created"] is False
        assert synced["reader_item_id"] == reader_id
        refreshed_progress = await session.get(
            db.ReadingProgress, published_progress.id
        )
        published_bookmark_after = copy.deepcopy(refreshed_progress.bookmarks)
        published_count = int(
            await session.scalar(
                select(func.count())
                .select_from(db.ReaderItem)
                .where(
                    db.ReaderItem.source_type == "book_draft",
                    db.ReaderItem.source_id == str(book_id),
                )
            )
        )
        exported_files = [
            path
            for path in export_dir.rglob("*")
            if path.is_file() and path.suffix == ".zip"
        ]
        assert len(exported_files) == 1
        assert published_count == 1
        from fastapi import HTTPException

        from app.db import Permission
        from app.utils.rbac import check_permission

        outsider = await session.get(db.User, outsider_id)
        try:
            await check_permission(
                session,
                outsider,
                space_id,
                Permission.DOCUMENTS_READ.value,
                "outsider must not read this space",
            )
        except HTTPException as exc:
            unauthorized_status = exc.status_code
        else:
            unauthorized_status = 200
        assert unauthorized_status == 403
        owner = await session.get(db.User, user_id)
        try:
            await check_permission(
                session,
                owner,
                other_space_id,
                Permission.PODCASTS_READ.value,
                "owner must not read another user's space",
            )
        except HTTPException as exc:
            cross_read_status = exc.status_code
        else:
            cross_read_status = 200
        assert cross_read_status == 403
        return {
            "bookmark_after": bookmark_before,
            "bookmark_before": bookmark_before,
            "published_bookmark_after": published_bookmark_after,
            "published_bookmark_before": published_bookmark_before,
            "source_locator": source.locator,
            "excerpt_locator": locator,
            "approved_version": approved["chapter"].version,
            "old_version": old_version,
            "published_count": published_count,
            "provider_calls": len(calls),
            "export_files": len(exported_files),
            "saved_translation": manual.translated_text,
            "unauthorized_status": unauthorized_status,
            "cross_read_status": cross_read_status,
        }
