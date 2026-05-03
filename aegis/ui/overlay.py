"""Desktop Overlay — voice state widget.

NOTE: Tkinter crashes on macOS with Python 3.14 due to NSWindow
main-thread requirement. Using a lightweight web-based widget instead.
Falls back gracefully if unavailable.
"""

from __future__ import annotations

import http.server
import json
import logging
import subprocess
import sys
import threading
import webbrowser
from enum import Enum
from pathlib import Path
from typing import Optional

logger = logging.getLogger("aegis.ui.overlay")


class OverlayState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    ERROR = "error"


# Current state (shared with HTTP handler)
_current_state = {"state": "idle", "transcript": "", "response": ""}
_state_lock = threading.Lock()
_interrupt_callback: Optional[callable] = None


class _StateHandler(http.server.BaseHTTPRequestHandler):
    """Tiny HTTP handler that serves the widget HTML and state JSON."""

    def do_GET(self):
        if self.path == "/state":
            with _state_lock:
                data = json.dumps(_current_state)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.write(data.encode())
        elif self.path == "/" or self.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_WIDGET_HTML.encode())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/interrupt":
            global _interrupt_callback
            if _interrupt_callback:
                try:
                    _interrupt_callback()
                except Exception:
                    pass
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')
        else:
            self.send_response(404)
            self.end_headers()

    def write(self, data):
        self.wfile.write(data)

    def log_message(self, *args):
        pass  # Silence logs


