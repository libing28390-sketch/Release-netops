"""racks.py — Rack Management API."""
import logging
from typing import Any, List, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from core.rbac import require_role
from core.read_cache import RACK_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from database import get_db_connection
from schemas.schemas import (
    DeviceTypeCreate, DeviceTypeUpdate, RackCreate, RackDeviceCreate, RackDeviceUpdate,
    RackPlacementCreate, RackPlacementValidate, RackTypeCreate, RackTypeUpdate, RackUpdate,
)
from services import (
    location_service, rack_asset_resolver, rack_data_quality_service, rack_placement_service,
    rack_scope_service, rack_service, rack_spatial_import_service,
)
logger = logging.getLogger(__name__)
router = APIRouter()

class RackQualityIssueResolution(BaseModel):
    resolution_note: str = Field(default='', max_length=2000)
class RackSpatialImportRow(RackCreate):
    building: str = ""
    excel_row: int | None = Field(default=None, ge=1, strict=True)
class RackSpatialImportRequest(BaseModel):
    dry_run: bool = True
    racks: list[Any]
class RackBatchLayoutRequest(BaseModel):
    rack_ids: list[str] = Field(default_factory=list, max_length=100)
    include_ports: bool = False

_RACK_ERROR_RULES = (
    (("stack member not found",), "STACK_MEMBER_NOT_FOUND", 404),
    (("stack member already installed",), "STACK_MEMBER_ALREADY_INSTALLED", 409),
    (("stack member asset mismatch",), "STACK_MEMBER_ASSET_MISMATCH", 422),
    (("stack member not active",), "STACK_MEMBER_NOT_ACTIVE", 422),
    (("stack member is not active",), "STACK_MEMBER_NOT_ACTIVE", 422),
    (("stack member required",), "STACK_MEMBER_REQUIRED", 422),
    (("rack not found",), "RACK_NOT_FOUND", 404),
    (("rack type not found",), "RACK_TYPE_NOT_FOUND", 404),
    (("device type not found",), "DEVICE_TYPE_NOT_FOUND", 404),
    (("site not found",), "SITE_NOT_FOUND", 404),
    (("rack device not found",), "RACK_DEVICE_NOT_FOUND", 404),
    (("stack member", "已上架"), "STACK_MEMBER_ALREADY_INSTALLED", 409),
    (("stack member", "mismatch"), "STACK_MEMBER_ASSET_MISMATCH", 422),
    (("stack member id", "required"), "STACK_MEMBER_REQUIRED", 422),
    (("stack member id", "必须"), "STACK_MEMBER_REQUIRED", 422),
    (("cannot delete",), "RESOURCE_IN_USE", 409),
    (("in use",), "RESOURCE_IN_USE", 409),
    (("asset", "上架"), "ASSET_ALREADY_INSTALLED", 409),
    (("资产", "上架"), "ASSET_ALREADY_INSTALLED", 409),
    (("conflict",), "RACK_U_CONFLICT", 409),
    (("冲突",), "RACK_U_CONFLICT", 409),
)
def _ok(data: Any = None, message: str = "") -> dict:
    return {"success": True, "data": data, "message": message}
def _cached(key: str, build):
    hit, cached = read_cache.get('rack_page', key)
    if hit:
        return cached
    resp = build()
    read_cache.set('rack_page', key, resp, RACK_CACHE_TTL_SECONDS)
    return resp
def _rack_http_exception(exc: ValueError, *, default_status: int = 400) -> HTTPException:
    if isinstance(exc, (rack_placement_service.RackPlacementError, location_service.LocationError)):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, "details": exc.details})
    msg = str(exc) or "Rack operation failed"
    low = msg.casefold().replace("_", " ")
    code, status_code = next(((c, sc) for toks, c, sc in _RACK_ERROR_RULES if all(t in low for t in toks)), ("VALIDATION_ERROR", default_status))
    return HTTPException(status_code=status_code, detail={"code": code, "message": msg})
def _rack_internal_exception(operation: str) -> HTTPException:
    return HTTPException(status_code=500, detail={"code": "RACK_INTERNAL_ERROR", "message": f"{operation} failed; see server logs"})
def _maybe_rack_conflict_http_exception(exc: Exception) -> HTTPException | None:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "idx_racks_name_dc" in text or ("unique" in text and "racks" in text and "name" in text):
        return HTTPException(status_code=409, detail={"code": "RACK_NAME_CONFLICT", "message": "当前站点下已存在同名机柜，请更换机柜名称"})
    if "unique" in text and "rack_code" in text:
        return HTTPException(status_code=409, detail={"code": "RACK_CODE_CONFLICT", "message": "机柜编码已存在，请更换机柜编码"})
    return None
