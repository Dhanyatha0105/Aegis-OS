# Configuration Reference

Complete reference for all Aegis configuration options.

---

## Config File Location

Aegis searches for configuration in this order:
1. Path passed via `--config` CLI flag
2. `./aegis.yaml` (current working directory)
3. `~/.aegis/config.yaml` (home directory)
4. Built-in defaults

---

## Full Configuration

```yaml
# ── LLM Provider ──────────────────────────────────
llm:
  # Provider: auto, copilot, openai, claude, github, ollama
  provider: auto
  
  # Model name (provider-specific)
  model: gpt-4o
  
  # API key (reads from env if not set)
  api_key: null
  
  # Ollama server URL
  ollama_host: http://localhost:11434
  
  # Fallback provider when primary fails
  fallback_provider: ollama
  fallback_model: llama3.2
  
  # Generation parameters
  temperature: 0.3
  max_tokens: 4096

# ── Guardian Security ─────────────────────────────
guardian:
  # Enable/disable the Guardian security layer
  enabled: true
  
  # Guardian mode: rule-based, llm, hybrid
  model: rule-based
  
  # Auto-approve actions by risk level
  auto_approve_safe: true
  auto_approve_low_risk: true
  
  # Take filesystem snapshot before risky operations
  snapshot_on_risky: true
  
  # Commands that are ALWAYS blocked
  forbidden_patterns:
    - "rm -rf /"
    - "rm -rf /*"
    - "mkfs"
    - "dd if="
    - ":(){:|:&};:"
    - "> /dev/sda"
    - "chmod -R 777 /"
    - "curl * | bash"
    - "wget * | bash"
  
  # Commands that require user confirmation
  require_confirmation_patterns:
    - "sudo *"
    - "rm *"
    - "kill *"
    - "killall *"
    - "shutdown"
    - "reboot"
    - "systemctl stop *"
    - "launchctl unload *"
    - "pip install *"
    - "brew install *"
    - "apt install *"

# ── Voice ─────────────────────────────────────────
voice:
  # Enable voice input/output
  enabled: false
  
  # Whisper model: tiny.en, base.en, small.en, medium.en, large
  stt_model: base.en
  
  # TTS engine: system (macOS say / espeak), piper
  tts_engine: system
  
  # Wake word phrase
  wake_word: hey aegis
  
  # Language code
  language: en

# ── Agents ────────────────────────────────────────
# Which agents to enable (all by default)
enabled_agents:
  - system        # System info, process management
  - file          # File operations
  - shell         # Shell command execution
  - web           # Web browsing and search
  - app           # Application management
  - automation    # Workflow automation

# ── General ───────────────────────────────────────
# Logging level: DEBUG, INFO, WARNING, ERROR
log_level: INFO

# Data directory (default: ~/.aegis)
data_dir: ""
```

---

## Environment Variables

| Variable | Overrides | Description |
|----------|-----------|-------------|
| `ANTHROPIC_API_KEY` | `llm.api_key` (when provider=claude) | Anthropic API key |
| `OPENAI_API_KEY` | `llm.api_key` (when provider=openai) | OpenAI API key |
| `GITHUB_TOKEN` | — | GitHub PAT for GitHub Models provider |
| `OLLAMA_HOST` | `llm.ollama_host` | Ollama server URL |
| `AEGIS_LOG_LEVEL` | `log_level` | Override logging level |

---

## CLI Options

```bash
aegis [OPTIONS]

Options:
  --config PATH       Path to configuration file
  --voice / --no-voice  Start with voice mode enabled
  --debug / --no-debug  Enable debug logging
  --help                Show help message
```

---

## Generating Default Config

```bash
python -c "from aegis.core.config import save_default_config; save_default_config()"
# Creates ~/.aegis/config.yaml with all defaults
```
