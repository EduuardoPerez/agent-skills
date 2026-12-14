import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path

from advisor_support import ASTRA, CATALOG, LIMITS, LUNA, SOL, TERRA, model
from advisor import policy, inspector


class SelectionTests(unittest.TestCase):
    def test_routes_by_acceptance_risk_and_plan_mode(self):
        for task, planning, expected in [
            ("repeat", False, (LUNA, "low")),
            ("visual", True, (TERRA, "medium")),
            ("code", False, (SOL, "low")),
            ("code", True, (SOL, "medium")),
            ("complex", False, (ASTRA, "high")),
        ]:
            self.assertEqual(policy.select(CATALOG, task, planning), expected)

    def test_limits_and_explicit_choices(self):
        self.assertEqual(
            policy.select(CATALOG, "code", True, reserve=True), (SOL, "low")
        )
        self.assertEqual(
            policy.select(CATALOG, "complex", True, reserve=True), (ASTRA, "high")
        )
        self.assertEqual(
            policy.select(
                CATALOG, "code", False, reserve=True, chosen=ASTRA, effort="high"
            ),
            (ASTRA, "high"),
        )
        self.assertIsNone(policy.select(CATALOG, "code", False, chosen="missing"))
        self.assertIsNone(policy.select(CATALOG, "code", False, effort="max"))

    def test_fallback_uses_only_visible_compatible_models_and_efforts(self):
        items = [
            model(TERRA) | {"hidden": True},
            model(SOL) | {"inputModalities": ["text"]},
            model("alt", ["medium"]),
        ]
        self.assertEqual(policy.select(items, "visual", False), ("alt", "medium"))
        self.assertIsNone(policy.select(items[:2], "visual", False))
        self.assertIsNone(policy.select([], "code", False))

    def test_pacing_and_reserve_boundaries_and_missing_windows(self):
        report = policy.usage(LIMITS, 0)
        self.assertFalse(report["reserve"] or report["ahead"])
        self.assertEqual(report["remaining"], {"5h": 90, "weekly": 75})
        for key in ("primary", "secondary"):
            report = policy.usage(LIMITS | {key: LIMITS[key] | {"usedPercent": 80}}, 0)
            self.assertTrue(report["reserve"])
            self.assertEqual(report["ahead"], key == "secondary")
        self.assertFalse(policy.usage(LIMITS, 302401)["complete"])
        self.assertFalse(policy.usage({"primary": {}}, 0)["complete"])
        self.assertFalse(policy.usage(LIMITS | {"secondary": None}, 0)["ahead"])
        self.assertFalse(policy.usage(LIMITS, 0, threshold=10)["reserve"])

    def test_profile_and_catalog_signature(self):
        with TemporaryDirectory() as d:
            path = Path(d) / policy.PROFILE
            path.parent.mkdir(parents=True)
            path.write_text("reserve_percent = 27")
            self.assertEqual(policy.preferences(Path(d))["reserve_percent"], 27)
            path.write_text("reserve_percent = -1")
            with self.assertRaises(ValueError):
                policy.preferences(Path(d))
        self.assertEqual(
            policy.signature(CATALOG), policy.signature(list(reversed(CATALOG)))
        )
        self.assertNotEqual(
            policy.signature(CATALOG), policy.signature([model(SOL, ["low"])])
        )

    def test_rpc_pagination_and_partial_failure(self):
        with TemporaryDirectory() as d:
            stub = Path(d) / "codex"
            stub.write_text("""#!/usr/bin/env python3
import sys, json
ready = False
for line in sys.stdin:
    msg = json.loads(line)
    method = msg["method"]
    if method == "initialized":
        ready = True
        continue
    assert ready or method == "initialize"
    result = {}
    if method == "model/list":
        last = msg["params"].get("cursor") == "next"
        result = {"data":[{"model":"two" if last else "one"}], "nextCursor":None if last else "next"}
    if method in ("skills/list","hooks/list"):
        result = {"data":[{method.split("/")[0]:[{}]}]}
    print(json.dumps({"method":"notice"}))
    reply = {"error":{"code":1}} if method.startswith("account") else {"result":result}
    print(json.dumps({"id":msg["id"], **reply}), flush=True)
""")
            stub.chmod(0o700)
            data = inspector.inspect(str(stub), Path(d), health=True)
            self.assertEqual([v["model"] for v in data["models"]], ["one", "two"])
            self.assertEqual(data["limits"], {})
            self.assertEqual(data["hooks"], [{}])
            self.assertEqual(data["skills"], [{}])
        with patch(
            "advisor.inspector.asyncio.create_subprocess_exec", side_effect=OSError
        ):
            self.assertEqual(inspector.inspect("missing", Path(".")), {})
