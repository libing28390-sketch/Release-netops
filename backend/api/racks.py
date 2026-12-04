"""
racks.py — Rack Management API

Provides REST endpoints for managing racks, device types, and rack device installations.
"""

import logging
from typing import Any, Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from database import get_db_connection
from core.rbac import require_role
from core.read_cache import (
    RACK_CACHE_TTL_SECONDS,
    invalidate_read_cache,
    read_cache,
)
from schemas.schemas import (
    RackCreate, RackUpdate, RackTypeCreate, RackTypeUpdate,
    DeviceTypeCreate, DeviceTypeUpdate,
    RackDeviceCreate, RackDeviceUpdate, RackPlacementCreate, RackPlacementValidate,
)
from services import location_service
from services import rack_service
from services import rack_asset_resolver
from services import rack_placement_service
from services import rack_data_quality_service
from services import rack_scope_service
from services import rack_spatial_import_service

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


def _rack_http_exception(exc: ValueError, *, default_status: int = 400) -> HTTPException:
    """Convert rack domain failures to a stable error contract.

    The service remains usable by older Python callers that expect
    ``ValueError`` (``RackPlacementError`` subclasses it), while HTTP clients
    receive an explicit code and safe details instead of a free-form SQL or
    Python exception string.
    """

    if isinstance(exc, (rack_placement_service.RackPlacementError, location_service.LocationError)):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )

    message = str(exc) or "Rack operation failed"
    lowered = message.casefold()
    if "stack_member_not_found" in lowered or "stack member not found" in lowered:
        code, status_code = "STACK_MEMBER_NOT_FOUND", 404
    elif "stack_member_already_installed" in lowered or "stack member already installed" in lowered or ("stack member" in lowered and ("already installed" in lowered or "已上架" in lowered)):
        code, status_code = "STACK_MEMBER_ALREADY_INSTALLED", 409
    elif "stack_member_asset_mismatch" in lowered or "stack member asset mismatch" in lowered or ("stack member" in lowered and "mismatch" in lowered):
        code, status_code = "STACK_MEMBER_ASSET_MISMATCH", 422
    elif "stack_member_not_active" in lowered or "stack member is not active" in lowered:
        code, status_code = "STACK_MEMBER_NOT_ACTIVE", 422
    elif "stack_member_required" in lowered or "stack member required" in lowered or ("stack_member_id" in lowered and ("required" in lowered or "必须" in lowered)):
        code, status_code = "STACK_MEMBER_REQUIRED", 422
    elif "rack not found" in lowered:
        code, status_code = "RACK_NOT_FOUND", 404
    elif "rack type not found" in lowered:
        code, status_code = "RACK_TYPE_NOT_FOUND", 404
    elif "device type not found" in lowered:
        code, status_code = "DEVICE_TYPE_NOT_FOUND", 404
    elif "site not found" in lowered:
        code, status_code = "SITE_NOT_FOUND", 404
    elif "rack device not found" in lowered:
        code, status_code = "RACK_DEVICE_NOT_FOUND", 404
    elif "cannot delete" in lowered or "in use" in lowered:
        code, status_code = "RESOURCE_IN_USE", 409
    elif ("asset" in lowered or "资产" in lowered) and "上架" in lowered:
        code, status_code = "ASSET_ALREADY_INSTALLED", 409
    elif "conflict" in lowered or "冲突" in lowered:
        code, status_code = "RACK_U_CONFLICT", 409
    else:
        code, status_code = "VALIDATION_ERROR", default_status
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _enforce_placement_asset_and_member_scope(
    conn,
    user: dict,
    *,
    asset_id: str = "",
    stack_member_id: str = "",
    action: str = "update",
) -> None:
    """Enforce asset scope for both explicit asset_id and stack_member_id targets."""
    normalized_asset_id = str(asset_id or "").strip()
    normalized_member_id = str(stack_member_id or "").strip()
    if normalized_asset_id:
        rack_scope_service.enforce_asset_scope(conn, user, normalized_asset_id, action)
    if normalized_member_id:
        member_row = conn.execute(
            "SELECT asset_id FROM asset_stack_members WHERE id = ? LIMIT 1",
            (normalized_member_id,),
        ).fetchone()
        if member_row:
            member_asset_id = str(
                member_row["asset_id"] if hasattr(member_row, "keys") else member_row[0]
            ).strip()
            if member_asset_id and member_asset_id != normalized_asset_id:
                rack_scope_service.enforce_asset_scope(conn, user, member_asset_id, action)


def _rack_internal_exception(operation: str) -> HTTPException:
    return HTTPException(
        status_code=500,
        detail={
            "code": "RACK_INTERNAL_ERROR",
            "message": f"{operation} failed; see server logs",
        },
    )


def _maybe_rack_conflict_http_exception(exc: Exception) -> HTTPException | None:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "idx_racks_name_dc" in text or ("unique" in text and "racks" in text and "name" in text):
        return HTTPException(
            status_code=409,
            detail={
                "code": "RACK_NAME_CONFLICT",
                "message": "当前站点下已存在同名机柜，请更换机柜名称",
            },
        )
    if "unique" in text and "rack_code" in text:
        return HTTPException(
            status_code=409,
            detail={
                "code": "RACK_CODE_CONFLICT",
                "message": "机柜编码已存在，请更换机柜编码",
            },
        )
    return None


def _rack_payload_with_reconciled_power(body: RackCreate) -> dict:
    """Keep legacy and canonical power columns identical on every new write."""

    payload = body.model_dump()
    fields_set = getattr(body, "model_fields_set", set())
    if "power_capacity_watts" in fields_set:
        effective = body.power_capacity_watts
    elif "power_capacity_w" in fields_set:
        effective = body.power_capacity_w
    else:
        effective = body.power_capacity_watts
    payload["power_capacity_watts"] = effective
    payload["power_capacity_w"] = effective
    return payload


