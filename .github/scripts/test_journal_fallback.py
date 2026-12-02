from datetime import datetime, timezone
import unittest

from journal_fallback import absent_release, action


class JournalFallbackTests(unittest.TestCase):
    def setUp(self):
        self.target = datetime(2026, 12, 2, 4, 17, tzinfo=timezone.utc)
        self.now = datetime(2026, 12, 2, 5, 5, tzinfo=timezone.utc)

    def test_one_attempt_only_after_primary_and_recent_failures(self):
        row = {"created_on": "2026-12-02T04:30:00Z",
               "latest_stage": {"name": "deploy", "status": "active"}}
        self.assertEqual(action([], self.target, self.now), "start")
        self.assertEqual(action([row], self.target, self.now), "active")
        row["latest_stage"]["status"] = "success"
        self.assertEqual(action([row], self.target, self.now), "already_built")
        row["created_on"] = "2026-12-02T04:55:00Z"
        row["latest_stage"]["status"] = "failure"
        self.assertEqual(action([row], self.target, self.now), "recent_failure")

    def test_only_confirmed_missing_allowed_article_warrants_recovery(self):
        batch = {"from": "2026-12-02", "through": "2026-12-02", "gate": "gate", "posts": "posts"}
        row = {"id": "2026-12-02_morning", "date": "2026-12-02", "status": "approved",
               "channels": ["max", "journal"], "publish_at": "2026-12-02T09:17:00+05:00"}
        receipt = {"status": "sent", "mid": "mid.example"}
        fixtures = {"queue/manifest.json": {"version": 2, "master_gate": "master", "batches": [batch]},
                    "master": {"enabled": True}, "gate": {"enabled": True}, "posts": [row],
                    "state/2026-12-02_morning.json": receipt}
        self.assertEqual(absent_release(self.now, fixtures.get, lambda _: None), self.target)
        self.assertIsNone(absent_release(self.now, fixtures.get, lambda _: b"already public"))
        row["channels"] = ["max"]
        self.assertIsNone(absent_release(self.now, fixtures.get, lambda _: None))
        row["channels"] = ["max", "journal"]
        receipt["status"] = "pending"
        self.assertIsNone(absent_release(self.now, fixtures.get, lambda _: None))
