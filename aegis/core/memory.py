"""Aegis Memory System — persistent context across conversations.

Uses local Markdown files for human-readable storage
and ChromaDB for semantic vector search.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.memory")


class MemoryStore:
    """Persistent memory with both text and semantic search."""

    def __init__(self, config: AegisConfig):
        self.config = config
        self.memory_dir = config.get_memory_dir()
        self._chroma_client = None
        self._collection = None

    def _ensure_chroma(self):
        """Lazily initialize ChromaDB."""
        if self._chroma_client is None:
            try:
                import chromadb
                persist_dir = str(self.memory_dir / "chroma")
                self._chroma_client = chromadb.PersistentClient(path=persist_dir)
                self._collection = self._chroma_client.get_or_create_collection(
                    name="aegis_memory",
                    metadata={"hnsw:space": "cosine"},
                )
            except ImportError:
                logger.warning("ChromaDB not installed — semantic search disabled")
            except Exception as e:
                logger.error(f"Failed to initialize ChromaDB: {e}")

    # ── Conversation History ───────────────────────────────────────────

    def save_conversation(self, messages: list[dict], session_id: str = "default") -> Path:
        """Save conversation messages to a Markdown file."""
        conv_dir = self.memory_dir / "conversations"
        conv_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filepath = conv_dir / f"{session_id}_{timestamp}.md"

        lines = [f"# Conversation — {session_id}\n", f"**Date**: {datetime.now().isoformat()}\n\n"]
        for msg in messages:
            role = msg.get("role", "unknown").upper()
            content = msg.get("content", "")
            lines.append(f"## {role}\n\n{content}\n\n")

        filepath.write_text("".join(lines))
        logger.debug(f"Saved conversation to {filepath}")
        return filepath

    # ── Notes / Knowledge Base ─────────────────────────────────────────

    def save_note(self, title: str, content: str, tags: Optional[list[str]] = None) -> Path:
        """Save a note to the knowledge base."""
        notes_dir = self.memory_dir / "notes"
        notes_dir.mkdir(parents=True, exist_ok=True)

        # Sanitize filename
        safe_title = "".join(c if c.isalnum() or c in "-_ " else "" for c in title).strip()
        safe_title = safe_title.replace(" ", "_").lower()
        filepath = notes_dir / f"{safe_title}.md"

        tag_str = ", ".join(tags) if tags else ""
        header = f"# {title}\n\n**Tags**: {tag_str}\n**Updated**: {datetime.now().isoformat()}\n\n"
        filepath.write_text(header + content)

        # Index in ChromaDB for semantic search
        self._index_document(
            doc_id=f"note_{safe_title}",
            content=f"{title}\n{content}",
            metadata={"type": "note", "title": title, "tags": tag_str},
        )

        logger.debug(f"Saved note: {title}")
        return filepath

    def search_notes(self, query: str, n_results: int = 5) -> list[dict]:
        """Semantic search over notes."""
        self._ensure_chroma()
        if not self._collection:
            return self._fallback_search(query, n_results)

        try:
            results = self._collection.query(query_texts=[query], n_results=n_results)
            matches = []
            if results and results["documents"]:
                for i, doc in enumerate(results["documents"][0]):
                    meta = results["metadatas"][0][i] if results["metadatas"] else {}
                    distance = results["distances"][0][i] if results["distances"] else 0
                    matches.append({
                        "content": doc,
                        "metadata": meta,
                        "relevance": 1 - distance,  # Convert distance to similarity
                    })
            return matches
        except Exception as e:
            logger.error(f"ChromaDB search failed: {e}")
            return self._fallback_search(query, n_results)

    def _fallback_search(self, query: str, n_results: int) -> list[dict]:
        """Simple keyword search as fallback when ChromaDB is unavailable."""
        notes_dir = self.memory_dir / "notes"
        if not notes_dir.exists():
            return []

        query_lower = query.lower()
        matches = []
        for note_file in notes_dir.glob("*.md"):
            content = note_file.read_text()
            if query_lower in content.lower():
                matches.append({
                    "content": content[:500],
                    "metadata": {"file": str(note_file)},
                    "relevance": 0.5,
                })
        return matches[:n_results]

    # ── User Preferences ───────────────────────────────────────────────

    def get_preferences(self) -> dict:
        """Load user preferences."""
        pref_file = self.memory_dir / "preferences.json"
        if pref_file.exists():
            return json.loads(pref_file.read_text())
        return {}

    def set_preference(self, key: str, value) -> None:
        """Set a user preference."""
        prefs = self.get_preferences()
        prefs[key] = value
        pref_file = self.memory_dir / "preferences.json"
        pref_file.write_text(json.dumps(prefs, indent=2))

    # ── Internal ───────────────────────────────────────────────────────

    def _index_document(self, doc_id: str, content: str, metadata: dict) -> None:
        """Index a document in ChromaDB."""
        self._ensure_chroma()
        if not self._collection:
            return

        try:
            self._collection.upsert(
                ids=[doc_id],
                documents=[content],
                metadatas=[metadata],
            )
        except Exception as e:
            logger.error(f"Failed to index document {doc_id}: {e}")
