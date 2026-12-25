"""PostgreSQL-backed claims, outcomes and audit history for scheduled jobs."""
from __future__ import annotations
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any
from services.monitoring_notification_outbox_service import enqueue_alert_delivery
NOTIFIABLE_RUN_STATUSES = frozenset({"failed", "partial_failure", "unknown", "denied"})
_JOB_COLS = (
    "id, name, job_type, action_type, cron_expr, scheduled_at, device_scope, device_filter, "
    "commands, script_id, is_config, config_reason, enabled, status, approved_by, approved_at, "
    "last_run_at, last_run_status, run_count, use_admin_creds, created_by, updated_by, "
    "created_at, updated_at, deleted_at, created_by_id, tenant_id, script_sha256, "
    "authorization_manifest_hash, authorization_mode, current_authorization_grant_id"
)
_GRANT_COLS = (
    "grant_id, job_id, version, status, owner_id, tenant_id, template_version, manifest_hash, "
    "grant_json, valid_until, max_runs, used_runs, max_targets, ticket_source_type, ticket_id, "
    "ticket_number, ticket_title, change_order_id, change_order_number, created_by_id, "
    "approved_by_id, created_at, revoked_at"
)
_RUN_COLS = (
    "run_id, run_key, job_id, job_name, job_type, action_type, trigger_type, scheduled_for, "
    "grant_id, grant_version, snapshot_hash, ticket_source_type, ticket_id, ticket_number, "
    "ticket_title, change_order_id, change_order_number, owner_id, tenant_id, status, "
    "started_at, finished_at, target_count, success_count, failed_count, error_code, "
    "error_summary, execution_id, resolved_from_status, resolved_outcome, resolved_by_id, "
    "resolved_by_username, resolved_at, resolution_note, created_at, updated_at"
)

def _text(value: Any) -> str:
    return str(value or "").strip()

def _utc(value: datetime | str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)

def iso_utc(value: datetime | str) -> str:
    return _utc(value).isoformat().replace("+00:00", "Z")

def make_scheduled_run_key(job_id: str, scheduled_for: datetime | str) -> str:
    return hashlib.sha256(f"scheduled-job-run:v1:{_text(job_id)}:{iso_utc(scheduled_for)}".encode("utf-8")).hexdigest()

def _job_run_snapshot(job: dict[str, Any], grant: dict[str, Any] | None) -> dict[str, Any]:
    g = grant or {}
    return {
        "id": _text(job.get("id")), "name": _text(job.get("name")),
        "job_type": _text(job.get("job_type")), "action_type": _text(job.get("action_type")),
        "owner_id": _text(job.get("created_by_id")), "tenant_id": _text(job.get("tenant_id")),
        "grant_id": _text(g.get("grant_id")), "grant_version": int(g.get("version") or 0),
        "snapshot_hash": _text(job.get("authorization_manifest_hash")),
        "ticket_source_type": _text(g.get("ticket_source_type")),
        "ticket_id": _text(g.get("ticket_id")), "ticket_number": _text(g.get("ticket_number")),
        "ticket_title": _text(g.get("ticket_title")), "change_order_id": _text(g.get("change_order_id")),
        "change_order_number": _text(g.get("change_order_number")),
    }

def _enqueue_run_notification( conn, *, job: dict[str, Any], run: dict[str, Any], status: str,  success_count: int, failed_count: int, summary: str,) -> None:
    if status not in NOTIFIABLE_RUN_STATUSES:
        return
    now_iso = iso_utc(datetime.now(timezone.utc))
    job_name = _text(job.get("name"))
    enqueue_alert_delivery(
        delivery_key=f"scheduled-run:{_text(run.get('run_key'))}:outcome:{status}:workspace",
        channel="workspace",
        payload={
            "title": f"定时作业结果需要处理：{job_name}",
            "object_name": job_name, "ip_address": "N/A", "status": "active", "severity": "major",
            "message": (
                f"作业：{job_name}\n运行编号：{_text(run.get('run_id'))}\n运行状态：{status}\n"
                f"关联工单：{_text(run.get('ticket_number'))}\n"
                f"成功设备：{max(0, int(success_count))}；失败设备：{max(0, int(failed_count))}\n"
                f"说明：{_text(summary)[:1000]}"
            ),
            "first_occurrence": now_iso, "last_occurrence": now_iso,
            "tenant_id": _text(job.get("tenant_id")), "event_kind": "active",
        },
        connection=conn,
    )

