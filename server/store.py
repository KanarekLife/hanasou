"""Per-user saved state (lesson progress, settings): a small key -> string map per user in SQLite."""

import json
import os
import sqlite3
import threading
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).parent / ".data"))
# Only these client keys are stored (so the table can't be used as arbitrary storage).
KEYS = {
    "progress", "g-steps", "g-results", "g-avail", "track",
    "name", "country", "furigana", "translation", "voice", "model",
}
MAX_VALUE = 256 * 1024

_lock = threading.Lock()
_db: sqlite3.Connection | None = None


def _conn() -> sqlite3.Connection:
    global _db
    if _db is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(DATA_DIR / "state.db", check_same_thread=False)
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute(
            "CREATE TABLE IF NOT EXISTS state (user TEXT, key TEXT, value TEXT, "
            "updated REAL DEFAULT (unixepoch('subsec')), PRIMARY KEY (user, key))"
        )
    return _db


def load(user: str) -> dict[str, str]:
    with _lock:
        rows = _conn().execute("SELECT key, value FROM state WHERE user = ?", (user,)).fetchall()
    return dict(rows)


def save(user: str, values: dict) -> dict[str, str]:
    """Upsert the given keys; returns what was stored. Raises ValueError on bad input."""
    clean = {}
    for k, v in values.items():
        if k not in KEYS:
            raise ValueError(f"unknown key {k!r}")
        if not isinstance(v, str):
            v = json.dumps(v)
        if len(v) > MAX_VALUE:
            raise ValueError(f"{k} too large")
        clean[k] = v
    with _lock, _conn() as db:
        db.executemany(
            "INSERT INTO state (user, key, value) VALUES (?, ?, ?) ON CONFLICT (user, key) "
            "DO UPDATE SET value = excluded.value, updated = unixepoch('subsec')",
            [(user, k, v) for k, v in clean.items()],
        )
    return clean
