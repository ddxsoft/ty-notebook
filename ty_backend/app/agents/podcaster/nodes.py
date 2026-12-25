import asyncio
import contextlib
import json
import os
import uuid
import wave
from pathlib import Path
from typing import Any

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from app.config import config as app_config
from app.infrastructure.tasks.namespace import runtime_task_namespace
from app.services import local_tools
from app.services.llm_service import get_document_summary_llm

from .configuration import Configuration
from .prompts import get_podcast_generation_prompt
from .state import PodcastTranscriptEntry, PodcastTranscripts, State
from .utils import get_voice_for_provider


async def create_podcast_transcript(
    state: State, config: RunnableConfig
) -> dict[str, Any]:
    """Each node does work."""

    # Get configuration from runnable config
    configuration = Configuration.from_runnable_config(config)
    search_space_id = configuration.search_space_id
    user_prompt = configuration.user_prompt

    # Get search space's document summary LLM
    llm = await get_document_summary_llm(state.db_session, search_space_id)
    if not llm:
        error_message = (
            f"No document summary LLM configured for search space {search_space_id}"
        )
        print(error_message)
        raise RuntimeError(error_message)

    # Get the prompt
    prompt = get_podcast_generation_prompt(user_prompt)

    # Create the messages
    messages = [
        SystemMessage(content=prompt),
        HumanMessage(
            content=f"<source_content>{state.source_content}</source_content>"
        ),
    ]

    # Generate the podcast transcript
    llm_response = await llm.ainvoke(messages)

    # First try the direct approach
    try:
        podcast_transcript = PodcastTranscripts.model_validate(
            json.loads(llm_response.content)
        )
    except (json.JSONDecodeError, ValueError) as e:
        print(f"Direct JSON parsing failed, trying fallback approach: {e!s}")

        # Fallback: Parse the JSON response manually
        try:
            # Extract JSON content from the response
            content = llm_response.content

            # Find the JSON in the content (handle case where LLM might add additional text)
            json_start = content.find("{")
            json_end = content.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                json_str = content[json_start:json_end]

                # Parse the JSON string
                parsed_data = json.loads(json_str)

                # Convert to Pydantic model
                podcast_transcript = PodcastTranscripts.model_validate(parsed_data)

                print("Successfully parsed podcast transcript using fallback approach")
            else:
                # If JSON structure not found, raise a clear error
                error_message = f"Could not find valid JSON in LLM response. Raw response: {content}"
                print(error_message)
                raise ValueError(error_message)

        except (json.JSONDecodeError, ValueError) as e2:
            # Log the error and re-raise it
            error_message = f"Error parsing LLM response (fallback also failed): {e2!s}"
            print(f"Error parsing LLM response: {e2!s}")
            print(f"Raw response: {llm_response.content}")
            raise

    return {"podcast_transcript": podcast_transcript.podcast_transcripts}


def _detect_kokoro_lang_code(entries: list[Any]) -> str:
    """Detect whether podcast transcript entries are predominantly Chinese."""
    cjk_count = 0
    latin_count = 0
    for entry in entries:
        dialog = (
            entry.dialog if hasattr(entry, "dialog") else str(entry.get("dialog", ""))
        )
        for ch in dialog:
            if "\u4e00" <= ch <= "\u9fff":
                cjk_count += 1
            elif ch.isascii() and ch.isalpha():
                latin_count += 1
    return "z" if cjk_count > 0 and cjk_count * 2 >= latin_count else "a"


def _resolve_cloud_tts_config() -> tuple[str, str]:
    base_url = (
        getattr(app_config, "TTS_BASE_URL", None)
        or getattr(app_config, "OPENAI_BASE_URL", None)
        or getattr(app_config, "LLM_BASE_URL", None)
        or "https://api.openai.com/v1"
    ).strip()
    api_key = (
        getattr(app_config, "TTS_API_KEY", None)
        or getattr(app_config, "OPENAI_API_KEY", None)
        or getattr(app_config, "LLM_API_KEY", None)
        or ""
    ).strip()
    if not api_key:
        raise RuntimeError(
            "未配置云端 TTS API Key，请在「设置 → 语音与播客」填写 TTS_API_KEY（或配置 OPENAI_API_KEY / LLM_API_KEY）。"
        )
    return base_url.rstrip("/"), api_key


