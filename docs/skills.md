# Skills System

Skills are extensible, drop-in shell scripts that give Aegis new capabilities without code changes.

---

## How It Works

1. **Discovery**: On startup, `SkillsLoader` scans skill directories for folders containing `description.md` + `run.sh` 
2. **Prompt Injection**: Skill descriptions are added to the system prompt so the LLM knows what's available
3. **Execution**: When the LLM calls `run_skill`, the Guardian checks it, then the script is executed
4. **Output**: Script stdout is returned to the LLM as the tool result

---

## Directory Structure

```
aegis/skills/              # Bundled skills
├── weather/
│   ├── description.md     # LLM reads this to know when/how to use it
│   └── run.sh             # Executed with arguments
├── git-status/
│   ├── description.md
│   └── run.sh
└── system-cleanup/
    ├── description.md
    └── run.sh

~/.aegis/skills/           # User custom skills (also scanned)
└── my-skill/
    ├── description.md
    └── run.sh
```

---

## Creating a Skill

### 1. Create the directory

```bash
mkdir -p ~/.aegis/skills/my-skill
```

### 2. Write `description.md`

This is what the LLM sees. Be clear about when and how to use it:

```markdown
# My Skill

Use this skill when the user asks about X.

**Arguments**: Pass the query as a single argument.

**Examples**:
- "check my git status" → run_skill("git-status", "")
- "what's the weather in Tokyo" → run_skill("weather", "Tokyo")
```

### 3. Write `run.sh`

```bash
#!/bin/bash
# Arguments are passed as $1, $2, etc.
echo "Result: $1"
```

Make it executable: `chmod +x run.sh`

### Supported Script Types

| File | Interpreter |
|------|-------------|
| `run.sh` | `bash` |
| `run.py` | `python3` |
| `run` | Direct execution (must be executable) |

---

## Bundled Skills

### weather
Fetches weather data for a given location using `curl` and `wttr.in`.

### git-status
Shows the git status of the current directory or a specified path.

### system-cleanup
Finds and reports large files, old caches, and system cleanup opportunities.

---

## Security

All skill executions go through the Guardian:
- Action type: `run_skill`
- Risk classification based on command content
- Arguments are `shlex.quote()`-escaped to prevent injection
- 30-second timeout on script execution
- Scripts run with `AEGIS_SKILL` environment variable set

---

## Search Paths

Skills are loaded from (in order):

1. `aegis/skills/` — Bundled with the package
2. `~/.aegis/skills/` — User custom skills
3. Any additional paths passed via `extra_paths`
