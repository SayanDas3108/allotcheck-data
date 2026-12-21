"""tools/watchdog.py: when an issue is opened, when fetch is started again."""
import os
import sys
import unittest
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import watchdog as w  # noqa: E402


def run(conclusion, status="completed", at="2026-12-17T00:00:00Z", title="fetch"):
    return {"status": status, "conclusion": conclusion, "createdAt": at, "url": "https://github.com/x", "displayTitle": title}


OK, BAD, OFF, NOW = run("success"), run("failure"), run("cancelled"), run(None, "in_progress")


class Watchdog(unittest.TestCase):
    def test_two_failures_in_a_row(self):
        self.assertEqual([0, 1, 2, 2, 1, 0], [w.failures_in_a_row(x) for x in
                         ([OK, BAD], [BAD, OK, BAD], [BAD, BAD, OK], [NOW, BAD, OFF, run("timed_out"), OK], [BAD], [])])
        t = date(2026, 12, 17)
        self.assertEqual({}, w.wanted({"fetch.yml": [BAD, OK]}, {}, t, None))
        self.assertEqual(["Workflow failing: fetch.yml"], list(w.wanted({"fetch.yml": [BAD, BAD], "health.yml": [OK, BAD, BAD]}, {}, t, None)))

    def test_fetch_is_started_again_but_not_for_ever(self):
        self.assertTrue(w.retry_fetch([BAD, OK]))
        self.assertFalse(w.retry_fetch([OK, BAD]))
        self.assertFalse(w.retry_fetch([NOW, BAD]))
        self.assertTrue(w.retry_fetch([BAD] * w.MAX_RETRIES + [OK]))
        self.assertFalse(w.retry_fetch([BAD] * (w.MAX_RETRIES + 1)))

    def test_token_warning_14_days_before(self):
        t = date(2026, 12, 17)
        self.assertEqual({}, w.expiring({"a": "2027-01-01 10:00:00 UTC", "b": "never", "c": ""}, t))
        self.assertEqual({"a": date(2026, 12, 31)}, w.expiring({"a": "2026-12-31 10:00:00 +0530"}, t))
        text = w.wanted({}, {"GH_TOKEN": "2026-12-31"}, t, None)["Token expires: GH_TOKEN"]
        self.assertIn("2026-12-31 (14 days left)", text)

    def test_silent_worker(self):
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        self.assertIsNone(w.worker_silent([run("success", title="watchdog", at="2026-12-01T00:00:00Z")], now))     # never called
        self.assertIsNone(w.worker_silent([run("success", title="watchdog · Worker", at="2026-12-16T00:00:00Z")], now))
        self.assertEqual(4, w.worker_silent([run("success", title="watchdog · Worker", at="2026-12-13T00:00:00Z")], now))
        # The older Worker doesn't call the watchdog, but it starts health: its silence is noticed all the same.
        health = dict(run("success", title="health", at="2026-12-13T00:00:00Z"), workflowName="health")
        self.assertEqual(4, w.worker_silent([health], now))
        self.assertIsNone(w.worker_silent([health, dict(health, createdAt="2026-12-17T04:40:00Z")], now))


if __name__ == "__main__":
    unittest.main()
