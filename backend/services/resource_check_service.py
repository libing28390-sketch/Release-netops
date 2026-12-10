"""Resource check (RC) business layer on top of the workflow engine (PR07).

* Sales submit an RC; network → engineering → leader steps come from the
  published template.
* When the last step passes, an immutable approved snapshot is written with a
  deterministic hash and a validity period.  Validity is always judged by the
  server clock at the moment it is used (no reliance on a cleanup job).
* Reservations follow docs/design/resource-reservation-survey.md: IP
  addresses reserve automatically through IPAM; every other type is recorded
  as manual ``pending_confirmation`` and never presented as locked.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
from services import service_request_service as legacy
from services import workflow_service as wf

DEFAULT_VALID_DAYS = 30
MAX_VALID_DAYS = 180
BUSINESS_TYPES = {"internet", "mpls_l3vpn", "l2vpn", "cloud_private", "sdwan", "other"}
AUTOMATIC_TYPES = {"ip_address"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(_canonical(snapshot).encode("utf-8")).hexdigest()


# ── request fields ───────────────────────────────────────────────────────────

def normalize_details(payload: dict) -> dict:
    errors: dict[str, str] = {}

    def text(key: str, limit: int, required: bool = False) -> str:
        value = str(payload.get(key) or "").strip()[:limit]
        if required and not value:
            errors[key] = "required"
        return value

    def bps(key: str) -> int | None:
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > 400_000_000_000:
            errors[key] = "must be a positive integer in bps"
            return None
        return value

    def endpoint(key: str, required: bool) -> dict | None:
        raw = payload.get(key)
        if raw is None and not required:
            return None
        if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
            errors[key] = "endpoint name required"
            return None
        return {"name": str(raw["name"]).strip()[:200], "site_id": (str(raw.get("site_id") or "").strip() or None),
                "address": str(raw.get("address") or "").strip()[:300]}

    business_type = text("business_type", 32, required=True)
    if business_type and business_type not in BUSINESS_TYPES:
        errors["business_type"] = "unsupported"
    expected = text("expected_activation_date", 10, required=True)
    if expected:
        try:
            date.fromisoformat(expected)
        except ValueError:
            errors["expected_activation_date"] = "YYYY-MM-DD"
    details = {
        "business_type": business_type,
        "customer_id": text("customer_id", 64) or None,
        "customer_name": text("customer_name", 200, required=not payload.get("customer_id")),
        "endpoint_a": endpoint("endpoint_a", True),
        # single-site services (e.g. internet access) have no Z end
        "endpoint_z": endpoint("endpoint_z", business_type not in {"internet", "other"}),
        "bandwidth_down_bps": bps("bandwidth_down_bps"),
        "bandwidth_up_bps": bps("bandwidth_up_bps"),
        "expected_activation_date": expected,
        "access_type": text("access_type", 64),
        "sla_requirement": text("sla_requirement", 500),
        "requirements": text("requirements", 2000),
    }
    if errors:
        raise HTTPException(status_code=422, detail={"code": "INVALID_FIELDS", "message": "Invalid resource check fields",
                                                     "field_errors": errors})
    return details


def create_resource_check(conn, user: dict, payload: dict, *, idempotency_key: str | None = None) -> dict:
    details = normalize_details(payload)
    template_key = str(payload.get("template_key") or "resource_check").strip()[:64]
    a = details["endpoint_a"]["name"]
    z = (details["endpoint_z"] or {}).get("name") or ""
    title = f"{details['customer_name'] or '客户'} {a}{'-' + z if z else ''} 资源核查"
    return wf.create_business_request(conn, user, template_key=template_key, title=title, details=details,
                                      customer_id=details["customer_id"], idempotency_key=idempotency_key)


def list_resource_checks(user: dict, *, page: int = 1, page_size: int = 20) -> dict:
    """Own requests for sales; requests that involve one of my groups for staff."""
    uid = str(user.get("id") or user.get("user_id") or "")
    clauses = ["r.business_kind = 'resource_check'"]
    params: list[Any] = []
    if user.get("role") != "Administrator":
        clauses.append("(r.requester_id = ? OR EXISTS (SELECT 1 FROM service_request_steps s "
                       "JOIN ticket_assignment_group_members gm ON gm.group_id = s.group_id "
                       "WHERE s.request_id = r.id AND gm.user_id = ?))")
        params += [uid, uid]
    where = " AND ".join(clauses)
    conn = get_db_connection()
    try:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM service_requests r WHERE {where}", tuple(params)).fetchone()["n"]
        rows = conn.execute(
            "SELECT r.id, r.request_number, r.title, r.workflow_state, r.status, r.row_version, r.created_at, "
            "res.validity, res.valid_until, res.decision "
            f"FROM service_requests r LEFT JOIN resource_check_results res ON res.request_id = r.id AND res.validity <> 'superseded' "
            f"WHERE {where} ORDER BY r.created_at DESC, r.id DESC LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size])).fetchall()
    finally:
        conn.close()
    items = []
    now = _now()
    for row in rows:
        item = dict(row)
        item["usable"] = _usable_state(item, now) == "usable"
        items.append(item)
    return {"items": items, "total": int(total), "page": page, "page_size": page_size}


# ── completion: approved snapshot ────────────────────────────────────────────

def _step_results(conn, request_id: str) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT DISTINCT ON (step_key) step_key, result_json, actor_id FROM service_request_steps "
        "WHERE request_id = ? AND state = 'passed' ORDER BY step_key, attempt DESC", (request_id,)).fetchall()
    out = {}
    for row in rows:
        result = row["result_json"]
        out[row["step_key"]] = json.loads(result) if isinstance(result, str) else (result or {})
    return out


def on_check_completed(conn, user: dict, request: dict, last_result: dict) -> None:
    details = request["details_json"]
    details = json.loads(details) if isinstance(details, str) else (details or {})
    conditions = [str(c).strip()[:300] for c in (last_result.get("conditions") or []) if str(c).strip()]
    decision = "conditional" if conditions or last_result.get("decision") == "conditional" else "approved"
    if decision == "conditional" and not conditions:
        raise HTTPException(status_code=422, detail={"code": "CONDITIONS_REQUIRED",
                                                     "message": "A conditional approval must list its conditions"})
    try:
        valid_days = int(last_result.get("valid_days") or DEFAULT_VALID_DAYS)
    except (TypeError, ValueError):
        valid_days = DEFAULT_VALID_DAYS
    valid_days = max(1, min(MAX_VALID_DAYS, valid_days))
    revision = int(conn.execute(
        "SELECT COUNT(*) AS n FROM service_request_steps WHERE request_id = ? AND ordinal = 1",
        (request["id"],)).fetchone()["n"])
    snapshot = {
        "business_type": details.get("business_type"),
        "customer_id": details.get("customer_id"),
        "customer_name": details.get("customer_name"),
        "endpoint_a": details.get("endpoint_a"),
        "endpoint_z": details.get("endpoint_z"),
        "bandwidth_down_bps": details.get("bandwidth_down_bps"),
        "bandwidth_up_bps": details.get("bandwidth_up_bps"),
        "step_results": _step_results(conn, request["id"]) | {"final": last_result},
        "conditions": conditions,
        "workflow_version_id": request["workflow_version_id"],
        "revision": revision,
    }
    conn.execute("UPDATE resource_check_results SET validity = 'superseded' WHERE request_id = ? AND validity <> 'superseded'",
                 (request["id"],))
    conn.execute(
        "INSERT INTO resource_check_results (id, tenant_id, request_id, revision, decision, validity, approved_snapshot, "
        "snapshot_hash, conditions, approved_by, valid_until) VALUES (?, ?, ?, ?, ?, ?, CAST(? AS jsonb), ?, CAST(? AS jsonb), ?, ?)",
        (f"rcr-{uuid.uuid4().hex[:16]}", request["tenant_id"], request["id"], revision, decision, decision,
         _canonical(snapshot), snapshot_hash(snapshot), _canonical(conditions), str(user.get("username") or ""),
         _now() + timedelta(days=valid_days)),
    )
    # holds now live as long as the check is valid
    conn.execute("UPDATE business_resource_reservations SET expires_at = ?, updated_at = now() "
                 "WHERE check_request_id = ? AND state IN ('held', 'pending_confirmation')",
                 (_now() + timedelta(days=valid_days), request["id"]))


def on_check_closed(conn, user: dict, request: dict, final_state: str) -> None:
    release_reservations(conn, request["id"], reason=f"check {final_state}")


wf.register_completion_hook("resource_check", on_check_completed)
wf.register_close_hook("resource_check", on_check_closed)
wf.register_detail_validator("resource_check", normalize_details)


# ── validity ─────────────────────────────────────────────────────────────────

def _usable_state(result: dict, now: datetime) -> str:
    validity = result.get("validity")
    if not validity:
        return "not_approved"
    if validity == "consumed":
        return "consumed"
    if validity == "superseded":
        return "superseded"
    valid_until = result.get("valid_until")
    if isinstance(valid_until, str):
        valid_until = datetime.fromisoformat(valid_until)
    if valid_until is not None and valid_until <= now:
        return "expired"
    if validity == "conditional":
        return "conditions_pending"
    return "usable"


_UNUSABLE_CODES = {
    "not_approved": "RC_NOT_APPROVED", "consumed": "RC_CONSUMED", "superseded": "RC_SUPERSEDED",
    "expired": "RC_EXPIRED", "conditions_pending": "RC_CONDITIONS_PENDING",
}


def effective_result(conn, check_request_id: str, *, lock: bool = False) -> dict:
    """The approved result that may start an activation, or a 409 saying why not."""
    row = conn.execute(
        "SELECT * FROM resource_check_results WHERE request_id = ? AND validity <> 'superseded'"
        + (" FOR UPDATE" if lock else ""), (check_request_id,)).fetchone()
    result = dict(row) if row else {}
    state = _usable_state(result, _now())
    if state != "usable":
        raise HTTPException(status_code=409, detail={"code": _UNUSABLE_CODES[state],
                                                     "message": "The resource check cannot be used for activation"})
    return result


def confirm_conditions(conn, user: dict, check_request_id: str, *, note: str) -> dict:
    request = conn.execute("SELECT * FROM service_requests WHERE id = ? AND business_kind = 'resource_check' FOR UPDATE",
                           (check_request_id,)).fetchone()
    if not request:
        raise HTTPException(status_code=404, detail="Resource check not found")
    uid = str(user.get("id") or user.get("user_id") or "")
    approver_group = conn.execute(
        "SELECT group_id FROM service_request_steps WHERE request_id = ? AND action_kind = 'approve' "
        "ORDER BY attempt DESC LIMIT 1", (check_request_id,)).fetchone()
    if request["requester_id"] == uid or not approver_group or not legacy._is_group_member(conn, approver_group["group_id"], uid):
        raise HTTPException(status_code=403, detail={"code": "NOT_APPROVER", "message": "Only the approving group can confirm conditions"})
    if not str(note or "").strip():
        raise HTTPException(status_code=422, detail={"code": "NOTE_REQUIRED", "message": "Describe how each condition was met"})
    row = conn.execute("SELECT id, validity, valid_until FROM resource_check_results WHERE request_id = ? "
                       "AND validity <> 'superseded' FOR UPDATE", (check_request_id,)).fetchone()
    if not row or row["validity"] != "conditional":
        raise HTTPException(status_code=409, detail={"code": "NOT_CONDITIONAL", "message": "No pending conditions"})
    if row["valid_until"] <= _now():
        raise HTTPException(status_code=409, detail={"code": "RC_EXPIRED", "message": "The check has expired"})
    conn.execute("UPDATE resource_check_results SET validity = 'conditions_met', conditions_confirmed_by = ?, "
                 "conditions_confirmed_at = now() WHERE id = ?", (str(user.get("username") or ""), row["id"]))
    legacy._append_request_event(conn, check_request_id, "conditions_met", user, summary=str(note).strip()[:500])
    return {"request_id": check_request_id, "validity": "conditions_met"}


# ── reservations ─────────────────────────────────────────────────────────────

def _ipam_reserve(subnet_id: str, address: str, *, requested_by: str, expires_at: str, idempotency_key: str) -> str:
    from services.ipam_service import reserve_address
    result = reserve_address(subnet_id, address=address, purpose="business_resource_check", requested_by=requested_by,
                             expires_at=expires_at, idempotency_key=idempotency_key)
    return str(result.get("id") or result.get("address_id") or "")


def _ipam_release(address_id: str, *, released_by: str) -> None:
    from services.ipam_service import release_address
    release_address(address_id, released_by=released_by)


def request_reservations(user: dict, check_request_id: str, items: list[dict]) -> list[dict]:
    """Record holds for a check.  Automatic types call IPAM after the ledger row
    commits (persistent operation key + compensation), never inside it."""
    uid = str(user.get("id") or user.get("user_id") or "")
    created: list[dict] = []
    conn = get_db_connection()
    try:
        request = conn.execute("SELECT * FROM service_requests WHERE id = ? AND business_kind = 'resource_check' FOR UPDATE",
                               (check_request_id,)).fetchone()
        if not request:
            raise HTTPException(status_code=404, detail="Resource check not found")
        if request["workflow_state"] in {"rejected", "cancelled", "terminated"}:
            raise HTTPException(status_code=409, detail={"code": "STATE_NOT_ALLOWED", "message": "The check is closed"})
        member = conn.execute(
            "SELECT 1 FROM service_request_steps s JOIN ticket_assignment_group_members gm ON gm.group_id = s.group_id "
            "WHERE s.request_id = ? AND gm.user_id = ? AND s.action_kind = 'check' LIMIT 1", (check_request_id, uid)).fetchone()
        if not member:
            raise HTTPException(status_code=403, detail={"code": "NOT_CHECK_GROUP", "message": "Only checking groups reserve resources"})
        expires = _now() + timedelta(days=DEFAULT_VALID_DAYS)
        for item in items:
            resource_type = str(item.get("resource_type") or "").strip()[:32]
            resource_id = str(item.get("resource_id") or "").strip()[:200]
            if not resource_type or not resource_id:
                raise HTTPException(status_code=422, detail={"code": "INVALID_RESOURCE", "message": "resource_type and resource_id required"})
            mode = "automatic" if resource_type in AUTOMATIC_TYPES else "manual"
            reservation = {"id": f"brr-{uuid.uuid4().hex[:16]}", "resource_type": resource_type, "resource_id": resource_id,
                           "mode": mode, "state": "pending" if mode == "automatic" else "pending_confirmation",
                           "operation_key": f"rc:{check_request_id}:{resource_type}:{resource_id}:{uuid.uuid4().hex[:6]}"}
            try:
                conn.execute(
                    "INSERT INTO business_resource_reservations (id, tenant_id, check_request_id, resource_type, resource_id, "
                    "quantity, mode, operation_key, state, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (reservation["id"], request["tenant_id"], check_request_id, resource_type, resource_id,
                     int(item.get("quantity") or 1), mode, reservation["operation_key"], reservation["state"], expires))
            except Exception as exc:
                if "uq_business_reservation_active" in str(exc):
                    raise HTTPException(status_code=409, detail={"code": "RESOURCE_ALREADY_HELD",
                                                                 "message": f"{resource_type} {resource_id} is already held"}) from exc
                raise
            created.append(reservation)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    for reservation in created:
        if reservation["mode"] == "automatic":
            _complete_automatic(reservation, requested_by=str(user.get("username") or ""), expires_at=expires.isoformat())
    return created


def _complete_automatic(reservation: dict, *, requested_by: str, expires_at: str) -> None:
    subnet_id, _, address = reservation["resource_id"].partition("/")
    state, ref, failure = "held", None, ""
    try:
        ref = _ipam_reserve(subnet_id, address, requested_by=requested_by, expires_at=expires_at,
                            idempotency_key=reservation["operation_key"])
    except Exception as exc:  # IPAM refused or is down: record it, never pretend
        state, failure = "failed", str(exc)[:300]
    conn = get_db_connection()
    try:
        conn.execute("UPDATE business_resource_reservations SET state = ?, reservation_ref = ?, failure_reason = ?, "
                     "version = version + 1, updated_at = now() WHERE id = ? AND state = 'pending'",
                     (state, ref, failure, reservation["id"]))
        conn.commit()
    finally:
        conn.close()
    reservation.update(state=state, reservation_ref=ref, failure_reason=failure)


def release_reservations(conn, check_request_id: str, *, reason: str) -> int:
    """Release unused holds of a check inside the caller's transaction.  IPAM
    releases run afterwards via ``flush_ipam_releases``; allocated resources
    (bound to an activation) are never released here."""
    rows = conn.execute(
        "UPDATE business_resource_reservations SET state = 'released', failure_reason = ?, version = version + 1, "
        "updated_at = now() WHERE check_request_id = ? AND activation_request_id IS NULL "
        "AND state IN ('pending', 'held', 'pending_confirmation') RETURNING id",
        (reason[:300], check_request_id)).fetchall()
    return len(rows)


def expire_reservations() -> int:
    """Idempotent cleanup: unused holds past their expiry become ``expired``."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "UPDATE business_resource_reservations SET state = 'expired', version = version + 1, updated_at = now() "
            "WHERE state IN ('held', 'pending_confirmation') AND activation_request_id IS NULL "
            "AND expires_at IS NOT NULL AND expires_at <= now() RETURNING id").fetchall()
        conn.commit()
    finally:
        conn.close()
    flush_ipam_releases()
    return len(rows)


def flush_ipam_releases() -> int:
    """Release IPAM holds whose ledger rows are released/expired (compensation)."""
    conn = get_db_connection()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, reservation_ref FROM business_resource_reservations WHERE mode = 'automatic' "
            "AND state IN ('released', 'expired') AND reservation_ref IS NOT NULL AND failure_reason NOT LIKE 'ipam_released%'"
        ).fetchall()]
    finally:
        conn.close()
    done = 0
    for row in rows:
        try:
            _ipam_release(row["reservation_ref"], released_by="business_reservation_cleanup")
        except Exception:
            continue  # retried on the next run
        conn = get_db_connection()
        try:
            conn.execute("UPDATE business_resource_reservations SET failure_reason = 'ipam_released', updated_at = now() "
                         "WHERE id = ?", (row["id"],))
            conn.commit()
        finally:
            conn.close()
        done += 1
    return done


def list_reservations(conn, check_request_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, resource_type, resource_id, quantity, mode, state, expires_at, failure_reason, activation_request_id "
        "FROM business_resource_reservations WHERE check_request_id = ? ORDER BY created_at, id", (check_request_id,)).fetchall()]
