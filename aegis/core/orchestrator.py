"""Aegis Orchestrator — The central intelligence that routes user intent to agents.

This is the main loop: User → Orchestrator → Agent → Guardian → Execute → Response.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from aegis.core.config import AegisConfig, get_platform
from aegis.core.llm import LLMMessage, LLMResponse, LLMProvider, ToolCall, create_provider
from aegis.core.guardian import Guardian, ActionRequest, RiskLevel
from aegis.core.memory import MemoryStore
from aegis.core.enhanced_memory import EnhancedMemory
from aegis.core.loop_detection import LoopDetector
from aegis.core.learning import LearningModule

logger = logging.getLogger("aegis.orchestrator")

# Maximum iterations in the agent loop to prevent infinite loops
MAX_TOOL_ITERATIONS = 15


@dataclass
class AgentTool:
    """A tool that an agent exposes to the LLM."""
    name: str
    description: str
    parameters: dict  # JSON Schema
    handler: Any  # async callable(args) -> str


class BaseAgent:
    """Base class for all Aegis agents."""

    name: str = "base"
    description: str = "Base agent"

    def __init__(self, config: AegisConfig, guardian: Guardian):
        self.config = config
        self.guardian = guardian

    def get_tools(self) -> list[AgentTool]:
        """Return the tools this agent provides."""
        raise NotImplementedError

    def get_system_prompt_section(self) -> str:
        """Return a section to add to the system prompt."""
        return ""


class Orchestrator:
    """Central intelligence — manages the conversation loop and dispatches to agents."""

    def __init__(self, config: AegisConfig):
        self.config = config
        self.provider: LLMProvider = create_provider(config)
        self.guardian = Guardian(config)
        self.memory = MemoryStore(config)
        self.enhanced_memory = EnhancedMemory(config)
        self.agents: dict[str, BaseAgent] = {}
        self.conversation: list[LLMMessage] = []
        self.platform = get_platform()
        self.loop_detector = LoopDetector(max_iterations=MAX_TOOL_ITERATIONS)
        self.learning = LearningModule(config)

        # Skills system
        try:
            from aegis.core.skills_loader import SkillsLoader
            self.skills = SkillsLoader(config)
        except Exception as e:
            logger.warning(f"Skills loader failed: {e}")
            self.skills = None

        # MCP client (optional)
        self.mcp = None
        try:
            from aegis.integrations import MCPClient
            self.mcp = MCPClient(config)
        except Exception as e:
            logger.debug(f"MCP client not available: {e}")

        self._register_default_agents()

        # Detect if provider has large context (copilot-proxy = 64K+)
        from aegis.core.llm import CopilotProxyProvider
        self._large_context = isinstance(self.provider, CopilotProxyProvider)

    def _register_default_agents(self):
        """Register the enabled agents."""
        from aegis.agents.system_agent import SystemAgent
        from aegis.agents.file_agent import FileAgent
        from aegis.agents.shell_agent import ShellAgent
        from aegis.agents.web_agent import WebAgent
        from aegis.agents.app_agent import AppAgent
        from aegis.agents.automation_agent import AutomationAgent

        agent_map = {
            "system": SystemAgent,
            "file": FileAgent,
            "shell": ShellAgent,
            "web": WebAgent,
            "app": AppAgent,
            "automation": AutomationAgent,
        }

        for name in self.config.enabled_agents:
            if name in agent_map:
                agent = agent_map[name](self.config, self.guardian)
                self.agents[name] = agent
                logger.info(f"Registered agent: {name}")

    # Maximum characters for tool results (prevents token overflow)
    _MAX_TOOL_RESULT_CHARS = 1500
    # Maximum conversation messages to keep (system + recent turns)
    _MAX_CONVERSATION_MESSAGES = 10

    def _build_system_prompt(self) -> str:
        """Build the system prompt with agent capabilities."""
        skills_list = ""
        if self.skills and self.skills.skills:
            skills_list = f"\nAvailable skills: {', '.join(self.skills.skills.keys())}. Use run_skill tool."

        # Rich prompt for large context providers
        if self._large_context:
            agent_sections = []
            for agent in self.agents.values():
                section = agent.get_system_prompt_section()
                if section:
                    agent_sections.append(section)
            agents_info = "\n\n".join(agent_sections) if agent_sections else ""
            prefs = self.memory.get_preferences()
            user_context = f"\n\nUser preferences: {json.dumps(prefs)}" if prefs else ""
            learning_context = self.learning.get_system_prompt_context()

            return f"""You are Aegis, an AI assistant deeply integrated with the user's {self.platform} operating system.
