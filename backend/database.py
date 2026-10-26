import sqlite3
import json
import os
import time
from typing import Dict, Any, List, Optional

DB_PATH = os.path.join(os.path.dirname(__file__), "localmind.db")

def get_db_connection() -> sqlite3.Connection:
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

    conn.commit()
    conn.close()

def log_audit_event(action: str, details: Dict[str, Any]):
    conn = get_db_connection()
    cursor = conn.cursor()
    event_id = f"aud-{int(time.time() * 1000)}"
    cursor.execute(
        "INSERT INTO audit_logs (id, timestamp, action, details_json) VALUES (?, ?, ?, ?)",
        (event_id, time.time(), action, json.dumps(details))
    )
    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database schema initialized successfully.")
