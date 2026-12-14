import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from advisor_support import CATALOG, LIMITS, PLUGIN, SOL
from advisor import cli, health, storage, turns
from advisor.layout import Layout


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = Layout(Path(tmp.name))
        self.event = {
            "hook_event_name": "UserPromptSubmit",
            "prompt": "Fix the broken sample with tests",
            "session_id": "session",
            "turn_id": "turn",
            "cwd": tmp.name,
        }
        self.data = {"models": CATALOG, "limits": LIMITS}

    def test_hook_record_stop_and_history(self):
        p = self.paths
        with patch.object(cli.inspector, "inspect", return_value=self.data):
            out = cli.hook(p, self.event, 10)
        self.assertIn("hookSpecificOutput", out)
        args = [
            sys.executable,
            PLUGIN / "scripts/codex_model_advisor.py",
            "record",
            turns.key(self.event),
            SOL,
            "low",
        ]
        result = subprocess.run(
            args, env=os.environ | {"HOME": str(p.home)}, capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(cli.hook(p, self.event | {"hook_event_name": "Stop"}, 20), {})
        with storage.database(p.db) as db:
            self.assertEqual(storage.history(db)["turns"][0]["state"], "confirmed")

    def test_session_reports_stopped_supervisor_and_supervisor_never_polls_references(
        self,
    ):
        p = self.paths
        with (
            patch.object(cli.inspector, "inspect", return_value=self.data),
            patch.object(cli.updates, "check", side_effect=AssertionError),
        ):
            self.assertIn(
                "Supervisor",
                cli.hook(p, {"hook_event_name": "SessionStart"}, 10)["systemMessage"],
            )
            with patch.object(health, "notify_changes", return_value=[]):
                cli.diagnose(p, 10, supervisor=True)
                self.assertFalse(health.heartbeat_issue(p, 10))
            self.assertEqual(cli.hook(p, self.event | {"prompt": "ok"}, 11), {})

    def test_failed_or_timed_out_review_never_loses_activation(self):
        for index, error in enumerate(
            [subprocess.TimeoutExpired("review", 10), OSError("offline")]
        ):
            with (
                patch.object(cli, "read", return_value=self.data),
                patch.object(cli.subprocess, "run", side_effect=error),
                patch.object(
                    cli.updates, "check", side_effect=OSError("broken registry")
                ),
            ):
                result = cli.hook(self.paths, self.event | {"turn_id": str(index)}, 10)
            self.assertIn("hookSpecificOutput", result)
            self.assertIn("systemMessage", result)

    def test_review_subprocess_keeps_the_same_database_without_network_when_not_due(
        self,
    ):
        with patch.object(cli, "read", return_value=self.data):
            result = cli.hook(self.paths, self.event, 10)
        self.assertNotIn("systemMessage", result)
        with storage.database(self.paths.db) as db:
            self.assertEqual(storage.get(db, "catalog"), cli.signature(self.data))

    def test_unwritable_state_directory_still_allows_supervision_and_advice(self):
        p = self.paths
        p.state.parent.mkdir(parents=True)
        p.state.write_text("blocked")
        with (
            patch.object(cli, "read", return_value=self.data),
            patch.object(health, "notify_changes", return_value=[]),
        ):
            report = cli.diagnose(p, 10, supervisor=True)
            self.assertIn("storage", report["issues"])
            self.assertEqual(report["last_supervision"], 10)
            result = cli.hook(p, self.event, 11)
            self.assertIn("systemMessage", result)
            context = result["hookSpecificOutput"]["additionalContext"]
            self.assertIn("choose-codex-model", context)
            self.assertNotIn("advisor record", context)
