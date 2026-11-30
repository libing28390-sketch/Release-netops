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
    if isinstance(exc, fiber_service.FiberError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )
    if isinstance(exc, location_service.LocationError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )
    message = str(exc) or "Fiber operation failed"
    lowered = message.casefold()
    if "not found" in lowered:
        return HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": message})
    return HTTPException(status_code=422, detail={"code": "FIBER_VALIDATION_ERROR", "message": message})


def _enforce_optional_location_scope(conn, user: dict, location_id: str | None, action: str = "view") -> None:
    if not location_id:
        return
    loc = location_service.get_location(conn, str(location_id).strip())
    rack_scope_service.enforce_loaded_resource(user, loc, "rack", action, conn=conn)


def _enforce_optional_device_scope(conn, user: dict, device_id: str | None) -> None:
    norm = str(device_id or "").strip()
    if not norm:
        return
    row = conn.execute(
        """SELECT d.id AS device_id, d.asset_id, d.device_group_id,
                  COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), '') AS site_tenant_id,
                  COALESCE(NULLIF(s.id, ''), NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id
             FROM devices d
             LEFT JOIN physical_assets pa ON pa.id = d.asset_id
             LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
            WHERE d.id = ?""",
        (norm,),
    ).fetchone()
    if row is not None:
        rack_scope_service.enforce_loaded_resource(user, dict(row), "rack", "view", conn=conn)


