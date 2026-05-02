"""macOS Platform Adapter — AppleScript, Accessibility API, Spotlight, Notifications."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

logger = logging.getLogger("aegis.platform.macos")


async def run_applescript(script: str) -> str:
    """Execute an AppleScript and return the result."""
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        error = stderr.decode().strip()
        raise RuntimeError(f"AppleScript error: {error}")
    return stdout.decode().strip()


async def get_frontmost_app() -> str:
    """Get the name of the frontmost application."""
    return await run_applescript(
        'tell application "System Events" to get name of first application process whose frontmost is true'
    )


async def get_running_apps() -> list[str]:
    """Get list of running application names."""
    result = await run_applescript(
        'tell application "System Events" to get name of every application process whose background only is false'
    )
    return [app.strip() for app in result.split(",")]


async def activate_app(app_name: str) -> str:
    """Bring an application to the foreground."""
    return await run_applescript(f'tell application "{app_name}" to activate')


async def quit_app(app_name: str) -> str:
    """Quit an application gracefully."""
    return await run_applescript(f'tell application "{app_name}" to quit')


async def open_url(url: str) -> str:
    """Open a URL in the default browser."""
    return await run_applescript(f'open location "{url}"')


async def open_file(path: str) -> str:
    """Open a file with the default application."""
    proc = await asyncio.create_subprocess_exec(
        "open", path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to open {path}: {stderr.decode()}")
    return f"Opened {path}"


async def send_notification(title: str, message: str, sound: bool = True) -> str:
    """Send a macOS notification via osascript."""
    sound_part = ' sound name "default"' if sound else ""
    script = f'display notification "{message}" with title "{title}"{sound_part}'
    return await run_applescript(script)


async def spotlight_search(query: str, limit: int = 20) -> list[str]:
    """Search using Spotlight (mdfind)."""
    proc = await asyncio.create_subprocess_exec(
        "mdfind", query,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    results = stdout.decode().strip().split("\n")
    return [r for r in results if r.strip()][:limit]


async def get_clipboard() -> str:
    """Get the current clipboard content."""
    proc = await asyncio.create_subprocess_exec(
        "pbpaste",
        stdout=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    return stdout.decode()


async def set_clipboard(content: str) -> str:
    """Set the clipboard content."""
    proc = await asyncio.create_subprocess_exec(
        "pbcopy",
        stdin=asyncio.subprocess.PIPE,
    )
    await proc.communicate(input=content.encode())
    return "Clipboard updated"


async def say(text: str, voice: Optional[str] = None, rate: int = 200) -> None:
    """Text-to-speech using macOS 'say' command."""
    cmd = ["say", "-r", str(rate)]
    if voice:
        cmd.extend(["-v", voice])
    cmd.append(text)
    proc = await asyncio.create_subprocess_exec(*cmd)
    await proc.wait()


async def get_battery_info() -> dict:
    """Get battery information."""
    result = await run_applescript('''
        do shell script "pmset -g batt"
    ''')
    return {"raw": result}


async def set_volume(level: int) -> str:
    """Set system volume (0-100)."""
    level = max(0, min(100, level))
    # macOS volume is 0-7 in osascript
    mac_level = round(level * 7 / 100)
    return await run_applescript(f"set volume output volume {level}")


async def get_wifi_network() -> str:
    """Get the current Wi-Fi network name."""
    proc = await asyncio.create_subprocess_exec(
        "networksetup", "-getairportnetwork", "en0",
        stdout=asyncio.subprocess.PIPE,
    )
    stdout, _ = await proc.communicate()
    result = stdout.decode().strip()
    if ":" in result:
        return result.split(":")[1].strip()
    return result
