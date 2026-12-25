"""Persistent lease-based worker for Nexora Open Platform async import jobs (PR-07).

Features:
- Atomic lease acquisition with ``FOR UPDATE SKIP LOCKED``.
- Expired-lease recovery for jobs left in ``running`` after worker crash/restart.
- Bounded concurrency via ``ThreadPoolExecutor``.
- Re-checks live client revocation/expiry/scopes before execution.
- Stage-aware execution (``inventory`` -> ``identify`` -> ``monitor``) where
  already-succeeded stages are NEVER re-run on retry or duplicate delivery.
- Per-item independent DB transactions (never rolls back committed rows on a later error).
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import logging
import threading
import time
from typing import Any, Callable, Mapping
import uuid

from database.core import get_db_connection
from open_api.auth import OpenAPIClientContext, _parse_utc_timestamp
from services.open_api_batch_service import (
    ItemExecutionOutcome,
    _encode_jsonb,
    _serialize_item_row,
    _serialize_job_row,
    execute_asset_item,
    execute_rack_item,
    execute_site_item,
    execute_tag_item,
    load_client_context_for_job,
    prescan_in_batch_conflicts,
    recompute_job_summary,
)

logger = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 60
DEFAULT_MAX_CONCURRENCY = 2
DEFAULT_POLL_INTERVAL_SECONDS = 1.0


class StageExecutionError(Exception):
    """Structured stage failure raised by identify/monitor handlers."""

    def __init__(self, code: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.retryable = bool(retryable)


StageHandler = Callable[[OpenAPIClientContext, Mapping[str, Any], Mapping[str, Any]], dict[str, Any] | None]


def _default_identify_handler(
    client: OpenAPIClientContext,
    item: Mapping[str, Any],
    asset_row: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Default safe identify handler (never connects to live network devices in offline mode)."""
    mgmt_ip = str(asset_row.get("management_ip") or "").strip()
    cred_id = str(asset_row.get("snmp_credential_id") or asset_row.get("credential_id") or "").strip()
    if not mgmt_ip:
        return {"skipped": True, "reason": "Missing management_ip; identification skipped."}
    if not cred_id:
        return {"skipped": True, "reason": "No bound credential; identification skipped."}
    return {"identified": True}