def _db_run(fn, *, map_404: bool = False, default_status: int = 400, conflict_op: str | None = None, internal_op: str | None = None):
    conn = get_db_connection()
    try:
        return fn(conn)
    except HTTPException:
        raise
    except ValueError as exc:
        if map_404:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise _rack_http_exception(exc, default_status=default_status) from exc
    except Exception as exc:
        if conflict_op and (conflict := _maybe_rack_conflict_http_exception(exc)) is not None:
            raise conflict from exc
        if internal_op:
            logger.exception("%s failed", internal_op)
            raise _rack_internal_exception(internal_op) from exc
        raise
    finally:
        conn.close()
def _mut(fn, msg: str, *, conflict_op: str | None = None, internal_op: str | None = None):
    def _op(conn):
        data = fn(conn)
        invalidate_read_cache('rack_page')
        return _ok(data, msg)
    return _db_run(_op, conflict_op=conflict_op, internal_op=internal_op)
def _scoped_run(user: dict, fn):
    return _db_run(lambda conn: fn(conn, rack_scope_service.allowed_rack_scope(conn, user, "view")))
def _enforce_rack(conn, user: dict, rack_id: str, action: str) -> dict:
    rack = rack_service.get_rack(conn, rack_id)
    rack_scope_service.enforce_loaded_rack(user, rack, action, conn=conn if action in ("update", "delete") else None)
    return rack
def _enforce_placement_asset_and_member_scope(conn, user: dict, *, asset_id: str = "", stack_member_id: str = "", action: str = "update") -> None:
    aid, mid = str(asset_id or "").strip(), str(stack_member_id or "").strip()
    if aid:
        rack_scope_service.enforce_asset_scope(conn, user, aid, action)
    if mid:
        row = conn.execute("SELECT asset_id FROM asset_stack_members WHERE id = ? LIMIT 1", (mid,)).fetchone()
        if row:
            maid = str(row["asset_id"] if hasattr(row, "keys") else row[0]).strip()
            if maid and maid != aid:
                rack_scope_service.enforce_asset_scope(conn, user, maid, action)
def _enforce_placement_update_scope(conn, user: dict, existing: dict, body: RackDeviceUpdate) -> dict:
    old_rid = str(existing.get("rack_id") or "")
    _enforce_rack(conn, user, old_rid, "update")
    new_rid = str(body.rack_id or old_rid)
    if new_rid and new_rid != old_rid:
        _enforce_rack(conn, user, new_rid, "update")
    payload = body.model_dump(exclude_unset=True)
    if "asset_id" in payload or "stack_member_id" in payload:
        new_a, old_a = str(payload.get("asset_id") or "").strip(), str(existing.get("asset_id") or "").strip()
        new_m, old_m = str(payload.get("stack_member_id") or "").strip(), str(existing.get("stack_member_id") or "").strip()
        if old_a and "asset_id" in payload and old_a != new_a:
            rack_scope_service.enforce_asset_scope(conn, user, old_a, "update")
        if old_m and "stack_member_id" in payload and old_m != new_m:
            _enforce_placement_asset_and_member_scope(conn, user, stack_member_id=old_m, action="update")
        _enforce_placement_asset_and_member_scope(conn, user, asset_id=new_a, stack_member_id=new_m, action="update")
    return payload
def _filter_scoped_rack_ids(conn, scope, requested: list[str]) -> list[str]:
    if scope.site_ids is not None and not scope.site_ids:
        return []
    clauses, params = [f"r.id IN ({','.join('?' for _ in requested)})"], list(requested)
    if scope.tenant_id is not None:
        clauses.append("COALESCE(s.tenant_id, 'tenant-default') = ?"); params.append(scope.tenant_id)
    if scope.site_ids is not None:
        clauses.append(f"r.site_id IN ({','.join('?' for _ in scope.site_ids)})"); params.extend(scope.site_ids)
    rows = conn.execute(f"SELECT r.id FROM racks r LEFT JOIN sites s ON s.id = r.site_id WHERE {' AND '.join(clauses)}", tuple(params)).fetchall()
    return sorted(str(r['id'] if hasattr(r, 'keys') else r[0]) for r in rows)
def _cached_rack_batch(raw_ids: list[str], user: dict, key_prefix: str, build_fn):
    req = sorted({str(rid or '').strip() for rid in raw_ids if str(rid or '').strip()})[:100]
    if not req:
        return _ok({})
    return _scoped_run(user, lambda conn, scope: _cached(f"{key_prefix}:{scope.cache_key}:{','.join(req)}", lambda: (
        _ok(build_fn(conn, fids)) if (fids := _filter_scoped_rack_ids(conn, scope, req)) else _ok({})
    )))
