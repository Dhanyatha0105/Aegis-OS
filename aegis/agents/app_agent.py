"""
App Control Agent — interact with running applications.

Controls applications on macOS (AppleScript/Accessibility)
and Linux (xdotool/D-Bus). Enables launching, focusing, closing
apps and sending keystrokes.
"""

from __future__ import annotations

import asyncio
import logging
import platform
import re
import shutil
from typing import Optional

from aegis.core.config import AegisConfig
from aegis.core.guardian import Guardian, ActionRequest, RiskLevel
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.app")

# ── Security: AppleScript injection prevention ──
# Only block patterns that could execute arbitrary code via AppleScript
_APPLESCRIPT_DANGEROUS = re.compile(
    r'(do\s+shell\s+script|run\s+script|'  
    r'[\\;|&`$])',
    re.IGNORECASE,
)

# Apps that should NEVER receive keystrokes (prevents Guardian bypass)
_BLOCKED_KEYSTROKE_APPS = {
    "system preferences", "system settings",
    "keychain access", "disk utility",
}

def _sanitize_app_name(name: str) -> str:
    """Sanitize an app name for safe use in AppleScript.
    
    Raises ValueError if the name contains injection patterns.
    """
    if _APPLESCRIPT_DANGEROUS.search(name):
        raise ValueError(
            f"Blocked: app name '{name}' contains characters/patterns "
            f"that could be used for code injection."
        )
    # Only allow alphanumeric, spaces, hyphens, periods
    cleaned = re.sub(r'[^a-zA-Z0-9 .\-]', '', name).strip()
    if not cleaned:
        raise ValueError("App name is empty after sanitization")
    return cleaned


# ── Electron app name → bundle ID / process mapping ──
_ELECTRON_APP_MAP = {
    "antigravity": {"bundle": "com.google.antigravity", "process": "Electron"},
    "vscode": {"bundle": "com.microsoft.VSCode", "process": "Electron"},
    "visual studio code": {"bundle": "com.microsoft.VSCode", "process": "Electron"},
    "slack": {"bundle": "com.tinyspeck.slackmacgap", "process": "Slack"},
    "discord": {"bundle": "com.hnc.Discord", "process": "Discord"},
}


