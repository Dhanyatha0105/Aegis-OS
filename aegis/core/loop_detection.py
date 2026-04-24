"""Loop Detection — prevents the AI from getting stuck.

Inspired by OpenClaw's tool-loop-detection.ts.
Tracks recent tool calls and detects repetitive patterns
that indicate the agent is stuck in a loop.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("aegis.core.loop_detection")

# How many recent calls to track
HISTORY_SIZE = 20

# If the same tool+args combo repeats this many times, it's a loop
REPEAT_THRESHOLD = 3

# If any sequence of N calls repeats, it's a pattern loop
PATTERN_MIN_LENGTH = 2
PATTERN_MAX_LENGTH = 5


@dataclass
class ToolCallRecord:
    """A record of a tool call for loop tracking."""
    name: str
    args_hash: str  # Hash of arguments to detect identical calls
    iteration: int


class LoopDetector:
    """Detects when the AI agent gets stuck in a loop.
    
    Three detection methods:
    1. Direct repeat: same tool+args called N times in a row
    2. Pattern repeat: a sequence of calls repeats (e.g., A→B→A→B)
    3. High tool count: too many tool calls without meaningful progress
    """

    def __init__(
        self,
        repeat_threshold: int = REPEAT_THRESHOLD,
        max_iterations: int = 15,
    ):
        self.repeat_threshold = repeat_threshold
        self.max_iterations = max_iterations
        self._history: deque[ToolCallRecord] = deque(maxlen=HISTORY_SIZE)
        self._iteration = 0

    def record_call(self, tool_name: str, arguments: dict) -> Optional[str]:
        """Record a tool call and check for loops.
        
        Args:
            tool_name: Name of the tool being called
            arguments: Tool arguments
            
        Returns:
            None if no loop detected, or a string describing the loop
        """
        self._iteration += 1
        args_hash = self._hash_args(arguments)
        record = ToolCallRecord(
            name=tool_name,
            args_hash=args_hash,
            iteration=self._iteration,
        )
        self._history.append(record)

        # Check 1: Direct repeat (same tool+args N times in a row)
        if loop := self._check_direct_repeat(record):
            return loop

        # Check 2: Pattern repeat (sequence repeats)
        if loop := self._check_pattern_repeat():
            return loop

        # Check 3: Iteration limit
        if self._iteration >= self.max_iterations:
            return (
                f"Tool call limit reached ({self.max_iterations} calls). "
                f"The agent may be stuck. Last calls: "
                f"{self._recent_summary()}"
            )

        return None

    def _check_direct_repeat(self, record: ToolCallRecord) -> Optional[str]:
        """Check if the same tool+args is being called repeatedly."""
        if len(self._history) < self.repeat_threshold:
            return None

        recent = list(self._history)[-self.repeat_threshold:]
        if all(
            r.name == record.name and r.args_hash == record.args_hash
            for r in recent
        ):
            return (
                f"Loop detected: '{record.name}' called {self.repeat_threshold} "
                f"times in a row with identical arguments. Breaking loop."
            )
        return None

    def _check_pattern_repeat(self) -> Optional[str]:
        """Check if a sequence of calls is repeating (e.g., A→B→A→B)."""
        history = list(self._history)
        n = len(history)

        for pattern_len in range(PATTERN_MIN_LENGTH, PATTERN_MAX_LENGTH + 1):
            if n < pattern_len * 2:
                continue

            # Get the most recent pattern
            recent_pattern = [
                (h.name, h.args_hash) for h in history[-pattern_len:]
            ]
            # Check if it matches the previous segment
            prev_pattern = [
                (h.name, h.args_hash) for h in history[-pattern_len * 2:-pattern_len]
            ]

            if recent_pattern == prev_pattern:
                tool_names = [p[0] for p in recent_pattern]
                return (
                    f"Pattern loop detected: sequence [{' → '.join(tool_names)}] "
                    f"has repeated. Breaking out of the loop."
                )

        return None

    def _recent_summary(self) -> str:
        """Get a summary of recent tool calls."""
        recent = list(self._history)[-5:]
        names = [r.name for r in recent]
        return " → ".join(names)

    def reset(self) -> None:
        """Reset the detector (e.g., on new conversation turn)."""
        self._history.clear()
        self._iteration = 0

    @staticmethod
    def _hash_args(args: dict) -> str:
        """Create a consistent hash of tool arguments."""
        import hashlib
        import json
        # Sort keys for consistent hashing
        serialized = json.dumps(args, sort_keys=True, default=str)
        return hashlib.md5(serialized.encode()).hexdigest()[:12]

    @property
    def call_count(self) -> int:
        return self._iteration
