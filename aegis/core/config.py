"""Aegis configuration management."""

import os
import yaml
import platform
from pathlib import Path
from pydantic import BaseModel, Field
from typing import Optional


class LLMConfig(BaseModel):
    """LLM provider configuration."""
    provider: str = Field(default="auto", description="Primary LLM: auto, copilot, github, claude, openai, ollama")
    model: str = Field(default="gpt-4o", description="Model name")
    api_key: Optional[str] = Field(default=None, description="API key (reads from env if not set)")
    ollama_host: str = Field(default="http://localhost:11434", description="Ollama server URL")
    fallback_provider: Optional[str] = Field(default="ollama", description="Fallback if primary fails")
    fallback_model: str = Field(default="llama3.2", description="Fallback model name")
    temperature: float = Field(default=0.3, description="LLM temperature")
    max_tokens: int = Field(default=4096, description="Max output tokens")


class GuardianConfig(BaseModel):
    """Security Guardian configuration."""
    enabled: bool = Field(default=True, description="Enable the Guardian security layer")
    model: str = Field(default="rule-based", description="Guardian mode: rule-based, llm, hybrid")
    auto_approve_safe: bool = Field(default=True, description="Auto-approve safe actions")
    auto_approve_low_risk: bool = Field(default=True, description="Auto-approve low-risk actions")
    auto_approve_medium_risk: bool = Field(default=True, description="Auto-approve medium-risk actions (file writes, installs, app control)")
    snapshot_on_risky: bool = Field(default=True, description="Take snapshot before risky operations")
    forbidden_patterns: list[str] = Field(default_factory=lambda: [
        "rm -rf /",
        "rm -rf /*",
        "mkfs",
        "dd if=",
        ":(){:|:&};:",
        "> /dev/sda",
        "chmod -R 777 /",
    ], description="Commands that are always blocked")
    require_confirmation_patterns: list[str] = Field(default_factory=lambda: [
        "sudo *",
        "shutdown",
        "reboot",
    ], description="Commands that require user confirmation")


class VoiceConfig(BaseModel):
    """Voice I/O configuration."""
    enabled: bool = Field(default=False, description="Enable voice input/output")
    stt_model: str = Field(default="base.en", description="Whisper model size")
    tts_engine: str = Field(default="system", description="TTS: system (macOS say / espeak), piper")
    wake_word: Optional[str] = Field(default="hey aegis", description="Wake word for always-listening")
    language: str = Field(default="en", description="Language for STT/TTS")


class AegisConfig(BaseModel):
    """Root Aegis configuration."""
    llm: LLMConfig = Field(default_factory=LLMConfig)
    guardian: GuardianConfig = Field(default_factory=GuardianConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    enabled_agents: list[str] = Field(
        default_factory=lambda: ["system", "file", "shell", "web", "app", "automation"],
        description="Agents to enable",
    )
    log_level: str = Field(default="INFO", description="Logging level")
    data_dir: str = Field(default="", description="Data directory (auto-detected if empty)")

    def get_data_dir(self) -> Path:
        if self.data_dir:
            p = Path(self.data_dir)
        else:
            p = Path.home() / ".aegis"
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            # ── Security: restrict permissions to owner only ──
            import os
            os.chmod(p, 0o700)  # rwx------
        else:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def get_memory_dir(self) -> Path:
        p = self.get_data_dir() / "memory"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def get_logs_dir(self) -> Path:
        p = self.get_data_dir() / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def get_snapshots_dir(self) -> Path:
        p = self.get_data_dir() / "snapshots"
        p.mkdir(parents=True, exist_ok=True)
        return p


def get_platform() -> str:
    """Detect the current platform."""
    system = platform.system().lower()
    if system == "darwin":
        return "macos"
    elif system == "linux":
        return "linux"
    return system


def load_config(config_path: Optional[Path] = None) -> AegisConfig:
    """Load config from YAML file, with fallback to defaults."""
    search_paths = []
    if config_path:
        search_paths.append(config_path)
    search_paths.extend([
        Path.cwd() / "aegis.yaml",
        Path.home() / ".aegis" / "config.yaml",
    ])

    for path in search_paths:
        if path.exists():
            with open(path) as f:
                data = yaml.safe_load(f) or {}
            config = AegisConfig(**data)
            _apply_env_overrides(config)
            return config

    config = AegisConfig()
    _apply_env_overrides(config)
    return config


def _apply_env_overrides(config: AegisConfig) -> None:
    """Override config values from environment variables."""
    if api_key := os.environ.get("ANTHROPIC_API_KEY"):
        if config.llm.provider == "claude":
            config.llm.api_key = api_key
    if api_key := os.environ.get("OPENAI_API_KEY"):
        if config.llm.provider == "openai":
            config.llm.api_key = api_key
    if ollama_host := os.environ.get("OLLAMA_HOST"):
        config.llm.ollama_host = ollama_host
    if log_level := os.environ.get("AEGIS_LOG_LEVEL"):
        config.log_level = log_level


def save_default_config(path: Optional[Path] = None) -> Path:
    """Save default configuration to a YAML file."""
    if path is None:
        path = Path.home() / ".aegis" / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    config = AegisConfig()
    with open(path, "w") as f:
        yaml.dump(config.model_dump(), f, default_flow_style=False, sort_keys=False)
    return path