def _rack_payload_with_reconciled_power(body: RackCreate) -> dict:
    payload, fs = body.model_dump(), getattr(body, "model_fields_set", set())
    eff = body.power_capacity_watts if "power_capacity_watts" in fs else (body.power_capacity_w if "power_capacity_w" in fs else body.power_capacity_watts)
    payload["power_capacity_watts"] = payload["power_capacity_w"] = eff
    return payload
def _rack_import_row_error(exc: Exception, row_number: int) -> HTTPException:
    if isinstance(exc, HTTPException):
        mapped, detail = exc, dict(exc.detail) if isinstance(exc.detail, dict) else {"code": "SITE_SCOPE_DENIED" if exc.status_code == 403 else "RACK_IMPORT_ERROR", "message": str(exc.detail)}
    elif isinstance(exc, ValueError):
        mapped = _rack_http_exception(exc)
        detail = dict(mapped.detail) if isinstance(mapped.detail, dict) else {"message": str(mapped.detail)}
    else:
        mapped = _maybe_rack_conflict_http_exception(exc) or _rack_internal_exception(f"Rack import row {row_number}")
        detail = dict(mapped.detail)
    detail["details"] = {**(detail["details"] if isinstance(detail.get("details"), dict) else {}), "row": row_number}
    return HTTPException(status_code=mapped.status_code, detail=detail)
def _parse_rack_spatial_import_rows(raw_rows: list[Any]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_rows):
        fb = idx + 1
        if not isinstance(raw, dict):
            raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "Each rack import row must be an object", "details": {"row": fb}})
        ev = raw.get("excel_row")
        try:
            src_row = int(ev) if not isinstance(ev, bool) and int(ev) >= 1 and float(ev) == int(ev) else fb
        except (TypeError, ValueError):
            src_row = fb
        try:
            irow = RackSpatialImportRow.model_validate(raw)
        except ValidationError as exc:
            first = (exc.errors(include_context=False) or [{}])[0]
            field, msg = ".".join(str(p) for p in first.get("loc", ()) if str(p)), str(first.get("msg") or "Invalid rack data")
            raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": f"{field}: {msg}" if field else msg, "details": {"row": src_row}}) from exc
        rack, bldg = RackCreate.model_validate(irow.model_dump(include=set(RackCreate.model_fields))), irow.building.strip()
        parsed.append({"row": irow.excel_row or src_row, "rack": rack, "building": bldg, "has_spatial_input": bool(bldg or str(rack.floor or "").strip() or str(rack.room or "").strip() or str(rack.location_id or "").strip())})
    return parsed
def _resolve_rack_import_site(conn, user: dict, item: dict[str, Any]) -> dict[str, Any]:
    rack: RackCreate = item["rack"]
    try:
        return rack_spatial_import_service.resolve_import_site(conn, user, site_id=str(rack.site_id or ""), datacenter=str(rack.datacenter or ""), has_spatial_input=item["has_spatial_input"])
    except Exception as exc:
        raise _rack_import_row_error(exc, item["row"]) from exc
# ─── Racks ────────────────────────────────────────────────────────────────────
@router.get("/racks")
def api_list_racks(site_id: str = Query('', description="Filter by site"), datacenter: str = Query('', include_in_schema=False), location_id: str = Query('', description="Filter by location subtree"), user=require_role("Viewer")):
    return _scoped_run(user, lambda conn, scope: _cached(f'list:{scope.cache_key}:{site_id}:{datacenter}:{location_id}', lambda: _ok(rack_service.list_racks(conn, site_id=site_id, datacenter=datacenter, location_id=location_id, tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids))))
@router.get("/racks/summary")
def api_list_rack_summaries(
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500), keyword: str = Query('', max_length=200),
    site_id: str = Query(''), location_id: str = Query('', max_length=128), direct_only: bool = Query(False),
    unassigned_only: bool = Query(False), floor: str = Query('', max_length=100), room: str = Query('', max_length=100),
    row: str = Query('', max_length=50), status: str = Query('', max_length=20),
    health: str = Query('', pattern='^(|healthy|offline|partial|unknown|empty|unmonitored)$'), _user=require_role("Viewer"),
):
    mon_flag = "1" if rack_service._is_monitoring_licensed() else "0"
    return _scoped_run(_user, lambda conn, scope: _cached(
        ':'.join(('summary', scope.cache_key, mon_flag, str(page), str(page_size), keyword, site_id, location_id, str(int(direct_only)), str(int(unassigned_only)), floor, room, row, status, health)),
        lambda: _ok(rack_service.list_rack_summaries(
            conn, page=page, page_size=page_size, keyword=keyword, site_id=site_id, location_id=location_id,
            direct_only=direct_only, unassigned_only=unassigned_only, floor=floor, room=room, row=row,
            status=status, health=health, tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids,
        )),
    ))
