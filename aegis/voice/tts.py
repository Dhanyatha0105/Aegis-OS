"""Text-to-Speech with pluggable backends.

Supports multiple TTS engines with a unified interface:
- macOS 'say' command (instant, free, built-in)
- Piper TTS (open-source neural TTS, natural voices)
- ElevenLabs (premium, requires API key — post-MVP)

All backends support async operation and cancellation.
"""

from __future__ import annotations

import asyncio
import logging
import platform
import shutil
from abc import ABC, abstractmethod
from typing import Optional

logger = logging.getLogger("aegis.voice.tts")


class TTSBackend(ABC):
    """Abstract base class for TTS backends."""

    @abstractmethod
    async def speak(self, text: str) -> None:
        """Speak the given text. Blocks until finished or cancelled."""
        ...

    @abstractmethod
    def cancel(self) -> None:
        """Cancel any currently playing speech immediately."""
        ...

    @property
    @abstractmethod
    def is_speaking(self) -> bool:
        """Whether the engine is currently speaking."""
        ...

    @abstractmethod
    def get_info(self) -> dict:
        """Return backend info."""
        ...


class MacOSSayBackend(TTSBackend):
    """macOS native 'say' command TTS.
    
    Pros: Instant startup, zero dependencies, decent quality.
    Cons: macOS only, limited voice customization.
    """

    def __init__(self, voice: Optional[str] = None, rate: int = 200):
        self.voice = voice  # e.g., "Samantha", "Alex", "Daniel"
        self.rate = rate
        self._process: Optional[asyncio.subprocess.Process] = None
        self._speaking = False

    async def speak(self, text: str) -> None:
        if not text.strip():
            return

        self._speaking = True
        try:
            cmd = ["say", "-r", str(self.rate)]
            if self.voice:
                cmd.extend(["-v", self.voice])
            cmd.append(text)

            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await self._process.wait()
        except asyncio.CancelledError:
            self.cancel()
        finally:
            self._speaking = False
            self._process = None

    def cancel(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.terminate()
            self._speaking = False
            logger.debug("TTS cancelled (macOS say)")

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def get_info(self) -> dict:
        return {"backend": "macos_say", "voice": self.voice, "rate": self.rate}

    @staticmethod
    async def list_voices() -> list[str]:
        """List available macOS voices."""
        proc = await asyncio.create_subprocess_exec(
            "say", "-v", "?",
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        voices = []
        for line in stdout.decode().strip().split("\n"):
            if line.strip():
                name = line.split()[0]
                voices.append(name)
        return voices


class PiperBackend(TTSBackend):
    """Piper TTS — open-source neural TTS with natural-sounding voices.
    
    Voices are ONNX models, downloaded automatically.
    Works on macOS, Linux, and Windows.
    
    Install: pip install piper-tts
    """

    def __init__(
        self,
        model: str = "en_US-lessac-medium",
        speaker_id: Optional[int] = None,
    ):
        self.model = model
        self.speaker_id = speaker_id
        self._process: Optional[asyncio.subprocess.Process] = None
        self._speaking = False

    async def speak(self, text: str) -> None:
        if not text.strip():
            return

        # Check if piper is available
        piper_cmd = shutil.which("piper") or shutil.which("piper-tts")
        if not piper_cmd:
            logger.warning("Piper TTS not found. Install with: pip install piper-tts")
            return

        self._speaking = True
        try:
            # Piper outputs raw audio, pipe to playback
            cmd = [piper_cmd, "--model", self.model, "--output-raw"]
            if self.speaker_id is not None:
                cmd.extend(["--speaker", str(self.speaker_id)])

            # Pipe: echo text | piper --output-raw | aplay/sox
            play_cmd = self._get_play_command()

            self._process = await asyncio.create_subprocess_shell(
                f'echo {_shell_escape(text)} | {piper_cmd} --model {self.model} '
                f'--output-raw | {play_cmd}',
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await self._process.wait()
        except asyncio.CancelledError:
            self.cancel()
        except Exception as e:
            logger.error(f"Piper TTS error: {e}")
        finally:
            self._speaking = False
            self._process = None

    def cancel(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.terminate()
            self._speaking = False
            logger.debug("TTS cancelled (Piper)")

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def get_info(self) -> dict:
        return {"backend": "piper", "model": self.model}

    @staticmethod
    def _get_play_command() -> str:
        """Get the right raw audio playback command for this platform."""
        system = platform.system()
        if system == "Darwin":
            # macOS: use sox or afplay
            if shutil.which("play"):  # sox
                return "play -r 22050 -e signed -b 16 -c 1 -t raw -"
            return "cat > /dev/null"  # Fallback: silent
        elif system == "Linux":
            if shutil.which("aplay"):
                return "aplay -r 22050 -f S16_LE -t raw -c 1 -"
            if shutil.which("play"):  # sox
                return "play -r 22050 -e signed -b 16 -c 1 -t raw -"
            return "cat > /dev/null"
        return "cat > /dev/null"


class EspeakBackend(TTSBackend):
    """espeak-ng fallback TTS — works everywhere, robotic but reliable."""

    def __init__(self, voice: str = "en", rate: int = 175):
        self.voice = voice
        self.rate = rate
        self._process: Optional[asyncio.subprocess.Process] = None
        self._speaking = False

    async def speak(self, text: str) -> None:
        if not text.strip():
            return

        espeak = shutil.which("espeak-ng") or shutil.which("espeak")
        if not espeak:
            logger.warning("espeak not found")
            return

        self._speaking = True
        try:
            self._process = await asyncio.create_subprocess_exec(
                espeak, "-v", self.voice, "-s", str(self.rate), text,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await self._process.wait()
        except asyncio.CancelledError:
            self.cancel()
        finally:
            self._speaking = False
            self._process = None

    def cancel(self) -> None:
        if self._process and self._process.returncode is None:
            self._process.terminate()
            self._speaking = False

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def get_info(self) -> dict:
        return {"backend": "espeak", "voice": self.voice, "rate": self.rate}


def create_tts_backend(
    backend: str = "auto",
    voice: Optional[str] = None,
    rate: int = 200,
) -> TTSBackend:
    """Create the best available TTS backend.
    
    Args:
        backend: 'auto', 'macos', 'piper', or 'espeak'
        voice: Voice name (backend-specific)
        rate: Speech rate in words per minute
    """
    system = platform.system()

    if backend == "auto":
        if system == "Darwin":
            logger.info("TTS: using macOS 'say' (native)")
            return MacOSSayBackend(voice=voice, rate=rate)
        elif shutil.which("piper") or shutil.which("piper-tts"):
            logger.info("TTS: using Piper (neural)")
            return PiperBackend(model=voice or "en_US-lessac-medium")
        elif shutil.which("espeak-ng") or shutil.which("espeak"):
            logger.info("TTS: using espeak (fallback)")
            return EspeakBackend(voice=voice or "en", rate=rate)
        else:
            logger.warning("No TTS backend found! Install espeak-ng or piper-tts.")
            return EspeakBackend()  # Will warn on use

    elif backend == "macos":
        return MacOSSayBackend(voice=voice, rate=rate)
    elif backend == "piper":
        return PiperBackend(model=voice or "en_US-lessac-medium")
    elif backend == "espeak":
        return EspeakBackend(voice=voice or "en", rate=rate)
    else:
        raise ValueError(f"Unknown TTS backend: {backend}")


def _shell_escape(text: str) -> str:
    """Escape text for safe shell embedding in single quotes."""
    return "'" + text.replace("'", "'\\''") + "'"
