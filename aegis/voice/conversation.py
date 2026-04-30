"""Voice Conversation Engine — the heart of the JARVIS experience.

Manages the full voice interaction lifecycle:
  IDLE → (wake word) → LISTENING → (silence) → PROCESSING → SPEAKING → LISTENING
                                                              ↑ barge-in ↑

Coordinates audio capture, wake word detection, STT, orchestrator,
TTS, and barge-in handling into a seamless conversation loop.
"""

from __future__ import annotations

import asyncio
import enum
import json
import logging
import subprocess
import time
from typing import Callable, Optional

import numpy as np

from aegis.voice.audio import (
    MicrophoneStream,
    AudioRecorder,
    AudioRingBuffer,
    SAMPLE_RATE,
)
from aegis.voice.wake_word import WakeWordDetector
from aegis.voice.stt import SpeechToText
from aegis.voice.tts import TTSBackend, create_tts_backend

logger = logging.getLogger("aegis.voice.conversation")


class VoiceState(enum.Enum):
    """Voice pipeline state machine."""
    IDLE = "idle"               # Listening only for wake word
    LISTENING = "listening"     # Recording user speech
    PROCESSING = "processing"  # STT + LLM thinking
    SPEAKING = "speaking"      # TTS playing response
    PAUSED = "paused"          # Voice disabled temporarily


