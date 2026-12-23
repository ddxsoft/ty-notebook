from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import get_async_session
from app.routes import podcasts_routes
from app.users import current_active_user


class _FakeScalarResult:
    def __init__(self, item):
        self._item = item

    def first(self):
        return self._item


class _FakeResult:
    def __init__(self, item):
        self._item = item

    def scalars(self):
        return _FakeScalarResult(self._item)


class _FakeSession:
    def __init__(self, podcast):
        self._podcast = podcast

    async def execute(self, _stmt):
        return _FakeResult(self._podcast)


def test_podcast_audio_supports_range_requests(tmp_path, monkeypatch):
    audio_file = tmp_path / "sample.mp3"
    payload = b"ID3" + bytes(range(256)) * 4
    audio_file.write_bytes(payload)

    podcast = SimpleNamespace(
        id=1,
        search_space_id=10,
        file_location=str(audio_file),
    )

    monkeypatch.setattr(
        podcasts_routes, "check_permission", AsyncMock(return_value=True)
    )

    app = FastAPI()
    app.include_router(podcasts_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_async_session] = lambda: _FakeSession(podcast)
    app.dependency_overrides[current_active_user] = lambda: SimpleNamespace(id="u1")

    client = TestClient(app)

    full = client.get("/api/v1/podcasts/1/audio")
    assert full.status_code == 200
    assert full.headers.get("accept-ranges") == "bytes"
    assert full.headers.get("content-length") == str(len(payload))
    assert full.content == payload

    partial = client.get(
        "/api/v1/podcasts/1/audio",
        headers={"Range": "bytes=0-15"},
    )
    assert partial.status_code == 206
    assert partial.headers.get("content-range") == f"bytes 0-15/{len(payload)}"
    assert partial.headers.get("content-length") == "16"
    assert partial.content == payload[:16]