@router.get("/racks/stats")
def api_rack_stats(user=require_role("Viewer")):
    return _scoped_run(user, lambda conn, scope: _cached(f'stats:{scope.cache_key}', lambda: _ok(rack_service.get_rack_stats(conn, tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids))))
# ─── Rack Types ───────────────────────────────────────────────────────────────
@router.get("/rack-types")
def api_list_rack_types(_user=require_role("Viewer")):
    return _cached('rack-types', lambda: _db_run(lambda conn: _ok(rack_service.list_rack_types(conn))))
@router.get("/rack-types/{rack_type_id}")
def api_get_rack_type(rack_type_id: str, _user=require_role("Viewer")):
    return _db_run(lambda conn: _ok(rack_service.get_rack_type(conn, rack_type_id)), map_404=True)
@router.post("/rack-types")
def api_create_rack_type(body: RackTypeCreate, user=require_role("Operator")):
    return _mut(lambda conn: (rack_scope_service.enforce_catalog_write(conn, user, "create"), rack_service.create_rack_type(conn, **body.model_dump()))[1], "Rack type created", internal_op="Rack type creation")
@router.put("/rack-types/{rack_type_id}")
def api_update_rack_type(rack_type_id: str, body: RackTypeUpdate, user=require_role("Operator")):
    return _mut(lambda conn: (rack_scope_service.enforce_catalog_write(conn, user, "update"), rack_service.update_rack_type(conn, rack_type_id, **body.model_dump(exclude_unset=True)))[1], "Rack type updated")
@router.delete("/rack-types/{rack_type_id}")
def api_delete_rack_type(rack_type_id: str, user=require_role("Administrator")):
    return _mut(lambda conn: rack_service.delete_rack_type(conn, rack_type_id), "Rack type deleted")
@router.get("/racks/validate-u")
def api_validate_u_position(
    rack: str = Query('', description="Rack name or rack_code"), start_u: int = Query(..., description="Start U position"),
    u_height: int = Query(..., description="U height"), exclude_asset_id: str = Query('', description="Asset ID to exclude"),
    position: str = Query('front', description="front, rear, or full_depth"), mount_kind: str = Query('u_mount', description="Placement mount kind"),
    site_id: str = Query('', description="Optional site ID to disambiguate rack name"),
    rack_id: str = Query('', description="Optional rack ID"),
    _user=require_role("Viewer"),
):
    def _op(conn):
        norm_rack_id = rack_id.strip()
        norm_site_id = site_id.strip()
        rack_ref = norm_rack_id or rack.strip()
        if not rack_ref:
            return {"success": False, "reason": "请指定机柜名称或机柜 ID", "warnings": []}
        rack_row = rack_service.resolve_rack_reference(conn, rack_ref, site_id=norm_site_id)
        if not rack_row:
            return {"success": False, "reason": f"机柜 '{rack_ref}' 不存在"}
        rid = rack_row['id']
        _enforce_rack(conn, _user, rid, "view")
        norm_exclude_asset_id = exclude_asset_id.strip()
        ex_rows = (
            conn.execute(
                "SELECT id FROM rack_devices WHERE asset_id = ? AND rack_id = ? "
                "AND (stack_member_id IS NULL OR TRIM(stack_member_id) = '')",
                (norm_exclude_asset_id, rid),
            ).fetchall()
            if norm_exclude_asset_id
            else []
        )
        ex_device_id = ex_rows[0]['id'] if len(ex_rows) == 1 else ''
        res = rack_placement_service.validate(
            conn, rack_id=rid, device_type_id='', start_u=start_u,
            position=position, mount_kind=mount_kind, height_u=u_height,
            exclude_device_id=ex_device_id, check_asset=False,
        )
        return {"success": bool(res.get("valid")), "reason": '; '.join(res.get("errors") or []), "warnings": res.get("warnings") or []}
    return _db_run(_op)
@router.get("/racks/device-index")
def api_rack_device_index(rack_ids: str = Query('', max_length=4000, description="Comma-separated rack IDs (max 100)"), user=require_role("Viewer")):
    return _cached_rack_batch(rack_ids.split(','), user, "device-index", rack_service.list_rack_device_index)
@router.post("/racks/layouts/batch")
def api_get_rack_layouts_batch(body: RackBatchLayoutRequest, user=require_role("Viewer")):
    mon_flag = 1 if rack_service._is_monitoring_licensed() else 0
    return _cached_rack_batch(body.rack_ids, user, f"layouts-batch:{mon_flag}:{1 if body.include_ports else 0}", lambda conn, ids: rack_service.get_rack_layouts_batch(conn, ids, include_ports=body.include_ports))
