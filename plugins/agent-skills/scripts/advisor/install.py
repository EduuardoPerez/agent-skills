"""Install only user-scoped files. Never grant hook trust."""

import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from . import VERSION, policy
from .layout import EVENTS, LABEL, atomic, digest

SETTINGS = {
    "model": policy.PREFERRED["code"],
    "model_reasoning_effort": "low",
    "plan_mode_reasoning_effort": "medium",
    "service_tier": "default",
}


def edit_config(text, previous=None):
    before = tomllib.loads(text)
    expected = before.copy()
    saved = {}
    for key, value in SETTINGS.items():
        if previous is not None:
            if before.get(key) != value or key not in previous:
                continue
            value = previous[key]
        pattern = rf"""(?m)^([ \t]*{key}[ \t]*=[ \t]*)(["'])[a-zA-Z0-9._-]+\2([ \t]*(?:#.*)?$)"""
        if key in before:
            match = re.search(pattern, text)
            if not match or not isinstance(before[key], str):
                raise ValueError("Cannot safely update model settings")
            saved[key] = before[key]
            replacement = (
                match[1] + json.dumps(value) + match[3]
                if value is not None
                else match[3].strip()
            )
            text = text[: match.start()] + replacement + text[match.end() :]
        else:
            saved[key] = None
            text = f"{key} = {json.dumps(value)}\n" + text
        if value is None:
            expected.pop(key, None)
        else:
            expected[key] = value
    if tomllib.loads(text) != expected:
        raise ValueError("Unsupported TOML structure")
    return text, saved


def edit_hooks(paths, remove=False):
    data = json.loads(paths.hooks.read_text()) if paths.hooks.exists() else {}
    hooks = data.setdefault("hooks", {})
    for event in EVENTS:
        groups = hooks.setdefault(event, [])
        for group in list(groups):
            handlers = group["hooks"]
            kept = [h for h in handlers if h.get("command") != paths.command]
            if len(kept) != len(handlers):
                if kept:
                    group["hooks"] = kept
                else:
                    groups.remove(group)
        if not remove:
            groups.append(
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": paths.command,
                            "timeout": 3 if event == "Interrupt" else 35,
                            "statusMessage": "Codex Model Advisor",
                        }
                    ]
                }
            )
        elif not groups:
            hooks.pop(event)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# launchd can still report a missing interpreter or broken entry point.
WATCH = """if "$1" supervise; then
  if [ -f "$2" ]; then
    /usr/bin/osascript -e 'display notification "Supervisor recovered." with title "Codex Model Advisor"' && /bin/rm -f "$2"
  fi
  exit 0
fi
last=$(/usr/bin/stat -f %m "$2" 2>/dev/null || echo 0)
if [ $(( $(/bin/date +%s) - last )) -ge 86400 ]; then
  /usr/bin/osascript -e 'display notification "Supervisor failed. Check Python and reinstall the advisor." with title "Codex Model Advisor"' && /usr/bin/touch "$2"
fi
exit 1"""


