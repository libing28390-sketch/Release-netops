"""odf.py — ODF 光纤配线架 CMDB REST API."""
from __future__ import annotations
import csv
import io
import json
from typing import Any, Optional
from core.rbac import require_role
from core.read_cache import RACK_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from services import odf_service, rack_placement_service, rack_scope_service, rack_service
router = APIRouter()

def _invalidate_odf_caches() -> None:
    invalidate_read_cache("odf_page")
    invalidate_read_cache("rack_page")

class OdfFrameCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    site_id: str = Field(default='', max_length=50)
    frame_code: str = Field(default='', max_length=64)
    vendor: str = Field(default='Huawei', max_length=80)
    model: str = Field(default='GPX147-576F', max_length=120)
    floor: str = Field(default='', max_length=100)
    room: str = Field(default='', max_length=100)
    row: str = Field(default='', max_length=50)
    rack_id: str = Field(default='', max_length=50)
    tray_count: int = Field(default=12, ge=1, le=24)
    ports_per_tray: int = Field(default=48, ge=12, le=96)
    connector_type: str = Field(default='LC/UPC', max_length=24)
    fiber_mode: str = Field(default='OS2', max_length=24)
    status: str = Field(default='active', max_length=24)
    remarks: str = Field(default='', max_length=1000)

class OdfFrameUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    site_id: Optional[str] = Field(default=None, max_length=50)
    frame_code: Optional[str] = Field(default=None, max_length=64)
    vendor: Optional[str] = Field(default=None, max_length=80)
    model: Optional[str] = Field(default=None, max_length=120)
    floor: Optional[str] = Field(default=None, max_length=100)
    room: Optional[str] = Field(default=None, max_length=100)
    row: Optional[str] = Field(default=None, max_length=50)
    rack_id: Optional[str] = Field(default=None, max_length=50)
    connector_type: Optional[str] = Field(default=None, max_length=24)
    fiber_mode: Optional[str] = Field(default=None, max_length=24)
    status: Optional[str] = Field(default=None, max_length=24)
    remarks: Optional[str] = Field(default=None, max_length=1000)

class OdfTrayUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=160)
    port_count: Optional[int] = Field(default=None, ge=1, le=96)
    fiber_mode: Optional[str] = Field(default=None, max_length=24)
    connector_type: Optional[str] = Field(default=None, max_length=24)
    status: Optional[str] = Field(default=None, max_length=24)
    remarks: Optional[str] = Field(default=None, max_length=500)

class OdfPortUpsert(BaseModel):
    status: str = Field(default='occupied', max_length=24)
    allocation_state: Optional[str] = Field(default=None, max_length=24)
    fault_flag: Optional[bool] = None
    fault_reason: Optional[str] = Field(default=None, max_length=500)
    signal_status: Optional[str] = Field(default=None, max_length=24)
    fiber_type: str = Field(default='', max_length=24)
    connector_type: str = Field(default='', max_length=24)
    a_device_id: str = Field(default='', max_length=64)
    a_device_name: str = Field(default='', max_length=160)
    a_interface_name: str = Field(default='', max_length=120)
    a_rack_name: str = Field(default='', max_length=120)
    z_endpoint_type: str = Field(default='device', max_length=24)
    z_device_id: str = Field(default='', max_length=64)
    z_device_name: str = Field(default='', max_length=160)
    z_interface_name: str = Field(default='', max_length=120)
    z_odf_frame_id: str = Field(default='', max_length=50)
    z_odf_port_code: str = Field(default='', max_length=48)
    z_peer_label: str = Field(default='', max_length=200)
    cable_tag: str = Field(default='', max_length=120)
    circuit_id: str = Field(default='', max_length=120)
    attenuation_db: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    remarks: str = Field(default='', max_length=1000)
    pair_next: bool = False
    allow_overwrite: bool = True

class OdfPortFaultPatch(BaseModel):
    fault_flag: bool
    fault_reason: str = Field(default='', max_length=500)


class StaticPortUpsert(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=128)
    interface_name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default='', max_length=500)
    interface_type: str = Field(default='', max_length=64)
    port_type: str = Field(default='', max_length=64)
    media_type: str = Field(default='', max_length=64)
    speed_mbps: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    mac_address: str = Field(default='', max_length=64)
    mtu: Optional[int] = Field(default=None, ge=1, le=65535)
    duplex: str = Field(default='', max_length=32)
    interface_role: str = Field(default='', max_length=32)
    source_ref: str = Field(default='', max_length=200)

def _enforce_frame_scope(user, frame: dict, action: str, *, conn=None) -> None:
    rack_scope_service.enforce_loaded_rack(user, frame, action, conn=conn)

