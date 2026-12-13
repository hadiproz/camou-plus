"""Durable, priority-ordered crawl work with explicit delivery states."""

import sqlite3
import time
from pathlib import Path
from typing import Self, TypedDict

_WEEK = 7 * 86400
_STATES = ("pending", "leased", "committed", "acknowledged", "failed")


class Lease(TypedDict):
    url: str
    depth: int
    priority: float


class SqliteFrontier:
    def __init__(self, path: str | Path = ":memory:", ttl_seconds: float | None = _WEEK):
        self._db = sqlite3.connect(path, timeout=15, isolation_level="IMMEDIATE")
        self._db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS frontier (
                id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, canonical TEXT UNIQUE NOT NULL,
                depth INTEGER NOT NULL, priority REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                updated_at REAL NOT NULL, error TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS frontier_queue ON frontier(state, priority DESC, depth, id);
            CREATE INDEX IF NOT EXISTS frontier_age ON frontier(updated_at);
        """)
        if ttl_seconds is not None:
            self.prune_expired(ttl_seconds)

    def enqueue(self, url: str, depth: int = 0, priority: float = 0.0, *, key: str | None = None) -> bool:
        with self._db:
            result = self._db.execute(
                "INSERT INTO frontier(url,canonical,depth,priority,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT DO NOTHING", (url, key or url, depth, priority, time.time()))
            return result.rowcount == 1

    def lease_next(self) -> Lease | None:
        with self._db:
            row = self._db.execute("""
                UPDATE frontier SET state='leased', updated_at=? WHERE id=(
                    SELECT id FROM frontier WHERE state='pending'
                    ORDER BY priority DESC, depth, id LIMIT 1
                ) RETURNING url, depth, priority
            """, (time.time(),)).fetchone()
        return Lease(url=row[0], depth=row[1], priority=row[2]) if row else None

    def _transition(self, url: str, previous: str, state: str, error: str = "") -> None:
        with self._db:
            result = self._db.execute(
                "UPDATE frontier SET state=?, error=?, updated_at=? WHERE url=? AND state=?",
                (state, error, time.time(), url, previous))
            if not result.rowcount:
                raise ValueError(f"Expected {previous} URL for transition to {state}: {url}")

    def commit(self, url: str) -> None:
        self._transition(url, "leased", "committed")

    def ack(self, url: str) -> None:
        self._transition(url, "committed", "acknowledged")

    def fail(self, url: str, error: str = "") -> None:
        self._transition(url, "leased", "failed", error)

    def restart(self, *, resume: bool) -> None:
        """Start a single-owner crawl. Undelivered work can be leased again on resume."""
        with self._db:
            if resume:
                self._db.execute("UPDATE frontier SET state='pending' WHERE state IN ('leased','committed')")
            else:
                self._db.execute("DELETE FROM frontier")

    def stats(self) -> dict[str, int]:
        counts = dict.fromkeys(_STATES, 0)
        counts.update(self._db.execute("SELECT state, count(*) FROM frontier GROUP BY state"))
        return counts

    def prune_expired(self, ttl_seconds: float = _WEEK) -> int:
        with self._db:
            count = self._db.execute("DELETE FROM frontier WHERE updated_at <= ?",
                                     (time.time() - ttl_seconds,)).rowcount
        if count:
            self._db.execute("VACUUM")
        return count

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
