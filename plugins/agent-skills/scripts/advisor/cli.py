"""CLI and non-blocking lifecycle adapters."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import VERSION, health, inspector, install, policy, storage, turns, updates
from .layout import EVENTS, Layout, atomic


def read(paths, cwd, check=False):
    exe = shutil.which("codex")
    if paths.manifest.is_file():
        with suppress(ValueError, OSError, KeyError, TypeError):
            exe = json.loads(paths.manifest.read_text())["codex"]
    return inspector.inspect(exe, cwd, health=check) if exe else {}


def diagnose(paths, now, supervisor=False, cwd=None):
    data = read(paths, cwd or Path.cwd(), True)
    issues, stats = health.local_checks(paths, now, supervisor)
    issues.update(health.discovery(paths, data, now))
    if supervisor:
        messages = health.notify_changes(paths, issues, now)
        atomic(paths.beat, str(now))
        if messages:
            with suppress(sqlite3.Error, OSError), storage.database(paths.db) as db:
                storage.log(db, now, "notification", messages)
    last = None
    with suppress(OSError, ValueError):
        last = int(paths.beat.read_text())
    return {
        "version": VERSION,
        "status": health.state(issues, stats),
        "issues": issues,
        "last_supervision": last,
        "last_7_days": stats,
        "usage": policy.usage(data.get("limits", {}), now),
        "visible_models": len(policy.capabilities(data.get("models", []))),
    }


def signature(data):
    models = data.get("models", [])
    return policy.signature(models) if policy.capabilities(models) else None


def automatic_review(paths, data, now):
    # A socket timeout cannot bound DNS, redirects or a slow trickle of bytes.
    # Isolate the entire check so a failure never discards the hook context.
    script = Path(__file__).resolve().parents[1] / "codex_model_advisor.py"
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(script), "check-updates", "--automatic"],
            input=json.dumps({"catalog": signature(data), "now": now}),
            env=os.environ | {"HOME": str(paths.home)},
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"pending": {}, "failed": ["review"]}


def hook(paths, event, now):
    name = event["hook_event_name"]
    cwd = Path(event.get("cwd") or Path.cwd())
    if name not in EVENTS:
        return {}
    if name == "SessionStart":
        report = diagnose(paths, now, cwd=cwd)
        if report["issues"]:
            return {
                "systemMessage": "Advisor "
                + report["status"]
                + ". "
                + " ".join(report["issues"].values())
                + " Run codex-model-advisor doctor."
            }
        return {}
    active = (
        name == "UserPromptSubmit" and turns.classify(event.get("prompt")) == "pending"
    )
    prefs = policy.DEFAULTS
    warnings = []
    data = {}
    if active:
        data = read(paths, cwd)
        try:
            prefs = policy.preferences(cwd)
        except (OSError, ValueError):
            warnings.append("Invalid advisor profile. Using defaults.")
    try:
        with storage.database(paths.db) as db:
            result = turns.handle(db, event, data, now, prefs)
    except (OSError, sqlite3.Error):
        result = {
            "systemMessage": "🟡 Advisor storage unavailable. Run codex-model-advisor doctor."
        }
        if active:
            report = turns.advice(
                data, event.get("permission_mode") == "plan", now, prefs
            )
            result["hookSpecificOutput"] = {
                "hookEventName": name,
                "additionalContext": "Use $choose-codex-model. Recording is unavailable. Give advice only. "
                + json.dumps(report, separators=(",", ":")),
            }
        return result
    if "hookSpecificOutput" in result:
        report = automatic_review(paths, data, now)
        if report and report["pending"]:
            result["hookSpecificOutput"]["additionalContext"] += (
                " Pending source review. Read the skill review guidance. "
                "Check history before proposing changes. Do not prepare a PR without approval."
            )
        if report and report["failed"]:
            warnings.append("Reference review incomplete. See advisor history.")
    if warnings:
        result["systemMessage"] = " ".join(
            [result.get("systemMessage", ""), *warnings]
        ).strip()
    return result


def arguments():
    parser = argparse.ArgumentParser(prog="codex-model-advisor")
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install").add_argument("--cursor", action="store_true")
    for name in (
        "uninstall",
        "hook",
        "supervise",
        "doctor",
        "status",
        "inspect",
        "history",
        "test-notification",
    ):
        commands.add_parser(name)
    commands.add_parser("check-updates").add_argument(
        "--automatic", action="store_true", help=argparse.SUPPRESS
    )
    for name in ("record", "skip"):
        command = commands.add_parser(name)
        command.add_argument("turn")
        if name == "record":
            command.add_argument("model")
            command.add_argument("effort")
    review = commands.add_parser("review")
    review.add_argument("source")
    review.add_argument("sha256")
    review.add_argument("outcome", choices=updates.OUTCOMES)
    return parser.parse_args()


def run(args, paths, now):
    command = args.action
    if command in ("install", "uninstall"):
        install.configure(
            paths,
            Path(__file__).resolve().parents[2],
            command == "uninstall",
            getattr(args, "cursor", False),
        )
        return (
            "Review new hooks with /hooks and run doctor."
            if command == "install"
            else "Removed managed components. Local history and Cursor extensions retained."
        )
    if command in ("doctor", "status", "supervise"):
        report = diagnose(paths, now, supervisor=command == "supervise")
        if command == "status":
            return {k: report[k] for k in ("status", "last_supervision", "last_7_days")}
        return report
    if command == "test-notification":
        health.notify("Test notification.")
        return "Notification requested."
    if command == "inspect":
        return turns.advice(
            read(paths, Path.cwd()), False, now, policy.preferences(Path.cwd())
        )
    if command == "check-updates":
        if args.automatic:
            request = json.load(sys.stdin)
            catalog = request["catalog"]
            if catalog is not None and not re.fullmatch("[0-9a-f]{64}", catalog):
                raise ValueError("Invalid catalog signature")
            return updates.check(paths.db, catalog, int(request["now"])) or {}
        report = updates.check(
            paths.db, signature(read(paths, Path.cwd())), now, force=True
        )
        return report or "Review already in progress."
    if command == "review":
        updates.decide(paths.db, args.source, args.sha256, args.outcome, now)
        return "Review recorded."
    with storage.database(paths.db) as db:
        if command == "history":
            return storage.history(db)
        if command == "skip":
            ok = (
                db.execute(
                    "UPDATE turns SET state='skipped', allowed=NULL WHERE id=? AND state='pending'",
                    (args.turn,),
                ).rowcount
                == 1
            )
        else:
            ok = turns.record(db, args.turn, args.model, args.effort, now)
        if not ok:
            raise ValueError("No pending turn or incompatible model and effort")
        return "Recorded."


def main():
    args = arguments()
    os.umask(0o077)
    home = Path.home()
    paths = Layout(
        home, Path(os.environ["CODEX_HOME"]) if os.environ.get("CODEX_HOME") else None
    )
    now = int(time.time())
    if args.action == "hook":
        try:
            output = hook(paths, json.load(sys.stdin), now)
        except Exception:
            # Never log hook input, propagate a blocking exit or request another turn.
            output = {
                "systemMessage": "🟡 Advisor check failed. Work can continue. Run codex-model-advisor doctor."
            }
        print(json.dumps(output))
        return 0
    try:
        result = run(args, paths, now)
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            f"Advisor {args.action} failed ({type(exc).__name__}). Check installation, permissions and input.",
            file=sys.stderr,
        )
        return 1
    if args.action != "supervise":
        print(
            json.dumps(result, indent=2, ensure_ascii=False)
            if isinstance(result, dict)
            else result
        )
    return 0