@router.get("/fiber/enclosures")
def api_list_fiber_enclosures(
    site_id: str = Query("", max_length=128),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = fiber_service.list_enclosures(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/enclosures", status_code=201)
def api_create_fiber_enclosure(body: FiberEnclosureCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site = rack_scope_service.resolve_and_enforce_site(
            conn,
            user,
            site_id=body.site_id,
            action="create",
            resource_type="rack",
            allow_single_active_fallback=False,
        )
        _enforce_optional_location_scope(conn, user, body.location_id, "view")
        created = fiber_service.create_enclosure(
            conn,
            site_id=str(resolved_site["id"]),
            name=body.name,
            enclosure_code=body.enclosure_code,
            enclosure_type=body.enclosure_type,
            location_id=body.location_id,
            rack_id=body.rack_id,
            capacity_cores=body.capacity_cores,
            status=body.status,
            metadata=body.metadata,
        )
        return {"success": True, "data": created, "message": "Fiber enclosure created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/fiber/enclosures/{enclosure_id}")
def api_delete_fiber_enclosure(enclosure_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = fiber_service.get_enclosure(conn, enclosure_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "delete", conn=conn)
        result = fiber_service.delete_enclosure(conn, enclosure_id)
        return {"success": True, "data": result, "message": "Fiber enclosure deleted"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/cables")
def api_list_fiber_cables(
    site_id: str = Query("", max_length=128),
    keyword: str = Query("", max_length=160),
    fiber_mode: str = Query("", max_length=32),
    status: str = Query("", max_length=32),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = fiber_service.list_cables(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
            keyword=keyword,
            fiber_mode=fiber_mode,
            status=status,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/cables", status_code=201)
def api_create_fiber_cable(body: FiberCableCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site = rack_scope_service.resolve_and_enforce_site(
            conn,
            user,
            site_id=body.site_id,
            action="create",
            resource_type="rack",
            allow_single_active_fallback=False,
        )
        _enforce_optional_location_scope(conn, user, body.a_location_id, "view")
        _enforce_optional_location_scope(conn, user, body.z_location_id, "view")
        created = fiber_service.create_cable(
            conn,
            site_id=str(resolved_site["id"]),
            name=body.name,
            cable_code=body.cable_code,
            fiber_mode=body.fiber_mode,
            core_count=body.core_count,
            length_m=body.length_m,
            status=body.status,
            a_location_id=body.a_location_id,
            z_location_id=body.z_location_id,
            metadata=body.metadata,
            route_segments=[seg.model_dump() for seg in body.route_segments],
        )
        return {"success": True, "data": created, "message": "Fiber cable created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/cables/{cable_id}")
def api_get_fiber_cable(cable_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        cable = fiber_service.get_cable(conn, cable_id)
        rack_scope_service.enforce_loaded_resource(user, cable, "rack", "view", conn=conn)
        return {"success": True, "data": cable, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/fiber/cables/{cable_id}")
def api_delete_fiber_cable(cable_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        cable = fiber_service.get_cable(conn, cable_id)
        rack_scope_service.enforce_loaded_resource(user, cable, "rack", "delete", conn=conn)
        result = fiber_service.delete_cable(conn, cable_id)
        return {"success": True, "data": result, "message": "Fiber cable deleted"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/cables/{cable_id}/cores")
def api_list_fiber_cable_cores(cable_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        cable = fiber_service.get_cable(conn, cable_id)
        rack_scope_service.enforce_loaded_resource(user, cable, "rack", "view", conn=conn)
        cores = fiber_service.list_cable_cores(conn, cable_id)
        return {"success": True, "data": cores, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/cables/{cable_id}/route-segments", status_code=201)
def api_add_cable_route_segment(
    cable_id: str,
    body: FiberRouteSegmentInput,
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        cable = fiber_service.get_cable(conn, cable_id)
        rack_scope_service.enforce_loaded_resource(user, cable, "rack", "update", conn=conn)
        _enforce_optional_location_scope(conn, user, body.location_id, "view")
        seg = fiber_service.add_route_segment(
            conn,
            cable_id=cable_id,
            seq_no=body.seq_no,
            segment_kind=body.segment_kind,
            location_id=body.location_id,
            plan_id=body.plan_id,
            shared_duct_code=body.shared_duct_code,
            notes=body.notes,
        )
        return {"success": True, "data": seg, "message": "Route segment added"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/endpoints")
def api_list_fiber_endpoints(
    site_id: str = Query("", max_length=128),
    endpoint_kind: str = Query("", max_length=32),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = fiber_service.list_endpoints(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
            endpoint_kind=endpoint_kind,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/endpoints", status_code=201)
def api_create_fiber_endpoint(body: FiberEndpointCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site = rack_scope_service.resolve_and_enforce_site(
            conn,
            user,
            site_id=body.site_id,
            action="create",
            resource_type="rack",
            allow_single_active_fallback=False,
        )
        if body.core_id:
            core = fiber_service.get_core(conn, body.core_id)
            rack_scope_service.enforce_loaded_resource(user, core, "rack", "update", conn=conn)
        if body.enclosure_id:
            enc = fiber_service.get_enclosure(conn, body.enclosure_id)
            rack_scope_service.enforce_loaded_resource(user, enc, "rack", "update", conn=conn)
        _enforce_optional_device_scope(conn, user, body.device_id)

        created = fiber_service.create_endpoint(
            conn,
            site_id=str(resolved_site["id"]),
            endpoint_kind=body.endpoint_kind,
            label=body.label,
            device_id=body.device_id,
            interface_id=body.interface_id,
            odf_frame_id=body.odf_frame_id,
            odf_port_no=body.odf_port_no,
            enclosure_id=body.enclosure_id,
            enclosure_port_no=body.enclosure_port_no,
            port_face=body.port_face,
            channel=body.channel,
            core_id=body.core_id,
            end_side=body.end_side,
            status=body.status,
            metadata=body.metadata,
        )
        return {"success": True, "data": created, "message": "Fiber endpoint created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/fiber/endpoints/{endpoint_id}")
def api_delete_fiber_endpoint(endpoint_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        ep = fiber_service.get_endpoint(conn, endpoint_id)
        rack_scope_service.enforce_loaded_resource(user, ep, "rack", "delete", conn=conn)
        result = fiber_service.delete_endpoint(conn, endpoint_id)
        return {"success": True, "data": result, "message": "Fiber endpoint deleted"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/connections")
def api_list_fiber_connections(
    site_id: str = Query("", max_length=128),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = fiber_service.list_connections(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/connections", status_code=201)
def api_create_fiber_connection(body: FiberConnectionCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        src_ep = fiber_service.get_endpoint(conn, body.src_endpoint_id)
        rack_scope_service.enforce_loaded_resource(user, src_ep, "rack", "update", conn=conn)
        dst_ep = fiber_service.get_endpoint(conn, body.dst_endpoint_id)
        rack_scope_service.enforce_loaded_resource(user, dst_ep, "rack", "update", conn=conn)

        effective_site_id = str(src_ep["site_id"])
        if body.site_id:
            resolved_site = rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=body.site_id,
                action="create",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
            effective_site_id = str(resolved_site["id"])

        created = fiber_service.create_connection(
            conn,
            src_endpoint_id=body.src_endpoint_id,
            dst_endpoint_id=body.dst_endpoint_id,
            connection_type=body.connection_type,
            site_id=effective_site_id,
            is_exclusive=body.is_exclusive,
            attenuation_db=body.attenuation_db,
            metadata=body.metadata,
        )
        return {"success": True, "data": created, "message": "Fiber connection created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/fiber/connections/{connection_id}")
def api_delete_fiber_connection(connection_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = fiber_service.get_connection(conn, connection_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "delete", conn=conn)
        src_ep = fiber_service.get_endpoint(conn, existing["src_endpoint_id"])
        rack_scope_service.enforce_loaded_resource(user, src_ep, "rack", "delete", conn=conn)
        dst_ep = fiber_service.get_endpoint(conn, existing["dst_endpoint_id"])
        rack_scope_service.enforce_loaded_resource(user, dst_ep, "rack", "delete", conn=conn)
        result = fiber_service.delete_connection(conn, connection_id)
        return {"success": True, "data": result, "message": "Fiber connection deleted"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/trace")
def api_trace_fiber_path(
    start_endpoint_id: Optional[str] = Query(None, max_length=128),
    interface_id: Optional[str] = Query(None, max_length=128),
    channel: str = Query("single", max_length=64),
    direction: str = Query("forward", max_length=16),
    max_depth: int = Query(32, ge=1, le=128),
    max_paths: int = Query(8, ge=1, le=64),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        if start_endpoint_id:
            start_ep = fiber_service.get_endpoint(conn, start_endpoint_id)
        elif interface_id:
            start_ep = fiber_service.find_endpoint_by_interface(conn, interface_id=interface_id, channel=channel)
        else:
            raise fiber_service.FiberError(
                "INVALID_TRACE_START",
                "start_endpoint_id or interface_id is required",
                status_code=422,
            )
        rack_scope_service.enforce_loaded_resource(user, start_ep, "rack", "view", conn=conn)
        trace = fiber_service.trace_optical_path(
            conn,
            start_endpoint_id=start_ep["id"],
            direction=direction,
            max_depth=max_depth,
            max_paths=max_paths,
            allowed_site_ids=scope.site_ids,
            tenant_id=scope.tenant_id,
            include_scope_diagnostics=False,
        )
        return {"success": True, "data": trace, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/circuits")
def api_list_fiber_circuits(
    site_id: str = Query("", max_length=128),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = fiber_service.list_circuits(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/circuits", status_code=201)
def api_create_fiber_circuit(body: FiberCircuitCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site = rack_scope_service.resolve_and_enforce_site(
            conn,
            user,
            site_id=body.site_id,
            action="create",
            resource_type="rack",
            allow_single_active_fallback=False,
        )
        for ep_id in (body.endpoint_a_id, body.endpoint_z_id):
            if ep_id:
                ep = fiber_service.get_endpoint(conn, ep_id)
                rack_scope_service.enforce_loaded_resource(user, ep, "rack", "view", conn=conn)
        for cab_id in body.cable_ids:
            cab = fiber_service.get_cable(conn, cab_id)
            rack_scope_service.enforce_loaded_resource(user, cab, "rack", "view", conn=conn)
        created = fiber_service.create_circuit(
            conn,
            site_id=str(resolved_site["id"]),
            name=body.name,
            circuit_code=body.circuit_code,
            role=body.role,
            status=body.status,
            endpoint_a_id=body.endpoint_a_id,
            endpoint_z_id=body.endpoint_z_id,
            core_ids=body.core_ids,
            cable_ids=body.cable_ids,
            metadata=body.metadata,
        )
        return {"success": True, "data": created, "message": "Fiber circuit created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/circuits/{circuit_id}/impact")
def api_get_fiber_circuit_impact(circuit_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        circuit = fiber_service.get_circuit(conn, circuit_id)
        rack_scope_service.enforce_loaded_resource(user, circuit, "rack", "view", conn=conn)
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        impact = fiber_service.get_circuit_impact(
            conn,
            circuit_id,
            allowed_site_ids=scope.site_ids,
            tenant_id=scope.tenant_id,
        )
        return {"success": True, "data": impact, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/fiber/measurements", status_code=201)
def api_record_fiber_measurement(body: FiberMeasurementCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site_id = body.site_id
        resolved_tenant = str(user.get("tenant_id") or "tenant-default")
        if body.site_id:
            resolved_site = rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=body.site_id,
                action="update",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
            resolved_site_id = str(resolved_site["id"])
            resolved_tenant = str(resolved_site.get("tenant_id") or resolved_tenant)
        else:
            scope = rack_scope_service.allowed_rack_scope(conn, user, "update")
            if scope.site_ids is not None and not scope.site_ids:
                raise HTTPException(status_code=403, detail="Insufficient permission for fiber measurements")
        created = fiber_service.record_measurement(
            conn,
            target_type=body.target_type,
            target_id=body.target_id,
            loss_db=body.loss_db,
            direction=body.direction,
            wavelength_nm=body.wavelength_nm,
            unit=body.unit,
            source=body.source,
            site_id=resolved_site_id,
            tenant_id=resolved_tenant,
        )
        return {"success": True, "data": created, "message": "Fiber measurement recorded"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/fiber/mismatches")
def api_fiber_lldp_mismatches(
    site_id: str = Query("", max_length=128),
    interface_id: Optional[str] = Query(None, max_length=128),
    start_endpoint_id: Optional[str] = Query(None, max_length=128),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        if start_endpoint_id:
            ep = fiber_service.get_endpoint(conn, start_endpoint_id)
            rack_scope_service.enforce_loaded_resource(user, ep, "rack", "view", conn=conn)
        elif interface_id:
            ep = fiber_service.find_endpoint_by_interface(conn, interface_id=interface_id)
            rack_scope_service.enforce_loaded_resource(user, ep, "rack", "view", conn=conn)
        summary = fiber_service.summarize_lldp_fiber_mismatches(
            conn,
            site_id=site_id or None,
            interface_id=interface_id,
            start_endpoint_id=start_endpoint_id,
            allowed_site_ids=scope.site_ids,
            tenant_id=scope.tenant_id,
        )
        return {"success": True, "data": summary, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _fiber_http_exception(exc) from exc
    finally:
        conn.close()
