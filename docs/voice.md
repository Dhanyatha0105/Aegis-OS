# Voice Pipeline

Aegis features a ChatGPT-style voice conversation system with neural speech detection, real-time transcription, and text-to-speech output.

---

## Architecture

```
┌──────────────┐    ┌──────────────┐    ┌──────────────┐
│  Microphone  │───▶│  Silero VAD  │───▶│  Whisper STT │
│  (16kHz mono)│    │  (32ms chunks│    │  (base.en)   │
│              │    │   prob 0-1)  │    │              │
└──────────────┘    └──────────────┘    └──────┬───────┘
                                               │
┌──────────────┐    ┌──────────────┐    ┌──────▼───────┐
│   Speaker    │◀───│  macOS TTS   │◀───│ Orchestrator │
│  (say cmd)   │    │  ("say" CLI) │    │   .chat()    │
└──────────────┘    └──────────────┘    └──────────────┘
```

---

## Components

### Audio Capture (`audio.py`)

#### MicrophoneStream
- Uses `sounddevice` for cross-platform audio capture
- 16kHz sample rate, mono, 16-bit (Whisper format)
- 30ms blocks (480 samples)
- Thread-safe callbacks for audio processing

#### AudioRingBuffer
- Thread-safe ring buffer (up to 30 seconds)
- Used for pre-roll audio and continuous buffering

#### AudioRecorder (Silero VAD)
- **Neural speech detection** — no calibration, no hardcoded thresholds
- Loads Silero VAD model (PyTorch, <1ms per chunk)
- Processes 512-sample chunks (32ms at 16kHz)
- Speech probability output: 0.0 (silence) → 1.0 (speech)
- Speech starts: probability > 0.5
- Utterance ends: 700ms of silence (< 0.5 probability)
- Max recording: 30 seconds safety limit
- Min speech: 0.3 seconds (rejects noise bursts)
- Falls back to energy-based detection if Silero unavailable

### Speech-to-Text (`stt.py`)

- Uses OpenAI Whisper (`base.en` model by default)
- Lazy loading — model loads on first use (~0.4s)
- Async wrapper via `run_in_executor`
- Supports `tiny.en`, `base.en`, `small.en`, `medium.en`, `large`
- Outputs clean transcript text

### Text-to-Speech (`tts.py`)

- **macOS**: Native `say` command (zero dependencies)
- **Linux**: `espeak` or `piper` (neural TTS)
- Non-blocking async execution
- `cancel()` method for barge-in interruption
- `is_speaking` property for state tracking

### Wake Word Detection (`wake_word.py`)

- **With openwakeword**: Neural wake word detection ("hey aegis")
- **Fallback**: Energy-based voice activity detection (any loud sound activates)
- Configurable wake word phrase
- Audio buffer for pre-speech capture

### Conversation Engine (`conversation.py`)

The `VoiceConversationEngine` manages the full voice interaction state machine:

```
      ┌────────────────────────────────────┐
      │                                    │
      ▼                                    │
   ┌──────┐    wake    ┌───────────┐       │
   │ IDLE │──────────▶│ LISTENING │       │
   └──────┘   word     └─────┬─────┘       │
                              │ speech      │
                              │ detected    │
                        ┌─────▼──────┐      │
                        │ PROCESSING │      │
                        │ (STT→LLM)  │      │
                        └─────┬──────┘      │
                              │ response    │
                        ┌─────▼──────┐      │
                        │  SPEAKING  │──────┘
                        │   (TTS)    │ cooldown + reset
                        └────────────┘
```

#### Barge-in

While the AI is speaking, if Silero detects speech with probability > 0.7, the TTS is cancelled and the engine transitions to LISTENING. This provides natural conversation interruption.

#### Post-TTS Flow

After TTS finishes speaking:
1. 0.8s cooldown (ignore mic input from TTS echo)
2. Recorder reset (clear state, reset VAD model)
3. Transition to LISTENING (immediate, no calibration)

---

## State Callbacks

The conversation engine provides callbacks for UI updates:

```python
engine.on_state_change(callback)   # VoiceState changes
engine.on_transcript(callback)     # User speech text
engine.on_response(callback)       # AI response text
engine.on_energy(callback)         # Real-time audio energy
```

These are used by both the CLI widget and the web overlay.

---

## Configuration

```yaml
voice:
  enabled: false          # Toggle voice on/off
  stt_model: base.en      # Whisper model size
  tts_engine: system      # TTS backend (system/piper)
  wake_word: hey aegis    # Wake word phrase
  language: en            # Language code
```

---

## Dependencies

| Package | Purpose | Required |
|---------|---------|----------|
| `torch` | Silero VAD model | Yes (for voice) |
| `torchaudio` | Audio tensor support | Yes (for voice) |
| `openai-whisper` | Speech-to-text | Yes (for voice) |
| `sounddevice` | Microphone capture | Yes (for voice) |
| `numpy` | Audio array processing | Yes (for voice) |
| `openwakeword` | Neural wake word | Optional (fallback to energy) |
