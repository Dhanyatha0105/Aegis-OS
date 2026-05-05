# Platform Layer

Aegis abstracts OS-specific operations through platform modules in `aegis/platform/`.

---

## macOS (`macos.py`)

Uses AppleScript and native macOS commands for deep system integration.

### Capabilities

| Function | Implementation |
|----------|---------------|
| Launch app | `open -a "AppName"` |
| Quit app | AppleScript: `tell application "X" to quit` |
| List running apps | AppleScript: `name of every process` |
| Get frontmost app | AppleScript: `name of first process whose frontmost is true` |
| Set volume | AppleScript: `set volume output volume X` |
| Get volume | AppleScript: `output volume of (get volume settings)` |
| Toggle dark mode | AppleScript: toggle `dark mode` in System Events |
| Set brightness | `brightness` CLI tool |
| Take screenshot | `screencapture` command |
| Send notification | `osascript -e 'display notification'` |
| Send keystrokes | AppleScript: `keystroke` / `key code` |
| Get battery | `pmset -g batt` parsing |
| Open URL | `open "url"` |

### Dependencies (optional)

- `pyobjc-core` — Objective-C bridge
- `pyobjc-framework-Cocoa` — Cocoa framework access
- `pyobjc-framework-Accessibility` — Accessibility API
- `pyobjc-framework-ScriptingBridge` — App scripting

---

## Linux (`linux.py`)

Uses D-Bus, xdotool, and standard Linux commands.

### Capabilities

| Function | Implementation |
|----------|---------------|
| Launch app | `subprocess` / D-Bus activation |
| Quit app | `wmctrl` / `xdotool` |
| List running apps | `wmctrl -l` / `xdotool search` |
| Get frontmost app | `xdotool getactivewindow` |
| Set volume | `pactl` / `amixer` |
| Toggle dark mode | GNOME: `gsettings set org.gnome.desktop.interface color-scheme` |
| Set brightness | `/sys/class/backlight/` or `xrandr` |
| Take screenshot | `gnome-screenshot` / `scrot` / `maim` |
| Send notification | `notify-send` |
| Send keystrokes | `xdotool type` / `key` |
| Open URL | `xdg-open` |

### Dependencies (optional)

- `dbus-next` — Async D-Bus client
- System tools: `xdotool`, `wmctrl`, `pactl`, `notify-send`
