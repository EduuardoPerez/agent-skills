import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from advisor_support import CATALOG, LIMITS
from advisor import health, storage
from advisor.layout import Layout, EVENTS


class HealthTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.paths = Layout(Path(temp.name))
        self.skill = Path(temp.name) / "SKILL.md"
        self.skill.write_text("synthetic")
        self.data = {
            "models": CATALOG,
            "limits": LIMITS,
            "skills": [
                {
                    "name": "agent-skills:choose-codex-model",
                    "enabled": True,
                    "path": str(self.skill),
                }
            ],
            "hooks": [
                {
                    "eventName": event[0].lower() + event[1:],
                    "command": self.paths.command,
                    "enabled": True,
                    "trustStatus": "trusted",
                }
                for event in EVENTS
            ],
        }
        self.sent = []

    def test_missing_disabled_and_untrusted_components(self):
        self.assertEqual(health.discovery(self.paths, self.data, 10), {})
        self.skill.unlink()
        self.assertIn("skill_missing", health.discovery(self.paths, self.data, 10))
        self.skill.write_text("synthetic")
        self.data["skills"][0]["enabled"] = False
        self.data["hooks"] = [
            h for h in self.data["hooks"] if h["eventName"] != "userPromptSubmit"
        ]
        self.data["hooks"][0]["trustStatus"] = "modified"
        self.data["hooks"][-1]["enabled"] = False
        issues = health.discovery(self.paths, self.data, 10)
        self.assertIn("skill_disabled", issues)
        self.assertIn("UserPromptSubmit", issues)
        self.assertIn("/hooks", issues[EVENTS[0]])
        self.assertIn("Interrupt", issues)
        self.assertEqual(health.state(issues, {}), "INOPERATIVE")

    def test_no_idle_alarm_and_recent_unconfirmed_evaluations(self):
        self.assertEqual(health.state({}, {}), "INACTIVE")
        self.assertEqual(health.state({}, {"confirmed": 1}), "HEALTHY")
        self.assertEqual(health.state({}, {"unconfirmed": 1}), "UNCONFIRMED")
        self.assertEqual(
            health.state(health.discovery(self.paths, {}, 10), {}), "DEGRADED"
        )
        self.assertTrue(health.synthetic())
        self.assertTrue(health.heartbeat_issue(self.paths, 5000))
        self.paths.beat.parent.mkdir(parents=True, exist_ok=True)
        self.paths.beat.write_text("4900")
        self.assertFalse(health.heartbeat_issue(self.paths, 5000))

    def check(self, issues, now):
        health.notify_changes(self.paths, issues, now, self.sent.append)

    def test_offline_reminder_and_recovery(self):
        issues = {"quota": "Usage unavailable"}
        self.check(issues, 1)
        self.check({}, 2)
        self.assertEqual(self.sent, [])
        self.check(issues, 3)
        self.check(issues, 4)
        self.check(issues, 5)
        self.assertEqual(len(self.sent), 1)
        self.check(issues, 86404)
        self.assertEqual(len(self.sent), 2)
        self.check({}, 86405)
        self.check({}, 86406)
        self.assertEqual(len(self.sent), 3)
        self.assertIn("Recovered", self.sent[-1])

    def test_db_failure_reported_once_even_with_concurrent_checks(self):
        self.paths.db.mkdir(parents=True)
        issues, stats = health.local_checks(self.paths, 1, supervisor=True)
        self.assertIn("storage", issues)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda t: self.check(issues, t), [2] * 6))
        self.assertEqual(len(self.sent), 1)
        self.paths.db.rmdir()
        with storage.database(self.paths.db) as db:
            db.execute(
                "INSERT INTO turns(id,started,state,ended) VALUES ('abc',1,'unconfirmed',2)"
            )
        issues, stats = health.local_checks(self.paths, 5, supervisor=True)
        self.assertEqual(stats, {"unconfirmed": 1})
        self.assertNotIn("storage", issues)
        self.assertIn("unconfirmed", issues)
