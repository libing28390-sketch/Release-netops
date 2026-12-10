"""Activation (ACT) requests and publishing the delivered service (PR08/PR09).

Creation: only from a usable resource check, by its requester, one active
activation per check, the approved fields are copied and locked.

Steps come from the published "activation" template.  Business guards:
* the network configuration step needs every linked change order completed
  (an unrelated or failed change never counts), or an explicit "no device
  change" declaration with manual evidence;
* acceptance needs a test report reference.

Publishing (the completion hook of the last step) runs in the same database
transaction: service row, sales ownership, reservations → allocated, delivery
link, RC consumed, audit, notification.  Monitoring starts as
``not_configured``; it is never faked.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException

from core.tenant_policy import tenant_id_for_write
from services import resource_check_service as checks
from services import service_request_service as legacy
from services import workflow_service as wf
from services.audit_service import log_audit_event

SERVICE_TYPE = {"mpls_l3vpn": "l3vpn", "l2vpn": "l2vpn", "sdwan": "sdwan_overlay", "cloud_private": "cloud_private",
                "internet": "other", "other": "other"}
LOCKED_FIELDS = ("business_type", "customer_id", "customer_name", "endpoint_a", "endpoint_z",
                 "bandwidth_down_bps", "bandwidth_up_bps")


def _uid(user: dict) -> str:
    return str(user.get("id") or user.get("user_id") or "")


def _jsonish(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


# ── creation ─────────────────────────────────────────────────────────────────

def create_activation(
    conn, user: dict, check_request_id: str, *, approved_revision: int, commercial: dict | None = None,
    idempotency_key: str | None = None,
) -> dict:
    payload = {"check": check_request_id, "revision": approved_revision, "commercial": commercial or {}}
    return wf._idempotent(conn, user, f"activation:{check_request_id}", idempotency_key, payload,
                          lambda: _create(conn, user, check_request_id, approved_revision, commercial or {}))


def _create(conn, user: dict, check_request_id: str, approved_revision: int, commercial: dict) -> dict:
    check = conn.execute("SELECT * FROM service_requests WHERE id = ? AND business_kind = 'resource_check' FOR UPDATE",
                         (check_request_id,)).fetchone()
    if not check or check["requester_id"] != _uid(user):
        # first phase: only the original requester may start the activation
        raise HTTPException(status_code=404, detail="Resource check not found")
    if check["workflow_state"] != "completed":
        raise HTTPException(status_code=409, detail={"code": "RC_NOT_APPROVED", "message": "The check is not approved"})
    result = checks.effective_result(conn, check_request_id, lock=True)
    if int(result["revision"]) != int(approved_revision):
        raise HTTPException(status_code=409, detail={"code": "RC_REVISION_CHANGED",
                                                     "message": "The approved revision changed; reload the check"})
    if conn.execute("SELECT 1 FROM service_request_relations WHERE parent_request_id = ? "
                    "AND relation_type = 'activation_from_check' AND revoked_at IS NULL", (check_request_id,)).fetchone():
        raise HTTPException(status_code=409, detail={"code": "ACTIVATION_EXISTS", "message": "An activation already exists"})
    bad = conn.execute("SELECT COUNT(*) AS n FROM business_resource_reservations WHERE check_request_id = ? "
                       "AND state IN ('failed', 'expired')", (check_request_id,)).fetchone()["n"]
    if bad:
        raise HTTPException(status_code=409, detail={"code": "RESERVATION_INVALID",
                                                     "message": "Some reservations failed or expired; re-check resources"})
    snapshot = _jsonish(result["approved_snapshot"])
    details = {field: snapshot.get(field) for field in LOCKED_FIELDS}
    details.update({
        "check_request_id": check_request_id, "check_revision": int(result["revision"]),
        "check_snapshot_hash": result["snapshot_hash"],
        "contract_ref": str(commercial.get("contract_ref") or "").strip()[:100],
        "order_ref": str(commercial.get("order_ref") or "").strip()[:100],
    })
    created = wf._create(conn, user, template_key=str(commercial.get("template_key") or "activation"),
                         title=check["title"].replace("资源核查", "开通实施"), details=details,
                         customer_id=details.get("customer_id"))
    conn.execute(
        "INSERT INTO service_request_relations (id, tenant_id, parent_request_id, child_request_id, relation_type, "
        "approved_revision, approved_snapshot_hash) VALUES (?, ?, ?, ?, 'activation_from_check', ?, ?)",
        (f"srr-{uuid.uuid4().hex[:16]}", check["tenant_id"], check_request_id, created["id"],
         int(result["revision"]), result["snapshot_hash"]))
    conn.execute("UPDATE business_resource_reservations SET activation_request_id = ?, updated_at = now() "
                 "WHERE check_request_id = ? AND state IN ('held', 'pending_confirmation')", (created["id"], check_request_id))
    legacy._append_request_event(conn, check_request_id, "activation_started", user,
                                 summary=f"已发起开通 {created['request_number']}")
    return created


# ── change orders ────────────────────────────────────────────────────────────

def link_change_order(conn, user: dict, activation_id: str, order_number: str) -> dict:
    request = wf._lock_request(conn, activation_id)
    if request["business_kind"] != "activation":
        raise HTTPException(status_code=404, detail="Activation not found")
    step = wf._active_step(conn, activation_id)
    uid = _uid(user)
    if not step or step["step_key"] != "network_config" or not legacy._is_group_member(conn, step["group_id"], uid):
        raise HTTPException(status_code=403, detail={"code": "NOT_NETWORK_CONFIG",
                                                     "message": "Only the network configuration group can link changes now"})
    order = conn.execute("SELECT id, tenant_id, status FROM change_orders WHERE order_number = ?",
                         (str(order_number or "").strip(),)).fetchone()
    if not order or str(order["tenant_id"] or request["tenant_id"]) != request["tenant_id"]:
        raise HTTPException(status_code=422, detail={"code": "CHANGE_ORDER_NOT_FOUND", "message": "Change order not found"})
    conn.execute(
        "INSERT INTO service_request_change_order_links (id, service_request_id, change_order_id, linked_by_id, linked_by_username) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (service_request_id, change_order_id) DO NOTHING",
        (f"srcl-{uuid.uuid4().hex[:16]}", activation_id, order["id"], uid, str(user.get("username") or "")))
    legacy._append_request_event(conn, activation_id, "change_order_linked", user, summary=str(order_number))
    return {"activation_id": activation_id, "change_order_id": order["id"], "status": order["status"]}


def _guard(conn, user: dict, request: dict, step: dict, result: dict) -> None:
    if step["step_key"] == "network_config":
        orders = conn.execute(
            "SELECT co.order_number, co.status FROM service_request_change_order_links l "
            "JOIN change_orders co ON co.id = l.change_order_id WHERE l.service_request_id = ?", (request["id"],)).fetchall()
        if orders:
            pending = [o["order_number"] for o in orders if o["status"] != "completed"]
            if pending:
                raise HTTPException(status_code=409, detail={"code": "CHANGE_NOT_COMPLETED",
                                                             "message": "Linked change orders are not completed",
                                                             "change_orders": pending})
        elif not (result.get("no_device_change") is True and str(result.get("manual_evidence") or "").strip()):
            raise HTTPException(status_code=422, detail={"code": "CHANGE_EVIDENCE_REQUIRED",
                                                         "message": "Link the completed change orders, or declare no device change with evidence"})
    if step["action_kind"] == "accept" and not str(result.get("test_report_ref") or "").strip():
        raise HTTPException(status_code=422, detail={"code": "ACCEPTANCE_REPORT_REQUIRED",
                                                     "message": "Acceptance needs a test report reference",
                                                     "field_errors": {"test_report_ref": "required"}})


# ── closing and publishing ───────────────────────────────────────────────────

def _close(conn, user: dict, request: dict, final_state: str) -> None:
    conn.execute("UPDATE service_request_relations SET revoked_at = now(), revoked_by = ?, revoke_reason = ? "
                 "WHERE child_request_id = ? AND revoked_at IS NULL",
                 (str(user.get("username") or ""), f"activation {final_state}", request["id"]))
    # Nothing was built yet (withdrawal is refused after execution): hand holds back to the check.
    conn.execute("UPDATE business_resource_reservations SET activation_request_id = NULL, updated_at = now() "
                 "WHERE activation_request_id = ? AND state IN ('held', 'pending_confirmation')", (request["id"],))


def _publish(conn, user: dict, request: dict, last_result: dict) -> None:
    details = _jsonish(request["details_json"]) or {}
    relation = conn.execute(
        "SELECT parent_request_id FROM service_request_relations WHERE child_request_id = ? AND revoked_at IS NULL",
        (request["id"],)).fetchone()
    if not relation:
        raise HTTPException(status_code=409, detail={"code": "CHECK_LINK_MISSING", "message": "Activation lost its check"})
    check_id = relation["parent_request_id"]
    if conn.execute("SELECT 1 FROM service_delivery_links WHERE activation_request_id = ?", (request["id"],)).fetchone():
        return  # already published (retry)
    check = conn.execute("SELECT requester_id FROM service_requests WHERE id = ?", (check_id,)).fetchone()
    owner = conn.execute("SELECT id, status, role_profile FROM users WHERE id = ? FOR UPDATE", (check["requester_id"],)).fetchone()
    if not owner or owner["status"] != "active" or owner["role_profile"] != "Sales":
        raise HTTPException(status_code=409, detail={"code": "SALES_OWNER_INACTIVE",
                                                     "message": "The sales owner is no longer active; reassign before archiving"})
    tenant_id = request["tenant_id"]
    customer_id = details.get("customer_id")
    if customer_id and not conn.execute("SELECT 1 FROM business_customers WHERE tenant_id = ? AND id = ?",
                                        (tenant_id, customer_id)).fetchone():
        customer_id = None
    service_id = f"svc-{uuid.uuid4().hex[:16]}"
    actor = str(user.get("username") or "")
    conn.execute(
        "INSERT INTO wan_services (id, tenant_id, service_code, name, service_type, description, status, created_by, updated_by, "
        "customer_id, contracted_down_bps, contracted_up_bps, delivery_status) "
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, 'delivered')",
        (service_id, tenant_id, request["request_number"], request["title"][:200],
         SERVICE_TYPE.get(str(details.get("business_type")), "other"), f"delivered by {request['request_number']}",
         actor, actor, customer_id, details.get("bandwidth_down_bps"), details.get("bandwidth_up_bps")))
    # carriers recorded by network configuration become members (existing links only)
    config = conn.execute(
        "SELECT result_json FROM service_request_steps WHERE request_id = ? AND step_key = 'network_config' AND state = 'passed' "
        "ORDER BY attempt DESC LIMIT 1", (request["id"],)).fetchone()
    link_ids = (_jsonish(config["result_json"]) or {}).get("link_ids") if config else None
    for order, link_id in enumerate(link_ids or []):
        if conn.execute("SELECT 1 FROM wan_links WHERE tenant_id = ? AND id = ?", (tenant_id, str(link_id))).fetchone():
            conn.execute("INSERT INTO wan_service_circuit_members (tenant_id, service_id, circuit_id, sort_order, added_by) "
                         "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING", (tenant_id, service_id, str(link_id), order, actor))
    conn.execute("INSERT INTO wan_service_sales_assignments (id, tenant_id, service_id, sales_user_id, assigned_by, reason) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (f"wsa-{uuid.uuid4().hex[:16]}", tenant_id, service_id, owner["id"], actor,
                  f"published from {request['request_number']}"))
    conn.execute("UPDATE business_resource_reservations SET state = 'allocated', activation_request_id = ?, version = version + 1, "
                 "updated_at = now() WHERE check_request_id = ? AND state IN ('held', 'pending_confirmation')",
                 (request["id"], check_id))
    conn.execute("INSERT INTO service_delivery_links (id, tenant_id, activation_request_id, check_request_id, service_id, published_by) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (f"sdl-{uuid.uuid4().hex[:16]}", tenant_id, request["id"], check_id, service_id, actor))
    conn.execute("UPDATE resource_check_results SET validity = 'consumed', consumed_by_request_id = ? "
                 "WHERE request_id = ? AND validity <> 'superseded'", (request["id"], check_id))
    conn.execute("UPDATE service_requests SET workflow_state = 'consumed' WHERE id = ? AND workflow_state = 'completed'", (check_id,))
    log_audit_event(event_type="BUSINESS_SERVICE_PUBLISHED", category="business", severity="medium", status="success",
                    summary=f"{request['request_number']} published service {service_id}", actor_id=_uid(user),
                    actor_username=actor, actor_role=user.get("role"), target_type="wan_service", target_id=service_id,
                    target_name=request["title"][:200], tenant_id=tenant_id, conn=conn)
    legacy._enqueue_group_notification(
        conn, source_type="service_request", source_id=request["id"], tenant_id=tenant_id, group_id=None,
        event_key=f"service_request:{request['id']}:published", title="线路已开通",
        message=f"{request['title']} 已发布到专线中心", also_user_ids=[owner["id"]])


wf.register_step_guard("activation", _guard)
wf.register_close_hook("activation", _close)
wf.register_completion_hook("activation", _publish)


def delivered_service_for(conn, activation_id: str) -> dict | None:
    row = conn.execute("SELECT service_id, created_at FROM service_delivery_links WHERE activation_request_id = ?",
                       (activation_id,)).fetchone()
    return dict(row) if row else None