@router.get("/racks/placements/search")
def api_search_rack_placements(
    q: str = Query('', max_length=200, description="Search keyword across rack placements and stack members"),
    keyword: str = Query('', max_length=200, include_in_schema=False), site_id: str = Query('', max_length=128),
    asset_id: str = Query('', max_length=128), limit: int = Query(100, ge=1, le=500), user=require_role("Viewer"),
):
    return _scoped_run(user, lambda conn, scope: _ok(rack_service.search_rack_placements(conn, keyword=(q or keyword or '').strip(), site_id=site_id.strip(), asset_id=asset_id.strip(), tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids, limit=limit)))
@router.get("/racks/{rack_id}")
def api_get_rack(rack_id: str, user=require_role("Viewer")):
    return _db_run(lambda conn: _ok(_enforce_rack(conn, user, rack_id, "view")), map_404=True)
@router.get("/racks/{rack_id}/quality-issues")
def api_list_rack_quality_issues(rack_id: str, status: str = Query('open', pattern='^(open|resolved|all)$'), issue_code: str = Query('', max_length=64), page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500), user=require_role("Viewer")):
    def _op(conn):
        _enforce_rack(conn, user, rack_id, "view")
        res = rack_data_quality_service.list_issues(conn, rack_id=rack_id, status=status, issue_code=issue_code, page=page, page_size=page_size)
        return _ok({**res, "summary": rack_data_quality_service.summarize(conn, rack_id=rack_id)})
    return _db_run(_op, map_404=True)
@router.post("/racks/{rack_id}/quality-issues/audit")
def api_audit_rack_quality(rack_id: str, user=require_role("Operator")):
    def _op(conn):
        _enforce_rack(conn, user, rack_id, "update")
        res = rack_data_quality_service.audit_rack(conn, rack_id, commit=True)
        invalidate_read_cache('rack_page')
        return _ok(res, "Rack data quality audit completed")
    return _db_run(_op, map_404=True)
@router.post("/rack-data-quality/audit")
def api_audit_rack_data_quality(rack_id: str = Query('', max_length=128), user=require_role("Operator")):
    def _op(conn):
        if rack_id:
            rack_scope_service.enforce_loaded_rack(user, rack_service.get_rack(conn, rack_id), "update")
            allowed = (str(rack_id),)
        else:
            scope = rack_scope_service.allowed_rack_scope(conn, user, "update")
            allowed = tuple(str(i["id"]) for i in rack_service.list_racks(conn, tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids))
        res = rack_data_quality_service.audit_all(conn, rack_ids=allowed, commit=True)
        invalidate_read_cache('rack_page')
        return _ok(res, "Rack data quality audit completed")
    return _db_run(_op, default_status=404)
@router.get("/rack-data-quality/issues")
def api_list_quality_issues(
    rack_id: str = Query('', max_length=128), status: str = Query('open', pattern='^(open|resolved|all)$'),
    issue_code: str = Query('', max_length=64), entity_type: str = Query('', max_length=64),
    severity: str = Query('', pattern='^(|info|warning|error|critical)$'), page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500), user=require_role("Viewer"),
):
    return _scoped_run(user, lambda conn, scope: (
        (_enforce_rack(conn, user, rack_id, "view"), None, None) if rack_id else (None, scope.tenant_id, scope.site_ids)
    ) and _ok({
        **rack_data_quality_service.list_issues(conn, rack_id=rack_id, tenant_id=None if rack_id else scope.tenant_id, allowed_site_ids=None if rack_id else scope.site_ids, status=status, issue_code=issue_code, entity_type=entity_type, severity=severity, page=page, page_size=page_size),
        "summary": rack_data_quality_service.summarize(conn, rack_id=rack_id, tenant_id=None if rack_id else scope.tenant_id, allowed_site_ids=None if rack_id else scope.site_ids),
    }))
@router.put("/rack-data-quality/issues/{issue_id}/resolve")
def api_resolve_quality_issue(issue_id: str, body: RackQualityIssueResolution, user=require_role("Operator")):
    def _op(conn):
        prev = rack_data_quality_service.get_issue(conn, issue_id)
        et, eid = prev.get("entity_type"), str(prev.get("entity_id") or "")
        if et == "rack":
            rid = eid
        elif et in ("rack_device", "physical_asset"):
            sql = "SELECT rack_id FROM rack_devices WHERE id = ?" if et == "rack_device" else "SELECT rack_id FROM rack_devices WHERE asset_id = ? ORDER BY id LIMIT 1"
            r = conn.execute(sql, (eid,)).fetchone()
            rid = r["rack_id"] if r else ""
        else:
            raise HTTPException(status_code=422, detail={"code": "RACK_SCOPE_UNRESOLVED", "message": "Quality issue is not linked to a rack"})
        rack_scope_service.enforce_loaded_rack(user, rack_service.get_rack(conn, rid), "update")
        issue = rack_data_quality_service.resolve_issue(conn, issue_id, resolved_by=str(user.get('username') or user.get('user_id') or 'operator'), resolution_note=body.resolution_note)
        invalidate_read_cache('rack_page')
        return _ok(issue, "Rack data quality issue resolved")
    return _db_run(_op, map_404=True)
