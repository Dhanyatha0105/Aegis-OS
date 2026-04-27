"""Automation Agent — scheduled tasks and event-triggered workflows.

Enables time-based scheduling (cron-like) and simple event triggers.
Uses asyncio for scheduling without external dependencies.
"""

from __future__ import annotations

import asyncio
import logging
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from aegis.core.config import AegisConfig
from aegis.core.guardian import Guardian, ActionRequest
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.automation")


@dataclass
class ScheduledTask:
    """A scheduled task."""
    id: str
    name: str
    command: str
    interval_seconds: Optional[float] = None  # Repeating interval
    run_at: Optional[str] = None  # One-time execution (ISO format)
    last_run: Optional[str] = None
    enabled: bool = True
    run_count: int = 0


class AutomationAgent(BaseAgent):
    """Agent for scheduling tasks and creating automations."""

    name = "automation"
    description = "Schedule tasks and create automations"

    def __init__(self, config: AegisConfig, guardian: Guardian):
        super().__init__(config, guardian)
        self.tasks: dict[str, ScheduledTask] = {}
        self._running_tasks: dict[str, asyncio.Task] = {}
        self._task_counter = 0
        self._data_file = config.get_data_dir() / "automations.json"
        self._load_tasks()

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="schedule_task",
                description="Schedule a task to run at a specific time or on a repeating interval. The command will be executed by the shell agent.",
                parameters={
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": "Human-readable name for the task",
                        },
                        "command": {
                            "type": "string",
                            "description": "Shell command to execute",
                        },
                        "interval_minutes": {
                            "type": "number",
                            "description": "Repeat every N minutes (for recurring tasks)",
                        },
                        "run_at": {
                            "type": "string",
                            "description": "Run at specific time (ISO format: '2024-01-15T10:00:00'). Mutually exclusive with interval.",
                        },
                    },
                    "required": ["name", "command"],
                },
                handler=self._schedule_task,
            ),
            AgentTool(
                name="list_tasks",
                description="List all scheduled tasks with their status.",
                parameters={
                    "type": "object",
                    "properties": {},
                },
                handler=self._list_tasks,
            ),
            AgentTool(
                name="cancel_task",
                description="Cancel a scheduled task by its ID.",
                parameters={
                    "type": "object",
                    "properties": {
                        "task_id": {
                            "type": "string",
                            "description": "ID of the task to cancel",
                        },
                    },
                    "required": ["task_id"],
                },
                handler=self._cancel_task,
            ),
            AgentTool(
                name="set_reminder",
                description="Set a reminder — Aegis will speak/print a message after the specified delay.",
                parameters={
                    "type": "object",
                    "properties": {
                        "message": {
                            "type": "string",
                            "description": "Reminder message",
                        },
                        "minutes": {
                            "type": "number",
                            "description": "Minutes until reminder",
                        },
                    },
                    "required": ["message", "minutes"],
                },
                handler=self._set_reminder,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        task_info = ""
        if self.tasks:
            active = [t for t in self.tasks.values() if t.enabled]
            task_info = f"\nCurrently {len(active)} active task(s)."

        return f"""## Automation Agent
You can schedule tasks and set reminders:
- `schedule_task`: Schedule a command to run at a time or interval
- `list_tasks`: Show all scheduled tasks  
- `cancel_task`: Cancel a scheduled task
- `set_reminder`: Set a timed reminder{task_info}"""

    async def _schedule_task(self, args: dict) -> str:
        """Schedule a new task."""
        name = args["name"]
        command = args["command"]
        interval_min = args.get("interval_minutes")
        run_at = args.get("run_at")

        action = ActionRequest(
            agent_name=self.name,
            action_type="schedule",
            description=f"Schedule task '{name}': {command}",
            command=command,
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied scheduling: {verdict.reason}"

        self._task_counter += 1
        task_id = f"task_{self._task_counter}"

        task = ScheduledTask(
            id=task_id,
            name=name,
            command=command,
            interval_seconds=interval_min * 60 if interval_min else None,
            run_at=run_at,
        )
        self.tasks[task_id] = task
        self._save_tasks()

        # Start the async task
        if interval_min:
            self._running_tasks[task_id] = asyncio.create_task(
                self._run_interval(task)
            )
            return f"✅ Scheduled '{name}' to run every {interval_min} minutes (ID: {task_id})"
        elif run_at:
            self._running_tasks[task_id] = asyncio.create_task(
                self._run_at_time(task)
            )
            return f"✅ Scheduled '{name}' to run at {run_at} (ID: {task_id})"
        else:
            return "Please specify either interval_minutes or run_at"

    async def _list_tasks(self, args: dict) -> str:
        """List all scheduled tasks."""
        if not self.tasks:
            return "No scheduled tasks."

        lines = ["Scheduled tasks:\n"]
        for task in self.tasks.values():
            status = "✅ Active" if task.enabled else "⏸️ Paused"
            schedule = ""
            if task.interval_seconds:
                mins = task.interval_seconds / 60
                schedule = f"every {mins:.0f}min"
            elif task.run_at:
                schedule = f"at {task.run_at}"

            lines.append(
                f"  **{task.id}**: {task.name}\n"
                f"    Command: `{task.command}`\n"
                f"    Schedule: {schedule} | Status: {status} | Runs: {task.run_count}\n"
                f"    Last run: {task.last_run or 'never'}\n"
            )

        return "\n".join(lines)

    async def _cancel_task(self, args: dict) -> str:
        """Cancel a scheduled task."""
        task_id = args["task_id"]

        if task_id not in self.tasks:
            return f"Task '{task_id}' not found"

        task = self.tasks[task_id]
        task.enabled = False

        # Cancel the running async task
        if task_id in self._running_tasks:
            self._running_tasks[task_id].cancel()
            del self._running_tasks[task_id]

        del self.tasks[task_id]
        self._save_tasks()

        return f"✅ Cancelled task '{task.name}' ({task_id})"

    async def _set_reminder(self, args: dict) -> str:
        """Set a timed reminder."""
        message = args["message"]
        minutes = args["minutes"]

        self._task_counter += 1
        task_id = f"reminder_{self._task_counter}"

        async def _remind():
            await asyncio.sleep(minutes * 60)
            # Use TTS if available, otherwise just log
            logger.info(f"⏰ REMINDER: {message}")
            try:
                import platform as plat
                if plat.system() == "Darwin":
                    proc = await asyncio.create_subprocess_exec(
                        "osascript", "-e",
                        f'display notification "{message}" with title "Aegis Reminder" sound name "Glass"',
                    )
                    await proc.communicate()
                    proc2 = await asyncio.create_subprocess_exec(
                        "say", f"Reminder: {message}",
                    )
                    await proc2.communicate()
                elif shutil.which("notify-send"):
                    proc = await asyncio.create_subprocess_exec(
                        "notify-send", "Aegis Reminder", message,
                    )
                    await proc.communicate()
            except Exception:
                pass

        self._running_tasks[task_id] = asyncio.create_task(_remind())
        return f"⏰ Reminder set: '{message}' in {minutes} minutes (ID: {task_id})"

    async def _run_interval(self, task: ScheduledTask) -> None:
        """Run a task on a repeating interval."""
        while task.enabled:
            await asyncio.sleep(task.interval_seconds)
            if not task.enabled:
                break
            await self._execute_task(task)

    async def _run_at_time(self, task: ScheduledTask) -> None:
        """Run a task at a specific time."""
        try:
            target = datetime.fromisoformat(task.run_at)
            now = datetime.now()
            delay = (target - now).total_seconds()
            if delay > 0:
                await asyncio.sleep(delay)
            if task.enabled:
                await self._execute_task(task)
        except Exception as e:
            logger.error(f"Task '{task.name}' time error: {e}")

    async def _execute_task(self, task: ScheduledTask) -> None:
        """Execute a scheduled task's command."""
        # ── Security: re-check Guardian at EXECUTION time ──
        # (not just creation time — command could have been modified on disk)
        action = ActionRequest(
            agent_name=self.name,
            action_type="schedule",
            description=f"Execute scheduled task '{task.name}': {task.command}",
            command=task.command,
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            logger.warning(
                f"Guardian blocked scheduled task '{task.name}' at runtime: {verdict.reason}"
            )
            return

        try:
            proc = await asyncio.create_subprocess_shell(
                task.command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=60
            )

            task.last_run = datetime.now().isoformat()
            task.run_count += 1
            self._save_tasks()

            output = stdout.decode().strip()
            logger.info(f"Task '{task.name}' completed: {output[:200]}")

        except asyncio.TimeoutError:
            logger.warning(f"Task '{task.name}' timed out")
        except Exception as e:
            logger.error(f"Task '{task.name}' failed: {e}")

    def _save_tasks(self) -> None:
        """Persist tasks to disk."""
        data = {}
        for tid, task in self.tasks.items():
            data[tid] = {
                "id": task.id,
                "name": task.name,
                "command": task.command,
                "interval_seconds": task.interval_seconds,
                "run_at": task.run_at,
                "last_run": task.last_run,
                "enabled": task.enabled,
                "run_count": task.run_count,
            }
        try:
            self._data_file.write_text(json.dumps(data, indent=2))
        except Exception as e:
            logger.warning(f"Failed to save tasks: {e}")

    def _load_tasks(self) -> None:
        """Load persisted tasks from disk."""
        if not self._data_file.exists():
            return

        try:
            data = json.loads(self._data_file.read_text())
            for tid, tdata in data.items():
                self.tasks[tid] = ScheduledTask(**tdata)
                self._task_counter = max(
                    self._task_counter,
                    int(tid.split("_")[-1]) if tid.split("_")[-1].isdigit() else 0
                )
        except Exception as e:
            logger.warning(f"Failed to load tasks: {e}")
