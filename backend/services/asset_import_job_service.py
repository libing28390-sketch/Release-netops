"""Persistence for asset-import background enrichment jobs (code review #28).

The asset import endpoints commit the imported rows synchronously and continue
the slow network enrichment (LibreNMS enrollment, SNMP hostname back-fill and
SNMP identification) in a FastAPI background task.  This module records that
task's lifecycle in ``asset_import_jobs`` so clients can poll its progress.

Every write helper is best effort: a failure to persist job state is logged
and swallowed, because job tracking must never break the import itself.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from database import get_db_connection

logger = logging.getLogger(__name__)

JOB_STATUSES = ("pending", "running", "completed", "failed", "interrupted")
ACTIVE_JOB_STATUSES = ("pending", "running")
TERMINAL_JOB_STATUSES = ("completed", "failed", "interrupted")

# Captured at import time so a starting process only interrupts jobs that were
# last touched before it began (i.e. jobs orphaned by a previous process).
PROCESS_STARTED_AT = datetime.now(timezone.utc)

_ERROR_MAX_LENGTH = 1000
_SUMMARY_LIST_LIMIT = 200
_PROGRESS_FLUSH_INTERVAL_SECONDS = 1.0
# Progress is written every time a device finishes.  Only for large batches
# (> _PROGRESS_PER_DEVICE_LIMIT devices) writes are coalesced to roughly every
# 2% of the devices, but never held back longer than the flush interval.
_PROGRESS_PER_DEVICE_LIMIT = 50
_PROGRESS_STEPS_FOR_LARGE_BATCHES = 50


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_batch_id(prefix: str = "asset-import") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _dumps(value: Any) -> str:
    try:
        return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return "{}"


def _format_error(error: Any) -> str:
    if isinstance(error, BaseException):
        message = str(error).strip()
        text = f"{type(error).__name__}: {message}" if message else type(error).__name__
    else:
        text = str(error or "").strip() or "unknown error"
    return text[:_ERROR_MAX_LENGTH]


def _execute(sql: str, params: Iterable[Any]) -> int:
    """Run one write statement in its own short transaction; return rowcount."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(sql, tuple(params))
        rowcount = int(getattr(cursor, "rowcount", 0) or 0)
        conn.commit()
        return rowcount
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


