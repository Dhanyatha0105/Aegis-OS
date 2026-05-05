# User Interface

Aegis provides two UI layers: a rich terminal CLI and a web-based voice overlay widget.

---

## CLI (`cli.py`)

The main interactive interface built with [Rich](https://rich.readthedocs.io/).

### Features

- **Rich Markdown rendering** for AI responses
- **Syntax-highlighted code blocks** in responses
- **Spinner animations** during LLM processing
- **Voice state widget** showing listening/thinking/speaking status
- **Guardian confirmation prompts** with risk-level coloring
- **Command system** with `/quit`, `/voice`, `/reset`, `/config`, `/audit`, `/help`

### Voice Integration

When `/voice on` is activated:
1. Initializes `VoiceConversationEngine` with Silero VAD
2. Launches web-based desktop overlay widget
3. Registers callbacks for state changes, transcripts, and responses
4. Maps `VoiceState` → `OverlayState` for widget updates
5. Pauses voice during Guardian confirmation prompts
6. Stops everything on `/voice off` or `/quit`

### Entry Point (`cli_entry.py`)

```python
# aegis command → cli_entry.main()
@click.command()
@click.option("--config", type=click.Path())
@click.option("--voice/--no-voice", default=False)
@click.option("--debug/--no-debug", default=False)
def main(config, voice, debug):
    asyncio.run(interactive_loop())
```

---

## Web Overlay (`overlay.py`)

A browser-based voice status widget that opens when voice mode is activated.

### Architecture

```
┌─────────────┐     HTTP      ┌─────────────┐
│   Browser   │◀────────────▶│  HTTP Server │
│  (HTML/CSS/ │   /state     │  (port auto) │
│   JS page)  │   polling    │              │
└─────────────┘   200ms      └─────────────┘
```

### Visual Design

- **Animated orb** that changes color based on state:
  - 🟢 Green pulsing — Listening
  - 🟡 Amber spinning — Processing/Thinking
  - 🔵 Blue glowing — Speaking
  - ⚫ Gray dim — Idle
- **Live transcript display** ("You said: ...")
- **AI response display** (current response text)
- **State label** (LISTENING / THINKING / SPEAKING)
- **Dark glassmorphism design** with backdrop blur

### States

```python
class OverlayState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    ERROR = "error"
```

### API

The overlay exposes:

| Method | Description |
|--------|-------------|
| `start_background()` | Starts HTTP server on random port, opens browser |
| `stop()` | Shuts down HTTP server |
| `set_state(state)` | Update the visual state (listening/thinking/speaking) |
| `set_transcript(text)` | Update "You said" display |
| `set_response(text)` | Update AI response display |

### Endpoints

| Path | Response |
|------|----------|
| `GET /` | HTML page with animated widget |
| `GET /state` | JSON: `{"state": "listening", "transcript": "...", "response": "..."}` |
