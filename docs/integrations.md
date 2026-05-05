# Integrations

## GitHub Copilot (Native Auth)

Aegis integrates directly with GitHub Copilot using the same OAuth device flow that VS Code uses. This provides **free access** to GPT-4o with 64K-128K context windows.

### Authentication Flow

```
1. aegis starts with provider=auto (or copilot)
2. Check ~/.aegis/copilot_token for saved GitHub token
3. If not found → GitHub Device Flow:
   a. POST https://github.com/login/device/code
      → Returns device_code + user_code + verification_uri
   b. User opens https://github.com/login/device
   c. User enters the code (shown in terminal)
   d. Poll POST https://github.com/login/oauth/access_token
      → Returns access_token when approved
   e. Save token to ~/.aegis/copilot_token
4. Exchange GitHub token for Copilot session token:
   GET https://api.github.com/copilot_internal/v2/token
   → Returns bearer token (expires in ~30 min, auto-refreshes)
5. Chat via POST https://api.individual.githubcopilot.com/chat/completions
   → OpenAI-compatible API with tool calling support
```

### Client ID

Uses Copilot's official VS Code client ID:
```
Iv1.b507a08c87ecfe98
```

### Headers

Required headers for Copilot API calls:
```
Authorization: Bearer <copilot_token>
Editor-Version: vscode/1.95.0
Editor-Plugin-Version: copilot/1.0.0
Copilot-Integration-Id: vscode-chat
```

### Token Persistence

- GitHub user token saved to `~/.aegis/copilot_token`
- Copilot session token cached in memory (expires ~30 min)
- Auto-refreshes on expiry with retry logic
- Exponential backoff on API failures

### Requirements

- Active GitHub Copilot subscription (Individual or Business)
- No API keys needed — uses browser-based authentication

---

## Configuration

```yaml
llm:
  provider: copilot    # Use Copilot explicitly
  # or
  provider: auto       # Auto-detect (prefers Copilot if available)
  model: gpt-4o        # Default model
```

### Environment Variables

| Variable | Provider |
|----------|----------|
| *(none needed)* | Copilot (device flow auth) |
| `OPENAI_API_KEY` | OpenAI |
| `ANTHROPIC_API_KEY` | Claude |
| `GITHUB_TOKEN` | GitHub Models |
| `OLLAMA_HOST` | Ollama (default: localhost:11434) |