@router.get("/racks/{rack_id}/layout")
def api_get_rack_layout(rack_id: str, include_ports: bool = Query(True, description="Include CMDB+SNMP physical port profiles"), compact: bool = Query(False, description="Omit duplicate placements alias to reduce payload size"), user=require_role("Viewer")):
    def _op(conn):
        rack = _enforce_rack(conn, user, rack_id, "view")
        rev = int(rack.get('layout_revision') or 0)
        mon_flag = 1 if rack_service._is_monitoring_licensed() else 0
        return _cached(f'layout:{rack_id}:{rev}:{mon_flag}:{1 if include_ports else 0}:{1 if compact else 0}', lambda: {
            **_ok(rack_service.get_rack_layout(conn, rack_id, include_ports=include_ports, include_placements_alias=not compact, rack=rack)),
            "meta": {"schema_version": "rack-layout-v1", "layout_revision": rev},
        })
    return _db_run(_op, map_404=True)
@router.post("/racks")
def api_create_rack(body: RackCreate, user=require_role("Operator")):
    def _op(conn):
        site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=str(body.site_id or ""), legacy_label=str(body.datacenter or ""), action="create", resource_type="rack", allow_single_active_fallback=True)
        payload = _rack_payload_with_reconciled_power(body); payload["site_id"] = site["id"]
        return rack_service.create_rack(conn, **payload)
    return _mut(_op, "Rack created", conflict_op="Rack creation", internal_op="Rack creation")
@router.post("/racks/batch")
def api_batch_create_racks(body: List[RackCreate], user=require_role("Operator")):
    conn = get_db_connection()
    try:
        conn.execute("BEGIN")
        created, auth_cache = [], set()
        for i, rd in enumerate(body):
            try:
                site = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=str(rd.site_id or ""), legacy_label=str(rd.datacenter or ""), action="create", resource_type="rack", allow_single_active_fallback=True, authorized_cache=auth_cache)
                payload = _rack_payload_with_reconciled_power(rd); payload["site_id"] = site["id"]
                created.append(rack_service.create_rack(conn, commit=False, **payload))
            except HTTPException:
                conn.rollback(); raise
            except Exception as e:
                conn.rollback()
                if not isinstance(e, ValueError) and _maybe_rack_conflict_http_exception(e) is None:
                    logger.exception("Rack batch row %s creation failed", i + 1)
                    raise _rack_internal_exception(f"Rack batch row {i + 1} creation") from e
                raise _rack_import_row_error(e, i + 1) from e
        conn.commit(); invalidate_read_cache('rack_page')
        return _ok(created, f"成功导入 {len(created)} 个机柜")
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback(); logger.exception("Rack batch creation failed")
        raise _rack_internal_exception("Rack batch creation") from e
    finally:
        conn.close()
