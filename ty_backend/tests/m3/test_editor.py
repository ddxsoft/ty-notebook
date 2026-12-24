"""T4: local editor writes and deletes are searchable immediately after commit."""

from __future__ import annotations


def _script(tail: str) -> str:
    return (
        r"""
import asyncio
from unittest.mock import patch

import httpx
from sqlalchemy import select, text
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from celery.app.task import Task

from seed_data import seed
from app import db
from app.app import app
from app.config import config
from app.services.knowledge_base_service import KnowledgeBaseService
from app.users import get_jwt_strategy

def fail(*args, **kwargs):
    raise AssertionError("offline task, redis or model entry was called")

class Trap:
    def __getattr__(self, name):
        raise AssertionError(f"model entry {name} was accessed")

config._embedding_model_instance = Trap()
config._chunker_instance = Trap()
config._reranker_instance = Trap()
config._chunkers = Trap()
import app.config.models as model_factories
model_factories.build_embedding_model = fail
model_factories.build_chunkers = fail
model_factories.build_reranker = fail
import app.services.llm_service as llm_service
llm_service.get_document_summary_llm = fail
Task.delay = fail
Task.apply_async = fail
Redis.execute_command = fail
AsyncRedis.execute_command = fail

async def visible(space_id, query):
    async with db.async_session_maker() as independent:
        hits = await KnowledgeBaseService(independent).search_documents(query, space_id, top_k=20)
        return [hit["document_id"] for hit in hits]

async def main():
    async with app.router.lifespan_context(app):
        identity, other_id = await seed()
        async with db.async_session_maker() as session:
            owner = await session.get(db.User, identity.user_id)
            other = await session.get(db.User, other_id)
            b = db.SearchSpace(name="B", user_id=owner.id)
            c = db.SearchSpace(name="C", user_id=owner.id)
            session.add_all([b, c])
            await session.flush()
            session.add_all([
                db.SearchSpaceMembership(user_id=owner.id, search_space_id=b.id, is_owner=True),
                db.SearchSpaceMembership(user_id=owner.id, search_space_id=c.id, is_owner=True),
            ])
            await session.commit()
            space_b, space_c = b.id, c.id
            owner_id = owner.id
        async with db.async_session_maker() as session:
            owner = await session.get(db.User, owner_id)
            auth = {"Authorization": "Bearer " + await get_jwt_strategy().write_token(owner)}
            other_auth = {"Authorization": "Bearer " + await get_jwt_strategy().write_token(other)}
        space_a = identity.search_space_id
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/v1/",
        ) as client:
"""
        + tail
        + "\nasyncio.run(main())\n"
    )


def test_offline_edit_visible_after_commit(probe) -> None:
    probe(
        _script(
            r"""
            def blocks(*texts):
                return [
                    {"type": "paragraph", "content": [{"type": "text", "text": text, "styles": {}}], "children": []}
                    for text in texts
                ]

            first = await client.post(
                f"search-spaces/{space_a}/notes", headers=auth,
                json={"title": "离线笔记", "blocknote_document": blocks("古琴谱与中医")},
            )
            assert first.status_code == 200, first.text
            note_id = first.json()["id"]
            assert "古琴谱与中医" in first.json()["content"]
            assert note_id in await visible(space_a, "古琴谱")
            same = await client.post(
                f"search-spaces/{space_a}/notes", headers=auth,
                json={"title": "离线笔记", "blocknote_document": blocks("同名第二份笛谱")},
            )
            assert same.status_code == 200, same.text
            assert same.json()["id"] != note_id and same.json()["content_hash"] != first.json()["content_hash"]
            assert same.json()["id"] in await visible(space_a, "同名第二份")

            saved = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": blocks("古琴谱初稿")},
            )
            assert saved.status_code == 200, saved.text
            assert saved.json()["status"] == "saved"
            message = saved.json()["message"].lower()
            assert "background" not in message and "reindex" not in message and "immediately" in message
            assert saved.json()["updated_at"]
            assert note_id in await visible(space_a, "古琴谱初稿")

            renamed = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": blocks("更新后的标题", "新正文含古琴谱")},
            )
            assert renamed.status_code == 200, renamed.text
            async with db.async_session_maker() as session:
                assert (await session.get(db.Document, note_id)).title == "更新后的标题"
            assert note_id in await visible(space_a, "新正文含")

            stable = blocks("稳定标题", "稳定正文用于保留真实块")
            first_stable = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": stable},
            )
            assert first_stable.status_code == 200, first_stable.text
            async with db.async_session_maker() as session:
                before = list((await session.scalars(select(db.Chunk.id).where(db.Chunk.document_id == note_id).order_by(db.Chunk.id))).all())
            assert before
            second_stable = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": stable},
            )
            assert second_stable.status_code == 200, second_stable.text
            async with db.async_session_maker() as session:
                after = list((await session.scalars(select(db.Chunk.id).where(db.Chunk.document_id == note_id).order_by(db.Chunk.id))).all())
            assert after == before
            denied = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=other_auth,
                json={"blocknote_document": blocks("越权内容不可落库")},
            )
            assert denied.status_code == 403, denied.text
            assert note_id in await visible(space_a, "稳定正文")
            assert await visible(space_a, "越权内容") == []
"""
        )
    )


