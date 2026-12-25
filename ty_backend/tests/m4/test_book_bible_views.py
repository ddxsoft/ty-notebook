"""Tests for v0.7.0 M3 Task 3.1: Dual-mode truth library graph and timeline APIs."""

from __future__ import annotations


def test_entity_relations_validation_and_graph_unresolved_target(probe) -> None:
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
        b1 = (await c.post("/api/v1/books", json={"search_space_id": space_id, "title": "Physics Book", "book_type": "academic"})).json()
        b2 = (await c.post("/api/v1/books", json={"search_space_id": space_id, "title": "Other Book", "book_type": "academic"})).json()

        e1 = (await c.post(f"/api/v1/books/{b1['id']}/entities", json={"entity_type": "concept", "name": "Action Principle"})).json()
        e2 = (await c.post(f"/api/v1/books/{b1['id']}/entities", json={"entity_type": "concept", "name": "Euler-Lagrange"})).json()
        e_other = (await c.post(f"/api/v1/books/{b2['id']}/entities", json={"entity_type": "concept", "name": "Foreign Concept"})).json()

        # Self-loop rejected (400)
        r_self = await c.put(
            f"/api/v1/books/{b1['id']}/entities/{e1['id']}",
            json={
                "attributes": {
                    "relations": [{"target_entity_id": e1["id"], "target_name": "Action Principle", "relation_type": "推导"}]
                }
            },
        )
        assert r_self.status_code == 400, r_self.text

        # Cross-book target rejected (400)
        r_cross = await c.put(
            f"/api/v1/books/{b1['id']}/entities/{e1['id']}",
            json={
                "attributes": {
                    "relations": [{"target_entity_id": e_other["id"], "target_name": "Foreign Concept", "relation_type": "推导"}]
                }
            },
        )
        assert r_cross.status_code == 400, r_cross.text

        # Valid relation between two nonfiction concepts
        r_ok = await c.put(
            f"/api/v1/books/{b1['id']}/entities/{e1['id']}",
            json={
                "attributes": {
                    "relations": [
                        {
                            "target_entity_id": e2["id"],
                            "target_name": "old-name",
                            "relation_type": "推导",
                            "direction": "directed",
                            "strength": "primary",
                            "note": "Via calculus of variations",
                        }
                    ],
                    "timeline_order": 10,
                    "timeline_label": "1744 莫佩尔蒂",
                    "timeline_lane": "理论基础",
                }
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        # target_name synced to live entity name
        assert r_ok.json()["attributes"]["relations"][0]["target_name"] == "Euler-Lagrange"

        # Graph returns node degrees and resolved edge
        g1 = (await c.get(f"/api/v1/books/{b1['id']}/bible/graph")).json()
        assert len(g1["nodes"]) == 2
        assert len(g1["edges"]) == 1
        assert g1["edges"][0]["is_unresolved_target"] is False
        assert g1["edges"][0]["relation_type"] == "推导"

        # Deleting e2 degrades edge gracefully without 500
        await c.delete(f"/api/v1/books/{b1['id']}/entities/{e2['id']}")
        g2 = (await c.get(f"/api/v1/books/{b1['id']}/bible/graph")).json()
        assert len(g2["nodes"]) == 1
        assert len(g2["edges"]) == 1
        assert g2["edges"][0]["is_unresolved_target"] is True
        assert g2["edges"][0]["target_name"] == "Euler-Lagrange"

asyncio.run(main())
"""
    )


def test_bible_graph_legacy_relations_and_dual_axis_timeline(probe) -> None:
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
        book = (await c.post("/api/v1/books", json={"search_space_id": space_id, "title": "Mist Novel", "book_type": "fiction"})).json()
        book_id = book["id"]
        ch1 = (await c.post(f"/api/v1/books/{book_id}/chapters", json={"title": "Chapter 1 Dawn"})).json()

        # Legacy character relation format {target, relation} + unscheduled entity
        c1 = (
            await c.post(
                f"/api/v1/books/{book_id}/entities",
                json={
                    "entity_type": "character",
                    "name": "沈青",
                    "chapter_ids": [ch1["id"]],
                    "attributes": {
                        "relations": [{"target": "林渊", "relation": "师徒"}],
                    },
                },
            )
        ).json()
        # Scheduled timeline entity using legacy story_time fallback
        await c.post(
            f"/api/v1/books/{book_id}/entities",
            json={
                "entity_type": "timeline",
                "name": "铁门初启",
                "chapter_ids": [ch1["id"]],
                "attributes": {
                    "timeline_order": 5,
                    "story_time": "第一年秋",
                    "timeline_lane": "主线剧情",
                },
            },
        )

        # Graph normalizes legacy {target, relation}
        g = (await c.get(f"/api/v1/books/{book_id}/bible/graph")).json()
        assert any(e["target_name"] == "林渊" and e["relation_type"] == "师徒" for e in g["edges"]), g["edges"]

        # Chronological timeline returns scheduled lanes + unscheduled list
        tl_chrono = (await c.get(f"/api/v1/books/{book_id}/bible/timeline", params={"axis": "chronological"})).json()
        assert tl_chrono["axis"] == "chronological"
        assert tl_chrono["unscheduled_count"] == 1
        assert tl_chrono["lanes"][0]["lane"] == "主线剧情"
        assert tl_chrono["lanes"][0]["items"][0]["timeline_label"] == "第一年秋"

        # Chapter axis groups entities by chapter
        tl_ch = (await c.get(f"/api/v1/books/{book_id}/bible/timeline", params={"axis": "chapter"})).json()
        assert tl_ch["axis"] == "chapter"
        ch_lane = next(l for l in tl_ch["lanes"] if l["chapter_id"] == ch1["id"])
        assert len(ch_lane["items"]) == 2

asyncio.run(main())
"""
    )
