"""fiber.py — Physical Fiber Resources, Endpoint Topology & Optical Path Tracing API."""
from __future__ import annotations
import logging
from typing import Any, Optional
from core.rbac import require_role
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from services import fiber_service, location_service, rack_scope_service
logger = logging.getLogger(__name__)
router = APIRouter()

class FiberRouteSegmentInput(BaseModel):
    seq_no: int = Field(..., ge=1)
    segment_kind: str = Field(default="conduit", max_length=32)
    location_id: Optional[str] = Field(default=None, max_length=128)
    plan_id: Optional[str] = Field(default=None, max_length=128)
    shared_duct_code: str = Field(default="", max_length=128)
    notes: str = Field(default="", max_length=500)

class FiberEnclosureCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=160)
    enclosure_code: str = Field(default="", max_length=64)
    enclosure_type: str = Field(default="splice_box", max_length=32)
    location_id: Optional[str] = Field(default=None, max_length=128)
    rack_id: Optional[str] = Field(default=None, max_length=128)
    capacity_cores: int = Field(default=24, ge=0, le=4096)
    status: str = Field(default="active", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)

class FiberCableCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=160)
    cable_code: str = Field(default="", max_length=64)
    fiber_mode: str = Field(default="OS2", max_length=32)
    core_count: int = Field(..., ge=1, le=3456)
    length_m: Optional[float] = Field(default=None, ge=0)
    status: str = Field(default="active", max_length=32)
    a_location_id: Optional[str] = Field(default=None, max_length=128)
    z_location_id: Optional[str] = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)
    route_segments: list[FiberRouteSegmentInput] = Field(default_factory=list)

class FiberEndpointCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    endpoint_kind: str = Field(..., min_length=1, max_length=32)
    label: str = Field(default="", max_length=200)
    device_id: Optional[str] = Field(default=None, max_length=128)
    interface_id: Optional[str] = Field(default=None, max_length=128)
    odf_frame_id: Optional[str] = Field(default=None, max_length=128)
    odf_port_no: Optional[int] = Field(default=None, ge=1)
    enclosure_id: Optional[str] = Field(default=None, max_length=128)
    enclosure_port_no: Optional[int] = Field(default=None, ge=1)
    port_face: str = Field(default="none", max_length=16)
    channel: str = Field(default="single", max_length=64)
    core_id: Optional[str] = Field(default=None, max_length=128)
    end_side: str = Field(default="none", max_length=8)
    status: str = Field(default="active", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)

class FiberConnectionCreate(BaseModel):
    site_id: Optional[str] = Field(default=None, max_length=128)
    connection_type: str = Field(default="patch", max_length=32)
    src_endpoint_id: str = Field(..., min_length=1, max_length=128)
    dst_endpoint_id: str = Field(..., min_length=1, max_length=128)
    is_exclusive: bool = True
    attenuation_db: Optional[float] = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)

class FiberCircuitCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=160)
    circuit_code: str = Field(default="", max_length=64)
    role: str = Field(default="standalone", max_length=32)
    status: str = Field(default="active", max_length=32)
    endpoint_a_id: Optional[str] = Field(default=None, max_length=128)
    endpoint_z_id: Optional[str] = Field(default=None, max_length=128)
    core_ids: list[str] = Field(default_factory=list)
    cable_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

class FiberMeasurementCreate(BaseModel):
    target_type: str = Field(..., min_length=1, max_length=32)
    target_id: str = Field(..., min_length=1, max_length=128)
    direction: str = Field(default="A_to_Z", max_length=32)
    wavelength_nm: Optional[int] = Field(default=1310, ge=1)
    loss_db: float
    unit: str = Field(default="dB", max_length=16)
    source: str = Field(default="otdr", max_length=64)
    site_id: Optional[str] = Field(default=None, max_length=128)

def _fiber_http_exception(exc: ValueError) -> HTTPException:
    if isinstance(exc, (fiber_service.FiberError, location_service.LocationError)):
        detail: dict[str, Any] = {"code": exc.code, "message": exc.message, "details": exc.details}
        if exc.code == "LICENSE_MODULE_DISABLED" and isinstance(exc.details, dict) and exc.details.get("module"):
            detail["module"] = exc.details["module"]
        return HTTPException(status_code=exc.status_code, detail=detail)
    msg = str(exc) or "Fiber operation failed"
    if "not found" in msg.casefold():
        return HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": msg})
    return HTTPException(status_code=422, detail={"code": "FIBER_VALIDATION_ERROR", "message": msg})

