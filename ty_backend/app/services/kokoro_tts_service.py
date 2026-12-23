import asyncio
import logging
import os
from pathlib import Path

import soundfile as sf
import torch
from kokoro import KPipeline

logger = logging.getLogger(__name__)

_DEFAULT_INIT_TIMEOUT_SECONDS = 180.0


def _get_init_timeout_seconds() -> float:
    raw = os.getenv("KOKORO_INIT_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return _DEFAULT_INIT_TIMEOUT_SECONDS


class KokoroTTSService:
    """Kokoro TTS service for generating speech from text."""

    def __init__(self, lang_code: str = "a", *, initialize: bool = True):
        """
        Initialize the Kokoro TTS service.

        Args:
            lang_code: Language code for TTS
                'a' => American English
                'b' => British English
                'e' => Spanish
                'f' => French
                'h' => Hindi
                'i' => Italian
                'j' => Japanese
                'p' => Brazilian Portuguese
                'z' => Mandarin Chinese
            initialize: Whether to synchronously initialize the pipeline in __init__.
        """
        self.lang_code = lang_code
        self.pipeline = None
        if initialize:
            self._initialize_pipeline()

    def _initialize_pipeline(self):
        """Initialize the Kokoro pipeline."""
        try:
            repo_id = os.getenv("KOKORO_REPO_ID", "hexgrad/Kokoro-82M").strip()
            self.pipeline = KPipeline(lang_code=self.lang_code, repo_id=repo_id)
        except Exception as e:
            logger.error(
                f"Error initializing Kokoro pipeline (lang={self.lang_code}): {e}"
            )
            raise

    async def generate_speech(
        self,
        text: str,
        voice: str = "af_heart",
        speed: float = 1.0,
        output_path: str | None = None,
    ) -> str:
        """
        Generate speech from text using Kokoro TTS.

        Args:
            text: Text to convert to speech
            voice: Voice to use (e.g., "af_heart")
            speed: Speech speed (default: 1.0)
            output_path: Path to save the audio file. If None, creates a temporary file.

        Returns:
            Path to the generated audio file
        """
        if not self.pipeline:
            raise RuntimeError("Kokoro pipeline not initialized")

        try:
            # If no output path provided, create a temporary file
            if output_path is None:
                temp_dir = Path("temp_audio")
                temp_dir.mkdir(exist_ok=True)
                output_path = str(temp_dir / f"kokoro_output_{id(text)}.wav")

            # Ensure output directory exists
            output_file = Path(output_path)
            output_file.parent.mkdir(parents=True, exist_ok=True)

            # Handle voice tensor loading if it's a path to a .pt file
            voice_param = voice
            if isinstance(voice, str) and voice.endswith(".pt"):
                try:
                    voice_param = torch.load(voice, weights_only=True)
                except Exception as e:
                    logger.warning(
                        f"Could not load voice tensor from {voice}, using default: {e}"
                    )
                    voice_param = "af_heart"

            # Generate and consume all audio segments inside the worker thread
            # since Kokoro's generator performs synchronous inference.
            def _synthesize() -> list:
                generator = self.pipeline(
                    text, voice=voice_param, speed=speed, split_pattern=r"\n+"
                )
                return [audio for _gs, _ps, audio in generator]

            loop = asyncio.get_running_loop()
            audio_segments = await loop.run_in_executor(None, _synthesize)

            # Concatenate all audio segments if there are multiple
            if len(audio_segments) > 1:
                import numpy as np

                final_audio = np.concatenate(audio_segments)
            elif len(audio_segments) == 1:
                final_audio = audio_segments[0]
            else:
                raise ValueError("No audio generated from text")

            # Save the audio file
            sf.write(output_path, final_audio, 24000)  # Kokoro uses 24kHz sample rate

            return output_path

        except Exception as e:
            logger.error(f"Error generating speech with Kokoro: {e}")
            raise


# Cache initialized services per language code
_kokoro_services: dict[str, KokoroTTSService] = {}
_init_locks: dict[int, asyncio.Lock] = {}


def _get_loop_lock() -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    lock = _init_locks.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _init_locks[loop_id] = lock
    return lock


async def get_kokoro_tts_service(lang_code: str = "a") -> KokoroTTSService:
    """
    Get or create a Kokoro TTS service instance safely without blocking the event loop
    or triggering concurrent model downloads.

    Args:
        lang_code: Language code for TTS

    Returns:
        KokoroTTSService instance
    """
    existing = _kokoro_services.get(lang_code)
    if existing is not None and existing.pipeline is not None:
        return existing

    lock = _get_loop_lock()
    async with lock:
        existing = _kokoro_services.get(lang_code)
        if existing is not None and existing.pipeline is not None:
            return existing

        timeout_s = _get_init_timeout_seconds()
        service = KokoroTTSService(lang_code=lang_code, initialize=False)
        loop = asyncio.get_running_loop()
        try:
            await asyncio.wait_for(
                loop.run_in_executor(None, service._initialize_pipeline),
                timeout=timeout_s,
            )
        except TimeoutError as exc:
            raise RuntimeError(
                f"Kokoro TTS model initialization timed out after {timeout_s:.0f}s. "
                "Please check network access to Hugging Face or configure HF_ENDPOINT / local cache."
            ) from exc

        _kokoro_services[lang_code] = service
        return service
