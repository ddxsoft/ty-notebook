"""T1.3 tests: OpenAI-compatible cloud TTS, WAV lossless merging, and MIME serving."""

from __future__ import annotations

import builtins
import io
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.agents.podcaster.state import PodcastTranscriptEntry


def _make_pcm_wav_bytes(
    *, framerate: int = 24000, nchannels: int = 1, sampwidth: int = 2, nframes: int = 400
) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(framerate)
        wf.writeframes(b"\x01\x02" * nframes * nchannels)
    return buf.getvalue()


def test_local_settings_accepts_tts_base_url_and_encrypts_tts_api_key() -> None:
    from app.infrastructure import local_settings as store
    from app.routes import system_routes

    assert "TTS_BASE_URL" in store.FIELD_GROUP
    assert store.FIELD_GROUP["TTS_BASE_URL"] == "speech"
    assert "TTS_API_KEY" in store.FIELD_GROUP
    assert store.FIELD_GROUP["TTS_API_KEY"] == "speech"
    assert "TTS_API_KEY" in store.SECRET_FIELD_NAMES
    assert "TTS_BASE_URL" in system_routes._PUBLIC_FIELDS
    assert "TTS_API_KEY" not in system_routes._PUBLIC_FIELDS

    assert (
        store.VALUE_FIELD_SPECS["TTS_BASE_URL"].validate("https://tts.example.com/v1")
        == "https://tts.example.com/v1"
    )
    with pytest.raises(ValueError):
        store.VALUE_FIELD_SPECS["TTS_BASE_URL"].validate("ftp://invalid.example.com")

    doc = store.LocalSettingsDoc(
        values={"TTS_BASE_URL": "https://tts.example.com/v1"},
        secrets={"TTS_API_KEY": "sk-secret-tts-9999"},
    )
    view = system_routes.settings_view(True, doc)
    speech_group = view["groups"]["speech"]
    assert speech_group["TTS_BASE_URL"]["value"] == "https://tts.example.com/v1"
    assert speech_group["TTS_API_KEY"]["configured"] is True
    assert "sk-secret-tts-9999" not in str(speech_group)


