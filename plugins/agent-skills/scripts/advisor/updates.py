"""Metadata review only. Never load downloaded code or modify a repository."""

import hashlib
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import storage

BASELINE = int(datetime(2026, 12, 14, tzinfo=timezone.utc).timestamp())
OUTCOMES = ("dismissed", "covered", "proposed", "approved", "deferred")
REMOTE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    HTTPException,
    AttributeError,
)


def sources():
    return json.loads(Path(__file__).with_name("references.json").read_text())


def claim(path, signature, now, force=False):
    with storage.database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        if storage.get(db, "lease", 0) > now:
            return False
        last = storage.get(db, "updates", {})
        previous = storage.get(db, "catalog")
        if signature and not previous:
            storage.put(db, "catalog", signature)
        changed = bool(previous and signature and previous != signature)
        due = now - last.get("checked", BASELINE) >= 7 * storage.DAY
        if not force:
            if last.get("failed"):
                if now - last["checked"] < 3600:
                    return False
            elif not (due or changed):
                return False
        storage.put(db, "lease", now + 120)
        return True


def fetch(url, etag=None):
    headers = {"User-Agent": "codex-model-advisor"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urlopen(Request(url, headers=headers), timeout=4) as response:
            body = response.read(2_000_001)
            if not body or len(body) > 2_000_000:
                raise ValueError("Invalid response size")
            return body, response.headers
    except HTTPError as error:
        if error.code == 304:
            return None, {}
        raise


def poll(ref, previous):
    repo = ref.get("repo")
    url = "https://api.github.com/repos/" + repo if repo else ref["url"]
    raw, headers = fetch(
        url + "/commits?per_page=1" if repo else url, previous.get("etag")
    )
    if raw is None:
        return previous
    item = previous.copy()
    item["etag"] = headers.get("ETag")
    if repo:
        commit = json.loads(raw)[0]
        rev = commit["sha"]
        if not re.fullmatch("[0-9a-f]{40}", rev):
            raise ValueError("Invalid revision")
        if rev == previous["revision"]:
            return item
        item["revision"] = rev
        item["updated"] = date.fromisoformat(
            commit["commit"]["committer"]["date"][:10]
        ).isoformat()
        metadata = json.loads(fetch(url)[0])
        license_id = (metadata.get("license") or {}).get("spdx_id") or "NOASSERTION"
        if not re.fullmatch("[A-Za-z0-9.+-]{1,60}", license_id):
            raise ValueError("Invalid license")
        item["license"] = license_id
        raw, _ = fetch(f"https://raw.githubusercontent.com/{repo}/{rev}/SKILL.md")
    if ref["id"] == "selection":
        page = raw.decode()
        section = re.search(
            r'<section [^>]*id="skill-md"[^>]*>(.*?)</section>', page, re.S
        )
        stamp = re.search(r'<time datetime="([0-9-]+)"', page)
        if not section or not stamp:
            raise ValueError("Missing skill section or update date")
        item["updated"] = date.fromisoformat(stamp[1]).isoformat()
        text = html.unescape(re.sub(r"<[^>]*>", " ", section[1]))
        raw = " ".join(text.split()).encode()
    item["sha256"] = hashlib.sha256(raw).hexdigest()
    if not repo:
        item["revision"] = item["sha256"]
        if ref["id"] != "selection" and item["sha256"] != previous["sha256"]:
            item["updated"] = headers.get("Last-Modified")
    return item


def pulls():
    url = "https://api.github.com/repos/EduuardoPerez/agent-skills/pulls?state=open&per_page=100"
    return [
        row["number"] for row in json.loads(fetch(url)[0]) if type(row["number"]) is int
    ]


def check(path, signature, now, force=False):
    if not claim(path, signature, now, force):
        return None
    with storage.database(path) as db:
        previous = storage.get(db, "updates", {}).get("observed", {})
    refs = sources()
    observed = {}
    failed = []
    with ThreadPoolExecutor(max_workers=7) as pool:
        jobs = {}
        for name, ref in refs.items():
            baseline = {
                k: ref[k]
                for k in ("revision", "updated", "sha256", "license", "checked")
            }
            observed[name] = previous.get(name, baseline)
            jobs[name] = pool.submit(poll, ref, observed[name])
        for name, job in jobs.items():
            try:
                observed[name] = job.result() | {"checked": now}
            except REMOTE_ERRORS:
                failed.append(name)
    changed = {
        name: item
        for name, item in observed.items()
        if any(item[k] != refs[name][k] for k in ("sha256", "license"))
    }
    open_prs = []
    if changed:
        try:
            open_prs = pulls()
        except REMOTE_ERRORS:
            failed.append("open_prs")
            open_prs = None
    with storage.database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        decisions = storage.get(db, "decisions", {})
        pending = {
            k: v | {"command": f"codex-model-advisor review {k} {v['sha256']} OUTCOME"}
            for k, v in changed.items()
            if decisions.get(k) != [v["sha256"], v["license"]]
        }
        report = {
            "checked": now,
            "failed": failed,
            "observed": observed,
            "pending": pending,
            "outcomes": list(OUTCOMES),
            "open_prs": open_prs,
        }
        for key, item in observed.items():
            if previous.get(key, {}).get("revision") != item["revision"]:
                storage.log(db, now, "reference", {key: item})
        storage.put(db, "updates", report)
        if signature:
            storage.put(db, "catalog", signature)
        storage.put(db, "lease", 0)
        return report


def decide(path, source, sha, outcome, now):
    with storage.database(path) as db:
        db.execute("BEGIN IMMEDIATE")
        report = storage.get(db, "updates", {})
        item = report.get("pending", {}).get(source)
        if not item or item["sha256"] != sha or outcome not in OUTCOMES:
            raise ValueError("No matching pending revision")
        decisions = storage.get(db, "decisions", {})
        decisions[source] = [sha, item["license"]]
        storage.log(
            db, now, "review", {"source": source, "sha256": sha, "outcome": outcome}
        )
        del report["pending"][source]
        storage.put(db, "decisions", decisions)
        storage.put(db, "updates", report)
