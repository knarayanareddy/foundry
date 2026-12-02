"""Persistence layer — the ONLY module allowed to touch SQLite (AGENTS.md rule 2).

Schema is versioned; every write goes through this module so migrations and
guards (review path `pulse/store.py`) have a single point of change.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    author     TEXT NOT NULL,
    did        TEXT NOT NULL DEFAULT '',
    will       TEXT NOT NULL DEFAULT '',
    blockers   TEXT NOT NULL DEFAULT '',
    entry_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS digests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    digest_date TEXT NOT NULL UNIQUE,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_date ON entries(entry_date);
"""


def _utcnow() -> str:
    # Microsecond precision: the digest-idempotency spec's red tests write an
    # entry and its digest within the same wall-clock second, and second
    # truncation made "entry newer than digest" undetectable (watermark ==
    # digest stamp -> the documented tie rule fired on every late entry).
    # Mixed precision still sorts lexicographically == chronologically:
    # "+00:00" (0x2B) < "." (0x2E), so a second-precision stamp ordering before
    # any microsecond stamp of the same second is exactly right.
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class Entry:
    id: int
    author: str
    did: str
    will: str
    blockers: str
    entry_date: str
    created_at: str


@dataclass(frozen=True)
class Digest:
    id: int
    digest_date: str
    body: str
    created_at: str


class Store:
    """Thread-safe SQLite wrapper. `path=":memory:"` for tests."""

    def __init__(self, path: str = "pulse.db") -> None:
        self._path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        current = int(row["value"]) if row else 0
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema version {current} is newer than this build ({SCHEMA_VERSION})"
            )
        if current != SCHEMA_VERSION:
            # v0: single-step creation. Future versions: explicit numbered steps here.
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(SCHEMA_VERSION),),
            )

    # ---- entries ---------------------------------------------------------
    def add_entry(
        self,
        author: str,
        did: str = "",
        will: str = "",
        blockers: str = "",
        entry_date: str | None = None,
    ) -> Entry:
        if not author or not author.strip():
            raise ValueError("author is required")
        day = entry_date or date.today().isoformat()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO entries(author, did, will, blockers, entry_date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (author.strip(), did, will, blockers, day, _utcnow()),
            )
            self._conn.commit()
            return self.get_entry(int(cur.lastrowid))  # type: ignore[return-value]

    def get_entry(self, entry_id: int) -> Entry | None:
        row = self._conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        return self._row_to_entry(row) if row else None

    def list_entries(self, entry_date: str | None = None) -> list[Entry]:
        if entry_date:
            rows = self._conn.execute(
                "SELECT * FROM entries WHERE entry_date=? ORDER BY id", (entry_date,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM entries ORDER BY id").fetchall()
        return [self._row_to_entry(r) for r in rows]  # type: ignore[misc]

    def max_entry_created_at(self, entry_date: str) -> str | None:
        """Read-only watermark helper for the digest idempotency spec (T1).

        Returns the newest `entries.created_at` for one day, or None when the
        day has no entries. `created_at` is UTC ISO-8601 at second precision,
        so lexicographic comparison is chronological (pinned by test).
        """
        row = self._conn.execute(
            "SELECT MAX(created_at) FROM entries WHERE entry_date=?", (entry_date,)
        ).fetchone()
        return row[0] if row and row[0] else None

    # ---- digests ---------------------------------------------------------
    def save_digest(self, digest_date: str, body: str) -> Digest:
        with self._lock:
            self._conn.execute(
                "INSERT INTO digests(digest_date, body, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(digest_date) DO UPDATE SET body=excluded.body, created_at=excluded.created_at",
                (digest_date, body, _utcnow()),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM digests WHERE digest_date=?", (digest_date,)
            ).fetchone()
            return self._row_to_digest(row)  # type: ignore[return-value]

    def latest_digest(self) -> Digest | None:
        row = self._conn.execute(
            "SELECT * FROM digests ORDER BY digest_date DESC, id DESC LIMIT 1"
        ).fetchone()
        return self._row_to_digest(row) if row else None

    def digest_for(self, digest_date: str) -> Digest | None:
        row = self._conn.execute(
            "SELECT * FROM digests WHERE digest_date=?", (digest_date,)
        ).fetchone()
        return self._row_to_digest(row) if row else None

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> Entry:
        return Entry(
            id=row["id"],
            author=row["author"],
            did=row["did"],
            will=row["will"],
            blockers=row["blockers"],
            entry_date=row["entry_date"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_digest(row: sqlite3.Row) -> Digest:
        return Digest(
            id=row["id"],
            digest_date=row["digest_date"],
            body=row["body"],
            created_at=row["created_at"],
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()
