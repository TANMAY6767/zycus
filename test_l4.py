"""L4 stretch tests: duplicate suppression, quotas, sentiment, and Teams adapter boundary."""
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import storage
import helpdesk
from teams_adapter import handle_teams_activity


class L4StretchTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="helpdesk_l4_tests_")
        self.old_db_path = storage.DB_PATH
        storage.DB_PATH = Path(self.temp_dir.name) / "l4.db"
        storage.init_db()
        self.old_env = {
            key: os.environ.get(key)
            for key in (
                "OPENAI_API_KEY", "HELPDESK_DAILY_AI_REQUEST_LIMIT",
                "HELPDESK_DAILY_AI_BUDGET_USD", "TEAMS_USER_MAP_JSON", "TICKETING_MODE",
            )
        }
        os.environ["TICKETING_MODE"] = "mock"

    def tearDown(self):
        storage.DB_PATH = self.old_db_path
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp_dir.cleanup()

    def test_duplicate_ticket_is_reused_for_same_employee_and_category(self):
        first = helpdesk.process_message(
            "neha.r", "Please raise a ticket for my VPN disconnecting every few minutes.",
            use_cloud=False, use_llm=False,
        )
        second = helpdesk.process_message(
            "neha.r", "VPN keeps disconnecting every few minutes, please raise a ticket.",
            use_cloud=False, use_llm=False,
        )
        self.assertEqual(first["ticket_id"], second["ticket_id"])
        self.assertEqual(second["duplicate_ticket"], 1)
        self.assertEqual(len([t for t in storage.get_tickets() if t["user"] == "neha.r" and t["category"] == "Network > VPN"]), 1)
        events = storage.get_audit_events(second["id"])
        self.assertTrue(any(e["event_type"] == "duplicate_ticket_reused" for e in events))

    def test_timeout_recovery_uses_one_ticket(self):
        result = helpdesk.process_message(
            "neha.r", "My Mac is very slow since yesterday, please raise a ticket.",
            use_cloud=False, use_llm=False,
        )
        self.assertIn("timeout was reconciled", result["reason"].lower())
        self.assertEqual(len([t for t in storage.get_tickets() if t["ticket_id"] == result["ticket_id"]]), 1)

    def test_daily_ai_limit_falls_back_without_provider_call(self):
        os.environ["OPENAI_API_KEY"] = "test-key-not-used"
        os.environ["HELPDESK_DAILY_AI_REQUEST_LIMIT"] = "0"
        result = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting every 10 minutes on my MacBook.",
            use_cloud=True, use_llm=True,
        )
        self.assertEqual(result["outcome"], "Answered")
        self.assertIn("Daily AI request limit reached", result["llm_status"])
        self.assertEqual(result["retrieval_backend"], "local keyword retrieval")
        usage = storage.get_usage_for_user("amit.s")
        self.assertEqual(int(usage["ai_requests"] or 0), 0)

    def test_sentiment_and_deflection_reporting(self):
        result = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting on my MacBook.",
            use_cloud=False, use_llm=False,
        )
        self.assertEqual(result["sentiment"], "negative")
        self.assertEqual(result["deflected"], 1)
        analytics = storage.get_analytics_summary()
        self.assertEqual(analytics["deflected"], 1)
        self.assertGreater(analytics["sentiments"]["negative"], 0)

    def test_daily_cost_budget_falls_back_without_provider_call(self):
        os.environ["OPENAI_API_KEY"] = "test-key-not-used"
        os.environ["HELPDESK_DAILY_AI_REQUEST_LIMIT"] = "30"
        os.environ["HELPDESK_DAILY_AI_BUDGET_USD"] = "0"
        result = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting every 10 minutes on my MacBook.",
            use_cloud=True, use_llm=True,
        )
        self.assertEqual(result["outcome"], "Answered")
        self.assertIn("Daily AI cost budget reached", result["llm_status"])
        self.assertEqual(result["retrieval_backend"], "local keyword retrieval")
        self.assertEqual(int(storage.get_usage_for_user("amit.s")["ai_requests"] or 0), 0)

    def test_unresolved_ticket_timeout_retries_with_same_key_then_fails_closed(self):
        class AlwaysTimeoutAdapter:
            def __init__(self):
                self.keys = []
                self.lookups = 0

            def create_ticket(self, **kwargs):
                self.keys.append(kwargs["idempotency_key"])
                raise TimeoutError("temporary timeout")

            def get_by_idempotency_key(self, key):
                self.lookups += 1
                return None

        adapter = AlwaysTimeoutAdapter()
        os.environ["TICKETING_MODE"] = "http"  # skip SQLite fuzzy matching for this adapter test
        with patch("helpdesk.get_ticketing_adapter", return_value=adapter):
            with self.assertRaises(RuntimeError):
                helpdesk._create_ticket("amit.s", "Network > VPN", "Normal", "VPN disconnected")
        self.assertEqual(len(adapter.keys), 2)
        self.assertEqual(adapter.keys[0], adapter.keys[1])
        self.assertGreaterEqual(adapter.lookups, 3)

    def test_legacy_l3_database_migrates_and_preserves_conversation(self):
        legacy_db = Path(self.temp_dir.name) / "legacy_l3.db"
        old_path = storage.DB_PATH
        try:
            conn = sqlite3.connect(legacy_db)
            conn.executescript("""
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, user TEXT NOT NULL,
                    department TEXT NOT NULL, message TEXT NOT NULL, category TEXT NOT NULL,
                    priority TEXT NOT NULL, scope TEXT NOT NULL, outcome TEXT NOT NULL,
                    response TEXT NOT NULL, article_id TEXT, article_title TEXT, ticket_id TEXT,
                    retrieval_score REAL, confidence_threshold REAL, retrieval_backend TEXT,
                    retrieval_status TEXT, llm_status TEXT, reason TEXT NOT NULL
                );
                CREATE TABLE tickets (
                    ticket_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, user TEXT NOT NULL,
                    category TEXT NOT NULL, priority TEXT NOT NULL, summary TEXT NOT NULL,
                    created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Open'
                );
                CREATE TABLE audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id INTEGER NOT NULL,
                    timestamp TEXT NOT NULL, actor TEXT NOT NULL, event_type TEXT NOT NULL,
                    field TEXT, old_value TEXT, new_value TEXT, reason TEXT NOT NULL
                );
                INSERT INTO conversations(time,user,department,message,category,priority,scope,outcome,response,reason)
                VALUES('2026-11-28','amit.s','Engineering','existing redacted issue','Network > VPN',
                       'Normal','In scope','Answered','existing response','existing reason');
            """)
            conn.commit()
            conn.close()
            storage.DB_PATH = legacy_db
            storage.init_db()
            record = storage.get_conversation(1)
            self.assertEqual(record["message"], "existing redacted issue")
            self.assertEqual(record["sentiment"], "neutral")
            self.assertEqual(record["deflected"], 0)
            self.assertEqual(storage.get_usage_summary(), [])
        finally:
            storage.DB_PATH = old_path

    def test_teams_adapter_requires_authentication_and_directory_mapping(self):
        activity = {
            "type": "message", "id": "activity-1", "text": "Hello",
            "from": {"aadObjectId": "aad-user-123"},
        }
        with self.assertRaises(PermissionError):
            handle_teams_activity(activity, lambda *_args, **_kwargs: {}, authenticated=False)
        os.environ["TEAMS_USER_MAP_JSON"] = '{"aad-user-123":"amit.s"}'
        fake_process = lambda user, text: {
            "id": 7, "response": "Please raise a helpdesk request.",
            "outcome": "Ticket raised", "ticket_id": "INC-1043", "article_id": None,
        }
        response = handle_teams_activity(activity, fake_process, authenticated=True)
        self.assertEqual(response["replyToId"], "activity-1")
        self.assertEqual(response["channelData"]["ticket_id"], "INC-1043")


if __name__ == "__main__":
    unittest.main(verbosity=2)
