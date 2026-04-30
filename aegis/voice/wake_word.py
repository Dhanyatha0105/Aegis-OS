"""Wake word detection using openWakeWord.

Listens continuously for the trigger phrase ("Aegis" or configured word)
with minimal CPU usage. When detected, transitions the voice pipeline
from IDLE to LISTENING state.

Falls back to a simple energy-based detection if openWakeWord is not installed.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional

import numpy as np

from aegis.voice.audio import SAMPLE_RATE

logger = logging.getLogger("aegis.voice.wake_word")


class WakeWordDetector:
    """Detects a wake word in streaming audio.
    
    Uses openWakeWord if available, otherwise falls back to a 
    simple energy-threshold + keyword approach.
    """

    def __init__(
        self,
        wake_word: str = "alexa",  # closest built-in to "Aegis"
        threshold: float = 0.5,
        cooldown_seconds: float = 2.0,
    ):
        """Initialize wake word detection.
        
        Args:
            wake_word: Wake word model name (openWakeWord model ID)
            threshold: Detection confidence threshold (0-1)
            cooldown_seconds: Minimum time between detections
        """
        self.wake_word = wake_word
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self._last_detection = 0.0
        self._model = None
        self._use_oww = False
        self._on_detected: Optional[Callable[[], None]] = None

        self._try_load_openwakeword()

    def _try_load_openwakeword(self):
        """Try to load openWakeWord. Fall back gracefully if not available."""
        try:
            import openwakeword
            from openwakeword.model import Model

            self._model = Model(
                wakeword_models=[self.wake_word],
                inference_framework="onnx",
            )
            self._use_oww = True
            logger.info(f"openWakeWord loaded (model='{self.wake_word}', "
                       f"threshold={self.threshold})")
        except ImportError:
            logger.warning(
                "openWakeWord not installed. Using energy-based fallback. "
                "Install with: pip install openwakeword"
            )
            self._use_oww = False
        except Exception as e:
            logger.warning(f"openWakeWord failed to load: {e}. Using fallback.")
            self._use_oww = False

    def on_detected(self, callback: Callable[[], None]) -> None:
        """Register a callback for when the wake word is detected."""
        self._on_detected = callback

    def process_audio(self, audio: np.ndarray) -> bool:
        """Process an audio chunk and check for wake word.
        
        Args:
            audio: numpy int16 array at 16kHz
            
        Returns:
            True if wake word was detected
        """
        now = time.monotonic()

        # Cooldown: don't detect again too soon
        if now - self._last_detection < self.cooldown_seconds:
            return False

        if self._use_oww:
            return self._detect_oww(audio, now)
        else:
            return self._detect_energy(audio, now)

    def _detect_oww(self, audio: np.ndarray, now: float) -> bool:
        """Detect using openWakeWord model."""
        # openWakeWord expects int16 audio
        prediction = self._model.predict(audio)

        for model_name, score in prediction.items():
            if score >= self.threshold:
                self._last_detection = now
                logger.info(f"🎙️ Wake word detected! (model={model_name}, "
                          f"score={score:.3f})")
                if self._on_detected:
                    self._on_detected()
                return True

        return False

    def _detect_energy(self, audio: np.ndarray, now: float) -> bool:
        """Simple energy-based detection fallback.
        
        This is a basic approach: if audio energy exceeds a threshold,
        we treat it as a trigger. Much less accurate than proper wake word
        detection, but works without any additional dependencies.
        
        In practice, this means the system activates on any loud sound
        or speech. The user would rely on a push-to-talk button instead.
        """
        float_audio = audio.astype(np.float32) / 32768.0
        energy = float(np.sqrt(np.mean(float_audio ** 2)))

        # High threshold to avoid false triggers
        if energy > 0.06:
            self._last_detection = now
            logger.info(f"🎙️ Voice activity detected (energy={energy:.4f}) "
                       f"[fallback mode — install openwakeword for proper wake word]")
            if self._on_detected:
                self._on_detected()
            return True

        return False

    def reset(self) -> None:
        """Reset detection state."""
        self._last_detection = 0.0
        if self._use_oww and self._model:
            self._model.reset()

    def get_info(self) -> dict:
        """Return detector info."""
        return {
            "backend": "openwakeword" if self._use_oww else "energy_fallback",
            "wake_word": self.wake_word,
            "threshold": self.threshold,
        }