def _rack_import_row_error(exc: Exception, row_number: int) -> HTTPException:
    """Add the source spreadsheet row to a rack import validation failure."""

    if isinstance(exc, HTTPException):
        mapped = exc
        if isinstance(exc.detail, dict):
            detail = dict(exc.detail)
        else:
            code = "SITE_SCOPE_DENIED" if exc.status_code == 403 else "RACK_IMPORT_ERROR"
            detail = {"code": code, "message": str(exc.detail)}
    elif isinstance(exc, ValueError):
        mapped = _rack_http_exception(exc)
        detail = dict(mapped.detail) if isinstance(mapped.detail, dict) else {"message": str(mapped.detail)}
    else:
        conflict = _maybe_rack_conflict_http_exception(exc)
        if conflict is not None:
            mapped = conflict
            detail = dict(conflict.detail)
        else:
            mapped = _rack_internal_exception(f"Rack import row {row_number}")
            detail = dict(mapped.detail)

    details = detail.get("details")
    details = dict(details) if isinstance(details, dict) else {}
    details["row"] = row_number
    detail["details"] = details
    return HTTPException(status_code=mapped.status_code, detail=detail)


def _parse_rack_spatial_import_rows(raw_rows: list[Any]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_rows):
        fallback_row = index + 1
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_ERROR",
                    "message": "Each rack import row must be an object",
                    "details": {"row": fallback_row},
                },
            )

        excel_value = raw.get("excel_row")
        try:
            source_row = int(excel_value)
            if isinstance(excel_value, bool) or source_row < 1 or float(excel_value) != source_row:
                source_row = fallback_row
        except (TypeError, ValueError):
            source_row = fallback_row
        try:
            import_row = RackSpatialImportRow.model_validate(raw)
        except ValidationError as exc:
            errors = exc.errors(include_context=False)
            first = errors[0] if errors else {}
            field = ".".join(str(part) for part in first.get("loc", ()) if str(part))
            message = str(first.get("msg") or "Invalid rack data")
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "VALIDATION_ERROR",
                    "message": f"{field}: {message}" if field else message,
                    "details": {"row": source_row},
                },
            ) from exc

        rack = RackCreate.model_validate(
            import_row.model_dump(include=set(RackCreate.model_fields))
        )
        building = import_row.building.strip()
        has_spatial_input = bool(
            building
            or str(rack.floor or "").strip()
            or str(rack.room or "").strip()
            or str(rack.location_id or "").strip()
        )
        parsed.append(
            {
                "row": import_row.excel_row or source_row,
                "rack": rack,
                "building": building,
                "has_spatial_input": has_spatial_input,
            }
        )
    return parsed


def _resolve_rack_import_site(conn, user: dict, item: dict[str, Any]) -> dict[str, Any]:
    rack: RackCreate = item["rack"]
    try:
        return rack_spatial_import_service.resolve_import_site(
            conn,
            user,
            site_id=str(rack.site_id or ""),
            datacenter=str(rack.datacenter or ""),
            has_spatial_input=item["has_spatial_input"],
        )
    except Exception as exc:
        raise _rack_import_row_error(exc, item["row"]) from exc


# ─── Racks ──────────────────────────────────────────────

