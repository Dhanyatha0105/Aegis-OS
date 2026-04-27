"""System Agent — process management, system info, service control."""

from __future__ import annotations

import asyncio
import platform
import shutil
import logging
from typing import Any

from aegis.core.config import AegisConfig, get_platform
from aegis.core.guardian import Guardian, ActionRequest
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.system")


class SystemAgent(BaseAgent):
    """Agent for system-level operations: processes, info, services."""

    name = "system"
    description = "System information, process management, and service control"

    def __init__(self, config: AegisConfig, guardian: Guardian):
        super().__init__(config, guardian)
        self.platform = get_platform()

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="get_system_info",
                description="Get system information: OS, CPU, RAM, disk, battery, uptime",
                parameters={
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
                handler=self._get_system_info,
            ),
            AgentTool(
                name="list_processes",
                description="List running processes, optionally filtered by name. Returns PID, name, CPU%, MEM%.",
                parameters={
                    "type": "object",
                    "properties": {
                        "filter": {
                            "type": "string",
                            "description": "Optional: filter processes by name (case-insensitive substring match)",
                        },
                        "sort_by": {
                            "type": "string",
                            "enum": ["cpu", "memory", "name", "pid"],
                            "description": "Sort processes by this field (default: cpu)",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max number of processes to return (default: 20)",
                        },
                    },
                    "required": [],
                },
                handler=self._list_processes,
            ),
            AgentTool(
                name="kill_process",
                description="Kill a process by PID. Requires user confirmation via Guardian.",
                parameters={
                    "type": "object",
                    "properties": {
                        "pid": {"type": "integer", "description": "Process ID to kill"},
                        "signal": {
                            "type": "string",
                            "enum": ["TERM", "KILL", "HUP"],
                            "description": "Signal to send (default: TERM)",
                        },
                    },
                    "required": ["pid"],
                },
                handler=self._kill_process,
            ),
            AgentTool(
                name="get_disk_usage",
                description="Get disk usage for all mounted volumes or a specific path",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Optional: specific path to check (default: all volumes)",
                        },
                    },
                    "required": [],
                },
                handler=self._get_disk_usage,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        return f"""SYSTEM AGENT: Can retrieve system information (CPU, RAM, disk, battery), list/kill processes, and check disk usage. Platform: {self.platform}."""

    async def _get_system_info(self, args: dict) -> str:
        """Get comprehensive system information."""
        info_parts = []

        # Basic info
        info_parts.append(f"**OS**: {platform.system()} {platform.release()}")
        info_parts.append(f"**Machine**: {platform.machine()}")
        info_parts.append(f"**Hostname**: {platform.node()}")
        info_parts.append(f"**Python**: {platform.python_version()}")

        # CPU info
        import os
        cpu_count = str(os.cpu_count() or "N/A")
        info_parts.append(f"**CPU Cores**: {cpu_count}")

        # Uptime (macOS vs Linux)
        try:
            if self.platform == "macos":
                result = await self._run_cmd("uptime")
            else:
                result = await self._run_cmd("uptime -p")
            info_parts.append(f"**Uptime**: {result.strip()}")
        except Exception:
            pass

        # Memory
        try:
            if self.platform == "macos":
                result = await self._run_cmd("vm_stat")
                info_parts.append(f"**Memory (vm_stat)**:\n```\n{result[:500]}\n```")
            else:
                result = await self._run_cmd("free -h")
                info_parts.append(f"**Memory**:\n```\n{result}\n```")
        except Exception:
            pass

        # Battery (macOS)
        if self.platform == "macos":
            try:
                result = await self._run_cmd("pmset -g batt")
                info_parts.append(f"**Battery**: {result.strip()}")
            except Exception:
                pass

        return "\n".join(info_parts)

    async def _list_processes(self, args: dict) -> str:
        """List running processes."""
        filter_name = args.get("filter", "")
        sort_by = args.get("sort_by", "cpu")
        limit = args.get("limit", 20)

        sort_flag = {
            "cpu": "-o %cpu" if self.platform == "macos" else "--sort=-%cpu",
            "memory": "-o %mem" if self.platform == "macos" else "--sort=-%mem",
            "name": "-o comm" if self.platform == "macos" else "--sort=comm",
            "pid": "-o pid" if self.platform == "macos" else "--sort=pid",
        }.get(sort_by, "-o %cpu" if self.platform == "macos" else "--sort=-%cpu")

        if self.platform == "macos":
            cmd = f"ps aux {sort_flag}"
        else:
            cmd = f"ps aux {sort_flag}"

        result = await self._run_cmd(cmd)
        lines = result.strip().split("\n")

        if filter_name:
            header = lines[0] if lines else ""
            filtered = [l for l in lines[1:] if filter_name.lower() in l.lower()]
            lines = [header] + filtered

        # Limit output
        lines = lines[:limit + 1]  # +1 for header
        return "```\n" + "\n".join(lines) + "\n```"

    async def _kill_process(self, args: dict) -> str:
        """Kill a process by PID — goes through Guardian."""
        pid = args["pid"]
        signal = args.get("signal", "TERM")

        # Guardian check
        action = ActionRequest(
            agent_name=self.name,
            action_type="system",
            description=f"Kill process {pid} with signal {signal}",
            command=f"kill -{signal} {pid}",
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            raise PermissionError(verdict.reason)

        cmd = f"kill -{signal} {pid}"
        try:
            result = await self._run_cmd(cmd)
            return f"✅ Process {pid} sent signal {signal}. {result.strip()}"
        except Exception as e:
            return f"❌ Failed to kill process {pid}: {e}"

    async def _get_disk_usage(self, args: dict) -> str:
        """Get disk usage."""
        path = args.get("path", "")
        if path:
            try:
                usage = shutil.disk_usage(path)
                total_gb = usage.total / (1024 ** 3)
                used_gb = usage.used / (1024 ** 3)
                free_gb = usage.free / (1024 ** 3)
                pct = (usage.used / usage.total) * 100
                return f"**{path}**: {used_gb:.1f}GB used / {total_gb:.1f}GB total ({pct:.1f}% used, {free_gb:.1f}GB free)"
            except Exception as e:
                return f"Error checking disk usage for {path}: {e}"

        cmd = "df -h" if self.platform != "macos" else "df -h"
        result = await self._run_cmd(cmd)
        return f"```\n{result}\n```"

    async def _run_cmd(self, cmd: str) -> str:
        """Run a command and return output."""
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0 and stderr:
            return stderr.decode().strip()
        return stdout.decode().strip()