def _fiber_run(fn):
    conn = get_db_connection()
    try:
        return fn(conn)
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()

def _enforce_opt_loc(conn, user: dict, location_id: str | None, action: str = "view") -> None:
    if location_id:
        rack_scope_service.enforce_loaded_resource(user, location_service.get_location(conn, str(location_id).strip()), "rack", action, conn=conn)

def _enforce_opt_dev(conn, user: dict, device_id: str | None) -> None:
    norm = str(device_id or "").strip()
    if not norm:
        return
    row = conn.execute(
        "SELECT d.id AS device_id, d.asset_id, d.device_group_id, COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), '') AS site_tenant_id, "
        "COALESCE(NULLIF(s.id, ''), NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id FROM devices d "
        "LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
        (norm,),
    ).fetchone()
    if row is not None:
        rack_scope_service.enforce_loaded_resource(user, dict(row), "rack", "view", conn=conn)

@router.get("/fiber/enclosures")
def api_list_fiber_enclosures(site_id: str = Query("", max_length=128), user=require_role("Viewer")):
    return _fiber_run(lambda conn: {"success": True, "data": fiber_service.list_enclosures(conn, site_id=site_id or None, **((lambda s: {"tenant_id": s.tenant_id, "allowed_site_ids": s.site_ids})(rack_scope_service.allowed_rack_scope(conn, user, "view")))), "message": ""})

@router.post("/fiber/enclosures", status_code=201)
def api_create_fiber_enclosure(body: FiberEnclosureCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="create", resource_type="rack", allow_single_active_fallback=False)
        _enforce_opt_loc(conn, user, body.location_id)
        return {"success": True, "data": fiber_service.create_enclosure(conn, **{**body.model_dump(), "site_id": str(site["id"])}), "message": "Fiber enclosure created"}
    return _fiber_run(_op)

@router.delete("/fiber/enclosures/{enclosure_id}")
def api_delete_fiber_enclosure(enclosure_id: str, user=require_role("Operator")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_enclosure(conn, enclosure_id), "rack", "delete", conn=conn)
        return {"success": True, "data": fiber_service.delete_enclosure(conn, enclosure_id), "message": "Fiber enclosure deleted"}
    return _fiber_run(_op)

@router.get("/fiber/cables")
def api_list_fiber_cables(
    site_id: str = Query("", max_length=128),
    keyword: str = Query("", max_length=160),
    fiber_mode: str = Query("", max_length=32),
    status: str = Query("", max_length=32),
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user=require_role("Viewer"),
):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        rows, total = fiber_service.list_cables_page(conn, site_id=site_id or None, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, keyword=keyword, fiber_mode=fiber_mode, status=status, limit=limit, offset=offset)
        return {"success": True, "data": rows, "total": total, "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/cables", status_code=201)
def api_create_fiber_cable(body: FiberCableCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="create", resource_type="rack", allow_single_active_fallback=False)
        _enforce_opt_loc(conn, user, body.a_location_id)
        _enforce_opt_loc(conn, user, body.z_location_id)
        pl = body.model_dump()
        pl["site_id"] = str(site["id"])
        return {"success": True, "data": fiber_service.create_cable(conn, **pl), "message": "Fiber cable created"}
    return _fiber_run(_op)

@router.get("/fiber/cables/{cable_id}")
def api_get_fiber_cable(cable_id: str, user=require_role("Viewer")):
    def _op(conn):
        c = fiber_service.get_cable(conn, cable_id)
        rack_scope_service.enforce_loaded_resource(user, c, "rack", "view", conn=conn)
        return {"success": True, "data": c, "message": ""}
    return _fiber_run(_op)

@router.delete("/fiber/cables/{cable_id}")
def api_delete_fiber_cable(cable_id: str, user=require_role("Operator")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_cable(conn, cable_id), "rack", "delete", conn=conn)
        return {"success": True, "data": fiber_service.delete_cable(conn, cable_id), "message": "Fiber cable deleted"}
    return _fiber_run(_op)

@router.get("/fiber/cables/{cable_id}/cores")
def api_list_fiber_cable_cores(cable_id: str, user=require_role("Viewer")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_cable(conn, cable_id), "rack", "view", conn=conn)
        return {"success": True, "data": fiber_service.list_cable_cores(conn, cable_id), "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/cables/{cable_id}/route-segments", status_code=201)
