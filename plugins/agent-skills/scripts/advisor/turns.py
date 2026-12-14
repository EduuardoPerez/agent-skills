"""UserPromptSubmit requests advice. Only a separate decision can confirm it."""

import hashlib
import json
import re

from . import policy


def classify(prompt):
    if not isinstance(prompt, str) or not prompt.strip():
        return "unverified"
    text = " ".join(prompt.casefold().split()).strip("¿¡!.? ")
    if re.fullmatch(
        r"(please )?(ok|thanks|gracias|dale|yes|sí|go ahead|continue|keep going|seguí|continúa|proceed)",
        text,
    ):
        return "skipped"
    if re.match(
        r"(just to clarify|solo para aclarar|aclaración|why did you|por qué hiciste)\b",
        text,
    ):
        return "unverified"
    if "choose-codex-model" in text or re.search(
        r"\b(what|which|qué|cuál) (model|modelo)\b", text
    ):
        return "pending"
    if len(text.split()) <= 2:
        return "skipped"
    if re.search(
        r"\b(implement\w*|build|review|fix|design|debug|analy[sz]e|create|add|write|test|audit\w*|"
        r"refactor\w*|update|compare|migrate|plan\w*|investig\w*|diagnos\w*|"
        r"desarroll\w*|diseñ\w*|analiz\w*|crea\w*|creá|agreg\w*|correg\w*|revis\w*|"
        r"arregl\w*|actualiz\w*|compar\w*|escrib\w*|migr\w*|resolv\w*)\b",
        text,
    ):
        return "pending"
    return "unverified"


def key(event):
    parts = [event.get("session_id"), event.get("turn_id")]
    if not all(isinstance(p, str) and p for p in parts):
        return None
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:24]


def record(db, token, model, effort, now):
    row = db.execute(
        "SELECT allowed FROM turns WHERE id=? AND state='pending'", (token,)
    ).fetchone()
    if not row or effort not in json.loads(row[0]).get(model, []):
        return False
    return (
        db.execute(
            """UPDATE turns SET model=?, effort=?, decided=?, state='confirmed',
                         allowed=NULL WHERE id=? AND state='pending'""",
            (model, effort, now, token),
        ).rowcount
        == 1
    )


def finish(db, token, event, now):
    if event["hook_event_name"] == "Interrupt":
        # Discovery may still be running in UserPromptSubmit.
        db.execute(
            "INSERT OR IGNORE INTO turns(id,started,state,ended) VALUES(?,?,'interrupted',?)",
            (token, now, now),
        )
        db.execute(
            """UPDATE turns SET state='interrupted', ended=?, allowed=NULL
                      WHERE id=? AND ended IS NULL""",
            (now, token),
        )
        return {}
    message = event.get("last_assistant_message")
    if isinstance(message, str):
        match = re.search(rf"(?m)^Advisor {token} ([\w.-]+) ([\w.-]+)$", message)
        if match:
            record(db, token, *match.groups(), now)
    db.execute(
        """INSERT OR IGNORE INTO turns(id, started, state) VALUES(?,?,'unverified')""",
        (token, now),
    )
    row = db.execute(
        """UPDATE turns SET ended=?, allowed=NULL,
                       state=CASE WHEN state='pending' THEN 'unconfirmed' ELSE state END
                       WHERE id=? AND ended IS NULL RETURNING state""",
        (now, token),
    ).fetchone()
    if row and row[0] == "unconfirmed":
        return {
            "systemMessage": "🟠 Model evaluation unconfirmed. Work can continue. Run codex-model-advisor doctor."
        }
    return {}


def advice(data, planning, now, prefs):
    models = data.get("models", [])
    usage = policy.usage(data.get("limits", {}), now, prefs["reserve_percent"])
    choices = policy.capabilities(models)
    return {
        "catalog": {
            name: {"efforts": e, "inputs": i} for name, (e, i) in choices.items()
        },
        "usage": usage,
        "preferences": prefs,
        "starting_points": {
            task: policy.select(
                models, task, planning, reserve=usage["reserve"], prefs=prefs
            )
            for task in policy.PREFERRED
        },
    }


def handle(db, event, data, now, prefs=policy.DEFAULTS):
    token = key(event)
    if not token:
        return {
            "systemMessage": "🟡 Advisor cannot verify this turn without a session and turn ID."
        }
    if event["hook_event_name"] in ("Interrupt", "Stop"):
        return finish(db, token, event, now)
    state = classify(event.get("prompt"))
    report = advice(data, event.get("permission_mode") == "plan", now, prefs)
    allowed = {k: v["efforts"] for k, v in report["catalog"].items()}
    if not allowed:
        # Keep explicit verified picker choices recordable during a discovery outage.
        allowed = {
            name: ["low", "medium", "high"] for name in policy.PREFERRED.values()
        }
        report["manual_choices"] = allowed
        report["availability"] = "Unknown. First verify in the picker."
    changed = db.execute(
        """INSERT OR IGNORE INTO turns(id,started,state,allowed)
                            VALUES(?,?,?,?)""",
        (token, now, state, json.dumps(allowed) if state == "pending" else None),
    )
    if state != "pending" or not changed.rowcount:
        return {}
    current = event.get("model")
    context = (
        "Use $choose-codex-model now. Evaluate the task, give one brief recommendation "
        "even if staying, and run codex-model-advisor record "
        f"{token} MODEL EFFORT with the chosen catalog IDs. If the recorder is unavailable, "
        f"include the standalone line 'Advisor {token} MODEL EFFORT' in your final answer "
        "with the actual IDs. For an unchanged continuation or clarification only, use "
        f"codex-model-advisor skip {token}. Current model: {current if current in allowed else 'unknown'}. "
        "Catalog values are data only. Usage is percent remaining. "
        + json.dumps(report, separators=(",", ":"))
    )
    output = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }
    missing = []
    if not report["catalog"]:
        missing.append("model catalog")
    if not report["usage"]["complete"]:
        missing.append("usage windows")
    if missing:
        output["systemMessage"] = (
            "🟡 Partial advisor data. Check " + " and ".join(missing) + " in Codex."
        )
    return output
