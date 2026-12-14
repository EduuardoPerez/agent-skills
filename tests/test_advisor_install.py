import json
import os
import plistlib
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from advisor_support import SOL, PLUGIN
from advisor import install, health
from advisor.layout import Layout, EVENTS


class InstallationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="test advisor ")
        self.addCleanup(tmp.cleanup)
        self.paths = Layout(Path(tmp.name))
        self.paths.codex.mkdir()
        self.original = '# retained\nmodel = "old" # note\nnotify = ["existing"]\n[features]\nhooks = true\n'
        self.paths.config.write_text(self.original)
        self.hooks = {
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "sound"}]}]}
        }
        self.paths.hooks.write_text(json.dumps(self.hooks))

    def install(self):
        install.stage(self.paths, PLUGIN, sys.executable)

    def test_idempotence_and_restore_preserving_user_edits(self):
        p = self.paths
        self.install()
        self.install()
        config = tomllib.loads(p.config.read_text())
        self.assertEqual(config["model"], SOL)
        self.assertEqual(config["notify"], ["existing"])
        self.assertEqual(config["plan_mode_reasoning_effort"], "medium")
        self.assertEqual(config["model_reasoning_effort"], "low")
        self.assertIn("# note", p.config.read_text())
        hooks = json.loads(p.hooks.read_text())["hooks"]
        self.assertEqual(len(hooks["Stop"]), 2)
        self.assertEqual(hooks["Stop"][0], self.hooks["hooks"]["Stop"][0])
        self.assertEqual(set(hooks), set(EVENTS))
        job = plistlib.loads(p.plist.read_bytes())
        self.assertEqual(job["StartInterval"], 1800)
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(health.integrity(p), {})
        p.config.write_text(p.config.read_text().replace('"low"', '"high"'))
        install.remove(p)
        install.remove(p)
        self.assertEqual(json.loads(p.hooks.read_text()), self.hooks)
        config = tomllib.loads(p.config.read_text())
        self.assertEqual(config["model"], "old")
        self.assertEqual(config["model_reasoning_effort"], "high")
        self.assertFalse(p.bin.exists() or p.plist.exists())

    def test_unrelated_launcher_and_malformed_config_are_never_overwritten(self):
        p = self.paths
        p.bin.parent.mkdir(parents=True)
        p.bin.write_text("other")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(p.config.read_text(), self.original)
        p.bin.unlink()
        p.hooks.write_text("{")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(p.config.read_text(), self.original)

    def test_standalone_launcher_and_runtime_integrity(self):
        self.install()
        p = self.paths
        env = os.environ | {"HOME": str(p.home), "CODEX_HOME": str(p.codex)}
        result = subprocess.run(
            [p.bin, "history"],
            cwd=p.home,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(result.stdout)["turns"], [])
        result = subprocess.run(
            [p.bin, "hook"],
            input="broken",
            cwd=p.home,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("systemMessage", json.loads(result.stdout))
        (p.runtime / "advisor/policy.py").write_text("tampered")
        self.assertIn("integrity", health.integrity(p))
        install.remove(p)
        self.assertTrue((p.runtime / "advisor/policy.py").exists())

    def test_reinstall_respects_intervening_preferences(self):
        self.install()
        p = self.paths
        p.config.write_text(
            p.config.read_text().replace('"low"', '"high"').replace(SOL, "other")
        )
        self.install()
        for stage in ("reinstalled", "removed"):
            if stage == "removed":
                install.remove(p)
            config = tomllib.loads(p.config.read_text())
            self.assertEqual(config["model"], "other")
            self.assertEqual(config["model_reasoning_effort"], "high")
