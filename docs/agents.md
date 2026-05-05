# Agents

Aegis has 6 specialized agents, each responsible for a domain of OS interaction. All agents extend `BaseAgent` and expose tools that the LLM can call.

---

## Agent Architecture

```python
class BaseAgent:
    name: str           # e.g., "system"
    description: str    # What this agent does
    
    def get_tools(self) -> list[AgentTool]
    def get_system_prompt_section(self) -> str
```

Each tool is defined as:
```python
@dataclass
class AgentTool:
    name: str           # e.g., "run_shell_command"
    description: str    # Shown to the LLM
    parameters: dict    # JSON Schema for arguments
    handler: Callable   # Async function that executes it
```

---

## System Agent (`system_agent.py`)

**Purpose**: System information, process management, and OS-level operations.

| Tool | Description |
|------|-------------|
| `get_system_info` | CPU, memory, disk, OS version, uptime |
| `get_running_processes` | List of running processes with PID, CPU%, memory% |
| `get_disk_usage` | Disk space per mount point |
| `get_network_info` | Network interfaces, IP addresses |
| `get_battery_status` | Battery level and charging state (macOS) |
| `manage_process` | Kill or signal a process by PID |

---

## File Agent (`file_agent.py`)

**Purpose**: File and directory operations with Guardian protection.

| Tool | Description |
|------|-------------|
| `read_file` | Read file contents (text, with size limit) |
| `write_file` | Create or overwrite a file |
| `edit_file` | Search-and-replace within a file |
| `list_directory` | List files/dirs with size, date, permissions |
| `search_files` | Find files by name pattern (glob) |
| `search_file_contents` | Grep-like search within files |
| `get_file_info` | Detailed file metadata (size, type, permissions) |
| `create_directory` | Create directory (with parents) |
| `move_path` | Move/rename file or directory |
| `delete_path` | Delete file or directory (Guardian HIGH risk) |

---

## Shell Agent (`shell_agent.py`)

**Purpose**: Execute shell commands with timeouts and Guardian oversight.

| Tool | Description |
|------|-------------|
| `run_shell_command` | Execute any shell command (30s timeout, Guardian-checked) |
| `run_shell_script` | Execute a multi-line shell script |
| `get_environment_variable` | Read an environment variable |

**Safety**: All commands go through Guardian risk classification. Dangerous commands (sudo, rm, kill) require user confirmation. Forbidden patterns (rm -rf /, dd if=) are always blocked.

---

## Web Agent (`web_agent.py`)

**Purpose**: Web browsing, searching, and content extraction.

| Tool | Description |
|------|-------------|
| `web_search` | Search the web using DuckDuckGo (no API key needed) |
| `fetch_webpage` | Fetch and extract text content from a URL |
| `download_file` | Download a file from a URL to local disk |

---

## App Agent (`app_agent.py`)

**Purpose**: Application management — launch, quit, list, and interact with apps.

| Tool | Description |
|------|-------------|
| `launch_application` | Open an app by name (macOS: `open -a`, Linux: various) |
| `quit_application` | Quit a running app |
| `list_running_applications` | List all running GUI apps |
| `get_frontmost_application` | Get the currently focused app |
| `set_system_volume` | Set system volume (0-100) |
| `toggle_dark_mode` | Toggle system dark/light mode |
| `set_brightness` | Set display brightness |
| `take_screenshot` | Capture screen to file |
| `send_notification` | Show a system notification |
| `open_url` | Open URL in default browser |
| `send_keystrokes` | Simulate keyboard input |

**Platform Support**: Uses AppleScript on macOS, D-Bus/xdotool on Linux.

---

## Automation Agent (`automation_agent.py`)

**Purpose**: Workflow automation, scheduling, and batch operations.

| Tool | Description |
|------|-------------|
| `create_automation` | Create a reusable automation script |
| `run_automation` | Execute a saved automation |
| `list_automations` | List all saved automations |
| `schedule_task` | Schedule a command to run at a specific time |
| `batch_file_operation` | Perform operations on multiple files at once |
| `watch_directory` | Monitor a directory for changes |

---

## How Agents Are Registered

In `Orchestrator._register_default_agents()`:

```python
agent_classes = {
    "system": SystemAgent,
    "file": FileAgent,
    "shell": ShellAgent,
    "web": WebAgent,
    "app": AppAgent,
    "automation": AutomationAgent,
}

for name in config.enabled_agents:
    agent = agent_classes[name](config, guardian)
    self.agents[name] = agent
```

Only agents listed in `enabled_agents` config are loaded. Each agent's tools are collected and sent to the LLM as available function calls.
