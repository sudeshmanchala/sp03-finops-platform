"""Grounded policy retrieval (RAG) over versioned FinOps policy documents.

Supports both PostgreSQL + pgvector (STORAGE_BACKEND=postgres) and an
in-memory cosine-similarity fallback (STORAGE_BACKEND=sqlite) using the
exact same normalized embedding vector so results are consistent across modes.
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Optional

from app.config import settings
from app.schemas import PolicyCitation

EMBED_DIM = 64


def embed_text(text: str, dim: int = EMBED_DIM) -> list[float]:
    """Deterministic L2-normalized hashed token embedding (zero external API dependency)."""
    vec = [0.0] * dim
    tokens = [t for t in re.findall(r"[a-z0-9_]+", text.lower()) if len(t) > 2]
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dim
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    return [round(v / norm, 6) for v in vec] if norm > 0 else vec


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _format_vector(vec: list[float]) -> str:
    return "[" + ",".join(str(x) for x in vec) + "]"


class PolicyDocument:
    def __init__(self, doc_id: str, version: str, content: str, excerpt: str, embedding: list[float]) -> None:
        self.doc_id = doc_id
        self.version = version
        self.content = content
        self.excerpt = excerpt
        self.embedding = embedding


def load_policy_documents(policies_dir: Path) -> list[PolicyDocument]:
    docs: list[PolicyDocument] = []
    if not policies_dir.exists():
        return docs

    for path in sorted(policies_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        doc_id_match = re.search(r"\*\*Document ID:\*\*\s*(\S+)", text)
        ver_match = re.search(r"\*\*Version:\*\*\s*(\S+)", text)
        doc_id = doc_id_match.group(1) if doc_id_match else path.stem
        version = ver_match.group(1) if ver_match else "1.0"
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
        excerpt = " ".join(lines[:3])[:260]
        docs.append(
            PolicyDocument(
                doc_id=doc_id,
                version=version,
                content=text,
                excerpt=excerpt,
                embedding=embed_text(text),
            )
        )
    return docs


class PolicyRetriever:
    """In-memory cosine-similarity retriever over versioned policy documents."""

    def __init__(self, policies_dir: Optional[Path] = None, min_score: float = 0.05) -> None:
        self.policies_dir = policies_dir or settings.policies_dir
        self.min_score = min_score
        self.documents: list[PolicyDocument] = load_policy_documents(self.policies_dir)

    def retrieve(self, query: str, top_k: int = 2) -> list[PolicyCitation]:
        if not self.documents:
            return []
        q_vec = embed_text(query)
        scored = [(_cosine_similarity(q_vec, doc.embedding), doc) for doc in self.documents]
        scored = [item for item in scored if item[0] >= self.min_score]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            PolicyCitation(doc_id=doc.doc_id, version=doc.version, excerpt=doc.excerpt)
            for _, doc in scored[:top_k]
        ]


class PgVectorPolicyRetriever:
    """PostgreSQL + pgvector retriever storing and querying policy embeddings."""

    def __init__(
        self,
        database_url: Optional[str] = None,
        policies_dir: Optional[Path] = None,
        min_score: float = 0.05,
    ) -> None:
        import psycopg

        self._psycopg = psycopg
        self.database_url = database_url or settings.database_url
        self.policies_dir = policies_dir or settings.policies_dir
        self.min_score = min_score
        self._sync_policies()

    def _sync_policies(self) -> None:
        docs = load_policy_documents(self.policies_dir)
        with self._psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                cur.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS policy_embeddings (
                        doc_id TEXT NOT NULL,
                        version TEXT NOT NULL,
                        content TEXT NOT NULL,
                        excerpt TEXT NOT NULL,
                        embedding vector({EMBED_DIM}) NOT NULL,
                        PRIMARY KEY (doc_id, version)
                    )
                    """
                )
                for doc in docs:
                    cur.execute(
                        """
                        INSERT INTO policy_embeddings (doc_id, version, content, excerpt, embedding)
                        VALUES (%s, %s, %s, %s, %s::vector)
                        ON CONFLICT (doc_id, version) DO UPDATE SET
                            content = EXCLUDED.content,
                            excerpt = EXCLUDED.excerpt,
                            embedding = EXCLUDED.embedding
                        """,
                        (doc.doc_id, doc.version, doc.content, doc.excerpt, _format_vector(doc.embedding)),
                    )
            conn.commit()

    def retrieve(self, query: str, top_k: int = 2) -> list[PolicyCitation]:
        q_vec_str = _format_vector(embed_text(query))
        with self._psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT doc_id, version, excerpt, 1 - (embedding <=> %s::vector) AS score
                    FROM policy_embeddings
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (q_vec_str, q_vec_str, top_k),
                )
                rows = cur.fetchall()
        return [
            PolicyCitation(doc_id=r[0], version=r[1], excerpt=r[2])
            for r in rows
            if float(r[3]) >= self.min_score
        ]


def create_policy_retriever() -> PolicyRetriever | PgVectorPolicyRetriever:
    """Factory selecting pgvector when STORAGE_BACKEND=postgres, else local cosine fallback."""
    if settings.storage_backend.lower() == "postgres":
        return PgVectorPolicyRetriever(settings.database_url, settings.policies_dir)
    return PolicyRetriever(settings.policies_dir)