def api_add_cable_route_segment(cable_id: str, body: FiberRouteSegmentInput, user=require_role("Operator")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_cable(conn, cable_id), "rack", "update", conn=conn)
        _enforce_opt_loc(conn, user, body.location_id)
        return {"success": True, "data": fiber_service.add_route_segment(conn, cable_id=cable_id, **body.model_dump()), "message": "Route segment added"}
    return _fiber_run(_op)

@router.get("/fiber/endpoints")
def api_list_fiber_endpoints(
    site_id: str = Query("", max_length=128),
    endpoint_kind: str = Query("", max_length=32),
    keyword: str = Query("", max_length=160),
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user=require_role("Viewer"),
):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        rows, total = fiber_service.list_endpoints_page(conn, site_id=site_id or None, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, endpoint_kind=endpoint_kind, keyword=keyword, limit=limit, offset=offset)
        return {"success": True, "data": rows, "total": total, "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/endpoints", status_code=201)
def api_create_fiber_endpoint(body: FiberEndpointCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="create", resource_type="rack", allow_single_active_fallback=False)
        if body.core_id:
            rack_scope_service.enforce_loaded_resource(user, fiber_service.get_core(conn, body.core_id), "rack", "update", conn=conn)
        if body.enclosure_id:
            rack_scope_service.enforce_loaded_resource(user, fiber_service.get_enclosure(conn, body.enclosure_id), "rack", "update", conn=conn)
        _enforce_opt_dev(conn, user, body.device_id)
        return {"success": True, "data": fiber_service.create_endpoint(conn, **{**body.model_dump(), "site_id": str(site["id"])}), "message": "Fiber endpoint created"}
    return _fiber_run(_op)

@router.delete("/fiber/endpoints/{endpoint_id}")
def api_delete_fiber_endpoint(endpoint_id: str, user=require_role("Operator")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_endpoint(conn, endpoint_id), "rack", "delete", conn=conn)
        return {"success": True, "data": fiber_service.delete_endpoint(conn, endpoint_id), "message": "Fiber endpoint deleted"}
    return _fiber_run(_op)

@router.get("/fiber/connections")
def api_list_fiber_connections(
    site_id: str = Query("", max_length=128),
    keyword: str = Query("", max_length=160),
    limit: int | None = Query(None, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user=require_role("Viewer"),
):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        rows, total = fiber_service.list_connections_page(conn, site_id=site_id or None, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, keyword=keyword, limit=limit, offset=offset)
        return {"success": True, "data": rows, "total": total, "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/connections", status_code=201)
def api_create_fiber_connection(body: FiberConnectionCreate, user=require_role("Operator")):
    def _op(conn):
        src_ep = fiber_service.get_endpoint(conn, body.src_endpoint_id)
        rack_scope_service.enforce_loaded_resource(user, src_ep, "rack", "update", conn=conn)
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_endpoint(conn, body.dst_endpoint_id), "rack", "update", conn=conn)
        eff_site = str(rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="create", resource_type="rack", allow_single_active_fallback=False)["id"]) if body.site_id else str(src_ep["site_id"])
        return {"success": True, "data": fiber_service.create_connection(conn, **{**body.model_dump(), "site_id": eff_site}), "message": "Fiber connection created"}
    return _fiber_run(_op)

@router.delete("/fiber/connections/{connection_id}")
def api_delete_fiber_connection(connection_id: str, user=require_role("Operator")):
    def _op(conn):
        ex = fiber_service.get_connection(conn, connection_id)
        for res in (ex, fiber_service.get_endpoint(conn, ex["src_endpoint_id"]), fiber_service.get_endpoint(conn, ex["dst_endpoint_id"])):
            rack_scope_service.enforce_loaded_resource(user, res, "rack", "delete", conn=conn)
        return {"success": True, "data": fiber_service.delete_connection(conn, connection_id), "message": "Fiber connection deleted"}
    return _fiber_run(_op)

