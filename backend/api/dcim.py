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
    return HTTPException(
        status_code=exc.status_code,
        detail={
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
        },
    )


def _is_admin_user(user: dict) -> bool:
    return str(user.get("role") or "") == "Administrator" or is_global_administrator(user)


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    if request.client:
        return request.client.host
    return None


@router.get("/maps/registry")
def api_list_map_registry(user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        entries = dcim_compliance_service.list_map_registry(
            conn,
            include_internal_evidence=_is_admin_user(user),
        )
        return {"success": True, "data": entries, "message": ""}
    finally:
        conn.close()


@router.get("/maps/globe/status")
def api_get_globe_status(user=require_role("Viewer")):
    del user
    conn = get_db_connection()
    try:
        status = dcim_compliance_service.get_globe_status(conn)
        return {"success": True, "data": status, "message": ""}
    finally:
        conn.close()


@router.get("/maps/globe/asset")
def api_get_globe_asset(user=require_role("Viewer")):
    del user
    conn = get_db_connection()
    try:
        asset = dcim_compliance_service.get_globe_asset(conn)
        return {"success": True, "data": asset, "message": ""}
    except dcim_compliance_service.DcimComplianceError as exc:
        raise _compliance_http_exception(exc) from exc
    finally:
        conn.close()


@router.put("/maps/registry/{map_id}")
def api_update_map_registry(
    map_id: str,
    body: MapComplianceRegistryUpdate,
    request: Request,
    user=require_role("Administrator"),
):
    conn = get_db_connection()
    try:
        payload = body.model_dump(exclude_unset=True)
        updated = dcim_compliance_service.update_map_registry_entry(
            conn,
            map_id,
            payload,
            actor=user,
            source_ip=_client_ip(request),
        )
        return {"success": True, "data": updated, "message": "Map compliance registry updated"}
    except dcim_compliance_service.DcimComplianceError as exc:
        raise _compliance_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/overview/summary")
def api_get_dcim_overview_summary(
    site_id: str = Query("", max_length=128, description="Optional site scope filter"),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        if not resource_action_allowed(user, "rack", "view", conn=conn):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "DCIM_ACCESS_FORBIDDEN",
                    "message": "Insufficient DCIM view permissions",
                },
            )
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        requested_site_id = str(site_id or "").strip()
        if requested_site_id:
            if scope.site_ids is not None and requested_site_id not in scope.site_ids:
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "SITE_SCOPE_FORBIDDEN",
                        "message": "Access denied for requested site",
                    },
                )
            if scope.tenant_id is not None:
                site_row = conn.execute(
                    "SELECT tenant_id FROM sites WHERE id = ? LIMIT 1",
                    (requested_site_id,),
                ).fetchone()
                if site_row is not None:
                    site_tenant = str(
                        (site_row["tenant_id"] if hasattr(site_row, "keys") else site_row[0])
                        or "tenant-default"
                    )
                    if site_tenant != scope.tenant_id:
                        raise HTTPException(
                            status_code=403,
                            detail={
                                "code": "SITE_SCOPE_FORBIDDEN",
                                "message": "Access denied for requested site",
                            },
                        )

        cache_key = f"dcim-overview:{scope.cache_key}:{requested_site_id}"
        cache_hit, cached = read_cache.get("rack_page", cache_key)
        if cache_hit:
            return cached

        summary = dcim_compliance_service.get_dcim_overview_summary(
            conn,
            site_id=requested_site_id,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        response = {"success": True, "data": summary, "message": ""}
        read_cache.set("rack_page", cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    finally:
        conn.close()