@pytest.mark.asyncio
async def test_cloud_tts_without_ffmpeg_merges_wav_segments_losslessly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agents.podcaster import nodes
    from app.config import config as app_config
    from app.services import local_tools

    monkeypatch.setattr(
        nodes,
        "runtime_task_namespace",
        lambda: SimpleNamespace(file_root=str(tmp_path)),
    )
    monkeypatch.setattr(local_tools, "resolve_ffmpeg_binary", lambda data_dir=None: (None, "none"))
    monkeypatch.setattr(app_config, "TTS_SERVICE", "openai/tts-1")
    monkeypatch.setattr(app_config, "TTS_BASE_URL", "https://tts.example.test/v1")
    monkeypatch.setattr(app_config, "TTS_API_KEY", "sk-tts-test")

    seg_wav = _make_pcm_wav_bytes(framerate=24000, nframes=300)
    with respx.mock(assert_all_called=True) as mock_http:
        route = mock_http.post("https://tts.example.test/v1/audio/speech").mock(
            return_value=httpx.Response(200, content=seg_wav)
        )
        state = SimpleNamespace(
            podcast_transcript=[
                PodcastTranscriptEntry(speaker_id=0, dialog="你好，欢迎来到太一播客。"),
                PodcastTranscriptEntry(speaker_id=1, dialog="今天我们讨论桌面轻量发行版。"),
            ]
        )
        result = await nodes.create_merged_podcast_audio(state, {})

    assert route.call_count == 3  # intro + 2 transcript entries
    out_path = Path(result["final_podcast_file_path"])
    assert out_path.suffix == ".wav"
    assert out_path.is_file()

    with wave.open(str(out_path), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == 300 * 3

    temp_files = list((tmp_path / "temp_audio").glob("*"))
    assert temp_files == []


@pytest.mark.asyncio
async def test_cloud_tts_with_ffmpeg_merges_to_mp3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agents.podcaster import nodes
    from app.config import config as app_config
    from app.services import local_tools

    monkeypatch.setattr(
        nodes,
        "runtime_task_namespace",
        lambda: SimpleNamespace(file_root=str(tmp_path)),
    )
    monkeypatch.setattr(
        local_tools,
        "resolve_ffmpeg_binary",
        lambda data_dir=None: ("/fake/ffmpeg", "data_dir"),
    )
    monkeypatch.setattr(app_config, "TTS_SERVICE", "openai/tts-1")
    monkeypatch.setattr(app_config, "TTS_BASE_URL", "https://tts.example.test/v1")
    monkeypatch.setattr(app_config, "TTS_API_KEY", "sk-tts-test")

    ffmpeg_calls: list[tuple] = []

    async def _fake_exec(*args, **kwargs):
        ffmpeg_calls.append(args)
        out_file = Path(args[-1])
        out_file.write_bytes(b"ID3-fake-mp3")

        class _Proc:
            returncode = 0

            async def communicate(self):
                return (b"", b"")

        return _Proc()

    monkeypatch.setattr(nodes.asyncio, "create_subprocess_exec", _fake_exec)

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.post("https://tts.example.test/v1/audio/speech").mock(
            return_value=httpx.Response(200, content=b"ID3-segment")
        )
        state = SimpleNamespace(
            podcast_transcript=[
                PodcastTranscriptEntry(speaker_id=1, dialog="Hello world."),
            ]
        )
        result = await nodes.create_merged_podcast_audio(state, {})

    out_path = Path(result["final_podcast_file_path"])
    assert out_path.suffix == ".mp3"
    assert out_path.is_file()
    assert len(ffmpeg_calls) == 1
    assert ffmpeg_calls[0][0] == "/fake/ffmpeg"


@pytest.mark.asyncio
async def test_cloud_tts_wav_param_mismatch_cleans_temp_files_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agents.podcaster import nodes
    from app.config import config as app_config
    from app.services import local_tools

    monkeypatch.setattr(
        nodes,
        "runtime_task_namespace",
        lambda: SimpleNamespace(file_root=str(tmp_path)),
    )
    monkeypatch.setattr(local_tools, "resolve_ffmpeg_binary", lambda data_dir=None: (None, "none"))
    monkeypatch.setattr(app_config, "TTS_SERVICE", "openai/tts-1")
    monkeypatch.setattr(app_config, "TTS_BASE_URL", "https://tts.example.test/v1")
    monkeypatch.setattr(app_config, "TTS_API_KEY", "sk-tts-test")

    wav_24k = _make_pcm_wav_bytes(framerate=24000, nframes=100)
    wav_16k = _make_pcm_wav_bytes(framerate=16000, nframes=100)
    responses = iter([wav_24k, wav_16k])

    with respx.mock(assert_all_called=True) as mock_http:
        mock_http.post("https://tts.example.test/v1/audio/speech").mock(
            side_effect=lambda req: httpx.Response(200, content=next(responses))
        )
        state = SimpleNamespace(
            podcast_transcript=[
                PodcastTranscriptEntry(speaker_id=1, dialog="第二段采样率不同。"),
            ]
        )
        with pytest.raises(RuntimeError) as exc_info:
            await nodes.create_merged_podcast_audio(state, {})

    assert "FFmpeg" in str(exc_info.value)
    assert list((tmp_path / "temp_audio").glob("*")) == []


@pytest.mark.asyncio
async def test_local_kokoro_missing_ml_raises_clear_chinese_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.agents.podcaster import nodes
    from app.config import config as app_config

    monkeypatch.setattr(
        nodes,
        "runtime_task_namespace",
        lambda: SimpleNamespace(file_root=str(tmp_path)),
    )
    monkeypatch.setattr(app_config, "TTS_SERVICE", "local/kokoro")

    real_import = builtins.__import__

    def _block_kokoro(name, *args, **kwargs):
        if name in {"kokoro", "app.services.kokoro_tts_service"}:
            raise ModuleNotFoundError("No module named 'kokoro'", name="kokoro")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_kokoro)

    state = SimpleNamespace(
        podcast_transcript=[PodcastTranscriptEntry(speaker_id=1, dialog="测试。")]
    )
    with pytest.raises(RuntimeError) as exc_info:
        await nodes.create_merged_podcast_audio(state, {})

    msg = str(exc_info.value)
    assert "openai/tts-1" in msg
    assert "云端" in msg


@pytest.mark.asyncio
async def test_podcast_audio_endpoint_serves_wav_and_mp3_mime_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.routes import podcasts_routes

    wav_file = tmp_path / "sample.wav"
    mp3_file = tmp_path / "sample.mp3"
    wav_file.write_bytes(_make_pcm_wav_bytes(nframes=10))
    mp3_file.write_bytes(b"ID3-fake")

    monkeypatch.setattr(podcasts_routes, "check_permission", AsyncMock())

    for path, expected_mime in ((wav_file, "audio/wav"), (mp3_file, "audio/mpeg")):
        fake_podcast = SimpleNamespace(
            id=1, search_space_id=1, file_location=str(path)
        )
        fake_result = SimpleNamespace(
            scalars=lambda p=fake_podcast: SimpleNamespace(first=lambda: p)
        )
        fake_session = SimpleNamespace(execute=AsyncMock(return_value=fake_result))
        resp = await podcasts_routes.stream_podcast(
            podcast_id=1, session=fake_session, user=SimpleNamespace(id="u1")
        )
        assert resp.media_type == expected_mime
        assert resp.filename == path.name
