from datetime import datetime, timedelta, timezone
import json
import unittest

from journal_fallback import absent_release, action, confirmed_paths, near_primary


class JournalFallbackTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, 21, 13, tzinfo=timezone.utc)
        self.batch = {"from": "2026-12-01", "through": "2026-12-04", "gate": "gate", "posts": "posts"}
        self.first = self.post("2026-12-01_morning", "09:17")
        self.last = self.post("2026-12-04_evening", "20:00")
        self.receipt = {"status": "sent", "mid": "mid.example"}
        self.files = {
            "queue/manifest.json": {"version": 2, "master_gate": "master", "batches": [self.batch]},
            "master": {"enabled": True}, "gate": {"enabled": True}, "posts": [self.first, self.last],
            "state/" + self.first["id"] + ".json": self.receipt,
            "state/" + self.last["id"] + ".json": self.receipt.copy(),
        }

    @staticmethod
    def post(slot, time):
        return {"id": slot, "date": slot[:10], "status": "approved",
                "channels": ["max", "journal"], "publish_at": f"{slot[:10]}T{time}:00+05:00"}

    def scan(self, public=lambda _: None, published=()):
        return absent_release(self.now, self.files.get, public, published)

    def test_delayed_github_run_recovers_old_backlog_across_local_midnight(self):
        self.assertFalse(near_primary(self.now))
        path = "articles/max-2026-12-04-evening.html"
        self.assertEqual(self.scan(), self.last["id"])
        self.assertEqual(self.scan(published={path}), self.first["id"])
        self.assertEqual(self.scan(public=lambda article: b"present" if article == path else None), self.first["id"])

    def test_only_due_approved_missing_sent_receipts_are_considered(self):
        self.last["channels"] = ["max"]
        self.assertEqual(self.scan(), self.first["id"])
        self.receipt["status"] = "pending"
        self.assertIsNone(self.scan())
        self.receipt["status"] = "sent"
        self.receipt["mid"] = ""
        self.assertIsNone(self.scan())
        self.files["state/" + self.last["id"] + ".json"]["mid"] = "mid.test"
        self.last["channels"].append("journal")
        self.last["status"] = "draft"
        self.assertIsNone(self.scan())
        self.last["status"] = "approved"
        self.now = datetime(2026, 12, 4, 15, 5, tzinfo=timezone.utc)
        self.assertIsNone(self.scan())

    def test_master_and_batch_allowlist_gate_recovery(self):
        self.batch["allowlist"] = True
        self.files["gate"]["max_allowed_slots"] = [self.first["id"]]
        self.assertEqual(self.scan(), self.first["id"])
        self.files["master"]["enabled"] = False
        self.assertIsNone(self.scan())

    def test_manifest_belongs_to_the_confirmed_origin(self):
        data = {"release": "known", "files": [{"path": "articles/index.html"}, {"path": "pinterest.xml"}]}
        self.assertEqual(confirmed_paths(json.dumps(data), "known"), {"articles/index.html", "pinterest.xml"})
        with self.assertRaises(ValueError):
            confirmed_paths(json.dumps(data), "different")
        data["files"].clear()
        with self.assertRaises(ValueError):
            confirmed_paths(json.dumps(data), "known")

    def test_build_and_clock_guards_are_bounded(self):
        def row(at, status, name="deploy", trigger="ad_hoc"):
            return {"created_on": at.isoformat(), "latest_stage": {"name": name, "status": status},
                    "deployment_trigger": {"type": trigger}}
        old = self.now - timedelta(hours=4)
        recent = self.now - timedelta(minutes=10)
        self.assertEqual(action([], self.now), "start")
        self.assertEqual(action([row(old, "success")], self.now), "start")
        self.assertEqual(action([row(old, "success"), row(old, "active")], self.now), "active")
        self.assertEqual(action([row(recent, "idle", "queued")], self.now), "active")
        self.assertEqual(action([row(recent, "idle", "queued", "github:push")], self.now), "start")
        for status in ("failure", "success", "canceled"):
            self.assertEqual(action([row(recent, status)], self.now), "recent_build")
        self.assertTrue(near_primary(datetime(2026, 12, 4, 15, 43, tzinfo=timezone.utc)))
        self.assertFalse(near_primary(datetime(2026, 12, 4, 15, 50, tzinfo=timezone.utc)))