def stage(paths, plugin, codex):
    previous = json.loads(paths.manifest.read_text()) if paths.manifest.exists() else {}
    config = paths.config.read_text() if paths.config.exists() else ""
    if previous:
        # The first install owns the defaults. Later edits belong to the user.
        tomllib.loads(config)
        updated, saved = config, previous["original"]
    else:
        updated, saved = edit_config(config)
    hooks = edit_hooks(paths)
    skill = plugin / "skills/choose-codex-model"
    if json.loads((plugin / "plugin.json").read_text())["version"] != VERSION:
        raise ValueError("Incompatible plugin version")
    scripts = plugin / "scripts"
    files = {
        name: (scripts / name).read_bytes()
        for name in ("codex_model_advisor.py", "audit_profile.py")
    }
    for source in (scripts / "advisor").glob("*.py"):
        files["advisor/" + source.name] = source.read_bytes()
    files["advisor/references.json"] = (
        scripts / "advisor/references.json"
    ).read_bytes()
    files["advisor/config-options.json"] = (skill / "config-options.json").read_bytes()
    python = str(Path(sys.executable).resolve())
    entry = shlex.join(
        [python, "-I", "-B", str(paths.runtime / "codex_model_advisor.py")]
    )
    launcher = f'#!/bin/sh\nexport CODEX_HOME={shlex.quote(str(paths.codex))}\nexec {entry} "$@"\n'.encode()
    agent = plistlib.dumps(
        {
            "Label": LABEL,
            "RunAtLoad": True,
            "StartInterval": 1800,
            "ProgramArguments": [
                "/bin/sh",
                "-c",
                WATCH,
                LABEL,
                str(paths.bin),
                str(paths.root / "supervisor-failed"),
            ],
            "WorkingDirectory": str(paths.home),
            "EnvironmentVariables": {
                "PATH": str(Path(codex).parent) + ":/usr/bin:/bin:/usr/sbin:/sbin"
            },
        }
    )
    manifest = {
        "version": VERSION,
        "python": python,
        "codex": str(codex),
        "skill": digest(skill / "SKILL.md"),
        "original": saved,
        "files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
        "launcher": hashlib.sha256(launcher).hexdigest(),
        "agent": hashlib.sha256(agent).hexdigest(),
    }
    writes = {paths.runtime / k: (v, 0o600) for k, v in files.items()}
    writes.update({paths.bin: (launcher, 0o700), paths.plist: (agent, 0o600)})
    for path in writes:
        if path.exists() and not previous:
            raise ValueError("Advisor destination already exists")
    writes.update(
        {
            paths.config: (updated, 0o600),
            paths.hooks: (hooks, 0o600),
            paths.manifest: (json.dumps(manifest, indent=2), 0o600),
        }
    )
    apply(writes)


def apply(writes):
    originals = {}
    for path in writes:
        if path.is_symlink():
            raise ValueError("Refusing to replace a symbolic link")
        originals[path] = (
            (path.read_bytes(), path.stat().st_mode & 0o777) if path.exists() else None
        )
    done = []
    try:
        for path, (content, mode) in writes.items():
            atomic(path, content, mode)
            done.append(path)
    except OSError:
        for path in reversed(done):
            if originals[path] is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, *originals[path])
        raise


def remove(paths):
    if not paths.manifest.is_file():
        return
    info = json.loads(paths.manifest.read_text())
    writes = {}
    if paths.config.exists():
        restored, _ = edit_config(paths.config.read_text(), info["original"])
        writes[paths.config] = (restored, 0o600)
    if paths.hooks.exists():
        writes[paths.hooks] = (edit_hooks(paths, remove=True), 0o600)
    apply(writes)
    owned = {paths.bin: info["launcher"], paths.plist: info["agent"]}
    for name, sha in info["files"].items():
        path = paths.runtime / name
        if not path.resolve().is_relative_to(paths.runtime.resolve()):
            raise ValueError("Invalid advisor file path")
        owned[path] = sha
    for path, sha in owned.items():
        if path.is_file() and digest(path) == sha:
            path.unlink()
    paths.manifest.unlink()


def configure(paths, plugin, uninstall=False, cursor=False):
    if sys.platform != "darwin" or sys.version_info < (3, 15):
        raise ValueError("Installation requires macOS and Python 3.15+")
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + LABEL
    if uninstall:
        if not paths.manifest.exists():
            return
    else:
        codex = shutil.which("codex")
        if not codex:
            raise ValueError("Codex CLI is required")
        stage(paths, plugin, codex)
    if (
        subprocess.run(["launchctl", "print", target], capture_output=True).returncode
        == 0
    ):
        subprocess.run(["launchctl", "bootout", target], check=True)
    if uninstall:
        remove(paths)
        return
    subprocess.run(["launchctl", "bootstrap", domain, str(paths.plist)], check=True)
    if cursor:
        installed = subprocess.check_output(["cursor", "--list-extensions"], text=True)
        if "openai.chatgpt" not in installed.lower().splitlines():
            subprocess.run(
                ["cursor", "--install-extension", "openai.chatgpt"], check=True
            )
