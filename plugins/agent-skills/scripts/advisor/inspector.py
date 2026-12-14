"""Read-only, bounded Codex app-server stdio client."""

import asyncio
import json
from contextlib import suppress
from pathlib import Path

from . import VERSION


async def _read(executable, cwd, health, result):
    proc = await asyncio.create_subprocess_exec(
        executable,
        "app-server",
        "--listen",
        "stdio://",
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=8 * 1024 * 1024,
    )
    counter = 0

    def send(**payload):
        proc.stdin.write(json.dumps(payload).encode() + b"\n")

    async def request(method, **params):
        nonlocal counter
        counter += 1
        send(method=method, id=counter, params=params)
        while line := await proc.stdout.readline():
            msg = json.loads(line)
            if isinstance(msg, dict) and msg.get("id") == counter:
                response = msg.get("result")
                return response if isinstance(response, dict) else None
        raise EOFError

    try:
        hello = await request(
            "initialize",
            clientInfo={"name": "codex_model_advisor", "version": VERSION},
            capabilities={"experimentalApi": True},
        )
        if hello is None:
            return
        send(method="initialized")
        if health:
            for name in ("skills", "hooks"):
                page = await request(name + "/list", cwds=[str(cwd.resolve())])
                if page and page.get("data"):
                    entry = page["data"][0]
                    if isinstance(entry.get(name), list):
                        result[name] = entry[name]
        models = []
        cursor = None
        for _ in range(20):
            page = await request("model/list", includeHidden=False, cursor=cursor)
            if not page or not isinstance(page.get("data"), list):
                break
            models.extend(page["data"])
            cursor = page.get("nextCursor")
            if not cursor:
                result["models"] = models
                break
        limits = await request("account/rateLimits/read") or {}
        by_id = limits.get("rateLimitsByLimitId") or {}
        snapshot = by_id.get("codex") or limits.get("rateLimits")
        result["limits"] = snapshot if isinstance(snapshot, dict) else {}
    finally:
        with suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


def inspect(executable: str, cwd: Path, health=False, timeout=8) -> dict:
    result = {}
    try:
        asyncio.run(asyncio.wait_for(_read(executable, cwd, health, result), timeout))
    except (
        OSError,
        EOFError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        IndexError,
    ):
        # A missing section is unknown. Preserve successful reads on timeout.
        pass
    return result
