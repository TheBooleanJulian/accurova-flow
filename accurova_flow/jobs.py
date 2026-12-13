"""Durable job queue in SQLite.

Ported from accurova-pixelrelay (pixelrelay/jobs.py) and extended with
priority, progress, pause/resume and cancellation.

Jobs are rows. A worker claims one atomically (UPDATE ... RETURNING) and holds
a lease. If the app is closed or crashes mid-job, the lease expires and the
job is claimed again on the next start, so interrupted work resumes by itself.
Failures retry with exponential backoff up to max_attempts. PermanentError
fails a job at once (for example an unreadable file).

Handlers must be idempotent: a job can run twice if the app dies after the
work was done but before the job was marked succeeded.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from . import db
from .config import Settings

log = logging.getLogger("flow.jobs")

LEASE_SECONDS = 300
HANDLERS: dict[str, Callable[..., dict | None]] = {}
_wake = threading.Event()


class PermanentError(Exception):
    """Do not retry. The message is shown to the user."""


class Cancelled(Exception):
    """Raised inside a handler when its job was cancelled while running."""


@dataclass
class Context:
    settings: Settings
    _local: threading.local = field(default_factory=threading.local)

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.settings.db_path)


@dataclass
class Running:
    """Passed to handlers so they can report progress and notice cancellation."""

    conn: sqlite3.Connection
    job_id: str
    _last: float = 0.0

    def progress(self, fraction: float) -> None:
        now = time.monotonic()
        if now - self._last < 0.5 and fraction < 1:
            return
        self._last = now
        row = self.conn.execute(
            "UPDATE jobs SET progress = ?, lease_until = ?, updated_at = ? WHERE id = ? RETURNING status",
            (max(0.0, min(1.0, fraction)), time.time() + LEASE_SECONDS, db.now_iso(), self.job_id),
        ).fetchone()
        if row is not None and row["status"] == "cancelled":
            raise Cancelled()


@contextmanager
def heartbeat(ctx: Context, job_id: str, on_cancel: Callable[[], None] | None = None,
              interval: float = 5.0) -> Iterator[None]:
    """Keep a long job's lease alive from a side thread, for handlers that can go minutes
    between progress reports (hashing a 4 GB clip on a slow card). Without it the lease
    could expire and a second worker would start the same job. Calls `on_cancel` once
    when the job is cancelled, so the handler can stop mid-file."""
    stop = threading.Event()

    def beat() -> None:
        conn = ctx.connect()
        cancelled = False
        try:
            while not stop.wait(interval):
                row = conn.execute(
                    "UPDATE jobs SET lease_until = ? WHERE id = ? RETURNING status",
                    (time.time() + LEASE_SECONDS, job_id),
                ).fetchone()
                if row is not None and row["status"] == "cancelled" and not cancelled:
                    cancelled = True
                    if on_cancel:
                        on_cancel()
        except Exception:  # noqa: BLE001 - a heartbeat problem must not kill the job
            log.exception("heartbeat for job %s stopped", job_id)
        finally:
            conn.close()

    thread = threading.Thread(target=beat, name=f"heartbeat-{job_id[:8]}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=interval + 5)


def handler(kind: str):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn

    return deco


def enqueue(
    conn: sqlite3.Connection,
    kind: str,
    payload: dict[str, Any],
    project_id: str | None = None,
    priority: int = 100,
    max_attempts: int = 3,
) -> str:
    job_id = db.new_id()
    now = db.now_iso()
    db.insert(
        conn,
        "jobs",
        {
            "id": job_id,
            "project_id": project_id,
            "kind": kind,
            "payload_json": db.dumps(payload),
            "status": "queued",
            "priority": priority,
            "attempts": 0,
            "max_attempts": max_attempts,
            "run_after": time.time(),
            "lease_until": None,
            "progress": None,
            "error": None,
            "result_json": None,
            "created_at": now,
            "updated_at": now,
        },
    )
    _wake.set()
    return job_id


def is_paused(conn: sqlite3.Connection) -> bool:
    return db.get_state(conn, "queue_paused", "0") == "1"


def set_paused(conn: sqlite3.Connection, paused: bool) -> None:
    db.set_state(conn, "queue_paused", "1" if paused else "0")
    if not paused:
        _wake.set()


def cancel(conn: sqlite3.Connection, job_id: str) -> bool:
    """Cancel a queued or running job. A running job stops at its next progress report."""
    cur = conn.execute(
        "UPDATE jobs SET status = 'cancelled', updated_at = ? WHERE id = ? AND status IN ('queued','running')",
        (db.now_iso(), job_id),
    )
    return cur.rowcount > 0


def retry(conn: sqlite3.Connection, job_id: str) -> bool:
    """Requeue a failed or cancelled job with a fresh set of attempts."""
    cur = conn.execute(
        "UPDATE jobs SET status = 'queued', attempts = 0, run_after = ?, error = NULL, progress = NULL,"
        " lease_until = NULL, updated_at = ? WHERE id = ? AND status IN ('failed','cancelled')",
        (time.time(), db.now_iso(), job_id),
    )
    _wake.set()
    return cur.rowcount > 0


def claim(conn: sqlite3.Connection) -> sqlite3.Row | None:
    if is_paused(conn):
        return None
    now = time.time()
    return conn.execute(
        "UPDATE jobs SET status = 'running', attempts = attempts + 1, lease_until = ?, updated_at = ?"
        " WHERE id = (SELECT id FROM jobs WHERE (status = 'queued' AND run_after <= ?)"
        "             OR (status = 'running' AND lease_until < ?) ORDER BY priority, run_after LIMIT 1)"
        " RETURNING *",
        (now + LEASE_SECONDS, db.now_iso(), now, now),
    ).fetchone()


def run_one(ctx: Context) -> bool:
    """Claim and run one job. Returns False when nothing was ready."""
    conn = ctx.connect()
    try:
        job = claim(conn)
        if job is None:
            return False
        payload = db.loads(job["payload_json"], {})
        fn = HANDLERS.get(job["kind"])
        running = Running(conn, job["id"])
        try:
            if fn is None:
                raise PermanentError(f"Unknown job kind {job['kind']}.")
            result = fn(ctx, conn, payload, running) or {}
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', progress = 1, result_json = ?, lease_until = NULL,"
                " updated_at = ? WHERE id = ? AND status = 'running'",
                (db.dumps(result), db.now_iso(), job["id"]),
            )
        except Cancelled:
            log.info("job %s (%s) cancelled", job["id"], job["kind"])
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded
            permanent = isinstance(exc, PermanentError)
            message = str(exc) if permanent else f"{type(exc).__name__}: {exc}"
            log.warning("job %s (%s) failed: %s", job["id"], job["kind"], message)
            if not permanent and job["attempts"] < job["max_attempts"]:
                conn.execute(
                    "UPDATE jobs SET status = 'queued', run_after = ?, error = ?, lease_until = NULL,"
                    " updated_at = ? WHERE id = ? AND status = 'running'",
                    (time.time() + 2 * 2 ** job["attempts"], message, db.now_iso(), job["id"]),
                )
            else:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', error = ?, lease_until = NULL, updated_at = ?"
                    " WHERE id = ? AND status = 'running'",
                    (message, db.now_iso(), job["id"]),
                )
        return True
    finally:
        conn.close()


def run_pending(ctx: Context, limit: int = 10_000) -> int:
    """Run ready jobs synchronously (tests and scripts)."""
    n = 0
    while n < limit and run_one(ctx):
        n += 1
    return n


class Worker(threading.Thread):
    def __init__(self, ctx: Context, index: int = 0):
        super().__init__(name=f"flow-worker-{index}", daemon=True)
        self.ctx = ctx
        self.stopping = threading.Event()

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                worked = run_one(self.ctx)
            except Exception:  # noqa: BLE001
                log.exception("worker loop error")
                worked = False
            if not worked:
                _wake.wait(1.0)
                _wake.clear()

    def stop(self) -> None:
        self.stopping.set()
        _wake.set()


def summary(conn: sqlite3.Connection, project_id: str | None = None) -> dict[str, Any]:
    where, args = ("WHERE project_id = ?", (project_id,)) if project_id else ("", ())
    counts = {r["status"]: r["n"] for r in conn.execute(
        f"SELECT status, COUNT(*) AS n FROM jobs {where} GROUP BY status", args)}
    return {"paused": is_paused(conn), "counts": counts}
