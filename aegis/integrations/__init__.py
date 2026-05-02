"""MCP (Model Context Protocol) Integration.

Enables Aegis to:
1. Connect to external MCP servers (extending its capabilities)
2. Expose its own tools as an MCP server (letting other AI systems use Aegis)

Uses JSON-RPC over stdio for communication.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.integrations.mcp")


@dataclass
class MCPServerConfig:
    """Configuration for an MCP server connection."""
    name: str
    command: str                      # e.g., "npx -y @modelcontextprotocol/server-filesystem"
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    enabled: bool = True


@dataclass
class MCPTool:
    """A tool discovered from an MCP server."""
    name: str
    description: str
    parameters: dict
    server_name: str


class MCPClient:
    """Client that connects to MCP servers via stdio JSON-RPC.
    
    Discovers tools from connected servers and makes them available
    to the Aegis orchestrator.
    """

    def __init__(self, config: AegisConfig):
        self.config = config
        self.servers: dict[str, MCPServerConfig] = {}
        self._processes: dict[str, asyncio.subprocess.Process] = {}
        self._tools: dict[str, MCPTool] = {}
        self._request_id = 0

        # Load MCP server configs from aegis config
        self._load_server_configs()

    def _load_server_configs(self):
        """Load MCP server configurations from ~/.aegis/mcp.json."""
        mcp_config_path = self.config.get_data_dir() / "mcp.json"
        if not mcp_config_path.exists():
            return

        try:
            data = json.loads(mcp_config_path.read_text())
            for name, server_data in data.get("servers", {}).items():
                self.servers[name] = MCPServerConfig(
                    name=name,
                    command=server_data["command"],
                    args=server_data.get("args", []),
                    env=server_data.get("env", {}),
                    enabled=server_data.get("enabled", True),
                )
            logger.info(f"Loaded {len(self.servers)} MCP server configs")
        except Exception as e:
            logger.warning(f"Failed to load MCP config: {e}")

    async def connect_all(self):
        """Connect to all configured MCP servers."""
        for name, server_config in self.servers.items():
            if not server_config.enabled:
                continue
            try:
                await self._connect_server(server_config)
            except Exception as e:
                logger.error(f"Failed to connect MCP server '{name}': {e}")

    async def _connect_server(self, server: MCPServerConfig):
        """Connect to a single MCP server."""
        import os

        env = {**os.environ, **server.env}
        cmd = [server.command] + server.args

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        self._processes[server.name] = proc

        # Initialize the connection
        init_result = await self._send_request(server.name, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "aegis", "version": "0.1.0"},
        })

        if init_result:
            # Send initialized notification
            await self._send_notification(server.name, "notifications/initialized", {})

            # Discover tools
            tools_result = await self._send_request(server.name, "tools/list", {})
            if tools_result and "tools" in tools_result:
                for tool_data in tools_result["tools"]:
                    tool = MCPTool(
                        name=f"{server.name}__{tool_data['name']}",
                        description=tool_data.get("description", ""),
                        parameters=tool_data.get("inputSchema", {}),
                        server_name=server.name,
                    )
                    self._tools[tool.name] = tool

                logger.info(f"MCP '{server.name}': {len(tools_result['tools'])} tools discovered")

    async def _send_request(self, server_name: str, method: str, params: dict) -> Optional[dict]:
        """Send a JSON-RPC request to an MCP server."""
        proc = self._processes.get(server_name)
        if not proc or proc.stdin is None:
            return None

        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
            "params": params,
        }

        try:
            data = json.dumps(request) + "\n"
            proc.stdin.write(data.encode())
            await proc.stdin.drain()

            # Read response
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=10)
            if line:
                response = json.loads(line.decode())
                if "error" in response:
                    logger.error(f"MCP error from '{server_name}': {response['error']}")
                    return None
                return response.get("result")
        except asyncio.TimeoutError:
            logger.warning(f"MCP request to '{server_name}' timed out")
        except Exception as e:
            logger.error(f"MCP request failed: {e}")

        return None

    async def _send_notification(self, server_name: str, method: str, params: dict):
        """Send a JSON-RPC notification (no response expected)."""
        proc = self._processes.get(server_name)
        if not proc or proc.stdin is None:
            return

        notification = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }

        try:
            data = json.dumps(notification) + "\n"
            proc.stdin.write(data.encode())
            await proc.stdin.drain()
        except Exception as e:
            logger.error(f"MCP notification failed: {e}")

    async def call_tool(self, tool_name: str, arguments: dict) -> str:
        """Call a tool on an MCP server."""
        tool = self._tools.get(tool_name)
        if not tool:
            return f"Unknown MCP tool: {tool_name}"

        # Extract the actual tool name (remove server prefix)
        actual_name = tool_name.split("__", 1)[1] if "__" in tool_name else tool_name

        result = await self._send_request(tool.server_name, "tools/call", {
            "name": actual_name,
            "arguments": arguments,
        })

        if result and "content" in result:
            texts = []
            for block in result["content"]:
                if block.get("type") == "text":
                    texts.append(block["text"])
            return "\n".join(texts) if texts else str(result)

        return str(result) if result else "MCP tool call failed"

    def get_tools_for_orchestrator(self) -> list[dict]:
        """Get all MCP tools in orchestrator format."""
        tools = []
        for tool in self._tools.values():
            tools.append({
                "name": tool.name,
                "description": f"[MCP:{tool.server_name}] {tool.description}",
                "parameters": tool.parameters,
            })
        return tools

    async def disconnect_all(self):
        """Disconnect from all MCP servers."""
        for name, proc in self._processes.items():
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:
                proc.kill()
            logger.info(f"MCP '{name}' disconnected")
        self._processes.clear()

    def get_info(self) -> dict:
        """Get MCP status."""
        return {
            "configured_servers": len(self.servers),
            "connected": len(self._processes),
            "tools": len(self._tools),
            "server_names": list(self.servers.keys()),
            "tool_names": list(self._tools.keys()),
        }

    @staticmethod
    def create_default_config(config_path: Path) -> None:
        """Create a default mcp.json with example configurations."""
        default = {
            "servers": {
                "filesystem": {
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem", str(Path.home())],
                    "enabled": False,
                    "_comment": "Enable to give Aegis MCP filesystem tools"
                },
            }
        }
        config_path.write_text(json.dumps(default, indent=2))
        logger.info(f"Created default MCP config at {config_path}")
