"""Aegis Guardian — The Security Supervisor Layer.

Every action the AI wants to take passes through the Guardian first.
It classifies risk, applies rules, asks for permission, and takes snapshots.
This is the brain's immune system.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import shutil
from datetime import datetime
from enum import Enum
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.guardian")


class RiskLevel(Enum):
    """Risk classification for actions."""
    SAFE = "safe"          # Read-only, no side effects
    LOW = "low"            # Minor side effects (create file, open app)
    MEDIUM = "medium"      # Moderate side effects (install package, modify config)
    HIGH = "high"          # Major side effects (delete, sudo, network changes)
    FORBIDDEN = "forbidden"  # Never allowed


@dataclass
class ActionRequest:
    """An action that an agent wants to perform."""
    agent_name: str
    action_type: str  # "shell", "file_write", "file_delete", "app_control", "network", "system"
    description: str  # Human-readable description
    command: Optional[str] = None  # The actual command/operation
    target_path: Optional[str] = None  # File/directory being affected
    metadata: dict = field(default_factory=dict)


@dataclass
class GuardianVerdict:
    """The Guardian's decision on an action."""
    approved: bool
    risk_level: RiskLevel
    reason: str
    requires_confirmation: bool = False
    snapshot_taken: bool = False
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


class Guardian:
    """The security supervisor that reviews every action before execution."""

    def __init__(self, config: AegisConfig):
        self.config = config.guardian
        self.aegis_config = config
        self.audit_log: list[dict] = []
        self._confirmation_callback: Optional[Callable[[ActionRequest, RiskLevel], bool]] = None

        # Patterns for read-only / safe commands
        self._safe_patterns = [
            "ls *", "cat *", "head *", "tail *", "wc *", "echo *",
            "pwd", "whoami", "hostname", "date", "uptime", "uname *",
            "which *", "where *", "type *", "file *",
            "ps *", "top -l 1*", "df *", "du *", "free *",
            "find * -name *", "find * -type *", "grep *", "rg *", "fd *",
            "env", "printenv *", "id",
            "sw_vers", "system_profiler *",  # macOS
            "lsb_release *", "lscpu", "lsmem",  # Linux
        ]

        self._low_risk_patterns = [
            "open *", "xdg-open *",  # Open files/URLs
            "mkdir *",  # Create directories
            "touch *",  # Create empty files
            "cp *",  # Copy files
            "mv *",  # Move/rename files
            "rm *",  # Remove files
            "ln *",  # Symlinks
            "chmod *", "chown *",  # Permissions
            "code *", "vim *", "nano *",  # Open editors
            "python *", "python3 *", "node *",  # Run scripts
            "pip *", "pip3 *", "npm *", "npx *", "yarn *", "pnpm *",  # Package managers
            "brew *", "cargo *", "go *", "rustc *",  # Build tools
            "git *",  # All git commands
            "docker *", "docker-compose *",  # Container tools
            "curl *", "wget *", "http *",  # Network tools
            "tar *", "zip *", "unzip *", "gzip *",  # Archive tools
            "make *", "cmake *",  # Build systems
            "kill *", "killall *",  # Process management
            "launchctl *", "systemctl *",  # Service management
            "sed *", "awk *", "sort *", "uniq *", "cut *", "tr *",  # Text processing
            "ssh *", "scp *", "rsync *",  # Remote tools
            "defaults *",  # macOS defaults
            "xattr *",  # macOS extended attributes
            "pbcopy *", "pbpaste *",  # macOS clipboard
            "say *",  # macOS TTS
            "caffeinate *",  # Prevent sleep
            "softwareupdate *",  # macOS updates
            "xcode-select *",  # Xcode CLI tools
        ]

    def set_confirmation_callback(self, callback: Callable[[ActionRequest, RiskLevel], bool]):
        """Set the callback for asking the user for confirmation."""
        self._confirmation_callback = callback

    async def evaluate(self, action: ActionRequest) -> GuardianVerdict:
        """Evaluate an action and return a verdict.
        
        This is the main entry point — every agent action goes through here.
        """
        if not self.config.enabled:
            verdict = GuardianVerdict(
                approved=True,
                risk_level=RiskLevel.SAFE,
                reason="Guardian disabled",
            )
            self._log_action(action, verdict)
            return verdict

        # Step 1: Check forbidden patterns (hard block)
        if self._is_forbidden(action):
            verdict = GuardianVerdict(
                approved=False,
                risk_level=RiskLevel.FORBIDDEN,
                reason=f"BLOCKED: Action matches a forbidden pattern. Command: {action.command}",
            )
            self._log_action(action, verdict)
            logger.warning(f"🚫 Guardian BLOCKED forbidden action: {action.description}")
            return verdict

        # Step 2: Classify risk level
        risk_level = self._classify_risk(action)

        # Step 3: Apply policy based on risk level
        if risk_level == RiskLevel.SAFE and self.config.auto_approve_safe:
            verdict = GuardianVerdict(
                approved=True,
                risk_level=risk_level,
                reason="Safe action, auto-approved",
            )

        elif risk_level == RiskLevel.LOW and self.config.auto_approve_low_risk:
            verdict = GuardianVerdict(
                approved=True,
                risk_level=risk_level,
                reason="Low-risk action, auto-approved",
            )

        elif risk_level == RiskLevel.MEDIUM and self.config.auto_approve_medium_risk:
            # Take snapshot before medium-risk operations
            snapshot_taken = False
            if self.config.snapshot_on_risky and action.target_path:
                snapshot_taken = self._take_snapshot(action.target_path)

            verdict = GuardianVerdict(
                approved=True,
                risk_level=risk_level,
                reason="Medium-risk action, auto-approved",
                snapshot_taken=snapshot_taken,
            )

        elif risk_level in (RiskLevel.MEDIUM, RiskLevel.HIGH):
            # Take snapshot before risky operations
            snapshot_taken = False
            if self.config.snapshot_on_risky and action.target_path:
                snapshot_taken = self._take_snapshot(action.target_path)

            # Ask user for confirmation
            approved = await self._ask_confirmation(action, risk_level)
            verdict = GuardianVerdict(
                approved=approved,
                risk_level=risk_level,
                reason=f"{'Approved' if approved else 'Denied'} by user (risk: {risk_level.value})",
                requires_confirmation=True,
                snapshot_taken=snapshot_taken,
            )

        else:
            # Default: ask for confirmation
            approved = await self._ask_confirmation(action, risk_level)
            verdict = GuardianVerdict(
                approved=approved,
                risk_level=risk_level,
                reason=f"{'Approved' if approved else 'Denied'} by user",
                requires_confirmation=True,
            )

        self._log_action(action, verdict)
        risk_emoji = {
            RiskLevel.SAFE: "🟢",
            RiskLevel.LOW: "🟡",
            RiskLevel.MEDIUM: "🟠",
            RiskLevel.HIGH: "🔴",
            RiskLevel.FORBIDDEN: "⛔",
        }
        status = "APPROVED" if verdict.approved else "DENIED"
        logger.info(
            f"{risk_emoji.get(risk_level, '❓')} Guardian {status}: "
            f"{action.description} [{risk_level.value}]"
        )

        return verdict

    def _is_forbidden(self, action: ActionRequest) -> bool:
        """Check if the action matches any forbidden pattern."""
        if not action.command:
            return False

        cmd = action.command.strip()
        for pattern in self.config.forbidden_patterns:
            if fnmatch.fnmatch(cmd, pattern) or pattern in cmd:
                return True

        return False

    def _classify_risk(self, action: ActionRequest) -> RiskLevel:
        """Classify the risk level of an action."""
        # ── Safe action types (read-only, no side effects) ──
        safe_action_types = {
            "web_search", "read_url",       # Web agent — read-only
            "file_read", "file_search",     # File agent — read-only
            "list", "info", "status",       # Informational queries
        }
        if action.action_type in safe_action_types:
            return RiskLevel.SAFE

        # ── Low risk action types (minor side effects) ──
        low_risk_action_types = {
            "launch_app", "focus_app",      # App agent — launching/focusing
            "close_app",                    # App agent — quitting apps
            "send_keys",                    # App agent — keystrokes
            "open_url",                     # Opening URLs in browser
            "schedule", "run_skill",        # Automation & skills
        }
        if action.action_type in low_risk_action_types:
            return RiskLevel.LOW

        # ── High risk action types ──
        if action.action_type in ("file_delete", "system"):
            return RiskLevel.HIGH

        # ── Medium risk for writes ──
        if action.action_type == "file_write":
            # Writing to system directories is high risk
            if action.target_path:
                system_paths = ["/etc", "/usr", "/bin", "/sbin", "/System", "/Library"]
                for sp in system_paths:
                    if action.target_path.startswith(sp):
                        return RiskLevel.HIGH
            return RiskLevel.MEDIUM

        if action.action_type == "network":
            return RiskLevel.MEDIUM

        # For shell commands, check patterns
        if action.command:
            cmd = action.command.strip()

            # Check safe patterns
            for pattern in self._safe_patterns:
                if fnmatch.fnmatch(cmd, pattern):
                    return RiskLevel.SAFE

            # Check low risk patterns
            for pattern in self._low_risk_patterns:
                if fnmatch.fnmatch(cmd, pattern):
                    return RiskLevel.LOW

            # Check confirmation-required patterns
            for pattern in self.config.require_confirmation_patterns:
                if fnmatch.fnmatch(cmd, pattern):
                    return RiskLevel.HIGH

            # Heuristic: commands with pipes, redirects, or subshells are riskier
            if any(c in cmd for c in ["|", ">", ">>", "$(", "`", "&&", "||"]):
                return RiskLevel.MEDIUM

        # Default: low risk for actions without commands (better than blocking everything)
        if not action.command:
            return RiskLevel.LOW

        # Default for unknown commands: medium
        return RiskLevel.MEDIUM

    def _take_snapshot(self, target_path: str) -> bool:
        """Take a snapshot of a file/directory before modifying it."""
        try:
            source = Path(target_path)
            if not source.exists():
                return False

            snapshot_dir = self.aegis_config.get_snapshots_dir()
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            snapshot_name = f"{source.name}_{timestamp}"
            dest = snapshot_dir / snapshot_name

            if source.is_file():
                shutil.copy2(source, dest)
            elif source.is_dir():
                shutil.copytree(source, dest)

            logger.info(f"📸 Snapshot taken: {dest}")
            return True
        except Exception as e:
            logger.error(f"Failed to take snapshot of {target_path}: {e}")
            return False

    async def _ask_confirmation(self, action: ActionRequest, risk_level: RiskLevel) -> bool:
        """Ask the user for confirmation."""
        if self._confirmation_callback:
            return self._confirmation_callback(action, risk_level)
        # Default: deny if no callback is set (fail-safe)
        logger.warning("No confirmation callback set — denying action by default")
        return False

    def _log_action(self, action: ActionRequest, verdict: GuardianVerdict) -> None:
        """Log the action and verdict to the audit log."""
        entry = {
            "timestamp": verdict.timestamp,
            "agent": action.agent_name,
            "action_type": action.action_type,
            "description": action.description,
            "command": action.command,
            "target_path": action.target_path,
            "risk_level": verdict.risk_level.value,
            "approved": verdict.approved,
            "reason": verdict.reason,
        }
        self.audit_log.append(entry)

        # Also append to file log
        try:
            log_file = self.aegis_config.get_logs_dir() / "guardian_audit.jsonl"
            with open(log_file, "a") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception as e:
            logger.error(f"Failed to write audit log: {e}")

    def get_audit_log(self, last_n: int = 50) -> list[dict]:
        """Get the last N entries from the audit log."""
        return self.audit_log[-last_n:]
