"""User-owned paths independent of the marketplace cache."""

import hashlib
import shlex
import tempfile
from pathlib import Path

EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "Interrupt")
LABEL = "io.github.agent-skills.codex-model-advisor"
NAME = "codex-model-advisor"


class Layout:
    def __init__(self, home: Path, codex_home=None):
        self.home = home
        self.codex = codex_home or home / ".codex"
        self.config = self.codex / "config.toml"
        self.hooks = self.codex / "hooks.json"
        self.root = home / ".local/share" / NAME
        self.runtime = self.root / "runtime"
        self.manifest = self.root / "install.json"
        self.state = home / ".local/state" / NAME
        self.db = self.state / "advisor.sqlite3"
        self.beat = self.state / "heartbeat"
        self.incidents = self.root / "incidents.json"
        self.bin = home / ".local/bin" / NAME
        self.plist = home / "Library/LaunchAgents" / (LABEL + ".plist")
        self.command = shlex.quote(str(self.bin)) + " hook"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic(path, content, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing to replace a symbolic link")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            file.write(content if isinstance(content, bytes) else content.encode())
            file.flush()
            tmp.chmod(mode)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
