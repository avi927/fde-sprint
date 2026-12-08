"""Bug-fix jobs (Postgres): the webhook queues a bug, the worker claims it and records the outcome."""

from dataclasses import dataclass

import psycopg
from psycopg.rows import class_row

# ON CONFLICT: one job per bug, so Azure DevOps retries and repeated updates are ignored.
ENQUEUE_SQL = """
INSERT INTO bugfix_jobs (bug_id, source) VALUES (%s, %s)
ON CONFLICT (bug_id) DO NOTHING
RETURNING id
"""

# SKIP LOCKED: two workers never claim the same job.
CLAIM_SQL = """
UPDATE bugfix_jobs SET status = 'running', started_at = now(), attempts = attempts + 1
WHERE id = (
    SELECT id FROM bugfix_jobs WHERE status = 'queued'
    ORDER BY created_at, id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, bug_id, attempts
"""

# Only a running job can finish, and only once.
FINISH_SQL = """
UPDATE bugfix_jobs SET status = %s, plan_id = %s, last_error = %s, finished_at = now()
WHERE id = %s AND status = 'running'
RETURNING id
"""

REQUEUE_SQL = """
UPDATE bugfix_jobs SET status = 'queued', last_error = %s, started_at = NULL
WHERE id = %s AND status = 'running'
RETURNING id
"""

FINAL_STATUSES = ("planned", "skipped", "failed")


@dataclass(frozen=True)
class Job:
    id: int
    bug_id: int
    attempts: int


def enqueue_job(conn: psycopg.Connection, bug_id: int, source: str = "webhook") -> int | None:
    """Queue a bug. Returns the new job id, or None if this bug already has a job."""
    if isinstance(bug_id, bool) or not isinstance(bug_id, int) or bug_id <= 0:
        raise ValueError(f"Bad bug id: {bug_id!r}")
    row = conn.execute(ENQUEUE_SQL, (bug_id, source)).fetchone()
    return row[0] if row else None


def claim_next_job(conn: psycopg.Connection) -> Job | None:
    """Take the oldest queued job and mark it running. None if the queue is empty."""
    with conn.cursor(row_factory=class_row(Job)) as cursor:
        return cursor.execute(CLAIM_SQL).fetchone()


def finish_job(conn: psycopg.Connection, job_id: int, status: str,
               plan_id: int | None = None, error: str | None = None) -> bool:
    """Record the outcome of a running job. False if it wasn't running."""
    if status not in FINAL_STATUSES:
        raise ValueError(f"Unknown final status: {status}")
    error = error[:500] if error else None
    return conn.execute(FINISH_SQL, (status, plan_id, error, job_id)).fetchone() is not None


def requeue_job(conn: psycopg.Connection, job_id: int, error: str) -> bool:
    """Put a running job back in the queue (e.g. rate limit). False if it wasn't running."""
    return conn.execute(REQUEUE_SQL, (error[:500], job_id)).fetchone() is not None