class DesktopOverlay:
    """Web-based voice widget — opens in a small browser tab."""

    def __init__(self):
        self._server: Optional[http.server.HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._port = 0

    def start_background(self):
        """Start HTTP server and open widget in browser."""
        try:
            self._server = http.server.HTTPServer(("127.0.0.1", 0), _StateHandler)
            self._port = self._server.server_address[1]
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            url = f"http://127.0.0.1:{self._port}"
            webbrowser.open(url)
            logger.info(f"Voice widget at {url}")
            return True
        except Exception as e:
            logger.warning(f"Widget failed: {e}")
            return False

    def stop(self):
        global _interrupt_callback
        _interrupt_callback = None
        if self._server:
            self._server.shutdown()
            self._server = None

    def set_interrupt_callback(self, callback: callable):
        """Register a callback invoked when the Stop button is pressed."""
        global _interrupt_callback
        _interrupt_callback = callback

    def set_state(self, state: OverlayState, text: str = ""):
        with _state_lock:
            _current_state["state"] = state.value

    def set_transcript(self, text: str):
        with _state_lock:
            _current_state["transcript"] = text

    def set_response(self, text: str):
        with _state_lock:
            _current_state["response"] = text


def create_overlay() -> Optional[DesktopOverlay]:
    """Create the web-based voice widget."""
    return DesktopOverlay()


# ── Inline HTML widget ──────────────────────────────────────────

_WIDGET_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>🛡️ Aegis Voice</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: -apple-system, 'SF Pro Display', 'Segoe UI', sans-serif;
    background: #0a0a1a;
    color: #fff;
    display: flex;
    justify-content: center;
    align-items: center;
    height: 100vh;
    overflow: hidden;
  }
  .widget {
    text-align: center;
    padding: 40px;
    transition: all 0.5s ease;
  }
  .orb-container {
    position: relative;
    width: 120px;
    height: 120px;
    margin: 0 auto 24px;
  }
  .orb-glow {
    position: absolute;
    inset: -15px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(100,100,200,0.2) 0%, transparent 70%);
    animation: breathe 3s ease-in-out infinite;
    transition: all 0.5s ease;
  }
  .orb {
    width: 120px;
    height: 120px;
    border-radius: 50%;
    background: linear-gradient(135deg, #3a3a5a, #2a2a4a);
    box-shadow: 0 0 30px rgba(100,100,200,0.15), inset 0 -3px 6px rgba(0,0,0,0.3);
    position: relative;
    transition: all 0.5s ease;
  }
  .orb::after {
    content: '';
    position: absolute;
    top: 15%;
    left: 20%;
    width: 35%;
    height: 25%;
    border-radius: 50%;
    background: rgba(255,255,255,0.08);
  }
  .label {
    font-size: 20px;
    font-weight: 600;
    margin-bottom: 8px;
    transition: color 0.5s ease;
    color: #8888aa;
  }
  .subtitle {
    font-size: 14px;
    color: #666;
    max-width: 300px;
    margin: 0 auto;
    line-height: 1.4;
    min-height: 40px;
    transition: color 0.5s ease;
  }
  .brand {
    margin-top: 20px;
    font-size: 11px;
    color: #333;
  }

  /* States */
  .listening .orb {
    background: linear-gradient(135deg, #22c55e, #16a34a);
    box-shadow: 0 0 40px rgba(34,197,94,0.3), inset 0 -3px 6px rgba(0,0,0,0.2);
  }
  .listening .orb-glow {
    background: radial-gradient(circle, rgba(34,197,94,0.3) 0%, transparent 70%);
    animation: pulse-green 1.5s ease-in-out infinite;
  }
  .listening .label { color: #4ade80; }
  .listening .subtitle { color: #4ade80; }

  .processing .orb {
    background: linear-gradient(135deg, #f59e0b, #d97706);
    box-shadow: 0 0 40px rgba(245,158,11,0.3), inset 0 -3px 6px rgba(0,0,0,0.2);
    animation: spin-slow 3s linear infinite;
  }
  .processing .orb-glow {
    background: radial-gradient(circle, rgba(245,158,11,0.3) 0%, transparent 70%);
    animation: pulse-amber 1s ease-in-out infinite;
  }
  .processing .label { color: #fbbf24; }
  .processing .subtitle { color: #fbbf24; }

  .speaking .orb {
    background: linear-gradient(135deg, #6366f1, #4f46e5);
    box-shadow: 0 0 40px rgba(99,102,241,0.3), inset 0 -3px 6px rgba(0,0,0,0.2);
  }
  .speaking .orb-glow {
    background: radial-gradient(circle, rgba(99,102,241,0.3) 0%, transparent 70%);
    animation: pulse-blue 1.2s ease-in-out infinite;
  }
  .speaking .label { color: #a5b4fc; }
  .speaking .subtitle { color: #a5b4fc; }

  @keyframes breathe {
    0%, 100% { transform: scale(1); opacity: 0.5; }
    50% { transform: scale(1.1); opacity: 0.8; }
  }
  @keyframes pulse-green {
    0%, 100% { transform: scale(1); opacity: 0.4; }
    50% { transform: scale(1.25); opacity: 0.8; }
  }
  @keyframes pulse-amber {
    0%, 100% { transform: scale(1); opacity: 0.4; }
    50% { transform: scale(1.2); opacity: 0.9; }
  }
  @keyframes pulse-blue {
    0%, 100% { transform: scale(1); opacity: 0.4; }
    50% { transform: scale(1.3); opacity: 0.7; }
  }
  @keyframes spin-slow {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }
  /* Stop button */
  .stop-btn {
    display: none;
    margin: 18px auto 0;
    padding: 12px 32px;
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.5px;
    color: #fff;
    background: linear-gradient(135deg, #ef4444, #dc2626);
    border: none;
    border-radius: 28px;
    cursor: pointer;
    box-shadow: 0 0 20px rgba(239,68,68,0.3);
    transition: all 0.25s ease;
  }
  .stop-btn:hover {
    transform: scale(1.05);
    box-shadow: 0 0 30px rgba(239,68,68,0.5);
  }
  .stop-btn:active {
    transform: scale(0.97);
  }
  .speaking .stop-btn {
    display: inline-block;
    animation: fade-in 0.3s ease;
  }
  @keyframes fade-in {
    from { opacity: 0; transform: translateY(8px); }
    to   { opacity: 1; transform: translateY(0); }
  }
</style>
</head>
<body>
<div class="widget" id="widget">
  <div class="orb-container">
    <div class="orb-glow"></div>
    <div class="orb"></div>
  </div>
  <div class="label" id="label">Ready</div>
  <div class="subtitle" id="subtitle">Say the wake word to start</div>
  <button class="stop-btn" id="stopBtn" onclick="doInterrupt()">⏹ Stop &amp; Listen</button>
  <div class="brand">🛡️ Aegis Voice</div>
</div>
<script>
const labels = {
  idle: 'Ready',
  listening: 'Listening...',
  processing: 'Thinking...',
  speaking: 'Speaking...',
  error: 'Error',
};

async function doInterrupt() {
  try {
    await fetch('/interrupt', { method: 'POST' });
  } catch (e) {}
}

async function poll() {
  try {
    const res = await fetch('/state');
    const data = await res.json();
    const widget = document.getElementById('widget');
    const label = document.getElementById('label');
    const subtitle = document.getElementById('subtitle');

    widget.className = 'widget ' + data.state;
    label.textContent = labels[data.state] || data.state;

    if (data.state === 'processing' && data.transcript) {
      subtitle.textContent = '🗣️ "' + data.transcript + '"';
    } else if (data.state === 'speaking' && data.response) {
      subtitle.textContent = data.response.substring(0, 100);
    } else if (data.state === 'listening') {
      subtitle.textContent = 'Speak now...';
    } else if (data.state === 'idle') {
      subtitle.textContent = 'Say the wake word to start';
    }
  } catch (e) {}
  setTimeout(poll, 200);
}
poll();
</script>
</body>
</html>
"""
