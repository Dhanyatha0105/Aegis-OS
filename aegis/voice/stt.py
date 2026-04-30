"""Speech-to-Text using OpenAI Whisper (local, on-device).

Provides local, fast, private speech transcription using whisper models.
Runs entirely on-device — no cloud API needed.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import numpy as np

logger = logging.getLogger("aegis.voice.stt")


class SpeechToText:
    """Local speech-to-text using OpenAI Whisper.
    
    Uses 'tiny.en' by default for fast loading (~30s) and quick transcription.
    """

    VALID_MODELS = [
        "tiny", "tiny.en",
        "base", "base.en",
        "small", "small.en",
        "medium", "medium.en",
        "large",
    ]

    def __init__(
        self,
        model_size: str = "tiny.en",
        device: str = "auto",
        compute_type: str = "auto",
        language: str = "en",
        beam_size: int = 5,
    ):
        if model_size not in self.VALID_MODELS:
            logger.warning(f"Unknown model '{model_size}', falling back to 'tiny.en'")
            model_size = "tiny.en"

        self.model_size = model_size
        self.language = language
        self.beam_size = beam_size
        self._model = None
        self._load_lock = threading.Lock()

        if device == "auto":
            device = self._detect_device()
        self._device = device

    def _load_model(self):
        """Lazy-load with thread safety (downloads ~75MB on first use)."""
        if self._model is not None:
            return

        with self._load_lock:
            if self._model is not None:
                return  # Another thread loaded it

            import sys
            sys.stderr.write(f"⏳ Loading Whisper '{self.model_size}' model...\n")
            sys.stderr.flush()

            import whisper
            t0 = time.monotonic()
            self._model = whisper.load_model(self.model_size)
            elapsed = time.monotonic() - t0

            logger.info(f"Whisper model loaded in {elapsed:.1f}s")
            sys.stderr.write(f"✅ Whisper ready ({elapsed:.1f}s)\n")
            sys.stderr.flush()

    def transcribe(self, audio: np.ndarray) -> str:
        """Transcribe audio to text (blocking — call from executor)."""
        self._load_model()

        float_audio = audio.astype(np.float32) / 32768.0
        t0 = time.monotonic()

        result = self._model.transcribe(
            float_audio,
            language=self.language,
            fp16=False,
        )

        text = result.get("text", "").strip()
        elapsed = time.monotonic() - t0

        if text:
            dur = len(audio) / 16000
            logger.info(f"STT: '{text[:80]}' ({elapsed:.2f}s, audio={dur:.1f}s)")
        else:
            logger.debug(f"STT: empty ({elapsed:.2f}s)")

        return text

    async def transcribe_async(self, audio: np.ndarray) -> str:
        """Async wrapper — runs in a dedicated thread to avoid blocking the event loop."""
        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.transcribe, audio)

    @staticmethod
    def _detect_device() -> str:
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
        except ImportError:
            pass
        return "cpu"

    def get_info(self) -> dict:
        return {
            "model": self.model_size,
            "device": self._device,
            "compute_type": "float32",
            "language": self.language,
            "loaded": self._model is not None,
        }
