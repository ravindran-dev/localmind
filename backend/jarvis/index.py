"""Small local SQLite-backed semantic index; file ingestion remains opt-in in the CLI."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any

from backend.database import get_db_connection


def workspace_id(path: str) -> str:
    """Opaque stable workspace scope; raw filesystem paths are not persisted in index metadata."""
    return hashlib.sha256(path.encode("utf-8", errors="replace")).hexdigest()[:32]


def store_chunks(scope: str, chunks: list[dict[str, Any]], replace_existing: bool = False) -> dict[str, int]:
    if len(scope) != 32 or not scope.isalnum() or len(chunks) > 1000:
        raise ValueError("Invalid workspace scope or index batch size")
    conn = get_db_connection()
    now = time.time()
    written = 0
    if replace_existing:
        conn.execute("DELETE FROM jarvis_index_chunks WHERE workspace_id=?", (scope,))
    for item in chunks:
        path = item.get("path", "")
        text = item.get("text", "")
        vector = item.get("embedding", [])
        if (not isinstance(path, str) or path.startswith("/") or ".." in path.split("/")
                or not isinstance(text, str) or len(text) > 12_000
                or not isinstance(vector, list) or not vector or len(vector) > 8192
                or any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in vector)):
            raise ValueError("Malformed or unsafe index chunk")
        chunk_index = int(item.get("index", 0))
        digest = hashlib.sha256(f"{scope}\0{path}\0{chunk_index}\0{text}".encode()).hexdigest()
        conn.execute(
            "INSERT OR REPLACE INTO jarvis_index_chunks(id,workspace_id,relative_path,chunk_index,content,embedding_json,updated_at) VALUES(?,?,?,?,?,?,?)",
            (digest, scope, path, chunk_index, text, json.dumps(vector), now),
        )
        written += 1
    conn.commit()
    conn.close()
    return {"stored_chunks": written}


def has_workspace(scope: str) -> bool:
    conn = get_db_connection()
    found = conn.execute("SELECT 1 FROM jarvis_index_chunks WHERE workspace_id=? LIMIT 1", (scope,)).fetchone()
    conn.close()
    return found is not None


def match_text(scope: str, query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Find indexed code by identifier without loading the embedding model."""
    common = {"about", "check", "could", "does", "from", "have", "please", "project",
              "show", "that", "the", "this", "what", "where", "which", "with", "would"}
    terms = list(dict.fromkeys(
        term.strip("./-") for term in re.findall(r"[a-z0-9_][a-z0-9_./-]{2,}", query.lower())
        if term.strip("./-") not in common
    ))[:16]
    if not terms:
        return []
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT relative_path, chunk_index, content FROM jarvis_index_chunks "
            "WHERE workspace_id=? ORDER BY updated_at DESC LIMIT 1000", (scope,),
        ).fetchall()
    finally:
        conn.close()
    ranked = []
    for row in rows:
        path, text = row["relative_path"], row["content"]
        lower_path, lower_text = path.lower(), text.lower()
        score = sum(3 * (term in lower_path) + (term in lower_text) for term in terms)
        if score:
            start = max(0, min((lower_text.find(term) for term in terms if term in lower_text),
                               default=0) - 120)
            ranked.append((score, {"path": path, "chunk": row["chunk_index"],
                                   "text": text[start:start + 900]}))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [match for _, match in ranked[:limit]]


def search(scope: str, query_vector: list[float], limit: int = 5) -> list[dict[str, Any]]:
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT relative_path,chunk_index,content,embedding_json FROM jarvis_index_chunks WHERE workspace_id=?",
        (scope,),
    ).fetchall()
    conn.close()
    qnorm = math.sqrt(sum(float(value) ** 2 for value in query_vector)) or 1.0
    scored = []
    for row in rows:
        vector = json.loads(row["embedding_json"])
        if len(vector) != len(query_vector):
            continue
        vnorm = math.sqrt(sum(float(value) ** 2 for value in vector)) or 1.0
        score = sum(float(left) * float(right) for left, right in zip(vector, query_vector, strict=True)) / (qnorm * vnorm)
        scored.append({"path": row["relative_path"], "chunk": row["chunk_index"],
                       "score": score, "text": row["content"]})
    return sorted(scored, key=lambda item: item["score"], reverse=True)[:max(1, min(limit, 10))]


def delete_workspace(scope: str) -> int:
    conn = get_db_connection()
    cursor = conn.execute("DELETE FROM jarvis_index_chunks WHERE workspace_id=?", (scope,))
    conn.commit()
    count = cursor.rowcount
    conn.close()
    return count
