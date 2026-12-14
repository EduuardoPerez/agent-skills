"""Short local transactions. Never hold a write lock while doing I/O with Codex."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

DAY = 86400


@contextmanager
def database(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=1.5)) as db, db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS turns (
                id TEXT PRIMARY KEY, started INTEGER, state TEXT, allowed TEXT,
                model TEXT, effort TEXT, decided INTEGER, ended INTEGER);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS events (
                at INTEGER, kind TEXT, detail TEXT);
        """)
        yield db


def get(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))


def log(db, now, kind, detail):
    db.execute("INSERT INTO events VALUES (?,?,?)", (now, kind, json.dumps(detail)))


def stats(db, now):
    return dict(
        db.execute(
            "SELECT state,count(*) FROM turns WHERE started>=? GROUP BY state",
            (now - 7 * DAY,),
        )
    )


def history(db):
    return {
        "turns": [
            dict(r)
            for r in db.execute(
                "SELECT started,state,model,effort,decided,ended FROM turns ORDER BY started DESC LIMIT 30"
            )
        ],
        "events": [
            {"at": at, "kind": kind, "detail": json.loads(detail)}
            for at, kind, detail in db.execute(
                "SELECT * FROM events ORDER BY rowid DESC LIMIT 30"
            )
        ],
        "updates": get(db, "updates", {}),
    }