@router.get("/fiber/trace")
def api_trace_fiber_path(
    start_endpoint_id: Optional[str] = Query(None, max_length=128), interface_id: Optional[str] = Query(None, max_length=128),
    channel: str = Query("single", max_length=64), direction: str = Query("forward", max_length=16),
    max_depth: int = Query(32, ge=1, le=128), max_paths: int = Query(8, ge=1, le=64), user=require_role("Viewer"),
):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        if start_endpoint_id:
            start_ep = fiber_service.get_endpoint(conn, start_endpoint_id)
        elif interface_id:
            start_ep = fiber_service.find_endpoint_by_interface(conn, interface_id=interface_id, channel=channel)
        else:
            raise fiber_service.FiberError("INVALID_TRACE_START", "start_endpoint_id or interface_id is required", status_code=422)
        rack_scope_service.enforce_loaded_resource(user, start_ep, "rack", "view", conn=conn)
        trace = fiber_service.trace_optical_path(conn, start_endpoint_id=start_ep["id"], direction=direction, max_depth=max_depth, max_paths=max_paths, allowed_site_ids=sc.site_ids, tenant_id=sc.tenant_id, include_scope_diagnostics=False)
        return {"success": True, "data": trace, "message": ""}
    return _fiber_run(_op)

@router.get("/fiber/circuits")
def api_list_fiber_circuits(site_id: str = Query("", max_length=128), user=require_role("Viewer")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        return {"success": True, "data": fiber_service.list_circuits(conn, site_id=site_id or None, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids), "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/circuits", status_code=201)
def api_create_fiber_circuit(body: FiberCircuitCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="create", resource_type="rack", allow_single_active_fallback=False)
        for ep_id in (body.endpoint_a_id, body.endpoint_z_id):
            if ep_id:
                rack_scope_service.enforce_loaded_resource(user, fiber_service.get_endpoint(conn, ep_id), "rack", "view", conn=conn)
        for cab_id in body.cable_ids:
            rack_scope_service.enforce_loaded_resource(user, fiber_service.get_cable(conn, cab_id), "rack", "view", conn=conn)
        return {"success": True, "data": fiber_service.create_circuit(conn, **{**body.model_dump(), "site_id": str(site["id"])}), "message": "Fiber circuit created"}
    return _fiber_run(_op)

@router.get("/fiber/circuits/{circuit_id}/impact")
def api_get_fiber_circuit_impact(circuit_id: str, user=require_role("Viewer")):
    def _op(conn):
        rack_scope_service.enforce_loaded_resource(user, fiber_service.get_circuit(conn, circuit_id), "rack", "view", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        return {"success": True, "data": fiber_service.get_circuit_impact(conn, circuit_id, allowed_site_ids=sc.site_ids, tenant_id=sc.tenant_id), "message": ""}
    return _fiber_run(_op)

@router.post("/fiber/measurements", status_code=201)
def api_record_fiber_measurement(body: FiberMeasurementCreate, user=require_role("Operator")):
    def _op(conn):
        res_site, res_tenant = body.site_id, str(user.get("tenant_id") or "tenant-default")
        if body.site_id:
            site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=body.site_id, action="update", resource_type="rack", allow_single_active_fallback=False)
            res_site, res_tenant = str(site["id"]), str(site.get("tenant_id") or res_tenant)
        else:
            sc = rack_scope_service.allowed_rack_scope(conn, user, "update")
            if sc.site_ids is not None and not sc.site_ids:
                raise HTTPException(status_code=403, detail="Insufficient permission for fiber measurements")
        return {"success": True, "data": fiber_service.record_measurement(conn, **{**body.model_dump(), "site_id": res_site, "tenant_id": res_tenant}), "message": "Fiber measurement recorded"}
    return _fiber_run(_op)

@router.get("/fiber/mismatches")
def api_fiber_lldp_mismatches(site_id: str = Query("", max_length=128), interface_id: Optional[str] = Query(None, max_length=128), start_endpoint_id: Optional[str] = Query(None, max_length=128), user=require_role("Viewer")):
    try:
        fiber_service._require_fiber_topology_license()
    except fiber_service.FiberError as exc:
        raise _fiber_http_exception(exc) from exc

    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        if start_endpoint_id:
            rack_scope_service.enforce_loaded_resource(user, fiber_service.get_endpoint(conn, start_endpoint_id), "rack", "view", conn=conn)
        elif interface_id:
            rack_scope_service.enforce_loaded_resource(user, fiber_service.find_endpoint_by_interface(conn, interface_id=interface_id), "rack", "view", conn=conn)
        return {"success": True, "data": fiber_service.summarize_lldp_fiber_mismatches(conn, site_id=site_id or None, interface_id=interface_id, start_endpoint_id=start_endpoint_id, allowed_site_ids=sc.site_ids, tenant_id=sc.tenant_id), "message": ""}
    return _fiber_run(_op)