def _default_monitor_handler(
    client: OpenAPIClientContext,
    item: Mapping[str, Any],
    asset_row: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Default safe monitor enrollment handler (offline-safe stub)."""
    mgmt_ip = str(asset_row.get("management_ip") or "").strip()
    if not mgmt_ip:
        return {"skipped": True, "reason": "Missing management_ip; monitor enrollment skipped."}
    return {"enrolled": True}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def acquire_next_job(
    *,
    worker_id: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Atomically acquire the next queued job OR recover a running job with an expired lease."""
    ts = now or _utc_now()
    lease_until = ts + timedelta(seconds=max(5, int(lease_seconds)))
    conn = get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT batch_id
            FROM open_api_import_jobs
            WHERE status = 'queued'
               OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
            ORDER BY created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """,
            (ts,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        batch_id = str(row["batch_id"])
        updated = conn.execute(
            """
            UPDATE open_api_import_jobs
            SET status = 'running',
                started_at = COALESCE(started_at, ?),
                lease_owner = ?,
                lease_expires_at = ?
            WHERE batch_id = ?
            RETURNING *
            """,
            (ts, worker_id, lease_until, batch_id),
        ).fetchone()
        conn.commit()
        return _serialize_job_row(updated) if updated else None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def renew_job_lease(
    *,
    batch_id: str,
    worker_id: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
) -> bool:
    ts = now or _utc_now()
    lease_until = ts + timedelta(seconds=max(5, int(lease_seconds)))
    conn = get_db_connection()
    try:
        cur = conn.execute(
            """
            UPDATE open_api_import_jobs
            SET lease_expires_at = ?
            WHERE batch_id = ?
              AND status = 'running'
              AND lease_owner = ?
            """,
            (lease_until, batch_id, worker_id),
        )
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


def _fail_entire_job(batch_id: str, code: str, message: str) -> dict[str, Any]:
    now = _utc_now()
    conn = get_db_connection()
    try:
        conn.execute(
            """
            UPDATE open_api_import_job_items
            SET action = COALESCE(action, 'failed'),
                code = COALESCE(code, ?),
                message = COALESCE(message, ?),
                stage_inventory = CASE WHEN stage_inventory = 'pending' THEN 'failed' ELSE stage_inventory END,
                stage_identify = CASE WHEN stage_identify = 'pending' THEN 'failed' ELSE stage_identify END,
                stage_monitor = CASE WHEN stage_monitor = 'pending' THEN 'failed' ELSE stage_monitor END,
                retryable = FALSE,
                updated_at = ?
            WHERE batch_id = ?
              AND (stage_inventory = 'pending' OR stage_identify = 'pending' OR stage_monitor = 'pending')
            """,
            (code, message, now, batch_id),
        )
        summary, _, _ = recompute_job_summary(conn, batch_id)
        updated = conn.execute(
            """
            UPDATE open_api_import_jobs
            SET status = 'failed',
                summary_json = ?::jsonb,
                finished_at = ?,
                lease_owner = NULL,
                lease_expires_at = NULL
            WHERE batch_id = ?
            RETURNING *
            """,
            (_encode_jsonb(summary, {}), now, batch_id),
        ).fetchone()
        conn.commit()
        return _serialize_job_row(updated) if updated else {}
    finally:
        conn.close()


def _validate_live_client(client: OpenAPIClientContext | None, job: Mapping[str, Any]) -> tuple[bool, str, str]:
    if client is None:
        return False, "CLIENT_NOT_FOUND", "API client no longer exists."
    if not client.is_active or client.revoked_at is not None:
        return False, "API_KEY_REVOKED", "API client has been revoked or disabled."
    if client.expires_at:
        try:
            exp_dt = _parse_utc_timestamp(client.expires_at)
        except ValueError:
            exp_dt = None
        if exp_dt is not None and exp_dt <= _utc_now():
            return False, "API_KEY_EXPIRED", "API client key has expired."

    rtype = str(job["resource_type"])
    if rtype == "asset" and "assets:write" not in client.scopes:
        return False, "INSUFFICIENT_SCOPE", "Client lacks 'assets:write' scope."
    if rtype in ("site", "rack") and "master_data:write" not in client.scopes:
        return False, "INSUFFICIENT_SCOPE", "Client lacks 'master_data:write' scope."
    if rtype == "tag" and "master_data:write" not in client.scopes and "tags:create" not in client.scopes:
        return False, "INSUFFICIENT_SCOPE", "Client lacks tag write scope."
    return True, "", ""


def process_import_job(
    batch_id: str,
    *,
    worker_id: str = "worker-inline",
    identify_handler: StageHandler | None = None,
    monitor_handler: StageHandler | None = None,
) -> dict[str, Any]:
    """Execute all pending stages for a leased import job and finalize its status & summary."""
    ident_fn = identify_handler or _default_identify_handler
    mon_fn = monitor_handler or _default_monitor_handler

    conn = get_db_connection()
    try:
        job_row = conn.execute(
            "SELECT * FROM open_api_import_jobs WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if job_row is None:
            raise ValueError(f"Import job {batch_id!r} not found")
        job = _serialize_job_row(job_row)
        client = load_client_context_for_job(conn, str(job["client_id"]))
        ok, err_code, err_msg = _validate_live_client(client, job)
        if not ok:
            conn.close()
            return _fail_entire_job(batch_id, err_code, err_msg)
        assert client is not None

        item_rows = conn.execute(
            """
            SELECT * FROM open_api_import_job_items
            WHERE batch_id = ?
            ORDER BY row_index ASC, id ASC
            """,
            (batch_id,),
        ).fetchall()
        items = [_serialize_item_row(r) for r in item_rows]

        # Pre-scan in-batch conflicts across ALL items in the batch (both dry_run and live!)
        dup_ext_map, collision_map = prescan_in_batch_conflicts(
            conn,
            client=client,
            resource_type=str(job["resource_type"]),
            items=items,
        )
    finally:
        try:
            conn.close()
        except Exception:
            pass

    resource_type = str(job["resource_type"])
    dry_run = bool(job["dry_run"])
    on_conflict = str(job["on_conflict"])
    enrollment_mode = str(job["enrollment_mode"])
    auto_create_tags = bool(job["auto_create_tags"])

    for item in items:
        item_id = str(item["id"])
        row_idx = int(item["row_index"])
        payload = item["payload_json"]
        stage_inv = str(item["stage_inventory"])
        stage_ident = str(item["stage_identify"])
        stage_mon = str(item["stage_monitor"])
        resource_public_id = item.get("resource_public_id")
        current_action = item.get("action")

        # ------------------------------------------------------------------
        # Stage 1: Inventory (NEVER re-run if already succeeded!)
        # ------------------------------------------------------------------
        if stage_inv == "pending":
            row_conn = get_db_connection()
            now = _utc_now()
            try:
                if row_idx in dup_ext_map:
                    outcome = ItemExecutionOutcome(
                        action="invalid",
                        field="external_id",
                        code="DUPLICATE_EXTERNAL_ID",
                        message=f"Duplicate external_id '{dup_ext_map[row_idx]}' within the same batch.",
                        stage_inventory="failed",
                        retryable=False,
                    )
                elif row_idx in collision_map:
                    c_field, c_msg = collision_map[row_idx]
                    outcome = ItemExecutionOutcome(
                        action="conflict",
                        field=c_field,
                        code="IN_BATCH_CONFLICT",
                        message=c_msg,
                        stage_inventory="failed",
                        retryable=False,
                    )
                else:
                    if resource_type == "site":
                        outcome = execute_site_item(
                            row_conn,
                            client=client,
                            payload=payload,
                            dry_run=dry_run,
                            on_conflict=on_conflict,
                        )
                    elif resource_type == "rack":
                        outcome = execute_rack_item(
                            row_conn,
                            client=client,
                            payload=payload,
                            dry_run=dry_run,
                            on_conflict=on_conflict,
                        )
                    elif resource_type == "tag":
                        outcome = execute_tag_item(
                            row_conn,
                            client=client,
                            payload=payload,
                            dry_run=dry_run,
                            on_conflict=on_conflict,
                        )
                    else:
                        outcome = execute_asset_item(
                            row_conn,
                            client=client,
                            payload=payload,
                            dry_run=dry_run,
                            on_conflict=on_conflict,
                            auto_create_tags=auto_create_tags,
                        )

                stage_inv = outcome.stage_inventory
                resource_public_id = outcome.resource_public_id
                current_action = outcome.action

                # If inventory failed, downstream stages are skipped (not run)
                if stage_inv != "succeeded":
                    stage_ident = "skipped"
                    stage_mon = "skipped"

                row_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET action = ?,
                        resource_public_id = ?,
                        field = ?,
                        code = ?,
                        message = ?,
                        changes_json = ?::jsonb,
                        stage_inventory = ?,
                        stage_identify = ?,
                        stage_monitor = ?,
                        retryable = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        outcome.action,
                        outcome.resource_public_id,
                        outcome.field,
                        outcome.code,
                        outcome.message,
                        _encode_jsonb(outcome.changes, {}),
                        stage_inv,
                        stage_ident,
                        stage_mon,
                        bool(outcome.retryable),
                        now,
                        item_id,
                    ),
                )
                row_conn.commit()
            except Exception as exc:
                # Roll back any partial business write for this row, then record failure in a fresh tx
                try:
                    row_conn.rollback()
                except Exception:
                    pass
                logger.warning("Import job %s row %s inventory failed: %s", batch_id, row_idx, type(exc).__name__)
                stage_inv = "failed"
                stage_ident = "skipped"
                stage_mon = "skipped"
                current_action = "failed"
                row_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET action = 'failed',
                        code = 'INVENTORY_EXECUTION_ERROR',
                        message = ?,
                        stage_inventory = 'failed',
                        stage_identify = 'skipped',
                        stage_monitor = 'skipped',
                        retryable = TRUE,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (f"{type(exc).__name__}: {exc}", _utc_now(), item_id),
                )
                row_conn.commit()
            finally:
                row_conn.close()

        # ------------------------------------------------------------------
        # Stage 2: Identify (assets, live only, enrollment_mode in identify/monitor)
        # ------------------------------------------------------------------
        if (
            resource_type == "asset"
            and not dry_run
            and enrollment_mode in ("identify", "monitor")
            and stage_inv == "succeeded"
            and stage_ident == "pending"
            and resource_public_id
        ):
            stage_conn = get_db_connection()
            try:
                asset_row = stage_conn.execute(
                    "SELECT * FROM physical_assets WHERE CAST(public_id AS TEXT) = ? LIMIT 1",
                    (resource_public_id,),
                ).fetchone()
                asset_dict = dict(asset_row) if asset_row else {}
                if "identify:trigger" not in client.scopes:
                    raise StageExecutionError("INSUFFICIENT_SCOPE", "Client lacks 'identify:trigger' scope.", retryable=False)
                result = ident_fn(client, item, asset_dict)
                if isinstance(result, Mapping) and result.get("skipped"):
                    stage_ident = "skipped"
                    stage_conn.execute(
                        """
                        UPDATE open_api_import_job_items
                        SET stage_identify = 'skipped',
                            message = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (str(result.get("reason") or "Identification skipped."), _utc_now(), item_id),
                    )
                else:
                    stage_ident = "succeeded"
                    stage_conn.execute(
                        """
                        UPDATE open_api_import_job_items
                        SET stage_identify = 'succeeded',
                            code = NULL,
                            message = NULL,
                            retryable = FALSE,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (_utc_now(), item_id),
                    )
                stage_conn.commit()
            except StageExecutionError as exc:
                stage_ident = "failed"
                stage_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET stage_identify = 'failed',
                        code = ?,
                        message = ?,
                        retryable = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (exc.code, exc.message, bool(exc.retryable), _utc_now(), item_id),
                )
                stage_conn.commit()
            except Exception as exc:
                stage_ident = "failed"
                stage_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET stage_identify = 'failed',
                        code = 'IDENTIFY_ERROR',
                        message = ?,
                        retryable = TRUE,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (f"{type(exc).__name__}: {exc}", _utc_now(), item_id),
                )
                stage_conn.commit()
            finally:
                stage_conn.close()

        # ------------------------------------------------------------------
        # Stage 3: Monitor (assets, live only, enrollment_mode == monitor)
        # ------------------------------------------------------------------
        if (
            resource_type == "asset"
            and not dry_run
            and enrollment_mode == "monitor"
            and stage_inv == "succeeded"
            and stage_ident in ("succeeded", "skipped")
            and stage_mon == "pending"
            and resource_public_id
        ):
            stage_conn = get_db_connection()
            try:
                asset_row = stage_conn.execute(
                    "SELECT * FROM physical_assets WHERE CAST(public_id AS TEXT) = ? LIMIT 1",
                    (resource_public_id,),
                ).fetchone()
                asset_dict = dict(asset_row) if asset_row else {}
                if "monitor:enroll" not in client.scopes:
                    raise StageExecutionError("INSUFFICIENT_SCOPE", "Client lacks 'monitor:enroll' scope.", retryable=False)
                result = mon_fn(client, item, asset_dict)
                if isinstance(result, Mapping) and result.get("skipped"):
                    stage_mon = "skipped"
                    stage_conn.execute(
                        """
                        UPDATE open_api_import_job_items
                        SET stage_monitor = 'skipped',
                            message = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (str(result.get("reason") or "Monitor enrollment skipped."), _utc_now(), item_id),
                    )
                else:
                    stage_mon = "succeeded"
                    stage_conn.execute(
                        """
                        UPDATE open_api_import_job_items
                        SET stage_monitor = 'succeeded',
                            code = NULL,
                            message = NULL,
                            retryable = FALSE,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (_utc_now(), item_id),
                    )
                stage_conn.commit()
            except StageExecutionError as exc:
                stage_mon = "failed"
                stage_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET stage_monitor = 'failed',
                        code = ?,
                        message = ?,
                        retryable = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (exc.code, exc.message, bool(exc.retryable), _utc_now(), item_id),
                )
                stage_conn.commit()
            except Exception as exc:
                stage_mon = "failed"
                stage_conn.execute(
                    """
                    UPDATE open_api_import_job_items
                    SET stage_monitor = 'failed',
                        code = 'MONITOR_ENROLL_ERROR',
                        message = ?,
                        retryable = TRUE,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (f"{type(exc).__name__}: {exc}", _utc_now(), item_id),
                )
                stage_conn.commit()
            finally:
                stage_conn.close()

    # Finalize job summary & status
    fin_conn = get_db_connection()
    now = _utc_now()
    try:
        summary, has_any_failure, all_failed = recompute_job_summary(fin_conn, batch_id)
        if dry_run:
            final_status = "completed"
        elif all_failed:
            final_status = "failed"
        elif has_any_failure:
            final_status = "partial_failed"
        else:
            final_status = "completed"

        updated = fin_conn.execute(
            """
            UPDATE open_api_import_jobs
            SET status = ?,
                summary_json = ?::jsonb,
                finished_at = ?,
                lease_owner = NULL,
                lease_expires_at = NULL
            WHERE batch_id = ?
            RETURNING *
            """,
            (final_status, _encode_jsonb(summary, {}), now, batch_id),
        ).fetchone()
        fin_conn.commit()
        return _serialize_job_row(updated) if updated else {}
    finally:
        fin_conn.close()