def _odf_http_exception(exc: ValueError, *, default_status: int = 400) -> HTTPException:
    if isinstance(exc, (odf_service.OdfServiceError, rack_placement_service.RackPlacementError)):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, "details": exc.details})
    msg = str(exc) or "ODF operation failed"
    return HTTPException(status_code=404 if "not found" in msg.casefold() else default_status, detail=msg)

def _enforce_bound_rack_for_odf(conn, user, rack_id: str, expected_site_id: str) -> None:
    rid = str(rack_id or "").strip()
    if not rid:
        return
    bound = rack_service.get_rack(conn, rid)
    rack_scope_service.enforce_loaded_rack(user, bound, "update", conn=conn)
    if str(bound.get("site_id") or "").strip() != str(expected_site_id or "").strip():
        raise HTTPException(status_code=422, detail={"code": "ODF_RACK_SITE_MISMATCH", "message": "Bound rack does not belong to the ODF frame site"})

def _actor(user) -> str:
    return str(user.get('username') or user.get('user_id') or 'operator') if isinstance(user, dict) else 'operator'

def _odf_run(fn, *, ensure_tables: bool = True, default_status: int = 400, map_404: bool = False):
    conn = get_db_connection()
    try:
        if ensure_tables:
            odf_service.ensure_odf_tables(conn)
        return fn(conn)
    except HTTPException:
        raise
    except ValueError as exc:
        if map_404:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise _odf_http_exception(exc, default_status=default_status) from exc
    finally:
        conn.close()

@router.get("/odf/frames")
def api_list_odf_frames(site_id: str = Query('', max_length=64), keyword: str = Query('', max_length=200), user=require_role("Viewer")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        ck = f"frames:{sc.cache_key}:{site_id}:{keyword}"
        hit, cached = read_cache.get("odf_page", ck)
        if hit:
            return cached
        resp = {"success": True, "data": odf_service.list_odf_frames(conn, site_id=site_id, keyword=keyword, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids), "message": ""}
        read_cache.set("odf_page", ck, resp, RACK_CACHE_TTL_SECONDS)
        return resp
    return _odf_run(_op)

@router.get("/odf/stats")
def api_odf_stats(user=require_role("Viewer")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        ck = f"stats:{sc.cache_key}"
        hit, cached = read_cache.get("odf_page", ck)
        if hit:
            return cached
        resp = {"success": True, "data": odf_service.get_odf_stats(conn, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids), "message": ""}
        read_cache.set("odf_page", ck, resp, RACK_CACHE_TTL_SECONDS)
        return resp
    return _odf_run(_op)

@router.get("/odf/trace")
def api_trace_odf(q: str = Query('', max_length=200), limit: int = Query(100, ge=1, le=200), user=require_role("Viewer")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        return {"success": True, "data": odf_service.trace_odf_links(conn, query=q, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, limit=limit), "message": ""}
    return _odf_run(_op)

@router.get("/odf/path-trace")
def api_trace_odf_optical_path(
    frame_id: str = Query(..., min_length=1, max_length=50), port_code: str = Query('', max_length=48),
    tray_no: Optional[int] = Query(None, ge=1, le=24), port_no: Optional[int] = Query(None, ge=1, le=96),
    direction: str = Query('both', max_length=16), max_hops: int = Query(16, ge=1, le=64), user=require_role("Viewer"),
):
    def _op(conn):
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, frame_id), "view", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        return {"success": True, "data": odf_service.trace_optical_path(conn, frame_id=frame_id, port_code=port_code, tray_no=tray_no, port_no=port_no, direction=direction, max_hops=max_hops, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids), "message": ""}
    return _odf_run(_op)

@router.get("/odf/lookup/devices")
def api_lookup_odf_devices(q: str = Query('', max_length=120), limit: int = Query(80, ge=1, le=200), user=require_role("Viewer")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        return {"success": True, "data": odf_service.lookup_bindable_devices(conn, keyword=q, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, limit=limit), "message": ""}
    return _odf_run(_op, ensure_tables=False)

@router.get("/odf/lookup/devices/{device_id}/interfaces")
def api_lookup_odf_device_interfaces(device_id: str, user=require_role("Viewer")):
    def _op(conn):
        row = conn.execute(
            "SELECT d.id AS device_id, d.asset_id, d.device_group_id, COALESCE(NULLIF(s.tenant_id, ''), NULLIF(d.tenant_id, ''), 'tenant-default') AS site_tenant_id, "
            "COALESCE(NULLIF(s.id, ''), NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), '') AS site_id FROM devices d "
            "LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) WHERE d.id = ?",
            (str(device_id or "").strip(),),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Device not found")
        rack_scope_service.enforce_loaded_resource(user, dict(row), "rack", "view", conn=conn)
        return {"success": True, "data": odf_service.lookup_device_interfaces(conn, device_id), "message": ""}
    return _odf_run(_op, ensure_tables=False)

@router.post("/odf/frames", status_code=201)
def api_create_odf_frame(body: OdfFrameCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=str(body.site_id or ""), action="create", resource_type="rack", allow_single_active_fallback=True)
        _enforce_bound_rack_for_odf(conn, user, body.rack_id, site["id"])
        detail = odf_service.create_odf_frame(conn, **{**body.model_dump(), "site_id": site["id"]})
        _invalidate_odf_caches()
        return {"success": True, "data": detail, "message": "ODF frame created"}
    return _odf_run(_op)

@router.get("/odf/frames/{frame_id}/detail")
def api_get_odf_frame_detail(frame_id: str, user=require_role("Viewer")):
    def _op(conn):
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, frame_id), "view", conn=conn)
        ck = f"detail:{frame_id}"
        hit, cached = read_cache.get("odf_page", ck)
        if hit:
            return cached
        resp = {"success": True, "data": odf_service.get_odf_frame_detail(conn, frame_id), "message": ""}
        read_cache.set("odf_page", ck, resp, RACK_CACHE_TTL_SECONDS)
        return resp
    return _odf_run(_op, map_404=True)

@router.put("/odf/frames/{frame_id}")
def api_update_odf_frame(frame_id: str, body: OdfFrameUpdate, user=require_role("Operator")):
    def _op(conn):
        ex = odf_service.get_odf_frame(conn, frame_id)
        _enforce_frame_scope(user, ex, "update", conn=conn)
        pl = body.model_dump(exclude_unset=True)
        eff_site = str(ex.get("site_id") or "").strip()
        site_changed = "site_id" in pl and pl["site_id"] is not None
        if site_changed:
            eff_site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=str(pl["site_id"]), action="update", resource_type="rack", allow_single_active_fallback=False)["id"]
            pl["site_id"] = eff_site
        rack_changed = "rack_id" in pl and pl["rack_id"] is not None
        eff_rack = str(pl["rack_id"]).strip() if rack_changed else str(ex.get("rack_id") or "").strip()
        if eff_rack and (rack_changed or site_changed):
            _enforce_bound_rack_for_odf(conn, user, eff_rack, eff_site)
        detail = odf_service.update_odf_frame(conn, frame_id, **pl)
        _invalidate_odf_caches()
        return {"success": True, "data": detail, "message": "ODF frame updated"}
    return _odf_run(_op)

@router.delete("/odf/frames/{frame_id}")
def api_delete_odf_frame(frame_id: str, force: bool = Query(False), user=require_role("Operator")):
    def _op(conn):
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, frame_id), "delete", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        odf_service.delete_odf_frame(conn, frame_id, force=force, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids)
        _invalidate_odf_caches()
        return {"success": True, "data": None, "message": "ODF frame deleted"}
    return _odf_run(_op, default_status=409)

