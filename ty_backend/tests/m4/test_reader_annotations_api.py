"""Tests for v0.7.0 M1 Task 1.2: Reader annotations CRUD, permissions, sync, and resolve."""

from __future__ import annotations


def test_annotation_crud_filters_and_translation_variant_binding(probe) -> None:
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
        item = db.ReaderItem(
            search_space_id=space.id,
            source_type="upload",
            source_id="book-1",
            title="Mechanics Primer",
            kind="book",
            format="epub",
            parse_status="ready",
            total_chapters=1,
            total_blocks=2,
        )
        s.add(item)
        await s.flush()
        ch = db.ReaderChapter(
            reader_item_id=item.id,
            chapter_key="ch-1",
            order_index=0,
            level=1,
            title="Chapter 1 Variational Principles",
            block_count=2,
            char_count=100,
        )
        s.add(ch)
        await s.flush()
        b1 = db.ReaderBlock(
            reader_item_id=item.id,
            chapter_id=ch.id,
            order_index=0,
            block_type="paragraph",
            source_text="The principle of least action governs classical trajectories.",
            content_hash="hash-b1",
        )
        b2 = db.ReaderBlock(
            reader_item_id=item.id,
            chapter_id=ch.id,
            order_index=1,
            block_type="paragraph",
            source_text="Euler-Lagrange equations follow directly from stationarity.",
            content_hash="hash-b2",
        )
        s.add_all([b1, b2])
        await s.flush()
        s.add(
            db.BlockTranslation(
                block_id=b1.id,
                reader_item_id=item.id,
                chapter_id=ch.id,
                content_hash="hash-b1",
                target_lang="zh-CN",
                style="academic",
                translated_text="最小作用量原理支配经典轨迹。",
                provider="openai_compatible",
                model_name="test-model",
                is_user_edited=True,
            )
        )
        await s.commit()
        token = await get_jwt_strategy().write_token(owner)
        space_id, item_id, ch_id, b1_id, b2_id = space.id, item.id, ch.id, b1.id, b2.id

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers,
    ) as c:
        # Create source annotation
        r1 = await c.post(
            f"/api/v1/reader/items/{item_id}/annotations",
            json={
                "block_id": b1_id,
                "target_side": "source",
                "quote_text": "principle of least action",
                "start_offset": 4,
                "end_offset": 29,
                "color": "amber",
                "kind": "claim",
                "note_text": "Core physical postulate",
                "tags": ["Physics", "physics", " core "],
            },
        )
        assert r1.status_code == 201, r1.text
        ann1 = r1.json()
        assert ann1["chapter_id"] == ch_id
        assert ann1["content_hash"] == "hash-b1"
        assert ann1["tags"] == ["Physics", "core"]
        assert ann1["target_lang"] is None
        assert ann1["translation_style"] is None

        # Create translation annotation with variant binding
        r2 = await c.post(
            f"/api/v1/reader/items/{item_id}/annotations",
            json={
                "block_id": b1_id,
                "target_side": "translation",
                "target_lang": "zh-CN",
                "translation_style": "academic",
                "quote_text": "最小作用量原理",
                "start_offset": 0,
                "end_offset": 7,
                "color": "emerald",
                "kind": "evidence",
                "note_text": "术语确认",
                "tags": ["术语"],
            },
        )
        assert r2.status_code == 201, r2.text
        ann2 = r2.json()
        assert ann2["target_side"] == "translation"
        assert ann2["target_lang"] == "zh-CN"
        assert ann2["translation_style"] == "academic"

        # Single-item list + filters
        r_list = await c.get(
            f"/api/v1/reader/items/{item_id}/annotations",
            params={"kind": "evidence"},
        )
        assert r_list.status_code == 200, r_list.text
        assert r_list.json()["total"] == 1
        assert r_list.json()["items"][0]["id"] == ann2["id"]

        # Space-wide list + tag/q filters
        r_space = await c.get(
            "/api/v1/reader/annotations",
            params={"search_space_id": space_id, "tag": "core"},
        )
        assert r_space.status_code == 200, r_space.text
        space_data = r_space.json()
        assert space_data["total"] == 1
        assert space_data["items"][0]["item_title"] == "Mechanics Primer"
        assert space_data["items"][0]["chapter_title"] == "Chapter 1 Variational Principles"

        # PATCH update
        r_patch = await c.patch(
            f"/api/v1/reader/annotations/{ann1['id']}",
            json={"color": "violet", "kind": "lore", "note_text": "Updated note", "tags": ["updated"]},
        )
        assert r_patch.status_code == 200, r_patch.text
        assert r_patch.json()["color"] == "violet"
        assert r_patch.json()["kind"] == "lore"
        assert r_patch.json()["note_text"] == "Updated note"
        assert r_patch.json()["tags"] == ["updated"]

        # Citation resolve
        r_res = await c.get(
            "/api/v1/reader/citations/resolve",
            params={
                "search_space_id": space_id,
                "reader_item_id": item_id,
                "block_id": b1_id,
                "annotation_id": ann2["id"],
            },
        )
        assert r_res.status_code == 200, r_res.text
        res_data = r_res.json()
        assert res_data["item_title"] == "Mechanics Primer"
        assert res_data["chapter_title"] == "Chapter 1 Variational Principles"
        assert "least action" in res_data["source_text"]
        assert res_data["translation"]["translated_text"] == "最小作用量原理支配经典轨迹。"
        assert len(res_data["annotations"]) == 2
        assert len(res_data["neighbors"]) >= 1

        # Verify source_service accepts reader_annotation with default citation_key ra-{id}
        book = (
            await c.post(
                "/api/v1/books",
                json={"search_space_id": space_id, "title": "Draft Book"},
            )
        ).json()
        r_src = await c.post(
            f"/api/v1/books/{book['id']}/sources",
            json={
                "source_type": "reader_annotation",
                "source_ref_id": str(ann2["id"]),
                "title": "Mechanics Primer",
                "excerpt": ann2["quote_text"],
                "author_note": ann2["note_text"],
            },
        )
        assert r_src.status_code == 201, r_src.text
        assert r_src.json()["citation_key"] == f"ra-{ann2['id']}"

        # DELETE
        r_del = await c.delete(f"/api/v1/reader/annotations/{ann1['id']}")
        assert r_del.status_code == 204, r_del.text
        r_after = await c.get(f"/api/v1/reader/items/{item_id}/annotations")
        assert r_after.json()["total"] == 1

