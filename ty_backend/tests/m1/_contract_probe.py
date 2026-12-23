"""M1/T8 业务契约探针：在迁移生成的真实库上验证双库语义。

每个 case 自建最小样本（1 个用户 / 1 个空间），复用 app.db 模型与
app.utils.rbac 领域函数；输出可供断言的结构化结果。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))


def _session_maker():
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.bootstrap import bootstrap
    from app.infrastructure.database.engine import make_engine

    engine = make_engine(bootstrap(), pooled=False)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _new_user(session, tag: str):
    import app.db as db

    user = db.User(
        email=f"m1-{tag}-{uuid.uuid4().hex[:8]}@example.invalid",
        hashed_password="hash",
        is_active=True,
        is_superuser=False,
        is_verified=True,
    )
    session.add(user)
    await session.flush()
    return user


async def _new_space(session, user, name: str = "M1"):
    import app.db as db

    space = db.SearchSpace(name=name, user_id=user.id)
    session.add(space)
    await session.flush()
    return space


async def case_rbac(session) -> dict:
    from fastapi import HTTPException

    import app.db as db
    from app.utils.rbac import check_permission

    owner = await _new_user(session, "owner")
    space = await _new_space(session, owner)
    owner_role = db.SearchSpaceRole(
        name="Owner", permissions=["*"], is_system_role=True, search_space_id=space.id
    )
    viewer_role = db.SearchSpaceRole(
        name="Viewer", permissions=[], is_system_role=True, search_space_id=space.id
    )
    session.add_all([owner_role, viewer_role])
    await session.flush()
    session.add(
        db.SearchSpaceMembership(
            user_id=owner.id,
            search_space_id=space.id,
            role_id=owner_role.id,
            is_owner=True,
        )
    )

    viewer = await _new_user(session, "viewer")
    session.add(
        db.SearchSpaceMembership(
            user_id=viewer.id,
            search_space_id=space.id,
            role_id=viewer_role.id,
        )
    )
    invite = db.SearchSpaceInvite(
        invite_code=f"m1-{uuid.uuid4().hex[:10]}",
        search_space_id=space.id,
        role_id=viewer_role.id,
    )
    session.add(invite)
    await session.flush()
    joiner = await _new_user(session, "joiner")
    membership = db.SearchSpaceMembership(
        user_id=joiner.id,
        search_space_id=space.id,
        role_id=viewer_role.id,
        invited_by_invite_id=invite.id,
    )
    session.add(membership)
    await session.commit()

    await check_permission(session, owner, space.id, "documents:read")
    viewer_denied = None
    try:
        await check_permission(session, viewer, space.id, "documents:read")
    except HTTPException as exc:
        viewer_denied = exc.status_code

    await session.delete(invite)
    await session.commit()
    await session.refresh(membership)

    from sqlalchemy import text

    raw_memberships = await session.scalar(
        text(
            "SELECT count(*) FROM search_space_memberships WHERE search_space_id = :space"
        ),
        {"space": space.id},
    )
    joined_memberships = await session.scalar(
        text(
            "SELECT count(*) FROM search_space_memberships m "
            'JOIN "user" u ON m.user_id = u.id WHERE m.search_space_id = :space'
        ),
        {"space": space.id},
    )

    await session.delete(space)
    await session.commit()
    from sqlalchemy import func, select

    remaining = await session.scalar(
        select(func.count()).select_from(db.SearchSpaceMembership)
    )

    return {
        "owner_allowed": True,
        "viewer_denied_status": viewer_denied,
        "invite_set_null": membership.invited_by_invite_id is None,
        "memberships_after_cascade": int(remaining or 0),
        "uuid_length": len(str(owner.id)),
        "uuid_has_hyphen": "-" in str(owner.id),
        "raw_memberships": int(raw_memberships or 0),
        "joined_memberships": int(joined_memberships or 0),
    }


async def case_json(session) -> dict:
    from datetime import UTC, datetime

    from sqlalchemy import text

    import app.db as db

    user = await _new_user(session, "json")
    space_null = await _new_space(session, user, "null")
    space_empty = await _new_space(session, user, "empty")
    space_empty.zenkb_collection_ids = []
    space_list = await _new_space(session, user, "list")
    space_list.zenkb_collection_ids = ["collection-a"]
    role_a = db.SearchSpaceRole(
        name="RoleA", permissions=[], search_space_id=space_null.id
    )
    role_b = db.SearchSpaceRole(
        name="RoleB", permissions=[], search_space_id=space_null.id
    )
    document = db.Document(
        title="json",
        document_type=db.DocumentType.NOTE,
        content="正文",
        content_hash=f"json-{uuid.uuid4().hex}",
        search_space_id=space_null.id,
        document_metadata={"nested": {"depth": 1}},
    )
    session.add_all([role_a, role_b, document])
    await session.commit()

    document.document_metadata = {"nested": {"depth": 2}, "added": [1, 2]}
    await session.commit()
    await session.refresh(document)
    await session.refresh(space_empty)
    await session.refresh(space_list)

    direct = await session.execute(
        text(
            "INSERT INTO searchspaces (name, user_id, citations_enabled, "
            "qna_custom_instructions, created_at) "
            "VALUES (:name, :user_id, :citations_enabled, '', :created_at) RETURNING id"
        ),
        {
            "name": "direct",
            "user_id": str(user.id),
            "citations_enabled": True,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        },
    )
    direct_id = direct.scalar_one()
    await session.commit()
    row = (
        await session.execute(
            text("SELECT zenkb_collection_ids FROM searchspaces WHERE id=:id"),
            {"id": direct_id},
        )
    ).first()

    return {
        "null": space_null.zenkb_collection_ids,
        "empty": space_empty.zenkb_collection_ids,
        "list": space_list.zenkb_collection_ids,
        "direct_insert_null": row[0] is None,
        "nested_reload": document.document_metadata,
        "permissions_isolated": role_a.permissions is not role_b.permissions
        and list(role_a.permissions) == []
        and list(role_b.permissions) == [],
    }


async def case_documents(session) -> dict:
    from sqlalchemy import text

    import app.db as db
    from app.bootstrap import bootstrap

    profile = bootstrap().profile
    user = await _new_user(session, "doc")
    space_a = await _new_space(session, user, "A")
    space_b = await _new_space(session, user, "B")
    shared_hash = f"shared-{uuid.uuid4().hex}"
    document = await _make_document(session, space_a.id, "A", shared_hash)
    chunk = db.Chunk(content="chunk", document_id=document.id)
    session.add(chunk)
    await session.commit()

    embedding_null = document.embedding is None and chunk.embedding is None

    conflict = None
    try:
        await _make_document(session, space_b.id, "B", shared_hash)
        await session.commit()
        conflict = "inserted"
    except Exception as exc:
        await session.rollback()
        conflict = type(exc).__name__
    await session.rollback()

    result = {
        "profile": profile,
        "embedding_null": embedding_null,
        "cross_space_same_hash": conflict,
    }
    if profile == "server":
        rows = (
            await session.execute(
                text(
                    "SELECT c.relname, format_type(a.atttypid, a.atttypmod) "
                    "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
                    "WHERE c.relnamespace = current_schema()::regnamespace "
                    "AND c.relname IN ('documents','chunks') AND a.attname='embedding' "
                    "AND NOT a.attisdropped ORDER BY c.relname"
                )
            )
        ).all()
        result["dimensions"] = [list(row) for row in rows]
        indexes = (
            await session.execute(
                text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                    "AND indexname IN ('document_vector_index','chucks_vector_index')"
                )
            )
        ).all()
        result["vector_indexes"] = sorted(row[0] for row in indexes)
    return result


async def _make_document(session, space_id: int, title: str, content_hash: str):
    import app.db as db

    document = db.Document(
        title=title,
        document_type=db.DocumentType.NOTE,
        content="正文",
        content_hash=content_hash,
        search_space_id=space_id,
    )
    session.add(document)
    await session.flush()
    return document


async def case_books(session) -> dict:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select, text, update

    import app.db as db
    from app.bootstrap import bootstrap

    user = await _new_user(session, "book")
    space = await _new_space(session, user, "book")
    book = db.Book(title="M1 Book", search_space_id=space.id, created_by_id=user.id)
    session.add(book)
    await session.flush()

    first = db.BookChapter(book_id=book.id, chapter_key="c1", title="一", order_index=0)
    second = db.BookChapter(
        book_id=book.id, chapter_key="c2", title="二", order_index=1
    )
    session.add_all([first, second])
    await session.commit()
    book_id, chapter_id, chapter_version = book.id, first.id, first.version

    ordered = [
        row.chapter_key
        for row in (
            await session.scalars(
                select(db.BookChapter)
                .where(db.BookChapter.book_id == book.id)
                .order_by(db.BookChapter.order_index)
            )
        )
    ]

    duplicate = None
    try:
        session.add(
            db.BookChapter(
                book_id=book.id, chapter_key="c1", title="重复", order_index=2
            )
        )
        await session.commit()
        duplicate = "inserted"
    except Exception as exc:
        await session.rollback()
        duplicate = type(exc).__name__

    # 回滚后同一会话仍可用。
    session.add(
        db.BookChapter(book_id=book_id, chapter_key="c3", title="三", order_index=2)
    )
    await session.commit()

    snapshot = db.BookChapterSnapshot(
        book_id=book_id,
        chapter_id=chapter_id,
        version=1,
        trigger="manual",
        title="一",
        content_md="第一版",
    )
    session.add(snapshot)
    await session.commit()
    snapshot_duplicate = None
    try:
        session.add(
            db.BookChapterSnapshot(
                book_id=book_id,
                chapter_id=chapter_id,
                version=1,
                trigger="manual",
                title="一",
                content_md="重复",
            )
        )
        await session.commit()
        snapshot_duplicate = "inserted"
    except Exception as exc:
        await session.rollback()
        snapshot_duplicate = type(exc).__name__

    stale = await session.execute(
        update(db.BookChapter)
        .where(db.BookChapter.id == chapter_id, db.BookChapter.version == 99)
        .values(version=99)
    )
    fresh = await session.execute(
        update(db.BookChapter)
        .where(
            db.BookChapter.id == chapter_id,
            db.BookChapter.version == chapter_version,
        )
        .values(version=db.BookChapter.version + 1)
    )
    await session.commit()

    recent = await session.scalars(
        select(db.BookChapter).where(
            db.BookChapter.created_at >= datetime.now(UTC) - timedelta(hours=1)
        )
    )
    reloaded = await session.get(db.BookChapter, chapter_id)
    if bootstrap().profile == "local":
        index_sql = text("PRAGMA index_list('book_chapter_snapshots')")
        name_position = 1
    else:
        index_sql = text(
            "SELECT indexname, indexname FROM pg_indexes "
            "WHERE schemaname = current_schema() AND tablename = 'book_chapter_snapshots'"
        )
        name_position = 0
    snapshot_indexes = [
        row[name_position] for row in (await session.execute(index_sql)).all()
    ]
    return {
        "chapter_order": ordered,
        "duplicate_chapter": duplicate,
        "duplicate_snapshot": snapshot_duplicate,
        "stale_update_rows": stale.rowcount,
        "fresh_update_rows": fresh.rowcount,
        "chapters_within_window": len(list(recent)),
        "utc_stored": reloaded.created_at.utcoffset() is not None,
        "snapshot_indexes": snapshot_indexes,
    }


async def case_google(session) -> dict:
    from sqlalchemy import func, select, text

    import app.db as db

    user = await _new_user(session, "google")
    user_id = str(user.id)
    account = db.OAuthAccount(
        user_id=user.id,
        oauth_name="google",
        access_token="token",
        account_id=f"google-{uuid.uuid4().hex[:8]}",
        account_email=user.email,
    )
    session.add(account)
    await session.commit()

    loaded = (
        await session.execute(
            select(db.OAuthAccount).where(db.OAuthAccount.user_id == user.id)
        )
    ).scalar_one()
    account_email = loaded.account_email

    orm_delete = None
    try:
        await session.delete(user)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        orm_delete = type(exc).__name__

    # 数据库层外键是 ON DELETE CASCADE：直接删除用户会清理 OAuth 行。
    await session.execute(
        text('DELETE FROM "user" WHERE id = :user_id'), {"user_id": user_id}
    )
    await session.commit()
    remaining = await session.scalar(
        select(func.count())
        .select_from(db.OAuthAccount)
        .where(db.OAuthAccount.user_id == user_id)
    )
    return {
        "account_email": account_email,
        "orm_delete": orm_delete,
        "oauth_after_db_delete": int(remaining or 0),
    }


async def case_translation(session):
    from sqlalchemy import delete, func, select
    from sqlalchemy.exc import IntegrityError

    import app.db as db

    user = await _new_user(session, "translation")
    space = await _new_space(session, user, "translation")
    item = db.ReaderItem(
        search_space_id=space.id,
        source_type="upload",
        source_id=uuid.uuid4().hex,
        title="Test",
        format="md",
    )
    session.add(item)
    await session.flush()
    chapter = db.ReaderChapter(
        reader_item_id=item.id, chapter_key="one", title="Chapter"
    )
    session.add(chapter)
    await session.flush()
    ids = {"chapter_id": chapter.id, "reader_item_id": item.id}
    block = db.ReaderBlock(**ids, source_text="text", content_hash="a" * 64)
    job = db.TranslationJob(
        **ids, search_space_id=space.id, created_by_id=user.id, target_lang="zh"
    )
    session.add_all([block, job])
    await session.flush()
    values = {
        **ids,
        "block_id": block.id,
        "content_hash": block.content_hash,
        "target_lang": "zh",
        "translated_text": "译文",
        "provider": "fake",
        "model_name": "fake",
    }
    session.add(db.BlockTranslation(**values))
    await session.commit()
    job_id = job.id
    duplicate = False
    try:
        async with session.begin_nested():
            session.add(db.BlockTranslation(**values))
            await session.flush()
    except IntegrityError:
        duplicate = True
    session.expunge_all()
    translations = select(db.BlockTranslation).where(
        db.BlockTranslation.block_id == block.id
    )
    loaded = (await session.scalars(translations)).one()
    await session.execute(
        delete(db.ReaderChapter).where(db.ReaderChapter.id == chapter.id)
    )
    await session.commit()
    remaining = await session.scalar(
        select(func.count()).select_from(translations.subquery())
    )
    detached = (await session.get(db.TranslationJob, job_id)).chapter_id is None
    await session.execute(delete(db.ReaderItem).where(db.ReaderItem.id == item.id))
    await session.commit()
    session.expunge_all()
    return {
        "text": loaded.translated_text,
        "duplicate": duplicate,
        "remaining": remaining,
        "chapter_detached": detached,
        "job_removed": await session.get(db.TranslationJob, job_id) is None,
    }


CASES = {
    "translation": case_translation,
    "rbac": case_rbac,
    "json": case_json,
    "documents": case_documents,
    "books": case_books,
    "google": case_google,
}


async def _run(case: str) -> dict:
    import os

    if os.environ.get("APP_PROFILE") == "server":
        from tests.m1.pg_guard import verify_target

        verify_target(os.environ["DATABASE_URL"], os.environ)
    engine, maker = _session_maker()
    try:
        async with maker() as session:
            return await CASES[case](session)
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    try:
        payload = asyncio.run(_run(opts.case))
    except Exception:
        import traceback

        Path(opts.result).write_text(
            json.dumps({"error": traceback.format_exc()}), encoding="utf-8"
        )
        return 1
    Path(opts.result).write_text(
        json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
