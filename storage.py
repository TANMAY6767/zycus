"""SQLite persistence for conversations, tickets, and human-review audit events."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).parent
DB_PATH = Path(os.getenv("HELPDESK_DB_PATH", str(BASE_DIR / "helpdesk.db")))

CONVERSATION_FIELDS = [
    "time", "user", "department", "message", "category", "priority", "scope",
    "outcome", "response", "article_id", "article_title", "ticket_id",
    "retrieval_score", "confidence_threshold", "retrieval_backend", "retrieval_status",
    "llm_status", "reason", "sentiment", "deflected", "duplicate_ticket",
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
            reason TEXT NOT NULL,
            sentiment TEXT NOT NULL DEFAULT 'neutral',
            deflected INTEGER NOT NULL DEFAULT 0,
            duplicate_ticket INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id TEXT PRIMARY KEY,
            idempotency_key TEXT NOT NULL UNIQUE,
            user TEXT NOT NULL,
            category TEXT NOT NULL,
            priority TEXT NOT NULL,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open',
            fingerprint TEXT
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
        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user TEXT NOT NULL,
            conversation_id INTEGER,
            created_at TEXT NOT NULL,
            day_key TEXT NOT NULL,
            ai_enabled INTEGER NOT NULL DEFAULT 0,
            embedding_tokens INTEGER NOT NULL DEFAULT 0,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0,
            reserved_cost_usd REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'completed',
            FOREIGN KEY(conversation_id) REFERENCES conversations(id)
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_time ON conversations(time);
        CREATE INDEX IF NOT EXISTS idx_audit_conversation ON audit_log(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_usage_user_day ON usage_events(user, day_key);
        """)
        # Small in-place migrations keep existing L3 helpdesk.db files usable.
        conversation_columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
        for name, declaration in (
            ("sentiment", "TEXT NOT NULL DEFAULT 'neutral'"),
            ("deflected", "INTEGER NOT NULL DEFAULT 0"),
            ("duplicate_ticket", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in conversation_columns:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {name} {declaration}")
        ticket_columns = {row[1] for row in conn.execute("PRAGMA table_info(tickets)")}
        if "fingerprint" not in ticket_columns:
            conn.execute("ALTER TABLE tickets ADD COLUMN fingerprint TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_dedupe ON tickets(user, category, status, created_at)")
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
    simulate_timeout_after_create: bool = False, fingerprint: str | None = None,
) -> dict[str, Any]:
    """Persist once per idempotency key. Scenario 9 simulates a timeout after commit."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM tickets WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing:
            return dict(existing)
        if fingerprint:
            cutoff = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            duplicate = conn.execute(
                "SELECT * FROM tickets WHERE user = ? AND category = ? AND status = 'Open' AND fingerprint = ? AND created_at >= ? ORDER BY created_at DESC LIMIT 1",
                (user, category, fingerprint, cutoff),
            ).fetchone()
            if duplicate:
                return dict(duplicate)
        next_number = conn.execute(
            "SELECT COALESCE(MAX(CAST(SUBSTR(ticket_id, 5) AS INTEGER)), 1042) + 1 FROM tickets"
        ).fetchone()[0]
        ticket_id = f"INC-{int(next_number)}"
        conn.execute(
            """INSERT INTO tickets
               (ticket_id, idempotency_key, user, category, priority, summary, created_at, status, fingerprint)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'Open', ?)""",
            (ticket_id, idempotency_key, user, category, priority, summary,
             datetime.now().strftime("%Y-%m-%d %H:%M:%S"), fingerprint),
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
        current = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        # Deflection means a bot answer with no associated human ticket.
        should_deflect = int(current["outcome"] == "Answered" and not current["ticket_id"])
        if int(current["deflected"] or 0) != should_deflect:
            conn.execute("UPDATE conversations SET deflected = ? WHERE id = ?", (should_deflect, conversation_id))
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


_DUPLICATE_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can", "could",
    "do", "does", "for", "from", "have", "how", "i", "in", "is", "it", "my", "of",
    "on", "or", "please", "since", "the", "then", "this", "to", "up", "was", "were",
    "with", "would", "you", "your", "issue", "help", "again", "not", "very", "still",
}


def _normalise_summary(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return " ".join(word for word in words if word not in _DUPLICATE_STOPWORDS)


def _summary_fingerprint(text: str) -> str:
    return hashlib.sha256(_normalise_summary(text).encode("utf-8")).hexdigest()


def find_duplicate_ticket(
    user: str, category: str, summary: str, within_hours: int = 24,
    similarity_threshold: float = 0.78,
) -> dict[str, Any] | None:
    """Find a recent open ticket for the same employee/category with near-identical issue text."""
    from difflib import SequenceMatcher

    cutoff = (datetime.now() - timedelta(hours=within_hours)).strftime("%Y-%m-%d %H:%M:%S")
    candidate = _normalise_summary(summary)
    if not candidate:
        return None
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tickets WHERE user = ? AND category = ? AND status = 'Open' AND created_at >= ? ORDER BY created_at DESC",
            (user, category, cutoff),
        ).fetchall()
    candidate_tokens = set(candidate.split())
    for row in rows:
        existing = _normalise_summary(row["summary"])
        if not existing:
            continue
        if candidate == existing:
            return dict(row)
        existing_tokens = set(existing.split())
        union = candidate_tokens | existing_tokens
        jaccard = len(candidate_tokens & existing_tokens) / len(union) if union else 0.0
        ratio = SequenceMatcher(None, candidate, existing).ratio()
        if max(jaccard, ratio) >= similarity_threshold:
            return dict(row)
    return None


def reserve_ai_usage(
    user: str, *, wants_ai: bool, estimated_cost_usd: float,
    daily_request_limit: int, daily_budget_usd: float,
) -> tuple[int, bool, str]:
    """Reserve a small per-user AI budget before any provider request is made.

    Requests over the AI quota are still served by the local/static safe path.
    """
    now = datetime.now()
    day_key = now.strftime("%Y-%m-%d")
    timestamp = now.strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        usage = conn.execute(
            """SELECT COUNT(*) AS request_count,
                      COALESCE(SUM(cost_usd + reserved_cost_usd), 0) AS spend
               FROM usage_events WHERE user = ? AND day_key = ? AND ai_enabled = 1""",
            (user, day_key),
        ).fetchone()
        count = int(usage["request_count"] or 0)
        spend = float(usage["spend"] or 0.0)
        allowed = bool(wants_ai)
        reason = ""
        if allowed and count >= daily_request_limit:
            allowed = False
            reason = f"Daily AI request limit reached ({daily_request_limit}). Local safe mode used."
        elif allowed and spend + max(0.0, estimated_cost_usd) > daily_budget_usd:
            allowed = False
            reason = f"Daily AI cost budget reached (${daily_budget_usd:.2f}). Local safe mode used."
        cursor = conn.execute(
            """INSERT INTO usage_events
               (user, created_at, day_key, ai_enabled, reserved_cost_usd, status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user, timestamp, day_key, int(allowed),
             max(0.0, estimated_cost_usd) if allowed else 0.0,
             "reserved" if allowed else "local_fallback"),
        )
        if not wants_ai:
            reason = "AI not required for this decision."
        return int(cursor.lastrowid), allowed, reason