@router.post("/racks/import")
def api_import_racks_with_spatial_paths(body: RackSpatialImportRequest, user=require_role("Operator")):
    rows, conn = _parse_rack_spatial_import_rows(body.racks), get_db_connection()
    try:
        conn.execute("BEGIN")
        for item in rows:
            item["site"] = _resolve_rack_import_site(conn, user, item)
        init_sites = {str(item["site"]["id"]): item["site"] for item in rows}
        try:
            rack_spatial_import_service.lock_import_sites(conn, set(init_sites))
        except Exception as exc:
            fs = str((getattr(exc, "details", None) or {}).get("site_id") or "")
            frow = next((it["row"] for it in rows if not fs or str(it["site"].get("id") or "") == fs), rows[0]["row"] if rows else 1)
            raise _rack_import_row_error(exc, frow) from exc
        for item in rows:
            cur = _resolve_rack_import_site(conn, user, item)
            if str(cur.get("id") or "") != str(item["site"].get("id") or ""):
                raise _rack_import_row_error(location_service.LocationError("SITE_CHANGED_DURING_IMPORT", "The resolved site changed while the import was waiting for its site lock", status_code=409), item["row"])
            item["site"] = cur
        loc_idxs = {sid: rack_spatial_import_service.load_location_index(conn, sid) for sid in sorted(init_sites)}
        actor_id, result_rows = str(user.get("id") or user.get("user_id") or user.get("username") or ""), []
        for item in rows:
            rd, site = item["rack"], item["site"]
            sid = str(site["id"])
            try:
                loc, lpath, cspaces = rack_spatial_import_service.resolve_or_create_import_location(conn, site_id=sid, location_index=loc_idxs[sid], building=item["building"], floor=rd.floor, room=rd.room, location_id=str(rd.location_id or ""), actor_id=actor_id)
                pl = _rack_payload_with_reconciled_power(rd); pl["site_id"], pl["location_id"] = sid, (str(loc["id"]) if loc else None)
                rack_service.create_rack(conn, commit=False, **pl)
                result_rows.append({"row": item["row"], "name": rd.name, "site_name": str(site.get("site_name") or ""), "location_path": lpath, "created_spaces": cspaces})
            except Exception as exc:
                logger.exception("Rack spatial import row %s failed", item["row"])
                raise _rack_import_row_error(exc, item["row"]) from exc
        if body.dry_run:
            conn.rollback(); msg = f"Dry run validated {len(result_rows)} rack rows"
        else:
            conn.commit(); invalidate_read_cache("rack_page"); msg = f"Imported {len(result_rows)} racks"
        return _ok(result_rows, msg)
    except HTTPException:
        conn.rollback(); raise
    except Exception as exc:
        conn.rollback(); logger.exception("Rack spatial import failed")
        raise _rack_internal_exception("Rack spatial import") from exc
    finally:
        conn.close()
@router.put("/racks/{rack_id}")
def api_update_rack(rack_id: str, body: RackUpdate, user=require_role("Operator")):
    def _op(conn):
        _enforce_rack(conn, user, rack_id, "update")
        pl = body.model_dump(exclude_unset=True)
        ss, ds = pl.get("site_id") is not None, pl.get("datacenter") is not None
        if ss or ds:
            pl["site_id"] = rack_scope_service.resolve_and_enforce_site(conn, user, site_id=str(pl["site_id"]) if ss else "", legacy_label=str(pl["datacenter"]) if ds else "", action="update", resource_type="rack", allow_single_active_fallback=False)["id"]
        return rack_service.update_rack(conn, rack_id, **pl)
    return _mut(_op, "Rack updated", conflict_op="Rack update", internal_op="Rack update")
@router.delete("/racks/{rack_id}")
def api_delete_rack(rack_id: str, user=require_role("Administrator")):
    return _mut(lambda conn: (_enforce_rack(conn, user, rack_id, "delete"), rack_service.delete_rack(conn, rack_id))[1], "Rack deleted")
# ─── Device Types & 3D Asset Registry ─────────────────────────────────────────
@router.get("/device-types")
def api_list_device_types(_user=require_role("Viewer")):
    return _cached('device-types', lambda: _db_run(lambda conn: _ok(rack_service.list_device_types(conn))))
@router.get("/device-types/{dt_id}")
def api_get_device_type(dt_id: str, _user=require_role("Viewer")):
    return _db_run(lambda conn: _ok(rack_service.get_device_type(conn, dt_id)), map_404=True)
@router.post("/device-types")
def api_create_device_type(body: DeviceTypeCreate, user=require_role("Operator")):
    return _mut(lambda conn: (rack_scope_service.enforce_catalog_write(conn, user, "create"), rack_service.create_device_type(conn, **body.model_dump()))[1], "Device type created", internal_op="Device type creation")
@router.put("/device-types/{dt_id}")
def api_update_device_type(dt_id: str, body: DeviceTypeUpdate, user=require_role("Operator")):
    return _mut(lambda conn: (rack_scope_service.enforce_catalog_write(conn, user, "update"), rack_service.update_device_type(conn, dt_id, **body.model_dump(exclude_unset=True)))[1], "Device type updated")
@router.delete("/device-types/{dt_id}")
def api_delete_device_type(dt_id: str, user=require_role("Administrator")):
    return _mut(lambda conn: rack_service.delete_device_type(conn, dt_id), "Device type deleted")
@router.get("/rack-assets/catalog")
def api_list_rack_visual_assets(vendor: str = Query('', max_length=64), device_type: str = Query('', max_length=64), status: str = Query('', pattern='^(|draft|review|approved|deprecated)$'), _user=require_role("Viewer")):
    return _ok({"items": rack_asset_resolver.list_catalog(vendor=vendor, device_type=device_type, status=status), "source": "assets/catalog/asset_registry.json"})
