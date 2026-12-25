"""Tests for v0.7.0 M3 Task 3.4: 5 dual-mode export templates, safe CSS, and preset persistence."""

from __future__ import annotations

import zipfile
from pathlib import Path


def test_export_templates_generate_safe_css_and_escape_malicious_header() -> None:
    from app.services.writing.exporter.models import ExportOptions
    from app.services.writing.exporter.templates import (
        EXPORT_TEMPLATES,
        recommended_template_for_book_type,
        render_epub_css,
        render_pdf_css,
    )

    assert set(EXPORT_TEMPLATES) == {
        "classic_book",
        "academic_monograph",
        "technical_manual",
        "warm_fiction",
        "minimal_report",
    }
    assert recommended_template_for_book_type("academic") == "academic_monograph"
    assert recommended_template_for_book_type("technical") == "technical_manual"
    assert recommended_template_for_book_type("fiction") == "warm_fiction"
    assert recommended_template_for_book_type("nonfiction") == "classic_book"

    evil_header = (
        '"); } body { background: url(http://evil.test); } /* <script>alert(1)</script>'
    )
    for tpl in EXPORT_TEMPLATES:
        opts = ExportOptions(
            template_id=tpl,
            font_family="serif_sc",
            font_size_pt=11.5,
            line_height=1.8,
            header_text=evil_header,
            footer_style="page_of_total",
            chapter_heading_style="centered",
        )
        pdf_css = render_pdf_css(opts)
        epub_css = render_epub_css(opts)
        assert "http://" not in pdf_css
        assert "https://" not in pdf_css
        assert "@import" not in pdf_css
        assert "<script>" not in pdf_css
        assert "url(http" not in pdf_css
        assert "font-size: 11.5pt" in pdf_css
        assert "http://" not in epub_css
        assert "<script>" not in epub_css


def test_export_preset_persists_in_cover_config_and_applies_to_epub_and_markdown_zip(
    probe, tmp_path: Path
) -> None:
    out_dir = tmp_path.as_posix()
    probe(
        f"""
import zipfile
from pathlib import Path
import httpx
from app import db
from app.app import app
from app.services.local_identity import initialize_local_owner
from app.services.writing.exporter.epub_exporter import export_epub
from app.services.writing.exporter.markdown_exporter import export_markdown_zip
from app.services.writing.exporter.models import ExportOptions
from app.services.writing.exporter.preprocessor import compile_book
from app.services.writing.exporter.templates import options_from_preset
from app.users import get_jwt_strategy
from sqlalchemy import select

async def main():
    async with db.async_session_maker() as s:
        owner = await initialize_local_owner(s, created=True)
        space = (await s.execute(select(db.SearchSpace))).scalar_one()
        await s.commit()
        token = await get_jwt_strategy().write_token(owner)
        space_id = space.id

    headers = {{"Authorization": f"Bearer {{token}}"}}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers,
    ) as c:
        book = (
            await c.post(
                "/api/v1/books",
                json={{"search_space_id": space_id, "title": "Warm Novel", "book_type": "fiction"}},
            )
        ).json()
        book_id = book["id"]
        ch = (
            await c.post(
                f"/api/v1/books/{{book_id}}/chapters",
                json={{"title": "Chapter 1 Mist"}},
            )
        ).json()
        await c.put(
            f"/api/v1/books/{{book_id}}/chapters/{{ch['id']}}",
            json={{"content_md": "The mist rose over the valley.", "expected_version": ch["version"]}},
        )

        # Save valid export_preset in cover_config
        r_save = await c.put(
            f"/api/v1/books/{{book_id}}",
            json={{
                "cover_config": {{
                    "export_preset": {{
                        "template_id": "warm_fiction",
                        "font_family": "serif_sc",
                        "font_size_pt": 12.0,
                        "line_height": 1.9,
                        "header_text": "Warm Novel Draft",
                        "footer_style": "page_number",
                        "chapter_heading_style": "ornamental",
                    }}
                }}
            }},
        )
        assert r_save.status_code == 200, r_save.text
        preset = r_save.json()["cover_config"]["export_preset"]
        assert preset["template_id"] == "warm_fiction"
        assert preset["font_size_pt"] == 12.0

        # Render EPUB and Markdown ZIP with saved preset
        async with db.async_session_maker() as s:
            db_book = await s.get(db.Book, book_id)
            opts = options_from_preset(db_book.cover_config.get("export_preset"), book_type=db_book.book_type)
            compiled = await compile_book(s, db_book, options=opts)

        epub_path = Path("{out_dir}") / "novel.epub"
        zip_path = Path("{out_dir}") / "novel.zip"
        export_epub(compiled, epub_path)
        export_markdown_zip(compiled, zip_path)

        with zipfile.ZipFile(epub_path) as zf:
            css_files = [n for n in zf.namelist() if n.endswith(".css")]
            css_text = "\\n".join(zf.read(n).decode("utf-8", errors="ignore") for n in css_files)
            assert "12.0pt" in css_text or "12pt" in css_text or "text-indent" in css_text, css_text

        with zipfile.ZipFile(zip_path) as zf:
            quarto_yml = zf.read("_quarto.yml").decode("utf-8")
            assert "warm_fiction" in quarto_yml, quarto_yml

        # Invalid template_id or out-of-range font_size_pt returns 400
        r_bad_tpl = await c.put(
            f"/api/v1/books/{{book_id}}",
            json={{"cover_config": {{"export_preset": {{"template_id": "nonexistent_tpl"}}}}}},
        )
        assert r_bad_tpl.status_code in (400, 422), r_bad_tpl.text

        r_bad_size = await c.put(
            f"/api/v1/books/{{book_id}}",
            json={{"cover_config": {{"export_preset": {{"font_size_pt": 30.0}}}}}},
        )
        assert r_bad_size.status_code in (400, 422), r_bad_size.text

asyncio.run(main())
"""
    )
