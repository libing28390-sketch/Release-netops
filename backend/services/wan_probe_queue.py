"""Opt-in PostgreSQL scheduling for the WAN platform probe executor."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta

from database import get_db_connection
from services import wan_line_probe_service as probe


logger = logging.getLogger(__name__)
_LEASE_SECONDS = 18
_MAX_EXECUTION_SECONDS = 14
_FINALIZATION_MARGIN_SECONDS = 2
_MAX_ATTEMPTS = 2
_CLAIM_LOCK = 714702614
_SCHEDULE_LOCK = 714702615


@contextmanager
def _transaction():
    conn = get_db_connection()
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def assign_owner(tenant_id: str, link_id: str, owner: str):
    """Set ownership from the next slot. Existing manifests keep their owner."""
    if owner not in {"legacy", "queue"}:
        raise ValueError("Invalid WAN probe slot owner")
    with _transaction() as conn:
        if not conn.execute(
            "SELECT id FROM wan_links WHERE id = ? AND tenant_id = ? FOR UPDATE", (link_id, tenant_id),
        ).fetchone():
            raise ValueError("Circuit does not exist in the specified tenant")
        if owner == "queue" and any(
            context.get("path_status") == "verified"
            for context in probe._load_contexts(conn, link_id=link_id, tenant_id=tenant_id)
        ):
            raise ValueError("The dedicated worker cannot reuse path attestations from the legacy executor")
        effective_at = probe._slot_start() + timedelta(seconds=probe.DEFAULT_CADENCE_SECONDS)
        conn.execute(
            """INSERT INTO wan_probe_schedule_owners (link_id, effective_at, owner)
               VALUES (?, ?, ?) ON CONFLICT (link_id, effective_at)
               DO UPDATE SET owner = EXCLUDED.owner""",
            (link_id, effective_at, owner),
        )
    return effective_at


def schedule_slot(scheduled_at=None) -> int | None:
    slot = probe._slot_start(scheduled_at)
    deadline = slot + timedelta(seconds=probe.DEFAULT_CADENCE_SECONDS)
    with _transaction() as conn:
        if not conn.execute("SELECT pg_try_advisory_xact_lock(?)", (_SCHEDULE_LOCK,)).fetchone()[0]:
            return None
        tasks = []
        for context in probe._load_contexts(conn, scheduled_at=slot, schedule_owner="queue"):
            tasks.append({
                "link_id": context["link_id"], "context_id": context["context_id"], "tenant_id": context["tenant_id"],
                "site_key": context.get("endpoint_site_id") or context["tenant_id"],
                "target_key": context["target"]["host"].rstrip(".").lower(),
                "context": context, "offset_seconds": int(probe._digest(context["binding_id"])[:8], 16) % 40,
            })
        if not tasks:
            return 0
        return conn.execute(
            """WITH task_input AS (
                   SELECT * FROM jsonb_to_recordset(?::jsonb) AS q (
                       link_id TEXT, context_id TEXT, tenant_id TEXT, site_key TEXT,
                       target_key TEXT, context JSONB, offset_seconds INTEGER
                   )
               ), new_slots AS (
                   INSERT INTO wan_probe_queue_slots (link_id, scheduled_at, deadline_at)
                   SELECT DISTINCT link_id, ?::timestamptz, ?::timestamptz FROM task_input
                   ON CONFLICT DO NOTHING RETURNING link_id, scheduled_at, deadline_at
               )
               INSERT INTO wan_probe_queue_tasks
                   (link_id, scheduled_at, context_id, tenant_id, site_key, target_key, context, ready_at, deadline_at)
               SELECT t.link_id, s.scheduled_at, t.context_id, t.tenant_id, t.site_key, t.target_key, t.context,
                      s.scheduled_at + t.offset_seconds * INTERVAL '1 second', s.deadline_at
                 FROM task_input t JOIN new_slots s USING (link_id)""",
            (probe._json_dump(tasks), slot, deadline),
        ).rowcount


def claim_task() -> dict | None:
    """Serialize quota reservation across workers, keeping network I/O outside the lock."""
    token = uuid.uuid4().hex
    with _transaction() as conn:
        if not conn.execute("SELECT pg_try_advisory_xact_lock(?)", (_CLAIM_LOCK,)).fetchone()[0]:
            return None
        row = conn.execute(
            """WITH running AS (
                   SELECT tenant_id, site_key, target_key FROM wan_probe_queue_tasks
                    WHERE state = 'running' AND lease_until > clock_timestamp()
               ), tenant_turn AS (
                   SELECT tenant_id, MAX(started_at) AS last_turn FROM wan_probe_queue_tasks
                    WHERE scheduled_at >= date_trunc('minute', CURRENT_TIMESTAMP) - INTERVAL '1 minute'
                    GROUP BY tenant_id
               ), candidate AS (
                   SELECT q.link_id, q.scheduled_at, q.context_id
                     FROM wan_probe_queue_tasks q
                     JOIN wan_probe_queue_slots s USING (link_id, scheduled_at)
                     LEFT JOIN tenant_turn t USING (tenant_id)
                     CROSS JOIN wan_probe_queue_budget budget
                    WHERE s.sealed_at IS NULL
                      AND q.ready_at <= clock_timestamp()
                      AND q.deadline_at > clock_timestamp() + INTERVAL '4 seconds'
                      AND q.attempts < ?
                      AND (q.state = 'pending' OR (q.state = 'running' AND q.lease_until <= clock_timestamp()))
                      AND (SELECT COUNT(*) FROM running) < budget.global_limit
                      AND (SELECT COUNT(*) FROM running r WHERE r.site_key = q.site_key) < budget.site_limit
                      AND (SELECT COUNT(*) FROM running r WHERE r.tenant_id = q.tenant_id) < budget.tenant_limit
                      AND (SELECT COUNT(*) FROM running r WHERE r.target_key = q.target_key) < budget.target_limit
                    ORDER BY t.last_turn NULLS FIRST, q.ready_at, q.context_id
                    LIMIT 1 FOR UPDATE OF q SKIP LOCKED
               )
               UPDATE wan_probe_queue_tasks q
                  SET state = 'running', claim_token = ?, attempts = q.attempts + 1,
                      started_at = clock_timestamp(),
                      lease_until = clock_timestamp() + ? * INTERVAL '1 second'
                 FROM candidate c
                WHERE (q.link_id, q.scheduled_at, q.context_id) = (c.link_id, c.scheduled_at, c.context_id)
                RETURNING q.*""",
            (_MAX_ATTEMPTS, token, _LEASE_SECONDS),
        ).fetchone()
    return dict(row) if row else None


def _task_identity(task: dict) -> tuple:
    return task["link_id"], task["scheduled_at"], task["context_id"]


def _current_context(conn, task: dict) -> dict | None:
    context = next(
        (context for context in probe._load_contexts(
            conn, link_id=task["link_id"], tenant_id=task["tenant_id"],
            scheduled_at=task["scheduled_at"], schedule_owner="queue",
        ) if context["context_id"] == task["context_id"]),
        None,
    )
    if context and context.get("path_status") == "verified":
        context.update(
            path_status="unverified",
            path_reason_code="queue_executor_path_unverified",
            path_reason="The worker execution namespace has no corresponding path attestation",
        )
    return context


def commit_result(task: dict, execution: dict) -> bool:
    """Fence stale workers and atomically publish the sample and task completion."""
    identity = _task_identity(task)
    with _transaction() as conn:
        slot = conn.execute(
            """SELECT sealed_at FROM wan_probe_queue_slots
               WHERE link_id = ? AND scheduled_at = ? FOR UPDATE""",
            identity[:2],
        ).fetchone()
        if not slot:
            return False
        confirmed = conn.execute(
            """SELECT 1 FROM wan_probe_queue_tasks
               WHERE link_id = ? AND scheduled_at = ? AND context_id = ?
                 AND claim_token = ? AND state = 'completed' AND sample_id IS NOT NULL""",
            (*identity, task["claim_token"]),
        ).fetchone()
        if confirmed:
            return True
        if slot["sealed_at"]:
            return False
        updated = conn.execute(
            """UPDATE wan_probe_queue_tasks SET state = 'completed', finished_at = clock_timestamp(),
                   error_code = ?
               WHERE link_id = ? AND scheduled_at = ? AND context_id = ?
                 AND claim_token = ? AND state = 'running'
                 AND lease_until > clock_timestamp() AND deadline_at > clock_timestamp()
               RETURNING context_id""",
            (execution.get("error_type"), *identity, task["claim_token"]),
        ).fetchone()
        if not updated:
            return False
        context = _current_context(conn, task)
        if not context:
            conn.execute(
                """UPDATE wan_probe_queue_tasks SET state = 'expired', error_code = 'context_changed'
                   WHERE link_id = ? AND scheduled_at = ? AND context_id = ?""", identity,
            )
            return False
        if execution["execution_status"] == "internal_error" and task["attempts"] < _MAX_ATTEMPTS:
            conn.execute(
                """UPDATE wan_probe_queue_tasks SET state = 'pending', claim_token = NULL, lease_until = NULL,
                       ready_at = clock_timestamp() + INTERVAL '3 seconds'
                   WHERE link_id = ? AND scheduled_at = ? AND context_id = ?""", identity,
            )
            return False
        # The same evidence version must remain current from execution to commit.
        if execution.get("evidence_version") != context["evidence_version"]:
            execution = _execution_error("route_evidence_changed")
        sample = probe._sample_record(context, execution, task["scheduled_at"])
        probe._persist_sample(conn, sample)
        published = conn.execute(
            """UPDATE wan_probe_queue_tasks SET sample_id = ?, finished_at = clock_timestamp()
               WHERE link_id = ? AND scheduled_at = ? AND context_id = ?
                 AND lease_until > clock_timestamp() AND deadline_at > clock_timestamp()
               RETURNING sample_id""",
            (sample["id"], *identity),
        ).fetchone()
        if not published:
            conn.rollback()
            return False
        return True


def seal_slots(limit: int = 32) -> int:
    """Publish immutable slot results once tasks finish or the deadline expires."""
    with _transaction() as conn:
        slots = conn.execute(
            """SELECT s.* FROM wan_probe_queue_slots s
                WHERE s.sealed_at IS NULL AND (
                    s.deadline_at <= clock_timestamp() OR NOT EXISTS (
                        SELECT 1 FROM wan_probe_queue_tasks q
                         WHERE (q.link_id, q.scheduled_at) = (s.link_id, s.scheduled_at)
                           AND q.state IN ('pending', 'running')
                    )
                )
                ORDER BY deadline_at LIMIT ? FOR UPDATE OF s SKIP LOCKED""",
            (limit,),
        ).fetchall()
        for slot in slots:
            identity = (slot["link_id"], slot["scheduled_at"])
            conn.execute(
                """UPDATE wan_probe_queue_tasks SET state = 'expired', error_code = 'slot_expired',
                       finished_at = clock_timestamp()
                   WHERE link_id = ? AND scheduled_at = ? AND state IN ('pending', 'running')""", identity,
            )
            contexts = [probe._json_object(row["context"]) for row in conn.execute(
                """SELECT context FROM wan_probe_queue_tasks
                   WHERE link_id = ? AND scheduled_at = ? ORDER BY context_id""", identity,
            ).fetchall()]
            samples = [dict(row) for row in conn.execute(
                """SELECT sample.* FROM wan_probe_queue_tasks q
                   JOIN wan_line_probe_samples sample ON sample.id = q.sample_id
                   WHERE q.link_id = ? AND q.scheduled_at = ?""", identity,
            ).fetchall()]
            availability = [context for context in contexts if context["purpose"] == "availability"]
            if availability:
                probe._persist_slot(
                    conn, probe._slot_for_contexts(availability, samples, slot_start=slot["scheduled_at"]),
                )
            if slot["scheduled_at"] >= probe._slot_start() - timedelta(seconds=probe.DEFAULT_CADENCE_SECONDS):
                latest = conn.execute(
                    """SELECT 1 FROM wan_probe_queue_slots
                       WHERE link_id = ? AND scheduled_at > ? AND sealed_at IS NOT NULL LIMIT 1""",
                    identity,
                ).fetchone()
                current = probe._load_contexts(conn, link_id=slot["link_id"])
                active_queue = probe._load_contexts(
                    conn, link_id=slot["link_id"], scheduled_at=probe._slot_start(), schedule_owner="queue",
                )
                if not latest and active_queue and {c["context_id"] for c in current} == {c["context_id"] for c in contexts}:
                    status, _, _ = probe._live_probe_status(contexts, samples, purpose="application")
                    probe._persist_application_probe_status(
                        conn, link_id=slot["link_id"], application_status=status, evaluated_at=probe._now_iso(),
                    )
            conn.execute(
                """UPDATE wan_probe_queue_slots SET sealed_at = clock_timestamp()
                   WHERE link_id = ? AND scheduled_at = ?""", identity,
            )
        return len(slots)


def _execution_error(code: str) -> dict:
    return {
        "execution_status": "internal_error", "success": None, "started_at": probe._now_iso(),
        "finished_at": probe._now_iso(), "error_type": code, "error_message": code, "result": {},
    }


def _run_probe_process(context: dict, timeout: float) -> dict:
    with subprocess.Popen(
        [sys.executable, "-m", "services.wan_probe_queue", "execute"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", start_new_session=os.name != "nt",
    ) as process:
        try:
            output, _ = process.communicate(input=probe._json_dump(context), timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2,
                    )
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            finally:
                if process.poll() is None:
                    process.kill()
                process.communicate()
            raise
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, process.args)
    execution = json.loads(output)
    if not isinstance(execution, dict) or "execution_status" not in execution:
        raise ValueError("Invalid probe subprocess result")
    return execution


def execute_one() -> bool:
    task = claim_task()
    if task is None:
        return False
    with _transaction() as conn:
        context = _current_context(conn, task)
    if context is None:
        commit_result(task, _execution_error("context_changed"))
        return True
    hard_deadline = min(task["lease_until"], task["deadline_at"])
    timeout = min(
        _MAX_EXECUTION_SECONDS,
        (hard_deadline - probe._now()).total_seconds() - _FINALIZATION_MARGIN_SECONDS,
    )
    if timeout <= 0:
        return True
    try:
        execution = _run_probe_process(context, timeout)
    except (OSError, ValueError, subprocess.SubprocessError):
        execution = _execution_error("worker_execution_failed")
    commit_result(task, {**execution, "evidence_version": context["evidence_version"]})
    return True


def serve(concurrency: int) -> None:
    """Run the producer and worker in a dedicated process, with bounded local concurrency."""
    probe._require_postgres()
    scheduled_slot = None
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="wan-probe-queue") as pool:
        pending = set()
        while True:
            try:
                slot = probe._slot_start()
                if slot != scheduled_slot:
                    if schedule_slot(slot) is not None:
                        scheduled_slot = slot
                seal_slots()
                completed = {future for future in pending if future.done()}
                pending -= completed
                for future in completed:
                    future.result()
                while len(pending) < concurrency:
                    pending.add(pool.submit(execute_one))
            except Exception:
                logger.exception("WAN probe queue iteration failed")
            time.sleep(0.5)


def slot_report(scheduled_at: str, expected_tasks: int) -> dict:
    """Compare measured, on-time results against the fixture's expected workload."""
    slot = probe._parse_datetime(scheduled_at)
    if slot is None or slot != probe._slot_start(slot) or expected_tasks < 1:
        raise ValueError("Provide an aligned slot timestamp and a positive expected task count")
    if slot + timedelta(seconds=probe.DEFAULT_CADENCE_SECONDS) > probe._now():
        raise ValueError("The selected slot has not completed")
    with _transaction() as conn:
        row = conn.execute(
            """SELECT COUNT(*) AS enqueued, COUNT(*) FILTER (WHERE q.started_at IS NOT NULL) AS started,
                      COUNT(*) FILTER (WHERE q.state = 'expired') AS expired,
                      COUNT(*) FILTER (
                          WHERE q.finished_at <= q.deadline_at AND s.execution_status = 'completed'
                            AND s.success IS NOT NULL
                      ) AS measured_on_time,
                      COUNT(*) FILTER (WHERE s.sla_eligible IS TRUE) AS sla_eligible,
                      COUNT(*) FILTER (WHERE q.attempts > 1) AS retried
                 FROM wan_probe_queue_tasks q LEFT JOIN wan_line_probe_samples s ON s.id = q.sample_id
                WHERE q.scheduled_at = ?""",
            (slot,),
        ).fetchone()
    report = dict(row)
    report.update(
        scheduled_at=slot.isoformat(),
        expected_tasks=expected_tasks,
        measured_on_time_percent=round(report["measured_on_time"] / expected_tasks * 100, 2),
        meets_99_percent=(
            report["enqueued"] == expected_tasks and report["measured_on_time"] * 100 >= expected_tasks * 99
        ),
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    worker = commands.add_parser("serve")
    worker.add_argument("--concurrency", type=int, choices=range(1, 17), default=4)
    assignment = commands.add_parser("assign")
    assignment.add_argument("tenant_id")
    assignment.add_argument("link_id")
    assignment.add_argument("owner", choices=("legacy", "queue"))
    budget = commands.add_parser("budget")
    for dimension in ("global", "site", "tenant", "target"):
        budget.add_argument(f"{dimension}_limit", type=int)
    report = commands.add_parser("report")
    report.add_argument("scheduled_at")
    report.add_argument("expected_tasks", type=int)
    commands.add_parser("execute", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.concurrency)
    elif args.command == "assign":
        print(assign_owner(args.tenant_id, args.link_id, args.owner).isoformat())
    elif args.command == "budget":
        with _transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(?)", (_CLAIM_LOCK,))
            conn.execute(
                """UPDATE wan_probe_queue_budget
                   SET global_limit = ?, site_limit = ?, tenant_limit = ?, target_limit = ?""",
                (args.global_limit, args.site_limit, args.tenant_limit, args.target_limit),
            )
    elif args.command == "report":
        print(probe._json_dump(slot_report(args.scheduled_at, args.expected_tasks)))
    else:
        print(probe._json_dump(probe._execute_context(json.load(sys.stdin))))


if __name__ == "__main__":
    main()
