"""Linux Platform Adapter — D-Bus, desktop control, notifications."""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Optional

logger = logging.getLogger("aegis.platform.linux")


async def _run(cmd: str) -> str:
    """Run a shell command and return output."""
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        error = stderr.decode().strip()
        if error:
            raise RuntimeError(error)
    return stdout.decode().strip()


# ── Application Control ───────────────────────────────────────────────

async def get_running_apps() -> list[str]:
    """Get list of running GUI application names using wmctrl or xdotool."""
    if shutil.which("wmctrl"):
        result = await _run("wmctrl -l")
        apps = set()
        for line in result.strip().split("\n"):
            parts = line.split(None, 4)
            if len(parts) >= 5:
                apps.add(parts[4])
        return list(apps)

    # Fallback: xdotool
    if shutil.which("xdotool"):
        result = await _run("xdotool search --onlyvisible --name '' getwindowname 2>/dev/null || true")
        return [name for name in result.strip().split("\n") if name.strip()]

    return []


async def activate_app(app_name: str) -> str:
    """Bring an application window to the foreground."""
    if shutil.which("wmctrl"):
        await _run(f"wmctrl -a '{app_name}'")
        return f"Activated {app_name}"

    if shutil.which("xdotool"):
        await _run(f"xdotool search --name '{app_name}' windowactivate")
        return f"Activated {app_name}"

    return "No window manager tool found (install wmctrl or xdotool)"


async def open_file(path: str) -> str:
    """Open a file with the default application."""
    await _run(f"xdg-open '{path}'")
    return f"Opened {path}"


async def open_url(url: str) -> str:
    """Open a URL in the default browser."""
    await _run(f"xdg-open '{url}'")
    return f"Opened {url}"


# ── Notifications ─────────────────────────────────────────────────────

async def send_notification(title: str, message: str, urgency: str = "normal") -> str:
    """Send a desktop notification using notify-send."""
    if not shutil.which("notify-send"):
        return "notify-send not found. Install libnotify-bin."

    await _run(f"notify-send -u {urgency} '{title}' '{message}'")
    return f"Notification sent: {title}"


# ── Clipboard ─────────────────────────────────────────────────────────

async def get_clipboard() -> str:
    """Get clipboard content (tries xclip then xsel)."""
    if shutil.which("xclip"):
        return await _run("xclip -selection clipboard -o")
    if shutil.which("xsel"):
        return await _run("xsel --clipboard --output")
    if shutil.which("wl-paste"):  # Wayland
        return await _run("wl-paste")
    return "No clipboard tool found (install xclip, xsel, or wl-clipboard)"


async def set_clipboard(content: str) -> str:
    """Set clipboard content."""
    if shutil.which("xclip"):
        proc = await asyncio.create_subprocess_exec(
            "xclip", "-selection", "clipboard",
            stdin=asyncio.subprocess.PIPE,
        )
        await proc.communicate(input=content.encode())
        return "Clipboard updated"
    if shutil.which("wl-copy"):  # Wayland
        proc = await asyncio.create_subprocess_exec(
            "wl-copy",
            stdin=asyncio.subprocess.PIPE,
        )
        await proc.communicate(input=content.encode())
        return "Clipboard updated"
    return "No clipboard tool found"


# ── Text-to-Speech ────────────────────────────────────────────────────

async def say(text: str, voice: Optional[str] = None, rate: int = 175) -> None:
    """Text-to-speech using espeak-ng or piper."""
    if shutil.which("espeak-ng"):
        cmd = f"espeak-ng -s {rate} '{text}'"
        if voice:
            cmd = f"espeak-ng -v {voice} -s {rate} '{text}'"
        await _run(cmd)
    elif shutil.which("espeak"):
        await _run(f"espeak -s {rate} '{text}'")
    else:
        logger.warning("No TTS engine found (install espeak-ng)")


# ── System Settings (GNOME) ──────────────────────────────────────────

async def get_setting(schema: str, key: str) -> str:
    """Get a GNOME setting via gsettings."""
    if not shutil.which("gsettings"):
        return "gsettings not found (GNOME not detected)"
    return await _run(f"gsettings get {schema} {key}")


async def set_setting(schema: str, key: str, value: str) -> str:
    """Set a GNOME setting via gsettings."""
    if not shutil.which("gsettings"):
        return "gsettings not found (GNOME not detected)"
    await _run(f"gsettings set {schema} {key} {value}")
    return f"Set {schema} {key} = {value}"


# ── Network ──────────────────────────────────────────────────────────

async def get_wifi_network() -> str:
    """Get the current Wi-Fi network name."""
    if shutil.which("nmcli"):
        result = await _run("nmcli -t -f active,ssid dev wifi | grep '^yes'")
        if result:
            return result.split(":")[1] if ":" in result else result
    if shutil.which("iwgetid"):
        return await _run("iwgetid -r")
    return "Unknown"


# ── Volume ────────────────────────────────────────────────────────────

async def set_volume(level: int) -> str:
    """Set system volume (0-100) using pactl or amixer."""
    level = max(0, min(100, level))
    if shutil.which("pactl"):
        await _run(f"pactl set-sink-volume @DEFAULT_SINK@ {level}%")
        return f"Volume set to {level}%"
    if shutil.which("amixer"):
        await _run(f"amixer set Master {level}%")
        return f"Volume set to {level}%"
    return "No audio control found (install pulseaudio or alsa-utils)"