class OpenAPIImportWorker:
    """Bounded-concurrency persistent worker loop for Open API import jobs."""

    def __init__(
        self,
        *,
        worker_id: str | None = None,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        identify_handler: StageHandler | None = None,
        monitor_handler: StageHandler | None = None,
    ) -> None:
        self.worker_id = worker_id or f"oapi-worker-{uuid.uuid4().hex[:8]}"
        self.max_concurrency = max(1, int(max_concurrency))
        self.lease_seconds = max(5, int(lease_seconds))
        self.poll_interval = max(0.05, float(poll_interval))
        self.identify_handler = identify_handler
        self.monitor_handler = monitor_handler

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._in_flight: set[Future[Any]] = set()
        self._lock = threading.Lock()

    def run_once(self, *, now: datetime | None = None) -> dict[str, Any] | None:
        """Acquire and synchronously process a single queued or expired-lease job."""
        job = acquire_next_job(
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
            now=now,
        )
        if job is None:
            return None
        return process_import_job(
            str(job["batch_id"]),
            worker_id=self.worker_id,
            identify_handler=self.identify_handler,
            monitor_handler=self.monitor_handler,
        )

    def drain(self, *, max_jobs: int = 100) -> list[dict[str, Any]]:
        """Synchronously process available jobs until queue is empty or max_jobs reached."""
        processed: list[dict[str, Any]] = []
        for _ in range(max(1, int(max_jobs))):
            res = self.run_once()
            if res is None:
                break
            processed.append(res)
        return processed

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._executor = ThreadPoolExecutor(max_workers=self.max_concurrency, thread_name_prefix=self.worker_id)
        self._thread = threading.Thread(target=self._loop, name=f"{self.worker_id}-loop", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=False)
            self._executor = None

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                self._in_flight = {f for f in self._in_flight if not f.done()}
                available_slots = self.max_concurrency - len(self._in_flight)

            dispatched = 0
            for _ in range(max(0, available_slots)):
                if self._stop_event.is_set():
                    break
                try:
                    job = acquire_next_job(worker_id=self.worker_id, lease_seconds=self.lease_seconds)
                except Exception as exc:
                    logger.warning("OpenAPIImportWorker %s acquire error: %s", self.worker_id, exc)
                    break
                if job is None:
                    break
                assert self._executor is not None
                fut = self._executor.submit(
                    process_import_job,
                    str(job["batch_id"]),
                    worker_id=self.worker_id,
                    identify_handler=self.identify_handler,
                    monitor_handler=self.monitor_handler,
                )
                with self._lock:
                    self._in_flight.add(fut)
                dispatched += 1

            if dispatched == 0:
                self._stop_event.wait(self.poll_interval)