def complete_ai_usage(
    event_id: int, *, conversation_id: int | None, embedding_tokens: int = 0,
    input_tokens: int = 0, output_tokens: int = 0, cost_usd: float = 0.0,
) -> None:
    with _connect() as conn:
        conn.execute(
            """UPDATE usage_events SET conversation_id = ?, embedding_tokens = ?,
               input_tokens = ?, output_tokens = ?, cost_usd = ?, reserved_cost_usd = 0,
               status = 'completed' WHERE id = ?""",
            (conversation_id, max(0, int(embedding_tokens)), max(0, int(input_tokens)),
             max(0, int(output_tokens)), max(0.0, float(cost_usd)), event_id),
        )


def get_usage_summary(day_key: str | None = None) -> list[dict[str, Any]]:
    day_key = day_key or datetime.now().strftime("%Y-%m-%d")
    with _connect() as conn:
        rows = conn.execute(
            """SELECT user, COUNT(*) AS total_messages,
                      SUM(ai_enabled) AS ai_requests,
                      SUM(embedding_tokens) AS embedding_tokens,
                      SUM(input_tokens) AS input_tokens,
                      SUM(output_tokens) AS output_tokens,
                      SUM(cost_usd + reserved_cost_usd) AS cost_usd
               FROM usage_events WHERE day_key = ? GROUP BY user ORDER BY user""",
            (day_key,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_usage_for_user(user: str, day_key: str | None = None) -> dict[str, Any]:
    day_key = day_key or datetime.now().strftime("%Y-%m-%d")
    with _connect() as conn:
        row = conn.execute(
            """SELECT user, COUNT(*) AS total_messages,
                      SUM(ai_enabled) AS ai_requests,
                      SUM(embedding_tokens) AS embedding_tokens,
                      SUM(input_tokens) AS input_tokens,
                      SUM(output_tokens) AS output_tokens,
                      COALESCE(SUM(cost_usd + reserved_cost_usd), 0) AS cost_usd
               FROM usage_events WHERE user = ? AND day_key = ? GROUP BY user""",
            (user, day_key),
        ).fetchone()
    return dict(row) if row else {
        "user": user, "total_messages": 0, "ai_requests": 0,
        "embedding_tokens": 0, "input_tokens": 0, "output_tokens": 0,
        "cost_usd": 0.0,
    }


def get_analytics_summary() -> dict[str, Any]:
    conversations = get_conversations()
    total = len(conversations)
    answered = sum(1 for row in conversations if row["outcome"] == "Answered" and not row.get("ticket_id"))
    sentiments = {name: sum(1 for row in conversations if (row.get("sentiment") or "neutral") == name)
                  for name in ("positive", "neutral", "negative")}
    return {
        "total": total,
        "deflected": answered,
        "deflection_rate": (answered / total * 100.0) if total else 0.0,
        "sentiments": sentiments,
    }


init_db()
