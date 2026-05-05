# Core Architecture

The `aegis/core/` package contains the central intelligence of Aegis.

---

## Orchestrator (`orchestrator.py`)

The Orchestrator is the brain — it routes user intent to agents, manages the conversation loop, and coordinates all components.

### Flow

```
User Message → Orchestrator.chat()
  ├── 1. Add message to conversation history
  ├── 2. Select relevant tools (token optimization)
  ├── 3. Send to LLM with tools
  ├── 4. If LLM requests tool calls:
  │     ├── Guardian.evaluate() → approve/deny
  │     ├── Execute tool → get result
  │     ├── Feed result back to LLM
  │     └── Repeat (max 15 iterations)
  ├── 5. Loop detection (prevent infinite loops)
  └── 6. Return final text response
```

### Key Methods

| Method | Description |
|--------|-------------|
| `chat(message)` | Main entry — processes user message, returns response |
| `_select_relevant_tools(message)` | Token optimization — selects 6-10 most relevant tools from 24+ available |
| `_trim_conversation()` | Keeps conversation within token budget, preserves tool call chains |
| `_build_system_prompt()` | Constructs system prompt with agent capabilities, memory context, and learned patterns |
| `reset_conversation()` | Clears history, keeps system prompt |
| `shutdown()` | Clean shutdown — saves memory, learning data |

### Smart Tool Selection

Instead of sending all 24+ tools (~2200 tokens) to the LLM, the orchestrator uses keyword matching to select only 6-10 relevant tools per message (~600-900 tokens). This saves ~60% of the token budget for actual conversation.

### Loop Detection

The `LoopDetector` tracks tool calls and detects three patterns:
1. **Direct repeat**: same tool+args called 3 times in a row
2. **Pattern repeat**: a sequence like A→B→A→B repeating
3. **Iteration limit**: more than 15 tool calls without resolution

When a loop is detected, the LLM receives a message to try a different approach.

---

## Guardian Security Layer (`guardian.py`)

Every action the AI wants to take passes through the Guardian first. It's the immune system of Aegis.

### Risk Levels

| Level | Behavior | Examples |
|-------|----------|----------|
| `SAFE` | Auto-approved | Read file, list directory, get system info |
| `LOW` | Auto-approved (configurable) | Launch app, search web, create file |
| `MEDIUM` | User confirmation required | Run shell command, modify file, install package |
| `HIGH` | User confirmation + snapshot | Delete file, sudo commands, system changes |
| `FORBIDDEN` | Always blocked | `rm -rf /`, `dd if=`, fork bombs |

### Features

- **Forbidden Pattern Detection**: Regex-based blocking of dangerous commands (`rm -rf /`, `mkfs`, `curl | bash`, etc.)
- **Risk Classification**: Analyzes action type, target path, and command content
- **Confirmation Prompts**: Interactive user approval for risky actions
- **Pre-action Snapshots**: Backs up files before modification (`~/.aegis/snapshots/`)
- **Audit Log**: Every action and verdict is logged with timestamps

### Configuration

```yaml
guardian:
  enabled: true
  auto_approve_safe: true
  auto_approve_low_risk: true
  snapshot_on_risky: true
  forbidden_patterns:
    - "rm -rf /"
    - "mkfs"
    - "dd if="
  require_confirmation_patterns:
    - "sudo *"
    - "rm *"
    - "kill *"
```

---

## LLM Providers (`llm.py`)

Aegis supports 5 LLM providers with automatic fallback:

### Provider Priority (auto mode)

```
1. CopilotProxyProvider    → Free via GitHub Copilot (recommended)
2. OpenAIProvider          → OPENAI_API_KEY env var
3. ClaudeProvider          → ANTHROPIC_API_KEY env var
4. GitHubModelsProvider    → GITHUB_TOKEN env var
5. OllamaProvider          → Local Ollama server
```

### CopilotProxyProvider (Native Auth)

Uses the same OAuth device flow as VS Code:
1. Request device code from GitHub
2. User authenticates in browser
3. Exchange for access token
4. Get Copilot session token (expires hourly, auto-refreshes)
5. Chat via `api.individual.githubcopilot.com` (64K-128K context)

Token is saved to `~/.aegis/copilot_token` for persistence.

### Data Classes

| Class | Purpose |
|-------|---------|
| `ToolCall` | A tool call requested by the LLM (id, name, arguments) |
| `LLMMessage` | A message in conversation (role, content, tool_calls) |
| `LLMResponse` | Response with content, tool calls, usage stats, model info |

---

## Memory System

### Basic Memory (`memory.py`)

- **Conversation History**: Saved as Markdown files in `~/.aegis/memory/conversations/`
- **Notes/Knowledge Base**: Searchable Markdown files in `~/.aegis/memory/notes/`
- **Semantic Search**: ChromaDB vector store with cosine similarity
- **User Preferences**: JSON key-value store at `~/.aegis/memory/preferences.json`

### Enhanced Memory (`enhanced_memory.py`)

SQLite-backed with zero external ML dependencies:

| Feature | Implementation |
|---------|---------------|
| Storage | SQLite (`~/.aegis/memory/enhanced.db`) |
| Search | Hybrid: TF-IDF similarity + keyword match + temporal decay |
| Types | `conversation`, `note`, `pattern`, `preference` |
| Decay | Older memories score lower (configurable per-day decay factor) |
| Context | Auto-injects relevant memories into system prompt |

---

## Learning Module (`learning.py`)

Adapts to user behavior over time:

- **Tool Usage Tracking**: Counts how often each tool is used
- **Time-of-Day Patterns**: Learns what tools you use at different hours
- **Sequence Detection**: Finds repeated tool sequences for automation suggestions
- **System Prompt Injection**: Adds learned patterns to help the LLM anticipate needs
- **Persistence**: Saved to `~/.aegis/learning.json`

---

## Configuration (`config.py`)

Pydantic-based configuration with YAML file support:

| Config Class | Fields |
|-------------|--------|
| `LLMConfig` | provider, model, api_key, ollama_host, fallback, temperature, max_tokens |
| `GuardianConfig` | enabled, mode, auto_approve levels, snapshot, forbidden/confirmation patterns |
| `VoiceConfig` | enabled, stt_model, tts_engine, wake_word, language |
| `AegisConfig` | llm, guardian, voice, enabled_agents, log_level, data_dir |

### Loading Priority

1. Explicit path (if provided)
2. `./aegis.yaml` (current directory)
3. `~/.aegis/config.yaml` (home directory)
4. Built-in defaults
5. Environment variable overrides applied last
