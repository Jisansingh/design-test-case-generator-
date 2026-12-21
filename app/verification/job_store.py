"""SQLite-backed store for verification jobs (stdlib sqlite3 only).

One connection is opened per operation with a busy timeout, and writes are
serialized with an in-process lock so a single-worker runner and request
handlers can share the database safely.

Environment (read at store creation / call time by design so tests can set
them without touching secrets):
- ``VERIFICATION_DB_PATH``: database file path. Empty/whitespace values are
  ignored. Relative paths resolve against the current working directory. The
  parent directory is created automatically. Defaults to
  ``WORKSPACE_DIR / "verification_jobs.db"``.
- ``VERIFICATION_STALE_JOB_SECONDS``: on-read stale threshold (default 900).
  Active jobs whose ``updated_at`` is older than this are marked failed.

Database paths are never echoed in error messages.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.config import WORKSPACE_DIR

STAGE_NAMES = (
    "generate",
    "screen",
    "compile",
    "repair",
    "execute",
    "coverage",
    "sanitizers",
    "static",
)
ACTIVE_STATUSES = ("queued", "running")
INTERRUPTED_MESSAGE = "Job interrupted before completion (server restarted)"
STALE_MESSAGE = "Job timed out or was interrupted before completion"
DEFAULT_STALE_JOB_SECONDS = 900
MAX_STAGE_DETAIL_CHARS = 1500

_UUID4_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS verification_jobs (
    id TEXT PRIMARY KEY,
    fixture TEXT NOT NULL,
    function TEXT NOT NULL,
    options TEXT NOT NULL,
    status TEXT NOT NULL,
    current_stage TEXT NOT NULL,
    stages TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error TEXT,
    result TEXT
)
"""

_MUTATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS mutation_jobs (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    fixture TEXT NOT NULL,
    function TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error TEXT,
    result TEXT
)
"""

_FIELD_COLUMNS = {
    "fixture": "fixture",
    "function": "function",
    "options": "options",
    "status": "status",
    "stage": "current_stage",
    "current_stage": "current_stage",
    "stages": "stages",
    "created_at": "created_at",
    "updated_at": "updated_at",
    "started_at": "started_at",
    "completed_at": "completed_at",
    "error": "error",
    "result": "result",
}
_JSON_FIELDS = {"options", "stages", "result"}
_SUMMARY_COLUMNS = (
    "id, fixture, function, options, status, current_stage, "
    "created_at, updated_at, completed_at, result"
)
_ALL_COLUMNS = (
    "id, fixture, function, options, status, current_stage, stages, "
    "created_at, updated_at, started_at, completed_at, error, result"
)


class JobStoreError(RuntimeError):
    """Raised when the job store cannot be opened or queried (path-free message)."""


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def is_valid_job_id(job_id: object) -> bool:
    return isinstance(job_id, str) and _UUID4_PATTERN.fullmatch(job_id) is not None


def _stale_after_seconds() -> float:
    raw = os.getenv("VERIFICATION_STALE_JOB_SECONDS")
    if raw is None or not raw.strip():
        return float(DEFAULT_STALE_JOB_SECONDS)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(DEFAULT_STALE_JOB_SECONDS)


def _age_seconds(timestamp: str) -> float | None:
    if not isinstance(timestamp, str) or not timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - parsed).total_seconds()


def _default_db_path() -> Path:
    override = os.getenv("VERIFICATION_DB_PATH")
    if override and override.strip():
        candidate = Path(override.strip())
    else:
        candidate = Path(WORKSPACE_DIR) / "verification_jobs.db"
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    return candidate.resolve()


def _initial_stages() -> list[dict]:
    return [
        {
            "name": name,
            "status": "pending",
            "started_at": None,
            "finished_at": None,
            "detail": "",
        }
        for name in STAGE_NAMES
    ]


def _row_to_job(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "fixture": row["fixture"],
        "function": row["function"],
        "options": json.loads(row["options"] or "{}"),
        "status": row["status"],
        "stage": row["current_stage"],
        "stages": json.loads(row["stages"] or "[]"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "error": row["error"],
        "result": json.loads(row["result"]) if row["result"] is not None else None,
    }


def _extract_result_summary(raw_result: str | None) -> tuple[str | None, float | None]:
    if not raw_result:
        return None, None
    try:
        parsed = json.loads(raw_result)
    except (TypeError, json.JSONDecodeError):
        return None, None
    if not isinstance(parsed, dict):
        return None, None
    verdict = parsed.get("verdict")
    coverage = parsed.get("coverage")
    line_cov = coverage.get("line_coverage_pct") if isinstance(coverage, dict) else None
    return verdict if isinstance(verdict, str) else None, line_cov


def _row_to_summary(row: sqlite3.Row) -> dict:
    verdict, line_coverage_pct = _extract_result_summary(row["result"])
    return {
        "id": row["id"],
        "fixture": row["fixture"],
        "function": row["function"],
        "options": json.loads(row["options"] or "{}"),
        "status": row["status"],
        "stage": row["current_stage"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
        "verdict": verdict,
        "line_coverage_pct": line_coverage_pct,
    }


class JobStore:
    """SQLite persistence for verification jobs. Safe to instantiate in tests."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            path = _default_db_path()
        else:
            candidate = Path(db_path)
            if not candidate.is_absolute():
                candidate = Path.cwd() / candidate
            path = candidate.resolve()
        self.db_path = path
        self._lock = threading.RLock()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection(write=True) as conn:
                conn.execute(_SCHEMA)
                conn.execute(_MUTATION_SCHEMA)
        except OSError:
            raise JobStoreError("Verification job store is unavailable") from None
        except sqlite3.Error:
            raise JobStoreError("Verification job store is unavailable") from None

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        except sqlite3.Error:
            raise JobStoreError("Verification job store is unavailable") from None
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            if write:
                conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            conn.close()
            raise JobStoreError("Verification job store is unavailable") from None
        try:
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise JobStoreError("Verification job store is unavailable") from None
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _fetch_job(self, job_id: str) -> dict | None:
        if not is_valid_job_id(job_id):
            return None
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT {_ALL_COLUMNS} FROM verification_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _row_to_job(row) if row is not None else None

    def create_job(self, fixture: str, function: str, options: dict | None = None) -> dict:
        options = {
            key: bool((options or {}).get(key, True))
            for key in ("coverage", "sanitizers", "static")
        }
        job_id = str(uuid.uuid4())
        now = _utc_now()
        stages = _initial_stages()
        with self._lock, self._connection(write=True) as conn:
            conn.execute(
                "INSERT INTO verification_jobs "
                "(id, fixture, function, options, status, current_stage, stages, "
                "created_at, updated_at, started_at, completed_at, error, result) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    fixture,
                    function,
                    json.dumps(options),
                    "queued",
                    STAGE_NAMES[0],
                    json.dumps(stages),
                    now,
                    now,
                    None,
                    None,
                    None,
                    None,
                ),
            )
        job = self._fetch_job(job_id)
        assert job is not None
        return job

    def get_job(self, job_id: str) -> dict | None:
        """Return the full job, applying on-read stale recovery for active jobs."""
        job = self._fetch_job(job_id)
        if job is None:
            return None
        if job["status"] in ACTIVE_STATUSES:
            age = _age_seconds(job["updated_at"])
            if age is not None and age > _stale_after_seconds():
                job = self._fail_active_job(job, STALE_MESSAGE)
        return job

    def list_jobs(self, limit: int = 20) -> list[dict]:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 50))
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {_SUMMARY_COLUMNS} FROM verification_jobs "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [_row_to_summary(row) for row in rows]

    def latest_jobs_for_fixture(self, fixture: str) -> dict[str, dict]:
        """Return latest run metadata keyed by function name for one fixture."""
        with self._connection() as conn:
            rows = conn.execute(
                f"SELECT {_SUMMARY_COLUMNS} FROM verification_jobs "
                "WHERE fixture = ? ORDER BY created_at DESC, rowid DESC",
                (fixture,),
            ).fetchall()
        latest: dict[str, dict] = {}
        for row in rows:
            fn_name = row["function"]
            if fn_name in latest:
                continue
            verdict, line_coverage_pct = _extract_result_summary(row["result"])
            latest[fn_name] = {
                "last_run_id": row["id"],
                "last_run_at": row["completed_at"] or row["created_at"],
                "last_run_status": row["status"],
                "verdict": verdict,
                "line_coverage_pct": line_coverage_pct,
            }
        return latest

    def count_active_jobs(self) -> int:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM verification_jobs "
                "WHERE status IN ('queued', 'running')"
            ).fetchone()
        return int(row["count"]) if row is not None else 0

    def update_job(self, job_id: str, **fields) -> dict | None:
        if not is_valid_job_id(job_id):
            return None
        updates: dict[str, object] = {}
        for key, value in fields.items():
            column = _FIELD_COLUMNS.get(key)
            if column is None:
                raise ValueError(f"Unsupported job field: {key}")
            if key in _JSON_FIELDS:
                value = None if value is None else json.dumps(value)
            updates[column] = value
        if not updates:
            return self._fetch_job(job_id)
        updates.setdefault("updated_at", _utc_now())
        assignments = ", ".join(f"{column} = ?" for column in updates)
        values = list(updates.values()) + [job_id]
        with self._lock, self._connection(write=True) as conn:
            cursor = conn.execute(
                f"UPDATE verification_jobs SET {assignments} WHERE id = ?", values
            )
            if cursor.rowcount == 0:
                return None
        return self._fetch_job(job_id)

    def claim_job(self, job_id: str) -> dict | None:
        """Atomically claim a queued job; returns the running job or ``None``."""
        if not is_valid_job_id(job_id):
            return None
        now = _utc_now()
        with self._lock, self._connection(write=True) as conn:
            cursor = conn.execute(
                "UPDATE verification_jobs SET status = 'running', started_at = ?, "
                "updated_at = ? WHERE id = ? AND status = 'queued'",
                (now, now, job_id),
            )
            if cursor.rowcount != 1:
                return None
            row = conn.execute(
                f"SELECT {_ALL_COLUMNS} FROM verification_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        return _row_to_job(row) if row is not None else None

    def start_stage(self, job_id: str, name: str) -> dict | None:
        if name not in STAGE_NAMES:
            raise ValueError(f"Unknown verification stage: {name}")
        if not is_valid_job_id(job_id):
            return None
        now = _utc_now()
        with self._lock, self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT stages FROM verification_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            stages = json.loads(row["stages"] or "[]")
            target = next((stage for stage in stages if stage.get("name") == name), None)
            if target is None:
                stage = {
                    "name": name,
                    "status": "pending",
                    "started_at": None,
                    "finished_at": None,
                    "detail": "",
                }
                stages.append(stage)
                target = stage
            target.update(status="running", started_at=now, finished_at=None, detail="")
            conn.execute(
                "UPDATE verification_jobs SET current_stage = ?, stages = ?, updated_at = ? "
                "WHERE id = ?",
                (name, json.dumps(stages), now, job_id),
            )
        return self._fetch_job(job_id)

    def finish_stage(
        self, job_id: str, name: str, status: str, detail: str = ""
    ) -> dict | None:
        if name not in STAGE_NAMES:
            raise ValueError(f"Unknown verification stage: {name}")
        if not is_valid_job_id(job_id):
            return None
        now = _utc_now()
        detail = str(detail or "")[:MAX_STAGE_DETAIL_CHARS]
        with self._lock, self._connection(write=True) as conn:
            row = conn.execute(
                "SELECT stages FROM verification_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                return None
            stages = json.loads(row["stages"] or "[]")
            target = next((stage for stage in stages if stage.get("name") == name), None)
            if target is None:
                target = {
                    "name": name,
                    "status": status,
                    "started_at": None,
                    "finished_at": now,
                    "detail": detail,
                }
                stages.append(target)
            else:
                target.update(status=status, finished_at=now, detail=detail)
            conn.execute(
                "UPDATE verification_jobs SET stages = ?, updated_at = ? WHERE id = ?",
                (json.dumps(stages), now, job_id),
            )
        return self._fetch_job(job_id)

    def _fail_active_job(self, job: dict, message: str) -> dict:
        """Mark an active job failed (idempotent) and persist its stage state."""
        now = _utc_now()
        stages = [dict(stage) for stage in job.get("stages") or []]
        target = next((stage for stage in stages if stage.get("status") == "running"), None)
        if target is None:
            target = next(
                (
                    stage
                    for stage in stages
                    if stage.get("name") == job.get("stage")
                    and stage.get("status") == "pending"
                ),
                None,
            )
        if target is not None:
            target["status"] = "failed"
            target["finished_at"] = now
            target["detail"] = message
        with self._lock, self._connection(write=True) as conn:
            conn.execute(
                "UPDATE verification_jobs SET status = 'failed', error = ?, stages = ?, "
                "updated_at = ?, completed_at = ? "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (message, json.dumps(stages), now, now, job["id"]),
            )
        refreshed = self._fetch_job(job["id"])
        return refreshed if refreshed is not None else job

    def recover_interrupted_jobs(self) -> int:
        """Mark every queued/running job failed; returns how many were recovered."""
        with self._lock:
            with self._connection() as conn:
                rows = conn.execute(
                    f"SELECT {_ALL_COLUMNS} FROM verification_jobs "
                    "WHERE status IN ('queued', 'running')"
                ).fetchall()
            recovered = 0
            for row in rows:
                self._fail_active_job(_row_to_job(row), INTERRUPTED_MESSAGE)
                recovered += 1
            return recovered

    @staticmethod
    def _row_to_mutation_job(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "fixture": row["fixture"],
            "function": row["function"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "error": row["error"],
            "result": json.loads(row["result"]) if row["result"] is not None else None,
        }

    def create_mutation_job(self, run_id: str, fixture: str, function: str) -> dict:
        mutation_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock, self._connection(write=True) as conn:
            conn.execute(
                "INSERT INTO mutation_jobs "
                "(id, run_id, fixture, function, status, created_at, updated_at, "
                "started_at, completed_at, error, result) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (mutation_id, run_id, fixture, function, "queued", now, now, None, None, None, None),
            )
        job = self.get_mutation_job(mutation_id)
        assert job is not None
        return job

    def get_mutation_job(self, mutation_id: str) -> dict | None:
        if not is_valid_job_id(mutation_id):
            return None
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, run_id, fixture, function, status, created_at, updated_at, "
                "started_at, completed_at, error, result FROM mutation_jobs WHERE id = ?",
                (mutation_id,),
            ).fetchone()
        return self._row_to_mutation_job(row) if row is not None else None

    def list_mutation_jobs_for_run(self, run_id: str) -> list[dict]:
        if not is_valid_job_id(run_id):
            return []
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT id, run_id, fixture, function, status, created_at, updated_at, "
                "started_at, completed_at, error, result FROM mutation_jobs "
                "WHERE run_id = ? ORDER BY created_at DESC, rowid DESC",
                (run_id,),
            ).fetchall()
        return [self._row_to_mutation_job(row) for row in rows]

    def update_mutation_job(self, mutation_id: str, **fields) -> dict | None:
        if not is_valid_job_id(mutation_id):
            return None
        allowed = {"status", "updated_at", "started_at", "completed_at", "error", "result"}
        updates: dict[str, object] = {}
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"Unsupported mutation job field: {key}")
            if key == "result":
                value = None if value is None else json.dumps(value)
            updates[key] = value
        if not updates:
            return self.get_mutation_job(mutation_id)
        updates.setdefault("updated_at", _utc_now())
        assignments = ", ".join(f"{col} = ?" for col in updates)
        values = list(updates.values()) + [mutation_id]
        with self._lock, self._connection(write=True) as conn:
            cursor = conn.execute(
                f"UPDATE mutation_jobs SET {assignments} WHERE id = ?", values
            )
            if cursor.rowcount == 0:
                return None
        return self.get_mutation_job(mutation_id)

    def count_active_mutation_jobs(self) -> int:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM mutation_jobs "
                "WHERE status IN ('queued', 'running')"
            ).fetchone()
        return int(row["count"]) if row is not None else 0


_STORE: JobStore | None = None
_STORE_LOCK = threading.Lock()


def get_store() -> JobStore:
    """Return the process-wide JobStore, creating it (and reading env) on demand."""
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = JobStore()
    return _STORE


def reset_store() -> None:
    """Test seam: drop the singleton so the next call re-reads VERIFICATION_DB_PATH."""
    global _STORE
    with _STORE_LOCK:
        _STORE = None


def recover_interrupted_jobs(store: JobStore | None = None) -> int:
    """Startup hook: fail jobs left queued/running by a previous process."""
    target = store if store is not None else get_store()
    return target.recover_interrupted_jobs()