async def _synthesize_openai_tts(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    api_key: str,
    model: str,
    voice: str,
    text: str,
    response_format: str,
    output_path: str,
) -> str:
    endpoint = f"{base_url}/audio/speech"
    resp = await client.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "voice": voice,
            "input": text,
            "response_format": response_format,
        },
    )
    if resp.status_code >= 400:
        detail = resp.text[:200].strip()
        raise RuntimeError(
            f"云端 TTS 请求失败（HTTP {resp.status_code}）：{detail or '请检查 TTS_BASE_URL、模型名与 API Key。'}"
        )
    Path(output_path).write_bytes(resp.content)
    return output_path


def _merge_wav_segments(segment_paths: list[str], output_path: str) -> str:
    """Losslessly concatenate PCM WAV files with identical audio parameters."""
    if not segment_paths:
        raise RuntimeError("没有可拼接的播客音频分片。")
    expected_params: tuple[int, int, int] | None = None
    frames_chunks: list[bytes] = []
    for seg_path in segment_paths:
        try:
            with wave.open(seg_path, "rb") as wf:
                params = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate())
                if expected_params is None:
                    expected_params = params
                elif params != expected_params:
                    raise RuntimeError(
                        "云端 TTS 返回的分片 WAV 音频参数不一致，请在「设置 → 运行与维护」下载 FFmpeg 以支持自动转码合并。"
                    )
                frames_chunks.append(wf.readframes(wf.getnframes()))
        except wave.Error as exc:
            raise RuntimeError(
                f"云端 TTS 返回的音频不是标准 PCM WAV 格式（{exc}），请在「设置 → 运行与维护」下载 FFmpeg 后重试。"
            ) from exc

    assert expected_params is not None
    nchannels, sampwidth, framerate = expected_params
    with wave.open(output_path, "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(sampwidth)
        out_wf.setframerate(framerate)
        for chunk in frames_chunks:
            out_wf.writeframes(chunk)
    return output_path


async def _merge_audio_with_ffmpeg(
    ffmpeg_bin: str, segment_paths: list[str], output_path: str
) -> str:
    """Merge audio segments into a single MP3 using FFmpeg filter_complex."""
    if not segment_paths:
        raise RuntimeError("没有可合并的播客音频分片。")
    cmd: list[str] = [ffmpeg_bin, "-y"]
    for seg_path in segment_paths:
        cmd.extend(["-i", seg_path])
    filter_inputs = "".join(f"[{i}:0]" for i in range(len(segment_paths)))
    filter_complex = f"{filter_inputs}concat=n={len(segment_paths)}:v=0:a=1[outa]"
    cmd.extend(["-filter_complex", filter_complex, "-map", "[outa]", output_path])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        err_text = stderr.decode("utf-8", errors="replace").strip()[-300:]
        raise RuntimeError(f"FFmpeg 合并播客音频失败：{err_text}")
    return output_path


async def create_merged_podcast_audio(
    state: State, config: RunnableConfig
) -> dict[str, Any]:
    """Generate audio for each transcript and merge them into a single podcast file."""

    transcript = state.podcast_transcript

    # Merge the starting transcript with the podcast transcript
    if hasattr(transcript, "podcast_transcripts"):
        transcript_entries = transcript.podcast_transcripts
    else:
        transcript_entries = transcript

    lang_code = _detect_kokoro_lang_code(transcript_entries)
    starting_transcript = PodcastTranscriptEntry(
        speaker_id=1,
        dialog="欢迎收听太一播客。"
        if lang_code == "z"
        else "Welcome to Taiyi Podcast.",
    )
    merged_transcript = [starting_transcript, *transcript_entries]

    # Keep temporary segments and finished audio under the instance file root.
    file_root = runtime_task_namespace().file_root
    temp_dir = Path(file_root) / "temp_audio"
    temp_dir.mkdir(parents=True, exist_ok=True)

    session_id = str(uuid.uuid4())
    podcast_dir = Path(file_root) / "podcasts"
    podcast_dir.mkdir(parents=True, exist_ok=True)

    tts_service = (getattr(app_config, "TTS_SERVICE", None) or "").strip()
    if not tts_service:
        raise RuntimeError(
            "未配置 TTS_SERVICE，请在「设置 → 语音与播客」配置云端 TTS（例如 openai/tts-1）。"
        )

    ffmpeg_bin, _ffmpeg_source = local_tools.resolve_ffmpeg_binary()
    created_temp_files: list[str] = []

    try:
        if tts_service.startswith("openai/"):
            model = tts_service.split("/", 1)[1].strip() or "tts-1"
            base_url, api_key = _resolve_cloud_tts_config()
            use_ffmpeg = ffmpeg_bin is not None
            response_format = "mp3" if use_ffmpeg else "wav"
            output_ext = ".mp3" if use_ffmpeg else ".wav"
            output_path = str(podcast_dir / f"{session_id}_podcast{output_ext}")

            async with httpx.AsyncClient(timeout=120.0) as client:
                for index, segment in enumerate(merged_transcript):
                    if hasattr(segment, "speaker_id"):
                        speaker_id = segment.speaker_id
                        dialog = segment.dialog
                    else:
                        speaker_id = segment.get("speaker_id", 0)
                        dialog = segment.get("dialog", "")
                    voice = str(
                        get_voice_for_provider(
                            tts_service, speaker_id, lang_code=lang_code
                        )
                    )
                    seg_file = str(temp_dir / f"{session_id}_{index}.{response_format}")
                    created_temp_files.append(seg_file)
                    await _synthesize_openai_tts(
                        client,
                        base_url=base_url,
                        api_key=api_key,
                        model=model,
                        voice=voice,
                        text=dialog,
                        response_format=response_format,
                        output_path=seg_file,
                    )

            if use_ffmpeg and ffmpeg_bin is not None:
                await _merge_audio_with_ffmpeg(
                    ffmpeg_bin, created_temp_files, output_path
                )
            else:
                _merge_wav_segments(created_temp_files, output_path)

        elif tts_service == "local/kokoro":
            try:
                from app.services.kokoro_tts_service import get_kokoro_tts_service
            except ImportError as exc:
                raise RuntimeError(
                    "当前轻量桌面版未安装本地 Kokoro 语音扩展，请在「设置 → 语音与播客」切换为云端 TTS（例如 openai/tts-1）并配置 API Key。"
                ) from exc

            kokoro_service = await get_kokoro_tts_service(lang_code=lang_code)
            output_ext = ".mp3" if ffmpeg_bin is not None else ".wav"
            output_path = str(podcast_dir / f"{session_id}_podcast{output_ext}")

            async def generate_speech_for_segment(segment: Any, index: int) -> str:
                if hasattr(segment, "speaker_id"):
                    speaker_id = segment.speaker_id
                    dialog = segment.dialog
                else:
                    speaker_id = segment.get("speaker_id", 0)
                    dialog = segment.get("dialog", "")
                voice = get_voice_for_provider(
                    tts_service, speaker_id, lang_code=lang_code
                )
                filename = str(temp_dir / f"{session_id}_{index}.wav")
                created_temp_files.append(filename)
                return await kokoro_service.generate_speech(
                    text=dialog, voice=voice, speed=1.0, output_path=filename
                )

            audio_files = await asyncio.gather(
                *(
                    generate_speech_for_segment(segment, i)
                    for i, segment in enumerate(merged_transcript)
                )
            )
            if ffmpeg_bin is not None:
                await _merge_audio_with_ffmpeg(ffmpeg_bin, list(audio_files), output_path)
            else:
                _merge_wav_segments(list(audio_files), output_path)
        else:
            raise RuntimeError(
                f"不支持的 TTS_SERVICE={tts_service}，请使用 openai/<model>（推荐）或 local/kokoro。"
            )
    finally:
        for temp_file in created_temp_files:
            with contextlib.suppress(OSError):
                if os.path.exists(temp_file):
                    os.remove(temp_file)

    return {
        "podcast_transcript": merged_transcript,
        "final_podcast_file_path": output_path,
    }
