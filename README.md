# 🛡️ Aegis — AI Operating System Layer

> **Your OS, supercharged with AI.** Aegis is a JARVIS-like AI assistant that deeply integrates with macOS, powered by GitHub Copilot (free with GitHub account) with 64K–128K context windows.

---

## ✨ What Makes Aegis Different

Most AI assistants are chatbots. Aegis is an **OS layer** — it sees your system, controls your apps, runs commands, manages files, and talks to you in real-time voice. Every action goes through a built-in security supervisor so nothing dangerous happens without your approval.

---

## 🚀 Quick Start

```bash
# Install
pip install -e ".[voice]"

# Launch
aegis

# First launch: it'll show a code and a URL — authorize in 30 seconds
# All subsequent launches are instant (token cached)
```

On first launch, Aegis authenticates with GitHub Copilot:
```
🔐 GitHub Copilot Authentication Required
  1. Go to: https://github.com/login/device
  2. Enter code: XXXX-XXXX
  ✅ Authorized! Copilot access granted.
```

---

## 🧠 What Aegis Can Do

| Capability | Details |
|-----------|---------|
| 🔍 **File Management** | Search, read, write, organize files via Spotlight |
| 📊 **System Monitoring** | CPU, RAM, disk, battery, processes — all in real-time |
| 💻 **Shell Execution** | Run commands with AI safety review before execution |
| 🍎 **App Control** | Launch, close, and automate macOS apps via AppleScript |
| 🌐 **Web Access** | Search the web and read content from URLs |
| 🎤 **Voice Control** | Talk to Aegis with Whisper STT + native TTS (no API needed) |
| 🔔 **Notifications** | Send alerts, manage clipboard, control volume |
| 🧩 **Skill System** | Run pre-built automation workflows |
| 🔗 **MCP Integration** | Connect to any Model Context Protocol server |
| 🧠 **Persistent Memory** | Remembers context across conversations |

---

## 🛡️ The Guardian — Built-in Security

Every single action Aegis takes passes through an AI security supervisor:

```
You → Doer AI → 🛡️ Guardian AI → Execute (or Block)
```

| Risk Level | Example | Behavior |
|-----------|---------|----------|
| 🟢 Safe | Read a file | Auto-approved |
| 🟡 Low | Create a file | Auto-approved + logged |
| 🟠 Medium | Install a package | Asks you first |
| 🔴 High | Delete files | Requires confirmation + snapshot |
| ⛔ Forbidden | `rm -rf /` | Hard blocked, no override possible |

---

## 🎤 Voice Control

```bash
/voice on       # Start voice mode
/voice off      # Stop
/voice status   # Check status
```

Voice pipeline:
- **Wake word** → Alexa-compatible local detection (no cloud)
- **STT** → OpenAI Whisper (`base.en`, runs locally, very fast)
- **TTS** → macOS native `say` command (instant, no API)
- **Barge-in** → Speak to interrupt when using headphones, Enter key on speakers

> **Note on barge-in:** This is a fundamentally hard problem. When using built-in speakers, the mic picks up the TTS audio at full Silero VAD confidence (prob=1.00 — proven by logging). Hardware AEC is required for reliable mic-based barge-in, which is what ChatGPT/Siri use at the OS level. With headphones/AirPods, barge-in works perfectly via Silero VAD since the mic is isolated.

---

## 🔌 LLM Providers

Aegis tries providers in this order (fully configurable):

| Provider | Context | Setup |
|----------|---------|-------|
| **GitHub Copilot** (default) | 64K–128K | Free GitHub account with Copilot |
| GitHub Models API | 8K | `GITHUB_TOKEN` env var |
| OpenAI | 128K | `OPENAI_API_KEY` |
| Anthropic Claude | 200K | `ANTHROPIC_API_KEY` |
| Ollama | Varies | Local Ollama server |

---

## ⚙️ Configuration

```yaml
# ~/.aegis/config.yaml
llm:
  provider: auto       # auto → tries copilot first
  model: gpt-4o

guardian:
  enabled: true
  auto_approve_safe: true
  auto_approve_low_risk: true

voice:
  enabled: false
  stt_model: base.en   # tiny.en / base.en / small.en
  wake_word: alexa

enabled_agents:
  - system
  - file
  - shell
  - web
  - app
  - automation
```

---

## 🏗️ Architecture

```
aegis/
├── core/
│   ├── orchestrator.py     # Central agent loop (context-aware)
│   ├── guardian.py         # 🛡️ Security supervisor
│   ├── llm.py              # Pluggable LLM backends
│   ├── memory.py           # Persistent conversation memory
│   └── learning.py         # Adaptive learning from usage
├── agents/
│   ├── system_agent.py     # CPU, RAM, disk, battery, processes
│   ├── file_agent.py       # File search, read, write, Spotlight
│   ├── shell_agent.py      # Shell with Guardian safety
│   ├── web_agent.py        # Web search & content reading
│   ├── app_agent.py        # App control via AppleScript
│   └── automation_agent.py # Workflow automation & scheduling
├── voice/
│   ├── conversation.py     # Voice state machine + barge-in
│   ├── audio.py            # Mic capture + Silero VAD
│   ├── stt.py              # Whisper speech-to-text
│   ├── tts.py              # TTS backends (say / Piper / espeak)
│   └── wake_word.py        # Local wake word detection
├── ui/
│   ├── cli.py              # Rich terminal interface
│   └── overlay.py          # Desktop overlay widget
├── platform/
│   ├── macos.py            # AppleScript, Spotlight, CoreAudio
│   └── linux.py            # D-Bus, wmctrl, notify-send
├── integrations/
│   └── mcp.py              # MCP server support
└── docs/                   # Full in-depth documentation
    ├── README.md            # Documentation index
    ├── core.md              # Core architecture deep-dive
    ├── agents.md            # Agent system reference
    ├── voice.md             # Voice pipeline internals
    ├── ui.md                # UI components
    ├── platform.md          # Platform integration
    ├── skills.md            # Skill system
    ├── integrations.md      # External integrations
    └── configuration.md     # Full config reference
```

---

## 🔐 How GitHub Copilot Auth Works

Aegis uses the same OAuth device flow as VS Code:

1. Client ID `Iv1.b507a08c87ecfe98` (VS Code Copilot Chat)
2. Device code → user authorizes at `github.com/login/device`
3. Token saved to `~/.aegis/copilot_token.json` (mode 600)
4. Per-request: token exchanged via `copilot_internal/v2/token`
5. Requests sent to `api.individual.githubcopilot.com`

**Requirements:** GitHub account + Copilot access (Free tier included for individuals).

---

## 📚 Documentation

Full in-depth docs in [`docs/`](docs/README.md):
- [Core Architecture](docs/core.md)
- [Agent System](docs/agents.md)
- [Voice Pipeline](docs/voice.md)
- [UI & Overlay](docs/ui.md)
- [Configuration Reference](docs/configuration.md)
- [Skills](docs/skills.md)
- [Integrations](docs/integrations.md)
- [Platform Support](docs/platform.md)

---

## License

MIT
