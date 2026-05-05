# Aegis Documentation

> **Aegis** — An AI layer that transforms your macOS or Linux machine into an intelligent operating system.

## Overview

Aegis is a local-first AI assistant that operates at the OS level. It can manage files, run shell commands, launch applications, browse the web, automate workflows, and hold natural voice conversations — all with a security-first approach through the Guardian layer.

### Architecture

```
┌────────────────────────────────────────────────┐
│                   User Input                   │
│         (CLI / Voice / Typed Command)          │
└────────────────────┬───────────────────────────┘
                     │
┌────────────────────▼───────────────────────────┐
│               Orchestrator                     │
│   Routes intent to agents, manages tool loop   │
│   Conversation management, token trimming      │
└──────┬─────────────┬───────────────┬───────────┘
       │             │               │
┌──────▼──────┐ ┌────▼────┐ ┌───────▼───────┐
│    Agents    │ │ Guardian│ │  LLM Provider │
│ system,file, │ │ Security│ │ Copilot/GPT/  │
│ shell,web,   │ │  Layer  │ │ Claude/Ollama │
│ app,automate │ │         │ │               │
└──────────────┘ └─────────┘ └───────────────┘
       │
┌──────▼──────────────────────────────────────┐
│              OS Platform Layer               │
│     macOS (AppleScript) / Linux (dbus)       │
└──────────────────────────────────────────────┘
```

### Package Structure

| Package | Description | Docs |
|---------|-------------|------|
| `aegis/core/` | Orchestrator, Guardian, LLM, Memory, Config | [Core Architecture](core.md) |
| `aegis/agents/` | System, File, Shell, Web, App, Automation agents | [Agents](agents.md) |
| `aegis/voice/` | Silero VAD, Whisper STT, TTS, Wake Word | [Voice Pipeline](voice.md) |
| `aegis/ui/` | CLI interface, Web-based voice overlay | [User Interface](ui.md) |
| `aegis/platform/` | macOS and Linux OS integration | [Platform Layer](platform.md) |
| `aegis/skills/` | Extensible shell-based skill system | [Skills System](skills.md) |
| `aegis/integrations/` | GitHub Copilot native auth | [Integrations](integrations.md) |
| `aegis/core/config.py` | YAML-based configuration | [Configuration](configuration.md) |

---

## Quick Start

### Installation

```bash
# Clone and install
git clone https://github.com/Dhanyatha0105/aegis.git
cd aegis
python -m venv .venv
source .venv/bin/activate
pip install -e ".[all]"
```

### First Run

```bash
aegis
```

On first run, Aegis will:
1. Auto-detect the best LLM provider (Copilot → OpenAI → Claude → Ollama)
2. If using Copilot, initiate GitHub device-flow authentication
3. Create `~/.aegis/` for data, memory, logs, and snapshots
4. Launch the interactive CLI

### Commands

| Command | Description |
|---------|-------------|
| `/quit` | Exit Aegis |
| `/reset` | Clear conversation history |
| `/voice on` | Enable voice mode with Silero VAD |
| `/voice off` | Disable voice mode |
| `/voice status` | Show voice engine status |
| `/config` | Show current configuration |
| `/audit` | View Guardian audit log |
| `/help` | Show all commands |

### Voice Mode

```bash
aegis
> /voice on
# Speak naturally — Aegis listens, thinks, and speaks back
# Barge-in anytime by speaking while Aegis is talking
# Type /voice off to stop
```

---

## Key Features

### 🛡️ Guardian Security Layer
Every action passes through the Guardian before execution. [→ Details](core.md#guardian-security-layer)

### 🧠 Multi-Provider LLM
Supports Copilot (free), OpenAI, Claude, GitHub Models, and Ollama. [→ Details](core.md#llm-providers)

### 🎤 ChatGPT-Style Voice
Silero VAD neural speech detection, Whisper STT, macOS TTS. [→ Details](voice.md)

### 🤖 6 Specialized Agents
System, File, Shell, Web, App, Automation — each with OS-level tools. [→ Details](agents.md)

### 📚 Persistent Memory
SQLite-backed with TF-IDF search, conversation history, and learned patterns. [→ Details](core.md#memory-system)

### 🔧 Extensible Skills
Drop-in shell scripts that the AI can discover and use. [→ Details](skills.md)

---

## Configuration

Aegis uses YAML configuration at `~/.aegis/config.yaml`:

```yaml
llm:
  provider: auto          # auto, copilot, openai, claude, ollama
  model: gpt-4o
  temperature: 0.3

guardian:
  enabled: true
  auto_approve_safe: true
  auto_approve_low_risk: true
  snapshot_on_risky: true

voice:
  enabled: false
  stt_model: base.en
  wake_word: hey aegis

enabled_agents:
  - system
  - file
  - shell
  - web
  - app
  - automation

log_level: INFO
```

Environment variables override config: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN`, `OLLAMA_HOST`, `AEGIS_LOG_LEVEL`.

---

## Data Directory

All data is stored in `~/.aegis/` with `chmod 700` permissions:

```
~/.aegis/
├── config.yaml          # Configuration
├── copilot_token        # GitHub Copilot auth token
├── learning.json        # User behavior patterns
├── logs/
│   └── aegis.log        # Application logs
├── memory/
│   ├── conversations/   # Saved conversations (Markdown)
│   ├── notes/           # Knowledge base (Markdown)
│   ├── chroma/          # ChromaDB vector store
│   └── enhanced.db      # SQLite enhanced memory
└── snapshots/           # File backups before risky operations
```

---

## Dependencies

### Core
- `anthropic`, `openai` — LLM API clients
- `rich` — Terminal formatting
- `click` — CLI framework
- `pyyaml`, `pydantic` — Configuration
- `chromadb` — Vector search

### Voice (optional)
- `openai-whisper` or `faster-whisper` — Speech-to-text
- `torch`, `torchaudio` — Silero VAD model
- `sounddevice` — Microphone capture
- `numpy` — Audio processing

### Platform (optional)
- `pyobjc-*` — macOS native integration
- `dbus-next` — Linux D-Bus integration
