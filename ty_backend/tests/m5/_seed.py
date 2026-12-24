"""M5 共享样本：在一次性 PostgreSQL 上复用 M4 业务场景并补齐迁移样本。

不新建大规模数据：先跑共享的 ``exercise_business_flow``，再只补充预检与
复制需要区分的少数行（认证三态、文档分块、对话、播客、父子章节、导出记录）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sqlalchemy import select


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def seed_source(root: Path) -> dict:
    from app import db
    from tests.m4.business_flow import exercise_business_flow

    root = Path(root)
    export_dir = root / "exports"
    file_root = root
    (file_root / "podcasts").mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)

    flow = await exercise_business_flow(
        {
            "sample_path": str(root / "sample.md"),
            "export_dir": str(export_dir),
        }
    )

    audio = file_root / "podcasts" / "m5-sample.mp3"
    audio.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00M5 podcast fixture")

    async with db.async_session_maker() as session:
        owner = await session.scalar(
            select(db.User).where(db.User.email == "m4-flow@example.com")
        )
        outsider = await session.scalar(
            select(db.User).where(db.User.email == "m4-outsider@example.com")
        )
        assert owner is not None and outsider is not None
        space = await session.scalar(
            select(db.SearchSpace).where(db.SearchSpace.user_id == owner.id)
        )
        other_space = await session.scalar(
            select(db.SearchSpace).where(db.SearchSpace.user_id == outsider.id)
        )
        assert space is not None and other_space is not None

        # ZenKB 三态：NULL=继承、[]=禁用、非空=限定集合。
        space.zenkb_collection_ids = None
        other_space.zenkb_collection_ids = ["kb-m5-beta"]
        disabled = db.SearchSpace(
            name="M5 Disabled ZenKB",
            user_id=owner.id,
            zenkb_collection_ids=[],
        )
        session.add(disabled)
        await session.flush()
        session.add(
            db.SearchSpaceMembership(
                user_id=owner.id, search_space_id=disabled.id, is_owner=True
            )
        )

        body = (
            "# 迁移长文\n\n"
            "> 第一段引用：经络穴位与阴阳五行。\n\n"
            "正文继续描述木火土金的生克关系。\n\n"
            "## 尾段\n\n文末关键字青竹与松风。\n"
        )
        document = db.Document(
            title="迁移长文",
            document_type=db.DocumentType.FILE,
            document_metadata={"original_filename": "m5-long.md"},
            content=body,
            content_hash=_hash(body),
            embedding=[0.1] * 768,
            search_space_id=space.id,
        )
        session.add(document)
        await session.flush()
        session.add_all(
            [
                db.Chunk(
                    content=body.split("## 尾段")[0],
                    embedding=[0.1] * 768,
                    document_id=document.id,
                ),
                db.Chunk(
                    content="文末关键字青竹与松风。",
                    embedding=[0.1] * 768,
                    document_id=document.id,
                ),
            ]
        )

        thread = db.NewChatThread(title="迁移对话", search_space_id=space.id)
        session.add(thread)
        await session.flush()
        session.add_all(
            [
                db.NewChatMessage(
                    role=db.NewChatMessageRole.USER,
                    content=[{"type": "text", "text": "已完成的问题"}],
                    thread_id=thread.id,
                ),
                db.NewChatMessage(
                    role=db.NewChatMessageRole.ASSISTANT,
                    content=[{"type": "text", "text": "已完成的回答"}],
                    thread_id=thread.id,
                ),
            ]
        )

        podcast = db.Podcast(
            title="迁移播客",
            podcast_transcript=[{"speaker": "A", "text": "播客样本"}],
            file_location=str(audio),
            search_space_id=space.id,
        )
        session.add(podcast)

        book = await session.scalar(
            select(db.Book).where(db.Book.search_space_id == space.id)
        )
        assert book is not None
        parent = db.BookChapter(
            book_id=book.id,
            chapter_key="m5-parent",
            node_kind="chapter",
            order_index=5,
            level=1,
            title="父章节",
            status="final",
            content_md="父章节正文。",
            citations_json={},
            beat_sheet=[],
            word_count=4,
            content_hash=_hash("父章节正文。"),
            version=1,
        )
        session.add(parent)
        await session.flush()
        child = db.BookChapter(
            book_id=book.id,
            parent_id=parent.id,
            chapter_key="m5-child",
            node_kind="section",
            order_index=6,
            level=2,
            title="子章节",
            status="final",
            content_md="子章节正文。",
            citations_json={},
            beat_sheet=[],
            word_count=4,
            content_hash=_hash("子章节正文。"),
            version=1,
        )
        session.add(child)

        export_files = sorted(export_dir.rglob("*.zip"))
        assert len(export_files) == 1, export_files
        artifact = export_files[0]
        session.add(
            db.BookJob(
                search_space_id=space.id,
                book_id=book.id,
                job_type="export",
                status="completed",
                params={"format": "markdown_zip"},
                progress_current=1,
                progress_total=1,
                artifact_path=artifact.relative_to(export_dir).as_posix(),
                created_by_id=owner.id,
            )
        )

        reader = await session.scalar(
            select(db.ReaderItem).where(db.ReaderItem.source_id == "m4-shared-reader")
        )
        assert reader is not None
        reader.item_metadata = {
            **(reader.item_metadata or {}),
            "_local_parse": {
                "status": "dispatched",
                "staged_path": "reader-imports/missing-temp.md",
            },
        }
        await session.commit()

        return {
            "flow": flow,
            "owner_email": owner.email,
            "outsider_email": outsider.email,
            "space_id": space.id,
            "other_space_id": other_space.id,
            "disabled_space_id": disabled.id,
            "document_id": document.id,
            "thread_id": thread.id,
            "podcast_id": podcast.id,
            "book_id": book.id,
            "parent_chapter_id": parent.id,
            "child_chapter_id": child.id,
            "reader_item_id": reader.id,
            "document_content": body,
            "podcast_file": str(audio),
            "artifact_path": artifact.relative_to(export_dir).as_posix(),
        }


def main(root: str) -> None:
    import asyncio
    import sys

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    result = asyncio.run(seed_source(Path(root)))
    print("M5_SEED=" + json.dumps(result, ensure_ascii=False, default=str))