@router.get("/racks")
def api_list_racks(site_id: str = Query('', description="Filter by site"),
                   datacenter: str = Query('', include_in_schema=False),
                   location_id: str = Query('', description="Filter by location subtree"),
                   user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = f'list:{scope.cache_key}:{site_id}:{datacenter}:{location_id}'
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        racks = rack_service.list_racks(
            conn,
            site_id=site_id,
            datacenter=datacenter,
            location_id=location_id,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        response = {"success": True, "data": racks, "message": ""}
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


@router.get("/racks/summary")
def api_list_rack_summaries(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    keyword: str = Query('', max_length=200),
    site_id: str = Query(''),
    location_id: str = Query('', max_length=128),
    direct_only: bool = Query(False),
    unassigned_only: bool = Query(False),
    floor: str = Query('', max_length=100),
    room: str = Query('', max_length=100),
    row: str = Query('', max_length=50),
    status: str = Query('', max_length=20),
    health: str = Query('', pattern='^(|healthy|offline|partial|unknown|empty)$'),
    _user=require_role("Viewer"),
):
    """Paged rack summaries for read-only workbenches and large inventories."""
    user = _user
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = ':'.join((
            'summary', scope.cache_key, str(page), str(page_size), keyword, site_id,
            location_id, str(int(direct_only)), str(int(unassigned_only)),
            floor, room, row, status, health,
        ))
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        result = rack_service.list_rack_summaries(
            conn,
            page=page,
            page_size=page_size,
            keyword=keyword,
            site_id=site_id,
            location_id=location_id,
            direct_only=direct_only,
            unassigned_only=unassigned_only,
            floor=floor,
            room=room,
            row=row,
            status=status,
            health=health,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        response = {"success": True, "data": result, "message": ""}
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


@router.get("/racks/stats")
def api_rack_stats(user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = f'stats:{scope.cache_key}'
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        stats = rack_service.get_rack_stats(
            conn,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        response = {"success": True, "data": stats, "message": ""}
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


# 鈹€鈹€鈹€ Rack Types 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

@router.get("/rack-types")
def api_list_rack_types(_user=require_role("Viewer")):
    cache_hit, cached = read_cache.get('rack_page', 'rack-types')
    if cache_hit:
        return cached
    conn = get_db_connection()
    try:
        types = rack_service.list_rack_types(conn)
        response = {"success": True, "data": types, "message": ""}
        read_cache.set('rack_page', 'rack-types', response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


@router.get("/rack-types/{rack_type_id}")
def api_get_rack_type(rack_type_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rt = rack_service.get_rack_type(conn, rack_type_id)
        return {"success": True, "data": rt, "message": ""}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    finally:
        conn.close()


@router.post("/rack-types")
def api_create_rack_type(body: RackTypeCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack_scope_service.enforce_catalog_write(conn, user, "create")
        rt = rack_service.create_rack_type(conn, **body.model_dump())
        invalidate_read_cache('rack_page')
        return {"success": True, "data": rt, "message": "Rack type created"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    except Exception:
        logger.exception("Rack type creation failed")
        raise _rack_internal_exception("Rack type creation")
    finally:
        conn.close()


@router.put("/rack-types/{rack_type_id}")
def api_update_rack_type(rack_type_id: str, body: RackTypeUpdate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack_scope_service.enforce_catalog_write(conn, user, "update")
        rt = rack_service.update_rack_type(conn, rack_type_id, **body.model_dump(exclude_unset=True))
        invalidate_read_cache('rack_page')
        return {"success": True, "data": rt, "message": "Rack type updated"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


@router.delete("/rack-types/{rack_type_id}")
def api_delete_rack_type(rack_type_id: str, user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        rack_service.delete_rack_type(conn, rack_type_id)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": None, "message": "Rack type deleted"}
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


@router.get("/racks/validate-u")
def api_validate_u_position(
    rack: str = Query(..., description="Rack name or rack_code"),
    start_u: int = Query(..., description="Start U position"),
    u_height: int = Query(..., description="U height"),
    exclude_asset_id: str = Query('', description="Asset ID to exclude"),
    position: str = Query('front', description="front, rear, or full_depth"),
    mount_kind: str = Query('u_mount', description="Placement mount kind"),
    _user=require_role("Viewer")
):
    conn = get_db_connection()
    try:
        rack_row = rack_service.resolve_rack_reference(conn, rack)
        if not rack_row:
            return {"success": False, "reason": f"机柜 '{rack}' 不存在"}

        rack_id = rack_row['id']
        rack_scope_service.enforce_loaded_rack(
            _user,
            rack_service.get_rack(conn, rack_id),
            "view",
        )

        exclude_device_id = ''
        if exclude_asset_id:
            rd_row = conn.execute("SELECT id FROM rack_devices WHERE asset_id = ?", (exclude_asset_id,)).fetchone()
            if rd_row:
                exclude_device_id = rd_row['id']

        result = rack_placement_service.validate(
            conn,
            rack_id=rack_id,
            device_type_id='',
            start_u=start_u,
            position=position,
            mount_kind=mount_kind,
            height_u=u_height,
            exclude_device_id=exclude_device_id,
            check_asset=False,
        )
        return {
            "success": bool(result.get("valid")),
            "reason": '; '.join(result.get("errors") or []),
            "warnings": result.get("warnings") or [],
        }
    except ValueError as exc:
        raise _rack_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/racks/device-index")
def api_rack_device_index(
    rack_ids: str = Query('', max_length=4000, description="Comma-separated rack IDs (max 100)"),
    user=require_role("Viewer"),
):
    """Lightweight bulk device-to-rack index for multi-rack 3D hall topology cables."""
    requested = sorted({rid.strip() for rid in rack_ids.split(',') if rid.strip()})[:100]
    if not requested:
        return {"success": True, "data": {}, "message": ""}
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = f"device-index:{scope.cache_key}:{','.join(requested)}"
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        placeholders = ','.join('?' for _ in requested)
        clauses = [f"r.id IN ({placeholders})"]
        params: list[object] = list(requested)
        if scope.tenant_id is not None:
            clauses.append("COALESCE(s.tenant_id, 'tenant-default') = ?")
            params.append(scope.tenant_id)
        if scope.site_ids is not None:
            if not scope.site_ids:
                return {"success": True, "data": {}, "message": ""}
            site_ph = ','.join('?' for _ in scope.site_ids)
            clauses.append(f"r.site_id IN ({site_ph})")
            params.extend(scope.site_ids)
        rows = conn.execute(
            f"""SELECT r.id
                  FROM racks r
                  LEFT JOIN sites s ON s.id = r.site_id
                 WHERE {' AND '.join(clauses)}""",
            tuple(params),
        ).fetchall()
        filtered_ids = sorted(str(row['id'] if hasattr(row, 'keys') else row[0]) for row in rows)
        if not filtered_ids:
            return {"success": True, "data": {}, "message": ""}
        index_map = rack_service.list_rack_device_index(conn, filtered_ids)
        response = {"success": True, "data": index_map, "message": ""}
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


class RackBatchLayoutRequest(BaseModel):
    rack_ids: list[str] = Field(default_factory=list, max_length=100)
    include_ports: bool = False


@router.post("/racks/layouts/batch")
def api_get_rack_layouts_batch(
    body: RackBatchLayoutRequest,
    user=require_role("Viewer"),
):
    """Batch-fetch lightweight rack layouts (replaces N+1 /racks/{id}/layout bursts)."""
    requested = sorted({str(rid or '').strip() for rid in body.rack_ids if str(rid or '').strip()})[:100]
    if not requested:
        return {"success": True, "data": {}, "message": ""}
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = f"layouts-batch:{scope.cache_key}:{1 if body.include_ports else 0}:{','.join(requested)}"
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        placeholders = ','.join('?' for _ in requested)
        clauses = [f"r.id IN ({placeholders})"]
        params: list[object] = list(requested)
        if scope.tenant_id is not None:
            clauses.append("COALESCE(s.tenant_id, 'tenant-default') = ?")
            params.append(scope.tenant_id)
        if scope.site_ids is not None:
            if not scope.site_ids:
                return {"success": True, "data": {}, "message": ""}
            site_ph = ','.join('?' for _ in scope.site_ids)
            clauses.append(f"r.site_id IN ({site_ph})")
            params.extend(scope.site_ids)
        rows = conn.execute(
            f"""SELECT r.id
                  FROM racks r
                  LEFT JOIN sites s ON s.id = r.site_id
                 WHERE {' AND '.join(clauses)}""",
            tuple(params),
        ).fetchall()
        filtered_ids = sorted(str(row['id'] if hasattr(row, 'keys') else row[0]) for row in rows)
        if not filtered_ids:
            return {"success": True, "data": {}, "message": ""}
        layouts = rack_service.get_rack_layouts_batch(
            conn,
            filtered_ids,
            include_ports=body.include_ports,
        )
        response = {"success": True, "data": layouts, "message": ""}
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


@router.get("/racks/placements/search")
def api_search_rack_placements(
    q: str = Query('', max_length=200, description="Search keyword across rack placements and stack members"),
    keyword: str = Query('', max_length=200, include_in_schema=False),
    site_id: str = Query('', max_length=128),
    asset_id: str = Query('', max_length=128),
    limit: int = Query(100, ge=1, le=500),
    user=require_role("Viewer"),
):
    """Search all mounted physical placements across scoped racks, including stack members."""
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        effective_keyword = (q or keyword or '').strip()
        items = rack_service.search_rack_placements(
            conn,
            keyword=effective_keyword,
            site_id=site_id.strip(),
            asset_id=asset_id.strip(),
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
            limit=limit,
        )
        return {"success": True, "data": items, "message": ""}
    finally:
        conn.close()


@router.get("/racks/{rack_id}")
def api_get_rack(rack_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, rack, "view")
        return {"success": True, "data": rack, "message": ""}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    finally:
        conn.close()


@router.get("/racks/{rack_id}/quality-issues")
def api_list_rack_quality_issues(
    rack_id: str,
    status: str = Query('open', pattern='^(open|resolved|all)$'),
    issue_code: str = Query('', max_length=64),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        # Resolve the rack first so a typo cannot silently return an empty
        # issue page that looks like a clean rack.
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, rack, "view")
        result = rack_data_quality_service.list_issues(
            conn,
            rack_id=rack_id,
            status=status,
            issue_code=issue_code,
            page=page,
            page_size=page_size,
        )
        return {
            "success": True,
            "data": {
                **result,
                "summary": rack_data_quality_service.summarize(
                    conn,
                    rack_id=rack_id,
                ),
            },
            "message": "",
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    finally:
        conn.close()


@router.post("/racks/{rack_id}/quality-issues/audit")
def api_audit_rack_quality(rack_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, rack, "update")
        result = rack_data_quality_service.audit_rack(conn, rack_id, commit=True)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": result, "message": "Rack data quality audit completed"}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    finally:
        conn.close()


@router.post("/rack-data-quality/audit")
def api_audit_rack_data_quality(
    rack_id: str = Query('', max_length=128),
    user=require_role("Operator"),
):
    """Run a scoped, non-repairing RackVision data quality audit."""

    conn = get_db_connection()
    try:
        if rack_id:
            rack = rack_service.get_rack(conn, rack_id)
            rack_scope_service.enforce_loaded_rack(user, rack, "update")
            allowed_racks = (str(rack_id),)
        else:
            scope = rack_scope_service.allowed_rack_scope(conn, user, "update")
            allowed_racks = tuple(
                str(item["id"])
                for item in rack_service.list_racks(
                    conn,
                    tenant_id=scope.tenant_id,
                    allowed_site_ids=scope.site_ids,
                )
            )
        result = rack_data_quality_service.audit_all(
            conn,
            rack_ids=allowed_racks,
            commit=True,
        )
        invalidate_read_cache('rack_page')
        return {
            "success": True,
            "data": result,
            "message": "Rack data quality audit completed",
        }
    except ValueError as exc:
        raise _rack_http_exception(exc, default_status=404) from exc
    finally:
        conn.close()


@router.get("/rack-data-quality/issues")
def api_list_quality_issues(
    rack_id: str = Query('', max_length=128),
    status: str = Query('open', pattern='^(open|resolved|all)$'),
    issue_code: str = Query('', max_length=64),
    entity_type: str = Query('', max_length=64),
    severity: str = Query('', pattern='^(|info|warning|error|critical)$'),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        if rack_id:
            rack = rack_service.get_rack(conn, rack_id)
            rack_scope_service.enforce_loaded_rack(user, rack, "view")
            tenant_filter = None
            site_filter = None
        else:
            tenant_filter = scope.tenant_id
            site_filter = scope.site_ids
        result = rack_data_quality_service.list_issues(
            conn,
            rack_id=rack_id,
            tenant_id=tenant_filter,
            allowed_site_ids=site_filter,
            status=status,
            issue_code=issue_code,
            entity_type=entity_type,
            severity=severity,
            page=page,
            page_size=page_size,
        )
        return {
            "success": True,
            "data": {
                **result,
                "summary": rack_data_quality_service.summarize(
                    conn,
                    rack_id=rack_id,
                    tenant_id=tenant_filter,
                    allowed_site_ids=site_filter,
                ),
            },
            "message": "",
        }
    finally:
        conn.close()


@router.put("/rack-data-quality/issues/{issue_id}/resolve")
def api_resolve_quality_issue(
    issue_id: str,
    body: RackQualityIssueResolution,
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        issue_preview = rack_data_quality_service.get_issue(conn, issue_id)
        if issue_preview.get("entity_type") == "rack":
            rack = rack_service.get_rack(conn, str(issue_preview.get("entity_id") or ""))
        elif issue_preview.get("entity_type") == "rack_device":
            rack_row = conn.execute(
                "SELECT rack_id FROM rack_devices WHERE id = ?",
                (str(issue_preview.get("entity_id") or ""),),
            ).fetchone()
            rack = rack_service.get_rack(conn, rack_row["rack_id"] if rack_row else "")
        elif issue_preview.get("entity_type") == "physical_asset":
            rack_row = conn.execute(
                """SELECT rd.rack_id
                     FROM rack_devices rd
                    WHERE rd.asset_id = ?
                    ORDER BY rd.id
                    LIMIT 1""",
                (str(issue_preview.get("entity_id") or ""),),
            ).fetchone()
            rack = rack_service.get_rack(conn, rack_row["rack_id"] if rack_row else "")
        else:
            raise HTTPException(
                status_code=422,
                detail={"code": "RACK_SCOPE_UNRESOLVED", "message": "Quality issue is not linked to a rack"},
            )
        rack_scope_service.enforce_loaded_rack(user, rack, "update")
        issue = rack_data_quality_service.resolve_issue(
            conn,
            issue_id,
            resolved_by=str(user.get('username') or user.get('user_id') or 'operator'),
            resolution_note=body.resolution_note,
        )
        invalidate_read_cache('rack_page')
        return {"success": True, "data": issue, "message": "Rack data quality issue resolved"}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    finally:
        conn.close()


@router.get("/racks/{rack_id}/layout")
def api_get_rack_layout(
    rack_id: str,
    include_ports: bool = Query(True, description="Include CMDB+SNMP physical port profiles"),
    compact: bool = Query(False, description="Omit duplicate placements alias to reduce payload size"),
    user=require_role("Viewer"),
):
    """Full rack layout including devices and occupancy stats."""
    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, rack, "view")
        revision = int(rack.get('layout_revision') or 0)
        cache_key = f'layout:{rack_id}:{revision}:{1 if include_ports else 0}:{1 if compact else 0}'
        cache_hit, cached = read_cache.get('rack_page', cache_key)
        if cache_hit:
            return cached
        layout = rack_service.get_rack_layout(
            conn,
            rack_id,
            include_ports=include_ports,
            include_placements_alias=not compact,
            rack=rack,
        )
        response = {
            "success": True,
            "data": layout,
            "message": "",
            "meta": {
                "schema_version": "rack-layout-v1",
                "layout_revision": revision,
            },
        }
        read_cache.set('rack_page', cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    finally:
        conn.close()


@router.post("/racks")
def api_create_rack(body: RackCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        resolved_site = rack_scope_service.resolve_and_enforce_site(
            conn,
            user,
            site_id=str(body.site_id or ""),
            legacy_label=str(body.datacenter or ""),
            action="create",
            resource_type="rack",
            allow_single_active_fallback=True,
        )
        payload = _rack_payload_with_reconciled_power(body)
        payload["site_id"] = resolved_site["id"]
        rack = rack_service.create_rack(conn, **payload)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": rack, "message": "Rack created"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    except Exception as e:
        conflict = _maybe_rack_conflict_http_exception(e)
        if conflict is not None:
            raise conflict from e
        logger.exception("Rack creation failed")
        raise _rack_internal_exception("Rack creation")
    finally:
        conn.close()


@router.post("/racks/batch")
def api_batch_create_racks(body: List[RackCreate], user=require_role("Operator")):
    conn = get_db_connection()
    try:
        conn.execute("BEGIN")
        created_racks = []
        authorized_sites: set[tuple[str, str, str]] = set()
        for i, rack_data in enumerate(body):
            try:
                resolved_site = rack_scope_service.resolve_and_enforce_site(
                    conn,
                    user,
                    site_id=str(rack_data.site_id or ""),
                    legacy_label=str(rack_data.datacenter or ""),
                    action="create",
                    resource_type="rack",
                    allow_single_active_fallback=True,
                    authorized_cache=authorized_sites,
                )
                payload = _rack_payload_with_reconciled_power(rack_data)
                payload["site_id"] = resolved_site["id"]
                rack = rack_service.create_rack(
                    conn,
                    commit=False,
                    **payload,
                )
                created_racks.append(rack)
            except HTTPException:
                conn.rollback()
                raise
            except ValueError as e:
                conn.rollback()
                mapped = _rack_http_exception(e)
                details = mapped.detail if isinstance(mapped.detail, dict) else {"message": str(mapped.detail)}
                details["details"] = {
                    **(details.get("details") or {}),
                    "row": i + 1,
                }
                raise HTTPException(status_code=mapped.status_code, detail=details) from e
            except Exception as e:
                conn.rollback()
                conflict = _maybe_rack_conflict_http_exception(e)
                if conflict is not None:
                    details = dict(conflict.detail)
                    details["details"] = {"row": i + 1}
                    raise HTTPException(status_code=conflict.status_code, detail=details) from e
                logger.exception("Rack batch row %s creation failed", i + 1)
                raise _rack_internal_exception(f"Rack batch row {i + 1} creation") from e
        conn.commit()
        invalidate_read_cache('rack_page')
        return {"success": True, "data": created_racks, "message": f"成功导入 {len(created_racks)} 个机柜"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        logger.exception("Rack batch creation failed")
        raise _rack_internal_exception("Rack batch creation") from e
    finally:
        conn.close()


@router.post("/racks/import")
def api_import_racks_with_spatial_paths(
    body: RackSpatialImportRequest,
    user=require_role("Operator"),
):
    """Import racks with an optional atomic building/floor/room hierarchy."""

    rows = _parse_rack_spatial_import_rows(body.racks)
    conn = get_db_connection()
    try:
        conn.execute("BEGIN")

        # Resolve and authorize every row before writing. The resulting site
        # rows define a deterministic lock set for imports that share sites.
        for item in rows:
            item["site"] = _resolve_rack_import_site(conn, user, item)

        initial_site_by_id = {
            str(item["site"]["id"]): item["site"]
            for item in rows
        }
        try:
            rack_spatial_import_service.lock_import_sites(
                conn,
                set(initial_site_by_id),
            )
        except Exception as exc:
            details = getattr(exc, "details", {})
            failed_site = str((details or {}).get("site_id") or "")
            failed_row = next(
                (
                    item["row"]
                    for item in rows
                    if not failed_site or str(item["site"].get("id") or "") == failed_site
                ),
                rows[0]["row"] if rows else 1,
            )
            raise _rack_import_row_error(exc, failed_row) from exc

        # Re-resolve the original request after taking site locks so a dry run
        # and a confirmed import use the same current site and permission state.
        for item in rows:
            current_site = _resolve_rack_import_site(conn, user, item)
            if str(current_site.get("id") or "") != str(item["site"].get("id") or ""):
                exc = location_service.LocationError(
                    "SITE_CHANGED_DURING_IMPORT",
                    "The resolved site changed while the import was waiting for its site lock",
                    status_code=409,
                )
                raise _rack_import_row_error(exc, item["row"]) from exc
            item["site"] = current_site

        location_indexes = {
            site_id: rack_spatial_import_service.load_location_index(conn, site_id)
            for site_id in sorted(initial_site_by_id)
        }
        actor_id = str(user.get("id") or user.get("user_id") or user.get("username") or "")
        result_rows: list[dict[str, Any]] = []
        for item in rows:
            rack_data: RackCreate = item["rack"]
            site = item["site"]
            site_id = str(site["id"])
            try:
                location, location_path, created_spaces = (
                    rack_spatial_import_service.resolve_or_create_import_location(
                        conn,
                        site_id=site_id,
                        location_index=location_indexes[site_id],
                        building=item["building"],
                        floor=rack_data.floor,
                        room=rack_data.room,
                        location_id=str(rack_data.location_id or ""),
                        actor_id=actor_id,
                    )
                )
                rack_payload = _rack_payload_with_reconciled_power(rack_data)
                rack_payload["site_id"] = site_id
                rack_payload["location_id"] = str(location["id"]) if location else None
                rack_service.create_rack(conn, commit=False, **rack_payload)
                result_rows.append(
                    {
                        "row": item["row"],
                        "name": rack_data.name,
                        "site_name": str(site.get("site_name") or ""),
                        "location_path": location_path,
                        "created_spaces": created_spaces,
                    }
                )
            except Exception as exc:
                logger.exception("Rack spatial import row %s failed", item["row"])
                raise _rack_import_row_error(exc, item["row"]) from exc

        if body.dry_run:
            conn.rollback()
            message = f"Dry run validated {len(result_rows)} rack rows"
        else:
            conn.commit()
            invalidate_read_cache("rack_page")
            message = f"Imported {len(result_rows)} racks"
        return {"success": True, "data": result_rows, "message": message}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        logger.exception("Rack spatial import failed")
        raise _rack_internal_exception("Rack spatial import") from exc
    finally:
        conn.close()


@router.put("/racks/{rack_id}")
def api_update_rack(rack_id: str, body: RackUpdate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, existing, "update", conn=conn)
        update_payload = body.model_dump(exclude_unset=True)
        site_supplied = "site_id" in update_payload and update_payload["site_id"] is not None
        datacenter_supplied = "datacenter" in update_payload and update_payload["datacenter"] is not None
        if site_supplied or datacenter_supplied:
            resolved_site = rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=str(update_payload["site_id"]) if site_supplied else "",
                legacy_label=str(update_payload["datacenter"]) if datacenter_supplied else "",
                action="update",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
            update_payload["site_id"] = resolved_site["id"]
        rack = rack_service.update_rack(conn, rack_id, **update_payload)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": rack, "message": "Rack updated"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    except Exception as e:
        conflict = _maybe_rack_conflict_http_exception(e)
        if conflict is not None:
            raise conflict from e
        logger.exception("Rack update failed")
        raise _rack_internal_exception("Rack update") from e
    finally:
        conn.close()


@router.delete("/racks/{rack_id}")
def api_delete_rack(rack_id: str, user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        existing = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(user, existing, "delete", conn=conn)
        rack_service.delete_rack(conn, rack_id)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": None, "message": "Rack deleted"}
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


# ─── Device Types ───────────────────────────────────────

@router.get("/device-types")
def api_list_device_types(_user=require_role("Viewer")):
    cache_hit, cached = read_cache.get('rack_page', 'device-types')
    if cache_hit:
        return cached
    conn = get_db_connection()
    try:
        types = rack_service.list_device_types(conn)
        response = {"success": True, "data": types, "message": ""}
        read_cache.set('rack_page', 'device-types', response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()


@router.get("/device-types/{dt_id}")
def api_get_device_type(dt_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        dt = rack_service.get_device_type(conn, dt_id)
        return {"success": True, "data": dt, "message": ""}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    finally:
        conn.close()


@router.post("/device-types")
def api_create_device_type(body: DeviceTypeCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack_scope_service.enforce_catalog_write(conn, user, "create")
        dt = rack_service.create_device_type(conn, **body.model_dump())
        invalidate_read_cache('rack_page')
        return {"success": True, "data": dt, "message": "Device type created"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    except Exception:
        logger.exception("Device type creation failed")
        raise _rack_internal_exception("Device type creation")
    finally:
        conn.close()


@router.put("/device-types/{dt_id}")
def api_update_device_type(dt_id: str, body: DeviceTypeUpdate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack_scope_service.enforce_catalog_write(conn, user, "update")
        dt = rack_service.update_device_type(conn, dt_id, **body.model_dump(exclude_unset=True))
        invalidate_read_cache('rack_page')
        return {"success": True, "data": dt, "message": "Device type updated"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


@router.delete("/device-types/{dt_id}")
def api_delete_device_type(dt_id: str, user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        rack_service.delete_device_type(conn, dt_id)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": None, "message": "Device type deleted"}
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


# ─── Rack 3D Asset Registry ─────────────────────────────

@router.get("/rack-assets/catalog")
def api_list_rack_visual_assets(
    vendor: str = Query('', max_length=64),
    device_type: str = Query('', max_length=64),
    status: str = Query('', pattern='^(|draft|review|approved|deprecated)$'),
    _user=require_role("Viewer"),
):
    """Return the read-only GLB/procedural asset registry used by RackVision."""
    return {
        "success": True,
        "data": {
            "items": rack_asset_resolver.list_catalog(
                vendor=vendor,
                device_type=device_type,
                status=status,
            ),
            "source": "assets/catalog/asset_registry.json",
        },
        "message": "",
    }


@router.get("/rack-assets/resolve")
def api_resolve_rack_visual_asset(
    vendor: str = Query('', max_length=128),
    model: str = Query('', max_length=128),
    device_type: str = Query('other', max_length=64),
    height_u: Optional[int] = Query(None, ge=1, le=60),
    model_key: str = Query('', max_length=128),
    _user=require_role("Viewer"),
):
    """Resolve a device to exact/family/vendor/generic visual metadata."""
    result = rack_asset_resolver.resolve_asset(
        vendor=vendor,
        model=model,
        device_type=device_type,
        height_u=height_u,
        model_key=model_key,
    )
    return {"success": True, "data": result, "message": ""}


# ─── Rack Devices ───────────────────────────────────────

@router.post("/racks/{rack_id}/placements", status_code=201)
def api_create_rack_placement(
    rack_id: str,
    body: RackPlacementCreate,
    _user=require_role("Operator"),
):
    """Create a canonical installation relation for one rack."""

    body_rack_id = str(body.rack_id or '').strip()
    if body_rack_id and body_rack_id != rack_id:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "RACK_SCOPE_MISMATCH",
                "message": "rack_id in the request body does not match the URL",
                "details": {"path_rack_id": rack_id, "body_rack_id": body_rack_id},
            },
        )
    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(_user, rack, "update", conn=conn)
        _enforce_placement_asset_and_member_scope(
            conn,
            _user,
            asset_id=str(body.asset_id or ""),
            stack_member_id=str(body.stack_member_id or ""),
            action="update",
        )
        payload = body.model_dump(exclude={'rack_id'})
        placement = rack_service.create_rack_device(
            conn,
            rack_id=rack_id,
            require_asset_record=True,
            **payload,
        )
        invalidate_read_cache('rack_page')
        return {"success": True, "data": placement, "message": "Placement created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _rack_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/racks/{rack_id}/validate-placement")
def api_validate_rack_placement(
    rack_id: str,
    body: RackPlacementValidate,
    _user=require_role("Viewer"),
):
    """Validate a placement without writing rack_devices or projections."""

    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(_user, rack, "view", conn=conn)
        _enforce_placement_asset_and_member_scope(
            conn,
            _user,
            asset_id=str(body.asset_id or ""),
            stack_member_id=str(body.stack_member_id or ""),
            action="view",
        )
        result = rack_placement_service.validate(
            conn,
            rack_id=rack_id,
            device_type_id=body.device_type_id,
            start_u=body.start_u,
            position=body.position,
            mount_kind=body.mount_kind,
            height_u=body.height_u,
            asset_id=body.asset_id,
            stack_member_id=str(body.stack_member_id or "").strip(),
            exclude_device_id=body.exclude_placement_id,
            location_note=body.location_note,
            placement_status=body.placement_status,
            placement_source=body.placement_source,
            dimension_status=body.dimension_status,
            model_key=body.model_key,
            require_asset_record=True,
        )
        if result.get('valid'):
            return {"success": True, "data": result, "message": "Placement is valid"}
        try:
            rack_placement_service.raise_validation_failure(result)
        except rack_placement_service.RackPlacementError as exc:
            return {
                "success": False,
                "data": result,
                "error": {"code": exc.code, "message": exc.message, "details": exc.details},
                "message": "Placement is invalid",
            }
    except HTTPException:
        raise
    except ValueError as exc:
        raise _rack_http_exception(exc) from exc
    finally:
        conn.close()


@router.patch("/rack-placements/{placement_id}")
def api_update_rack_placement(
    placement_id: str,
    body: RackDeviceUpdate,
    _user=require_role("Operator"),
):
    """Update a canonical installation relation through the shared service."""

    conn = get_db_connection()
    try:
        existing = rack_service.get_rack_device(conn, placement_id)
        old_rack = rack_service.get_rack(conn, str(existing.get("rack_id") or ""))
        rack_scope_service.enforce_loaded_rack(_user, old_rack, "update", conn=conn)
        target_rack_id = str(body.rack_id or existing.get("rack_id") or "")
        if target_rack_id != str(existing.get("rack_id") or ""):
            target_rack = rack_service.get_rack(conn, target_rack_id)
            rack_scope_service.enforce_loaded_rack(_user, target_rack, "update", conn=conn)
        update_payload = body.model_dump(exclude_unset=True)
        if "asset_id" in update_payload or "stack_member_id" in update_payload:
            new_asset_id = str(update_payload.get("asset_id") or "").strip()
            old_asset_id = str(existing.get("asset_id") or "").strip()
            new_member_id = str(update_payload.get("stack_member_id") or "").strip()
            old_member_id = str(existing.get("stack_member_id") or "").strip()
            if old_asset_id and ("asset_id" in update_payload and old_asset_id != new_asset_id):
                rack_scope_service.enforce_asset_scope(conn, _user, old_asset_id, "update")
            if old_member_id and ("stack_member_id" in update_payload and old_member_id != new_member_id):
                _enforce_placement_asset_and_member_scope(conn, _user, stack_member_id=old_member_id, action="update")
            _enforce_placement_asset_and_member_scope(
                conn,
                _user,
                asset_id=new_asset_id,
                stack_member_id=new_member_id,
                action="update",
            )
        placement = rack_service.update_rack_device(
            conn,
            placement_id,
            require_asset_record=True,
            **update_payload,
        )
        invalidate_read_cache('rack_page')
        return {"success": True, "data": placement, "message": "Placement updated"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _rack_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/rack-placements/{placement_id}")
def api_delete_rack_placement(
    placement_id: str,
    _user=require_role("Operator"),
):
    """Delete a placement and clear its physical asset projection."""

    conn = get_db_connection()
    try:
        existing = rack_service.get_rack_device(conn, placement_id)
        rack = rack_service.get_rack(conn, str(existing.get("rack_id") or ""))
        rack_scope_service.enforce_loaded_rack(_user, rack, "delete", conn=conn)
        rack_service.delete_rack_device(conn, placement_id)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": None, "message": "Placement deleted"}
    except ValueError as exc:
        raise _rack_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/racks/{rack_id}/devices")
def api_list_rack_devices(rack_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        # Do not turn a typo or unauthorized object lookup into a successful
        # empty list; callers need a distinguishable 404 for reconciliation.
        rack = rack_service.get_rack(conn, rack_id)
        rack_scope_service.enforce_loaded_rack(_user, rack, "view")
        devices = rack_service.list_rack_devices(conn, rack_id)
        return {"success": True, "data": devices, "message": ""}
    except ValueError as exc:
        raise _rack_http_exception(exc, default_status=404) from exc
    finally:
        conn.close()


@router.post("/rack-devices")
def api_create_rack_device(body: RackDeviceCreate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        rack = rack_service.get_rack(conn, body.rack_id)
        rack_scope_service.enforce_loaded_rack(user, rack, "update", conn=conn)
        _enforce_placement_asset_and_member_scope(
            conn,
            user,
            asset_id=str(body.asset_id or ""),
            stack_member_id=str(body.stack_member_id or ""),
            action="update",
        )
        device = rack_service.create_rack_device(conn, **body.model_dump())
        invalidate_read_cache('rack_page')
        return {"success": True, "data": device, "message": "Device installed"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


@router.put("/rack-devices/{device_id}")
def api_update_rack_device(device_id: str, body: RackDeviceUpdate, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = rack_service.get_rack_device(conn, device_id)
        rack = rack_service.get_rack(conn, str(existing.get("rack_id") or ""))
        rack_scope_service.enforce_loaded_rack(user, rack, "update", conn=conn)
        if body.rack_id and body.rack_id != existing.get("rack_id"):
            target = rack_service.get_rack(conn, body.rack_id)
            rack_scope_service.enforce_loaded_rack(user, target, "update", conn=conn)
        update_payload = body.model_dump(exclude_unset=True)
        if "asset_id" in update_payload or "stack_member_id" in update_payload:
            new_asset_id = str(update_payload.get("asset_id") or "").strip()
            old_asset_id = str(existing.get("asset_id") or "").strip()
            new_member_id = str(update_payload.get("stack_member_id") or "").strip()
            old_member_id = str(existing.get("stack_member_id") or "").strip()
            if old_asset_id and ("asset_id" in update_payload and old_asset_id != new_asset_id):
                rack_scope_service.enforce_asset_scope(conn, user, old_asset_id, "update")
            if old_member_id and ("stack_member_id" in update_payload and old_member_id != new_member_id):
                _enforce_placement_asset_and_member_scope(conn, user, stack_member_id=old_member_id, action="update")
            _enforce_placement_asset_and_member_scope(
                conn,
                user,
                asset_id=new_asset_id,
                stack_member_id=new_member_id,
                action="update",
            )
        device = rack_service.update_rack_device(conn, device_id, **update_payload)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": device, "message": "Device updated"}
    except HTTPException:
        raise
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()


@router.delete("/rack-devices/{device_id}")
def api_delete_rack_device(device_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = rack_service.get_rack_device(conn, device_id)
        rack = rack_service.get_rack(conn, str(existing.get("rack_id") or ""))
        rack_scope_service.enforce_loaded_rack(user, rack, "delete", conn=conn)
        rack_service.delete_rack_device(conn, device_id)
        invalidate_read_cache('rack_page')
        return {"success": True, "data": None, "message": "Device removed"}
    except ValueError as e:
        raise _rack_http_exception(e) from e
    finally:
        conn.close()
