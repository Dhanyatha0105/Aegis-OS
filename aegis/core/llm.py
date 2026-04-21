"""Aegis LLM interface — pluggable provider with automatic fallback."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.llm")


@dataclass
class ToolCall:
    """Represents a tool call requested by the LLM."""
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMMessage:
    """A message in the conversation."""
    role: str  # "system", "user", "assistant", "tool"
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: Optional[str] = None
    name: Optional[str] = None


@dataclass
class LLMResponse:
    """Response from the LLM."""
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""
    stop_reason: str = ""

    @property
    def has_tool_calls(self) -> bool:
        return len(self.tool_calls) > 0


class LLMProvider:
    """Base class for LLM providers."""

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        raise NotImplementedError

    async def close(self):
        pass


class ClaudeProvider(LLMProvider):
    """Anthropic Claude provider."""

    def __init__(self, api_key: str, model: str = "claude-sonnet-4-20250514"):
        import anthropic
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        # Separate system message
        system_msg = ""
        api_messages = []
        for msg in messages:
            if msg.role == "system":
                system_msg = msg.content
            elif msg.role == "tool":
                api_messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": msg.tool_call_id,
                        "content": msg.content,
                    }],
                })
            elif msg.role == "assistant" and msg.tool_calls:
                content: list[dict[str, Any]] = []
                if msg.content:
                    content.append({"type": "text", "text": msg.content})
                for tc in msg.tool_calls:
                    content.append({
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.arguments,
                    })
                api_messages.append({"role": "assistant", "content": content})
            else:
                api_messages.append({"role": msg.role, "content": msg.content})

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": api_messages,
        }
        if system_msg:
            kwargs["system"] = system_msg
        if tools:
            kwargs["tools"] = _convert_tools_to_anthropic(tools)

        response = await self.client.messages.create(**kwargs)

        # Parse response
        content_text = ""
        tool_calls = []
        for block in response.content:
            if block.type == "text":
                content_text += block.text
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id,
                    name=block.name,
                    arguments=block.input if isinstance(block.input, dict) else {},
                ))

        return LLMResponse(
            content=content_text,
            tool_calls=tool_calls,
            usage={"input": response.usage.input_tokens, "output": response.usage.output_tokens},
            model=self.model,
            stop_reason=response.stop_reason or "",
        )

    async def close(self):
        await self.client.close()


class OpenAIProvider(LLMProvider):
    """OpenAI provider."""

    def __init__(self, api_key: str, model: str = "gpt-4o"):
        import openai
        self.client = openai.AsyncOpenAI(api_key=api_key)
        self.model = model

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        api_messages = []
        for msg in messages:
            if msg.role == "tool":
                api_messages.append({
                    "role": "tool",
                    "content": msg.content,
                    "tool_call_id": msg.tool_call_id,
                })
            elif msg.role == "assistant" and msg.tool_calls:
                api_messages.append({
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [{
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    } for tc in msg.tool_calls],
                })
            else:
                api_messages.append({"role": msg.role, "content": msg.content})

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": api_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]

        response = await self.client.chat.completions.create(**kwargs)
        choice = response.choices[0]

        tool_calls = []
        if choice.message.tool_calls:
            for tc in choice.message.tool_calls:
                tool_calls.append(ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=json.loads(tc.function.arguments),
                ))

        return LLMResponse(
            content=choice.message.content or "",
            tool_calls=tool_calls,
            usage={
                "input": response.usage.prompt_tokens if response.usage else 0,
                "output": response.usage.completion_tokens if response.usage else 0,
            },
            model=self.model,
            stop_reason=choice.finish_reason or "",
        )

    async def close(self):
        await self.client.close()


class GitHubModelsProvider(LLMProvider):
    """GitHub Models API provider — uses Copilot Pro credits via OpenAI-compatible endpoint.

    Endpoint: https://models.github.ai/inference
    Auth: GitHub PAT with models:read scope (GITHUB_TOKEN env var)
    Models: openai/claude-sonnet-4.6, openai/gpt-4o, etc.
    """

    ENDPOINT = "https://models.github.ai/inference"
    DEFAULT_MODEL = "gpt-4o"

    def __init__(self, token: str, model: str | None = None):
        import openai
        self.model = model or self.DEFAULT_MODEL
        self.client = openai.AsyncOpenAI(
            api_key=token,
            base_url=self.ENDPOINT,
        )
        logger.info(f"GitHub Models provider initialized: {self.model} via {self.ENDPOINT}")

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        # Reuse OpenAI message format (GitHub Models API is OpenAI-compatible)
        api_messages = []
        for msg in messages:
            if msg.role == "tool":
                api_messages.append({
                    "role": "tool",
                    "content": msg.content,
                    "tool_call_id": msg.tool_call_id,
                })
            elif msg.role == "assistant" and msg.tool_calls:
                api_messages.append({
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [{
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    } for tc in msg.tool_calls],
                })
            else:
                api_messages.append({"role": msg.role, "content": msg.content})

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": api_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]

        response = await self.client.chat.completions.create(**kwargs)
        choice = response.choices[0]

        tool_calls = []
        if choice.message.tool_calls:
            for tc in choice.message.tool_calls:
                tool_calls.append(ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=json.loads(tc.function.arguments),
                ))

        return LLMResponse(
            content=choice.message.content or "",
            tool_calls=tool_calls,
            usage={
                "input": response.usage.prompt_tokens if response.usage else 0,
                "output": response.usage.completion_tokens if response.usage else 0,
            },
            model=self.model,
            stop_reason=choice.finish_reason or "",
        )

    async def close(self):
        await self.client.close()


class CopilotProxyProvider(LLMProvider):
    """GitHub Copilot via native device-flow auth — full 64K-128K context.
    
    Implements the same OAuth device flow that VS Code uses:
    1. Request device code from GitHub
    2. User authorizes at github.com/login/device
    3. Exchange for a Copilot-specific bearer token
    4. Call the Copilot API at api.individual.githubcopilot.com
    
    No external proxy needed.
    """

    # VS Code Copilot Chat OAuth App client ID
    GITHUB_CLIENT_ID = "Iv1.b507a08c87ecfe98"
    COPILOT_API = "https://api.individual.githubcopilot.com"
    DEFAULT_MODEL = "gpt-4o"
    TOKEN_FILE = Path.home() / ".aegis" / "copilot_token.json"

    def __init__(self, model: str | None = None):
        self.model = model or self.DEFAULT_MODEL
        self._copilot_token: str | None = None
        self._token_expires: float = 0
        self._gh_user_token: str | None = None
        self.client: Any = None
        logger.info(f"Copilot provider: {self.model} (native device-flow auth)")

    async def _ensure_auth(self):
        """Ensure we have a valid Copilot bearer token."""
        import time
        now = time.time()

        # Check if we have a valid cached token
        if self._copilot_token and now < self._token_expires - 60:
            return

        # Try loading saved gh user token
        if not self._gh_user_token:
            self._gh_user_token = self._load_saved_token()

        # If no saved token, do device flow
        if not self._gh_user_token:
            self._gh_user_token = await self._device_flow_auth()
            self._save_token(self._gh_user_token)

        # Exchange gh user token for Copilot bearer token
        await self._get_copilot_token()

    def _load_saved_token(self) -> str | None:
        """Load saved GitHub user token from disk."""
        try:
            if self.TOKEN_FILE.exists():
                data = json.loads(self.TOKEN_FILE.read_text())
                return data.get("gh_user_token")
        except Exception as e:
            logger.debug(f"Failed to load saved token: {e}")
        return None

    def _save_token(self, token: str):
        """Save GitHub user token to disk."""
        try:
            self.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.TOKEN_FILE.write_text(json.dumps({"gh_user_token": token}))
            import os
            os.chmod(self.TOKEN_FILE, 0o600)
        except Exception as e:
            logger.warning(f"Failed to save token: {e}")

    async def _device_flow_auth(self) -> str:
        """Run GitHub OAuth device flow to get a user token."""
        import urllib.request, urllib.parse, time

        # Step 1: Request device code
        data = urllib.parse.urlencode({
            "client_id": self.GITHUB_CLIENT_ID,
            "scope": "read:user"
        }).encode()
        req = urllib.request.Request(
            "https://github.com/login/device/code",
            data=data,
            headers={"Accept": "application/json"}
        )
        resp = json.loads(urllib.request.urlopen(req).read())
        device_code = resp["device_code"]
        user_code = resp["user_code"]
        verification_uri = resp["verification_uri"]
        interval = resp.get("interval", 5)

        # Step 2: Prompt user (use stderr to bypass readline buffering)
        import sys
        sys.stderr.write(f"\n{'='*50}\n")
        sys.stderr.write(f"🔐 GitHub Copilot Authentication Required\n")
        sys.stderr.write(f"{'='*50}\n")
        sys.stderr.write(f"\n  1. Go to: {verification_uri}\n")
        sys.stderr.write(f"  2. Enter code: {user_code}\n")
        sys.stderr.write(f"\n  Waiting for authorization...\n")
        sys.stderr.write(f"{'='*50}\n\n")
        sys.stderr.flush()

        # Step 3: Poll for authorization
        while True:
            time.sleep(interval)
            poll_data = urllib.parse.urlencode({
                "client_id": self.GITHUB_CLIENT_ID,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code"
            }).encode()
            poll_req = urllib.request.Request(
                "https://github.com/login/oauth/access_token",
                data=poll_data,
                headers={"Accept": "application/json"}
            )
            try:
                poll_resp = json.loads(urllib.request.urlopen(poll_req).read())
                if "access_token" in poll_resp:
                    print("  ✅ Authorized! Copilot access granted.\n")
                    return poll_resp["access_token"]
                elif poll_resp.get("error") == "authorization_pending":
                    continue
                elif poll_resp.get("error") == "slow_down":
                    interval += 5
                    continue
                else:
                    raise ValueError(f"Auth failed: {poll_resp}")
            except Exception as e:
                if "authorization_pending" in str(e):
                    continue
                raise

    # Headers required by GitHub Copilot API
    EDITOR_HEADERS = {
        "Editor-Version": "vscode/1.96.2",
        "Editor-Plugin-Version": "copilot-chat/0.26.7",
        "User-Agent": "GithubCopilot/1.0",
    }
    COPILOT_HEADERS = {
        "Copilot-Integration-Id": "vscode-chat",
        "Openai-Organization": "github-copilot",
        "Openai-Intent": "conversation-panel",
    }

    async def _get_copilot_token(self):
        """Exchange GitHub user token for a Copilot session token via /v2/token."""
        import urllib.request, time

        # Exchange ghu_ token for a Copilot session token
        headers = {
            "Authorization": f"token {self._gh_user_token}",
            "Accept": "application/json",
            **self.EDITOR_HEADERS,
        }
        req = urllib.request.Request(
            "https://api.github.com/copilot_internal/v2/token",
            headers=headers,
        )
        try:
            token_data = json.loads(urllib.request.urlopen(req, timeout=10).read())
            session_token = token_data["token"]
            expires_at = token_data.get("expires_at", 0)
            api_url = token_data.get("endpoints", {}).get("api", self.COPILOT_API)
            logger.info(f"Copilot session token obtained (expires {expires_at})")
            logger.info(f"Copilot API: {api_url}")
        except Exception as e:
            # Invalidate saved token if exchange fails
            if self.TOKEN_FILE.exists():
                self.TOKEN_FILE.unlink()
            self._gh_user_token = None
            raise ValueError(
                f"Copilot token exchange failed: {e}\n"
                "Your token may have expired. Restart Aegis to re-authenticate."
            )

        # Build AsyncOpenAI client pointing at the Copilot API
        import openai
        self.client = openai.AsyncOpenAI(
            api_key=session_token,
            base_url=api_url,
            default_headers={
                **self.EDITOR_HEADERS,
                **self.COPILOT_HEADERS,
            },
        )
        self._copilot_token = session_token
        self._token_expires = float(expires_at) if expires_at else time.time() + 1800

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        await self._ensure_auth()

        api_messages = []
        for msg in messages:
            if msg.role == "tool":
                api_messages.append({
                    "role": "tool",
                    "content": msg.content,
                    "tool_call_id": msg.tool_call_id,
                })
            elif msg.role == "assistant" and msg.tool_calls:
                api_messages.append({
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [{
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                    } for tc in msg.tool_calls],
                })
            else:
                api_messages.append({"role": msg.role, "content": msg.content})

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": api_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]

        # Retry with backoff for transient failures
        import asyncio
        last_error = None
        for attempt in range(3):
            try:
                response = await asyncio.wait_for(
                    self.client.chat.completions.create(**kwargs),
                    timeout=60,
                )
                break  # Success
            except asyncio.TimeoutError:
                last_error = TimeoutError("Copilot API timeout (60s)")
                logger.warning(f"Copilot API timeout (attempt {attempt+1}/3)")
            except Exception as e:
                last_error = e
                err_str = str(e)
                # Re-auth on 401/403 (expired session token)
                if "401" in err_str or "403" in err_str or "forbidden" in err_str.lower():
                    logger.info("Session token expired, refreshing...")
                    self._copilot_token = None
                    self._token_expires = 0
                    await self._ensure_auth()
                    # Rebuild kwargs won't help since client is rebuilt in _ensure_auth
                else:
                    logger.warning(f"Copilot API error (attempt {attempt+1}/3): {e}")
            if attempt < 2:
                await asyncio.sleep(2 ** attempt)
        else:
            raise last_error or RuntimeError("Copilot API failed after 3 retries")
        choice = response.choices[0]

        tool_calls = []
        if choice.message.tool_calls:
            for tc in choice.message.tool_calls:
                tool_calls.append(ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=json.loads(tc.function.arguments),
                ))

        return LLMResponse(
            content=choice.message.content or "",
            tool_calls=tool_calls,
            usage={
                "input": response.usage.prompt_tokens if response.usage else 0,
                "output": response.usage.completion_tokens if response.usage else 0,
            },
            model=self.model,
            stop_reason=choice.finish_reason or "",
        )

    async def close(self):
        if self.client:
            await self.client.close()


class OllamaProvider(LLMProvider):
    """Local Ollama provider."""

    def __init__(self, host: str = "http://localhost:11434", model: str = "llama3.2"):
        self.host = host
        self.model = model

    async def chat(
        self,
        messages: list[LLMMessage],
        tools: Optional[list[dict]] = None,
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> LLMResponse:
        try:
            import ollama
        except ImportError:
            raise ImportError("Install ollama: pip install aegis-ai[local-llm]")

        client = ollama.AsyncClient(host=self.host)
        api_messages = [{"role": m.role, "content": m.content} for m in messages]

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": api_messages,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if tools:
            kwargs["tools"] = [{"type": "function", "function": t} for t in tools]

        response = await client.chat(**kwargs)

        tool_calls = []
        if hasattr(response, "message") and hasattr(response.message, "tool_calls"):
            if response.message.tool_calls:
                for i, tc in enumerate(response.message.tool_calls):
                    tool_calls.append(ToolCall(
                        id=f"ollama_{i}",
                        name=tc.function.name,
                        arguments=tc.function.arguments if isinstance(tc.function.arguments, dict) else {},
                    ))

        content = ""
        if hasattr(response, "message") and hasattr(response.message, "content"):
            content = response.message.content or ""

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            model=self.model,
            stop_reason="stop",
        )

def create_provider(config: AegisConfig) -> LLMProvider:
    """Create an LLM provider from config.
    
    Priority: copilot > github > claude > openai > ollama.
    'auto' tries copilot first, falls back to github.
    """
    import os
    provider = config.llm.provider.lower()

    # Copilot: native device-flow auth (full 64K-128K context)
    if provider in ("copilot", "auto"):
        try:
            model = config.llm.model if config.llm.model != "gpt-4o" else None
            return CopilotProxyProvider(model=model)
        except Exception as e:
            if provider == "copilot":
                raise
            logger.info(f"Copilot auth not available ({e}), trying GitHub Models API...")
            provider = "github"  # Fall through

    if provider == "github":
        token = config.llm.api_key or os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise ValueError(
                "GitHub Models provider requires GITHUB_TOKEN.\n"
                "Set it with: export GITHUB_TOKEN='ghp_xxxxx'\n"
                "Get one at: https://github.com/settings/tokens?type=beta (enable Models → Read)"
            )
        model = config.llm.model if config.llm.model != "claude-sonnet-4-20250514" else None
        return GitHubModelsProvider(token=token, model=model)

    elif provider == "claude":
        api_key = config.llm.api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            logger.warning("No Anthropic API key found, falling back to Ollama")
            return OllamaProvider(host=config.llm.ollama_host, model=config.llm.fallback_model)
        return ClaudeProvider(api_key=api_key, model=config.llm.model)

    elif provider == "openai":
        api_key = config.llm.api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            logger.warning("No OpenAI API key found, falling back to Ollama")
            return OllamaProvider(host=config.llm.ollama_host, model=config.llm.fallback_model)
        return OpenAIProvider(api_key=api_key, model=config.llm.model)

    elif provider == "ollama":
        return OllamaProvider(host=config.llm.ollama_host, model=config.llm.model)

    else:
        raise ValueError(f"Unknown LLM provider: {provider}. Valid: copilot, auto, github, claude, openai, ollama")


def _convert_tools_to_anthropic(tools: list[dict]) -> list[dict]:
    """Convert OpenAI-style tool schemas to Anthropic format."""
    anthropic_tools = []
    for tool in tools:
        anthropic_tools.append({
            "name": tool["name"],
            "description": tool.get("description", ""),
            "input_schema": tool.get("parameters", {"type": "object", "properties": {}}),
        })
    return anthropic_tools