@router.put("/odf/trays/{tray_id}")
def api_update_odf_tray(tray_id: str, body: OdfTrayUpdate, user=require_role("Operator")):
    def _op(conn):
        row = conn.execute("SELECT frame_id FROM odf_trays WHERE id = ?", (tray_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="ODF tray not found")
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, row['frame_id'] if hasattr(row, 'keys') else row[0]), "update", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        tray = odf_service.update_odf_tray(conn, tray_id, tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, **body.model_dump(exclude_unset=True))
        _invalidate_odf_caches()
        return {"success": True, "data": tray, "message": "ODF tray updated"}
    return _odf_run(_op)

@router.put("/odf/frames/{frame_id}/ports/{tray_no}/{port_no}")
def api_upsert_odf_port(frame_id: str, body: OdfPortUpsert, tray_no: int = Path(..., ge=1, le=24), port_no: int = Path(..., ge=1, le=96), user=require_role("Operator")):
    def _op(conn):
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, frame_id), "update", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        saved = odf_service.upsert_odf_port(conn, frame_id=frame_id, tray_no=tray_no, port_no=port_no, updated_by=_actor(user), tenant_id=sc.tenant_id, allowed_site_ids=sc.site_ids, **body.model_dump())
        _invalidate_odf_caches()
        return {"success": True, "data": saved, "message": "ODF port updated"}
    return _odf_run(_op)

@router.patch("/odf/frames/{frame_id}/ports/{tray_no}/{port_no}/fault")
def api_patch_odf_port_fault(frame_id: str, body: OdfPortFaultPatch, tray_no: int = Path(..., ge=1, le=24), port_no: int = Path(..., ge=1, le=96), user=require_role("Operator")):
    def _op(conn):
        _enforce_frame_scope(user, odf_service.get_odf_frame(conn, frame_id), "update", conn=conn)
        saved = odf_service.set_odf_port_fault(conn, frame_id=frame_id, tray_no=tray_no, port_no=port_no, fault_flag=body.fault_flag, fault_reason=body.fault_reason, updated_by=_actor(user))
        _invalidate_odf_caches()
        return {"success": True, "data": saved, "message": "ODF port fault updated"}
    return _odf_run(_op)


