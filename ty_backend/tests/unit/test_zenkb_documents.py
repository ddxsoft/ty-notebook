"""Unit tests for GET /api/v1/zenkb/documents scoped proxy and caching."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.db import get_async_session
from app.routes.zenkb_routes import (
    _ZenKBDocumentsCache,
    clear_zenkb_documents_cache,
    router as zenkb_router,
)
from app.services.zenkb_client import (
    ZenKBCollection,
    ZenKBStatusSnapshot,
    ZenKBTimeoutError,
    ZenKBUnavailableError,
)
from app.users import current_active_user

COL_1 = "11111111-1111-1111-1111-111111111111"
COL_2 = "22222222-2222-2222-2222-222222222222"
DOC_1 = "33333333-3333-3333-3333-333333333333"
DOC_2 = "44444444-4444-4444-4444-444444444444"
DOC_3 = "55555555-5555-5555-5555-555555555555"
REV_1 = "66666666-6666-6666-6666-666666666666"
REV_2 = "77777777-7777-7777-7777-777777777777"
REV_3 = "88888888-8888-8888-8888-888888888888"


@pytest.fixture(autouse=True)
def _isolated_documents_cache():
    clear_zenkb_documents_cache()
    yield
    clear_zenkb_documents_cache()


def _build_test_app(fake_session):
    app = FastAPI()
    app.include_router(zenkb_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: fake_session
    app.dependency_overrides[current_active_user] = lambda: MagicMock(id="u1")
    return app


def _space(collection_ids):
    mock_space = MagicMock(id=5, zenkb_collection_ids=collection_ids)
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result
    return mock_space, fake_session


def _snapshot(*, supports=True, contract="3.2", ready=True):
    return ZenKBStatusSnapshot(
        ready=ready,
        contract_version=contract if ready else None,
        collections=(
            ZenKBCollection(id=COL_1, title="Engineering"),
            ZenKBCollection(id=COL_2, title="HR"),
        ),
        reason="ok" if ready else "unavailable",
        supports_documents_list=supports if ready else False,
    )


def _item(document_id, revision_id, collection_id, title, **extra):
    payload = {
        "document_id": document_id,
        "revision_id": revision_id,
        "collection_id": collection_id,
        "title": title,
        "media_type": "application/pdf",
        "page_count": 12,
        "char_count": 1000,
        "tags": [],
        "updated_at": "2026-12-20T08:00:00Z",
    }
    payload.update(extra)
    return payload


async def _get_documents(app, **params):
    params.setdefault("search_space_id", 5)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        return await ac.get("/api/v1/zenkb/documents", params=params)


@pytest.mark.asyncio
async def test_list_zenkb_documents_returns_scoped_items_and_hydrates_collection_title():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    mock_client.list_documents.return_value = {
        "request_id": "req-docs-1",
        "items": [
            _item(
                DOC_1,
                REV_1,
                COL_1,
                "Theory of Elasticity.pdf",
                media_type="application/pdf",
                source_kind="book",
                page_count=412,
                char_count=825000,
                tags=["elasticity", "mechanics"],
                updated_at="2026-12-20T08:00:00Z",
            ),
            _item(
                DOC_2,
                REV_2,
                COL_1,
                "Lecture Notes",
                media_type="text/markdown",
                page_count=60,
                char_count=1200,
                updated_at="2026-12-19T08:00:00Z",
            ),
            _item(
                DOC_3,
                REV_3,
                COL_1,
                "Short Article",
                media_type="text/markdown",
                page_count=3,
                char_count=300,
                updated_at="2026-12-18T08:00:00Z",
            ),
        ],
        "next_cursor": "cursor-2",
        "total": 38,
    }
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        response = await _get_documents(app)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["supported"] is True
    assert body["reason"] == "ok"
    assert body["contract_version"] == "3.2"
    assert body["allowed_collection_ids"] == [COL_1]
    assert body["next_cursor"] == "cursor-2"
    assert body["total"] == 38
    assert len(body["items"]) == 3
    assert all(item["collection_title"] == "Engineering" for item in body["items"])

    first, second, third = body["items"]
    assert first["document_id"] == DOC_1
    assert first["revision_id"] == REV_1
    assert first["title"] == "Theory of Elasticity.pdf"
    assert first["media_type"] == "application/pdf"
    assert first["source_kind"] == "book"
    assert first["page_count"] == 412
    assert first["char_count"] == 825000
    assert first["tags"] == ["elasticity", "mechanics"]
    assert first["updated_at"] == "2026-12-20T08:00:00Z"
    # Derived from page_count >= 50 when the upstream omits source_kind.
    assert second["source_kind"] == "book"
    # Defaults to article for short non-EPUB material.
    assert third["source_kind"] == "article"
    for item in body["items"]:
        assert item["reader_item_id"] is None
        assert item["reading_progress_percent"] is None
        assert item["translation_status"] is None
        for private in ("file_path", "source_path", "blob_path", "text_path"):
            assert private not in item

    assert body["collections"] == [
        {"id": COL_1, "title": "Engineering", "state": "active"}
    ]
    mock_client.list_documents.assert_awaited_once()
    call = mock_client.list_documents.await_args
    assert call.kwargs["collection_ids"] == [COL_1]
    assert call.kwargs["query"] is None
    assert call.kwargs["cursor"] is None
    assert call.kwargs["limit"] == 50


@pytest.mark.asyncio
async def test_list_zenkb_documents_rejects_out_of_scope_collection_filter_with_403():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    mock_client.list_documents.return_value = {"items": [], "next_cursor": None}
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        response = await _get_documents(app, collection_id=COL_2)

    assert response.status_code == 403
    mock_client.list_documents.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_zenkb_documents_rejects_malformed_collection_filter_with_422():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        response = await _get_documents(app, collection_id="not-a-uuid")

    assert response.status_code == 422
    mock_client.list_documents.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_zenkb_documents_filters_leaked_out_of_scope_items_defense_in_depth(
    caplog,
):
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    mock_client.list_documents.return_value = {
        "request_id": "req-docs-leak",
        "items": [
            _item(DOC_1, REV_1, COL_1, "In scope"),
            _item(DOC_2, REV_2, COL_2, "Leaked secret", file_path="/host/secret.pdf"),
        ],
        "next_cursor": None,
        "total": 2,
    }
    app = _build_test_app(fake_session)
    with (
        caplog.at_level(logging.WARNING, logger="app.routes.zenkb_routes"),
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        response = await _get_documents(app)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["supported"] is True
    assert [item["document_id"] for item in body["items"]] == [DOC_1]
    assert body["allowed_collection_ids"] == [COL_1]
    assert "Leaked secret" not in response.text
    assert "/host/secret.pdf" not in response.text
    assert any("out-of-scope" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_list_zenkb_documents_gracefully_downgrades_on_contract_31():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot(supports=False, contract="3.1")
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        response = await _get_documents(app)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["supported"] is False
    assert body["reason"] == "unsupported_contract"
    assert body["contract_version"] == "3.1"
    assert body["items"] == []
    assert body["allowed_collection_ids"] == [COL_1]
    assert [c["id"] for c in body["collections"]] == [COL_1]
    mock_client.list_documents.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_zenkb_documents_returns_degraded_when_disabled_or_offline():
    async def scenario(*, enabled, space_collection_ids, snapshot):
        _space_obj, fake_session = _space(space_collection_ids)
        mock_client = AsyncMock()
        mock_client.refresh_status.return_value = snapshot
        app = _build_test_app(fake_session)
        with (
            patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
            patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", enabled),
            patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
        ):
            response = await _get_documents(app)
        return response, mock_client

    response, client = await scenario(
        enabled=False, space_collection_ids=[COL_1], snapshot=_snapshot()
    )
    assert response.status_code == 200
    assert response.json()["supported"] is False
    assert response.json()["reason"] == "disabled_globally"
    assert response.json()["items"] == []
    client.refresh_status.assert_not_awaited()

    response, client = await scenario(
        enabled=True, space_collection_ids=[], snapshot=_snapshot()
    )
    assert response.status_code == 200
    body = response.json()
    assert body["supported"] is False
    assert body["reason"] == "disabled_for_space"
    assert body["items"] == []
    assert body["contract_version"] == "3.2"
    client.list_documents.assert_not_awaited()

    response, client = await scenario(
        enabled=True, space_collection_ids=[COL_1], snapshot=_snapshot(ready=False)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["supported"] is False
    assert body["reason"] == "client_not_ready"
    assert body["items"] == []
    client.list_documents.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_zenkb_documents_uses_30s_ttl_cache_and_isolates_by_scope():
    space, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    mock_client.list_documents.return_value = {
        "request_id": "req-docs-cache",
        "items": [
            _item(DOC_1, REV_1, COL_1, "Engineering doc"),
            _item(DOC_2, REV_2, COL_2, "HR doc"),
        ],
        "next_cursor": None,
        "total": 2,
    }
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        first = await _get_documents(app)
        second = await _get_documents(app)
        assert first.status_code == 200 and second.status_code == 200
        assert first.json() == second.json()
        assert [item["document_id"] for item in first.json()["items"]] == [DOC_1]
        assert mock_client.list_documents.await_count == 1

        # Changing the space binding changes the cache key and bypasses the cache.
        space.zenkb_collection_ids = [COL_2]
        third = await _get_documents(app)
        assert third.status_code == 200, third.text
        body = third.json()
        assert body["allowed_collection_ids"] == [COL_2]
        assert [item["document_id"] for item in body["items"]] == [DOC_2]
        assert mock_client.list_documents.await_count == 2
        assert mock_client.list_documents.await_args.kwargs["collection_ids"] == [COL_2]


def test_documents_cache_ttl_write_eviction_and_clear():
    cache = _ZenKBDocumentsCache(ttl_seconds=30.0, max_entries=2)
    cache.put("a", 1, now=0.0)
    cache.put("b", 2, now=1.0)
    assert cache.get("a", now=29.9) == 1
    assert cache.get("b", now=30.9) == 2
    assert cache.get("a", now=30.0) is None

    cache.put("c", 3, now=31.0)
    cache.put("d", 4, now=32.0)
    assert cache.get("b", now=32.5) is None
    assert cache.get("c", now=32.5) == 3
    assert cache.get("d", now=32.5) == 4

    # Rewriting an entry makes it the newest write; the oldest write is evicted.
    cache.put("c", 30, now=33.0)
    cache.put("e", 5, now=34.0)
    assert cache.get("d", now=34.0) is None
    assert cache.get("c", now=34.0) == 30
    assert cache.get("e", now=34.0) == 5
    cache.clear()
    assert cache.get("c", now=34.0) is None


@pytest.mark.asyncio
async def test_list_zenkb_documents_maps_upstream_timeout_and_unavailable():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = _snapshot()
    mock_client.list_documents.side_effect = ZenKBTimeoutError("slow")
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        timeout_response = await _get_documents(app)
        assert timeout_response.status_code == 504

        mock_client.list_documents.side_effect = ZenKBUnavailableError("down")
        unavailable_response = await _get_documents(app)
        assert unavailable_response.status_code == 503


@pytest.mark.asyncio
async def test_zenkb_status_exposes_supports_documents_list_flag():
    _space_obj, fake_session = _space([COL_1])
    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.2",
        supports_documents_list=True,
        collections=(ZenKBCollection(id=COL_1, title="Engineering"),),
        reason="ok",
    )
    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch("app.routes.zenkb_routes.get_zenkb_client", return_value=mock_client),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            supported = await ac.get("/api/v1/zenkb/status")
            assert supported.status_code == 200
            assert supported.json()["supports_documents_list"] is True

            mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
                ready=True,
                contract_version="3.1",
                supports_documents_list=False,
                collections=(ZenKBCollection(id=COL_1, title="Engineering"),),
                reason="ok",
            )
            unsupported = await ac.get("/api/v1/zenkb/status")
            assert unsupported.status_code == 200
            assert unsupported.json()["supports_documents_list"] is False
