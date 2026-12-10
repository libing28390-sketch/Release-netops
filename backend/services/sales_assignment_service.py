"""Sales ownership of WAN business services and the sales-safe projection (PR03).

Ownership is attached to the business service (``wan_services``), never to a
device or a possibly shared physical link.  Visibility for a sales user is a
SQL predicate evaluated before counting and paging, so totals never leak.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException

from core.tenant_policy import TENANT_ISOLATION_ENABLED
from database import get_db_connection
from services.audit_service import log_audit_event

SALES_PROFILE = "Sales"
FEATURE_KEY = "business_ops"

# Fields a sales user may see.  Management IPs, device/interface ids, VRFs,
# topology and other customers are deliberately absent.
_SALES_COLUMNS = (
    "s.id, s.service_code, s.name, s.service_type, s.status, s.delivery_status, "
    "s.contracted_down_bps, s.contracted_up_bps, s.updated_at, "
    "c.name AS customer_name"
)


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ── feature switch ───────────────────────────────────────────────────────────

def business_ops_enabled(conn=None) -> bool:
    """Sales-facing entry is off until an administrator enables it (system_settings)."""
    own = conn is None
    conn = conn or get_db_connection()
    try:
        row = conn.execute("SELECT value FROM system_settings WHERE key = ?", (FEATURE_KEY,)).fetchone()
    finally:
        if own:
            conn.close()
    if not row:
        return False
    try:
        return bool(json.loads(row["value"] or "{}").get("enabled"))
    except (ValueError, AttributeError):
        return False


def set_business_ops_enabled(enabled: bool, *, actor: dict) -> dict:
    conn = get_db_connection()
    try:
        value = json.dumps({"enabled": bool(enabled)})
        conn.execute(
            "INSERT INTO system_settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at",
            (FEATURE_KEY, value, _now_iso()),
        )
        log_audit_event(
            event_type="BUSINESS_OPS_TOGGLE", category="config", severity="medium", status="success",
            summary=f"Business operations {'enabled' if enabled else 'disabled'}",
            actor_id=str(actor.get("id") or ""), actor_username=actor.get("username"),
            actor_role=actor.get("role"), target_type="system_setting", target_name=FEATURE_KEY,
            after={"enabled": bool(enabled)}, conn=conn,
        )
        conn.commit()
    finally:
        conn.close()
    return {"enabled": bool(enabled)}


# ── customers ────────────────────────────────────────────────────────────────

def _tenant_for(user: dict) -> str:
    from core.tenant_policy import tenant_id_for_write
    return tenant_id_for_write(user=user)


def list_customers(user: dict, *, manager: bool, search: str = "", page: int = 1, page_size: int = 20) -> dict:
    tenant_id = _tenant_for(user)
    clauses = ["c.tenant_id = ?"]
    params: list[Any] = [tenant_id]
    if not manager:
        clauses.append(
            "EXISTS (SELECT 1 FROM wan_services s JOIN wan_service_sales_assignments a "
            "ON a.tenant_id = s.tenant_id AND a.service_id = s.id AND a.revoked_at IS NULL "
            "WHERE s.tenant_id = c.tenant_id AND s.customer_id = c.id AND a.sales_user_id = ?)"
        )
        params.append(str(user.get("id") or user.get("user_id") or ""))
    if search.strip():
        clauses.append("(c.name ILIKE ? OR c.customer_code ILIKE ?)")
        q = f"%{search.strip()[:100]}%"
        params += [q, q]
    where = " AND ".join(clauses)
    columns = "c.id, c.customer_code, c.name, c.status" + (", c.contact_name, c.contact_phone" if manager else "")
    conn = get_db_connection()
    try:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM business_customers c WHERE {where}", tuple(params)).fetchone()["n"]
        rows = conn.execute(
            f"SELECT {columns} FROM business_customers c WHERE {where} ORDER BY c.name, c.id LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
    finally:
        conn.close()
    return {"items": [dict(r) for r in rows], "total": int(total), "page": page, "page_size": page_size}


def create_customer(user: dict, *, customer_code: str, name: str, contact_name: str = "", contact_phone: str = "") -> dict:
    code = str(customer_code or "").strip()[:64]
    label = str(name or "").strip()[:200]
    if not code or not label:
        raise HTTPException(status_code=422, detail={"code": "CUSTOMER_FIELDS_REQUIRED",
                                                     "message": "customer_code and name are required"})
    tenant_id = _tenant_for(user)
    customer_id = f"cust-{uuid.uuid4().hex[:16]}"
    conn = get_db_connection()
    try:
        if conn.execute("SELECT 1 FROM business_customers WHERE tenant_id = ? AND customer_code = ?",
                        (tenant_id, code)).fetchone():
            raise HTTPException(status_code=409, detail={"code": "CUSTOMER_CODE_EXISTS",
                                                         "message": "Customer code already exists"})
        conn.execute(
            "INSERT INTO business_customers (id, tenant_id, customer_code, name, contact_name, contact_phone, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (customer_id, tenant_id, code, label, str(contact_name or "")[:100], str(contact_phone or "")[:32],
             str(user.get("username") or "")),
        )
        log_audit_event(
            event_type="CUSTOMER_CREATE", category="business", severity="low", status="success",
            summary=f"Created customer {label}", actor_id=str(user.get("id") or ""),
            actor_username=user.get("username"), actor_role=user.get("role"),
            target_type="customer", target_id=customer_id, target_name=label, tenant_id=tenant_id, conn=conn,
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": customer_id, "customer_code": code, "name": label, "status": "active"}


# ── assignment ───────────────────────────────────────────────────────────────

def sales_options(user: dict) -> list[dict]:
    conn = get_db_connection()
    try:
        params: list[Any] = [SALES_PROFILE]
        tenant_sql = ""
        if TENANT_ISOLATION_ENABLED:
            tenant_sql = " AND tenant_id = ?"
            params.append(_tenant_for(user))
        rows = conn.execute(
            "SELECT id, COALESCE(NULLIF(display_name, ''), username) AS display_name FROM users "
            f"WHERE role = 'Viewer' AND role_profile = ? AND status = 'active'{tenant_sql} ORDER BY display_name, id",
            tuple(params),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _active_assignment(conn, tenant_id: str, service_id: str):
    return conn.execute(
        "SELECT id, sales_user_id FROM wan_service_sales_assignments "
        "WHERE tenant_id = ? AND service_id = ? AND revoked_at IS NULL",
        (tenant_id, service_id),
    ).fetchone()


def assign_sales_owner(
    actor: dict,
    service_id: str,
    *,
    sales_user_id: str | None,
    expected_assignment_id: str | None,
    reason: str,
) -> dict:
    """Assign, transfer or clear the owner of one service in a single transaction."""
    reason = str(reason or "").strip()[:500]
    if not reason:
        raise HTTPException(status_code=422, detail={"code": "REASON_REQUIRED", "message": "reason is required"})
    tenant_id = _tenant_for(actor)
    conn = get_db_connection()
    try:
        service = conn.execute(
            "SELECT id, tenant_id, name, status FROM wan_services WHERE tenant_id = ? AND id = ? FOR UPDATE",
            (tenant_id, service_id),
        ).fetchone()
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")
        current = _active_assignment(conn, tenant_id, service_id)
        current_id = current["id"] if current else None
        if (expected_assignment_id or None) != current_id:
            raise HTTPException(status_code=409, detail={
                "code": "ASSIGNMENT_VERSION_CONFLICT",
                "message": "The service owner changed; reload and try again",
                "current_assignment_id": current_id,
            })
        new_user = None
        if sales_user_id:
            if service["status"] == "retired":
                raise HTTPException(status_code=409, detail={"code": "SERVICE_RETIRED",
                                                             "message": "Retired services cannot be assigned"})
            new_user = conn.execute(
                "SELECT id, username, role, role_profile, status, tenant_id FROM users WHERE id = ? FOR UPDATE",
                (sales_user_id,),
            ).fetchone()
            if (not new_user or new_user["status"] != "active" or new_user["role"] != "Viewer"
                    or new_user["role_profile"] != SALES_PROFILE
                    or (TENANT_ISOLATION_ENABLED and str(new_user["tenant_id"] or "") != tenant_id)):
                raise HTTPException(status_code=422, detail={"code": "INVALID_SALES_USER",
                                                             "message": "Owner must be an active sales account in this tenant"})
            if current and current["sales_user_id"] == sales_user_id:
                raise HTTPException(status_code=409, detail={"code": "ALREADY_OWNER",
                                                             "message": "This user already owns the service"})
        now = _now_iso()
        actor_name = str(actor.get("username") or "")
        if current:
            conn.execute(
                "UPDATE wan_service_sales_assignments SET revoked_at = clock_timestamp(), revoked_by = ?, revoke_reason = ? "
                "WHERE id = ?",
                (actor_name, reason, current_id),
            )
        new_id = None
        if new_user:
            new_id = f"wsa-{uuid.uuid4().hex[:16]}"
            conn.execute(
                "INSERT INTO wan_service_sales_assignments (id, tenant_id, service_id, sales_user_id, assigned_by, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new_id, tenant_id, service_id, new_user["id"], actor_name, reason),
            )
        log_audit_event(
            event_type="SALES_ASSIGNMENT_CHANGE", category="business", severity="medium", status="success",
            summary=f"Sales owner of {service['name']} changed", actor_id=str(actor.get("id") or ""),
            actor_username=actor_name, actor_role=actor.get("role"), target_type="wan_service",
            target_id=service_id, target_name=service["name"], tenant_id=tenant_id,
            before={"sales_user_id": current["sales_user_id"] if current else None},
            after={"sales_user_id": new_user["id"] if new_user else None}, details={"reason": reason},
            conn=conn,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"service_id": service_id, "assignment_id": new_id,
            "sales_user_id": new_user["id"] if new_user else None, "assigned_at": now if new_user else None}


def assignment_history(actor: dict, service_id: str) -> list[dict]:
    return _assignment_history(actor, service_id)


def list_services_with_owner(actor: dict, *, search: str = "", owner: str = "", page: int = 1, page_size: int = 20) -> dict:
    """Administrator view: every service with its current owner (or none)."""
    tenant_id = _tenant_for(actor)
    clauses = ["s.tenant_id = ?"]
    params: list[Any] = [tenant_id]
    if owner == "unassigned":
        clauses.append("a.id IS NULL")
    elif owner == "assigned":
        clauses.append("a.id IS NOT NULL")
    if search.strip():
        q = f"%{search.strip()[:100]}%"
        clauses.append("(s.name ILIKE ? OR s.service_code ILIKE ? OR c.name ILIKE ? OR u.username ILIKE ? OR u.display_name ILIKE ?)")
        params += [q, q, q, q, q]
    where = " AND ".join(clauses)
    base = (
        "FROM wan_services s "
        "LEFT JOIN business_customers c ON c.tenant_id = s.tenant_id AND c.id = s.customer_id "
        "LEFT JOIN wan_service_sales_assignments a ON a.tenant_id = s.tenant_id AND a.service_id = s.id AND a.revoked_at IS NULL "
        "LEFT JOIN users u ON u.id = a.sales_user_id"
    )
    conn = get_db_connection()
    try:
        total = conn.execute(f"SELECT COUNT(*) AS n {base} WHERE {where}", tuple(params)).fetchone()["n"]
        rows = conn.execute(
            "SELECT s.id, s.service_code, s.name, s.service_type, s.status, s.customer_id, c.name AS customer_name, "
            "a.id AS assignment_id, a.sales_user_id, COALESCE(NULLIF(u.display_name, ''), u.username) AS sales_name, "
            "u.status AS sales_status, a.assigned_at "
            f"{base} WHERE {where} ORDER BY s.service_code, s.id LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
    finally:
        conn.close()
    return {"items": [dict(r) for r in rows], "total": int(total), "page": page, "page_size": page_size}


def _assignment_history(actor: dict, service_id: str) -> list[dict]:
    tenant_id = _tenant_for(actor)
    conn = get_db_connection()
    try:
        if not conn.execute("SELECT 1 FROM wan_services WHERE tenant_id = ? AND id = ?", (tenant_id, service_id)).fetchone():
            raise HTTPException(status_code=404, detail="Service not found")
        rows = conn.execute(
            "SELECT a.id, a.sales_user_id, COALESCE(NULLIF(u.display_name, ''), u.username) AS sales_name, "
            "a.assigned_by, a.assigned_at, a.revoked_at, a.revoked_by, a.reason, a.revoke_reason "
            "FROM wan_service_sales_assignments a LEFT JOIN users u ON u.id = a.sales_user_id "
            "WHERE a.tenant_id = ? AND a.service_id = ? ORDER BY a.assigned_at DESC, a.id DESC",
            (tenant_id, service_id),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def services_pending_handover(actor: dict) -> list[dict]:
    """Services whose active owner is no longer an active sales account."""
    tenant_id = _tenant_for(actor)
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT s.id, s.service_code, s.name, a.id AS assignment_id, a.sales_user_id, u.username, u.status "
            "FROM wan_service_sales_assignments a JOIN wan_services s ON s.tenant_id = a.tenant_id AND s.id = a.service_id "
            "LEFT JOIN users u ON u.id = a.sales_user_id "
            "WHERE a.tenant_id = ? AND a.revoked_at IS NULL "
            "AND (u.id IS NULL OR u.status <> 'active' OR u.role_profile IS DISTINCT FROM ?) "
            "ORDER BY s.service_code",
            (tenant_id, SALES_PROFILE),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


# ── sales projection ─────────────────────────────────────────────────────────

def _owned_predicate() -> str:
    # The owner must still be an active sales account: disabling a user
    # removes access immediately even if a stale session survives.
    return (
        "EXISTS (SELECT 1 FROM wan_service_sales_assignments a JOIN users u ON u.id = a.sales_user_id "
        "WHERE a.tenant_id = s.tenant_id AND a.service_id = s.id AND a.revoked_at IS NULL "
        "AND a.sales_user_id = ? AND u.status = 'active')"
    )


def _endpoints(conn, service_ids: list[str]) -> dict[str, list[dict]]:
    if not service_ids:
        return {}
    marks = ", ".join("?" for _ in service_ids)
    rows = conn.execute(
        "SELECT e.service_id, e.endpoint_key, COALESCE(NULLIF(e.endpoint_name, ''), st.site_name, '') AS name, "
        "st.site_name FROM wan_service_endpoints e LEFT JOIN sites st ON st.id = e.site_id "
        f"WHERE e.service_id IN ({marks}) ORDER BY e.service_id, e.endpoint_key",
        tuple(service_ids),
    ).fetchall()
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["service_id"], []).append(
            {"endpoint_key": row["endpoint_key"], "name": row["name"], "site_name": row["site_name"]}
        )
    return grouped


def list_my_services(user: dict, *, search: str = "", status: str = "", page: int = 1, page_size: int = 20) -> dict:
    user_id = str(user.get("id") or user.get("user_id") or "")
    clauses = [_owned_predicate()]
    params: list[Any] = [user_id]
    if status in {"active", "inactive", "retired"}:
        clauses.append("s.status = ?")
        params.append(status)
    if search.strip():
        q = f"%{search.strip()[:100]}%"
        clauses.append("(s.name ILIKE ? OR s.service_code ILIKE ? OR c.name ILIKE ?)")
        params += [q, q, q]
    where = " AND ".join(clauses)
    base = "FROM wan_services s LEFT JOIN business_customers c ON c.tenant_id = s.tenant_id AND c.id = s.customer_id"
    conn = get_db_connection()
    try:
        total = conn.execute(f"SELECT COUNT(*) AS n {base} WHERE {where}", tuple(params)).fetchone()["n"]
        rows = [dict(r) for r in conn.execute(
            f"SELECT {_SALES_COLUMNS} {base} WHERE {where} ORDER BY s.updated_at DESC, s.id DESC LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()]
        endpoints = _endpoints(conn, [r["id"] for r in rows])
    finally:
        conn.close()
    from services.wan_service_path_projection import monitoring_status_for
    monitoring = monitoring_status_for([r["id"] for r in rows])
    for row in rows:
        row["endpoints"] = endpoints.get(row["id"], [])
        row.update(monitoring.get(row["id"], {"monitoring_status": "not_configured"}))
    return {"items": rows, "total": int(total), "page": page, "page_size": page_size}


def get_my_service(user: dict, service_id: str) -> dict:
    user_id = str(user.get("id") or user.get("user_id") or "")
    conn = get_db_connection()
    try:
        row = conn.execute(
            f"SELECT {_SALES_COLUMNS} FROM wan_services s "
            "LEFT JOIN business_customers c ON c.tenant_id = s.tenant_id AND c.id = s.customer_id "
            f"WHERE s.id = ? AND {_owned_predicate()}",
            (service_id, user_id),
        ).fetchone()
        if not row:
            # Same answer for "does not exist" and "not yours".
            raise HTTPException(status_code=404, detail="Service not found")
        item = dict(row)
        item["endpoints"] = _endpoints(conn, [service_id]).get(service_id, [])
    finally:
        conn.close()
    from services.wan_service_path_projection import monitoring_status_for
    item.update(monitoring_status_for([service_id]).get(service_id, {"monitoring_status": "not_configured"}))
    return item


def get_my_service_quality(user: dict, service_id: str, *, hours: int) -> dict:
    """Path quality history for an owned service; same 404 as the detail."""
    item = get_my_service(user, service_id)
    from services.wan_service_path_projection import quality_history
    conn = get_db_connection()
    try:
        tenant_id = conn.execute("SELECT tenant_id FROM wan_services WHERE id = ?", (service_id,)).fetchone()["tenant_id"]
    finally:
        conn.close()
    return {"service_id": service_id, "monitoring_status": item.get("monitoring_status"),
            "hours": hours, "points": quality_history(tenant_id, service_id, hours=hours)}
