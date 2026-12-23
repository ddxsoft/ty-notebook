"""M1 end-to-end integration flow against a real PostgreSQL database.

Set ``WRITING_TEST_DATABASE_URL`` (e.g.
``postgresql+asyncpg://postgres@127.0.0.1:55432/taiyi_m1``) to run it; the test
is skipped otherwise so the default suite stays hermetic. The target schema is
recreated from the ORM metadata for the writing domain plus the minimal FK
parents (user / searchspaces / reader_items / RBAC).
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import config
from app.db import (
    Base,
    Book,
    BookChapter,
    BookChapterSnapshot,
    SearchSpaceMembership,
    SearchSpaceRole,
    get_async_session,
)
from app.users import current_active_user

TEST_DATABASE_URL = os.getenv("WRITING_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="WRITING_TEST_DATABASE_URL is not configured",
)

USER_ID = UUID("11111111-1111-1111-1111-111111111111")
SPACE_ID = 5
FOREIGN_SPACE_ID = 99

WRITING_TABLES = (
    "books",
    "book_chapters",
    "book_chapter_snapshots",
    "book_entities",
    "book_chapter_sources",
    "book_proposals",
    "book_consistency_reports",
    "book_jobs",
)

RBAC_TABLES = (
    "search_space_roles",
    "search_space_invites",
    "search_space_memberships",
)


@pytest.fixture
async def session_maker():
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.execute(
            text('CREATE TABLE "user" (id UUID PRIMARY KEY)'),
        )
        await conn.execute(
            text(
                "CREATE TABLE searchspaces ("
                "id SERIAL PRIMARY KEY, name VARCHAR(200) NOT NULL, "
                "description TEXT)"
            )
        )
        await conn.execute(text("CREATE TABLE reader_items (id SERIAL PRIMARY KEY)"))
        await conn.execute(
            text('INSERT INTO "user" (id) VALUES (:uid)').bindparams(uid=USER_ID)
        )
        await conn.execute(
            text(
                "INSERT INTO searchspaces (id, name) VALUES "
                f"({SPACE_ID}, '主空间'), ({FOREIGN_SPACE_ID}, '外部空间')"
            )
        )
        tables = [
            Base.metadata.tables[name] for name in (*RBAC_TABLES, *WRITING_TABLES)
        ]
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables)
        )

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        role = SearchSpaceRole(
            search_space_id=SPACE_ID,
            name="Editor",
            description="editor",
            permissions=[
                "documents:create",
                "documents:read",
                "documents:update",
                "documents:delete",
            ],
            is_default=True,
            is_system_role=False,
        )
        session.add(role)
        await session.flush()
        session.add(
            SearchSpaceMembership(
                user_id=USER_ID,
                search_space_id=SPACE_ID,
                role_id=role.id,
                is_owner=False,
            )
        )
        await session.commit()

    yield maker
    await engine.dispose()


def _build_app(maker) -> FastAPI:
    from app.routes.writing_routes import writing_router

    app = FastAPI()
    app.include_router(writing_router, prefix="/api/v1")

    async def _session():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _session
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id=USER_ID)
    return app


def _flatten(nodes: list[dict]) -> list[dict]:
    flat: list[dict] = []
    for node in nodes:
        flat.append(node)
        flat.extend(_flatten(node.get("children") or []))
    return flat


async def _request(client: AsyncClient, method: str, url: str, **kwargs):
    return await client.request(method, url, **kwargs)


async def test_writing_m1_end_to_end(session_maker, monkeypatch):
    app = _build_app(session_maker)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. Create a book and seed the nonfiction template outline.
        created = await _request(
            client,
            "POST",
            "/api/v1/books",
            json={
                "search_space_id": SPACE_ID,
                "title": "研究方法论",
                "subtitle": "从问题到证据",
                "author": "太一",
                "book_type": "nonfiction",
                "target_audience": "研究生",
                "target_word_count": 70000,
                "initialize_from_template": True,
            },
        )
        assert created.status_code == 201, created.text
        book = created.json()
        book_id = book["id"]
        assert book["total_chapters"] == 4
        assert book["target_word_count"] == 70000
        assert book["style_guide"]["citation_style"] == "footnote"

        outline = (
            await _request(client, "GET", f"/api/v1/books/{book_id}/chapters")
        ).json()
        flat = _flatten(outline)
        assert [node["chapter_key"] for node in flat] == [
            "front-01",
            "part-01",
            "ch-01",
            "ch-02",
        ]
        part = next(node for node in flat if node["chapter_key"] == "part-01")
        chapter_one = next(node for node in flat if node["chapter_key"] == "ch-01")
        assert chapter_one["parent_id"] == part["id"]
        assert chapter_one["level"] == 2

        # 2. Add a chapter under the part, then drag it above chapter one.
        new_chapter = await _request(
            client,
            "POST",
            f"/api/v1/books/{book_id}/chapters",
            json={
                "title": "第 0 章 新章",
                "node_kind": "chapter",
                "parent_id": part["id"],
            },
        )
        assert new_chapter.status_code == 201, new_chapter.text
        new_chapter_body = new_chapter.json()
        assert new_chapter_body["chapter_key"] == "ch-03"
        assert new_chapter_body["level"] == 2
        assert new_chapter_body["version"] == 1

        by_key = {node["chapter_key"]: node for node in flat}
        reorder_items = [
            {"id": by_key["front-01"]["id"], "parent_id": None},
            {"id": part["id"], "parent_id": None},
            {"id": new_chapter_body["id"], "parent_id": part["id"]},
            {"id": by_key["ch-01"]["id"], "parent_id": part["id"]},
            {"id": by_key["ch-02"]["id"], "parent_id": part["id"]},
        ]
        reordered = await _request(
            client,
            "PUT",
            f"/api/v1/books/{book_id}/chapters/reorder",
            json={"items": reorder_items},
        )
        assert reordered.status_code == 200, reordered.text
        reordered_tree = reordered.json()
        assert [node["chapter_key"] for node in reordered_tree] == [
            "front-01",
            "part-01",
        ]
        assert [child["chapter_key"] for child in reordered_tree[1]["children"]] == [
            "ch-03",
            "ch-01",
            "ch-02",
        ]
        reordered_flat = _flatten(reordered_tree)
        assert [node["chapter_key"] for node in reordered_flat] == [
            "front-01",
            "part-01",
            "ch-03",
            "ch-01",
            "ch-02",
        ]
        assert [node["order_index"] for node in reordered_flat] == [0, 1, 2, 3, 4]

        # 3. Write the body and a beat sheet behind the optimistic lock.
        chapter_path = f"/api/v1/books/{book_id}/chapters/{new_chapter_body['id']}"
        first_save = await _request(
            client,
            "PUT",
            chapter_path,
            json={
                "expected_version": 1,
                "content_md": "第一版正文",
                "outline_brief": "提出核心命题",
                "status": "drafting",
                "beat_sheet": [
                    {"heading": "开场", "goal": "抛出问题", "target_words": 800},
                    {"heading": "论证", "goal": "给出证据", "done": True},
                ],
            },
        )
        assert first_save.status_code == 200, first_save.text
        assert first_save.json()["version"] == 2
        assert first_save.json()["word_count"] == 5
        assert first_save.json()["content_hash"]
        assert len(first_save.json()["beat_sheet"]) == 2

        stale = await _request(
            client,
            "PUT",
            chapter_path,
            json={"expected_version": 1, "content_md": "被拒绝的覆盖"},
        )
        assert stale.status_code == 409
        assert stale.json()["detail"]["current_version"] == 2

        # 4. Manual snapshot, then a second edit.
        snapshot = await _request(
            client,
            "POST",
            f"{chapter_path}/snapshots",
            json={"label": "初稿存档"},
        )
        assert snapshot.status_code == 201, snapshot.text
        snapshot_body = snapshot.json()
        assert snapshot_body["trigger"] == "manual"
        assert snapshot_body["word_count"] == 5

        second_save = await _request(
            client,
            "PUT",
            chapter_path,
            json={
                "expected_version": 2,
                "content_md": "第一版正文\n第二段 more words",
            },
        )
        assert second_save.status_code == 200, second_save.text
        assert second_save.json()["version"] == 3

        snapshots = (await _request(client, "GET", f"{chapter_path}/snapshots")).json()
        manual = next(row for row in snapshots if row["trigger"] == "manual")
        manual_id = manual["id"]
        assert snapshots[0]["id"] == manual_id

        diff = (
            await _request(
                client,
                "GET",
                f"{chapter_path}/snapshots/{manual_id}/diff",
            )
        ).json()
        assert diff["added_lines"] == 1
        assert diff["removed_lines"] == 0
        assert diff["old_word_count"] == 5
        assert diff["new_word_count"] > diff["old_word_count"]
        assert diff["word_delta"] == diff["new_word_count"] - 5
        assert any(line["op"] == "insert" for line in diff["lines"])

        # 5. Restore, then confirm the automatic pre_rollback guard snapshot.
        restored = await _request(
            client,
            "POST",
            f"{chapter_path}/snapshots/{manual_id}/restore",
        )
        assert restored.status_code == 200, restored.text
        restored_body = restored.json()
        assert restored_body["chapter"]["content_md"] == "第一版正文"
        assert restored_body["chapter"]["version"] == 4
        assert restored_body["chapter"]["word_count"] == 5

        after_restore = (
            await _request(client, "GET", f"{chapter_path}/snapshots")
        ).json()
        guard = after_restore[0]
        assert guard["trigger"] == "pre_rollback"
        async with session_maker() as session:
            guard_row = (
                await session.execute(
                    select(BookChapterSnapshot).where(
                        BookChapterSnapshot.id == guard["id"]
                    )
                )
            ).scalar_one()
            assert guard_row.content_md == "第一版正文\n第二段 more words"

        # Book-level caches stay consistent with the chapter table.
        async with session_maker() as session:
            expected_words = (
                await session.execute(
                    select(func.coalesce(func.sum(BookChapter.word_count), 0)).where(
                        BookChapter.book_id == book_id
                    )
                )
            ).scalar()
            expected_chapters = (
                await session.execute(
                    select(func.count(BookChapter.id)).where(
                        BookChapter.book_id == book_id
                    )
                )
            ).scalar()
        refreshed = (await _request(client, "GET", f"/api/v1/books/{book_id}")).json()
        assert refreshed["total_word_count"] == int(expected_words)
        assert refreshed["total_chapters"] == int(expected_chapters) == 5

        # 6. Cross-space isolation is enforced from the book's own space.
        async with session_maker() as session:
            foreign = Book(
                search_space_id=FOREIGN_SPACE_ID,
                title="别人的书",
                book_type="nonfiction",
                language="zh-CN",
                status="planning",
                target_word_count=10000,
                style_guide={},
                source_scope={},
                cover_config={},
                total_chapters=0,
                total_word_count=0,
            )
            session.add(foreign)
            await session.commit()
            foreign_id = foreign.id

        forbidden_book = await _request(client, "GET", f"/api/v1/books/{foreign_id}")
        assert forbidden_book.status_code == 403
        forbidden_list = await _request(
            client,
            "GET",
            "/api/v1/books",
            params={"search_space_id": FOREIGN_SPACE_ID},
        )
        assert forbidden_list.status_code == 403

        # 7. The WRITING_ENABLED kill switch leaves /status readable.
        monkeypatch.setattr(config, "WRITING_ENABLED", False)
        try:
            status = await _request(client, "GET", "/api/v1/books/status")
            assert status.status_code == 200
            assert status.json()["enabled"] is False
            assert status.json()["ai_enabled"] is False
            blocked = await _request(
                client,
                "GET",
                "/api/v1/books",
                params={"search_space_id": SPACE_ID},
            )
            assert blocked.status_code == 503
            blocked_chapter = await _request(client, "GET", chapter_path)
            assert blocked_chapter.status_code == 503
        finally:
            monkeypatch.setattr(config, "WRITING_ENABLED", True)

        # Everything still works after re-enabling.
        healthy = await _request(client, "GET", f"/api/v1/books/{book_id}")
        assert healthy.status_code == 200

        # 8. Deleting the book cascades chapters and snapshots at the DB level.
        deleted = await _request(client, "DELETE", f"/api/v1/books/{book_id}")
        assert deleted.status_code == 200
        async with session_maker() as session:
            remaining_chapters = (
                await session.execute(
                    select(func.count(BookChapter.id)).where(
                        BookChapter.book_id == book_id
                    )
                )
            ).scalar()
            remaining_snapshots = (
                await session.execute(
                    select(func.count(BookChapterSnapshot.id)).where(
                        BookChapterSnapshot.book_id == book_id
                    )
                )
            ).scalar()
        assert remaining_chapters == 0
        assert remaining_snapshots == 0
        gone = await _request(client, "GET", f"/api/v1/books/{book_id}")
        assert gone.status_code == 404
