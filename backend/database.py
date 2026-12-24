import json
import os
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

_legacy_db = Path(__file__).resolve().with_name("localmind.db")
_explicit_db = os.environ.get("LOCALMIND_DB_PATH")
_data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "localmind"
DB_PATH = _explicit_db or str(_data_home / "localmind.db")


def _migrate_legacy_db() -> None:
    """Copy legacy persistence to the private runtime location without rewriting the source."""
    if _explicit_db or not _legacy_db.is_file() or Path(DB_PATH).exists():
        return
    target = Path(DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_name(f"{target.name}.{os.getpid()}.migrating")
    try:
        with (
            closing(sqlite3.connect(_legacy_db.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(temporary)) as destination,
        ):
            source.backup(destination)
        os.chmod(temporary, 0o600)
        try:
            os.link(temporary, target)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)


_migrate_legacy_db()


def get_db_connection() -> sqlite3.Connection:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Settings table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        id TEXT PRIMARY KEY,
        config_json TEXT NOT NULL,
        updated_at REAL NOT NULL
    )
    """)

    # Models registry
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS models (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        format TEXT NOT NULL,
        quantization TEXT NOT NULL,
        parameter_size TEXT NOT NULL,
        file_size TEXT NOT NULL,
        context_length INTEGER NOT NULL,
        path TEXT NOT NULL,
        status TEXT NOT NULL,
        backend TEXT NOT NULL,
        role_alias TEXT NOT NULL,
        memory_usage_mb INTEGER NOT NULL,
        measured_latency_tps REAL,
        last_loaded_at TEXT,
        description TEXT,
        created_at REAL NOT NULL
    )
    """)

    # Workflows table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS workflows (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        version TEXT NOT NULL,
        is_builtin INTEGER NOT NULL,
        workflow_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_run_status TEXT,
        last_run_at TEXT
    )
    """)

    # Execution runs table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS execution_runs (
        id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL,
        workflow_name TEXT NOT NULL,
        status TEXT NOT NULL,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_ms INTEGER,
        total_tokens INTEGER,
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        approval_state_json TEXT,
        final_output_json TEXT,
        events_json TEXT NOT NULL
    )
    """)

    # Audit log table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id TEXT PRIMARY KEY,
        timestamp REAL NOT NULL,
        action TEXT NOT NULL,
        details_json TEXT NOT NULL
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_sessions (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL REFERENCES jarvis_sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        model TEXT,
        created_at REAL NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS jarvis_messages_session_idx ON jarvis_messages(session_id, id)")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_image_context (
        message_id INTEGER PRIMARY KEY REFERENCES jarvis_messages(id) ON DELETE CASCADE,
        observations TEXT NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_repositories (
        session_id TEXT PRIMARY KEY REFERENCES jarvis_sessions(id) ON DELETE CASCADE,
        path TEXT NOT NULL,
        objective TEXT NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_model_usage (
        message_id INTEGER PRIMARY KEY REFERENCES jarvis_messages(id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        prompt_tokens INTEGER NOT NULL,
        completion_tokens INTEGER NOT NULL,
        generation_ms INTEGER NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_index_chunks (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        embedding_json TEXT NOT NULL,
        updated_at REAL NOT NULL
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS jarvis_index_workspace_idx ON jarvis_index_chunks(workspace_id)")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_agent_tasks (
        id TEXT PRIMARY KEY,
        goal TEXT NOT NULL,
        status TEXT NOT NULL,
        steps_json TEXT NOT NULL,
        undo_json TEXT NOT NULL,
        created_at REAL NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS jarvis_routines (
        name TEXT PRIMARY KEY,
        goal TEXT NOT NULL,
        steps_json TEXT NOT NULL,
        created_at REAL NOT NULL
    )
    """)

    # Preserve resumable LangGraph state across backend restarts while remaining
    # compatible with databases created before checkpoint persistence existed.
    execution_columns = {row[1] for row in cursor.execute("PRAGMA table_info(execution_runs)")}
    if "state_data_json" not in execution_columns:
        cursor.execute("ALTER TABLE execution_runs ADD COLUMN state_data_json TEXT")

    conn.commit()
    conn.close()


def log_audit_event(action: str, details: dict[str, Any]):
    conn = get_db_connection()
    cursor = conn.cursor()
    event_id = f"aud-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    cursor.execute(
        "INSERT INTO audit_logs (id, timestamp, action, details_json) VALUES (?, ?, ?, ?)",
        (event_id, time.time(), action, json.dumps(details)),
    )
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("Database schema initialized successfully.")