asyncio.run(main())
"""
    )


def test_annotation_permission_boundaries_and_reader_disabled(probe) -> None:
    probe(
        """
import httpx
from app import db
from app.app import app
from app.config import config
from app.services.local_identity import initialize_local_owner
from app.users import get_jwt_strategy
from fastapi_users.password import PasswordHelper
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space1 = (await s.execute(select(db.SearchSpace))).scalar_one()

        # Second user: normal editor in space1 (not owner, no SETTINGS_UPDATE)
        editor = db.User(
            email="editor@local.test",
            hashed_password=PasswordHelper().hash("pw"),
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
        outsider = db.User(
            email="outsider@local.test",
            hashed_password=PasswordHelper().hash("pw"),
            is_active=True,
            is_superuser=False,
            is_verified=True,
        )
        s.add_all([editor, outsider])
        await s.flush()

        editor_role = db.SearchSpaceRole(
            search_space_id=space1.id,
            name="PlainEditor",
            permissions=[
                db.Permission.DOCUMENTS_READ.value,
                db.Permission.DOCUMENTS_CREATE.value,
                db.Permission.DOCUMENTS_UPDATE.value,
                db.Permission.DOCUMENTS_DELETE.value,
            ],
            is_default=False,
            is_system_role=False,
        )
        s.add(editor_role)
        await s.flush()
        s.add(
            db.SearchSpaceMembership(
                user_id=editor.id,
                search_space_id=space1.id,
                role_id=editor_role.id,
                is_owner=False,
            )
        )

        item1 = db.ReaderItem(
            search_space_id=space1.id,
            source_type="upload",
            source_id="i1",
            title="Book 1",
            kind="book",
            format="epub",
            parse_status="ready",
            total_chapters=1,
            total_blocks=1,
        )
        item2 = db.ReaderItem(
            search_space_id=space1.id,
            source_type="upload",
            source_id="i2",
            title="Book 2",
            kind="book",
            format="epub",
            parse_status="ready",
            total_chapters=1,
            total_blocks=1,
        )
        s.add_all([item1, item2])
        await s.flush()
        ch1 = db.ReaderChapter(reader_item_id=item1.id, chapter_key="c1", order_index=0, level=1, title="C1")
        ch2 = db.ReaderChapter(reader_item_id=item2.id, chapter_key="c2", order_index=0, level=1, title="C2")
        s.add_all([ch1, ch2])
        await s.flush()
        b1 = db.ReaderBlock(reader_item_id=item1.id, chapter_id=ch1.id, order_index=0, source_text="Text 1", content_hash="h1")
        b2 = db.ReaderBlock(reader_item_id=item2.id, chapter_id=ch2.id, order_index=0, source_text="Text 2", content_hash="h2")
        s.add_all([b1, b2])
        await s.commit()

        owner_tok = await get_jwt_strategy().write_token(owner)
        editor_tok = await get_jwt_strategy().write_token(editor)
        outsider_tok = await get_jwt_strategy().write_token(outsider)
        space1_id, item1_id, b1_id, b2_id = space1.id, item1.id, b1.id, b2.id

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
    ) as c:
        # Owner creates annotation
        r = await c.post(
            f"/api/v1/reader/items/{item1_id}/annotations",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"block_id": b1_id, "quote_text": "Text 1", "note_text": "Owner note"},
        )
        assert r.status_code == 201, r.text
        ann_id = r.json()["id"]

        # Forged block_id from another book -> 400
        r_bad = await c.post(
            f"/api/v1/reader/items/{item1_id}/annotations",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"block_id": b2_id, "quote_text": "Text 2"},
        )
        assert r_bad.status_code == 400

        # Plain editor CAN read space annotations, CANNOT edit/delete owner's annotation
        r_ed_read = await c.get(
            f"/api/v1/reader/items/{item1_id}/annotations",
            headers={"Authorization": f"Bearer {editor_tok}"},
        )
        assert r_ed_read.status_code == 200
        r_ed_patch = await c.patch(
            f"/api/v1/reader/annotations/{ann_id}",
            headers={"Authorization": f"Bearer {editor_tok}"},
            json={"note_text": "Hijack"},
        )
        assert r_ed_patch.status_code == 403
        r_ed_del = await c.delete(
            f"/api/v1/reader/annotations/{ann_id}",
            headers={"Authorization": f"Bearer {editor_tok}"},
        )
        assert r_ed_del.status_code == 403

        # Outsider blocked from space annotations and citations/resolve
        r_out = await c.get(
            "/api/v1/reader/annotations",
            headers={"Authorization": f"Bearer {outsider_tok}"},
            params={"search_space_id": space1_id},
        )
        assert r_out.status_code == 403
        r_out_res = await c.get(
            "/api/v1/reader/citations/resolve",
            headers={"Authorization": f"Bearer {outsider_tok}"},
            params={"search_space_id": space1_id, "reader_item_id": item1_id, "block_id": b1_id},
        )
        assert r_out_res.status_code == 403

        # READER_ENABLED=False returns 503
        prev = config.READER_ENABLED
        config.READER_ENABLED = False
        try:
            r_503 = await c.get(
                "/api/v1/reader/annotations",
                headers={"Authorization": f"Bearer {owner_tok}"},
                params={"search_space_id": space1_id},
            )
            assert r_503.status_code == 503
        finally:
            config.READER_ENABLED = prev