You can control the system, manage files, execute commands, and interact with applications.

CORE PRINCIPLES:
1. Be helpful, accurate, and proactive
2. Every action you take goes through the Guardian security layer — you CANNOT bypass it
3. Explain what you're about to do before doing it
4. If something fails, explain why and suggest alternatives
5. Remember user preferences and adapt to their workflow

PLATFORM: {self.platform}
AVAILABLE AGENTS: {', '.join(self.agents.keys())}

{agents_info}
{skills_list}
{learning_context}
{user_context}

When the user asks you to do something, use the available tools. Always prefer specific tools over generic shell commands.
If you need to run a potentially dangerous command, explain the risk first."""

        # Compact prompt for limited context (GitHub Models 8K)
        return f"""You are Aegis, an AI assistant for {self.platform}. You control the OS, manage files, run commands, and interact with apps.

Rules:
- Use tools proactively when the user asks something actionable
- Every action goes through Guardian security — dangerous commands are blocked
- Be concise but helpful. Prefer specific tools over shell commands
- If something fails, explain why and suggest alternatives

Agents: {', '.join(self.agents.keys())}{skills_list}"""

    def _select_relevant_tools(self, user_message: str) -> list[dict]:
        """Select only relevant tools based on user message to save token budget.
        
        Instead of sending all 24 tools (~2200 tokens), we select 6-10 most likely
        ones (~600-900 tokens), saving ~1300 tokens for conversation.
        """
        all_tools = self._get_all_tools()
        msg_lower = user_message.lower()

        # Keyword → tool name mapping for relevance scoring
        tool_keywords = {
            "get_system_info": ["system", "cpu", "ram", "memory", "uptime", "battery", "os", "info"],
            "list_processes": ["process", "running", "cpu", "kill", "top", "activity"],
            "kill_process": ["kill", "stop", "process", "terminate"],
            "get_disk_usage": ["disk", "storage", "space", "usage", "drive", "free"],
            "search_files": ["search", "find", "file", "where", "locate", "python", ".py", ".js"],
            "read_file": ["read", "show", "content", "open", "file", "cat", "view"],
            "write_file": ["write", "save", "create", "file", "edit", "modify"],
            "list_directory": ["list", "ls", "directory", "folder", "files", "project", "what's in", "desktop"],
            "file_info": ["info", "size", "date", "metadata", "file"],
            "run_command": ["run", "execute", "command", "shell", "terminal", "bash", "echo", "pip", "npm", "git"],
            "explain_command": ["explain", "what does", "command", "help"],
            "web_search": ["search", "google", "web", "look up", "find online", "what is"],
            "read_url": ["url", "website", "page", "link", "http", "fetch"],
            "launch_app": ["open", "launch", "start", "app"],
            "focus_app": ["switch", "focus", "app", "window"],
            "close_app": ["close", "quit", "app", "kill"],
            "list_running_apps": ["running", "apps", "applications", "what's open"],
            "run_skill": ["weather", "git status", "skill", "cleanup"],
        }

        # Score each tool by keyword matches
        scored = []
        for tool in all_tools:
            keywords = tool_keywords.get(tool["name"], [])
            score = sum(1 for kw in keywords if kw in msg_lower)
            # Boost commonly needed tools
            if tool["name"] in ("run_command", "list_directory", "read_file"):
                score += 0.5
            scored.append((score, tool))

        # Sort by relevance, take top 8 (or all if few matched)
        scored.sort(key=lambda x: x[0], reverse=True)
        selected = [t for s, t in scored[:8] if s > 0]

        # Always include at least these core tools
        core_names = {"run_command", "list_directory", "read_file", "get_system_info"}
        selected_names = {t["name"] for t in selected}
        for tool in all_tools:
            if tool["name"] in core_names and tool["name"] not in selected_names:
                selected.append(tool)

        return selected if selected else all_tools[:8]

    def _trim_conversation(self):
        """Trim conversation to fit within token budget while keeping pairs intact.
        
        Strategy: When over budget, keep system prompt + only the most recent
        complete user/assistant exchange. Tool call chains (assistant->tool->...)
        are kept as atomic units to avoid orphaned messages.
        """
        if len(self.conversation) <= self._MAX_CONVERSATION_MESSAGES:
            return

        system = self.conversation[0] if self.conversation and self.conversation[0].role == "system" else None
        rest = self.conversation[1:] if system else self.conversation[:]

        # Walk backward through messages, collecting complete "turns"
        # A turn = user message + everything that follows until the next user message
        turns: list[list[LLMMessage]] = []
        current_turn: list[LLMMessage] = []
        for msg in reversed(rest):
            current_turn.insert(0, msg)
            if msg.role == "user":
                turns.insert(0, current_turn)
                current_turn = []

        # Keep only the last 2 complete turns (user+assistant+tool chains)
        kept_messages: list[LLMMessage] = []
        for turn in turns[-2:]:
            kept_messages.extend(turn)

        if system:
            self.conversation = [system] + kept_messages
        else:
            self.conversation = kept_messages

    def _truncate_tool_result(self, result: str) -> str:
        """Truncate tool results to prevent token overflow."""
        if len(result) <= self._MAX_TOOL_RESULT_CHARS:
            return result
        half = self._MAX_TOOL_RESULT_CHARS // 2
        return result[:half] + f"\n...(truncated {len(result) - self._MAX_TOOL_RESULT_CHARS} chars)...\n" + result[-half:]

    def _get_all_tools(self) -> list[dict]:
        """Collect all tool schemas from all agents + skills."""
        tools = []
        for agent in self.agents.values():
            for tool in agent.get_tools():
                tools.append({
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                })

        # Add skills as a tool if we have any
        if self.skills and self.skills.skills:
            skill_names = list(self.skills.skills.keys())
            tools.append({
                "name": "run_skill",
                "description": (
                    f"Run a skill by name. Available skills: {', '.join(skill_names)}. "
                    f"Skills are pre-built scripts for common tasks."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "skill_name": {
                            "type": "string",
                            "description": f"Skill name: {', '.join(skill_names)}",
                        },
                        "arguments": {
                            "type": "string",
                            "description": "Arguments to pass to the skill",
                        },
                    },
                    "required": ["skill_name"],
                },
            })
        # Add MCP tools if available
        if self.mcp:
            tools.extend(self.mcp.get_tools_for_orchestrator())

        return tools

    def _get_tool_handler(self, tool_name: str) -> Optional[AgentTool]:
        """Find the handler for a tool by name."""
        for agent in self.agents.values():
            for tool in agent.get_tools():
                if tool.name == tool_name:
                    return tool
        return None

    async def chat(self, user_message: str) -> str:
        """Main entry point — process a user message and return a response.
        
        This runs the full agent loop:
        1. Send message + tools to LLM
        2. If LLM wants to call tools → Guardian check → execute → feed results back
        3. Repeat until LLM produces a final text response
        """
        # Add user message
        self.conversation.append(LLMMessage(role="user", content=user_message))

        # Ensure system prompt is present
        if not self.conversation or self.conversation[0].role != "system":
            self.conversation.insert(0, LLMMessage(role="system", content=self._build_system_prompt()))
        else:
            # Update system prompt with latest context
            self.conversation[0] = LLMMessage(role="system", content=self._build_system_prompt())

        # Select tools: all for copilot (64K), selective for github (8K)
        if self._large_context:
            tools = self._get_all_tools()
        else:
            tools = self._select_relevant_tools(user_message)
        iterations = 0
        self.loop_detector.reset()  # Reset for new conversation turn

        while iterations < MAX_TOOL_ITERATIONS:
            iterations += 1

            # Trim conversation only for limited-context providers
            if not self._large_context:
                self._trim_conversation()

            # Call LLM
            try:
                response = await self.provider.chat(
                    messages=self.conversation,
                    tools=tools if tools else None,
                    temperature=self.config.llm.temperature,
                    max_tokens=self.config.llm.max_tokens,
                )
            except Exception as e:
                logger.error(f"LLM call failed: {e}")
                error_msg = f"I encountered an error communicating with the AI model: {e}"
                self.conversation.append(LLMMessage(role="assistant", content=error_msg))
                return error_msg

            # If no tool calls, we have the final response
            if not response.has_tool_calls:
                self.conversation.append(LLMMessage(role="assistant", content=response.content))
                return response.content

            # Process tool calls through Guardian
            self.conversation.append(LLMMessage(
                role="assistant",
                content=response.content,
                tool_calls=response.tool_calls,
            ))

            for tool_call in response.tool_calls:
                # Loop detection check
                loop_msg = self.loop_detector.record_call(tool_call.name, tool_call.arguments)
                if loop_msg:
                    logger.warning(f"🔄 {loop_msg}")
                    self.conversation.append(LLMMessage(
                        role="tool",
                        content=f"⚠️ LOOP DETECTED: {loop_msg}. Please try a different approach or report what you've found so far.",
                        tool_call_id=tool_call.id,
                        name=tool_call.name,
                    ))
                    continue

                result = await self._execute_tool_call(tool_call)

                # Record for learning
                agent_name = tool_call.name.split("_")[0] if "_" in tool_call.name else "unknown"
                self.learning.record_tool_use(tool_call.name, agent_name)

                # Truncate tool results only for limited-context providers
                result_content = result if self._large_context else self._truncate_tool_result(result)
                self.conversation.append(LLMMessage(
                    role="tool",
                    content=result_content,
                    tool_call_id=tool_call.id,
                    name=tool_call.name,
                ))

        # End of turn — record sequence for learning
        self.learning.end_conversation_turn()

        # Safety: hit max iterations
        overflow_msg = "I've reached the maximum number of steps for this task. Here's what I've done so far."
        self.conversation.append(LLMMessage(role="assistant", content=overflow_msg))
        return overflow_msg

    async def _execute_tool_call(self, tool_call: ToolCall) -> str:
        """Execute a single tool call, going through the Guardian."""
        # Handle skills specially
        if tool_call.name == "run_skill" and self.skills:
            skill_name = tool_call.arguments.get("skill_name", "")
            skill_args = tool_call.arguments.get("arguments", "")
            return await self.skills.run_skill(skill_name, skill_args, self.guardian)

        tool = self._get_tool_handler(tool_call.name)
        if not tool:
            return f"Error: Unknown tool '{tool_call.name}'"

        try:
            result = await tool.handler(tool_call.arguments)
            return str(result)
        except PermissionError as e:
            return f"🛡️ Guardian denied this action: {e}"
        except Exception as e:
            logger.error(f"Tool execution failed [{tool_call.name}]: {e}")
            return f"Error executing {tool_call.name}: {e}"

    def reset_conversation(self):
        """Clear conversation history (keeping system prompt)."""
        self.conversation = []

    async def shutdown(self):
        """Clean shutdown."""
        # Save conversation to memory
        if len(self.conversation) > 1:
            messages = [{"role": m.role, "content": m.content} for m in self.conversation if m.role != "system"]
            self.memory.save_conversation(messages)

        # Save learning data
        self.learning._save()

        # Disconnect MCP
        if self.mcp:
            await self.mcp.disconnect_all()

        await self.provider.close()
        logger.info("Aegis shut down cleanly")