def create_job(
    batch_id: str,
    *,
    tenant_id: str,
    created_by: Optional[str] = None,
    total: int = 0,
) -> bool:
    """Insert a ``pending`` job.  Returns False (and logs) when persisting fails."""
    now = _now()
    try:
        _execute(
            """INSERT INTO asset_import_jobs
                   (batch_id, tenant_id, status, total, processed, succeeded, failed,
                    summary_json, error, created_by, created_at, updated_at, finished_at)
               VALUES (?, ?, 'pending', ?, 0, 0, 0, '{}', NULL, ?, ?, ?, NULL)""",
            (
                str(batch_id),
                str(tenant_id or "tenant-default"),
                max(0, int(total or 0)),
                (str(created_by) if created_by else None),
                now,
                now,
            ),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("Failed to create asset import job %s", batch_id, exc_info=True)
        return False


def mark_running(batch_id: Optional[str], *, total: Optional[int] = None) -> bool:
    if not batch_id:
        return False
    try:
        if total is None:
            _execute(
                "UPDATE asset_import_jobs SET status = 'running', updated_at = ? WHERE batch_id = ?",
                (_now(), batch_id),
            )
        else:
            _execute(
                """UPDATE asset_import_jobs
                      SET status = 'running', total = ?, updated_at = ?
                    WHERE batch_id = ?""",
                (max(0, int(total)), _now(), batch_id),
            )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("Failed to mark asset import job %s running", batch_id, exc_info=True)
        return False


def update_progress(
    batch_id: Optional[str],
    *,
    processed: int,
    succeeded: int,
    failed: int,
    total: Optional[int] = None,
) -> bool:
    if not batch_id:
        return False
    try:
        _execute(
            """UPDATE asset_import_jobs
                  SET processed = ?, succeeded = ?, failed = ?,
                      total = COALESCE(?, total), updated_at = ?
                WHERE batch_id = ?""",
            (
                max(0, int(processed)), max(0, int(succeeded)), max(0, int(failed)),
                (None if total is None else max(0, int(total))), _now(), batch_id,
            ),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("Failed to update asset import job %s progress", batch_id, exc_info=True)
        return False


def complete_job(
    batch_id: Optional[str],
    *,
    processed: int,
    succeeded: int,
    failed: int,
    summary: Optional[dict] = None,
    total: Optional[int] = None,
) -> bool:
    if not batch_id:
        return False
    now = _now()
    try:
        _execute(
            """UPDATE asset_import_jobs
                  SET status = 'completed', processed = ?, succeeded = ?, failed = ?,
                      total = COALESCE(?, total), summary_json = ?, error = NULL,
                      updated_at = ?, finished_at = ?
                WHERE batch_id = ?""",
            (
                max(0, int(processed)), max(0, int(succeeded)), max(0, int(failed)),
                (None if total is None else max(0, int(total))), _dumps(summary or {}),
                now, now, batch_id,
            ),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("Failed to complete asset import job %s", batch_id, exc_info=True)
        return False


def fail_job(
    batch_id: Optional[str],
    error: Any,
    *,
    summary: Optional[dict] = None,
    processed: Optional[int] = None,
    succeeded: Optional[int] = None,
    failed: Optional[int] = None,
) -> bool:
    if not batch_id:
        return False
    now = _now()
    try:
        _execute(
            """UPDATE asset_import_jobs
                  SET status = 'failed', error = ?,
                      summary_json = COALESCE(?, summary_json),
                      processed = COALESCE(?, processed),
                      succeeded = COALESCE(?, succeeded),
                      failed = COALESCE(?, failed),
                      updated_at = ?, finished_at = ?
                WHERE batch_id = ?""",
            (
                _format_error(error),
                (None if summary is None else _dumps(summary)),
                processed, succeeded, failed,
                now, now, batch_id,
            ),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("Failed to mark asset import job %s failed", batch_id, exc_info=True)
        return False


def mark_interrupted_jobs(*, before: Optional[datetime] = None) -> int:
    """Mark jobs left ``pending``/``running`` by a previous process as interrupted.

    Only jobs whose last update precedes ``before`` (default: this process's
    start time) are touched, so a sibling worker's freshly-updated job is kept.
    Returns the number of rows changed (0 when the update fails).
    """
    cutoff = before or PROCESS_STARTED_AT
    now = _now()
    try:
        return _execute(
            """UPDATE asset_import_jobs
                  SET status = 'interrupted',
                      error = COALESCE(error, '服务重启，后台识别任务已中断'),
                      updated_at = ?, finished_at = ?
                WHERE status IN ('pending', 'running') AND updated_at < ?""",
            (now, now, cutoff),
        )
    except Exception:  # noqa: BLE001
        logger.warning("Failed to mark stale asset import jobs interrupted", exc_info=True)
        return 0


def get_job(batch_id: str, conn=None) -> Optional[dict]:
    owns_connection = conn is None
    conn = conn or get_db_connection()
    try:
        row = conn.execute(
            "SELECT * FROM asset_import_jobs WHERE batch_id = ?", (str(batch_id),)
        ).fetchone()
        return dict(row) if row else None
    finally:
        if owns_connection:
            conn.close()


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    text = str(value).strip()
    return text or None


def _loads_summary(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except Exception:  # noqa: BLE001
        return {}
    return parsed if isinstance(parsed, dict) else {}


def serialize_job(row: dict) -> dict:
    """Public JSON projection of one job row."""
    return {
        "batch_id": str(row.get("batch_id") or ""),
        "status": str(row.get("status") or "pending"),
        "total": int(row.get("total") or 0),
        "processed": int(row.get("processed") or 0),
        "succeeded": int(row.get("succeeded") or 0),
        "failed": int(row.get("failed") or 0),
        "summary": _loads_summary(row.get("summary_json")),
        "error": (str(row["error"]) if row.get("error") else None),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "finished_at": _iso(row.get("finished_at")),
    }


class ImportJobProgress:
    """Thread-safe per-device stage tracker for one background import job.

    Each device registers the enrichment stages it is expected to run
    (``enrollment``, ``hostname``, ``identification``).  A device counts as
    processed once every expected stage reported a result, and as succeeded
    only when all of its stages succeeded.  Progress is flushed to the database
    at most once per ``flush_interval`` seconds; ``finish`` always writes.
    """

    def __init__(self, batch_id: Optional[str], *, flush_interval: float = _PROGRESS_FLUSH_INTERVAL_SECONDS):
        self.batch_id = batch_id
        self._flush_interval = flush_interval
        self._lock = threading.Lock()
        self._expected: dict[str, set[str]] = {}
        self._results: dict[str, dict[str, bool]] = {}
        self._last_flush = 0.0
        self._last_flushed_processed = 0

    def expect(self, device_id: Any, stage: str) -> None:
        key = str(device_id or "").strip()
        if not key:
            return
        with self._lock:
            self._expected.setdefault(key, set()).add(stage)

    @property
    def total(self) -> int:
        with self._lock:
            return len(self._expected)

    def start(self) -> None:
        mark_running(self.batch_id, total=self.total)
        self._last_flush = time.monotonic()

    def record(self, device_id: Any, stage: str, ok: bool) -> None:
        key = str(device_id or "").strip()
        if not key:
            return
        with self._lock:
            if key not in self._expected:
                return
            self._results.setdefault(key, {})[stage] = bool(ok)
        self._maybe_flush()

    def counts(self, *, final: bool = False) -> dict[str, int]:
        with self._lock:
            processed = succeeded = failed = 0
            for device_id, stages in self._expected.items():
                results = self._results.get(device_id, {})
                if not final and not stages.issubset(results):
                    continue
                processed += 1
                # A stage that never reported by the end counts as failed.
                if all(results.get(stage, False) for stage in stages):
                    succeeded += 1
                else:
                    failed += 1
            return {
                "total": len(self._expected),
                "processed": processed,
                "succeeded": succeeded,
                "failed": failed,
            }

    def _flush_step(self) -> int:
        total = len(self._expected)
        if total <= _PROGRESS_PER_DEVICE_LIMIT:
            return 1
        return max(1, total // _PROGRESS_STEPS_FOR_LARGE_BATCHES)

    def _maybe_flush(self) -> None:
        """Write progress whenever another device completed (see module notes)."""
        if not self.batch_id:
            return
        processed = self.counts()["processed"]
        now = time.monotonic()
        with self._lock:
            advanced = processed - self._last_flushed_processed
            if advanced <= 0:
                return
            if advanced < self._flush_step() and now - self._last_flush < self._flush_interval:
                return
        self.flush()

    def flush(self) -> None:
        if not self.batch_id:
            return
        counts = self.counts()
        with self._lock:
            self._last_flush = time.monotonic()
            self._last_flushed_processed = counts["processed"]
        update_progress(
            self.batch_id,
            processed=counts["processed"],
            succeeded=counts["succeeded"],
            failed=counts["failed"],
            total=counts["total"],
        )

    def finish(self, summary: Optional[dict] = None) -> None:
        counts = self.counts(final=True)
        complete_job(
            self.batch_id,
            processed=counts["processed"],
            succeeded=counts["succeeded"],
            failed=counts["failed"],
            total=counts["total"],
            summary=summary,
        )

    def fail(self, error: Any, summary: Optional[dict] = None) -> None:
        counts = self.counts()
        fail_job(
            self.batch_id,
            error,
            summary=summary,
            processed=counts["processed"],
            succeeded=counts["succeeded"],
            failed=counts["failed"],
        )


def _stage_counts(section: Any, keys: Iterable[str]) -> dict:
    section = section if isinstance(section, dict) else {}
    return {key: int(section.get(key) or 0) for key in keys}


def summarize_import_response(response: Any, counts: Optional[dict] = None) -> dict:
    """Build the persisted ``summary`` from an import enrichment response."""
    response = response if isinstance(response, dict) else {}
    hostname = response.get("hostname_sync") if isinstance(response.get("hostname_sync"), dict) else {}
    enrollment = response.get("librenms_enrollment") if isinstance(response.get("librenms_enrollment"), dict) else {}
    identification = (
        response.get("snmp_identification") if isinstance(response.get("snmp_identification"), dict) else {}
    )
    telemetry = response.get("telemetry_setup") if isinstance(response.get("telemetry_setup"), dict) else {}

    identified_devices: list[dict] = []
    unresolved_devices: list[dict] = []
    for item in identification.get("items") or []:
        if not isinstance(item, dict):
            continue
        entry = {
            "device_id": item.get("device_id"),
            "row": item.get("row"),
            "hostname": item.get("hostname") or "",
            "ip": item.get("ip") or "",
            "status": item.get("status") or "",
        }
        if item.get("detected_vendor") or item.get("status") == "identified":
            entry.update({
                "detected_vendor": item.get("detected_vendor"),
                "detected_platform": item.get("detected_platform"),
                "detected_model": item.get("detected_model"),
                "platform_binding_status": item.get("platform_binding_status"),
            })
            identified_devices.append(entry)
        else:
            entry["message"] = item.get("message") or ""
            unresolved_devices.append(entry)

    hostname_failures = [
        {
            "device_id": item.get("device_id"),
            "row": item.get("row"),
            "ip": item.get("ip") or "",
            "error": item.get("error") or "",
        }
        for item in (hostname.get("failed_items") or [])
        if isinstance(item, dict)
    ]
    enrollment_failures = [
        {
            "device_id": item.get("device_id"),
            "row": item.get("row"),
            "hostname": item.get("hostname") or "",
            "status": item.get("status") or "",
            "message": item.get("message") or "",
        }
        for item in (enrollment.get("failed_items") or [])
        if isinstance(item, dict)
    ]

    summary = {
        "created": int(response.get("created") or 0),
        "skipped": int(response.get("skipped") or 0),
        "hostname_sync": _stage_counts(hostname, ("total", "succeeded", "failed")),
        "hostname_backfilled": int(hostname.get("succeeded") or 0),
        "librenms_enrollment": _stage_counts(enrollment, ("total", "succeeded", "local_snmp", "failed")),
        "snmp_identification": _stage_counts(identification, ("total", "identified", "unresolved")),
        "telemetry_setup": _stage_counts(telemetry, ("total", "registered", "failed")),
        "identified_devices": identified_devices[:_SUMMARY_LIST_LIMIT],
        "unresolved_devices": unresolved_devices[:_SUMMARY_LIST_LIMIT],
        "hostname_failures": hostname_failures[:_SUMMARY_LIST_LIMIT],
        "enrollment_failures": enrollment_failures[:_SUMMARY_LIST_LIMIT],
    }
    if counts:
        summary["devices"] = {
            key: int(counts.get(key) or 0) for key in ("total", "processed", "succeeded", "failed")
        }
    return summary


__all__ = [
    "ACTIVE_JOB_STATUSES",
    "ImportJobProgress",
    "JOB_STATUSES",
    "PROCESS_STARTED_AT",
    "TERMINAL_JOB_STATUSES",
    "complete_job",
    "create_job",
    "fail_job",
    "get_job",
    "mark_interrupted_jobs",
    "mark_running",
    "new_batch_id",
    "serialize_job",
    "summarize_import_response",
    "update_progress",
]
