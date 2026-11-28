"""L3 persistence and human-override tests using an isolated SQLite database."""
import importlib
import os
import tempfile
import unittest
from pathlib import Path

_TEMP_DIR = tempfile.TemporaryDirectory(prefix="helpdesk_l3_tests_")
os.environ["HELPDESK_DB_PATH"] = str(Path(_TEMP_DIR.name) / "tests.db")

import storage
import helpdesk


class L3OperationsTests(unittest.TestCase):
    def test_conversations_persist_in_sqlite(self):
        record = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting on my MacBook.",
            use_cloud=False, use_llm=False,
        )
        loaded = storage.get_conversation(record["id"])
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["article_id"], "KB-01")
        self.assertEqual(loaded["outcome"], "Answered")

    def test_override_requires_reason_and_writes_audit(self):
        record = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting on my MacBook.",
            use_cloud=False, use_llm=False,
        )
        with self.assertRaises(ValueError):
            helpdesk.apply_human_override(
                record["id"], "Network > VPN", "High", "Answered", ""
            )
        updated = helpdesk.apply_human_override(
            record["id"], "Network > VPN", "High", "Answered",
            "Raised priority after confirming repeated impact.", actor="agent.test",
        )
        self.assertEqual(updated["priority"], "High")
        events = storage.get_audit_events(record["id"])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "human_override")
        self.assertEqual(events[0]["actor"], "agent.test")
        self.assertIn("repeated impact", events[0]["reason"])

    def test_override_to_ticket_creates_and_audits_ticket(self):
        record = helpdesk.process_message(
            "amit.s", "My VPN keeps disconnecting on my MacBook.",
            use_cloud=False, use_llm=False,
        )
        updated = helpdesk.apply_human_override(
            record["id"], "Network > VPN", "High", "Ticket raised",
            "Repeated issue requires network team investigation.", actor="agent.test",
        )
        self.assertTrue(updated["ticket_id"].startswith("INC-"))
        events = storage.get_audit_events(record["id"])
        self.assertTrue(any(e["event_type"] == "ticket_created_by_override" for e in events))


if __name__ == "__main__":
    unittest.main(verbosity=2)