asyncio.run(main())
"""
    )


def test_revision_sync_preserves_duplicate_hash_and_orphans_removed_blocks(
    probe,
) -> None:
    probe(
        """
from app import db
from app.services.local_identity import initialize_local_owner
from app.services.reader.models import ParsedBlock, ParsedBook, ParsedChapter
from app.services.reader.sync_service import sync_reader_item_revision
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space = (await s.execute(select(db.SearchSpace))).scalar_one()
        item = db.ReaderItem(
            search_space_id=space.id,
            source_type="zenkb",
            source_id="doc-sync-1",
            source_revision_id="rev-1",
            title="Sync Book",
            kind="book",
            format="markdown",
            parse_status="ready",
            total_chapters=1,
            total_blocks=4,
        )
        s.add(item)
        await s.flush()
        ch = db.ReaderChapter(reader_item_id=item.id, chapter_key="ch-1", order_index=0, level=1, title="Ch 1")
        s.add(ch)
        await s.flush()
        import hashlib
        h_dup = hashlib.sha256("Repeated line".encode("utf-8")).hexdigest()
        h_rem = hashlib.sha256("Removed line".encode("utf-8")).hexdigest()
        h_trans = hashlib.sha256("Translated line".encode("utf-8")).hexdigest()
        dup1 = db.ReaderBlock(reader_item_id=item.id, chapter_id=ch.id, order_index=0, source_text="Repeated line", content_hash=h_dup)
        dup2 = db.ReaderBlock(reader_item_id=item.id, chapter_id=ch.id, order_index=1, source_text="Repeated line", content_hash=h_dup)
        removed = db.ReaderBlock(reader_item_id=item.id, chapter_id=ch.id, order_index=2, source_text="Removed line", content_hash=h_rem)
        trans_blk = db.ReaderBlock(reader_item_id=item.id, chapter_id=ch.id, order_index=3, source_text="Translated line", content_hash=h_trans)
        s.add_all([dup1, dup2, removed, trans_blk])
        await s.flush()

        a_dup1 = db.ReaderAnnotation(
            search_space_id=space.id, reader_item_id=item.id, chapter_id=ch.id, block_id=dup1.id,
            created_by_id=owner.id, target_side="source", quote_text="Repeated", content_hash=h_dup,
            start_offset=0, end_offset=8, note_text="first occurrence",
        )
        a_dup2 = db.ReaderAnnotation(
            search_space_id=space.id, reader_item_id=item.id, chapter_id=ch.id, block_id=dup2.id,
            created_by_id=owner.id, target_side="source", quote_text="Repeated", content_hash=h_dup,
            start_offset=0, end_offset=8, note_text="second occurrence",
        )
        a_removed = db.ReaderAnnotation(
            search_space_id=space.id, reader_item_id=item.id, chapter_id=ch.id, block_id=removed.id,
            created_by_id=owner.id, target_side="source", quote_text="Removed", content_hash=h_rem,
            note_text="must not vanish",
        )
        a_trans = db.ReaderAnnotation(
            search_space_id=space.id, reader_item_id=item.id, chapter_id=ch.id, block_id=trans_blk.id,
            created_by_id=owner.id, target_side="translation", target_lang="zh-CN", translation_style="academic",
            quote_text="翻译文本", content_hash=h_trans, start_offset=0, end_offset=4, note_text="missing trans variant",
        )
        s.add_all([a_dup1, a_dup2, a_removed, a_trans])
        await s.commit()

        # Sync to rev-2: two repeated blocks survive, removed block disappears, trans_blk has NO inherited translation
        parsed = ParsedBook(
            title="Sync Book",
            kind="book",
            format="markdown",
            chapters=[
                ParsedChapter(
                    chapter_key="ch-1",
                    title="Ch 1",
                    level=1,
                    blocks=[
                        ParsedBlock(block_type="paragraph", source_text="Repeated line"),
                        ParsedBlock(block_type="paragraph", source_text="Repeated line"),
                        ParsedBlock(block_type="paragraph", source_text="Translated line"),
                    ],
                )
            ],
        )
        summary = await sync_reader_item_revision(s, item, parsed, "rev-2")
        assert summary["preserved_annotations"] == 3, summary
        assert summary["orphaned_annotations"] == 1, summary

        anns = list((await s.execute(select(db.ReaderAnnotation).order_by(db.ReaderAnnotation.id))).scalars().all())
        by_note = {a.note_text: a for a in anns}
        assert by_note["first occurrence"].block_id is not None
        assert by_note["second occurrence"].block_id is not None
        assert by_note["first occurrence"].block_id != by_note["second occurrence"].block_id
        assert by_note["must not vanish"].is_orphaned is True
        assert by_note["must not vanish"].block_id is None
        assert by_note["must not vanish"].chapter_id is None
        assert by_note["missing trans variant"].is_orphaned is False
        assert by_note["missing trans variant"].start_offset is None
        assert by_note["missing trans variant"].end_offset is None
        assert by_note["missing trans variant"].quote_text == "翻译文本"

asyncio.run(main())
"""
    )
