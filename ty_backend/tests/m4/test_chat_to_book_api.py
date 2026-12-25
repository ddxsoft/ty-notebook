"""Tests for v0.7.0 M2 Task 2.2: Chat-to-Book API, collision-free citation rewrite, and append-only proposals."""

from __future__ import annotations


def test_two_chat_turns_with_same_zk1_rd1_rewrite_without_collision(probe) -> None:
    probe(
        """
import httpx
from app import db
from app.app import app
from app.services.local_identity import initialize_local_owner
from app.users import get_jwt_strategy
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space = (await s.execute(select(db.SearchSpace))).scalar_one()
        await s.commit()
        token = await get_jwt_strategy().write_token(owner)
        space_id = space.id

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers,
    ) as c:
        book = (
            await c.post(
                "/api/v1/books",
                json={"search_space_id": space_id, "title": "Collision Test Book"},
            )
        ).json()
        book_id = book["id"]

        # Turn 1 with zk-1 (chunk A) and rd-1 (block 10)
        r1 = await c.post(
            f"/api/v1/books/{book_id}/from-chat/draft-chapter",
            json={
                "title": "Chapter From Turn 1",
                "content_md": "Finding A [citation:zk-1] and reading [citation:rd-1].",
                "citations": {
                    "zk-1": {
                        "source": "zenkb",
                        "chunk_id": "chunk-aaa",
                        "document_id": "doc-1",
                        "title": "ZenKB Paper A",
                        "locator": {"page_start": 3},
                    },
                    "rd-1": {
                        "source": "reader_block",
                        "chunk_id": "rb:10",
                        "document_id": "7",
                        "title": "Book One",
                        "locator": {"reader_item_id": 7, "chapter_id": 2, "block_id": 10, "chapter_title": "Ch 1"},
                    },
                },
            },
        )
        assert r1.status_code == 201, r1.text
        ch1 = r1.json()["chapter"]
        assert "[citation:zk-1]" not in ch1["content_md"]
        assert "[citation:rd-1]" not in ch1["content_md"]
        assert "[citation:rd-10]" in ch1["content_md"]
        ch1_zk_keys = [k for k in ch1["citations_json"] if k.startswith("zk-")]
        assert len(ch1_zk_keys) == 1 and ch1_zk_keys[0] != "zk-1"

        # Turn 2 with zk-1 (chunk B) and rd-1 (block 20)
        r2 = await c.post(
            f"/api/v1/books/{book_id}/from-chat/draft-chapter",
            json={
                "title": "Chapter From Turn 2",
                "content_md": "Finding B [citation:zk-1] and reading [citation:rd-1].",
                "citations": {
                    "zk-1": {
                        "source": "zenkb",
                        "chunk_id": "chunk-bbb",
                        "document_id": "doc-2",
                        "title": "ZenKB Paper B",
                        "locator": {"page_start": 9},
                    },
                    "rd-1": {
                        "source": "reader_block",
                        "chunk_id": "rb:20",
                        "document_id": "8",
                        "title": "Book Two",
                        "locator": {"reader_item_id": 8, "chapter_id": 3, "block_id": 20, "chapter_title": "Ch 2"},
                    },
                },
            },
        )
        assert r2.status_code == 201, r2.text
        ch2 = r2.json()["chapter"]
        assert "[citation:rd-20]" in ch2["content_md"]
        ch2_zk_keys = [k for k in ch2["citations_json"] if k.startswith("zk-")]
        assert len(ch2_zk_keys) == 1
        assert ch2_zk_keys[0] != ch1_zk_keys[0]

        sources = (await c.get(f"/api/v1/books/{book_id}/sources")).json()
        keys = {s["citation_key"] for s in sources}
        assert "rd-10" in keys and "rd-20" in keys
        assert ch1_zk_keys[0] in keys and ch2_zk_keys[0] in keys

asyncio.run(main())
"""
    )