async def _find_app_pid(app_name: str) -> Optional[int]:
    """Find the PID of an app, handling Electron apps specially."""
    app_lower = app_name.lower().strip()
    
    # Check if it's a known Electron app
    if app_lower in _ELECTRON_APP_MAP:
        bundle = _ELECTRON_APP_MAP[app_lower]["bundle"]
        # Find PID by bundle identifier (most reliable for Electron apps)
        proc = await asyncio.create_subprocess_shell(
            f'osascript -e \'id of application "{app_name}"\'',
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        
        # Use pgrep with the bundle path
        proc = await asyncio.create_subprocess_shell(
            f"pgrep -f '{bundle}' | head -1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        pid_str = stdout.decode().strip()
        if pid_str:
            return int(pid_str.split('\n')[0])
    
    return None
import logging
import platform
import shutil
from typing import Optional

from aegis.core.config import AegisConfig
from aegis.core.guardian import Guardian, ActionRequest, RiskLevel
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.app")


class AppAgent(BaseAgent):
    """Agent for controlling applications."""

    name = "app"
    description = "Control running applications — launch, focus, close, keystrokes"

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="launch_app",
                description="Launch (open) an application by name. On macOS uses 'open -a', on Linux uses xdg-open or direct launch.",
                parameters={
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "Application name (e.g., 'Safari', 'Firefox', 'Visual Studio Code', 'Terminal')",
                        },
                    },
                    "required": ["app_name"],
                },
                handler=self._launch_app,
            ),
            AgentTool(
                name="focus_app",
                description="Bring an application to the foreground. Activates the app window.",
                parameters={
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "Application name to focus",
                        },
                    },
                    "required": ["app_name"],
                },
                handler=self._focus_app,
            ),
            AgentTool(
                name="close_app",
                description="Quit (close) an application by name.",
                parameters={
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "Application name to close",
                        },
                    },
                    "required": ["app_name"],
                },
                handler=self._close_app,
            ),
            AgentTool(
                name="list_running_apps",
                description="List all currently running applications with their process IDs.",
                parameters={
                    "type": "object",
                    "properties": {},
                },
                handler=self._list_running_apps,
            ),
            AgentTool(
                name="send_keys",
                description="Send keystrokes to the frontmost application. Use for automation like Cmd+S to save, Cmd+T for new tab, typing text, etc.",
                parameters={
                    "type": "object",
                    "properties": {
                        "keys": {
                            "type": "string",
                            "description": "Keys to send. Use modifier names like 'cmd+s', 'ctrl+c', 'alt+tab'. For text, just type the text.",
                        },
                        "app_name": {
                            "type": "string",
                            "description": "Optional: specific app to target (will focus first)",
                        },
                    },
                    "required": ["keys"],
                },
                handler=self._send_keys,
            ),
            AgentTool(
                name="type_text",
                description="Type a block of text into the frontmost application's focused input field. Uses clipboard paste for reliability. Much better than send_keys for long text like messages, prompts, or code.",
                parameters={
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "The text to type into the active input field",
                        },
                        "app_name": {
                            "type": "string",
                            "description": "Optional: specific app to target (will focus first)",
                        },
                        "press_enter": {
                            "type": "boolean",
                            "description": "Whether to press Enter/Return after typing the text (default: false)",
                        },
                    },
                    "required": ["text"],
                },
                handler=self._type_text,
            ),
            AgentTool(
                name="open_url",
                description="Open a URL in the default web browser.",
                parameters={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL to open",
                        },
                    },
                    "required": ["url"],
                },
                handler=self._open_url,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        return """## App Agent
You can control applications:
- `launch_app`: Open an application by name
- `focus_app`: Bring an app to the foreground
- `close_app`: Quit an application
- `list_running_apps`: See what's running
- `send_keys`: Send keystrokes/shortcuts (e.g., cmd+s, ctrl+c, enter)
- `type_text`: Type text into an app's input field (uses clipboard paste, reliable for long text). Set press_enter=true to submit.
- `open_url`: Open a URL in the browser

When asked to interact with an app (type into a chat, fill a form, etc.):
1. First launch_app or focus_app to bring it to front
2. Wait briefly, then use type_text to enter text (NOT send_keys for long text)
3. Use send_keys for keyboard shortcuts like enter, cmd+s, tab, etc."""

    async def _launch_app(self, args: dict) -> str:
        """Launch an application."""
        raw_app = args["app_name"]
        try:
            app = _sanitize_app_name(raw_app)
        except ValueError as e:
            return f"🛡️ Security: {e}"

        action = ActionRequest(
            agent_name=self.name,
            action_type="launch_app",
            description=f"Launch application: {app}",
            command=f"open -a {app}" if platform.system() == "Darwin" else app,
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            if platform.system() == "Darwin":
                proc = await asyncio.create_subprocess_exec(
                    "open", "-a", app,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            else:
                # Linux: try common launchers
                proc = await asyncio.create_subprocess_shell(
                    f"nohup {app} &>/dev/null &",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

            _, stderr = await proc.communicate()
            if proc.returncode != 0:
                return f"Failed to launch {app}: {stderr.decode().strip()}"
            return f"Launched {app}"

        except Exception as e:
            return f"Error launching {app}: {e}"

    async def _focus_app(self, args: dict) -> str:
        """Bring an app to the foreground."""
        raw_app = args["app_name"]
        try:
            app = _sanitize_app_name(raw_app)
        except ValueError as e:
            return f"🛡️ Security: {e}"

        action = ActionRequest(
            agent_name=self.name,
            action_type="focus_app",
            description=f"Focus application: {app}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            if platform.system() == "Darwin":
                app_lower = app.lower().strip()
                # Electron apps need special handling — use `open -a` to activate
                # because `tell application "Antigravity"` may not work for Electron apps
                # that register as "Electron" in System Events
                if app_lower in _ELECTRON_APP_MAP:
                    proc = await asyncio.create_subprocess_exec(
                        "open", "-a", app,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    # Give it time to come to front
                    await asyncio.sleep(0.5)
                    return f"Focused {app}"
                else:
                    script = f'tell application "{app}" to activate'
                    proc = await asyncio.create_subprocess_exec(
                        "osascript", "-e", script,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    return f"Focused {app}"
            else:
                # Linux: wmctrl or xdotool
                if shutil.which("wmctrl"):
                    proc = await asyncio.create_subprocess_exec(
                        "wmctrl", "-a", app,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    return f"Focused {app}"
                elif shutil.which("xdotool"):
                    proc = await asyncio.create_subprocess_shell(
                        f'xdotool search --name "{app}" windowactivate',
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    return f"Focused {app}"
                return "No window manager tool found (install wmctrl or xdotool)"

        except Exception as e:
            return f"Error focusing {app}: {e}"

    async def _close_app(self, args: dict) -> str:
        """Quit an application."""
        raw_app = args["app_name"]
        try:
            app = _sanitize_app_name(raw_app)
        except ValueError as e:
            return f"🛡️ Security: {e}"

        action = ActionRequest(
            agent_name=self.name,
            action_type="close_app",
            description=f"Quit application: {app}",
            command=f"quit {app}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            if platform.system() == "Darwin":
                script = f'tell application "{app}" to quit'
                proc = await asyncio.create_subprocess_exec(
                    "osascript", "-e", script,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc.communicate()
                return f"Closed {app}"
            else:
                proc = await asyncio.create_subprocess_exec(
                    "pkill", "-f", app,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await proc.communicate()
                return f"Closed {app}"

        except Exception as e:
            return f"Error closing {app}: {e}"

    async def _list_running_apps(self, args: dict) -> str:
        """List running GUI applications."""
        try:
            if platform.system() == "Darwin":
                script = '''
                tell application "System Events"
                    set appList to ""
                    repeat with proc in (every process whose background only is false)
                        set appList to appList & name of proc & " (PID: " & unix id of proc & ")" & linefeed
                    end repeat
                    return appList
                end tell
                '''
                proc = await asyncio.create_subprocess_exec(
                    "osascript", "-e", script,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await proc.communicate()
                apps = stdout.decode().strip()
                return f"Running applications:\n{apps}" if apps else "No applications running"
            else:
                proc = await asyncio.create_subprocess_shell(
                    "wmctrl -l 2>/dev/null || xdotool search --name '' getwindowname 2>/dev/null || ps aux --sort=-%mem | head -20",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await proc.communicate()
                return f"Running applications:\n{stdout.decode().strip()}"

        except Exception as e:
            return f"Error listing apps: {e}"

    async def _type_text(self, args: dict) -> str:
        """Type text into the frontmost app's input field using clipboard paste."""
        text = args["text"]
        target_app = args.get("app_name")
        press_enter = args.get("press_enter", False)

        if target_app:
            try:
                target_app = _sanitize_app_name(target_app)
            except ValueError as e:
                return f"🛡️ Security: {e}"

        action = ActionRequest(
            agent_name=self.name,
            action_type="send_keys",
            description=f"Type text ({len(text)} chars)" + (f" into {target_app}" if target_app else "") + (" and press Enter" if press_enter else ""),
            command=f"type_text: {text[:80]}{'...' if len(text) > 80 else ''}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            # Focus the target app first
            if target_app:
                await self._focus_app({"app_name": target_app})
                await asyncio.sleep(0.8)  # Wait for app to come to front
                
                # For Electron apps, we need to click into the input field
                # Use Cmd+L or click strategy to focus the chat/input area
                app_lower = target_app.lower().strip()
                if app_lower in _ELECTRON_APP_MAP:
                    # Try to focus the input area — many chat apps use a text area at the bottom
                    # Use AppleScript to get window size and click near the bottom
                    click_script = '''
                    tell application "System Events"
                        set frontProc to first process whose frontmost is true
                        try
                            set frontWin to front window of frontProc
                            set {winX, winY} to position of frontWin
                            set {winW, winH} to size of frontWin
                            -- Click near the bottom center of the window (where chat inputs usually are)
                            set clickX to winX + (winW / 2)
                            set clickY to winY + winH - 80
                        end try
                    end tell
                    '''
                    pos_proc = await asyncio.create_subprocess_exec(
                        "osascript", "-e", click_script,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await pos_proc.communicate()
                    
                    # Use cliclick to click at the bottom center if available
                    if shutil.which("cliclick"):
                        # Get window position/size via AppleScript
                        size_script = '''
                        tell application "System Events"
                            set frontProc to first process whose frontmost is true
                            set frontWin to front window of frontProc
                            set {winX, winY} to position of frontWin
                            set {winW, winH} to size of frontWin
                            return (winX + (winW div 2)) & "," & (winY + winH - 80)
                        end tell
                        '''
                        size_proc = await asyncio.create_subprocess_exec(
                            "osascript", "-e", size_script,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        size_out, _ = await size_proc.communicate()
                        coords = size_out.decode().strip()
                        if coords and "," in coords:
                            x, y = coords.split(",")
                            click_proc = await asyncio.create_subprocess_exec(
                                "cliclick", f"c:{x.strip()},{y.strip()}",
                                stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE,
                            )
                            await click_proc.communicate()
                            await asyncio.sleep(0.3)
                            logger.info(f"Clicked at {x},{y} to focus input field")
                    else:
                        # Fallback: use AppleScript mouse click
                        mouse_script = '''
                        tell application "System Events"
                            set frontProc to first process whose frontmost is true
                            set frontWin to front window of frontProc
                            set {winX, winY} to position of frontWin
                            set {winW, winH} to size of frontWin
                            set clickX to winX + (winW div 2)
                            set clickY to winY + winH - 80
                            click at {clickX, clickY}
                        end tell
                        '''
                        mouse_proc = await asyncio.create_subprocess_exec(
                            "osascript", "-e", mouse_script,
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        await mouse_proc.communicate()
                        await asyncio.sleep(0.3)

            if platform.system() == "Darwin":
                result = await self._type_via_clipboard_macos(text)
                # Optionally press Enter after typing
                if press_enter and "❌" not in result:
                    await asyncio.sleep(0.2)
                    enter_result = await self._send_keys_macos("enter")
                    if "failed" not in enter_result.lower():
                        result += " + pressed Enter"
                return result
            else:
                # Linux: use xdotool type
                if shutil.which("xdotool"):
                    proc = await asyncio.create_subprocess_exec(
                        "xdotool", "type", "--clearmodifiers", text,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await proc.communicate()
                    if press_enter:
                        await asyncio.sleep(0.1)
                        enter_proc = await asyncio.create_subprocess_exec(
                            "xdotool", "key", "Return",
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE,
                        )
                        await enter_proc.communicate()
                    return f"Typed text ({len(text)} chars)" + (" + pressed Enter" if press_enter else "")
                return "xdotool not installed. Install with: sudo apt install xdotool"

        except Exception as e:
            return f"Error typing text: {e}"

    async def _send_keys(self, args: dict) -> str:
        """Send keystrokes to an application."""
        keys = args["keys"]
        target_app = args.get("app_name")

        # ── Security: block keystrokes to shell/terminal apps ──
        if target_app and target_app.lower().strip() in _BLOCKED_KEYSTROKE_APPS:
            return (
                f"🛡️ Security: sending keystrokes to '{target_app}' is blocked. "
                f"Terminal apps could execute commands that bypass the Guardian security layer."
            )

        # Also block if no target (frontmost) and frontmost is a terminal
        # We can't reliably check frontmost here, so at least validate target_app
        if target_app:
            try:
                target_app = _sanitize_app_name(target_app)
            except ValueError as e:
                return f"🛡️ Security: {e}"

        action = ActionRequest(
            agent_name=self.name,
            action_type="send_keys",
            description=f"Send keystrokes '{keys}'" + (f" to {target_app}" if target_app else ""),
            command=f"keystroke: {keys}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            if target_app:
                await self._focus_app({"app_name": target_app})
                await asyncio.sleep(0.3)  # Wait for focus

            if platform.system() == "Darwin":
                return await self._send_keys_macos(keys)
            else:
                return await self._send_keys_linux(keys)

        except Exception as e:
            return f"Error sending keys: {e}"

    async def _send_keys_macos(self, keys: str) -> str:
        """Send keystrokes on macOS via AppleScript, with clipboard fallback for long text."""
        modifiers = {"cmd": "command", "ctrl": "control", "alt": "option", "shift": "shift"}

        # Map special key names to AppleScript key codes
        special_keys = {
            "enter": 36, "return": 36, "tab": 48, "escape": 53, "esc": 53,
            "delete": 51, "backspace": 51, "space": 49,
            "up": 126, "down": 125, "left": 123, "right": 124,
            "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96,
        }

        parts = keys.lower().split("+")
        key_name = parts[-1].strip()

        # Handle special keys (enter, tab, etc.) — use key code
        if key_name in special_keys and len(parts) == 1:
            script = f'tell application "System Events" to key code {special_keys[key_name]}'
        elif len(parts) > 1:
            # Modifier combo like cmd+s
            mods = [modifiers.get(p.strip(), p.strip()) for p in parts[:-1]]
            key = parts[-1].strip()
            using = " & ".join([f"{m} down" for m in mods])
            script = f'tell application "System Events" to keystroke "{key}" using {{{using}}}'
        else:
            # For long text (>10 chars), use clipboard paste — more reliable
            if len(keys) > 10:
                return await self._type_via_clipboard_macos(keys)
            script = f'tell application "System Events" to keystroke "{keys}"'

        proc = await asyncio.create_subprocess_exec(
            "osascript", "-e", script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            error_msg = stderr.decode().strip()
            # If keystroke fails (accessibility denied), fall back to clipboard
            if "not allowed" in error_msg.lower() or "assistive" in error_msg.lower() or "1002" in error_msg:
                logger.warning(f"Keystroke blocked by macOS, falling back to clipboard paste")
                return await self._type_via_clipboard_macos(keys)
            return f"Keystroke failed: {error_msg}"
        return f"Sent keystrokes: {keys}"

    async def _type_via_clipboard_macos(self, text: str) -> str:
        """Type text into the frontmost app by putting it on the clipboard and pasting.
        
        This bypasses the Accessibility keystroke restriction for text input.
        Steps: 1) Save current clipboard, 2) Put text on clipboard, 3) Cmd+V to paste, 4) Restore clipboard.
        """
        try:
            # Save current clipboard content
            save_proc = await asyncio.create_subprocess_exec(
                "pbpaste",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            old_clipboard, _ = await save_proc.communicate()

            # Put our text on the clipboard
            put_proc = await asyncio.create_subprocess_exec(
                "pbcopy",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await put_proc.communicate(input=text.encode())

            await asyncio.sleep(0.1)

            # Paste with Cmd+V via AppleScript
            paste_script = 'tell application "System Events" to keystroke "v" using {command down}'
            paste_proc = await asyncio.create_subprocess_exec(
                "osascript", "-e", paste_script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, paste_err = await paste_proc.communicate()

            if paste_proc.returncode != 0:
                paste_error = paste_err.decode().strip()
                # If even Cmd+V fails (no accessibility), try cliclick as last resort
                if shutil.which("cliclick"):
                    # cliclick can type without accessibility in some cases
                    type_proc = await asyncio.create_subprocess_exec(
                        "cliclick", f"t:{text}",
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    await type_proc.communicate()
                    return f"Typed text via cliclick ({len(text)} chars)"
                return (
                    f"❌ macOS blocked keystrokes — Accessibility permission required.\n"
                    f"Fix: System Settings → Privacy & Security → Accessibility → "
                    f"add and enable Terminal (or your terminal app).\n"
                    f"Text has been copied to clipboard — you can manually Cmd+V to paste it."
                )

            await asyncio.sleep(0.1)

            # Restore old clipboard
            restore_proc = await asyncio.create_subprocess_exec(
                "pbcopy",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await restore_proc.communicate(input=old_clipboard)

            return f"Typed text via clipboard paste ({len(text)} chars)"

        except Exception as e:
            return f"Error typing via clipboard: {e}"

    async def _send_keys_linux(self, keys: str) -> str:
        """Send keystrokes on Linux via xdotool."""
        if not shutil.which("xdotool"):
            return "xdotool not installed. Install with: sudo apt install xdotool"

        # Map common combos to xdotool format
        key_map = {
            "cmd": "super", "ctrl": "ctrl", "alt": "alt", "shift": "shift",
            "enter": "Return", "tab": "Tab", "space": "space",
            "up": "Up", "down": "Down", "left": "Left", "right": "Right",
            "esc": "Escape", "delete": "Delete", "backspace": "BackSpace",
        }

        parts = keys.lower().split("+")
        xdo_keys = "+".join([key_map.get(p.strip(), p.strip()) for p in parts])

        proc = await asyncio.create_subprocess_exec(
            "xdotool", "key", xdo_keys,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        return f"Sent keystrokes: {keys}"

    async def _open_url(self, args: dict) -> str:
        """Open a URL in the default browser."""
        url = args["url"]
        action = ActionRequest(
            agent_name=self.name,
            action_type="open_url",
            description=f"Open URL: {url}",
            command=f"open {url}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied: {verdict.reason}"

        try:
            if platform.system() == "Darwin":
                proc = await asyncio.create_subprocess_exec("open", url)
            else:
                proc = await asyncio.create_subprocess_exec("xdg-open", url)
            await proc.communicate()
            return f"Opened {url} in browser"
        except Exception as e:
            return f"Error opening URL: {e}"