def _insert_run(
    conn, *, job: dict[str, Any], scheduled_for: datetime | str, grant: dict[str, Any] | None,
    status: str, run_id: str, run_key: str, started: bool, error_code: str = "", error_summary: str = "",
) -> None:
    s = _job_run_snapshot(job, grant)
    now_iso = iso_utc(datetime.now(timezone.utc))
    conn.execute(
        """INSERT INTO scheduled_job_runs (
               run_id, run_key, job_id, job_name, job_type, action_type,
               trigger_type, scheduled_for, grant_id, grant_version,
               snapshot_hash, ticket_source_type, ticket_id, ticket_number,
               ticket_title, change_order_id, change_order_number, owner_id,
               tenant_id, status, started_at, finished_at, error_code,
               error_summary, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?::timestamptz, NULLIF(?, ''), ?, ?,
                     ?, ?, ?, ?, ?, ?, ?, ?, ?,
                     CASE WHEN ? THEN ?::timestamptz ELSE NULL END,
                     CASE WHEN ? THEN ?::timestamptz ELSE NULL END,
                     ?, ?, ?::timestamptz, ?::timestamptz)
           ON CONFLICT (run_key) DO NOTHING""",
        (
            run_id, run_key, s["id"], s["name"], s["job_type"], s["action_type"],
            _text(job.get("job_type")) or "cron", iso_utc(scheduled_for), s["grant_id"],
            s["grant_version"], s["snapshot_hash"], s["ticket_source_type"], s["ticket_id"],
            s["ticket_number"], s["ticket_title"], s["change_order_id"], s["change_order_number"],
            s["owner_id"], s["tenant_id"], status, started, now_iso, not started, now_iso,
            error_code, error_summary[:2000], now_iso, now_iso,
        ),
    )

def _grant_for_update(conn, job: dict[str, Any]) -> dict[str, Any] | None:
    grant_id = _text(job.get("current_authorization_grant_id"))
    if not grant_id:
        return None
    row = conn.execute( f"SELECT {_GRANT_COLS} FROM scheduled_job_authorization_grants WHERE grant_id = ? AND job_id = ? FOR UPDATE",  (grant_id, _text(job.get("id"))),).fetchone()
    return dict(row) if row else None

def _finish_skipped(
    conn, *, job: dict[str, Any], occurrence: datetime, grant: dict[str, Any] | None,
    run_id: str, run_key: str, error_code: str, error_summary: str, include_reason: bool = False,
) -> dict[str, Any]:
    _insert_run(
        conn, job=job, scheduled_for=occurrence, grant=grant, status="skipped",
        run_id=run_id, run_key=run_key, started=False, error_code=error_code, error_summary=error_summary,
    )
    conn.commit()
    res: dict[str, Any] = {"claimed": False, "run_id": run_id, "run_key": run_key, "status": "skipped"}
    if include_reason:
        res["reason"] = error_code
    return res

