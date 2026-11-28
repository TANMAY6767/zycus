"""SQLite persistence for conversations, tickets, and human-review audit events."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).parent
DB_PATH = Path(os.getenv("HELPDESK_DB_PATH", str(BASE_DIR / "helpdesk.db")))

CONVERSATION_FIELDS = [
    "time", "user", "department", "message", "category", "priority", "scope",
    "outcome", "response", "article_id", "article_title", "ticket_id",
    "retrieval_score", "confidence_threshold", "retrieval_backend", "retrieval_status",
    "llm_status", "reason",
]


@contextmanager
def _connect():
    """Manage a SQLite transaction and always release the file handle.

    sqlite3.Connection's context manager commits/rolls back but does not close
    the connection. Nest it inside this context manager so Windows can delete
    temporary evaluation databases after all operations finish.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            user TEXT NOT NULL,
            department TEXT NOT NULL,
            message TEXT NOT NULL,
            category TEXT NOT NULL,
            priority TEXT NOT NULL,
            scope TEXT NOT NULL,
            outcome TEXT NOT NULL,
            response TEXT NOT NULL,
            article_id TEXT,
            article_title TEXT,
            ticket_id TEXT,
            retrieval_score REAL,
            confidence_threshold REAL,
            retrieval_backend TEXT,
            retrieval_status TEXT,
            llm_status TEXT,
            reason TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id TEXT PRIMARY KEY,
            idempotency_key TEXT NOT NULL UNIQUE,
            user TEXT NOT NULL,
            category TEXT NOT NULL,
            priority TEXT NOT NULL,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open'
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            actor TEXT NOT NULL,
            event_type TEXT NOT NULL,
            field TEXT,
            old_value TEXT,
            new_value TEXT,
            reason TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id)
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_time ON conversations(time);
        CREATE INDEX IF NOT EXISTS idx_audit_conversation ON audit_log(conversation_id, id);
        """)
        # Seed the assessment's pre-existing open ticket exactly once.
        conn.execute(
            """INSERT OR IGNORE INTO tickets
               (ticket_id, idempotency_key, user, category, priority, summary, created_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ("INC-1042", "assessment-seed-inc-1042", "rahul.m", "Email > Outlook", "Normal",
             "Outlook not syncing", "Yesterday", "Open"),
        )


def save_conversation(record: dict[str, Any]) -> int:
    fields = ", ".join(CONVERSATION_FIELDS)
    placeholders = ", ".join("?" for _ in CONVERSATION_FIELDS)
    values = [record.get(field) for field in CONVERSATION_FIELDS]
    with _connect() as conn:
        cursor = conn.execute(
            f"INSERT INTO conversations ({fields}) VALUES ({placeholders})", values
        )
        return int(cursor.lastrowid)


def get_conversation(conversation_id: int) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return dict(row) if row else None


def get_conversations(limit: int | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM conversations ORDER BY id DESC"
    params: tuple[Any, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (int(limit),)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def create_ticket(
    user: str, category: str, priority: str, summary: str, idempotency_key: str,
    simulate_timeout_after_create: bool = False,
) -> dict[str, Any]:
    """Persist once per idempotency key. Scenario 9 simulates a timeout after commit."""
    with _connect() as conn:
        existing = conn.execute(
            "SELECT * FROM tickets WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing:
            return dict(existing)
        next_number = conn.execute(
            "SELECT COALESCE(MAX(CAST(SUBSTR(ticket_id, 5) AS INTEGER)), 1042) + 1 FROM tickets"
        ).fetchone()[0]
        ticket_id = f"INC-{int(next_number)}"
        conn.execute(
            """INSERT INTO tickets
               (ticket_id, idempotency_key, user, category, priority, summary, created_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'Open')""",
            (ticket_id, idempotency_key, user, category, priority, summary,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
    if simulate_timeout_after_create:
        raise TimeoutError("Simulated timeout after ticket creation")
    return get_ticket_by_key(idempotency_key)


def get_ticket_by_key(idempotency_key: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
    return dict(row) if row else None


def get_tickets() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tickets ORDER BY created_at DESC, ticket_id DESC").fetchall()
    return [dict(row) for row in rows]


def add_audit_event(
    conversation_id: int, actor: str, event_type: str, reason: str,
    field: str | None = None, old_value: Any = None, new_value: Any = None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """INSERT INTO audit_log
               (conversation_id, timestamp, actor, event_type, field, old_value, new_value, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (conversation_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), actor,
             event_type, field, None if old_value is None else str(old_value),
             None if new_value is None else str(new_value), reason),
        )


def apply_overrides(
    conversation_id: int, updates: dict[str, Any], actor: str, reason: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    allowed = {"category", "priority", "outcome"}
    updates = {key: value for key, value in updates.items() if key in allowed}
    with _connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not row:
            return None, []
        old_record = dict(row)
        changed = []
        for field, new_value in updates.items():
            old_value = old_record[field]
            if str(old_value) == str(new_value):
                continue
            conn.execute(f"UPDATE conversations SET {field} = ? WHERE id = ?", (new_value, conversation_id))
            conn.execute(
                """INSERT INTO audit_log
                   (conversation_id, timestamp, actor, event_type, field, old_value, new_value, reason)
                   VALUES (?, ?, ?, 'human_override', ?, ?, ?, ?)""",
                (conversation_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), actor,
                 field, str(old_value), str(new_value), reason),
            )
            changed.append({"field": field, "old": old_value, "new": new_value})
        updated = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return dict(updated), changed


def update_conversation_fields(conversation_id: int, updates: dict[str, Any]) -> None:
    allowed = {"ticket_id", "response", "reason"}
    updates = {key: value for key, value in updates.items() if key in allowed}
    if not updates:
        return
    assignments = ", ".join(f"{key} = ?" for key in updates)
    with _connect() as conn:
        conn.execute(
            f"UPDATE conversations SET {assignments} WHERE id = ?",
            [*updates.values(), conversation_id],
        )


def update_ticket_decision(ticket_id: str, category: str, priority: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE tickets SET category = ?, priority = ? WHERE ticket_id = ?",
            (category, priority, ticket_id),
        )


def get_audit_events(conversation_id: int | None = None) -> list[dict[str, Any]]:
    with _connect() as conn:
        if conversation_id is None:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE conversation_id = ? ORDER BY id DESC",
                (conversation_id,),
            ).fetchall()
    return [dict(row) for row in rows]


init_db()