class ConversationEngine:
    """Manages seamless voice conversation — like ChatGPT voice mode.
    
    Key features:
    - Dynamic noise calibration (auto-adjusts to environment)
    - Continuous conversation (no wake word between turns)
    - Barge-in support (interrupt AI speaking to talk)
    - Post-TTS cooldown (prevents self-triggering)
    """

    def __init__(
        self,
        orchestrator,
        wake_word: str = "alexa",
        stt_model: str = "tiny.en",
        tts_backend: str = "auto",
        tts_voice: Optional[str] = None,
        silence_duration: float = 1.5,
        confirmation_callback: Optional[Callable] = None,
    ):
        self.orchestrator = orchestrator
        self._state = VoiceState.PAUSED
        self._tts_cooldown_until = 0.0

        # Audio
        self._mic = MicrophoneStream()
        self._ring_buffer = AudioRingBuffer(max_seconds=30)
        self._recorder = AudioRecorder(
            silence_duration=silence_duration,
            max_recording_seconds=30,
        )

        # Barge-in state
        self._using_headphones = False   # Auto-detected on each speak turn
        self._bargein_buffer = np.array([], dtype=np.int16)  # 512-sample accumulator
        self._bargein_consecutive = 0    # Consecutive speech detections

        # Wake word
        self._wake_detector = WakeWordDetector(wake_word=wake_word)
        self._wake_detector.on_detected(self._on_wake_word)

        # STT
        self._stt = SpeechToText(model_size=stt_model)

        # TTS
        self._tts = create_tts_backend(backend=tts_backend, voice=tts_voice)

        # State
        self._task: Optional[asyncio.Task] = None
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None

        # Callbacks (CLI registers these for display)
        self._on_state_change: Optional[Callable[[VoiceState], None]] = None
        self._on_transcript: Optional[Callable[[str], None]] = None
        self._on_response: Optional[Callable[[str], None]] = None
        self._on_energy: Optional[Callable[[float, bool], None]] = None  # For widget

    # ── Public API ────────────────────────────────────────────────

    async def start(self) -> None:
        """Start the voice engine."""
        self._event_loop = asyncio.get_running_loop()
        self._set_state(VoiceState.IDLE)

        self._mic.add_callback(self._on_audio_block)
        self._mic.start()

        # Pre-load STT model in background
        asyncio.create_task(self._preload_stt())

        logger.info("🎙️ Voice engine started")

    async def stop(self) -> None:
        self._set_state(VoiceState.PAUSED)
        self._mic.stop()
        self._tts.cancel()
        if self._task and not self._task.done():
            self._task.cancel()
        logger.info("Voice engine stopped")

    def pause(self) -> None:
        """Pause voice (e.g., for Guardian prompts)."""
        self._set_state(VoiceState.PAUSED)
        self._tts.cancel()

    def resume(self) -> None:
        """Resume voice after pause."""
        self._set_state(VoiceState.IDLE)

    async def say(self, text: str) -> None:
        """Speak text through TTS."""
        self._set_state(VoiceState.SPEAKING)
        try:
            await self._tts.speak(self._clean_for_speech(text))
        finally:
            if self._state == VoiceState.SPEAKING:
                self._tts_cooldown_until = time.monotonic() + 0.8
                self._set_state(VoiceState.LISTENING)
                self._recorder.reset()

    def interrupt(self) -> None:
        """Public method to interrupt TTS (called from CLI on Enter key)."""
        if self._state == VoiceState.SPEAKING:
            self._handle_barge_in()

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state != VoiceState.PAUSED

    # ── Event Callbacks ───────────────────────────────────────────

    def on_state_change(self, callback: Callable[[VoiceState], None]) -> None:
        self._on_state_change = callback

    def on_transcript(self, callback: Callable[[str], None]) -> None:
        self._on_transcript = callback

    def on_response(self, callback: Callable[[str], None]) -> None:
        self._on_response = callback

    def on_energy(self, callback: Callable[[float, bool], None]) -> None:
        """Register energy callback for real-time visual feedback.
        callback(energy: float, is_speech: bool)
        """
        self._on_energy = callback

    # ── Internal: Audio Processing ────────────────────────────────

    def _on_audio_block(self, audio: np.ndarray) -> None:
        """Called by MicrophoneStream for each audio block (audio thread)."""
        self._ring_buffer.write(audio)

        # Ignore during TTS cooldown
        if time.monotonic() < self._tts_cooldown_until:
            return

        # Send speech probability for widget visualization
        if self._on_energy and self._state in (VoiceState.LISTENING, VoiceState.IDLE):
            energy = AudioRecorder._compute_energy(audio)
            is_speech = self._recorder.speech_probability > 0.5
            try:
                self._on_energy(energy, is_speech)
            except Exception:
                pass

        if self._state == VoiceState.IDLE:
            self._wake_detector.process_audio(audio)

        elif self._state == VoiceState.LISTENING:
            utterance = self._recorder.process_block(audio)
            if utterance is not None:
                if self._event_loop:
                    asyncio.run_coroutine_threadsafe(
                        self._process_utterance(utterance),
                        self._event_loop,
                    )

        elif self._state == VoiceState.SPEAKING:
            # Auto barge-in DISABLED — unreliable without hardware AEC.
            # Use the "Stop & Listen" button in the overlay or press Enter.
            return

    def _on_wake_word(self) -> None:
        """Called when wake word is detected."""
        if self._state != VoiceState.IDLE:
            return

        logger.info("🎙️ Wake word detected! Starting conversation...")
        self._set_state(VoiceState.LISTENING)
        self._recorder.reset()  # No calibration needed with Silero VAD

        if self._event_loop:
            asyncio.run_coroutine_threadsafe(
                self._play_activation(),
                self._event_loop,
            )

    # ── Internal: Processing Pipeline ─────────────────────────────

    async def _process_utterance(self, audio: np.ndarray) -> None:
        """Process: STT → Orchestrator → TTS → back to LISTENING."""
        self._set_state(VoiceState.PROCESSING)

        try:
            # Step 1: STT
            transcript = await self._stt.transcribe_async(audio)

            noise_words = {"", "you", "the", "a", "hmm", "uh", "um", ".",
                          "thank you.", "thanks.", "bye.", "okay."}
            if not transcript or transcript.strip().lower() in noise_words:
                logger.debug(f"Ignoring noise: '{transcript}'")
                self._set_state(VoiceState.LISTENING)
                self._recorder.reset()
                return

            logger.info(f"🗣️ \"{transcript}\"")
            if self._on_transcript:
                self._on_transcript(transcript)

            # Step 2: LLM
            response = await self.orchestrator.chat(transcript)

            if not response:
                self._set_state(VoiceState.LISTENING)
                self._recorder.reset()
                return

            logger.info(f"🤖 \"{response[:80]}\"")
            if self._on_response:
                self._on_response(response)

            # Step 3: TTS
            self._set_state(VoiceState.SPEAKING)
            await self._tts.speak(self._clean_for_speech(response))

        except Exception as e:
            logger.error(f"Voice error: {e}")
            try:
                await self._tts.speak("Sorry, I encountered an error.")
            except Exception:
                pass

        finally:
            # Post-TTS cooldown, then back to LISTENING (continuous conversation)
            self._tts_cooldown_until = time.monotonic() + 0.8
            if self._state != VoiceState.PAUSED:
                self._set_state(VoiceState.LISTENING)
                self._recorder.reset()

    def _handle_barge_in(self) -> None:
        """User interrupted AI speech — cancel TTS and listen."""
        if self._state == VoiceState.SPEAKING and self._tts.is_speaking:
            logger.info("⚡ Barge-in! Cancelling speech, listening...")
            self._tts.cancel()
            self._set_state(VoiceState.LISTENING)
            self._recorder.reset()

    @staticmethod
    def _detect_headphones() -> bool:
        """Detect if headphones/AirPods are connected (macOS).
        
        With headphones, the mic doesn't pick up TTS speaker output,
        so Silero VAD barge-in works perfectly. Without headphones,
        the mic picks up TTS echo and barge-in is unreliable.
        """
        try:
            result = subprocess.run(
                ["system_profiler", "SPAudioDataType", "-json"],
                capture_output=True, text=True, timeout=2,
            )
            data = json.loads(result.stdout)
            for section in data.get("SPAudioDataType", []):
                for device in section.get("_items", []):
                    is_output = device.get("coreaudio_default_audio_output_device") == "spaudio_yes"
                    if not is_output:
                        continue
                    name = device.get("_name", "").lower()
                    transport = device.get("coreaudio_device_transport", "").lower()
                    # Headphones: bluetooth, USB, or named headphones/airpods
                    if "bluetooth" in transport or "usb" in transport:
                        return True
                    if any(kw in name for kw in ["headphone", "airpod", "earpod",
                                                  "beats", "sony", "bose", "jabra"]):
                        return True
            return False
        except Exception:
            return False  # Assume speakers if detection fails

    async def _play_activation(self) -> None:
        """Play subtle activation sound."""
        try:
            import platform
            if platform.system() == "Darwin":
                proc = await asyncio.create_subprocess_exec(
                    "afplay", "/System/Library/Sounds/Tink.aiff",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
        except Exception:
            pass

    async def _preload_stt(self) -> None:
        """Pre-load Whisper in background."""
        try:
            await asyncio.sleep(2)
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._stt._load_model)
        except Exception as e:
            logger.warning(f"STT preload failed: {e}")

    # ── Helpers ───────────────────────────────────────────────────

    def _set_state(self, new_state: VoiceState) -> None:
        old = self._state
        self._state = new_state
        if old != new_state:
            logger.debug(f"Voice: {old.value} → {new_state.value}")
            if self._on_state_change:
                self._on_state_change(new_state)

    @staticmethod
    def _clean_for_speech(text: str) -> str:
        """Strip markdown for natural speech."""
        import re
        text = re.sub(r'```[\s\S]*?```', ' code block omitted ', text)
        text = re.sub(r'`([^`]+)`', r'\1', text)
        text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'\*{1,3}([^*]+)\*{1,3}', r'\1', text)
        text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
        text = re.sub(r'^\s*[-*]\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'\n{2,}', '. ', text)
        text = re.sub(r'\n', ' ', text)
        text = re.sub(r'\s{2,}', ' ', text)
        return text.strip()

    def get_info(self) -> dict:
        return {
            "state": self._state.value,
            "stt": self._stt.get_info(),
            "tts": self._tts.get_info(),
            "wake_word": self._wake_detector.get_info(),
            "noise_floor": self._recorder._noise_floor,
            "speech_threshold": self._recorder._speech_threshold,
        }