def _finish_denied(
    conn, *, job: dict[str, Any], occurrence: datetime, grant: dict[str, Any] | None,
    run_id: str, run_key: str, error_code: str, error_summary: str,
) -> dict[str, Any]:
    _insert_run(
        conn, job=job, scheduled_for=occurrence, grant=grant, status="denied",
        run_id=run_id, run_key=run_key, started=False, error_code=error_code, error_summary=error_summary,
    )
    now_iso = iso_utc(datetime.now(timezone.utc))
    conn.execute(
        """UPDATE scheduled_jobs SET enabled = 0, status = 'reauthorization_required',
              last_run_at = ?, last_run_status = 'denied', run_count = run_count + 1, updated_at = ?
            WHERE id = ?""",
        (now_iso, now_iso, _text(job.get("id"))),
    )
    denied_row = conn.execute(f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE run_id = ?", (run_id,)).fetchone()
    _enqueue_run_notification( conn, job=job, run=dict(denied_row), status="denied",  success_count=0, failed_count=0, summary=error_summary,)
    conn.commit()
    return { "claimed": False, "run_id": run_id, "run_key": run_key, "status": "denied",  "reason": error_code, "error_code": error_code, "job": job, "error": error_summary,}

def claim_scheduled_job_run( conn, *, job_id: str, scheduled_for: datetime | str, authorized_manifest_hash: str,) -> dict[str, Any]:
    """Atomically claim one occurrence and consume one authorized run."""
    conn.execute("BEGIN")
    job_row = conn.execute(f"SELECT {_JOB_COLS} FROM scheduled_jobs WHERE id = ? FOR UPDATE", (_text(job_id),)).fetchone()
    if not job_row:
        conn.rollback()
        return {"claimed": False, "status": "skipped", "reason": "job_not_found"}
    job = dict(job_row)
    occurrence = _utc(scheduled_for)
    run_key = make_scheduled_run_key(job_id, occurrence)
    existing = conn.execute(f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE run_key = ? FOR UPDATE", (run_key,)).fetchone()
    if existing:
        conn.rollback()
        existing_run = dict(existing)
        return {
            "claimed": False, "duplicate": True, "run_id": _text(existing_run.get("run_id")),
            "status": _text(existing_run.get("status")), "error": _text(existing_run.get("error_summary")),
            "run": existing_run, "job": job,
        }
    run_id = str(uuid.uuid4())
    is_system = job.get("authorization_mode") == "system"
    grant = None if is_system else _grant_for_update(conn, job)
    if job.get("deleted_at") is not None:
        return _finish_skipped(
            conn, job=job, occurrence=occurrence, grant=grant, run_id=run_id, run_key=run_key,
            error_code="job_deleted", error_summary="作业已删除，本次未执行", include_reason=True,
        )
    if not bool(job.get("enabled")):
        return _finish_skipped( conn, job=job, occurrence=occurrence, grant=grant, run_id=run_id, run_key=run_key,  error_code="job_disabled", error_summary="作业已停用，本次未执行",)
    denied_code, denied_message = "", ""
    if not is_system:
        if not grant:
            denied_code, denied_message = "grant_missing", "作业没有有效的授权记录"
        elif _text(grant.get("status")) != "active":
            denied_code, denied_message = "grant_inactive", "作业授权已撤销或失效"
        elif _text(grant.get("manifest_hash")) != _text(authorized_manifest_hash):
            denied_code, denied_message = "snapshot_mismatch", "作业内容与授权快照不一致"
        elif _utc(grant.get("valid_until")) <= datetime.now(timezone.utc):
            conn.execute("UPDATE scheduled_job_authorization_grants SET status = 'expired' WHERE grant_id = ?", (_text(grant.get("grant_id")),))
            denied_code, denied_message = "grant_expired", "作业授权已到期"
        elif int(grant.get("max_runs") or 0) > 0 and int(grant.get("used_runs") or 0) >= int(grant.get("max_runs") or 0):
            conn.execute("UPDATE scheduled_job_authorization_grants SET status = 'exhausted' WHERE grant_id = ?", (_text(grant.get("grant_id")),))
            denied_code, denied_message = "grant_exhausted", "作业授权次数已用完"
    if conn.execute("SELECT run_id FROM scheduled_job_runs WHERE job_id = ? AND status = 'running' LIMIT 1 FOR UPDATE", (_text(job_id),)).fetchone():
        return _finish_skipped(
            conn, job=job, occurrence=occurrence, grant=grant, run_id=run_id, run_key=run_key,
            error_code="job_already_running", error_summary="上一轮仍在运行，本次已跳过",
        )
    if denied_code:
        return _finish_denied( conn, job=job, occurrence=occurrence, grant=grant, run_id=run_id, run_key=run_key,  error_code=denied_code, error_summary=denied_message,)
    if grant:
        updated = conn.execute(
            """UPDATE scheduled_job_authorization_grants
                  SET used_runs = used_runs + 1,
                      status = CASE WHEN max_runs > 0 AND used_runs + 1 >= max_runs THEN 'exhausted' ELSE status END
                WHERE grant_id = ? AND status = 'active'
                  AND (max_runs <= 0 OR used_runs < max_runs) AND valid_until > NOW()
            RETURNING used_runs, max_runs""",
            (_text(grant.get("grant_id")),),
        ).fetchone()
        if not updated:
            return _finish_denied(
                conn, job=job, occurrence=occurrence, grant=grant, run_id=run_id, run_key=run_key,
                error_code="grant_claim_race", error_summary="作业授权已发生变化，必须重新申请审批",
            )
        grant["used_runs"] = int(dict(updated)["used_runs"])
    try:
        _insert_run(conn, job=job, scheduled_for=occurrence, grant=grant, status="running", run_id=run_id, run_key=run_key, started=True)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return {"claimed": True, "run_id": run_id, "run_key": run_key, "job": job, "grant": grant}

def finalize_scheduled_job_run(
    conn, *, job: dict[str, Any], run_id: str, status: str,
    target_count: int = 0, success_count: int = 0, failed_count: int = 0,
    summary: str = "", error_code: str = "", execution_id: str = "", run_count_before: int = 0,
) -> dict[str, Any]:
    if status not in {"succeeded", "failed", "partial_failure", "unknown", "denied", "skipped"}:
        raise ValueError("scheduled job run outcome is invalid")
    conn.execute("BEGIN")
    row = conn.execute(f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE run_id = ? FOR UPDATE", (_text(run_id),)).fetchone()
    if not row:
        conn.rollback()
        raise ValueError("scheduled job run does not exist")
    run = dict(row)
    if run["status"] != "running":
        conn.rollback()
        return run
    now_iso = iso_utc(datetime.now(timezone.utc))
    conn.execute(
        """UPDATE scheduled_job_runs
              SET status = ?, finished_at = ?::timestamptz,
                  target_count = ?, success_count = ?, failed_count = ?,
                  error_code = ?, error_summary = ?, execution_id = ?, updated_at = ?::timestamptz
            WHERE run_id = ?""",
        (status, now_iso, max(0, int(target_count)), max(0, int(success_count)),
         max(0, int(failed_count)), _text(error_code), _text(summary)[:2000], _text(execution_id), now_iso, _text(run_id)),
    )
    legacy_status = {"succeeded": "success", "partial_failure": "partial"}.get(status, status)
    needs_reauth = status in {"unknown", "denied"}
    conn.execute(
        """UPDATE scheduled_jobs
              SET last_run_at = ?, last_run_status = ?, run_count = GREATEST(run_count, ?),
                  enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                  status = CASE WHEN ? THEN 'reauthorization_required' ELSE status END,
                  updated_at = ?
            WHERE id = ?""",
        (now_iso, legacy_status, max(0, int(run_count_before)) + 1, needs_reauth, needs_reauth, now_iso, _text(job.get("id"))),
    )
    grant_id = _text(run.get("grant_id"))
    if status == "unknown" and grant_id:
        conn.execute("UPDATE scheduled_job_authorization_grants SET status = 'revoked' WHERE grant_id = ? AND status = 'active'", (grant_id,))
    if grant_id:
        g_row = conn.execute("SELECT used_runs, max_runs FROM scheduled_job_authorization_grants WHERE grant_id = ? FOR UPDATE", (grant_id,)).fetchone()
        if g_row and int(dict(g_row).get("max_runs") or 0) > 0 and int(dict(g_row).get("used_runs") or 0) >= int(dict(g_row).get("max_runs") or 0):
            conn.execute("UPDATE scheduled_jobs SET enabled = 0, status = 'reauthorization_required' WHERE id = ?", (_text(job.get("id")),))
    _enqueue_run_notification(conn, job=job, run=run, status=status, success_count=success_count, failed_count=failed_count, summary=summary)
    final = conn.execute(f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE run_id = ?", (_text(run_id),)).fetchone()
    conn.commit()
    return dict(final)

def serialize_scheduled_job_run(item: Any) -> dict[str, Any]:
    row = dict(item)
    status, detail = _text(row.get("status")), _text(row.get("error_summary"))
    return {
        "run_id": _text(row.get("run_id")), "run_key": _text(row.get("run_key")),
        "scheduled_for": iso_utc(row["scheduled_for"]) if row.get("scheduled_for") else None,
        "started_at": iso_utc(row["started_at"]) if row.get("started_at") else None,
        "finished_at": iso_utc(row["finished_at"]) if row.get("finished_at") else None,
        "status": status, "target_count": int(row.get("target_count") or 0),
        "success_count": int(row.get("success_count") or 0), "failure_count": int(row.get("failed_count") or 0),
        "summary": detail if status in {"succeeded", "skipped"} else "",
        "error": detail if status in NOTIFIABLE_RUN_STATUSES else "",
        "error_code": _text(row.get("error_code")), "authorization_version": int(row.get("grant_version") or 0),
        "snapshot_hash": _text(row.get("snapshot_hash")),
        "ticket_source_type": _text(row.get("ticket_source_type")), "ticket_id": _text(row.get("ticket_id")),
        "ticket_number": _text(row.get("ticket_number")), "ticket_title": _text(row.get("ticket_title")),
        "change_order_id": _text(row.get("change_order_id")), "change_order_number": _text(row.get("change_order_number")),
        "resolved_by_username": _text(row.get("resolved_by_username")), "resolution_note": _text(row.get("resolution_note")),
    }

def list_scheduled_job_runs(conn, *, job_id: str, page: int, per_page: int) -> dict[str, Any]:
    safe_page, safe_size = max(1, int(page)), min(100, max(1, int(per_page)))
    total_row = conn.execute("SELECT COUNT(*) AS total FROM scheduled_job_runs WHERE job_id = ?", (_text(job_id),)).fetchone()
    total = int(dict(total_row).get("total") or 0) if total_row else 0
    rows = conn.execute(
        f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE job_id = ? ORDER BY scheduled_for DESC, run_id DESC LIMIT ? OFFSET ?",
        (_text(job_id), safe_size, (safe_page - 1) * safe_size),
    ).fetchall()
    return {
        "items": [serialize_scheduled_job_run(item) for item in rows],
        "total": total, "page": safe_page, "per_page": safe_size,
        "total_pages": max(1, (total + safe_size - 1) // safe_size),
    }

def resolve_unknown_scheduled_job_run( conn, *, job_id: str, run_id: str, outcome: str, note: str, user: dict[str, Any],) -> dict[str, Any]:
    if outcome not in {"succeeded", "partial_failure", "failed"}:
        raise ValueError("人工核实结论无效")
    clean_note = _text(note)
    if not clean_note or len(clean_note) > 2000:
        raise ValueError("人工核实说明必填且不能超过 2000 字")
    conn.execute("BEGIN")
    row = conn.execute( "SELECT status FROM scheduled_job_runs WHERE run_id = ? AND job_id = ? FOR UPDATE",  (_text(run_id), _text(job_id)),).fetchone()
    if not row:
        conn.rollback()
        raise ValueError("运行记录不存在")
    if dict(row).get("status") != "unknown":
        conn.rollback()
        raise ValueError("只有结果未知的运行记录可以人工核实")
    now_iso = iso_utc(datetime.now(timezone.utc))
    conn.execute(
        """UPDATE scheduled_job_runs
              SET resolved_from_status = 'unknown', resolved_outcome = ?, status = ?,
                  resolved_by_id = ?, resolved_by_username = ?, resolved_at = ?::timestamptz,
                  resolution_note = ?, error_summary = ?, updated_at = ?::timestamptz
            WHERE run_id = ?""",
        (outcome, outcome, _text(user.get("user_id") or user.get("id")), _text(user.get("username")),  now_iso, clean_note, clean_note, now_iso, _text(run_id)),
    )
    final = conn.execute(f"SELECT {_RUN_COLS} FROM scheduled_job_runs WHERE run_id = ?", (_text(run_id),)).fetchone()
    conn.commit()
    return dict(final)
