"""Compute available choices without inspecting task text or starting turns."""

import hashlib
import json
import re
import tomllib
from pathlib import Path

from audit_profile import audit_profile

PROFILE = ".agents/skills-config/agent-skills/choose-codex-model.toml"
PREFERRED = {
    "repeat": "gpt-6-luna",
    "visual": "gpt-6.1-terra",
    "code": "gpt-6.2-sol",
    "complex": "gpt-6.3-astra",
}
DEFAULTS = {"reserve_percent": 20, "execution_effort": "low", "plan_effort": "medium"}


def preferences(cwd: Path) -> dict:
    for root in (cwd, *cwd.parents):
        path = root / PROFILE
        if path.is_file():
            options = json.loads(schema_path().read_text())["options"]
            values = tomllib.loads(path.read_text())
            audit = audit_profile(values, options)
            if audit.invalid or audit.unknown:
                raise ValueError("Invalid advisor profile")
            return DEFAULTS | {k: values[k] for k in DEFAULTS if k in values}
        if (root / ".git").exists():
            break
    return DEFAULTS


def identifier(value):
    return isinstance(value, str) and re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", value
    )


def capabilities(models):
    choices = {}
    for item in models:
        if not isinstance(item, dict) or item.get("hidden"):
            continue
        name = item.get("model")
        options = item.get("supportedReasoningEfforts")
        inputs = item.get("inputModalities")
        if (
            not identifier(name)
            or not isinstance(options, list)
            or not isinstance(inputs, list)
        ):
            continue
        efforts = {
            e.get("reasoningEffort")
            for e in options
            if isinstance(e, dict) and identifier(e.get("reasoningEffort"))
        }
        if efforts:
            choices[name] = (
                sorted(efforts),
                sorted(i for i in inputs if identifier(i)),
            )
    return choices


def signature(models):
    encoded = json.dumps(capabilities(models), sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def select(
    models, task, planning, *, reserve=False, chosen=None, effort=None, prefs=DEFAULTS
):
    choices = capabilities(models)
    priority = [chosen] if chosen else [PREFERRED[task], PREFERRED["code"], *choices]
    target = prefs["plan_effort" if planning else "execution_effort"]
    if task == "complex":
        target = "high"
    elif reserve:
        target = "low"
    for name in priority:
        if name not in choices:
            continue
        efforts, inputs = choices[name]
        if ("image" if task == "visual" else "text") not in inputs:
            continue
        for level in [effort] if effort else [target, "medium", "low", "high"]:
            if level in efforts:
                return name, level
    return None


def usage(limits, now, threshold=20):
    remaining = {}
    ahead = False
    for key in ("primary", "secondary"):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        mins, used, reset = (
            window.get(k) for k in ("windowDurationMins", "usedPercent", "resetsAt")
        )
        if (
            type(used) not in (int, float)
            or not 0 <= used <= 100
            or mins not in (300, 10080)
        ):
            continue
        duration = mins * 60
        if reset is not None and (
            type(reset) is not int or not now < reset <= now + duration
        ):
            continue
        remaining["weekly" if mins == 10080 else "5h"] = 100 - used
        if mins == 10080 and reset is not None:
            ahead = used * duration > 100 * (duration - (reset - now))
    return {
        "remaining": remaining,
        "ahead": ahead,
        "complete": len(remaining) == 2,
        "reserve": any(value <= threshold for value in remaining.values()),
        "plus": limits.get("planType") == "plus",
    }


def schema_path():
    bundled = Path(__file__).with_name("config-options.json")
    if bundled.is_file():
        return bundled
    return (
        Path(__file__).resolve().parents[2]
        / "skills/choose-codex-model/config-options.json"
    )
