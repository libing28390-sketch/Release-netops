"""Read models for the business operations UI (lists, detail extras, templates).

Everything here is read-only and reuses the visibility rules of the workflow
engine: a request is visible to its requester, to members of any group that
owns one of its steps, and to administrators of the same tenant.  Filtering
and paging happen in SQL before rows leave the database.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import Any
from fastapi import HTTPException
from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
KINDS = {"resource_check", "activation"}
CLOSED_STATES = ("completed", "consumed", "rejected", "terminated", "cancelled")
SCOPES = {"all", "mine", "todo"}

def _uid(user: dict) -> str:
    return str(user.get("id") or user.get("user_id") or "")

def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value

def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value

def _row(row) -> dict:
    return {k: _iso(v) for k, v in dict(row).items()}

def _visibility(user: dict, params: list[Any]) -> str:
    if user.get("role") == "Administrator":
        return "TRUE"
    uid = _uid(user)
    params += [uid, uid]
    return ("(r.requester_id = ? OR EXISTS (SELECT 1 FROM service_request_steps vs "
            "JOIN ticket_assignment_group_members vgm ON vgm.group_id = vs.group_id "
            "WHERE vs.request_id = r.id AND vgm.user_id = ?))")

def list_requests(user: dict, *, kind: str = "", scope: str = "all", state: str = "", search: str = "",  page: int = 1, page_size: int = 20) -> dict:
    """Paged requests the caller may see, newest activity first.

    scope: ``mine`` = I started it; ``todo`` = its active step waits for one
    of my groups (and I am not the requester); ``all`` = everything visible.
    state: ``open`` / ``closed`` / an exact workflow state / empty.
    """
    if kind and kind not in KINDS:
        raise HTTPException(status_code=422, detail="unsupported business kind")
    if scope not in SCOPES:
        raise HTTPException(status_code=422, detail="unsupported scope")
    uid = _uid(user)
    params: list[Any] = [tenant_id_for_write(user=user)]
    clauses = ["r.tenant_id = ?", "r.business_kind <> 'legacy'"]
    if kind:
        clauses.append("r.business_kind = ?")
        params.append(kind)
    clauses.append(_visibility(user, params))
    if scope == "mine":
        clauses.append("r.requester_id = ?")
        params.append(uid)
    elif scope == "todo":
        clauses.append("r.requester_id <> ? AND cs.id IS NOT NULL AND (cs.assignee_id IS NULL OR cs.assignee_id = ?) "
                       "AND EXISTS (SELECT 1 FROM ticket_assignment_group_members tgm "
                       "WHERE tgm.group_id = cs.group_id AND tgm.user_id = ?)")
        params += [uid, uid, uid]
    marks = ", ".join("?" for _ in CLOSED_STATES)
    if state == "open":
        clauses.append(f"r.workflow_state NOT IN ({marks})")
        params += list(CLOSED_STATES)
    elif state == "closed":
        clauses.append(f"r.workflow_state IN ({marks})")
        params += list(CLOSED_STATES)
    elif state:
        clauses.append("r.workflow_state = ?")
        params.append(state[:64])
    if search.strip():
        q = f"%{search.strip()[:100]}%"
        clauses.append("(r.request_number ILIKE ? OR r.title ILIKE ? OR COALESCE(r.details_json->>'customer_name', '') ILIKE ?)")
        params += [q, q, q]
    cs_join = (
        "LEFT JOIN LATERAL (SELECT s.id, s.step_key, s.state, s.group_id, s.assignee_id, s.activated_at "
        "FROM service_request_steps s WHERE s.request_id = r.id AND s.state IN ('ready', 'in_progress') "
        "ORDER BY s.ordinal LIMIT 1) cs ON TRUE "
    )
    display_joins = (
        "LEFT JOIN ticket_assignment_groups g ON g.id = cs.group_id "
        "LEFT JOIN users au ON au.id = cs.assignee_id "
        "LEFT JOIN resource_check_results res ON res.request_id = r.id AND res.validity <> 'superseded' "
        "LEFT JOIN service_request_relations rel ON rel.child_request_id = r.id "
        "AND rel.relation_type = 'activation_from_check' AND rel.revoked_at IS NULL "
        "LEFT JOIN service_requests parent ON parent.id = rel.parent_request_id "
    )
    count_base = "FROM service_requests r " + (cs_join if scope == "todo" else "")
    row_base = "FROM service_requests r " + cs_join + display_joins
    where = " AND ".join(clauses)
    conn = get_db_connection()
    try:
        total = conn.execute(f"SELECT COUNT(*) AS n {count_base} WHERE {where}", tuple(params)).fetchone()["n"]
        rows = conn.execute(
            "SELECT r.id, r.request_number, r.title, r.business_kind, r.workflow_state, r.status, r.row_version, "
            "r.requester_username, r.created_at, r.updated_at, "
            "COALESCE(r.details_json->>'customer_name', '') AS customer_name, "
            "r.details_json->>'business_type' AS business_type, "
            "r.details_json->>'bandwidth_down_bps' AS bandwidth_down_bps, "
            "r.details_json->>'expected_activation_date' AS expected_activation_date, "
            "cs.step_key AS current_step, cs.state AS current_step_state, cs.activated_at AS current_step_since, "
            "g.name AS current_group_name, COALESCE(NULLIF(au.display_name, ''), au.username) AS assignee_name, "
            "res.decision, res.validity, res.valid_until, "
            "parent.id AS source_check_id, parent.request_number AS source_check_number "
            f"{row_base} WHERE {where} ORDER BY r.updated_at DESC, r.id DESC LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
    finally:
        conn.close()
    now = datetime.now(timezone.utc)
    items = []
    for row in rows:
        item = _row(row)
        item["check_state"] = _check_state(dict(row), now) if item["business_kind"] == "resource_check" else None
        if item.get("bandwidth_down_bps") is not None:
            try:
                item["bandwidth_down_bps"] = int(item["bandwidth_down_bps"])
            except (TypeError, ValueError):
                item["bandwidth_down_bps"] = None
        items.append(item)
    return {"items": items, "total": int(total), "page": page, "page_size": page_size}

def _check_state(row: dict, now: datetime) -> str:
    from services.resource_check_service import _usable_state
    return _usable_state({"validity": row.get("validity"), "valid_until": row.get("valid_until")}, now)

def _member(conn, group_id: str | None, user_id: str | None) -> bool:
    if not group_id or not user_id:
        return False
    return bool(conn.execute("SELECT 1 FROM ticket_assignment_group_members WHERE group_id = ? AND user_id = ? LIMIT 1",  (group_id, user_id)).fetchone())

def enrich_detail(conn, detail: dict) -> dict:
    """Add what the detail drawer shows: who, which group, opinions, timeline,
    and the linked check / activation / change orders / delivered service."""
    request_id = detail["id"]
    row = conn.execute("SELECT created_at, updated_at, requester_id, customer_id FROM service_requests WHERE id = ?",  (request_id,)).fetchone()
    steps = detail.get("steps") or []
    group_ids = sorted({s["group_id"] for s in steps if s.get("group_id")})
    user_ids = sorted({u for s in steps for u in (s.get("actor_id"), s.get("assignee_id")) if u})
    groups, users = {}, {}
    if group_ids:
        marks = ", ".join("?" for _ in group_ids)
        groups = {r["id"]: r["name"] for r in conn.execute(  f"SELECT id, name FROM ticket_assignment_groups WHERE id IN ({marks})", tuple(group_ids)).fetchall()}
    if user_ids:
        marks = ", ".join("?" for _ in user_ids)
        users = {r["id"]: (r["display_name"] or r["username"]) for r in conn.execute(
            f"SELECT id, username, display_name FROM users WHERE id IN ({marks})", tuple(user_ids)).fetchall()}
    results = {r["id"]: _json(r["result_json"], {}) for r in conn.execute(  "SELECT id, result_json FROM service_request_steps WHERE request_id = ?", (request_id,)).fetchall()}
    for step in steps:
        step["group_name"] = groups.get(step.get("group_id"), "")
        step["actor_name"] = users.get(step.get("actor_id"), "")
        step["assignee_name"] = users.get(step.get("assignee_id"), "")
        step["result"] = results.get(step["id"], {})
        for key in ("activated_at", "finished_at"):
            step[key] = _iso(step.get(key))
    active = next((s for s in steps if s.get("state") in ("ready", "in_progress")), None)
    detail["current_group_name"] = active["group_name"] if active else ""
    detail["current_assignee_name"] = active["assignee_name"] if active else ""
    detail["created_at"] = _iso(row["created_at"]) if row else None
    detail["updated_at"] = _iso(row["updated_at"]) if row else None
    detail["timeline"] = [_row(r) | {"details": _json(r["details_json"], {})} for r in conn.execute(
        "SELECT id, event_type, actor_username, summary, details_json, created_at FROM service_request_events "
        "WHERE request_id = ? ORDER BY created_at, id", (request_id,)).fetchall()]
    for event in detail["timeline"]:
        event.pop("details_json", None)
    if detail["business_kind"] == "resource_check":
        result = conn.execute(
            "SELECT revision, decision, validity, valid_until, conditions, approved_by, approved_at, "
            "conditions_confirmed_by, conditions_confirmed_at "
            "FROM resource_check_results WHERE request_id = ? AND validity <> 'superseded'", (request_id,)).fetchone()
        if result:
            check = _row(result)
            check["conditions"] = _json(result["conditions"], [])
            check["state"] = _check_state(dict(result), datetime.now(timezone.utc))
            detail["check_result"] = check
        else:
            detail["check_result"] = None
        child = conn.execute(
            "SELECT c.id, c.request_number, c.workflow_state FROM service_request_relations rel "
            "JOIN service_requests c ON c.id = rel.child_request_id WHERE rel.parent_request_id = ? "
            "AND rel.relation_type = 'activation_from_check' AND rel.revoked_at IS NULL", (request_id,)).fetchone()
        detail["activation"] = dict(child) if child else None
        viewer = detail.get("viewer_id")
        detail["can_start_activation"] = bool( row and row["requester_id"] == viewer and not child  and detail["check_result"] and detail["check_result"]["state"] == "usable")
        detail["approved_revision"] = detail["check_result"]["revision"] if detail["check_result"] else None
        approver = next((s for s in reversed(steps) if s.get("action_kind") == "approve"), None)
        detail["can_confirm_conditions"] = bool(
            detail["check_result"] and detail["check_result"]["state"] == "conditions_pending" and approver
            and row and row["requester_id"] != viewer and _member(conn, approver["group_id"], viewer))
        detail["can_reserve"] = bool(
            detail["workflow_state"] not in ("completed", "consumed", "rejected", "cancelled", "terminated")
            and row and row["requester_id"] != viewer
            and any(s.get("action_kind") == "check" and _member(conn, s["group_id"], viewer) for s in steps))
        detail["reservations"] = [_row(r) for r in conn.execute(
            "SELECT id, resource_type, resource_id, quantity, mode, state, expires_at, failure_reason "
            "FROM business_resource_reservations WHERE check_request_id = ? ORDER BY created_at, id", (request_id,)).fetchall()]
    else:
        viewer = detail.get("viewer_id")
        detail["can_link_change_order"] = bool( active and active["step_key"] == "network_config" and _member(conn, active["group_id"], viewer))
        parent = conn.execute(
            "SELECT p.id, p.request_number FROM service_request_relations rel JOIN service_requests p "
            "ON p.id = rel.parent_request_id WHERE rel.child_request_id = ? AND rel.relation_type = 'activation_from_check'",
            (request_id,)).fetchone()
        detail["source_check"] = dict(parent) if parent else None
        detail["change_orders"] = [dict(r) for r in conn.execute(
            "SELECT co.id, co.order_number, co.title, co.status FROM service_request_change_order_links l "
            "JOIN change_orders co ON co.id = l.change_order_id WHERE l.service_request_id = ? ORDER BY co.order_number",
            (request_id,)).fetchall()]
        from services.activation_service import delivered_service_for
        delivery = delivered_service_for(conn, request_id)
        if isinstance(delivery, dict) and delivery.get("service_id"):
            service = conn.execute("SELECT service_code, name FROM wan_services WHERE id = ?",  (delivery["service_id"],)).fetchone()
            if service:
                delivery.update(service_code=service["service_code"], service_name=service["name"])
        detail["delivery"] = {k: _iso(v) for k, v in delivery.items()} if isinstance(delivery, dict) else delivery
    detail.pop("viewer_id", None)
    return detail

def list_templates(user: dict) -> list[dict]:
    """Current version of every workflow template with its steps and groups."""
    tenant_id = tenant_id_for_write(user=user)
    conn = get_db_connection()
    try:
        templates = [dict(r) for r in conn.execute(
            "SELECT t.id, t.template_key, t.name, t.business_kind, t.current_version, v.id AS version_id, "
            "v.published_by, v.published_at FROM workflow_templates t "
            "LEFT JOIN workflow_template_versions v ON v.template_id = t.id AND v.version = t.current_version "
            "WHERE t.tenant_id = ? AND t.active ORDER BY t.business_kind DESC, t.template_key", (tenant_id,)).fetchall()]
        version_ids = [t["version_id"] for t in templates if t.get("version_id")]
        steps_by_version: dict[str, list[dict]] = {vid: [] for vid in version_ids}
        if version_ids:
            step_rows = conn.execute(
                "SELECT s.version_id, s.step_key, s.ordinal, s.action_kind, s.group_id, g.name AS group_name, "
                "s.required_fields_json, s.allowed_return_step, s.due_minutes, "
                "COALESCE(mc.member_count, 0) AS member_count "
                "FROM workflow_template_steps s "
                "LEFT JOIN ticket_assignment_groups g ON g.id = s.group_id "
                "LEFT JOIN ("
                "SELECT m.group_id, COUNT(*) AS member_count "
                "FROM ticket_assignment_group_members m "
                "JOIN users u ON u.id = m.user_id AND u.status = 'active' "
                "GROUP BY m.group_id"
                ") mc ON mc.group_id = s.group_id "
                "WHERE s.version_id = ANY(?) "
                "ORDER BY s.version_id, s.ordinal",
                (version_ids,),
            ).fetchall()
            for r in step_rows:
                vid = r["version_id"]
                step = _row(r) | {"required_fields": _json(r["required_fields_json"], [])}
                step.pop("required_fields_json", None)
                step.pop("version_id", None)
                steps_by_version.setdefault(vid, []).append(step)
        for template in templates:
            template["published_at"] = _iso(template.get("published_at"))
            template["steps"] = steps_by_version.get(template.get("version_id"), []) if template.get("version_id") else []
    finally:
        conn.close()
    return templates

def list_groups(user: dict) -> list[dict]:
    """Assignment groups of the tenant with active member counts (template editor)."""
    tenant_id = tenant_id_for_write(user=user)
    conn = get_db_connection()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT g.id, g.name, g.description, "
            "(SELECT COUNT(*) FROM ticket_assignment_group_members m JOIN users u ON u.id = m.user_id "
            "WHERE m.group_id = g.id AND u.status = 'active') AS member_count "
            "FROM ticket_assignment_groups g WHERE g.tenant_id = ? ORDER BY g.name, g.id", (tenant_id,)).fetchall()]
    finally:
        conn.close()

def workbench_summary(user: dict, *, include_services: bool) -> dict:
    """Counts for the workbench cards; only what the caller may see."""
    uid = _uid(user)
    tenant_id = tenant_id_for_write(user=user)
    marks = ", ".join("?" for _ in CLOSED_STATES)
    conn = get_db_connection()
    try:
        pending = conn.execute(
            "SELECT COUNT(DISTINCT r.id) AS n FROM service_requests r "
            "JOIN LATERAL (SELECT s.id, s.group_id, s.assignee_id "
            "FROM service_request_steps s WHERE s.request_id = r.id AND s.state IN ('ready', 'in_progress') "
            "ORDER BY s.ordinal LIMIT 1) cs ON TRUE "
            "JOIN ticket_assignment_group_members gm ON gm.group_id = cs.group_id AND gm.user_id = ? "
            f"WHERE r.tenant_id = ? AND r.business_kind <> 'legacy' AND r.workflow_state NOT IN ({marks}) "
            "AND r.requester_id <> ? AND (cs.assignee_id IS NULL OR cs.assignee_id = ?)",
            tuple([uid, tenant_id] + list(CLOSED_STATES) + [uid, uid]),
        ).fetchone()["n"]
        params: list[Any] = [tenant_id]
        visible = _visibility(user, params)
        counts = {r["business_kind"]: int(r["n"]) for r in conn.execute(
            f"SELECT r.business_kind, COUNT(*) AS n FROM service_requests r WHERE r.tenant_id = ? AND {visible} "
            f"AND r.business_kind IN ('resource_check', 'activation') AND r.workflow_state NOT IN ({marks}) "
            "GROUP BY r.business_kind", tuple(params + list(CLOSED_STATES))).fetchall()}
        service_ids: list[str] = []
        if include_services:
            service_ids = [r["id"] for r in conn.execute(
                "SELECT s.id FROM wan_services s JOIN wan_service_sales_assignments a ON a.tenant_id = s.tenant_id "
                "AND a.service_id = s.id AND a.revoked_at IS NULL WHERE a.sales_user_id = ? AND s.tenant_id = ? "
                "ORDER BY s.id LIMIT 1000", (uid, tenant_id)).fetchall()]
    finally:
        conn.close()
    summary = {"pending_for_me": int(pending), "open_checks": counts.get("resource_check", 0),
               "open_activations": counts.get("activation", 0), "my_services": None, "abnormal_services": None}
    if include_services:
        from services.wan_service_path_projection import monitoring_status_for
        status = monitoring_status_for(service_ids)
        summary["my_services"] = len(service_ids)
        summary["abnormal_services"] = sum(1 for v in status.values()  if v.get("monitoring_status") in ("down", "degraded", "stale"))
    return summary

def update_customer(user: dict, customer_id: str, *, name: str, contact_name: str, contact_phone: str,  status: str) -> dict:
    from services.audit_service import log_audit_event
    tenant_id = tenant_id_for_write(user=user)
    if status not in ("active", "inactive"):
        raise HTTPException(status_code=422, detail="unsupported status")
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT id FROM business_customers WHERE id = ? AND tenant_id = ? FOR UPDATE",  (customer_id, tenant_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Customer not found")
        clean_name = name.strip()[:200]
        if not clean_name:
            raise HTTPException(status_code=422, detail="Customer name cannot be blank")
        conn.execute(
            "UPDATE business_customers SET name = ?, contact_name = ?, contact_phone = ?, status = ?, updated_at = now() "
            "WHERE id = ?", (clean_name, contact_name.strip()[:100], contact_phone.strip()[:32], status, customer_id))
        log_audit_event(event_type="CUSTOMER_UPDATE", category="business", severity="low", status="success",
                        summary=f"Updated customer {clean_name}", actor_id=_uid(user),
                        actor_username=user.get("username"), actor_role=user.get("role"), target_type="customer",
                        target_id=customer_id, target_name=clean_name, tenant_id=tenant_id, conn=conn)
        conn.commit()
        updated = conn.execute("SELECT id, customer_code, name, status, contact_name, contact_phone FROM business_customers "  "WHERE id = ?", (customer_id,)).fetchone()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return dict(updated)

def list_evidence_sources(user: dict, service_id: str) -> list[dict]:
    tenant_id = tenant_id_for_write(user=user)
    conn = get_db_connection()
    try:
        return [_row(r) for r in conn.execute(
            "SELECT es.id, es.source_kind, es.source_ref, es.path_scope, es.direction, es.freshness_window_sec, "
            "es.enabled, es.approved_by, es.approved_at, es.watermark, "
            "(es.configuration_version = s.configuration_version) AS current "
            "FROM wan_service_evidence_sources es JOIN wan_services s ON s.tenant_id = es.tenant_id AND s.id = es.service_id "
            "WHERE es.tenant_id = ? AND es.service_id = ? ORDER BY es.approved_at DESC, es.id",
            (tenant_id, service_id)).fetchall()]
    finally:
        conn.close()