def test_from_research_apply_append_defers_sources_and_remaps_colliding_keys(
    probe,
) -> None:
    probe(
        """
import httpx
from app import db
from app.app import app
from app.services.local_identity import initialize_local_owner
from app.users import get_jwt_strategy
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space = (await s.execute(select(db.SearchSpace))).scalar_one()
        await s.commit()
        token = await get_jwt_strategy().write_token(owner)
        space_id = space.id

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers,
    ) as c:
        book = (
            await c.post(
                "/api/v1/books",
                json={"search_space_id": space_id, "title": "Existing Book"},
            )
        ).json()
        book_id = book["id"]
        orig_ch = (
            await c.post(
                f"/api/v1/books/{book_id}/chapters",
                json={"title": "Original Ch 1"},
            )
        ).json()
        await c.put(
            f"/api/v1/books/{book_id}/chapters/{orig_ch['id']}",
            json={"content_md": "Do not touch me", "expected_version": orig_ch["version"]},
        )
        colliding_key = orig_ch["chapter_key"]

        initial_outline = (await c.get(f"/api/v1/books/{book_id}/chapters")).json()
        initial_root_count = len(initial_outline)

        # Submit append-to-existing-book proposal with colliding chapter_key and nested child
        r_apply = await c.post(
            "/api/v1/books/from-research/apply",
            json={
                "search_space_id": space_id,
                "mode": "append",
                "target_book_id": book_id,
                "title": "Research Expansion",
                "research_text": "Deep research conclusion [citation:rd-1].",
                "citations": {
                    "rd-1": {
                        "source": "reader_annotation",
                        "chunk_id": "ra:55",
                        "document_id": "9",
                        "title": "Annotated Source",
                        "locator": {"reader_item_id": 9, "annotation_id": 55, "chapter_title": "Sec 2"},
                    }
                },
                "chapters": [
                    {
                        "chapter_key": colliding_key,
                        "node_kind": "part",
                        "level": 1,
                        "title": "Part II Research",
                        "outline_brief": "New part",
                    },
                    {
                        "chapter_key": "ch-nested-1",
                        "parent_key": colliding_key,
                        "node_kind": "chapter",
                        "level": 2,
                        "title": "Nested Research Chapter",
                        "outline_brief": "Nested detail",
                        "citation_keys": ["ra-55"],
                    },
                ],
            },
        )
        assert r_apply.status_code == 201, r_apply.text
        apply_data = r_apply.json()
        assert apply_data["proposal_id"] is not None

        # Before approval: zero mutation on target book's chapters and sources
        outline_before = (await c.get(f"/api/v1/books/{book_id}/chapters")).json()
        assert len(outline_before) == initial_root_count, (len(outline_before), initial_root_count)
        sources_before = (await c.get(f"/api/v1/books/{book_id}/sources")).json()
        assert len(sources_before) == 0

        # Approve proposal
        r_ok = await c.post(
            f"/api/v1/books/{book_id}/proposals/{apply_data['proposal_id']}/apply",
            json={},
        )
        assert r_ok.status_code == 200, r_ok.text

        # Verify original chapter untouched, new part remapped, nested child attached to remapped part, sources created
        orig_after = (await c.get(f"/api/v1/books/{book_id}/chapters/{orig_ch['id']}")).json()
        assert orig_after["title"] == "Original Ch 1"
        assert orig_after["content_md"] == "Do not touch me"

        outline_after = (await c.get(f"/api/v1/books/{book_id}/chapters")).json()
        assert len(outline_after) == initial_root_count + 1, (len(outline_after), initial_root_count)
        new_part = next(node for node in outline_after if node["title"] == "Part II Research")
        assert new_part["title"] == "Part II Research"
        assert new_part["chapter_key"] != colliding_key
        assert len(new_part["children"]) == 1
        nested_child = new_part["children"][0]
        assert nested_child["title"] == "Nested Research Chapter"
        assert nested_child["parent_id"] == new_part["id"]

        sources_after = (await c.get(f"/api/v1/books/{book_id}/sources")).json()
        assert len(sources_after) >= 2  # chat_synthesis + ra-55
        assert any(s["citation_key"] == "ra-55" and s["chapter_id"] == nested_child["id"] for s in sources_after)

asyncio.run(main())
"""
    )


def test_from_research_create_new_book_and_writing_ai_disabled_gate(probe) -> None:
    probe(
        """
import httpx
from app import db
from app.app import app
from app.config import config
from app.services.local_identity import initialize_local_owner
from app.users import get_jwt_strategy
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space = (await s.execute(select(db.SearchSpace))).scalar_one()
        await s.commit()
        token = await get_jwt_strategy().write_token(owner)
        space_id = space.id

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers,
    ) as c:
        # Create new book via from-research/apply
        r_new = await c.post(
            "/api/v1/books/from-research/apply",
            json={
                "search_space_id": space_id,
                "mode": "create_new",
                "title": "Synthesized Monograph",
                "book_type": "academic",
                "description": "From chat research",
                "research_text": "Overview synthesis.",
                "citations": {},
                "chapters": [
                    {"chapter_key": "p-1", "node_kind": "part", "level": 1, "title": "Part I"},
                    {"chapter_key": "c-1", "parent_key": "p-1", "node_kind": "chapter", "level": 2, "title": "Ch 1"},
                ],
            },
        )
        assert r_new.status_code == 201, r_new.text
        new_book_id = r_new.json()["book_id"]
        assert new_book_id is not None

        # WRITING_AI_ENABLED=False blocks preview (503) but allows zero-LLM from-chat/sources
        prev = config.WRITING_AI_ENABLED
        config.WRITING_AI_ENABLED = False
        try:
            r_prev = await c.post(
                "/api/v1/books/from-research/preview",
                json={
                    "search_space_id": space_id,
                    "research_text": "Some synthesis",
                },
            )
            assert r_prev.status_code == 503

            r_src = await c.post(
                f"/api/v1/books/{new_book_id}/from-chat/sources",
                json={
                    "title": "Research Summary",
                    "content_md": "Summary body",
                    "include_citations": True,
                    "citations": {},
                },
            )
            assert r_src.status_code == 201, r_src.text
        finally:
            config.WRITING_AI_ENABLED = prev

asyncio.run(main())
"""
    )
