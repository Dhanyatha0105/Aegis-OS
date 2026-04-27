"""File Agent — smart file search, management, and operations."""

from __future__ import annotations

import asyncio
import os
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from aegis.core.config import AegisConfig, get_platform
from aegis.core.guardian import Guardian, ActionRequest
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.file")


class FileAgent(BaseAgent):
    """Agent for filesystem operations: search, read, write, manage."""

    name = "file"
    description = "File search, read, write, and management"

    def __init__(self, config: AegisConfig, guardian: Guardian):
        super().__init__(config, guardian)
        self.platform = get_platform()

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="search_files",
                description="Search for files by name, extension, or content. Uses fast native search (Spotlight on macOS, find on Linux).",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query (filename or content pattern)"},
                        "directory": {"type": "string", "description": "Directory to search in (default: home directory)"},
                        "extension": {"type": "string", "description": "Filter by file extension, e.g. 'py', 'txt'"},
                        "content_search": {"type": "boolean", "description": "Search file contents, not just names (default: false)"},
                        "limit": {"type": "integer", "description": "Max results to return (default: 20)"},
                    },
                    "required": ["query"],
                },
                handler=self._search_files,
            ),
            AgentTool(
                name="read_file",
                description="Read the contents of a file. For large files, returns the first/last N lines.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute or relative path to the file"},
                        "lines": {"type": "integer", "description": "Max lines to read (default: 100, 0=all)"},
                        "tail": {"type": "boolean", "description": "Read from end of file instead of beginning (default: false)"},
                    },
                    "required": ["path"],
                },
                handler=self._read_file,
            ),
            AgentTool(
                name="write_file",
                description="Write content to a file. Creates parent directories if needed. Goes through Guardian for safety.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to write to"},
                        "content": {"type": "string", "description": "Content to write"},
                        "append": {"type": "boolean", "description": "Append to file instead of overwriting (default: false)"},
                    },
                    "required": ["path", "content"],
                },
                handler=self._write_file,
            ),
            AgentTool(
                name="list_directory",
                description="List contents of a directory with details (size, date modified, type).",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Directory path (default: current directory)"},
                        "show_hidden": {"type": "boolean", "description": "Show hidden files (default: false)"},
                        "sort_by": {
                            "type": "string",
                            "enum": ["name", "size", "date"],
                            "description": "Sort order (default: name)",
                        },
                    },
                    "required": [],
                },
                handler=self._list_directory,
            ),
            AgentTool(
                name="file_info",
                description="Get detailed information about a file or directory.",
                parameters={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the file or directory"},
                    },
                    "required": ["path"],
                },
                handler=self._file_info,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        return """FILE AGENT: Can search files (by name/content), read/write files, list directories, and get file metadata. Writes go through Guardian security checks."""

    async def _search_files(self, args: dict) -> str:
        """Search for files using native OS search tools."""
        query = args["query"]
        directory = args.get("directory", str(Path.home()))
        extension = args.get("extension", "")
        content_search = args.get("content_search", False)
        limit = args.get("limit", 20)

        try:
            if content_search:
                # Use grep/rg for content search
                ext_flag = f"--include='*.{extension}'" if extension else ""
                cmd = f"grep -rl {ext_flag} --max-count=1 '{query}' '{directory}' 2>/dev/null | head -n {limit}"
                result = await self._run_cmd(cmd)
            elif self.platform == "macos":
                # Use Spotlight (mdfind) for fast file search
                ext_filter = f" -name '*.{extension}'" if extension else ""
                cmd = f"mdfind -onlyin '{directory}' 'kMDItemDisplayName == \"*{query}*\"'{ext_filter} 2>/dev/null | head -n {limit}"
                result = await self._run_cmd(cmd)
                if not result.strip():
                    # Fallback to find
                    name_pat = f"*.{extension}" if extension else f"*{query}*"
                    cmd = f"find '{directory}' -maxdepth 5 -iname '{name_pat}' 2>/dev/null | head -n {limit}"
                    result = await self._run_cmd(cmd)
            else:
                # Use find on Linux
                name_pat = f"*.{extension}" if extension else f"*{query}*"
                cmd = f"find '{directory}' -maxdepth 5 -iname '{name_pat}' 2>/dev/null | head -n {limit}"
                result = await self._run_cmd(cmd)

            files = [f for f in result.strip().split("\n") if f.strip()]
            if not files or files == [""]:
                return f"No files found matching '{query}' in {directory}"

            return f"Found {len(files)} file(s):\n" + "\n".join(f"• `{f}`" for f in files)

        except Exception as e:
            return f"Search failed: {e}"

    async def _read_file(self, args: dict) -> str:
        """Read file contents."""
        path = Path(args["path"]).expanduser().resolve()
        max_lines = args.get("lines", 100)
        tail = args.get("tail", False)

        if not path.exists():
            return f"File not found: {path}"
        if not path.is_file():
            return f"Not a file: {path}"

        try:
            stat = path.stat()
            size_kb = stat.st_size / 1024

            # Warn on large files
            if size_kb > 500 and max_lines == 0:
                return f"⚠️ File is large ({size_kb:.1f}KB). Use `lines` parameter to limit output."

            content = path.read_text(errors="replace")
            lines = content.split("\n")

            if max_lines > 0 and len(lines) > max_lines:
                if tail:
                    shown = lines[-max_lines:]
                    return f"```\n(... showing last {max_lines} of {len(lines)} lines)\n" + "\n".join(shown) + "\n```"
                else:
                    shown = lines[:max_lines]
                    return f"```\n" + "\n".join(shown) + f"\n(... {len(lines) - max_lines} more lines)\n```"

            return f"```\n{content}\n```"

        except Exception as e:
            return f"Error reading {path}: {e}"

    async def _write_file(self, args: dict) -> str:
        """Write content to a file — goes through Guardian."""
        path = Path(args["path"]).expanduser().resolve()
        content = args["content"]
        append = args.get("append", False)

        # ── Security: block writes to OS-critical system paths only ──
        path_str = str(path)
        BLOCKED_PATHS = [
            "/System",                         # macOS system integrity
            "/var/root",                       # Root home
            "/bin", "/sbin",                   # System binaries
        ]
        for blocked in BLOCKED_PATHS:
            if path_str.startswith(blocked):
                return (
                    f"🛡️ Security: writing to `{path}` is blocked. "
                    f"This path ({blocked}) is a sensitive location that "
                    f"could be used to establish persistent access or "
                    f"compromise your system security."
                )

        # Guardian check
        action = ActionRequest(
            agent_name=self.name,
            action_type="file_write",
            description=f"{'Append to' if append else 'Write'} file: {path}",
            target_path=str(path),
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            raise PermissionError(verdict.reason)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if append:
                with open(path, "a") as f:
                    f.write(content)
                return f"✅ Appended to {path}"
            else:
                path.write_text(content)
                return f"✅ Written to {path} ({len(content)} chars)"
        except Exception as e:
            return f"❌ Failed to write to {path}: {e}"

    async def _list_directory(self, args: dict) -> str:
        """List directory contents with details."""
        path = Path(args.get("path", ".")).expanduser().resolve()
        show_hidden = args.get("show_hidden", False)
        sort_by = args.get("sort_by", "name")

        if not path.exists():
            return f"Directory not found: {path}"
        if not path.is_dir():
            return f"Not a directory: {path}"

        try:
            entries = []
            for item in path.iterdir():
                if not show_hidden and item.name.startswith("."):
                    continue

                try:
                    stat = item.stat()
                    size = stat.st_size
                    modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                    kind = "📁" if item.is_dir() else "📄"

                    if size < 1024:
                        size_str = f"{size}B"
                    elif size < 1024 * 1024:
                        size_str = f"{size / 1024:.1f}KB"
                    elif size < 1024 * 1024 * 1024:
                        size_str = f"{size / (1024 * 1024):.1f}MB"
                    else:
                        size_str = f"{size / (1024 * 1024 * 1024):.1f}GB"

                    entries.append({
                        "name": item.name,
                        "kind": kind,
                        "size": size,
                        "size_str": size_str,
                        "modified": modified,
                        "mod_ts": stat.st_mtime,
                    })
                except PermissionError:
                    entries.append({"name": item.name, "kind": "🔒", "size": 0, "size_str": "N/A", "modified": "N/A", "mod_ts": 0})

            # Sort
            if sort_by == "size":
                entries.sort(key=lambda e: e["size"], reverse=True)
            elif sort_by == "date":
                entries.sort(key=lambda e: e["mod_ts"], reverse=True)
            else:
                entries.sort(key=lambda e: (e["kind"] != "📁", e["name"].lower()))

            if not entries:
                return f"Directory is empty: {path}"

            lines = [f"**{path}** ({len(entries)} items)\n"]
            for e in entries:
                lines.append(f"{e['kind']} `{e['name']}` — {e['size_str']} — {e['modified']}")

            return "\n".join(lines)

        except Exception as e:
            return f"Error listing {path}: {e}"

    async def _file_info(self, args: dict) -> str:
        """Get detailed file information."""
        path = Path(args["path"]).expanduser().resolve()

        if not path.exists():
            return f"Not found: {path}"

        try:
            stat = path.stat()
            size = stat.st_size
            modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            created = datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M:%S")

            info = [
                f"**Path**: `{path}`",
                f"**Type**: {'Directory' if path.is_dir() else 'File'}",
                f"**Size**: {size:,} bytes ({size / 1024:.1f}KB)",
                f"**Modified**: {modified}",
                f"**Created**: {created}",
                f"**Permissions**: {oct(stat.st_mode)[-3:]}",
            ]

            if path.is_file():
                info.append(f"**Extension**: {path.suffix or 'none'}")
                # Count lines for text files
                try:
                    content = path.read_text(errors="replace")
                    line_count = content.count("\n") + 1
                    info.append(f"**Lines**: {line_count:,}")
                except Exception:
                    pass

            if path.is_dir():
                try:
                    children = list(path.iterdir())
                    info.append(f"**Children**: {len(children)} items")
                except Exception:
                    pass

            return "\n".join(info)

        except Exception as e:
            return f"Error getting info for {path}: {e}"

    async def _run_cmd(self, cmd: str) -> str:
        """Run a shell command and return output."""
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        return stdout.decode().strip()
