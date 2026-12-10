"""Template-driven linear workflow for business service requests (PR06).

The step rows (``service_request_steps``) are the single source of truth for a
business request; ``service_requests.status`` is a compatibility projection
written in the same transaction (task book 2.3).  Legacy service requests are
untouched and keep their original state machine.

Order of checks for every action (task book 2.2): session → profile → object
visibility (404) → expected_version (409) → step group / assignee /
separation of duties (403) → form evidence (422) → business preconditions.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from core.tenant_policy import tenant_id_for_write
from services.audit_service import log_audit_event
from services import service_request_service as legacy

BUSINESS_TZ = ZoneInfo("Asia/Shanghai")
NUMBER_PREFIX = {"resource_check": "RC", "activation": "ACT"}
ACTION_KINDS = {"check", "approve", "execute", "accept", "archive", "publish"}
ACTIVE_STATES = ("ready", "in_progress")

# workflow_state -> service_requests.status (single source, task book 2.3)
_TERMINAL_STATUS = {
    "submitted": "submitted", "returned": "waiting_external", "blocked": "waiting_external",
    "completed": "completed", "consumed": "completed", "rejected": "rejected", "terminated": "rejected", "cancelled": "cancelled",
}
_STEP_KIND_STATUS = {"approve": "pending_approval", "accept": "pending_confirmation"}


# Business layers (resource checks, activations) react to the end of a flow
# inside the same transaction.  hook(conn, user, request, last_step_result)
_COMPLETION_HOOKS: dict[str, Callable] = {}
# hook(conn, user, request, final_state) for rejected / terminated / cancelled
_CLOSE_HOOKS: dict[str, Callable] = {}
# validator(details) -> normalized details, used when a returned request is resubmitted
_DETAIL_VALIDATORS: dict[str, Callable] = {}


# guard(conn, user, request, step, result) runs before a step may pass; it
# raises HTTPException when business preconditions (change orders, evidence)
# are not met.
_STEP_GUARDS: dict[str, Callable] = {}


def register_step_guard(business_kind: str, guard: Callable) -> None:
    _STEP_GUARDS[business_kind] = guard


def register_completion_hook(business_kind: str, hook: Callable) -> None:
    _COMPLETION_HOOKS[business_kind] = hook


def register_close_hook(business_kind: str, hook: Callable) -> None:
    _CLOSE_HOOKS[business_kind] = hook


def register_detail_validator(business_kind: str, validator: Callable) -> None:
    _DETAIL_VALIDATORS[business_kind] = validator


def _run_close_hook(conn, user: dict, request: dict, final_state: str) -> None:
    hook = _CLOSE_HOOKS.get(request["business_kind"])
    if hook:
        hook(conn, user, request, final_state)


def status_for(workflow_state: str, active_action_kind: str | None = None) -> str:
    if workflow_state in _TERMINAL_STATUS:
        return _TERMINAL_STATUS[workflow_state]
    return _STEP_KIND_STATUS.get(active_action_kind or "", "in_progress")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _actor_id(user: dict) -> str:
    return str(user.get("id") or user.get("user_id") or "")


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True, default=str)


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _dict(row) -> dict | None:
    return dict(row) if row else None


# ── numbering ────────────────────────────────────────────────────────────────

def next_business_number(conn, business_kind: str, *, now: datetime | None = None) -> str:
    """RC/ACT-YYYYMMDD-NNNNNN on the Beijing business date; global counter so
    request_number (globally unique) never collides between tenants."""
    prefix = NUMBER_PREFIX[business_kind]
    business_date = (now or _now()).astimezone(BUSINESS_TZ).date()
    row = conn.execute(
        "INSERT INTO business_number_counters (number_scope, kind, business_date, last_value) VALUES ('global', ?, ?, 1) "
        "ON CONFLICT (number_scope, kind, business_date) "
        "DO UPDATE SET last_value = business_number_counters.last_value + 1 RETURNING last_value",
        (prefix, business_date),
    ).fetchone()
    return f"{prefix}-{business_date:%Y%m%d}-{int(row['last_value']):06d}"


# ── idempotency ──────────────────────────────────────────────────────────────

def _idempotent(conn, user: dict, operation: str, key: str | None, payload: Any, run: Callable[[], dict]) -> dict:
    if not key:
        return run()
    key = str(key)[:128]
    tenant_id = tenant_id_for_write(user=user)
    payload_hash = _hash(payload)
    existing = _dict(conn.execute(
        "SELECT payload_hash, response_json FROM business_request_idempotency "
        "WHERE tenant_id = ? AND actor_id = ? AND operation = ? AND idem_key = ? FOR UPDATE",
        (tenant_id, _actor_id(user), operation, key),
    ).fetchone())
    if existing:
        if existing["payload_hash"] != payload_hash:
            raise HTTPException(status_code=409, detail={"code": "IDEMPOTENCY_KEY_REUSED",
                                                         "message": "This Idempotency-Key was used with different content"})
        response = existing["response_json"]
        return json.loads(response) if isinstance(response, str) else response
    result = run()
    conn.execute(
        "INSERT INTO business_request_idempotency (tenant_id, actor_id, operation, idem_key, payload_hash, response_json) "
        "VALUES (?, ?, ?, ?, ?, CAST(? AS jsonb))",
        (tenant_id, _actor_id(user), operation, key, payload_hash, _json(result)),
    )
    return result


# ── templates ────────────────────────────────────────────────────────────────

def publish_template(
    conn, actor: dict, *, template_key: str, name: str, business_kind: str,
    steps: list[dict], form_schema: dict | None = None,
) -> dict:
    """Publish a new immutable version.  Existing requests keep their version."""
    if business_kind not in NUMBER_PREFIX:
        raise HTTPException(status_code=422, detail="unsupported business kind")
    tenant_id = tenant_id_for_write(user=actor)
    _validate_steps(conn, tenant_id, steps)
    template = _dict(conn.execute(
        "SELECT * FROM workflow_templates WHERE tenant_id = ? AND template_key = ? FOR UPDATE", (tenant_id, template_key)
    ).fetchone())
    actor_name = str(actor.get("username") or "")
    if not template:
        catalog_id = f"cat-wf-{uuid.uuid4().hex[:12]}"
        # Hidden catalog item: business requests reference it but it is never
        # offered in the ordinary service catalog (active = FALSE).
        conn.execute(
            "INSERT INTO service_catalog_items (id, tenant_id, item_key, name, description, current_version, active, "
            "created_by_username) VALUES (?, ?, ?, ?, 'business workflow', 0, FALSE, ?)",
            (catalog_id, tenant_id, f"workflow:{template_key}", name, actor_name),
        )
        template = {"id": f"wft-{uuid.uuid4().hex[:12]}", "catalog_item_id": catalog_id, "current_version": 0}
        conn.execute(
            "INSERT INTO workflow_templates (id, tenant_id, template_key, name, business_kind, catalog_item_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (template["id"], tenant_id, template_key, name, business_kind, catalog_id),
        )
    version = int(template["current_version"]) + 1
    catalog_version_id = f"catv-wf-{uuid.uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO service_catalog_versions (id, catalog_item_id, version, request_schema_json, requires_approval, "
        "published_by_username) VALUES (?, ?, ?, CAST(? AS jsonb), FALSE, ?)",
        (catalog_version_id, template["catalog_item_id"], version, _json(form_schema or {"fields": []}), actor_name),
    )
    conn.execute("UPDATE service_catalog_items SET current_version = ? WHERE id = ?", (version, template["catalog_item_id"]))
    version_id = f"wfv-{uuid.uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO workflow_template_versions (id, template_id, version, catalog_version_id, form_schema_json, published_by) "
        "VALUES (?, ?, ?, ?, CAST(? AS jsonb), ?)",
        (version_id, template["id"], version, catalog_version_id, _json(form_schema or {"fields": []}), actor_name),
    )
    for step in steps:
        conn.execute(
            "INSERT INTO workflow_template_steps (id, version_id, step_key, ordinal, action_kind, group_id, "
            "required_fields_json, allowed_return_step, due_minutes) VALUES (?, ?, ?, ?, ?, ?, CAST(? AS jsonb), ?, ?)",
            (f"wfs-{uuid.uuid4().hex[:12]}", version_id, step["step_key"], int(step["ordinal"]), step["action_kind"],
             step["group_id"], _json(list(step.get("required_fields") or [])), step.get("allowed_return_step"),
             step.get("due_minutes")),
        )
    conn.execute("UPDATE workflow_templates SET current_version = ?, name = ? WHERE id = ?", (version, name, template["id"]))
    return {"template_id": template["id"], "version_id": version_id, "version": version}


def _validate_steps(conn, tenant_id: str, steps: list[dict]) -> None:
    if not steps:
        raise HTTPException(status_code=422, detail={"code": "TEMPLATE_EMPTY", "message": "a template needs at least one step"})
    keys = [str(s.get("step_key") or "") for s in steps]
    if len(set(keys)) != len(keys) or not all(keys):
        raise HTTPException(status_code=422, detail={"code": "TEMPLATE_STEP_KEYS", "message": "step keys must be unique"})
    ordinals = sorted(int(s.get("ordinal") or 0) for s in steps)
    if ordinals != list(range(1, len(steps) + 1)):
        raise HTTPException(status_code=422, detail={"code": "TEMPLATE_ORDER", "message": "ordinals must be 1..n"})
    by_key = {s["step_key"]: int(s["ordinal"]) for s in steps}
    for step in steps:
        if step.get("action_kind") not in ACTION_KINDS:
            raise HTTPException(status_code=422, detail={"code": "TEMPLATE_ACTION_KIND", "message": "unsupported action kind"})
        back = step.get("allowed_return_step")
        if back and (back not in by_key or by_key[back] >= int(step["ordinal"])):
            raise HTTPException(status_code=422, detail={"code": "TEMPLATE_RETURN_PATH",
                                                         "message": "a step may only return to an earlier step"})
        group = conn.execute("SELECT id FROM ticket_assignment_groups WHERE id = ? AND tenant_id = ?",
                             (step.get("group_id"), tenant_id)).fetchone()
        if not group or not legacy._group_members(conn, step["group_id"]):
            raise HTTPException(status_code=422, detail={"code": "TEMPLATE_GROUP",
                                                         "message": f"step {step['step_key']} needs a same-tenant group with active members"})


def _template_steps(conn, version_id: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT step_key, ordinal, action_kind, group_id, required_fields_json, allowed_return_step "
        "FROM workflow_template_steps WHERE version_id = ? ORDER BY ordinal", (version_id,)).fetchall()]


# ── requests ─────────────────────────────────────────────────────────────────

def create_business_request(
    conn, user: dict, *, template_key: str, title: str, details: dict,
    customer_id: str | None = None, idempotency_key: str | None = None,
) -> dict:
    payload = {"template_key": template_key, "title": title, "details": details, "customer_id": customer_id}
    return _idempotent(conn, user, f"create:{template_key}", idempotency_key, payload,
                       lambda: _create(conn, user, template_key=template_key, title=title, details=details,
                                       customer_id=customer_id))


def _create(conn, user: dict, *, template_key: str, title: str, details: dict, customer_id: str | None) -> dict:
    if not str(title or "").strip():
        raise HTTPException(status_code=422, detail={"code": "TITLE_REQUIRED", "message": "title is required"})
    tenant_id = tenant_id_for_write(user=user)
    template = _dict(conn.execute(
        "SELECT t.*, v.id AS version_id, v.catalog_version_id FROM workflow_templates t "
        "JOIN workflow_template_versions v ON v.template_id = t.id AND v.version = t.current_version "
        "WHERE t.tenant_id = ? AND t.template_key = ? AND t.active AND v.state = 'published'",
        (tenant_id, template_key),
    ).fetchone())
    if not template:
        raise HTTPException(status_code=404, detail="Business template not found")
    steps = _template_steps(conn, template["version_id"])
    request_id = str(uuid.uuid4())
    number = next_business_number(conn, template["business_kind"])
    now = _now()
    first = steps[0]
    snapshot = {"template_key": template_key, "template_version_id": template["version_id"],
                "steps": [{k: s[k] for k in ("step_key", "ordinal", "action_kind", "group_id")} for s in steps]}
    conn.execute(
        "INSERT INTO service_requests (id, request_number, catalog_item_id, catalog_version_id, tenant_id, title, status, "
        "requester_id, requester_username, assignment_group_id, details_json, catalog_snapshot_json, created_at, updated_at, "
        "business_kind, workflow_version_id, workflow_state, row_version, customer_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CAST(? AS jsonb), CAST(? AS jsonb), ?, ?, ?, ?, ?, 1, ?)",
        (request_id, number, template["catalog_item_id"], template["catalog_version_id"], tenant_id, title.strip()[:200],
         status_for(first["step_key"], first["action_kind"]), _actor_id(user), str(user.get("username") or ""),
         first["group_id"], _json(details or {}), _json(snapshot), now, now, template["business_kind"],
         template["version_id"], first["step_key"], customer_id),
    )
    _activate(conn, user, request_id, tenant_id, first, attempt=1, now=now)
    legacy._append_request_event(conn, request_id, "submitted", user, summary="业务申请已提交",
                                 details={"template_version_id": template["version_id"]})
    return {"id": request_id, "request_number": number, "current_step": first["step_key"], "row_version": 1}


def _activate(conn, user: dict, request_id: str, tenant_id: str, step: dict, *, attempt: int, now: datetime) -> None:
    conn.execute(
        "INSERT INTO service_request_steps (id, tenant_id, request_id, step_key, ordinal, action_kind, attempt, state, "
        "group_id, activated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)",
        (f"srs-{uuid.uuid4().hex[:16]}", tenant_id, request_id, step["step_key"], int(step["ordinal"]),
         step["action_kind"], attempt, step["group_id"], now),
    )
    legacy._enqueue_group_notification(
        conn, source_type="service_request", source_id=request_id, tenant_id=tenant_id, group_id=step["group_id"],
        event_key=f"service_request:{request_id}:{step['step_key']}:{attempt}:activated",
        title="业务工单待处理", message=f"步骤 {step['step_key']} 等待处理",
    )


def _lock_request(conn, request_id: str) -> dict:
    row = _dict(conn.execute("SELECT * FROM service_requests WHERE id = ? FOR UPDATE", (request_id,)).fetchone())
    if not row or row.get("business_kind") == "legacy":
        raise HTTPException(status_code=404, detail="Business request not found")
    return row


def _visible(conn, user: dict, request: dict) -> bool:
    uid = _actor_id(user)
    if request["requester_id"] == uid or user.get("role") == "Administrator":
        return True
    return bool(conn.execute(
        "SELECT 1 FROM service_request_steps s JOIN ticket_assignment_group_members gm ON gm.group_id = s.group_id "
        "WHERE s.request_id = ? AND gm.user_id = ? LIMIT 1", (request["id"], uid)).fetchone())


def _check_version(request: dict, expected_version: int | None) -> None:
    if expected_version is None or int(expected_version) != int(request["row_version"]):
        raise HTTPException(status_code=409, detail={"code": "VERSION_CONFLICT",
                                                     "message": "The request changed; reload and try again",
                                                     "row_version": int(request["row_version"])})


def _active_step(conn, request_id: str) -> dict | None:
    return _dict(conn.execute(
        "SELECT * FROM service_request_steps WHERE request_id = ? AND state IN ('ready', 'in_progress') FOR UPDATE",
        (request_id,)).fetchone())


def _write_state(conn, request: dict, workflow_state: str, *, active_kind: str | None, group_id: str | None,
                 now: datetime) -> None:
    conn.execute(
        "UPDATE service_requests SET workflow_state = ?, status = ?, assignment_group_id = COALESCE(?, assignment_group_id), "
        "row_version = row_version + 1, updated_at = ?, completed_at = CASE WHEN ? IN ('completed') THEN ? ELSE completed_at END "
        "WHERE id = ?",
        (workflow_state, status_for(workflow_state, active_kind), group_id, now, workflow_state, now, request["id"]),
    )


def perform_step_action(
    conn, user: dict, request_id: str, *, action: str, expected_version: int | None, reason: str = "",
    result: dict | None = None, evidence_ids: list[str] | None = None, idempotency_key: str | None = None,
) -> dict:
    payload = {"request_id": request_id, "action": action, "expected_version": expected_version, "reason": reason,
               "result": result, "evidence_ids": evidence_ids}
    return _idempotent(conn, user, f"action:{request_id}", idempotency_key, payload,
                       lambda: _act(conn, user, request_id, action=action, expected_version=expected_version,
                                    reason=reason, result=result or {}, evidence_ids=evidence_ids or []))


def _act(conn, user: dict, request_id: str, *, action: str, expected_version: int | None, reason: str,
         result: dict, evidence_ids: list[str]) -> dict:
    request = _lock_request(conn, request_id)
    if not _visible(conn, user, request):
        raise HTTPException(status_code=404, detail="Business request not found")
    _check_version(request, expected_version)
    uid = _actor_id(user)
    now = _now()
    steps = _template_steps(conn, request["workflow_version_id"])
    by_key = {s["step_key"]: s for s in steps}
    reason = str(reason or "").strip()[:1000]

    if action in {"withdraw", "resubmit"}:
        if request["requester_id"] != uid:
            raise HTTPException(status_code=403, detail="Only the requester can do this")
        return _requester_action(conn, user, request, action, steps, reason, now, result)

    step = _active_step(conn, request_id)
    if not step:
        raise HTTPException(status_code=409, detail={"code": "NO_ACTIVE_STEP", "message": "No step is waiting for action"})
    if action not in {"claim", "pass", "reject", "return"}:
        raise HTTPException(status_code=422, detail="unsupported action")
    if request["requester_id"] == uid:
        raise HTTPException(status_code=403, detail={"code": "SELF_APPROVAL", "message": "You cannot process your own request"})
    if not legacy._is_group_member(conn, step["group_id"], uid):
        raise HTTPException(status_code=403, detail={"code": "NOT_STEP_GROUP", "message": "Not a member of the current step group"})
    if step["assignee_id"] and step["assignee_id"] != uid:
        raise HTTPException(status_code=403, detail={"code": "ASSIGNED_TO_OTHER", "message": "This step is claimed by someone else"})

    template_step = by_key[step["step_key"]]
    if action == "claim":
        conn.execute("UPDATE service_request_steps SET state = 'in_progress', assignee_id = ?, started_at = ?, "
                     "row_version = row_version + 1 WHERE id = ?", (uid, now, step["id"]))
        _write_state(conn, request, step["step_key"], active_kind=step["action_kind"], group_id=step["group_id"], now=now)
        return _done(conn, user, request_id, "step_claimed", step, reason)

    if action in {"reject", "return"} and not reason:
        raise HTTPException(status_code=422, detail={"code": "REASON_REQUIRED", "message": "reason is required"})

    if action == "pass":
        required = template_step["required_fields_json"]
        required = json.loads(required) if isinstance(required, str) else (required or [])
        missing = [f for f in required if result.get(f) in (None, "", [], {})]
        if missing:
            raise HTTPException(status_code=422, detail={"code": "EVIDENCE_REQUIRED", "message": "required fields missing",
                                                         "field_errors": {f: "required" for f in missing}})
        if step["action_kind"] in {"execute", "accept"}:
            other = "accept" if step["action_kind"] == "execute" else "execute"
            if conn.execute("SELECT 1 FROM service_request_steps WHERE request_id = ? AND action_kind = ? "
                            "AND state = 'passed' AND actor_id = ?", (request_id, other, uid)).fetchone():
                raise HTTPException(status_code=403, detail={"code": "SEPARATION_OF_DUTIES",
                                                             "message": "The implementer cannot also accept the work"})
        guard = _STEP_GUARDS.get(request["business_kind"])
        if guard:
            guard(conn, user, request, step, result)
        _finish(conn, step, "passed", uid, reason, result, evidence_ids, now)
        following = [s for s in steps if int(s["ordinal"]) > int(step["ordinal"])]
        if following:
            nxt = following[0]
            attempt = _next_attempt(conn, request_id, nxt["step_key"])
            _activate(conn, user, request_id, request["tenant_id"], nxt, attempt=attempt, now=now)
            _write_state(conn, request, nxt["step_key"], active_kind=nxt["action_kind"], group_id=nxt["group_id"], now=now)
        else:
            hook = _COMPLETION_HOOKS.get(request["business_kind"])
            if hook:
                hook(conn, user, request, result)
            _write_state(conn, request, "completed", active_kind=None, group_id=None, now=now)
        return _done(conn, user, request_id, "step_passed", step, reason)

    if action == "reject":
        _finish(conn, step, "rejected", uid, reason, result, evidence_ids, now)
        final = "rejected" if request["business_kind"] == "resource_check" else "terminated"
        _run_close_hook(conn, user, request, final)
        _write_state(conn, request, final, active_kind=None, group_id=None, now=now)
        return _done(conn, user, request_id, "step_rejected", step, reason)

    # return: to the template's allowed earlier step, otherwise to the requester
    _finish(conn, step, "returned", uid, reason, result, evidence_ids, now)
    back = template_step.get("allowed_return_step")
    if back:
        target = by_key[back]
        _invalidate_from(conn, request_id, int(target["ordinal"]))
        _activate(conn, user, request_id, request["tenant_id"], target,
                  attempt=_next_attempt(conn, request_id, back), now=now)
        _write_state(conn, request, back, active_kind=target["action_kind"], group_id=target["group_id"], now=now)
    else:
        _write_state(conn, request, "returned", active_kind=None, group_id=None, now=now)
    return _done(conn, user, request_id, "step_returned", step, reason)


def _requester_action(conn, user: dict, request: dict, action: str, steps: list[dict], reason: str, now: datetime,
                      result: dict | None = None) -> dict:
    state = request["workflow_state"]
    if action == "withdraw":
        if state in {"completed", "consumed", "rejected", "terminated", "cancelled"}:
            raise HTTPException(status_code=409, detail={"code": "STATE_NOT_ALLOWED", "message": "Request is already closed"})
        if request["business_kind"] == "activation" and _passed_kind(conn, request["id"], "execute"):
            raise HTTPException(status_code=409, detail={"code": "WORK_STARTED",
                                                         "message": "Work has started; cancellation needs engineering rollback"})
        step = _active_step(conn, request["id"])
        if step:
            _finish(conn, step, "cancelled", _actor_id(user), reason, {}, [], now)
        _run_close_hook(conn, user, request, "cancelled")
        _write_state(conn, request, "cancelled", active_kind=None, group_id=None, now=now)
        return _done(conn, user, request["id"], "withdrawn", None, reason)
    # resubmit after a return to the requester: every check starts again
    if state != "returned":
        raise HTTPException(status_code=409, detail={"code": "STATE_NOT_ALLOWED", "message": "Only returned requests can be resubmitted"})
    corrected = (result or {}).get("details")
    if isinstance(corrected, dict):
        validator = _DETAIL_VALIDATORS.get(request["business_kind"])
        corrected = validator(corrected) if validator else corrected
        conn.execute("UPDATE service_requests SET details_json = CAST(? AS jsonb) WHERE id = ?",
                     (_json(corrected), request["id"]))
    _invalidate_from(conn, request["id"], 1)
    first = steps[0]
    _activate(conn, user, request["id"], request["tenant_id"], first,
              attempt=_next_attempt(conn, request["id"], first["step_key"]), now=now)
    _write_state(conn, request, first["step_key"], active_kind=first["action_kind"], group_id=first["group_id"], now=now)
    return _done(conn, user, request["id"], "resubmitted", None, reason)


def _passed_kind(conn, request_id: str, kind: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM service_request_steps WHERE request_id = ? AND action_kind = ? AND state = 'passed'",
                             (request_id, kind)).fetchone())


def _finish(conn, step: dict, state: str, uid: str, reason: str, result: dict, evidence_ids: list[str], now: datetime) -> None:
    conn.execute(
        "UPDATE service_request_steps SET state = ?, actor_id = ?, assignee_id = COALESCE(assignee_id, ?), finished_at = ?, "
        "reason = ?, result_json = CAST(? AS jsonb), evidence_refs = CAST(? AS jsonb), row_version = row_version + 1 "
        "WHERE id = ?",
        (state, uid, uid, now, reason, _json(result), _json(list(evidence_ids)), step["id"]),
    )


def _invalidate_from(conn, request_id: str, ordinal: int) -> None:
    """Earlier signatures stay; passed results from this step on no longer count."""
    conn.execute("UPDATE service_request_steps SET state = 'invalidated', row_version = row_version + 1 "
                 "WHERE request_id = ? AND ordinal >= ? AND state = 'passed'", (request_id, ordinal))


def _next_attempt(conn, request_id: str, step_key: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(attempt), 0) + 1 AS n FROM service_request_steps WHERE request_id = ? AND step_key = ?",
                       (request_id, step_key)).fetchone()
    return int(row["n"])


def _done(conn, user: dict, request_id: str, event: str, step: dict | None, reason: str) -> dict:
    legacy._append_request_event(conn, request_id, event, user, summary=reason or event,
                                 details={"step_key": step["step_key"], "attempt": step["attempt"]} if step else {})
    request = _dict(conn.execute("SELECT id, request_number, workflow_state, status, row_version, tenant_id "
                                 "FROM service_requests WHERE id = ?", (request_id,)).fetchone())
    log_audit_event(event_type=f"BUSINESS_REQUEST_{event.upper()}", category="business", severity="low", status="success",
                    summary=f"{request['request_number']}: {event}", actor_id=_actor_id(user),
                    actor_username=user.get("username"), actor_role=user.get("role"), target_type="service_request",
                    target_id=request_id, target_name=request["request_number"], tenant_id=request["tenant_id"],
                    details={"reason": reason[:200]}, conn=conn)
    return {k: request[k] for k in ("id", "request_number", "workflow_state", "status", "row_version")}


def workbench(conn, user: dict, *, limit: int = 50) -> dict:
    """My pending steps (by group membership) and my own open requests.
    Counts are only for what the caller may see."""
    uid = _actor_id(user)
    pending = [dict(r) for r in conn.execute(
        "SELECT r.id, r.request_number, r.title, r.business_kind, r.workflow_state, r.row_version, s.step_key, "
        "s.state AS step_state, s.assignee_id, s.activated_at FROM service_request_steps s "
        "JOIN service_requests r ON r.id = s.request_id "
        "JOIN ticket_assignment_group_members gm ON gm.group_id = s.group_id AND gm.user_id = ? "
        "WHERE s.state IN ('ready', 'in_progress') AND r.requester_id <> ? AND (s.assignee_id IS NULL OR s.assignee_id = ?) "
        "ORDER BY s.activated_at LIMIT ?", (uid, uid, uid, limit)).fetchall()]
    mine = [dict(r) for r in conn.execute(
        "SELECT id, request_number, title, business_kind, workflow_state, status, row_version, updated_at "
        "FROM service_requests WHERE requester_id = ? AND business_kind <> 'legacy' "
        "ORDER BY updated_at DESC LIMIT ?", (uid, limit)).fetchall()]
    return {"pending": pending, "mine": mine}


def request_detail(conn, user: dict, request_id: str) -> dict:
    row = _dict(conn.execute("SELECT * FROM service_requests WHERE id = ?", (request_id,)).fetchone())
    if not row or row.get("business_kind") == "legacy" or not _visible(conn, user, row):
        raise HTTPException(status_code=404, detail="Business request not found")
    steps = [dict(r) for r in conn.execute(
        "SELECT id, step_key, ordinal, action_kind, attempt, state, group_id, assignee_id, actor_id, activated_at, "
        "finished_at, reason FROM service_request_steps WHERE request_id = ? ORDER BY ordinal, attempt", (request_id,)).fetchall()]
    uid = _actor_id(user)
    active = next((s for s in steps if s["state"] in ACTIVE_STATES), None)
    allowed: list[str] = []
    if row["requester_id"] == uid:
        if row["workflow_state"] not in {"completed", "consumed", "rejected", "terminated", "cancelled"}:
            allowed.append("withdraw")
        if row["workflow_state"] == "returned":
            allowed.append("resubmit")
    elif active and legacy._is_group_member(conn, active["group_id"], uid) and active["assignee_id"] in (None, uid):
        allowed += (["claim"] if active["state"] == "ready" else []) + ["pass", "return", "reject"]
    details = row["details_json"]
    return {
        "id": row["id"], "request_number": row["request_number"], "business_kind": row["business_kind"],
        "title": row["title"], "status": row["status"], "workflow_state": row["workflow_state"],
        "row_version": row["row_version"], "requester_username": row["requester_username"],
        "details": json.loads(details) if isinstance(details, str) else details,
        "steps": steps, "current_step": active["step_key"] if active else None, "allowed_actions": allowed,
        "required_fields": _required_fields(conn, row["workflow_version_id"], active["step_key"]) if active else [],
    }


def _required_fields(conn, version_id: str, step_key: str) -> list[str]:
    row = conn.execute("SELECT required_fields_json FROM workflow_template_steps WHERE version_id = ? AND step_key = ?",
                       (version_id, step_key)).fetchone()
    value = row["required_fields_json"] if row else []
    return list(json.loads(value) if isinstance(value, str) else (value or []))
