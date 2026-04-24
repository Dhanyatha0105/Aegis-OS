"""Skills System — shell-based extensible capabilities.

Inspired by OpenClaw's skills system: simple directories containing
a description file (for the LLM) and a run script (for execution).

Directory structure:
    skills/
    ├── weather/
    │   ├── description.md    # LLM reads this to know when/how to use it
    │   └── run.sh            # Executed with arguments
    ├── git-status/
    │   ├── description.md
    │   └── run.sh
    └── ...
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from aegis.core.config import AegisConfig
from aegis.core.guardian import Guardian, ActionRequest

logger = logging.getLogger("aegis.core.skills")


@dataclass
class Skill:
    """A loaded skill with its metadata."""
    name: str
    description: str
    script_path: Path
    directory: Path


class SkillsLoader:
    """Discovers and loads skills from the skills directory.
    
    Skills are shell scripts with description files.
    The descriptions are injected into the system prompt so the
    LLM knows what skills are available and how to invoke them.
    """

    DEFAULT_PATHS = [
        Path.home() / ".aegis" / "skills",
    ]

    def __init__(self, config: AegisConfig, extra_paths: Optional[list[Path]] = None):
        self.config = config
        self.search_paths = list(self.DEFAULT_PATHS)
        if extra_paths:
            self.search_paths.extend(extra_paths)

        # Also check the project's bundled skills
        bundled = Path(__file__).parent.parent / "skills"
        if bundled.exists():
            self.search_paths.insert(0, bundled)

        self.skills: dict[str, Skill] = {}
        self._load_all()

    def _load_all(self) -> None:
        """Discover and load all skills from search paths."""
        for base_path in self.search_paths:
            if not base_path.exists():
                continue

            for skill_dir in sorted(base_path.iterdir()):
                if not skill_dir.is_dir():
                    continue
                if skill_dir.name.startswith("."):
                    continue

                self._load_skill(skill_dir)

        if self.skills:
            logger.info(f"Loaded {len(self.skills)} skills: {list(self.skills.keys())}")
        else:
            logger.debug("No skills found")

    def _load_skill(self, skill_dir: Path) -> None:
        """Load a single skill from a directory."""
        name = skill_dir.name

        # Find description file
        desc_path = None
        for fname in ["description.md", "description.txt", "README.md"]:
            p = skill_dir / fname
            if p.exists():
                desc_path = p
                break

        if not desc_path:
            logger.debug(f"Skipping skill '{name}': no description file")
            return

        # Find run script
        script_path = None
        for fname in ["run.sh", "run.py", "run"]:
            p = skill_dir / fname
            if p.exists():
                script_path = p
                break

        if not script_path:
            logger.debug(f"Skipping skill '{name}': no run script")
            return

        try:
            description = desc_path.read_text().strip()
        except Exception as e:
            logger.warning(f"Failed to read skill '{name}' description: {e}")
            return

        self.skills[name] = Skill(
            name=name,
            description=description,
            script_path=script_path,
            directory=skill_dir,
        )
        logger.debug(f"Loaded skill: {name}")

    def get_system_prompt_section(self) -> str:
        """Generate the system prompt section describing available skills."""
        if not self.skills:
            return ""

        sections = ["## Available Skills\n"]
        sections.append("You can run these skills using the `run_skill` tool:\n")

        for skill in self.skills.values():
            # Take first 3 lines of description for the prompt
            short_desc = "\n".join(skill.description.split("\n")[:3])
            sections.append(f"### {skill.name}\n{short_desc}\n")

        return "\n".join(sections)

    async def run_skill(
        self,
        name: str,
        arguments: str,
        guardian: Guardian,
    ) -> str:
        """Execute a skill's run script.
        
        Args:
            name: Skill name (directory name)
            arguments: Arguments to pass to the script
            guardian: Guardian instance for security check
        """
        skill = self.skills.get(name)
        if not skill:
            available = ", ".join(self.skills.keys()) or "none"
            return f"Unknown skill: '{name}'. Available: {available}"

        # Guardian check
        action = ActionRequest(
            agent_name="skills",
            action_type="run_skill",
            description=f"Run skill '{name}' with args: {arguments}",
            command=f"{skill.script_path} {arguments}",
            metadata={"skill": name, "args": arguments},
        )
        verdict = await guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied skill execution: {verdict.reason}"

        # Determine interpreter — use shlex.quote to prevent injection
        import shlex
        safe_args = shlex.quote(arguments) if arguments else ""
        script = str(skill.script_path)
        if script.endswith(".py"):
            cmd = f"python3 {shlex.quote(script)} {safe_args}"
        elif script.endswith(".sh"):
            cmd = f"bash {shlex.quote(script)} {safe_args}"
        else:
            # Make executable and run directly
            os.chmod(script, 0o755)
            cmd = f"{shlex.quote(script)} {safe_args}"

        try:
            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(skill.directory),
                env={**os.environ, "AEGIS_SKILL": name},
            )

            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=30
            )

            output = stdout.decode("utf-8", errors="replace").strip()
            errors = stderr.decode("utf-8", errors="replace").strip()

            if proc.returncode != 0:
                return f"Skill '{name}' failed (exit {proc.returncode}):\n{errors or output}"

            return output or "(no output)"

        except asyncio.TimeoutError:
            return f"Skill '{name}' timed out (30s limit)"
        except Exception as e:
            return f"Skill '{name}' error: {e}"

    def list_skills(self) -> list[dict]:
        """List all available skills."""
        return [
            {
                "name": s.name,
                "description": s.description[:100],
                "script": str(s.script_path),
            }
            for s in self.skills.values()
        ]
