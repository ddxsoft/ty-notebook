"""Unit tests for ZenKBClient REST adapter, contract checks, cache, and circuit breaker."""

import httpx
import pytest
import respx

from app.services.zenkb_client import (
    ZenKBAuthError,
    ZenKBClient,
    ZenKBContractError,
    ZenKBError,
    ZenKBTimeoutError,
    ZenKBUnavailableError,
)

COL_1 = "11111111-1111-1111-1111-111111111111"
COL_2 = "22222222-2222-2222-2222-222222222222"
DOC_1 = "33333333-3333-3333-3333-333333333333"
REV_1 = "44444444-4444-4444-4444-444444444444"


def test_zenkb_client_rejects_non_loopback_http_and_bad_token():
    with pytest.raises(ValueError, match="HTTPS or loopback"):
        ZenKBClient(base_url="http://10.0.0.5:8768", api_token="valid-token")

    with pytest.raises(ValueError, match="token"):
        ZenKBClient(base_url="http://127.0.0.1:8768", api_token="bad token with spaces")


@pytest.mark.asyncio
async def test_refresh_status_validates_contract_3x_and_caches_collections():
    col_id = "11111111-1111-1111-1111-111111111111"
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        ready_route = mock.get("/health/ready").mock(
            return_value=httpx.Response(
                200, json={"request_id": "r1", "ready": True, "reason": "ok"}
            )
        )
        cap_route = mock.get("/api/v1/capabilities").mock(
            return_value=httpx.Response(
                200, json={"request_id": "r2", "contract_version": "3.1"}
            )
        )
        col_route = mock.get("/api/v1/collections").mock(
            return_value=httpx.Response(
                200,
                json={
                    "request_id": "r3",
                    "items": [
                        {"id": col_id, "title": "Engineering", "state": "active"}
                    ],
                    "next_cursor": None,
                },
            )
        )

        client = ZenKBClient(
            base_url="http://127.0.0.1:8768",
            api_token="tok_123456",
            status_cache_ttl_seconds=30.0,
        )
        try:
            snap_1 = await client.refresh_status()
            snap_2 = await client.refresh_status()
        finally:
            await client.aclose()

    assert snap_1.ready is True
    assert snap_1.contract_version == "3.1"
    assert len(snap_1.collections) == 1
    assert snap_1.collections[0].id == col_id
    assert snap_1.collections[0].title == "Engineering"
    assert snap_2 is snap_1
    assert ready_route.call_count == 1
    assert cap_route.call_count == 1
    assert col_route.call_count == 1


@pytest.mark.asyncio
async def test_refresh_status_fails_on_incompatible_contract_version():
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        mock.get("/health/ready").mock(
            return_value=httpx.Response(
                200, json={"request_id": "r1", "ready": True, "reason": "ok"}
            )
        )
        mock.get("/api/v1/capabilities").mock(
            return_value=httpx.Response(
                200, json={"request_id": "r2", "contract_version": "2.0"}
            )
        )

        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            with pytest.raises(ZenKBContractError):
                await client.refresh_status(strict=True)
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_search_and_fetch_chunk_and_auth_and_circuit_breaker():
    chunk_id = "22222222-2222-2222-2222-222222222222"
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        mock.post("/api/v1/search").mock(
            return_value=httpx.Response(
                200,
                json={
                    "request_id": "req-s1",
                    "status": "ok",
                    "duration_ms": 120.5,
                    "ranking_method": "model_rerank",
                    "warnings": [],
                    "truncated": False,
                    "hits": [],
                },
            )
        )
        mock.get(f"/api/v1/chunks/{chunk_id}").mock(
            return_value=httpx.Response(
                200,
                json={
                    "request_id": "req-c1",
                    "chunk_id": chunk_id,
                    "text": "body",
                    "neighbors": [],
                },
            )
        )

        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            res = await client.search(query="redis", top_k=5, deadline_ms=8000)
            assert res["request_id"] == "req-s1"
            chunk = await client.fetch_chunk(chunk_id=chunk_id, before=1, after=1)
            assert chunk["text"] == "body"
        finally:
            await client.aclose()

    # 401 maps to ZenKBAuthError; 3x 503 trips circuit breaker
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        mock.post("/api/v1/search").mock(
            return_value=httpx.Response(401, json={"error": "unauth"})
        )
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_bad")
        try:
            with pytest.raises(ZenKBAuthError):
                await client.search(query="test")
        finally:
            await client.aclose()

    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.post("/api/v1/search").mock(
            return_value=httpx.Response(503, json={"error": "down"})
        )
        client = ZenKBClient(
            base_url="http://127.0.0.1:8768",
            api_token="tok_123",
            circuit_failure_threshold=3,
            circuit_cooldown_seconds=30.0,
        )
        try:
            for _ in range(3):
                with pytest.raises(ZenKBUnavailableError):
                    await client.search(query="test")
            assert client.is_circuit_open is True
            # 4th call fails fast without hitting network
            with pytest.raises(ZenKBUnavailableError, match="circuit"):
                await client.search(query="test")
            assert route.call_count == 3
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_search_timeout_maps_to_zenkb_timeout_error():
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        mock.post("/api/v1/search").mock(side_effect=httpx.ReadTimeout("timed out"))
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123")
        try:
            with pytest.raises(ZenKBTimeoutError):
                await client.search(query="slow")
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_refresh_status_detects_contract_32_documents_list_capability():
    async def snapshot_for(capabilities: dict) -> object:
        with respx.mock(base_url="http://127.0.0.1:8768") as mock:
            mock.get("/health/ready").mock(
                return_value=httpx.Response(
                    200, json={"request_id": "r1", "ready": True, "reason": "ok"}
                )
            )
            mock.get("/api/v1/capabilities").mock(
                return_value=httpx.Response(200, json=capabilities)
            )
            mock.get("/api/v1/collections").mock(
                return_value=httpx.Response(
                    200,
                    json={"request_id": "r3", "items": [], "next_cursor": None},
                )
            )
            client = ZenKBClient(
                base_url="http://127.0.0.1:8768", api_token="tok_123456"
            )
            try:
                return await client.refresh_status()
            finally:
                await client.aclose()

    snap = await snapshot_for(
        {"contract_version": "3.2", "features": ["search", "documents_list"]}
    )
    assert snap.ready is True
    assert snap.supports_documents_list is True

    snap = await snapshot_for({"contract_version": "3.1"})
    assert snap.ready is True
    assert snap.supports_documents_list is False

    snap = await snapshot_for({"contract_version": "3.2"})
    assert snap.ready is True
    assert snap.supports_documents_list is True

    snap = await snapshot_for({"contract_version": "3.2", "features": ["search"]})
    assert snap.supports_documents_list is False


