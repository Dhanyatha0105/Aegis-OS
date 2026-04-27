"""Shell Agent — execute commands with Guardian oversight."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aegis.core.config import AegisConfig, get_platform
from aegis.core.guardian import Guardian, ActionRequest
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.shell")

# Maximum output length to avoid flooding the LLM context
MAX_OUTPUT_CHARS = 8000


class ShellAgent(BaseAgent):
    """Agent for executing shell commands with Guardian security oversight."""

    name = "shell"
    description = "Execute shell commands with security review"

    def __init__(self, config: AegisConfig, guardian: Guardian):
        super().__init__(config, guardian)
        self.platform = get_platform()

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="run_command",
                description=(
                    "Execute a shell command on the user's system. "
                    "EVERY command goes through the Guardian security layer first. "
                    "Dangerous commands will be blocked or require user approval. "
                    "Prefer using specific tools (search_files, list_processes, etc.) over raw shell commands."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "The shell command to execute"},
                        "working_directory": {
                            "type": "string",
                            "description": "Working directory (default: user's home directory)",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Timeout in seconds (default: 30, max: 120)",
                        },
                    },
                    "required": ["command"],
                },
                handler=self._run_command,
            ),
            AgentTool(
                name="explain_command",
                description="Explain what a shell command does without executing it. Safe, no side effects.",
                parameters={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "The command to explain"},
                    },
                    "required": ["command"],
                },
                handler=self._explain_command,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        return (
            "SHELL AGENT: Can execute shell commands (with Guardian security review) "
            "and explain what commands do. Always prefer specialized tools over raw shell commands. "
            f"Shell: {'zsh' if self.platform == 'macos' else 'bash'}."
        )

    async def _run_command(self, args: dict) -> str:
        """Execute a shell command through the Guardian."""
        command = args["command"].strip()
        cwd = args.get("working_directory", str(asyncio.get_event_loop()))
        timeout = min(args.get("timeout", 30), 120)

        if not command:
            return "Error: Empty command"

        # Import Path here to resolve working directory
        from pathlib import Path
        if "working_directory" in args and args["working_directory"]:
            cwd = str(Path(args["working_directory"]).expanduser().resolve())
        else:
            cwd = str(Path.home())

        # Guardian check — the core security gate
        action = ActionRequest(
            agent_name=self.name,
            action_type="shell",
            description=f"Execute command: {command}",
            command=command,
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            raise PermissionError(verdict.reason)

        # Execute the command
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                proc.kill()
                return f"⏱️ Command timed out after {timeout}s. Process killed."

            exit_code = proc.returncode
            stdout_str = stdout.decode(errors="replace").strip()
            stderr_str = stderr.decode(errors="replace").strip()

            # Truncate long output
            if len(stdout_str) > MAX_OUTPUT_CHARS:
                stdout_str = stdout_str[:MAX_OUTPUT_CHARS] + f"\n... (truncated, {len(stdout_str)} total chars)"
            if len(stderr_str) > MAX_OUTPUT_CHARS:
                stderr_str = stderr_str[:MAX_OUTPUT_CHARS] + f"\n... (truncated)"

            parts = []
            if exit_code == 0:
                parts.append(f"✅ Command succeeded (exit code 0)")
            else:
                parts.append(f"⚠️ Command exited with code {exit_code}")

            if stdout_str:
                parts.append(f"**stdout:**\n```\n{stdout_str}\n```")
            if stderr_str:
                parts.append(f"**stderr:**\n```\n{stderr_str}\n```")
            if not stdout_str and not stderr_str:
                parts.append("(no output)")

            return "\n\n".join(parts)

        except Exception as e:
            return f"❌ Failed to execute command: {e}"

    async def _explain_command(self, args: dict) -> str:
        """Explain a command — this is a safe, read-only operation.
        
        Returns a structured hint for the LLM to expand on.
        We don't actually call the LLM here — the orchestrator will use
        the LLM's built-in knowledge to explain the command.
        """
        command = args["command"].strip()

        # Parse the command into parts for basic analysis
        parts = command.split()
        if not parts:
            return "Empty command — nothing to explain."

        base_cmd = parts[0]

        # Provide structured info the LLM can use
        info = {
            "command": command,
            "base_command": base_cmd,
            "arguments": parts[1:],
            "has_pipe": "|" in command,
            "has_redirect": ">" in command or ">>" in command,
            "has_sudo": "sudo" in command,
            "has_subshell": "$(" in command or "`" in command,
        }

        # Check Guardian classification for risk info
        action = ActionRequest(
            agent_name=self.name,
            action_type="shell",
            description=f"Explain command: {command}",
            command=command,
        )

        from aegis.core.guardian import RiskLevel
        risk = self.guardian._classify_risk(action)
        is_forbidden = self.guardian._is_forbidden(action)

        risk_warning = ""
        if is_forbidden:
            risk_warning = "⛔ **FORBIDDEN** — This command is blocked by the Guardian and will NEVER be executed."
        elif risk == RiskLevel.HIGH:
            risk_warning = "🔴 **HIGH RISK** — This command requires explicit user approval before execution."
        elif risk == RiskLevel.MEDIUM:
            risk_warning = "🟠 **MEDIUM RISK** — This command may have side effects."
        elif risk == RiskLevel.LOW:
            risk_warning = "🟡 **LOW RISK** — Generally safe, minor side effects possible."
        else:
            risk_warning = "🟢 **SAFE** — Read-only command with no side effects."

        return (
            f"Command: `{command}`\n"
            f"Base program: `{base_cmd}`\n"
            f"Arguments: {', '.join(f'`{a}`' for a in parts[1:]) if parts[1:] else 'none'}\n"
            f"Risk assessment: {risk_warning}\n\n"
            f"Please explain what this command does based on your knowledge."
        )
