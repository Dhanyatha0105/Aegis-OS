"""Learning Module — adapts to user patterns over time.

Tracks tool usage, command patterns, and time-of-day activity
to learn user preferences and suggest automations.
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.core.learning")


@dataclass
class UsageRecord:
    """A record of a tool or command being used."""
    tool_name: str
    category: str           # "shell", "file", "web", "app", etc.
    timestamp: str
    hour: int              # 0-23 for time-of-day patterns
    success: bool = True


class LearningModule:
    """Learns from user behavior to provide better assistance.
    
    Tracks:
    - Most used tools and commands
    - Time-of-day patterns (what you do at 9am vs 11pm)
    - Frequent command sequences (potential automations)
    - Tool success/failure rates
    """

    def __init__(self, config: AegisConfig):
        self.config = config
        self._data_file = config.get_data_dir() / "learning.json"
        self._tool_counts: Counter = Counter()
        self._hourly_patterns: dict[int, Counter] = defaultdict(Counter)
        self._command_sequences: list[list[str]] = []
        self._current_sequence: list[str] = []
        self._total_interactions = 0
        self._suggestions_made: set[str] = set()

        self._load()

    def record_tool_use(self, tool_name: str, category: str, success: bool = True):
        """Record that a tool was used."""
        now = datetime.now()
        self._tool_counts[tool_name] += 1
        self._hourly_patterns[now.hour][tool_name] += 1
        self._total_interactions += 1

        # Track command sequence for automation suggestions
        self._current_sequence.append(tool_name)
        if len(self._current_sequence) > 10:
            self._current_sequence = self._current_sequence[-10:]

        # Periodically save
        if self._total_interactions % 10 == 0:
            self._save()

    def end_conversation_turn(self):
        """Mark the end of a conversation turn (for sequence tracking)."""
        if len(self._current_sequence) >= 2:
            self._command_sequences.append(self._current_sequence.copy())
            # Keep only last 100 sequences
            if len(self._command_sequences) > 100:
                self._command_sequences = self._command_sequences[-100:]
        self._current_sequence = []

    def get_suggestions(self) -> list[str]:
        """Get personalized suggestions based on usage patterns."""
        suggestions = []
        now = datetime.now()

        # 1. Most used tools
        if self._tool_counts:
            top_tools = self._tool_counts.most_common(3)
            if top_tools[0][1] >= 5:  # Only suggest after meaningful usage
                names = [t[0] for t in top_tools]
                suggestions.append(
                    f"Your most used tools: {', '.join(names)}. "
                    f"Consider creating shortcuts or skills for frequent patterns."
                )

        # 2. Time-of-day patterns
        hour_data = self._hourly_patterns.get(now.hour)
        if hour_data:
            top_now = hour_data.most_common(2)
            if top_now and top_now[0][1] >= 3:
                tool = top_now[0][0]
                suggestions.append(
                    f"Around this time ({now.hour}:00), you frequently use '{tool}'. "
                    f"Want me to run it proactively?"
                )

        # 3. Repeated sequences (potential automations)
        seq_patterns = self._find_repeated_sequences()
        for seq, count in seq_patterns[:2]:
            if count >= 3 and tuple(seq) not in self._suggestions_made:
                self._suggestions_made.add(tuple(seq))
                suggestions.append(
                    f"You often run this sequence: {' → '.join(seq)} "
                    f"({count} times). Want me to create an automation for this?"
                )

        return suggestions

    def get_system_prompt_context(self) -> str:
        """Generate context for the system prompt based on learned patterns."""
        if self._total_interactions < 5:
            return ""

        lines = ["\n## User Patterns (learned)"]

        # Top tools
        if self._tool_counts:
            top = self._tool_counts.most_common(5)
            tool_list = ", ".join([f"{name} ({count}x)" for name, count in top])
            lines.append(f"Frequently used: {tool_list}")

        # Current time context
        now = datetime.now()
        hour_data = self._hourly_patterns.get(now.hour)
        if hour_data:
            top_now = hour_data.most_common(3)
            if top_now:
                names = [t[0] for t in top_now]
                lines.append(f"At this hour ({now.hour}:00), user commonly uses: {', '.join(names)}")

        return "\n".join(lines)

    def get_stats(self) -> dict:
        """Get learning module statistics."""
        return {
            "total_interactions": self._total_interactions,
            "unique_tools": len(self._tool_counts),
            "top_tools": dict(self._tool_counts.most_common(10)),
            "sequences_tracked": len(self._command_sequences),
            "active_hours": sorted(self._hourly_patterns.keys()),
        }

    def _find_repeated_sequences(self) -> list[tuple[list[str], int]]:
        """Find frequently repeated tool sequences."""
        if len(self._command_sequences) < 3:
            return []

        # Look for 2-3 length repeated subsequences
        seq_counts: Counter = Counter()
        for seq in self._command_sequences:
            for length in range(2, min(4, len(seq) + 1)):
                for i in range(len(seq) - length + 1):
                    sub = tuple(seq[i:i + length])
                    seq_counts[sub] += 1

        results = []
        for seq, count in seq_counts.most_common(5):
            if count >= 2:
                results.append((list(seq), count))

        return results

    def _save(self):
        """Persist learning data to disk."""
        data = {
            "tool_counts": dict(self._tool_counts),
            "hourly_patterns": {
                str(h): dict(c) for h, c in self._hourly_patterns.items()
            },
            "command_sequences": self._command_sequences[-50:],
            "total_interactions": self._total_interactions,
        }
        try:
            self._data_file.write_text(json.dumps(data, indent=2))
        except Exception as e:
            logger.warning(f"Failed to save learning data: {e}")

    def _load(self):
        """Load persisted learning data."""
        if not self._data_file.exists():
            return

        try:
            data = json.loads(self._data_file.read_text())
            self._tool_counts = Counter(data.get("tool_counts", {}))
            for h, counts in data.get("hourly_patterns", {}).items():
                self._hourly_patterns[int(h)] = Counter(counts)
            self._command_sequences = data.get("command_sequences", [])
            self._total_interactions = data.get("total_interactions", 0)
            logger.debug(f"Loaded learning data: {self._total_interactions} interactions")
        except Exception as e:
            logger.warning(f"Failed to load learning data: {e}")
