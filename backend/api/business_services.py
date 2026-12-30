"""Business operations API: customers, sales ownership, "my services" (PR03).

Sales and business accounts reach only the routes registered here (see
``core.api_security.register_business_routes``).  Management routes require
an administrator; sales routes require the ``business_service:view`` action
and the ``business_ops`` feature switch.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.rbac import require_permission, require_role
from core.tenant_policy import tenant_id_for_write
from services import sales_assignment_service as sales
from services import resource_check_service as checks  # registers workflow hooks
from services import activation_service as activations  # registers workflow hooks

router = APIRouter()


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    contact_name: str = Field(default="", max_length=100)
    contact_phone: str = Field(default="", max_length=32)


class CustomerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    contact_name: str = Field(default="", max_length=100)
    contact_phone: str = Field(default="", max_length=32)
    status: Literal["active", "inactive"] = "active"


class SalesAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sales_user_id: str | None = Field(default=None, max_length=64)
    expected_assignment_id: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


class EvidenceSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_kind: Literal["line_probe", "nqa"]
    source_ref: str = Field(min_length=1, max_length=64)
    path_scope: Literal["ce_pe", "ce_ce", "end_to_end"]
    direction: Literal["round_trip", "a_to_z", "z_to_a"] = "round_trip"
    freshness_window_sec: int = Field(default=300, ge=30, le=86400)


class TemplateStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_key: str = Field(min_length=1, max_length=64, pattern="^[a-z][a-z0-9_]*$")
    ordinal: int = Field(ge=1, le=50)
    action_kind: Literal["check", "approve", "execute", "accept", "archive", "publish"]
    group_id: str = Field(min_length=1, max_length=64)
    required_fields: list[str] = Field(default_factory=list, max_length=30)
    allowed_return_step: str | None = Field(default=None, max_length=64)
    due_minutes: int | None = Field(default=None, ge=1, le=525600)


class TemplatePublish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_key: str = Field(min_length=1, max_length=64, pattern="^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=100)
    business_kind: Literal["resource_check", "activation"]
    steps: list[TemplateStep] = Field(min_length=1, max_length=20)
    form_schema: dict | None = None


class StepAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["claim", "pass", "reject", "return", "withdraw", "resubmit"]
    expected_version: int = Field(ge=1)
    reason: str = Field(default="", max_length=1000)
    result: dict = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list, max_length=50)


def _tx(work):
    from database import get_db_connection
    conn = get_db_connection()
    try:
        result = work(conn)
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    site_id: str | None = Field(default=None, max_length=64)
    address: str = Field(default="", max_length=300)


class ResourceCheckCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_key: str = Field(default="resource_check", max_length=64, pattern="^[a-z][a-z0-9_]*$")
    business_type: Literal["internet", "mpls_l3vpn", "l2vpn", "cloud_private", "sdwan", "other"]
    customer_id: str | None = Field(default=None, max_length=64)
    customer_name: str = Field(default="", max_length=200)
    endpoint_a: Endpoint
    endpoint_z: Endpoint | None = None
    bandwidth_down_bps: int = Field(gt=0, le=400_000_000_000)
    bandwidth_up_bps: int = Field(gt=0, le=400_000_000_000)
    expected_activation_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    access_type: str = Field(default="", max_length=64)
    sla_requirement: str = Field(default="", max_length=500)
    requirements: str = Field(default="", max_length=2000)


class ReservationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_type: str = Field(min_length=1, max_length=32, pattern="^[a-z][a-z0-9_]*$")
    resource_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(default=1, ge=1)


class ReservationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ReservationItem] = Field(min_length=1, max_length=50)


class ConditionsMet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=500)


class ActivationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved_revision: int = Field(ge=1)
    contract_ref: str = Field(default="", max_length=100)
    order_ref: str = Field(default="", max_length=100)


class ChangeOrderLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_number: str = Field(min_length=1, max_length=64)


class FeatureSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def _require_enabled() -> None:
    if not sales.business_ops_enabled():
        raise HTTPException(status_code=403, detail={
            "code": "BUSINESS_OPS_DISABLED",
            "message": "Business operations are not enabled yet",
        })


# ── administrator ────────────────────────────────────────────────────────────

@router.get("/business/settings")
def read_business_settings(user=require_role("Administrator")):
    return {"enabled": sales.business_ops_enabled()}


@router.put("/business/settings")
def update_business_settings(body: FeatureSwitch, user=require_role("Administrator")):
    return sales.set_business_ops_enabled(body.enabled, actor=user)


@router.post("/business/customers", status_code=201)
def create_business_customer(body: CustomerCreate, user=require_role("Administrator")):
    return sales.create_customer(user, **body.model_dump())


@router.put("/business/customers/{customer_id}")
def update_business_customer(customer_id: str, body: CustomerUpdate, user=require_role("Administrator")):
    from services import business_views as views
    return views.update_customer(user, customer_id, **body.model_dump())


@router.get("/business/sales-options")
def read_sales_options(user=require_role("Administrator")):
    return {"items": sales.sales_options(user)}


@router.get("/business/services")
def read_services_with_owner(
    search: str = Query(default="", max_length=100),
    owner: str = Query(default="", pattern="^(|assigned|unassigned)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_role("Administrator"),
):
    return sales.list_services_with_owner(user, search=search, owner=owner, page=page, page_size=page_size)


@router.put("/business/services/{service_id}/sales-assignment")
def update_sales_assignment(service_id: str, body: SalesAssignment, user=require_role("Administrator")):
    return sales.assign_sales_owner(user, service_id, **body.model_dump())


@router.get("/business/services/{service_id}/sales-assignment-history")
def read_sales_assignment_history(service_id: str, user=require_role("Administrator")):
    return {"items": sales.assignment_history(user, service_id)}


@router.get("/business/services/{service_id}/evidence-sources")
def read_evidence_sources(service_id: str, user=require_role("Administrator")):
    from services import business_views as views
    return {"items": views.list_evidence_sources(user, service_id)}


@router.post("/business/services/{service_id}/evidence-sources", status_code=201)
def create_evidence_source(service_id: str, body: EvidenceSource, user=require_role("Administrator")):
    from core.tenant_policy import tenant_id_for_write
    from services.wan_service_path_projection import register_source
    return register_source(user, tenant_id=tenant_id_for_write(user=user), service_id=service_id, **body.model_dump())


@router.get("/business/workflow-templates")
def read_workflow_templates(user=require_role("Administrator")):
    from services import business_views as views
    return {"items": views.list_templates(user)}


@router.get("/business/assignment-groups")
def read_assignment_groups(user=require_role("Administrator")):
    from services import business_views as views
    return {"items": views.list_groups(user)}


@router.post("/business/workflow-templates", status_code=201)
def publish_workflow_template(body: TemplatePublish, user=require_role("Administrator")):
    from services import workflow_service as wf
    payload = body.model_dump()
    payload["steps"] = [step for step in payload["steps"]]
    return _tx(lambda conn: wf.publish_template(conn, user, **payload))


@router.get("/business/requests")
def read_business_requests(
    kind: str = Query(default="", pattern="^(|resource_check|activation)$"),
    scope: str = Query(default="all", pattern="^(all|mine|todo)$"),
    state: str = Query(default="", max_length=64, pattern="^[a-z_]*$"),
    search: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_permission("business_request", "view"),
):
    from services import business_views as views
    return views.list_requests(user, kind=kind, scope=scope, state=state, search=search, page=page, page_size=page_size)


@router.get("/business/requests/{request_id}")
def read_business_request(request_id: str, user=require_permission("business_request", "view")):
    from services import business_views as views
    from services import workflow_service as wf

    def work(conn):
        detail = wf.request_detail(conn, user, request_id)
        detail["viewer_id"] = str(user.get("id") or user.get("user_id") or "")
        return views.enrich_detail(conn, detail)
    return _tx(work)


@router.post("/business/requests/{request_id}/actions")
def act_on_business_request(
    request_id: str,
    body: StepAction,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    user=require_permission("business_request", "view"),
):
    from services import workflow_service as wf
    return _tx(lambda conn: wf.perform_step_action(
        conn, user, request_id, idempotency_key=idempotency_key, **body.model_dump()))


@router.post("/business/resource-checks", status_code=201)
def create_resource_check(
    body: ResourceCheckCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    user=require_permission("business_request", "create"),
):
    if user.get("role") != "Administrator":
        _require_enabled()
    return _tx(lambda conn: checks.create_resource_check(conn, user, body.model_dump(), idempotency_key=idempotency_key))


@router.get("/business/resource-checks")
def read_resource_checks(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_permission("business_request", "view"),
):
    return checks.list_resource_checks(user, page=page, page_size=page_size)


@router.post("/business/resource-checks/{request_id}/reservations", status_code=201)
def reserve_for_check(request_id: str, body: ReservationRequest, user=require_permission("business_request", "view")):
    return {"items": checks.request_reservations(user, request_id, [i.model_dump() for i in body.items])}


@router.get("/business/resource-checks/{request_id}/reservations")
def read_check_reservations(request_id: str, user=require_permission("business_request", "view")):
    from services import workflow_service as wf
    def work(conn):
        wf.request_detail(conn, user, request_id)  # same visibility (404) as the request itself
        return {"items": checks.list_reservations(conn, request_id)}
    return _tx(work)


@router.post("/business/resource-checks/{request_id}/conditions-met")
def confirm_check_conditions(request_id: str, body: ConditionsMet, user=require_permission("business_request", "view")):
    return _tx(lambda conn: checks.confirm_conditions(conn, user, request_id, note=body.note))


@router.post("/business/resource-checks/{request_id}/activations", status_code=201)
def create_activation(
    request_id: str,
    body: ActivationCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    user=require_permission("business_request", "create"),
):
    if user.get("role") != "Administrator":
        _require_enabled()
    commercial = {"contract_ref": body.contract_ref, "order_ref": body.order_ref}
    return _tx(lambda conn: activations.create_activation(
        conn, user, request_id, approved_revision=body.approved_revision, commercial=commercial,
        idempotency_key=idempotency_key))


@router.post("/business/activations/{request_id}/change-orders", status_code=201)
def link_activation_change_order(request_id: str, body: ChangeOrderLink, user=require_permission("business_request", "view")):
    return _tx(lambda conn: activations.link_change_order(conn, user, request_id, body.order_number))


@router.get("/business/activations/{request_id}/delivery")
def read_activation_delivery(request_id: str, user=require_permission("business_request", "view")):
    from services import workflow_service as wf
    def work(conn):
        wf.request_detail(conn, user, request_id)
        return {"delivery": activations.delivered_service_for(conn, request_id)}
    return _tx(work)


@router.get("/business/workbench")
def read_workbench(user=require_permission("business_request", "view")):
    from services import workflow_service as wf
    return _tx(lambda conn: wf.workbench(conn, user))


@router.get("/business/workbench/summary")
def read_workbench_summary(user=require_permission("business_request", "view")):
    from services import business_views as views
    sales_account = str(user.get("role_profile") or "").strip() == "Sales"
    return views.workbench_summary(user, include_services=sales_account and sales.business_ops_enabled())


@router.get("/business/sales-handover")
def read_pending_handover(user=require_role("Administrator")):
    return {"items": sales.services_pending_handover(user)}


# ── sales and managers ───────────────────────────────────────────────────────

@router.get("/business/customers")
def read_business_customers(
    search: str = Query(default="", max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_permission("customer", "view"),
):
    manager = user.get("role") == "Administrator"
    if not manager:
        _require_enabled()
    return sales.list_customers(user, manager=manager, search=search, page=page, page_size=page_size)


@router.get("/business/my-services")
def read_my_services(
    search: str = Query(default="", max_length=100),
    status: str = Query(default="", max_length=16, pattern="^(|active|inactive|retired)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_permission("business_service", "view"),
):
    _require_enabled()
    return sales.list_my_services(user, search=search, status=status, page=page, page_size=page_size)


@router.get("/business/my-services/{service_id}")
def read_my_service(service_id: str, user=require_permission("business_service", "view")):
    _require_enabled()
    return sales.get_my_service(user, service_id)


_RANGES = {"1h": 1, "24h": 24, "7d": 168, "30d": 720}


@router.get("/business/my-services/{service_id}/quality")
def read_my_service_quality(
    service_id: str,
    range: str = Query(default="24h", pattern="^(1h|24h|7d|30d)$"),
    user=require_permission("business_service", "view"),
):
    """Fixed ranges only; the backend picks the data, callers cannot pass queries."""
    _require_enabled()
    return sales.get_my_service_quality(user, service_id, hours=_RANGES[range])


# ── circuit bandwidth / lifecycle change ledger ──────────────────────────────

class ServiceChangeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_type: Literal["activation", "upgrade", "downgrade", "relocate", "suspend", "resume", "retire", "other"] = "upgrade"
    after_down_bps: int | None = Field(default=None, gt=0, le=400_000_000_000)
    after_up_bps: int | None = Field(default=None, gt=0, le=400_000_000_000)
    effective_date: str = Field(default="", max_length=32)
    reason: str = Field(min_length=1, max_length=1000)
    ticket_ref: str = Field(default="", max_length=120)


def _list_service_changes(conn, tenant_id: str, service_id: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, tenant_id, service_id, change_type,
               before_down_bps, before_up_bps, after_down_bps, after_up_bps,
               effective_date, reason, ticket_ref, actor_user_id, actor_username, created_at
        FROM wan_service_change_ledger
        WHERE tenant_id = ? AND service_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (tenant_id, service_id),
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        if item.get("created_at") is not None:
            item["created_at"] = item["created_at"].isoformat() if hasattr(item["created_at"], "isoformat") else str(item["created_at"])
        out.append(item)
    return out


@router.get("/business/services/{service_id}/changes")
def read_service_changes(service_id: str, user=require_role("Administrator")):
    tenant_id = tenant_id_for_write(user=user)
    return _tx(lambda conn: {"items": _list_service_changes(conn, tenant_id, service_id)})


@router.post("/business/services/{service_id}/changes", status_code=201)
def record_service_change(service_id: str, body: ServiceChangeCreate, user=require_role("Administrator")):
    import uuid
    tenant_id = tenant_id_for_write(user=user)
    actor_id = str(user.get("id") or user.get("user_id") or "")
    actor_name = str(user.get("username") or user.get("display_name") or "admin")

    def work(conn):
        from services.audit_service import log_audit_event
        svc = conn.execute(
            "SELECT id, service_code, name, contracted_down_bps, contracted_up_bps "
            "FROM wan_services WHERE id = ? AND tenant_id = ? FOR UPDATE",
            (service_id, tenant_id),
        ).fetchone()
        if not svc:
            raise HTTPException(status_code=404, detail="Service not found")
        before_down = svc["contracted_down_bps"]
        before_up = svc["contracted_up_bps"]
        if before_down is None and before_up is None:
            prev = conn.execute(
                """
                SELECT after_down_bps, after_up_bps
                FROM wan_service_change_ledger
                WHERE tenant_id = ? AND service_id = ?
                  AND (after_down_bps IS NOT NULL OR after_up_bps IS NOT NULL)
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (tenant_id, service_id),
            ).fetchone()
            if prev:
                before_down = prev["after_down_bps"]
                before_up = prev["after_up_bps"]
        change_id = f"chg-{uuid.uuid4().hex[:16]}"
        clean_reason = body.reason.strip()
        if not clean_reason:
            raise HTTPException(status_code=422, detail="Change reason cannot be blank")
        conn.execute(
            """
            INSERT INTO wan_service_change_ledger (
                id, tenant_id, service_id, change_type,
                before_down_bps, before_up_bps, after_down_bps, after_up_bps,
                effective_date, reason, ticket_ref, actor_user_id, actor_username
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                change_id, tenant_id, service_id, body.change_type,
                before_down, before_up, body.after_down_bps, body.after_up_bps,
                body.effective_date.strip(), clean_reason, body.ticket_ref.strip(),
                actor_id, actor_name,
            ),
        )
        new_down = body.after_down_bps if body.after_down_bps is not None else svc["contracted_down_bps"]
        new_up = body.after_up_bps if body.after_up_bps is not None else svc["contracted_up_bps"]
        conn.execute(
            "UPDATE wan_services SET contracted_down_bps = ?, contracted_up_bps = ?, "
            "updated_at = CURRENT_TIMESTAMP, updated_by = ? WHERE id = ? AND tenant_id = ?",
            (new_down, new_up, actor_name, service_id, tenant_id),
        )
        log_audit_event(
            event_type="BUSINESS_SERVICE_CHANGE",
            category="business",
            severity="low",
            status="success",
            summary=f"Recorded {body.change_type} change for {svc['service_code'] or service_id}",
            actor_id=actor_id,
            actor_username=actor_name,
            actor_role=user.get("role"),
            target_type="wan_service",
            target_id=service_id,
            target_name=svc["name"] or service_id,
            tenant_id=tenant_id,
            conn=conn,
        )
        row = conn.execute(
            """
            SELECT id, tenant_id, service_id, change_type,
                   before_down_bps, before_up_bps, after_down_bps, after_up_bps,
                   effective_date, reason, ticket_ref, actor_user_id, actor_username, created_at
            FROM wan_service_change_ledger WHERE id = ?
            """,
            (change_id,),
        ).fetchone()
        item = dict(row)
        if item.get("created_at") is not None and hasattr(item["created_at"], "isoformat"):
            item["created_at"] = item["created_at"].isoformat()
        return item

    return _tx(work)


@router.get("/business/my-services/{service_id}/changes")
def read_my_service_changes(service_id: str, user=require_permission("business_service", "view")):
    _require_enabled()
    sales.get_my_service(user, service_id)
    tenant_id = tenant_id_for_write(user=user)
    return _tx(lambda conn: {"items": _list_service_changes(conn, tenant_id, service_id)})
