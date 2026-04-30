"""Audio capture and Silero VAD for real-time voice processing.

Uses Silero VAD (neural voice activity detection) instead of energy
thresholds. No calibration needed — works immediately in any environment.

Silero processes 512-sample (32ms) chunks and outputs speech probability
0.0–1.0. Speech is detected when probability exceeds 0.5.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from typing import Callable, Optional

import numpy as np

logger = logging.getLogger("aegis.voice.audio")

# Audio constants — whisper standard format
SAMPLE_RATE = 16000       # 16kHz (whisper requirement)
CHANNELS = 1              # Mono
DTYPE = np.int16          # 16-bit signed integer
BLOCK_DURATION_MS = 30    # 30ms audio blocks
BLOCK_SIZE = int(SAMPLE_RATE * BLOCK_DURATION_MS / 1000)  # 480 samples per block

# Silero VAD requires 512-sample chunks at 16kHz (32ms)
VAD_CHUNK_SIZE = 512


class AudioRingBuffer:
    """Thread-safe ring buffer for audio samples."""

    def __init__(self, max_seconds: float = 30.0):
        self.max_frames = int(SAMPLE_RATE * max_seconds)
        self._buffer = collections.deque(maxlen=self.max_frames)
        self._lock = threading.Lock()

    def write(self, audio: np.ndarray) -> None:
        with self._lock:
            self._buffer.extend(audio.flatten())

    def read_last(self, seconds: float) -> np.ndarray:
        n_samples = min(int(SAMPLE_RATE * seconds), len(self._buffer))
        with self._lock:
            data = list(self._buffer)[-n_samples:]
        return np.array(data, dtype=DTYPE)

    def read_all(self) -> np.ndarray:
        with self._lock:
            data = list(self._buffer)
        return np.array(data, dtype=DTYPE)

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    @property
    def duration_seconds(self) -> float:
        return len(self._buffer) / SAMPLE_RATE


class AudioRecorder:
    """Utterance capture using Silero VAD (neural speech detection).

    No calibration needed — Silero outputs speech probability per chunk.
    Speech starts when probability > speech_threshold (default 0.5).
    Utterance ends after silence_duration_ms of non-speech (default 700ms).
    """

    def __init__(
        self,
        silence_duration: float = 0.7,     # Silence gap to end utterance (seconds)
        max_recording_seconds: float = 30.0,
        min_speech_seconds: float = 0.3,
        speech_threshold: float = 0.5,      # Silero probability threshold
    ):
        self.silence_duration = silence_duration
        self.max_recording_seconds = max_recording_seconds
        self.min_speech_seconds = min_speech_seconds
        self._speech_threshold = speech_threshold

        # Silero VAD model (lazy loaded)
        self._vad_model = None
        self._vad_loaded = False

        # Chunk accumulator (Silero needs exactly 512 samples)
        self._chunk_buffer = np.array([], dtype=np.int16)

        # Recording state
        self._frames: list[np.ndarray] = []
        self._is_recording = False
        self._silence_start: Optional[float] = None
        self._recording_start: Optional[float] = None
        self._speech_frames = 0

        # Last speech probability (for widget visualization)
        self._last_prob = 0.0

    def _load_vad(self) -> bool:
        """Load Silero VAD model (once)."""
        if self._vad_loaded:
            return self._vad_model is not None
        self._vad_loaded = True
        try:
            import torch
            model, utils = torch.hub.load(
                repo_or_dir='snakers4/silero-vad',
                model='silero_vad',
                trust_repo=True,
                verbose=False,
            )
            self._vad_model = model
            logger.info("Silero VAD loaded")
            return True
        except Exception as e:
            logger.warning(f"Silero VAD not available, falling back to energy: {e}")
            return False

    def _get_speech_prob(self, audio_chunk: np.ndarray) -> float:
        """Get speech probability from Silero VAD (0.0 to 1.0)."""
        if self._vad_model is None:
            # Fallback: use energy-based detection
            return self._compute_energy(audio_chunk) * 10.0  # Scale energy to ~probability

        import torch
        # Normalize int16 to float32 [-1, 1]
        float_audio = audio_chunk.astype(np.float32) / 32768.0
        tensor = torch.from_numpy(float_audio)
        prob = self._vad_model(tensor, SAMPLE_RATE).item()
        return prob

    def process_block(self, audio: np.ndarray) -> Optional[np.ndarray]:
        """Process an audio block. Returns complete utterance when speaker finishes."""
        # Lazy load VAD model on first call
        if not self._vad_loaded:
            self._load_vad()

        now = time.monotonic()

        # Accumulate into VAD-sized chunks (512 samples)
        self._chunk_buffer = np.concatenate([self._chunk_buffer, audio])

        # Process all complete 512-sample chunks
        result = None
        while len(self._chunk_buffer) >= VAD_CHUNK_SIZE:
            chunk = self._chunk_buffer[:VAD_CHUNK_SIZE]
            self._chunk_buffer = self._chunk_buffer[VAD_CHUNK_SIZE:]
            result = self._process_vad_chunk(chunk, now)
            if result is not None:
                return result

        return None

    def _process_vad_chunk(self, chunk: np.ndarray, now: float) -> Optional[np.ndarray]:
        """Process a single 512-sample chunk through Silero VAD."""
        prob = self._get_speech_prob(chunk)
        self._last_prob = prob
        is_speech = prob > self._speech_threshold

        if not self._is_recording:
            if is_speech:
                self._is_recording = True
                self._frames = [chunk.copy()]
                self._silence_start = None
                self._recording_start = now
                self._speech_frames = 1
                logger.debug(f"Speech start (prob={prob:.3f})")
            return None

        # Currently recording — accumulate audio
        self._frames.append(chunk.copy())

        if is_speech:
            self._speech_frames += 1
            self._silence_start = None
        else:
            if self._silence_start is None:
                self._silence_start = now
            elif now - self._silence_start >= self.silence_duration:
                # Silence gap met — finalize utterance
                self._is_recording = False
                audio_data = np.concatenate(self._frames)
                duration = len(audio_data) / SAMPLE_RATE
                speech_duration = self._speech_frames * (VAD_CHUNK_SIZE / SAMPLE_RATE)

                if speech_duration < self.min_speech_seconds:
                    logger.debug(f"Discarding short utterance ({speech_duration:.1f}s speech)")
                    self._frames = []
                    return None

                logger.info(f"Utterance: {duration:.1f}s total, {speech_duration:.1f}s speech")
                self._frames = []
                return audio_data

        # Max recording time safety
        if self._recording_start and now - self._recording_start >= self.max_recording_seconds:
            self._is_recording = False
            audio_data = np.concatenate(self._frames)
            logger.warning(f"Max recording time ({self.max_recording_seconds}s)")
            self._frames = []
            return audio_data

        return None

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @property
    def speech_probability(self) -> float:
        """Last speech probability from Silero (for widgets)."""
        return self._last_prob

    def reset(self) -> None:
        """Reset recorder state for next utterance."""
        self._is_recording = False
        self._frames = []
        self._silence_start = None
        self._recording_start = None
        self._speech_frames = 0
        self._chunk_buffer = np.array([], dtype=np.int16)
        # Reset VAD model state for clean start
        if self._vad_model is not None:
            self._vad_model.reset_states()

    @staticmethod
    def _compute_energy(audio: np.ndarray) -> float:
        """Compute RMS energy of audio block (normalized to 0-1)."""
        float_audio = audio.astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(float_audio ** 2)))


class MicrophoneStream:
    """Manages the microphone input stream via sounddevice."""

    def __init__(self, device: Optional[int] = None):
        self.device = device
        self._stream = None
        self._callbacks: list[Callable[[np.ndarray], None]] = []
        self._running = False

    def add_callback(self, callback: Callable[[np.ndarray], None]) -> None:
        self._callbacks.append(callback)

    def start(self) -> None:
        if self._running:
            return

        import sounddevice as sd

        self._running = True
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=BLOCK_SIZE,
            device=self.device,
            callback=self._audio_callback,
        )
        self._stream.start()
        logger.info(f"Microphone started (device={self.device or 'default'}, "
                    f"rate={SAMPLE_RATE}, block={BLOCK_DURATION_MS}ms)")

    def stop(self) -> None:
        if not self._running:
            return

        self._running = False
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        logger.info("Microphone stopped")

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        if status:
            logger.warning(f"Audio stream status: {status}")
        if not self._running:
            return

        audio = indata[:, 0].copy()
        for callback in self._callbacks:
            try:
                callback(audio)
            except Exception as e:
                logger.error(f"Audio callback error: {e}")

    @property
    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def list_devices() -> list[dict]:
        import sounddevice as sd
        devices = sd.query_devices()
        inputs = []
        for i, d in enumerate(devices):
            if d["max_input_channels"] > 0:
                inputs.append({
                    "index": i,
                    "name": d["name"],
                    "channels": d["max_input_channels"],
                    "sample_rate": d["default_samplerate"],
                })
        return inputs
