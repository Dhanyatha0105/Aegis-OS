"""Web Research Agent — search the web and read pages.

Uses DuckDuckGo for free, no-API-key search and
urllib/BeautifulSoup for content extraction.
All operations are read-only → Guardian classifies as SAFE.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse
import urllib.request
from typing import Optional

from aegis.core.config import AegisConfig
from aegis.core.guardian import Guardian, ActionRequest
from aegis.core.orchestrator import BaseAgent, AgentTool

logger = logging.getLogger("aegis.agents.web")


class WebAgent(BaseAgent):
    """Agent for web research — search and read web content."""

    name = "web"
    description = "Search the web and read web pages"

    def get_tools(self) -> list[AgentTool]:
        return [
            AgentTool(
                name="web_search",
                description="Search the web using DuckDuckGo. Returns titles, URLs, and snippets. Use this to find information, documentation, tutorials, or any web content.",
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum number of results (default 5, max 10)",
                        },
                    },
                    "required": ["query"],
                },
                handler=self._web_search,
            ),
            AgentTool(
                name="read_url",
                description="Read and extract the main text content from a URL. Returns cleaned text (no HTML). Use for reading articles, documentation, READMEs, etc.",
                parameters={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL to read",
                        },
                        "max_chars": {
                            "type": "integer",
                            "description": "Maximum characters to return (default 5000)",
                        },
                    },
                    "required": ["url"],
                },
                handler=self._read_url,
            ),
        ]

    def get_system_prompt_section(self) -> str:
        return """## Web Agent
You can search the web and read web pages:
- `web_search`: Search DuckDuckGo for any topic. Use for research, finding docs, tutorials.
- `read_url`: Read a URL's content. Use to get article text, documentation, READMEs.
Web operations are read-only and safe."""

    async def _web_search(self, args: dict) -> str:
        """Search DuckDuckGo (free, no API key)."""
        query = args.get("query", "")
        max_results = min(args.get("max_results", 5), 10)

        action = ActionRequest(
            agent_name=self.name,
            action_type="web_search",
            description=f"Search web: '{query}'",
            metadata={"query": query},
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied web search: {verdict.reason}"

        try:
            results = await asyncio.get_event_loop().run_in_executor(
                None, self._ddg_search, query, max_results
            )

            if not results:
                return f"No results found for: {query}"

            output = [f"Search results for: '{query}'\n"]
            for i, r in enumerate(results, 1):
                output.append(f"{i}. **{r['title']}**")
                output.append(f"   URL: {r['url']}")
                output.append(f"   {r['snippet']}\n")

            return "\n".join(output)

        except Exception as e:
            logger.error(f"Web search failed: {e}")
            return f"Search failed: {e}"

    async def _read_url(self, args: dict) -> str:
        """Read and extract text content from a URL."""
        url = args.get("url", "")
        max_chars = args.get("max_chars", 5000)

        # ── Security: block dangerous URL schemes and local addresses ──
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return (
                f"🛡️ Security: URL scheme '{parsed.scheme}://' is blocked. "
                f"Only http:// and https:// URLs are allowed to prevent "
                f"local file access or protocol abuse."
            )

        hostname = parsed.hostname or ""
        BLOCKED_HOSTS = {
            "metadata.google.internal",  # Cloud metadata endpoints
            "169.254.169.254",            # AWS/GCP metadata
        }
        if hostname in BLOCKED_HOSTS:
            return (
                f"🛡️ Security: accessing '{hostname}' is blocked. "
                f"This is a cloud metadata endpoint that could expose credentials."
            )

        action = ActionRequest(
            agent_name=self.name,
            action_type="read_url",
            description=f"Read URL: {url}",
            metadata={"url": url},
        )
        verdict = await self.guardian.evaluate(action)
        if not verdict.approved:
            return f"🛡️ Guardian denied URL read: {verdict.reason}"

        try:
            content = await asyncio.get_event_loop().run_in_executor(
                None, self._fetch_and_extract, url, max_chars
            )
            return content

        except Exception as e:
            logger.error(f"URL read failed: {e}")
            return f"Failed to read {url}: {e}"

    @staticmethod
    def _ddg_search(query: str, max_results: int) -> list[dict]:
        """DuckDuckGo HTML search (no API key needed)."""
        encoded = urllib.parse.quote_plus(query)
        url = f"https://html.duckduckgo.com/html/?q={encoded}"

        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36",
        })

        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        results = []
        
        # Parse DuckDuckGo HTML results
        # Each result is in a div with class "result"
        result_blocks = re.findall(
            r'<a[^>]+class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>'
            r'.*?<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
            html, re.DOTALL
        )

        for href, title, snippet in result_blocks[:max_results]:
            # DuckDuckGo wraps URLs in a redirect
            actual_url = href
            if "uddg=" in actual_url:
                match = re.search(r'uddg=([^&]+)', actual_url)
                if match:
                    actual_url = urllib.parse.unquote(match.group(1))

            clean_title = re.sub(r'<[^>]+>', '', title).strip()
            clean_snippet = re.sub(r'<[^>]+>', '', snippet).strip()

            if clean_title:
                results.append({
                    "title": clean_title,
                    "url": actual_url,
                    "snippet": clean_snippet,
                })

        return results

    @staticmethod
    def _fetch_and_extract(url: str, max_chars: int) -> str:
        """Fetch URL and extract readable text content."""
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
        })

        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        # Simple but effective text extraction
        # Remove script, style, nav, footer content
        for tag in ["script", "style", "nav", "footer", "header", "aside"]:
            html = re.sub(
                rf'<{tag}[^>]*>.*?</{tag}>', '', html,
                flags=re.DOTALL | re.IGNORECASE
            )

        # Remove HTML comments
        html = re.sub(r'<!--.*?-->', '', html, flags=re.DOTALL)

        # Convert common elements to text markers
        html = re.sub(r'<h[1-6][^>]*>(.*?)</h[1-6]>', r'\n## \1\n', html, flags=re.DOTALL)
        html = re.sub(r'<p[^>]*>(.*?)</p>', r'\1\n\n', html, flags=re.DOTALL)
        html = re.sub(r'<li[^>]*>(.*?)</li>', r'- \1\n', html, flags=re.DOTALL)
        html = re.sub(r'<br\s*/?\s*>', '\n', html)

        # Strip remaining HTML tags
        text = re.sub(r'<[^>]+>', ' ', html)

        # Clean up whitespace
        text = re.sub(r'[ \t]+', ' ', text)
        text = re.sub(r'\n{3,}', '\n\n', text)
        text = text.strip()

        # Decode HTML entities
        import html as html_module
        text = html_module.unescape(text)

        if len(text) > max_chars:
            text = text[:max_chars] + f"\n\n... [Truncated at {max_chars} chars]"

        return f"Content from {url}:\n\n{text}"
