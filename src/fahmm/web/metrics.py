"""Aggregate counters only; no session IDs, IPs or meeting content."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

EVENTS = frozenset(
    {"visits", "transcribe", "minutes", "report", "completed", "failed", "cancelled"}
)


class Metrics:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS daily (day TEXT NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(day,event))"
            )
        self.prune()

    def connect(self):
        return sqlite3.connect(str(self.path), timeout=5)

    def prune(self) -> None:
        cutoff = datetime.now(UTC).date() - timedelta(days=89)
        try:
            with self.connect() as db:
                db.execute("DELETE FROM daily WHERE day < ?", (cutoff.isoformat(),))
        except sqlite3.Error:
            pass

    def increment(self, event: str) -> None:
        if event not in EVENTS:
            raise ValueError("Unknown metric")
        day = datetime.now(UTC).date()
        try:
            with self.connect() as db:
                db.execute(
                    "INSERT INTO daily VALUES (?, ?, 1) ON CONFLICT(day,event) DO UPDATE SET count=count+1",
                    (day.isoformat(), event),
                )
        except sqlite3.Error:
            # Metrics must never interrupt a meeting or expose its contents.
            pass

    def snapshot(self, queue) -> dict:
        today = datetime.now(UTC).date()
        with self.connect() as db:
            rows = db.execute(
                "SELECT day,event,count FROM daily WHERE day >= ? ORDER BY day DESC",
                ((today - timedelta(days=29)).isoformat(),),
            ).fetchall()
        days: dict[str, dict] = {}
        for day, event, count in rows:
            days.setdefault(day, {"day": day})[event] = count
        with queue._connection() as db:
            active = db.execute(
                "SELECT count(*) FROM sessions WHERE expires_at > ?", (time.time(),)
            ).fetchone()[0]
            states = dict(
                db.execute(
                    "SELECT state,count(*) FROM jobs WHERE state IN ('queued','running') GROUP BY state"
                ).fetchall()
            )
        return {
            "timezone": "UTC",
            "retentionDays": 90,
            "daily": list(days.values()),
            "activeSessions": active,
            "queued": states.get("queued", 0),
            "running": states.get("running", 0),
        }