def test_clear_delete_and_rollback(probe) -> None:
    probe(
        _script(
            r"""
            def blocks(*texts):
                return [
                    {"type": "paragraph", "content": [{"type": "text", "text": text, "styles": {}}], "children": []}
                    for text in texts
                ]

            created = await client.post(
                f"search-spaces/{space_a}/notes", headers=auth,
                json={"title": "待清理笔记", "blocknote_document": blocks("古琴谱旧词会复活吗")},
            )
            assert created.status_code == 200, created.text
            note_id = created.json()["id"]
            assert note_id in await visible(space_a, "旧词会复活")
            cleared = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": []},
            )
            assert cleared.status_code == 200, cleared.text
            assert await visible(space_a, "旧词会复活") == []
            empty_paragraph = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": [{"type": "paragraph", "content": [], "children": []}]},
            )
            assert empty_paragraph.status_code == 200, empty_paragraph.text
            assert await visible(space_a, "旧词会复活") == []
            async with db.async_session_maker() as session:
                assert (await session.execute(text("SELECT count(*) FROM chunks WHERE document_id=:id"), {"id": note_id})).scalar_one() == 0
                assert (await session.execute(text("SELECT count(*) FROM documents_fts_content_map WHERE document_id=:id"), {"id": note_id})).scalar_one() == 1

            restored = await client.post(
                f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                json={"blocknote_document": blocks("回滚前旧版")},
            )
            assert restored.status_code == 200, restored.text
            with patch.object(db.AsyncSession, "commit", side_effect=RuntimeError("injected-commit-failure")):
                try:
                    await client.post(
                        f"search-spaces/{space_a}/documents/{note_id}/save", headers=auth,
                        json={"blocknote_document": blocks("提交失败的新版不可见")},
                    )
                except RuntimeError as exc:
                    assert "injected-commit-failure" in str(exc)
                else:
                    raise AssertionError("commit failure was not surfaced")
            assert note_id in await visible(space_a, "回滚前旧版")
            assert await visible(space_a, "提交失败的新版") == []

            other_space = await client.post(
                f"search-spaces/{space_b}/notes", headers=auth,
                json={"title": "B 空间保留", "blocknote_document": blocks("另一空间同词古琴谱")},
            )
            assert other_space.status_code == 200, other_space.text
            b_note = other_space.json()["id"]
            assert b_note in await visible(space_b, "另一空间同词")
            deleted_note = await client.delete(f"search-spaces/{space_a}/notes/{note_id}", headers=auth)
            assert deleted_note.status_code == 200, deleted_note.text
            assert await visible(space_a, "回滚前旧版") == []
            assert b_note in await visible(space_b, "另一空间同词")

            generic = await client.post(
                f"search-spaces/{space_a}/notes", headers=auth,
                json={"title": "通用更新目标", "blocknote_document": blocks("更新前正文")},
            )
            generic_id = generic.json()["id"]
            changed = await client.put(
                f"documents/{generic_id}", headers=auth,
                json={"document_type": "NOTE", "content": "通用更新词与完整正文", "search_space_id": space_a},
            )
            assert changed.status_code == 200, changed.text
            assert generic_id in await visible(space_a, "通用更新词")
            editor = await client.get(
                f"search-spaces/{space_a}/documents/{generic_id}/editor-content", headers=auth
            )
            assert editor.status_code == 200, editor.text
            assert "通用更新词" in editor.text
            from app.infrastructure.database.local_search import search_status
            actual = await visible(space_a, "通用更新词")
            async with db.async_session_maker() as dbg:
                dbg_status = await search_status(dbg)
            assert generic_id in actual, (actual, generic_id, dbg_status)
            removed = await client.delete(f"documents/{generic_id}", headers=auth)
            assert removed.status_code == 200, removed.text
            assert await visible(space_a, "通用更新词") == []

            cascaded = await client.post(
                f"search-spaces/{space_c}/notes", headers=auth,
                json={"title": "随空间级联", "blocknote_document": blocks("级联清理哨兵词")},
            )
            assert cascaded.status_code == 200, cascaded.text
            cascade_id = cascaded.json()["id"]
            assert cascade_id in await visible(space_c, "级联清理哨兵")
            removed_space = await client.delete(f"searchspaces/{space_c}", headers=auth)
            assert removed_space.status_code == 200, removed_space.text
            assert await visible(space_c, "级联清理哨兵") == []
            async with db.async_session_maker() as session:
                assert (await session.execute(text("SELECT count(*) FROM documents_fts_content_map WHERE document_id=:id"), {"id": cascade_id})).scalar_one() == 0
                assert (await session.execute(text("SELECT count(*) FROM documents_fts WHERE rowid=:id"), {"id": cascade_id})).scalar_one() == 0
            assert b_note in await visible(space_b, "另一空间同词")
"""
        )
    )
