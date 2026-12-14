"""Diagnostics shared by SessionStart, doctor and the independent LaunchAgent."""

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

from . import VERSION, policy, storage, turns
from .layout import EVENTS, atomic, digest

TRANSIENT = {"quota", "catalog", "inspection", "profile"}


def discovery(paths, data, now):
    issues = {}
    if "skills" in data:
        skill = next(
            (
                s
                for s in data["skills"]
                if isinstance(s, dict)
                and s.get("name")
                in ("choose-codex-model", "agent-skills:choose-codex-model")
            ),
            None,
        )
        if not skill or not Path(skill.get("path") or "").is_file():
            issues["skill_missing"] = (
                "Install the agent-skills plugin and restart Codex."
            )
        elif not skill.get("enabled"):
            issues["skill_disabled"] = "Enable choose-codex-model in Codex."
        elif paths.manifest.exists():
            try:
                info = json.loads(paths.manifest.read_text())
                if digest(Path(skill["path"])) != info["skill"]:
                    issues["version"] = (
                        "Skill and advisor differ. Reinstall from the matching plugin."
                    )
            except (OSError, ValueError, KeyError, TypeError):
                issues["version"] = (
                    "Cannot verify installed skill. Reinstall the advisor."
                )
    if "hooks" in data:
        for event in EVENTS:
            matches = [
                h
                for h in data["hooks"]
                if isinstance(h, dict)
                and h.get("eventName") == event[0].lower() + event[1:]
                and h.get("command") == paths.command
            ]
            if len(matches) != 1:
                issues[event] = (
                    f"{event} missing or duplicated. Check /hooks and reinstall."
                )
            elif not matches[0].get("enabled") or matches[0].get("trustStatus") not in (
                "trusted",
                "managed",
            ):
                issues[event] = f"Review and enable {event} in /hooks."
    if "hooks" not in data or "skills" not in data:
        issues["inspection"] = (
            "Cannot verify installation via Codex. Check app-server compatibility."
        )
    if not policy.capabilities(data.get("models", [])):
        issues["catalog"] = "Model catalog unavailable. Check the model picker."
    if not policy.usage(data.get("limits", {}), now)["complete"]:
        issues["quota"] = "Usage windows unavailable. Check sign-in and Usage."
    return issues


def synthetic():
    model = policy.PREFERRED["code"]
    data = {
        "models": [
            {
                "model": model,
                "inputModalities": ["text"],
                "supportedReasoningEfforts": [{"reasoningEffort": "low"}],
            }
        ]
    }
    event = {
        "session_id": "test",
        "turn_id": "test",
        "prompt": "Implement a synthetic test",
        "hook_event_name": "UserPromptSubmit",
    }
    with storage.database(Path(":memory:")) as db:
        reply = turns.handle(db, event, data, 1)
        if "hookSpecificOutput" not in reply or not turns.record(
            db, turns.key(event), model, "low", 2
        ):
            return False
        turns.handle(db, event | {"hook_event_name": "Stop"}, data, 3)
        return storage.stats(db, 4) == {"confirmed": 1}


def heartbeat_issue(paths, now):
    try:
        return not 0 <= now - int(paths.beat.read_text()) <= 3900
    except (OSError, ValueError):
        return True


def integrity(paths):
    issues = {}
    try:
        info = json.loads(paths.manifest.read_text())
        if info["version"] != VERSION or sys.version_info < (3, 15):
            issues["version"] = "Reinstall with Python 3.15+ and the matching plugin."
        for name in ("python", "codex"):
            if not os.access(info[name], os.X_OK):
                issues[name] = f"Restore the {name} executable and reinstall."
        files = {paths.bin: info["launcher"], paths.plist: info["agent"]}
        files.update({paths.runtime / k: v for k, v in info["files"].items()})
        if not os.access(paths.bin, os.X_OK) or any(
            digest(p) != v for p, v in files.items()
        ):
            issues["integrity"] = (
                "Installed files changed. Review and reinstall the advisor."
            )
        features = tomllib.loads(paths.config.read_text()).get("features", {})
        if not features.get("hooks", features.get("codex_hooks", True)):
            issues["hooks"] = (
                "Hooks are disabled. Check Codex configuration and /hooks."
            )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        issues["installation"] = (
            "Installation missing or unreadable. Reinstall the advisor."
        )
    return issues


def local_checks(paths, now, supervisor=False):
    issues = integrity(paths)
    stats = {}
    try:
        with storage.database(paths.db) as db:
            storage.put(db, "last_check", now)
            stats = storage.stats(db, now)
            if stats.get("unconfirmed"):
                issues["unconfirmed"] = (
                    "Recent evaluation missing. Inspect advisor history."
                )
            if db.execute(
                "SELECT 1 FROM turns WHERE state='pending' AND started BETWEEN ? AND ?",
                (now - 7 * storage.DAY, now - 24 * 3600),
            ).fetchone():
                issues["pending"] = (
                    "Long-running turn has no decision. Check activity and /hooks."
                )
    except (OSError, sqlite3.Error):
        issues["storage"] = "Cannot access the advisor database. Check permissions."
    if not supervisor and heartbeat_issue(paths, now):
        issues["supervisor"] = (
            "Supervisor heartbeat missing or stale. Check the LaunchAgent."
        )
    if not synthetic():
        issues["synthetic"] = "Local self-test failed. Reinstall the advisor."
    return issues, stats


def state(issues, stats):
    if issues.keys() - TRANSIENT - {"unconfirmed", "pending"}:
        return "INOPERATIVE"
    if stats.get("unconfirmed") or "pending" in issues:
        return "UNCONFIRMED"
    if issues:
        return "DEGRADED"
    return "HEALTHY" if stats.get("confirmed") else "INACTIVE"


def notify(message):
    subprocess.run(
        [
            "/usr/bin/osascript",
            "-e",
            "on run argv",
            "-e",
            'display notification (item 1 of argv) with title "Codex Model Advisor"',
            "-e",
            "end run",
            "--",
            message,
        ],
        check=True,
        timeout=5,
        capture_output=True,
    )


def notify_changes(paths, issues, now, send=notify):
    # Keep deduplication working even when the database is inaccessible.
    paths.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (paths.root / "notify.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        incidents = (
            json.loads(paths.incidents.read_text()) if paths.incidents.exists() else {}
        )
        messages = []
        for code, message in issues.items():
            incident = incidents.setdefault(code, {"first": now, "checks": 0})
            incident["checks"] += 1
            if code in TRANSIENT and incident["checks"] < 2:
                continue
            if "sent" not in incident or now - incident["sent"] >= storage.DAY:
                messages.append(message)
                incident["sent"] = now
        for code in list(incidents.keys() - issues.keys()):
            if "inspection" in issues and code in (
                *EVENTS,
                "skill_missing",
                "skill_disabled",
            ):
                continue
            if "storage" in issues and code in ("unconfirmed", "pending"):
                continue
            if "sent" in incidents.pop(code):
                messages.append("Recovered: " + code + ".")
        if messages:
            send(" ".join(messages) + " Run codex-model-advisor doctor.")
        atomic(paths.incidents, json.dumps(incidents))
        return messages
