"""Unit tests for /api/v1/zenkb/* proxy routes (status, citation resolve, feedback)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.db import get_async_session
from app.routes.zenkb_routes import router as zenkb_router
from app.services.zenkb_client import (
    ZenKBCollection,
    ZenKBStatusSnapshot,
    ZenKBUnavailableError,
)
from app.users import current_active_user

COL_1 = "11111111-1111-1111-1111-111111111111"
COL_2 = "22222222-2222-2222-2222-222222222222"
CHK_1 = "44444444-4444-4444-4444-444444444444"


def _build_test_app(fake_session):
    app = FastAPI()
    app.include_router(zenkb_router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: fake_session
    app.dependency_overrides[current_active_user] = lambda: MagicMock(id="u1")
    return app


@pytest.mark.asyncio
async def test_zenkb_status_returns_space_scope_and_available_collections():
    mock_space = MagicMock(id=5, zenkb_collection_ids=[COL_1])
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result

    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        supports_documents_list=True,
        collections=(
            ZenKBCollection(id=COL_1, title="Engineering"),
            ZenKBCollection(id=COL_2, title="HR"),
        ),
        reason="ok",
    )

    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch(
            "app.routes.zenkb_routes.get_zenkb_client",
            return_value=mock_client,
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            resp = await ac.get("/api/v1/zenkb/status", params={"search_space_id": 5})

    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is True
    assert body["ready"] is True
    assert body["space_enabled"] is True
    assert body["space_collection_ids"] == [COL_1]
    assert body["allowed_collection_ids"] == [COL_1]
    assert body["supports_documents_list"] is True
    assert len(body["collections"]) == 2


@pytest.mark.asyncio
async def test_resolve_citation_enforces_space_scope_and_returns_verified_evidence():
    mock_space = MagicMock(id=5, zenkb_collection_ids=[COL_1])
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result

    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(
            ZenKBCollection(id=COL_1, title="Eng"),
            ZenKBCollection(id=COL_2, title="HR"),
        ),
        reason="ok",
    )
    mock_client.resolve_citation.return_value = {
        "request_id": "req-r1",
        "collection_id": COL_1,
        "document_id": "22222222-2222-2222-2222-222222222222",
        "revision_id": "33333333-3333-3333-3333-333333333333",
        "chunk_id": CHK_1,
        "text": "Exact verified passage",
        "locator": {
            "page_start": 12,
            "page_end": 12,
            "start_line": 40,
            "end_line": 52,
        },
        "neighbors": [],
        "superseded": True,
        "current_revision_id": "99999999-9999-9999-9999-999999999999",
        "truncated": False,
    }

    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch(
            "app.routes.zenkb_routes.get_zenkb_client",
            return_value=mock_client,
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            ok_resp = await ac.post(
                "/api/v1/zenkb/citations/resolve",
                json={
                    "search_space_id": 5,
                    "reference": "hmac-ref-1",
                    "before": 1,
                    "after": 1,
                },
            )
            assert ok_resp.status_code == 200
            assert ok_resp.json()["superseded"] is True
            assert ok_resp.json()["locator"]["page_start"] == 12

            # Cross-space citation from COL_2 must be blocked with 403
            mock_client.resolve_citation.return_value["collection_id"] = COL_2
            forbidden_resp = await ac.post(
                "/api/v1/zenkb/citations/resolve",
                json={"search_space_id": 5, "reference": "hmac-ref-col2"},
            )
            assert forbidden_resp.status_code == 403


@pytest.mark.asyncio
async def test_submit_feedback_and_unavailable_mapping():
    mock_space = MagicMock(id=5, zenkb_collection_ids=[COL_1])
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = mock_space
    fake_session = AsyncMock()
    fake_session.execute.return_value = mock_result

    mock_client = AsyncMock()
    mock_client.refresh_status.return_value = ZenKBStatusSnapshot(
        ready=True,
        contract_version="3.1",
        collections=(ZenKBCollection(id=COL_1, title="Eng"),),
        reason="ok",
    )
    mock_client.submit_feedback.return_value = {"feedback_id": "fb-1", "accepted": True}

    app = _build_test_app(fake_session)
    with (
        patch("app.routes.zenkb_routes.check_permission", new=AsyncMock()),
        patch("app.routes.zenkb_routes.config.ZENKB_ENABLED", True),
        patch(
            "app.routes.zenkb_routes.get_zenkb_client",
            return_value=mock_client,
        ),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            resp = await ac.post(
                "/api/v1/zenkb/feedback",
                json={
                    "search_space_id": 5,
                    "request_id": "req-s1",
                    "chunk_id": CHK_1,
                    "relevance": "relevant",
                },
            )
            assert resp.status_code == 200
            assert resp.json()["accepted"] is True

            mock_client.submit_feedback.side_effect = ZenKBUnavailableError("down")
            down_resp = await ac.post(
                "/api/v1/zenkb/feedback",
                json={
                    "search_space_id": 5,
                    "request_id": "req-s1",
                    "chunk_id": CHK_1,
                    "relevance": "irrelevant",
                },
            )
            assert down_resp.status_code == 503

            # Space with ZenKB explicitly disabled ([]) must reject feedback with 403
            mock_space.zenkb_collection_ids = []
            mock_client.submit_feedback.reset_mock(side_effect=True)
            disabled_resp = await ac.post(
                "/api/v1/zenkb/feedback",
                json={
                    "search_space_id": 5,
                    "request_id": "req-s1",
                    "chunk_id": CHK_1,
                    "relevance": "relevant",
                },
            )
            assert disabled_resp.status_code == 403
            mock_client.submit_feedback.assert_not_awaited()
