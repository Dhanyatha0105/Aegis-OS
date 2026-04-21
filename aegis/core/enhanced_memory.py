"""Enhanced Memory — SQLite-backed memory with vector search.

Replaces the basic ChromaDB-dependent memory with:
- SQLite for storage (zero external dependencies)
- TF-IDF-based vector search (no ML model required)
- Hybrid keyword + semantic matching
- Temporal decay (older memories ranked lower)
- User preference tracking
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Optional

from aegis.core.config import AegisConfig

logger = logging.getLogger("aegis.core.enhanced_memory")


class EnhancedMemory:
    """SQLite-backed memory with TF-IDF search and temporal decay.
    
    Features:
    - Store conversations, notes, and learned patterns
    - TF-IDF vectors for semantic-ish search (no ML model)
    - Keyword matching for exact recall
    - Temporal decay: recent memories rank higher
    - Zero external dependencies (just Python + SQLite)
    """

    def __init__(self, config: AegisConfig):
        self.config = config
        db_path = config.get_data_dir() / "memory.db"
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._setup_db()
        
        # TF-IDF corpus stats
        self._doc_count = 0
        self._doc_freqs: Counter = Counter()  # term → num docs containing it
        self._rebuild_idf()

    def _setup_db(self):
        """Create tables if they don't exist."""
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,          -- 'conversation', 'note', 'pattern', 'preference'
                content TEXT NOT NULL,
                summary TEXT,                -- short summary for quick matching
                keywords TEXT,               -- comma-separated keywords
                tokens TEXT,                 -- JSON array of normalized tokens (for TF-IDF)
                created_at REAL NOT NULL,     -- unix timestamp
                accessed_at REAL,            -- last access time
                access_count INTEGER DEFAULT 0,
                importance REAL DEFAULT 1.0,  -- user-set importance multiplier
                metadata TEXT                -- JSON blob for extra data
            );

            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_memories_type ON memories(type);
            CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
            CREATE INDEX IF NOT EXISTS idx_memories_keywords ON memories(keywords);
        """)
        self._conn.commit()

    # ── Storage ──

    def store(
        self,
        content: str,
        mem_type: str = "note",
        summary: str = "",
        keywords: list[str] | None = None,
        importance: float = 1.0,
        metadata: dict | None = None,
    ) -> int:
        """Store a new memory.
        
        Returns the memory ID.
        """
        now = time.time()
        tokens = self._tokenize(content + " " + summary)
        kw_str = ",".join(keywords) if keywords else ""

        cursor = self._conn.execute(
            """INSERT INTO memories (type, content, summary, keywords, tokens, created_at, importance, metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                mem_type, content, summary, kw_str,
                json.dumps(tokens), now, importance,
                json.dumps(metadata) if metadata else None,
            ),
        )
        self._conn.commit()

        # Update IDF stats
        unique_tokens = set(tokens)
        for token in unique_tokens:
            self._doc_freqs[token] += 1
        self._doc_count += 1

        return cursor.lastrowid

    def save_conversation(self, messages: list[dict]):
        """Save a conversation to memory."""
        if not messages:
            return

        # Build summary from messages
        parts = []
        for msg in messages[-10:]:  # Last 10 messages
            role = msg.get("role", "unknown")
            content = msg.get("content", "")[:200]
            parts.append(f"{role}: {content}")

        summary = " | ".join(parts)[:500]
        full_content = json.dumps(messages)

        # Extract keywords from user messages
        user_text = " ".join(m.get("content", "") for m in messages if m.get("role") == "user")
        keywords = self._extract_keywords(user_text)

        self.store(
            content=full_content,
            mem_type="conversation",
            summary=summary,
            keywords=keywords,
            metadata={"message_count": len(messages)},
        )

    def save_preference(self, key: str, value: str):
        """Save a user preference."""
        now = time.time()
        self._conn.execute(
            "INSERT OR REPLACE INTO preferences (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, now),
        )
        self._conn.commit()

    def get_preference(self, key: str) -> Optional[str]:
        """Get a user preference."""
        row = self._conn.execute(
            "SELECT value FROM preferences WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    # ── Search ──

    def search(
        self,
        query: str,
        limit: int = 5,
        mem_type: str | None = None,
        decay_factor: float = 0.95,  # Per-day decay
    ) -> list[dict]:
        """Hybrid search: TF-IDF similarity + keyword match + temporal decay.
        
        Args:
            query: Search text
            limit: Max results
            mem_type: Filter by type (conversation, note, pattern, preference)
            decay_factor: How much to decay per day (0.95 = 5% per day)
        
        Returns:
            List of matched memories sorted by relevance score.
        """
        query_tokens = self._tokenize(query)
        query_keywords = set(self._extract_keywords(query))
        query_tfidf = self._compute_tfidf(query_tokens)
        now = time.time()

        # Fetch candidates
        if mem_type:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE type = ? ORDER BY created_at DESC LIMIT 200",
                (mem_type,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memories ORDER BY created_at DESC LIMIT 200",
            ).fetchall()

        scored = []
        for row in rows:
            score = 0.0

            # 1. TF-IDF cosine similarity
            doc_tokens = json.loads(row["tokens"]) if row["tokens"] else []
            if doc_tokens:
                doc_tfidf = self._compute_tfidf(doc_tokens)
                sim = self._cosine_similarity(query_tfidf, doc_tfidf)
                score += sim * 0.5  # 50% weight

            # 2. Keyword overlap
            doc_keywords = set(row["keywords"].split(",")) if row["keywords"] else set()
            if query_keywords and doc_keywords:
                overlap = len(query_keywords & doc_keywords) / max(len(query_keywords), 1)
                score += overlap * 0.3  # 30% weight

            # 3. Summary text match
            summary = (row["summary"] or "").lower()
            query_lower = query.lower()
            if query_lower in summary:
                score += 0.2  # 20% bonus for exact match

            # 4. Temporal decay
            age_days = (now - row["created_at"]) / 86400
            decay = decay_factor ** age_days
            score *= decay

            # 5. Importance multiplier
            score *= row["importance"]

            # 6. Access frequency boost (popular memories rank slightly higher)
            if row["access_count"] > 0:
                score *= 1 + math.log1p(row["access_count"]) * 0.1

            if score > 0.01:
                scored.append({
                    "id": row["id"],
                    "type": row["type"],
                    "content": row["content"][:500],
                    "summary": row["summary"],
                    "keywords": row["keywords"],
                    "created_at": datetime.fromtimestamp(row["created_at"]).isoformat(),
                    "score": round(score, 4),
                })

        # Sort by score descending
        scored.sort(key=lambda x: x["score"], reverse=True)

        # Update access timestamps for returned results
        for item in scored[:limit]:
            self._conn.execute(
                "UPDATE memories SET accessed_at = ?, access_count = access_count + 1 WHERE id = ?",
                (now, item["id"]),
            )
        self._conn.commit()

        return scored[:limit]

    def get_context_for_prompt(self, user_message: str, max_items: int = 3) -> str:
        """Get relevant memories to inject into the system prompt."""
        results = self.search(user_message, limit=max_items)
        if not results:
            return ""

        lines = ["\n## Relevant Memories"]
        for r in results:
            summary = r["summary"] or r["content"][:100]
            lines.append(f"- [{r['type']}] {summary} (relevance: {r['score']})")

        return "\n".join(lines)

    def get_stats(self) -> dict:
        """Get memory statistics."""
        row = self._conn.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()
        total = row["cnt"]

        types = {}
        for r in self._conn.execute("SELECT type, COUNT(*) as cnt FROM memories GROUP BY type").fetchall():
            types[r["type"]] = r["cnt"]

        prefs = self._conn.execute("SELECT COUNT(*) as cnt FROM preferences").fetchone()["cnt"]

        return {
            "total_memories": total,
            "by_type": types,
            "preferences": prefs,
            "idf_terms": len(self._doc_freqs),
        }

    # ── TF-IDF ──

    def _tokenize(self, text: str) -> list[str]:
        """Tokenize and normalize text."""
        text = text.lower()
        text = re.sub(r'[^\w\s]', ' ', text)
        tokens = text.split()

        # Remove stop words
        stop = {
            "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
            "have", "has", "had", "having", "do", "does", "did", "doing",
            "to", "of", "in", "for", "on", "with", "at", "by", "from",
            "as", "into", "through", "during", "before", "after",
            "and", "but", "or", "not", "no", "so", "if", "than", "that",
            "this", "it", "its", "we", "they", "our", "my", "me", "i", "you",
            "he", "she", "him", "her", "his", "your", "their", "them",
            "what", "which", "who", "when", "where", "how", "all",
            "can", "will", "just", "should", "now",
        }
        tokens = [t for t in tokens if t not in stop and len(t) > 1]

        return tokens

    def _extract_keywords(self, text: str, top_n: int = 5) -> list[str]:
        """Extract top keywords from text using frequency."""
        tokens = self._tokenize(text)
        counts = Counter(tokens)
        return [word for word, _ in counts.most_common(top_n)]

    def _compute_tfidf(self, tokens: list[str]) -> dict[str, float]:
        """Compute TF-IDF vector for a token list."""
        tf = Counter(tokens)
        total = len(tokens) or 1
        tfidf = {}

        for token, count in tf.items():
            tf_score = count / total
            df = self._doc_freqs.get(token, 0)
            idf = math.log((self._doc_count + 1) / (df + 1)) + 1
            tfidf[token] = tf_score * idf

        return tfidf

    @staticmethod
    def _cosine_similarity(a: dict[str, float], b: dict[str, float]) -> float:
        """Compute cosine similarity between two TF-IDF vectors."""
        common = set(a.keys()) & set(b.keys())
        if not common:
            return 0.0

        dot = sum(a[k] * b[k] for k in common)
        norm_a = math.sqrt(sum(v * v for v in a.values()))
        norm_b = math.sqrt(sum(v * v for v in b.values()))

        if norm_a == 0 or norm_b == 0:
            return 0.0

        return dot / (norm_a * norm_b)

    def _rebuild_idf(self):
        """Rebuild IDF stats from existing data."""
        row = self._conn.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()
        self._doc_count = row["cnt"]

        self._doc_freqs = Counter()
        for r in self._conn.execute("SELECT tokens FROM memories WHERE tokens IS NOT NULL").fetchall():
            try:
                tokens = json.loads(r["tokens"])
                for token in set(tokens):
                    self._doc_freqs[token] += 1
            except (json.JSONDecodeError, TypeError):
                pass

    def close(self):
        """Close the database connection."""
        self._conn.close()
