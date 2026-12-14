import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from advisor_support import CATALOG
from advisor import updates, policy, storage


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.sqlite"
        self.now = updates.BASELINE
        self.signature = policy.signature(CATALOG)

    def test_week_catalog_change_explicit_and_concurrent_lease(self):
        self.assertFalse(updates.claim(self.db, self.signature, self.now))
        self.assertFalse(updates.claim(self.db, self.signature, self.now + 6 * 86400))
        self.assertTrue(
            updates.claim(self.db, policy.signature(CATALOG[:-1]), self.now + 6 * 86400)
        )
        self.assertFalse(
            updates.claim(self.db, self.signature, self.now + 6 * 86400, force=True)
        )
        with ThreadPoolExecutor(4) as pool:
            claims = list(
                pool.map(
                    lambda _: updates.claim(
                        self.db, self.signature, self.now + 7 * 86400
                    ),
                    range(6),
                )
            )
        self.assertEqual(sum(claims), 1)

    def test_candidate_needs_evidence_and_decision_is_revision_specific(self):
        def changed(ref, previous):
            return (
                {
                    "revision": "a" * 40,
                    "sha256": "e" * 64,
                    "updated": "2027-01-10",
                    "license": "MIT",
                }
                if ref["id"] == "router"
                else previous
            )

        with (
            patch.object(updates, "poll", changed),
            patch.object(updates, "pulls", return_value=[11]),
        ):
            report = updates.check(self.db, self.signature, self.now, force=True)
            self.assertEqual(list(report["pending"]), ["router"])
            self.assertEqual(report["open_prs"], [11])
            self.assertEqual(report["pending"]["router"]["revision"], "a" * 40)
            with self.assertRaises(ValueError):
                updates.decide(self.db, "router", "b" * 64, "dismissed", self.now)
            updates.decide(self.db, "router", "e" * 64, "dismissed", self.now)
            self.assertFalse(
                updates.check(self.db, self.signature, self.now + 10, force=True)[
                    "pending"
                ]
            )
        with storage.database(self.db) as db:
            self.assertIn("dismissed", str(storage.history(db)))

    def test_offline_keeps_previous_baseline_and_sets_backoff(self):
        with patch.object(updates, "poll", side_effect=OSError):
            report = updates.check(self.db, self.signature, self.now + 8 * 86400)
        self.assertEqual(len(report["failed"]), 7)
        self.assertFalse(report["pending"])
        self.assertFalse(
            updates.claim(self.db, self.signature, self.now + 8 * 86400 + 10)
        )
        self.assertTrue(
            updates.claim(self.db, self.signature, self.now + 8 * 86400 + 3700)
        )

    def test_no_body_download_for_same_github_revision(self):
        ref = updates.sources()["router"]

        def fetch(url, etag=None):
            if "commits?" not in url:
                raise AssertionError("unexpected content download")
            return ('[{"sha":"' + ref["revision"] + '"}]').encode(), {}

        with patch.object(updates, "fetch", fetch):
            self.assertEqual(updates.poll(ref, ref)["sha256"], ref["sha256"])

    def test_dynamic_listing_ignores_decoration_but_tracks_skill_text(self):
        ref = updates.sources()["selection"]

        def checked(text):
            with patch.object(updates, "fetch", return_value=(text.encode(), {})):
                return updates.poll(ref, ref)["sha256"]

        page = '<time datetime="2026-10-28">Oct</time><section id="skill-md">policy</section>'
        self.assertEqual(checked(page), checked("banner" + page))
        self.assertNotEqual(checked(page), checked(page.replace("policy", "change")))

    def test_pending_report_contains_a_usable_review_command(self):
        def changed(ref, previous):
            return (
                previous | {"sha256": "d" * 64} if ref["id"] == "router" else previous
            )

        with (
            patch.object(updates, "poll", changed),
            patch.object(updates, "pulls", return_value=[]),
        ):
            report = updates.check(self.db, self.signature, self.now, force=True)
        self.assertIn(
            "codex-model-advisor review router " + "d" * 64,
            report["pending"]["router"]["command"],
        )
        self.assertIn("covered", report["outcomes"])