def _parse_static_port_csv(text: str) -> list[dict[str, Any]]:
    cleaned = text.lstrip('\ufeff')
    if not cleaned.strip():
        raise HTTPException(status_code=422, detail={"code": "EMPTY_IMPORT_BATCH", "message": "CSV 内容为空", "details": {"error_code": "EMPTY_IMPORT_BATCH"}})
    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise HTTPException(status_code=422, detail={"code": "INVALID_CSV", "message": "CSV 缺少表头", "details": {"error_code": "INVALID_CSV"}})
    rows: list[dict[str, Any]] = []
    for raw in reader:
        norm = {str(k or '').strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k is not None}
        if not any(str(v or '').strip() for v in norm.values()):
            continue
        rows.append(norm)
    return rows


async def _extract_static_port_import_items(request: Request) -> list[Any]:
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype in ("text/csv", "application/csv", "text/plain"):
        raw_bytes = await request.body()
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_ENCODING", "message": "CSV 必须使用 UTF-8 编码"}) from exc
        return _parse_static_port_csv(text)
    if ctype == "multipart/form-data":
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=422, detail={"code": "MISSING_CSV_FILE", "message": "multipart 导入需要提供 file 字段"})
        raw_bytes = await upload.read()
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_ENCODING", "message": "CSV 必须使用 UTF-8 编码"}) from exc
        return _parse_static_port_csv(text)
    try:
        payload = await request.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_JSON", "message": "无效的 JSON 请求体"}) from exc
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if isinstance(payload.get("csv_content"), str):
            return _parse_static_port_csv(payload["csv_content"])
        for key in ("ports", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    raise HTTPException(
        status_code=422,
        detail={"code": "INVALID_IMPORT_PAYLOAD", "message": "请提供 JSON 数组、{ports: [...]}、{items: [...]} 或 CSV 内容"},
    )


def _static_port_device_authorizer(user):
    def _auth(conn, dev_row: dict[str, Any]) -> None:
        rack_scope_service.enforce_loaded_resource(user, dev_row, "rack", "update", conn=conn)
    return _auth


@router.get("/odf/static-ports")
def api_list_static_ports(
    device_id: str = Query('', max_length=128),
    site_id: str = Query('', max_length=64),
    keyword: str = Query('', max_length=200),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user=require_role("Viewer"),
):
    def _op(conn):
        if device_id.strip():
            dev_map = odf_service._load_scoped_devices_map(conn, [device_id.strip()])
            dev = dev_map.get(device_id.strip())
            if dev is None:
                raise HTTPException(status_code=404, detail="Device not found")
            rack_scope_service.enforce_loaded_resource(user, dev, "rack", "view", conn=conn)
        sc = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items, total = odf_service.list_static_ports(
            conn,
            device_id=device_id,
            site_id=site_id,
            keyword=keyword,
            limit=limit,
            offset=offset,
            tenant_id=sc.tenant_id,
            allowed_site_ids=sc.site_ids,
        )
        return {"success": True, "data": items, "total": total, "message": ""}
    return _odf_run(_op, ensure_tables=False)


@router.post("/odf/static-ports", status_code=201)
def api_register_static_port(body: StaticPortUpsert, user=require_role("Operator")):
    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "update")
        saved = odf_service.register_static_port(
            conn,
            payload=body.model_dump(),
            updated_by=_actor(user),
            tenant_id=sc.tenant_id,
            allowed_site_ids=sc.site_ids,
            device_authorizer=_static_port_device_authorizer(user),
        )
        _invalidate_odf_caches()
        return {"success": True, "data": saved, "message": "Static port registered"}
    return _odf_run(_op, ensure_tables=False)


@router.post("/odf/static-ports/import")
async def api_import_static_ports(request: Request, user=require_role("Operator")):
    items = await _extract_static_port_import_items(request)

    def _op(conn):
        sc = rack_scope_service.allowed_rack_scope(conn, user, "update")
        result = odf_service.import_static_ports(
            conn,
            items=items,
            updated_by=_actor(user),
            tenant_id=sc.tenant_id,
            allowed_site_ids=sc.site_ids,
            device_authorizer=_static_port_device_authorizer(user),
        )
        _invalidate_odf_caches()
        return {"success": True, "data": result, "message": "Static ports imported"}
    return _odf_run(_op, ensure_tables=False)