@pytest.mark.asyncio
async def test_list_documents_normalizes_uuid_filters_and_parses_pagination():
    payload = {
        "request_id": "req-list-1",
        "items": [{"document_id": DOC_1, "title": "Elasticity"}],
        "next_cursor": "c2",
        "total": 38,
    }
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.get("/api/v1/documents").mock(
            return_value=httpx.Response(200, json=payload)
        )
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            result = await client.list_documents(
                collection_ids=[COL_1.upper(), COL_2],
                query="  elasticity  ",
                cursor="c1",
                limit=20,
            )
            request = route.calls.last.request
            assert request.method == "GET"
            assert request.url.path == "/api/v1/documents"
            assert request.url.params.get_list("collection_ids") == [COL_1, COL_2]
            assert request.url.params["query"] == "elasticity"
            assert request.url.params["cursor"] == "c1"
            assert request.url.params["limit"] == "20"
            assert result["items"] == payload["items"]
            assert result["next_cursor"] == "c2"
            assert result["total"] == 38

            await client.list_documents(collection_ids=[COL_1, f" {COL_1} "], limit=500)
            clamped = route.calls.last.request.url.params
            assert clamped.get_list("collection_ids") == [COL_1]
            assert clamped["limit"] == "200"
            assert "query" not in clamped
            assert "cursor" not in clamped

            await client.list_documents(limit=0, query="x" * 250)
            bounded = route.calls.last.request.url.params
            assert bounded["limit"] == "1"
            assert len(bounded["query"]) == 200
            assert "collection_ids" not in bounded

            calls_before = route.call_count
            with pytest.raises(ValueError):
                await client.list_documents(collection_ids=["not-a-uuid"])
            assert route.call_count == calls_before
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_get_document_metadata_validates_uuid_and_returns_payload():
    payload = {
        "document_id": DOC_1,
        "revision_id": REV_1,
        "collection_id": COL_1,
        "collection_title": "Engineering",
        "title": "Elasticity",
        "source_kind": "book",
    }
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.get(f"/api/v1/documents/{DOC_1}").mock(
            return_value=httpx.Response(200, json=payload)
        )
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            with pytest.raises(ValueError):
                await client.get_document_metadata(document_id="not-a-uuid")
            assert route.call_count == 0

            data = await client.get_document_metadata(
                document_id=f"  {DOC_1.upper()}  "
            )
            assert data == payload
            assert route.call_count == 1
            assert route.calls.last.request.url.path == f"/api/v1/documents/{DOC_1}"
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_iter_document_content_paginates_until_exhausted():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/v1/documents/{DOC_1}/content"
        assert request.url.params["revision_id"] == REV_1
        if "cursor" not in request.url.params:
            return httpx.Response(200, json={"text": "Part 1", "next_cursor": "c2"})
        assert request.url.params["cursor"] == "c2"
        return httpx.Response(200, json={"text": "Part 2", "next_cursor": None})

    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.get(f"/api/v1/documents/{DOC_1}/content").mock(side_effect=handler)
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            pages = [
                page
                async for page in client.iter_document_content(
                    document_id=DOC_1, revision_id=REV_1
                )
            ]
            assert [page["text"] for page in pages] == ["Part 1", "Part 2"]
            assert len(pages) == 2
            assert route.call_count == 2
        finally:
            await client.aclose()


@pytest.mark.asyncio
async def test_iter_document_content_guards_against_repeated_cursor_and_max_pages():
    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.get(f"/api/v1/documents/{DOC_1}/content").mock(
            return_value=httpx.Response(
                200, json={"text": "loop", "next_cursor": "loop"}
            )
        )
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            received = []
            with pytest.raises(ZenKBError) as excinfo:
                async for page in client.iter_document_content(
                    document_id=DOC_1, revision_id=REV_1
                ):
                    received.append(page)
            assert excinfo.value.code == "invalid_cursor"
            assert len(received) == 2
            assert [page["text"] for page in received] == ["loop", "loop"]
            assert route.call_count == 2
        finally:
            await client.aclose()

    counter = {"n": 0}

    def endless(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(
            200,
            json={
                "text": f"part {counter['n']}",
                "next_cursor": f"c{counter['n']}",
            },
        )

    with respx.mock(base_url="http://127.0.0.1:8768") as mock:
        route = mock.get(f"/api/v1/documents/{DOC_1}/content").mock(side_effect=endless)
        client = ZenKBClient(base_url="http://127.0.0.1:8768", api_token="tok_123456")
        try:
            pages = [
                page
                async for page in client.iter_document_content(
                    document_id=DOC_1, revision_id=REV_1, max_pages=3
                )
            ]
            assert len(pages) == 3
            assert route.call_count == 3
            assert [page["text"] for page in pages] == ["part 1", "part 2", "part 3"]
        finally:
            await client.aclose()
