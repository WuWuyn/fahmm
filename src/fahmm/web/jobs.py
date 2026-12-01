"""Durable, owner-scoped admission for long-running web inference jobs.

This is a storage primitive, not an authentication or worker implementation.
The caller must supply an authenticated owner identifier. SQLite serializes
claims across processes on one host; it is not a distributed queue.
"""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

_ID = re.compile(r"^[0-9a-f]{32}$")
_KINDS = frozenset({"transcribe", "minutes", "report"})
_TERMINAL = frozenset({"completed", "failed", "interrupted", "cancelled"})


@dataclass(frozen=True)
class Job:
    id: str
    owner_id: str
    kind: str
    resource_id: str
    state: str
    created_at: float
    updated_at: float
    cancel_requested: bool
    lease_token: str | None


def _id(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def _job(row: sqlite3.Row | None) -> Job | None:
    if row is None:
        return None
    return Job(**{**dict(row), "cancel_requested": bool(row["cancel_requested"])})


class JobQueue:
    """Persist jobs and limit active claims across processes sharing one DB."""

    def __init__(self, path: Path, max_running: int = 1):
        if type(max_running) is not int or max_running < 1:
            raise ValueError("max_running must be a positive integer")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_running = max_running
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS queue_config (id INTEGER PRIMARY KEY, max_running INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO queue_config VALUES (1, ?)", (max_running,))
            configured = db.execute("SELECT max_running FROM queue_config WHERE id=1").fetchone()[0]
            if configured != max_running:
                db.rollback()
                raise ValueError("All processes must use the same concurrency limit")
            db.execute(
                """CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    lease_token TEXT
                )"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS jobs_state_order ON jobs(state, created_at, id)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner_id, id)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS sessions (owner_id TEXT PRIMARY KEY, expires_at REAL NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS upload_reservations (resource_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, bytes INTEGER NOT NULL)"
            )
            db.commit()

    def create_session(self, owner_id: str, expires_at: float) -> None:
        with self._connection() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?)", (_id(owner_id), expires_at))

    def touch_session(self, owner_id: str, now: float, expires_at: float) -> bool:
        with self._connection() as db:
            result = db.execute(
                "UPDATE sessions SET expires_at=? WHERE owner_id=? AND expires_at>?",
                (expires_at, _id(owner_id), now),
            )
            return result.rowcount == 1

    def expired_sessions(self, now: float) -> list[str]:
        with self._connection() as db:
            rows = db.execute(
                """SELECT s.owner_id FROM sessions s WHERE s.expires_at<=?
                   AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.owner_id=s.owner_id
                                   AND j.state IN ('queued','running'))""",
                (now,),
            ).fetchall()
            return [row[0] for row in rows]

    def session_is_expired_and_idle(self, owner_id: str, now: float) -> bool:
        with self._connection() as db:
            row = db.execute(
                """SELECT 1 FROM sessions s WHERE s.owner_id=? AND s.expires_at<=?
                   AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.owner_id=s.owner_id
                                   AND j.state IN ('queued','running'))""",
                (_id(owner_id), now),
            ).fetchone()
            return row is not None

    def session_is_idle(self, owner_id: str) -> bool:
        with self._connection() as db:
            row = db.execute(
                """SELECT 1 FROM sessions s WHERE s.owner_id=?
                   AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.owner_id=s.owner_id
                                   AND j.state IN ('queued','running'))""",
                (_id(owner_id),),
            ).fetchone()
            return row is not None

    def forget_idle_session(self, owner_id: str) -> bool:
        """Forget a session after its files have been explicitly removed."""
        owner_id = _id(owner_id)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                eligible = db.execute(
                    """SELECT 1 FROM sessions s WHERE s.owner_id=?
                       AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.owner_id=s.owner_id
                                       AND j.state IN ('queued','running'))""",
                    (owner_id,),
                ).fetchone()
                if not eligible:
                    db.commit()
                    return False
                db.execute("DELETE FROM jobs WHERE owner_id=?", (owner_id,))
                db.execute("DELETE FROM upload_reservations WHERE owner_id=?", (owner_id,))
                db.execute("DELETE FROM sessions WHERE owner_id=?", (owner_id,))
                db.commit()
                return True
            except BaseException:
                db.rollback()
                raise

    def forget_expired_session(self, owner_id: str, now: float) -> bool:
        """Forget an expired idle session after its files have been removed."""
        owner_id = _id(owner_id)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                eligible = db.execute(
                    """SELECT 1 FROM sessions s WHERE s.owner_id=? AND s.expires_at<=?
                       AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.owner_id=s.owner_id
                                       AND j.state IN ('queued','running'))""",
                    (owner_id, now),
                ).fetchone()
                if not eligible:
                    db.commit()
                    return False
                db.execute("DELETE FROM jobs WHERE owner_id=?", (owner_id,))
                db.execute("DELETE FROM upload_reservations WHERE owner_id=?", (owner_id,))
                db.execute("DELETE FROM sessions WHERE owner_id=?", (owner_id,))
                db.commit()
                return True
            except BaseException:
                db.rollback()
                raise

    def reserve_upload(
        self, owner_id: str, resource_id: str, size: int, *, per_session: int, total: int
    ) -> bool:
        """Reserve capacity before parsing request bodies, across sessions."""
        owner_id, resource_id = _id(owner_id), _id(resource_id)
        if any(type(value) is not int or value <= 0 for value in (size, per_session, total)):
            raise ValueError("Invalid upload reservation")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                own = db.execute(
                    "SELECT COALESCE(SUM(bytes),0) FROM upload_reservations WHERE owner_id=?",
                    (owner_id,),
                ).fetchone()[0]
                used = db.execute(
                    "SELECT COALESCE(SUM(bytes),0) FROM upload_reservations"
                ).fetchone()[0]
                if own + size > per_session or used + size > total:
                    db.commit()
                    return False
                db.execute(
                    "INSERT INTO upload_reservations VALUES (?, ?, ?)",
                    (resource_id, owner_id, size),
                )
                db.commit()
                return True
            except BaseException:
                db.rollback()
                raise

    def release_upload(self, owner_id: str, resource_id: str) -> None:
        with self._connection() as db:
            db.execute(
                "DELETE FROM upload_reservations WHERE owner_id=? AND resource_id=?",
                (_id(owner_id), _id(resource_id)),
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def enqueue(self, owner_id: str, kind: str, resource_id: str) -> Job:
        owner_id, resource_id = _id(owner_id), _id(resource_id)
        if kind not in _KINDS:
            raise ValueError("Unsupported job kind")
        identifier, now = uuid.uuid4().hex, time.time()
        with self._connection() as db:
            db.execute(
                "INSERT INTO jobs VALUES (?, ?, ?, ?, 'queued', ?, ?, 0, NULL)",
                (identifier, owner_id, kind, resource_id, now, now),
            )
            return _job(db.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone())

    def enqueue_bounded(
        self, owner_id: str, kind: str, resource_id: str, *, max_queued: int = 20
    ) -> Job:
        """Admit at most one live job per session and a bounded shared queue."""
        owner_id, resource_id = _id(owner_id), _id(resource_id)
        if kind not in _KINDS or type(max_queued) is not int or max_queued < 1:
            raise ValueError("Invalid queue request")
        identifier, now = uuid.uuid4().hex, time.time()
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                existing = db.execute(
                    "SELECT count(*) FROM jobs WHERE owner_id=? AND state IN ('queued','running')",
                    (owner_id,),
                ).fetchone()[0]
                pending = db.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0]
                history = db.execute(
                    "SELECT count(*) FROM jobs WHERE owner_id=?", (owner_id,)
                ).fetchone()[0]
                if existing or pending >= max_queued or history >= 20:
                    raise ValueError("Queue is busy")
                db.execute(
                    "INSERT INTO jobs VALUES (?, ?, ?, ?, 'queued', ?, ?, 0, NULL)",
                    (identifier, owner_id, kind, resource_id, now, now),
                )
                job = _job(db.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone())
                db.commit()
                return job
            except BaseException:
                db.rollback()
                raise

    def get(self, owner_id: str, job_id: str) -> Job | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE owner_id=? AND id=?", (_id(owner_id), _id(job_id))
            ).fetchone()
            job = _job(row)
            # Worker lease tokens must never leave through an owner-facing read.
            return None if job is None else Job(**{**job.__dict__, "lease_token": None})

    def claim(self) -> Job | None:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                active = db.execute("SELECT count(*) FROM jobs WHERE state='running'").fetchone()[0]
                row = (
                    None
                    if active >= self.max_running
                    else db.execute(
                        "SELECT * FROM jobs WHERE state='queued' ORDER BY created_at, id LIMIT 1"
                    ).fetchone()
                )
                if row is None:
                    db.commit()
                    return None
                db.execute(
                    "UPDATE jobs SET state='running', lease_token=?, updated_at=? WHERE id=?",
                    (uuid.uuid4().hex, time.time(), row["id"]),
                )
                result = _job(db.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())
                db.commit()
                return result
            except BaseException:
                db.rollback()
                raise

    def request_cancel(self, owner_id: str, job_id: str) -> bool:
        owner_id, job_id = _id(owner_id), _id(job_id)
        with self._connection() as db:
            result = db.execute(
                """UPDATE jobs SET cancel_requested=1,
                   state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
                   updated_at=? WHERE owner_id=? AND id=? AND state IN ('queued', 'running')""",
                (time.time(), owner_id, job_id),
            )
            return result.rowcount == 1

    def cancellation_requested(self, job_id: str, lease_token: str) -> bool | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT cancel_requested FROM jobs WHERE id=? AND lease_token=? AND state='running'",
                (_id(job_id), _id(lease_token)),
            ).fetchone()
            return None if row is None else bool(row[0])

    def finish(self, job_id: str, lease_token: str, state: str) -> bool:
        if state not in _TERMINAL:
            raise ValueError("Invalid final state")
        with self._connection() as db:
            result = db.execute(
                """UPDATE jobs SET state=CASE WHEN cancel_requested=1 AND ?='completed'
                   THEN 'cancelled' ELSE ? END, updated_at=?, lease_token=NULL
                   WHERE id=? AND lease_token=? AND state='running'""",
                (state, state, time.time(), _id(job_id), _id(lease_token)),
            )
            return result.rowcount == 1

    def interrupt_running_after_workers_stopped(self) -> int:
        """Recover only after an operator has ensured all old workers stopped.

        Never call on a live pool: a worker may still hold CPU, GPU or files.
        Interrupted work is not automatically retried or treated as successful.
        """
        with self._connection() as db:
            result = db.execute(
                "UPDATE jobs SET state='interrupted', lease_token=NULL, updated_at=? "
                "WHERE state='running'",
                (time.time(),),
            )
            return result.rowcount

    def publish_live_transcript(self, owner_id: str, resource_id: str) -> None:
        """Register a processed stream for the normal minutes/report/export flow."""
        owner_id, resource_id = _id(owner_id), _id(resource_id)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM jobs WHERE id=? AND owner_id=?", (resource_id, owner_id)
            ).fetchone():
                db.commit()
                return
            if (
                db.execute("SELECT COUNT(*) FROM jobs WHERE owner_id=?", (owner_id,)).fetchone()[0]
                >= 20
            ):
                raise ValueError("Session history full")
            now = time.time()
            db.execute(
                "INSERT INTO jobs VALUES (?, ?, 'transcribe', ?, 'completed', ?, ?, 0, NULL)",
                (resource_id, owner_id, resource_id, now, now),
            )
            db.commit()
