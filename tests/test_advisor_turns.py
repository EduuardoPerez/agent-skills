import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from advisor_support import CATALOG, SOL, LIMITS
from advisor import turns, storage

PROMPT = "Implement the synthetic private fixture with a regression test"
EVENT = {
    "session_id": "private-session",
    "turn_id": "one",
    "model": SOL,
    "prompt": PROMPT,
    "permission_mode": "plan",
    "hook_event_name": "UserPromptSubmit",
}
DATA = {"models": CATALOG, "limits": LIMITS}


class TurnTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "data.sqlite"

    def run_hook(self, event="UserPromptSubmit", data=DATA, **fields):
        with storage.database(self.path) as db:
            return turns.handle(
                db, EVENT | {"hook_event_name": event} | fields, data, 10
            )

    def test_activation_never_confirms_and_stop_warns_once(self):
        reply = self.run_hook()
        context = reply["hookSpecificOutput"]["additionalContext"]
        self.assertIn(turns.key(EVENT), context)
        self.assertIn("medium", context)
        self.assertIn("systemMessage", self.run_hook("Stop"))
        self.assertEqual(self.run_hook("Stop"), {})
        with storage.database(self.path) as db:
            self.assertEqual(storage.stats(db, 20), {"unconfirmed": 1})
        self.assertNotIn(b"private", self.path.read_bytes())

    def test_concurrent_sessions_keep_current_and_interrupt(self):
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: self.run_hook(session_id=str(i)), range(6)))
        for i in range(6):
            key = turns.key(EVENT | {"session_id": str(i)})
            if i % 2:
                with storage.database(self.path) as db:
                    self.assertTrue(turns.record(db, key, SOL, "medium", 11))
                self.assertEqual(self.run_hook("Stop", session_id=str(i)), {})
            else:
                self.run_hook("Interrupt", session_id=str(i))
                self.assertEqual(self.run_hook("Stop", session_id=str(i)), {})
        with storage.database(self.path) as db:
            self.assertEqual(storage.stats(db, 20), {"confirmed": 3, "interrupted": 3})

    def test_strict_receipt_only_for_this_turn_and_advertised_pair(self):
        self.run_hook()
        key = turns.key(EVENT)
        with storage.database(self.path) as db:
            self.assertFalse(turns.record(db, key, "secret", "medium", 11))
            self.assertFalse(turns.record(db, key, SOL, "secret", 11))
        self.assertEqual(
            self.run_hook(
                "Stop", last_assistant_message=f"private\nAdvisor {key} {SOL} low"
            ),
            {},
        )
        self.run_hook(turn_id="two")
        self.assertIn(
            "systemMessage",
            self.run_hook(
                "Stop", turn_id="two", last_assistant_message=f"Advisor {key} {SOL} low"
            ),
        )
        self.assertNotIn(b"private", self.path.read_bytes())

    def test_exclusions_uncertainty_and_fail_open(self):
        for text in (
            "ok",
            "Please continue",
            "¿Por qué?",
            "seguí",
            "Just to clarify the prior question",
        ):
            self.assertNotEqual(turns.classify(text), "pending")
        self.assertEqual(self.run_hook(prompt="thanks"), {})
        self.assertEqual(self.run_hook("Stop"), {})
        self.assertIn("systemMessage", self.run_hook(turn_id="two", data={}))
        self.assertNotIn("decision", self.run_hook(turn_id=None))
        self.assertEqual(self.run_hook("Stop", turn_id="unknown"), {})
        with storage.database(self.path) as db:
            self.assertEqual(storage.stats(db, 20)["unverified"], 1)
        self.assertEqual(turns.classify("Implement the approved plan."), "pending")
        self.assertEqual(
            turns.classify("Diseñá la arquitectura del nuevo módulo"), "pending"
        )

    def test_manual_fallback_is_separate_from_verified_catalog(self):
        result = self.run_hook(data={})
        context = result["hookSpecificOutput"]["additionalContext"]
        self.assertIn("verify in the picker", context)
        self.assertIn('"catalog":{}', context)
        self.assertIn(SOL, context)
        with storage.database(self.path) as db:
            self.assertTrue(turns.record(db, turns.key(EVENT), SOL, "medium", 11))

    def test_interruption_racing_slow_discovery_does_not_create_pending_work(self):
        self.run_hook("Interrupt")
        self.assertEqual(self.run_hook(), {})
        self.assertEqual(self.run_hook("Stop"), {})
        with storage.database(self.path) as db:
            self.assertEqual(storage.stats(db, 20), {"interrupted": 1})
