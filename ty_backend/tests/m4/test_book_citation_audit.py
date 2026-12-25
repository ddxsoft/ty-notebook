"""Tests for v0.7.0 M3 Task 3.3: Real-time citation audit and source update endpoint."""

from __future__ import annotations


def test_citation_audit_detects_unresolved_unused_and_locator_rules(probe) -> None:
    probe(
        """
import httpx
from app import db
from app.app import app
from app.services.local_identity import initialize_local_owner
from app.services.writing.exporter.citation_resolver import locator_text
from app.users import get_jwt_strategy
from sqlalchemy import select

async def main():
    # Verify locator_text supports structured chapter_title when page/line absent
    assert locator_text({"chapter_title": "第 3 章 梯度下降"}) == "第 3 章 梯度下降"
    assert locator_text({"page_start": 12}) == "第 12 页"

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
                json={"search_space_id": space_id, "title": "Audit Book"},
            )
        ).json()
        book_id = book["id"]
        ch = (
            await c.post(
                f"/api/v1/books/{book_id}/chapters",
                json={"title": "Ch 1 Evidence"},
            )
        ).json()

        # 1) EPUB reader_block with chapter_title only (valid structured locator)
        s_epub = (
            await c.post(
                f"/api/v1/books/{book_id}/sources",
                json={
                    "chapter_id": ch["id"],
                    "source_type": "reader_block",
                    "source_ref_id": "101",
                    "citation_key": "rd-101",
                    "title": "EPUB Book",
                    "excerpt": "Some quote",
                    "locator": {"chapter_title": "Chapter 2"},
                },
            )
        ).json()
        # 2) chat_synthesis without locator (exempt from missing_locator)
        s_chat = (
            await c.post(
                f"/api/v1/books/{book_id}/sources",
                json={
                    "chapter_id": ch["id"],
                    "source_type": "chat_synthesis",
                    "citation_key": "chat-1",
                    "title": "Chat Synthesis",
                    "excerpt": "Summary",
                },
            )
        ).json()
        # 3) manual_snippet without locator (MUST be flagged as missing_locator)
        s_manual = (
            await c.post(
                f"/api/v1/books/{book_id}/sources",
                json={
                    "chapter_id": ch["id"],
                    "source_type": "manual_snippet",
                    "citation_key": "man-1",
                    "title": "Manual Clip",
                    "excerpt": "Hand typed",
                },
            )
        ).json()
        # 4) unused source
        s_unused = (
            await c.post(
                f"/api/v1/books/{book_id}/sources",
                json={
                    "chapter_id": ch["id"],
                    "source_type": "reader_annotation",
                    "source_ref_id": "88",
                    "citation_key": "ra-88",
                    "title": "Unused Annotation",
                    "excerpt": "Not cited yet",
                    "locator": {"block_id": 50},
                },
            )
        ).json()

        # Write chapter citing rd-101, chat-1, man-1, and broken missing-99
        await c.put(
            f"/api/v1/books/{book_id}/chapters/{ch['id']}",
            json={
                "content_md": "Line 1 [citation:rd-101] and [citation:chat-1].\\nLine 2 [citation:man-1] and [citation:missing-99].",
                "expected_version": ch["version"],
            },
        )

        audit1 = (await c.get(f"/api/v1/books/{book_id}/citations/audit")).json()
        assert audit1["summary"]["unresolved_count"] == 1, audit1
        assert audit1["unresolved_handles"][0]["key"] == "missing-99"
        assert audit1["unresolved_handles"][0]["line_number"] == 2
        assert audit1["summary"]["unused_sources_count"] == 1
        assert audit1["unused_sources"][0]["citation_key"] == "ra-88"
        # Only man-1 flagged as missing locator (EPUB chapter_title & chat_synthesis exempt)
        assert audit1["summary"]["missing_locator_count"] == 1, audit1["missing_locator_citations"]
        assert audit1["missing_locator_citations"][0]["key"] == "man-1"

        # Fix man-1 locator via PUT /books/{id}/sources/{source_id}
        r_put = await c.put(
            f"/api/v1/books/{book_id}/sources/{s_manual['id']}",
            json={"locator": {"page_start": 42}},
        )
        assert r_put.status_code == 200, r_put.text
        assert r_put.json()["locator"]["page_start"] == 42

        audit2 = (await c.get(f"/api/v1/books/{book_id}/citations/audit")).json()
        assert audit2["summary"]["missing_locator_count"] == 0

asyncio.run(main())
"""
    )