@router.get("/rack-assets/resolve")
def api_resolve_rack_visual_asset(vendor: str = Query('', max_length=128), model: str = Query('', max_length=128), device_type: str = Query('other', max_length=64), height_u: Optional[int] = Query(None, ge=1, le=60), model_key: str = Query('', max_length=128), _user=require_role("Viewer")):
    return _ok(rack_asset_resolver.resolve_asset(vendor=vendor, model=model, device_type=device_type, height_u=height_u, model_key=model_key))
# ─── Rack Placements & Devices ────────────────────────────────────────────────
def _enforce_rack_and_refs(conn, user: dict, rack_id: str, body, action: str) -> None:
    _enforce_rack(conn, user, rack_id, action)
    _enforce_placement_asset_and_member_scope(conn, user, asset_id=str(body.asset_id or ""), stack_member_id=str(body.stack_member_id or ""), action=action)
def _delete_rack_device(device_id: str, user: dict, msg: str):
    def _op(conn):
        _enforce_rack(conn, user, str(rack_service.get_rack_device(conn, device_id).get("rack_id") or ""), "delete")
        rack_service.delete_rack_device(conn, device_id)
    return _mut(_op, msg)
@router.post("/racks/{rack_id}/placements", status_code=201)
def api_create_rack_placement(rack_id: str, body: RackPlacementCreate, _user=require_role("Operator")):
    if (brid := str(body.rack_id or '').strip()) and brid != rack_id:
        raise HTTPException(status_code=409, detail={"code": "RACK_SCOPE_MISMATCH", "message": "rack_id in the request body does not match the URL", "details": {"path_rack_id": rack_id, "body_rack_id": brid}})
    return _mut(lambda conn: (_enforce_rack_and_refs(conn, _user, rack_id, body, "update"), rack_service.create_rack_device(conn, rack_id=rack_id, require_asset_record=True, **body.model_dump(exclude={'rack_id'})))[1], "Placement created")
@router.post("/racks/{rack_id}/validate-placement")
def api_validate_rack_placement(rack_id: str, body: RackPlacementValidate, _user=require_role("Viewer")):
    def _op(conn):
        _enforce_rack_and_refs(conn, _user, rack_id, body, "view")
        res = rack_placement_service.validate(
            conn, rack_id=rack_id, device_type_id=body.device_type_id, start_u=body.start_u, position=body.position,
            mount_kind=body.mount_kind, height_u=body.height_u, asset_id=body.asset_id, stack_member_id=str(body.stack_member_id or "").strip(),
            exclude_device_id=body.exclude_placement_id, location_note=body.location_note, placement_status=body.placement_status,
            placement_source=body.placement_source, dimension_status=body.dimension_status, model_key=body.model_key, require_asset_record=True,
        )
        if res.get('valid'):
            return _ok(res, "Placement is valid")
        try:
            rack_placement_service.raise_validation_failure(res)
        except rack_placement_service.RackPlacementError as exc:
            return {"success": False, "data": res, "error": {"code": exc.code, "message": exc.message, "details": exc.details}, "message": "Placement is invalid"}
    return _db_run(_op)
@router.patch("/rack-placements/{placement_id}")
def api_update_rack_placement(placement_id: str, body: RackDeviceUpdate, _user=require_role("Operator")):
    return _mut(lambda conn: rack_service.update_rack_device(conn, placement_id, require_asset_record=True, **_enforce_placement_update_scope(conn, _user, rack_service.get_rack_device(conn, placement_id), body)), "Placement updated")
@router.delete("/rack-placements/{placement_id}")
def api_delete_rack_placement(placement_id: str, _user=require_role("Operator")):
    return _delete_rack_device(placement_id, _user, "Placement deleted")
@router.get("/racks/{rack_id}/devices")
def api_list_rack_devices(rack_id: str, _user=require_role("Viewer")):
    return _db_run(lambda conn: (_enforce_rack(conn, _user, rack_id, "view"), _ok(rack_service.list_rack_devices(conn, rack_id)))[1], default_status=404)
@router.post("/rack-devices")
def api_create_rack_device(body: RackDeviceCreate, user=require_role("Operator")):
    return _mut(lambda conn: (_enforce_rack_and_refs(conn, user, body.rack_id, body, "update"), rack_service.create_rack_device(conn, **body.model_dump()))[1], "Device installed")
@router.put("/rack-devices/{device_id}")
def api_update_rack_device(device_id: str, body: RackDeviceUpdate, user=require_role("Operator")):
    return _mut(lambda conn: rack_service.update_rack_device(conn, device_id, **_enforce_placement_update_scope(conn, user, rack_service.get_rack_device(conn, device_id), body)), "Device updated")
@router.delete("/rack-devices/{device_id}")
def api_delete_rack_device(device_id: str, user=require_role("Operator")):
    return _delete_rack_device(device_id, user, "Device removed")
