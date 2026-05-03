"""Aegis CLI — Interactive terminal interface with Rich + Voice."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from aegis.core.config import load_config, get_platform, save_default_config
from aegis.core.guardian import ActionRequest, RiskLevel

console = Console(theme=Theme({
    "info": "cyan",
    "warning": "yellow",
    "error": "red bold",
    "success": "green",
    "aegis": "bold magenta",
    "guardian": "bold yellow",
}))


def _show_banner():
    banner = """
[bold magenta]
    ╔═══════════════════════════════════════════╗
    ║              🛡️  A E G I S               ║
    ║         AI Operating System Layer         ║
    ║                                           ║
    ║   Your OS, supercharged with AI.          ║
    ╚═══════════════════════════════════════════╝
[/bold magenta]"""
    console.print(banner)


class VoiceWidget:
    """Live animated voice state widget for the terminal.
    
    Shows a compact status bar with animated indicators:
    - 💤 Idle (waiting for wake word)
    - 🎧 Calibrating (measuring ambient noise)
    - 👂 Listening (animated dots showing audio level)
    - 🧠 Processing (thinking animation)
    - 🔊 Speaking (pulsing speaker)
    """

    def __init__(self):
        self.state = "idle"
        self.transcript = ""
        self.response = ""
        self.energy = 0.0
        self.is_speech = False
        self._tick = 0
        self._last_update = 0

    def _get_energy_bar(self) -> str:
        """Create a visual energy bar."""
        level = min(int(self.energy * 50), 10)
        if self.is_speech:
            return "[bold green]" + "█" * level + "░" * (10 - level) + "[/]"
        return "[dim]" + "▒" * level + "░" * (10 - level) + "[/]"

    def render(self) -> Panel:
        """Render the current voice widget state."""
        self._tick += 1
        dots = "." * ((self._tick // 3) % 4)

        if self.state == "paused":
            content = "[dim]⏸️  Voice paused[/dim]"
        elif self.state == "idle":
            content = "[dim]💤 Say the wake word to start[/dim]"
        elif self.state == "listening":
            bar = self._get_energy_bar()
            content = f"[bold green]👂 Listening{dots}[/]  {bar}"
            if self.transcript:
                content += f"\n[dim]   Last: \"{self.transcript}\"[/dim]"
        elif self.state == "processing":
            spin = ["🧠", "💭", "🧠", "💭"][self._tick % 4]
            content = f"[bold magenta]{spin} Thinking{dots}[/bold magenta]"
        elif self.state == "speaking":
            pulse = ["🔊", "🔉", "🔊", "🔈"][self._tick % 4]
            content = f"[bold cyan]{pulse} Speaking{dots}[/bold cyan]"
            if self.response:
                short = self.response[:80] + ("..." if len(self.response) > 80 else "")
                content += f"\n[dim]   \"{short}\"[/dim]"
        else:
            content = f"[dim]{self.state}[/dim]"

        return Panel(
            content,
            title="[bold magenta]🎙️ Aegis Voice[/bold magenta]",
            border_style="magenta",
            width=60,
            padding=(0, 1),
        )


def _guardian_callback(action: ActionRequest, risk_level: RiskLevel) -> bool:
    """Interactive Guardian permission prompt."""
    risk_colors = {
        RiskLevel.SAFE: "green",
        RiskLevel.LOW: "yellow",
        RiskLevel.MEDIUM: "orange3",
        RiskLevel.HIGH: "red",
        RiskLevel.FORBIDDEN: "red bold",
    }
    color = risk_colors.get(risk_level, "white")

    console.print()
    console.print(Panel(
        f"[bold]Action:[/bold] {action.description}\n"
        f"[bold]Command:[/bold] {action.command or 'N/A'}\n"
        f"[bold]Agent:[/bold] {action.agent_name}\n"
        f"[bold]Risk:[/bold] [{color}]{risk_level.value.upper()}[/{color}]",
        title="🛡️ Guardian Security Check",
        border_style="yellow",
    ))

    response = Prompt.ask(
        "[bold yellow]Allow this action?[/bold yellow]",
        choices=["y", "n"],
        default="n",
    )
    return response.lower() == "y"


async def interactive_loop():
    """Main interactive chat loop."""
    config = load_config()

    # Setup logging
    log_level = getattr(logging, config.log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        handlers=[
            logging.FileHandler(config.get_logs_dir() / "aegis.log"),
        ],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("anthropic").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)

    _show_banner()

    platform = get_platform()
    console.print(f"  [dim]Platform: {platform} | LLM: {config.llm.provider}/{config.llm.model}[/dim]")
    console.print(f"  [dim]Guardian: {'✅ enabled' if config.guardian.enabled else '❌ disabled'} | Agents: {', '.join(config.enabled_agents)}[/dim]")
    console.print(f"  [dim]Data: {config.get_data_dir()}[/dim]")
    console.print()
    console.print("  [dim]Commands: /quit, /reset, /voice on|off|status, /config, /audit, /help[/dim]")
    console.print()

    from aegis.core.orchestrator import Orchestrator
    orchestrator = Orchestrator(config)

    # Voice engine (lazy-initialized)
    voice_engine = None
    voice_active = False
    voice_widget = VoiceWidget()
    desktop_overlay = None  # Desktop floating widget

    # Wrap Guardian callback to pause voice during prompts
    def _voice_aware_guardian(action, risk_level):
        if voice_engine and voice_active:
            voice_engine.pause()
        result = _guardian_callback(action, risk_level)
        if voice_engine and voice_active:
            voice_engine.resume()
        return result

    orchestrator.guardian.set_confirmation_callback(_voice_aware_guardian)

    def _voice_state_indicator() -> str:
        if not voice_active or voice_engine is None:
            return ""
        try:
            from aegis.voice.conversation import VoiceState
            state = voice_engine.state
            icons = {
                VoiceState.IDLE: "💤",
                VoiceState.LISTENING: "👂",
                VoiceState.PROCESSING: "🧠",
                VoiceState.SPEAKING: "🔊",
                VoiceState.PAUSED: "⏸️",
            }
            return f" {icons.get(state, '')}"
        except Exception:
            return ""

    loop = asyncio.get_running_loop()

    def _blocking_prompt(prompt_text: str) -> str:
        return Prompt.ask(prompt_text)

    while True:
        try:
            vi = _voice_state_indicator()
            user_input = await loop.run_in_executor(
                None, _blocking_prompt, f"[bold cyan]aegis[/bold cyan]{vi}"
            )
        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Shutting down...[/dim]")
            await orchestrator.shutdown()
            break

        user_input = user_input.strip()
        if not user_input:
            # During voice SPEAKING, blank Enter = interrupt TTS
            if voice_active and voice_engine and voice_engine.state.value == "speaking":
                voice_engine.interrupt()
            continue

        # Handle special commands
        if user_input.startswith("/"):
            cmd = user_input.lower()

            if cmd in ("/quit", "/exit", "/q"):
                console.print("[dim]Shutting down...[/dim]")
                if desktop_overlay:
                    desktop_overlay.stop()
                if voice_engine:
                    await voice_engine.stop()
                await orchestrator.shutdown()
                break

            elif cmd == "/reset":
                orchestrator.reset_conversation()
                console.print("[success]✅ Conversation reset[/success]")
                continue

            elif cmd == "/config":
                from aegis.core.config import AegisConfig
                console.print(Panel(
                    str(config.model_dump()),
                    title="Current Configuration",
                    border_style="cyan",
                ))
                continue

            elif cmd == "/audit":
                audit = orchestrator.guardian.get_audit_log(20)
                if not audit:
                    console.print("[dim]No Guardian actions logged yet.[/dim]")
                else:
                    for entry in audit:
                        risk = entry.get("risk_level", "?")
                        approved = "✅" if entry.get("approved") else "❌"
                        console.print(
                            f"  {approved} [{risk}] {entry.get('description', 'N/A')} "
                            f"[dim]({entry.get('timestamp', '?')})[/dim]"
                        )
                continue

            elif cmd.startswith("/voice"):
                parts = cmd.split()
                subcmd = parts[1] if len(parts) > 1 else "status"

                if subcmd == "on":
                    if voice_engine is None:
                        try:
                            from aegis.voice.conversation import ConversationEngine, VoiceState

                            voice_engine = ConversationEngine(
                                orchestrator=orchestrator,
                                stt_model=config.voice.stt_model if hasattr(config.voice, 'stt_model') else "tiny.en",
                                tts_backend="auto",
                            )

                            # Launch desktop overlay widget
                            try:
                                from aegis.ui.overlay import create_overlay, OverlayState
                                desktop_overlay = create_overlay()
                                if desktop_overlay:
                                    desktop_overlay.start_background()
                                    # Wire Stop button to interrupt TTS
                                    desktop_overlay.set_interrupt_callback(
                                        lambda: voice_engine.interrupt()
                                    )
                            except Exception as e:
                                logger.debug(f"Overlay not available: {e}")

                            # Map VoiceState -> OverlayState
                            def _voice_to_overlay(vs):
                                from aegis.ui.overlay import OverlayState as OS
                                return {
                                    VoiceState.IDLE: OS.IDLE,
                                    VoiceState.LISTENING: OS.LISTENING,
                                    VoiceState.PROCESSING: OS.PROCESSING,
                                    VoiceState.SPEAKING: OS.SPEAKING,
                                    VoiceState.PAUSED: OS.IDLE,
                                }.get(vs, OS.IDLE)

                            # Register callbacks for clean display
                            def _on_voice_state(state):
                                voice_widget.state = state.value
                                msgs = {
                                    VoiceState.IDLE: "[dim]💤 Waiting for wake word...[/dim]",
                                    VoiceState.LISTENING: "[bold green]👂 Listening — speak now![/bold green]",
                                    VoiceState.PROCESSING: "[bold magenta]🧠 Thinking...[/bold magenta]",
                                    VoiceState.SPEAKING: "[bold cyan]🔊 Speaking...[/bold cyan]",
                                }
                                if state in msgs:
                                    console.print(msgs[state])
                                    if state == VoiceState.SPEAKING:
                                        console.print("[dim]  (press Enter or click Stop in widget to interrupt)[/dim]")
                                # Update desktop overlay
                                if desktop_overlay:
                                    desktop_overlay.set_state(_voice_to_overlay(state))

                            def _on_transcript(t):
                                voice_widget.transcript = t
                                console.print(f"  [bold yellow]🗣️ You: \"{t}\"[/bold yellow]")
                                if desktop_overlay:
                                    desktop_overlay.set_transcript(t)

                            def _on_response(r):
                                voice_widget.response = r
                                short = r[:200] + ("..." if len(r) > 200 else "")
                                console.print(f"  [bold cyan]🤖 Aegis: {short}[/bold cyan]")
                                if desktop_overlay:
                                    desktop_overlay.set_response(r)

                            def _on_energy(energy, is_speech):
                                voice_widget.energy = energy
                                voice_widget.is_speech = is_speech

                            voice_engine.on_state_change(_on_voice_state)
                            voice_engine.on_transcript(_on_transcript)
                            voice_engine.on_response(_on_response)
                            voice_engine.on_energy(_on_energy)

                            await voice_engine.start()
                            voice_active = True
                            console.print("[success]🎙️ Voice enabled![/success]")
                            console.print("[dim]  • Desktop widget launched (drag to reposition)[/dim]")
                            console.print("[dim]  • Say something to start, then keep talking[/dim]")
                            console.print("[dim]  • Press Enter or click Stop in widget to interrupt[/dim]")
                            console.print("[dim]  • Type /voice off to stop[/dim]")

                        except ImportError as e:
                            console.print(f"[error]Voice dependencies not installed: {e}[/error]")
                            console.print("[dim]Install with: pip install aegis-ai[voice][/dim]")
                        except Exception as e:
                            console.print(f"[error]Voice initialization failed: {e}[/error]")
                    else:
                        voice_engine.resume()
                        voice_active = True
                        console.print("[success]🎙️ Voice resumed[/success]")

                elif subcmd == "off":
                    if voice_engine:
                        voice_engine.pause()
                        voice_active = False
                        if desktop_overlay:
                            desktop_overlay.stop()
                            desktop_overlay = None
                        console.print("[dim]⏸️ Voice paused, widget closed[/dim]")
                    else:
                        console.print("[dim]Voice not initialized[/dim]")

                elif subcmd == "status":
                    if voice_engine:
                        info = voice_engine.get_info()
                        console.print(Panel(
                            f"State: {info['state']}\n"
                            f"STT: {info['stt']['model']} (loaded={info['stt']['loaded']})\n"
                            f"TTS: {info['tts']['backend']}\n"
                            f"Wake: {info['wake_word']['backend']} ({info['wake_word']['wake_word']})\n"
                            f"Noise floor: {info['noise_floor']:.4f}\n"
                            f"Speech threshold: {info['speech_threshold']:.4f}",
                            title="🎙️ Voice Status",
                            border_style="magenta",
                        ))
                    else:
                        console.print("[dim]Voice not initialized. Use /voice on[/dim]")
                else:
                    console.print("[warning]Usage: /voice on|off|status[/warning]")
                continue

            elif cmd == "/help":
                console.print(Panel(
                    "/quit — Exit Aegis\n"
                    "/reset — Clear conversation history\n"
                    "/voice on — Enable voice (wake word + speak)\n"
                    "/voice off — Disable voice\n"
                    "/voice status — Show voice engine status\n"
                    "/config — Show current configuration\n"
                    "/audit — Show Guardian audit log\n"
                    "/help — Show this help",
                    title="Commands",
                    border_style="cyan",
                ))
                continue

            else:
                console.print(f"[warning]Unknown command: {cmd}. Type /help for commands.[/warning]")
                continue

        # Process with AI
        with console.status("[bold magenta]Thinking...[/bold magenta]", spinner="dots"):
            try:
                response = await orchestrator.chat(user_input)
            except Exception as e:
                console.print(f"[error]Error: {e}[/error]")
                logging.getLogger("aegis").exception("Chat error")
                continue

        console.print()
        console.print(Markdown(response))
        console.print()

        # Speak if voice is active
        if voice_active and voice_engine:
            try:
                await voice_engine.say(response)
            except Exception as e:
                logger.debug(f"TTS failed: {e}")
