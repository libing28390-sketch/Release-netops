"""dcim.py — DCIM Overview Aggregation and MapComplianceRegistry Release Gate API."""
from __future__ import annotations
import logging
from typing import Optional
from core.rbac import is_global_administrator, require_role, resource_action_allowed
from core.read_cache import RACK_CACHE_TTL_SECONDS, read_cache
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from services import dcim_compliance_service, rack_scope_service
logger = logging.getLogger(__name__)
router = APIRouter(prefix="/dcim", tags=["DCIM"])

class MapComplianceRegistryUpdate(BaseModel):
    version: Optional[str] = Field(default=None, max_length=64)
    source_url: Optional[str] = Field(default=None, max_length=1024)
    source_approval_number: Optional[str] = Field(default=None, max_length=128)
    product_approval_number: Optional[str] = Field(default=None, max_length=128)
    review_status: Optional[str] = Field(default=None, max_length=32)
    review_basis_ref: Optional[str] = Field(default=None, max_length=512)
    license_evidence_ref: Optional[str] = Field(default=None, max_length=512)
    allowed_use_scopes: Optional[list[str]] = None
    coordinate_system: Optional[str] = Field(default=None, max_length=64)
    projection: Optional[str] = Field(default=None, max_length=128)
    sha256: Optional[str] = Field(default=None, max_length=128)
    valid_until: Optional[str] = Field(default=None, max_length=64)
    release_status: Optional[str] = Field(default=None, max_length=32)

def _compliance_http_exception(exc: dcim_compliance_service.DcimComplianceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, "details": exc.details})

def _is_admin_user(user: dict) -> bool:
    return str(user.get("role") or "") == "Administrator" or is_global_administrator(user)

def _client_ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for", "").strip()
    return (fwd.split(",")[0].strip() or None) if fwd else (request.client.host if request.client else None)

def _dcim_run(fn):
    conn = get_db_connection()
    try:
        return fn(conn)
    except dcim_compliance_service.DcimComplianceError as exc:
        raise _compliance_http_exception(exc) from exc
    finally:
        conn.close()

@router.get("/maps/registry")
def api_list_map_registry(user=require_role("Viewer")):
    return _dcim_run(lambda conn: {"success": True, "data": dcim_compliance_service.list_map_registry(conn, include_internal_evidence=_is_admin_user(user)), "message": ""})

@router.get("/maps/globe/status")
def api_get_globe_status(user=require_role("Viewer")):
    del user
    return _dcim_run(lambda conn: {"success": True, "data": dcim_compliance_service.get_globe_status(conn), "message": ""})

@router.get("/maps/globe/asset")
def api_get_globe_asset(user=require_role("Viewer")):
    del user
    return _dcim_run(lambda conn: {"success": True, "data": dcim_compliance_service.get_globe_asset(conn), "message": ""})

@router.put("/maps/registry/{map_id}")
def api_update_map_registry(map_id: str, body: MapComplianceRegistryUpdate, request: Request, user=require_role("Administrator")):
    return _dcim_run(lambda conn: {
        "success": True,
        "data": dcim_compliance_service.update_map_registry_entry(conn, map_id, body.model_dump(exclude_unset=True), actor=user, source_ip=_client_ip(request)),
        "message": "Map compliance registry updated",
    })

@router.get("/overview/summary")
def api_get_dcim_overview_summary(site_id: str = Query("", max_length=128, description="Optional site scope filter"), user=require_role("Viewer")):
    def _op(conn):
        if not resource_action_allowed(user, "rack", "view", conn=conn):
            raise HTTPException(status_code=403, detail={"code": "DCIM_ACCESS_FORBIDDEN", "message": "Insufficient DCIM view permissions"})
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        req_site = str(site_id or "").strip()
        if req_site:
            if scope.site_ids is not None and req_site not in scope.site_ids:
                raise HTTPException(status_code=403, detail={"code": "SITE_SCOPE_FORBIDDEN", "message": "Access denied for requested site"})
            if scope.tenant_id is not None:
                srow = conn.execute("SELECT tenant_id FROM sites WHERE id = ? LIMIT 1", (req_site,)).fetchone()
                if srow is not None and str((srow["tenant_id"] if hasattr(srow, "keys") else srow[0]) or "tenant-default") != scope.tenant_id:
                    raise HTTPException(status_code=403, detail={"code": "SITE_SCOPE_FORBIDDEN", "message": "Access denied for requested site"})
        ck = f"dcim-overview:{scope.cache_key}:{req_site}"
        hit, cached = read_cache.get("rack_page", ck)
        if hit:
            return cached
        resp = {"success": True, "data": dcim_compliance_service.get_dcim_overview_summary(conn, site_id=req_site, tenant_id=scope.tenant_id, allowed_site_ids=scope.site_ids), "message": ""}
        read_cache.set("rack_page", ck, resp, RACK_CACHE_TTL_SECONDS)
        return resp
    return _dcim_run(_op)
