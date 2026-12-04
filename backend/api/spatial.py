"""spatial.py — Spatial Plans, 2D/3D Layout, and Background Calibration API."""

from __future__ import annotations

import logging
from typing import Any, Optional

from core.rbac import require_role
from core.read_cache import RACK_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from database import get_db_connection
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from services import location_service, rack_scope_service, spatial_layout_service

logger = logging.getLogger(__name__)

router = APIRouter()


class SpatialPlanCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    location_id: Optional[str] = Field(default=None, max_length=128)
    plan_kind: str = Field(default="room", max_length=32)
    name: str = Field(..., min_length=1, max_length=128)
    width_m: float
    depth_m: float
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0
    axis_convention: str = Field(default="right_forward_up", max_length=64)
    meters_per_px: Optional[float] = None
    rotation_deg: float = 0.0


class SpatialPlanUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    width_m: Optional[float] = Field(default=None, gt=0, le=5000)
    depth_m: Optional[float] = Field(default=None, gt=0, le=5000)


class SpatialLayoutItemInput(BaseModel):
    id: Optional[str] = Field(default=None, max_length=128)
    item_type: str = Field(..., min_length=1, max_length=32)
    label: str = Field(default="", max_length=160)
    rack_id: Optional[str] = Field(default=None, max_length=128)
    asset_id: Optional[str] = Field(default=None, max_length=128)
    odf_frame_id: Optional[str] = Field(default=None, max_length=128)
    anchor_location_id: Optional[str] = Field(default=None, max_length=128)
    x_m: float = 0.0
    y_m: float = 0.0
    z_m: float = 0.0
    width_m: float
    depth_m: float
    height_m: float
    rotation_deg: float = 0.0
    mount_surface: str = Field(default="floor", max_length=32)
    is_authoritative: int | bool = 1
    metadata: dict[str, Any] = Field(default_factory=dict)


class SpatialLayoutSaveRequest(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    allow_collisions: bool = True
    items: list[SpatialLayoutItemInput] = Field(default_factory=list)


def _spatial_http_exception(exc: ValueError) -> HTTPException:
    if isinstance(exc, (spatial_layout_service.SpatialLayoutError, location_service.LocationError)):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )
    message = str(exc) or "Invalid spatial request"
    if "site not found" in message.lower():
        return HTTPException(
            status_code=404,
            detail={"code": "SITE_NOT_FOUND", "message": message},
        )
    return HTTPException(
        status_code=400,
        detail={"code": "SPATIAL_VALIDATION_ERROR", "message": message},
    )


def _actor_id(user: dict[str, Any]) -> str:
    return str(user.get("id") or user.get("user_id") or user.get("username") or "").strip()


@router.get("/spatial/plans")
def api_list_spatial_plans(
    site_id: str = Query("", max_length=128),
    location_id: str = Query("", max_length=128),
    plan_kind: str = Query("", max_length=32),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        cache_key = f"spatial-plans:{scope.cache_key}:{site_id}:{location_id}:{plan_kind}"
        cache_hit, cached = read_cache.get("rack_page", cache_key)
        if cache_hit:
            return cached
        plans = spatial_layout_service.list_plans(
            conn,
            site_id=site_id or None,
            location_id=location_id or None,
            plan_kind=plan_kind or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
        )
        response = {"success": True, "data": plans, "message": ""}
        read_cache.set("rack_page", cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/spatial/plans")
def api_create_spatial_plan(body: SpatialPlanCreate, user=require_role("Operator")):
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
        created = spatial_layout_service.create_plan(
            conn,
            site_id=str(resolved_site["id"]),
            location_id=body.location_id,
            plan_kind=body.plan_kind,
            name=body.name,
            width_m=body.width_m,
            depth_m=body.depth_m,
            origin_x_m=body.origin_x_m,
            origin_y_m=body.origin_y_m,
            axis_convention=body.axis_convention,
            meters_per_px=body.meters_per_px,
            rotation_deg=body.rotation_deg,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": created, "message": "Spatial plan created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/spatial/locations/{location_id}/plan")
def api_get_location_spatial_plan(location_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        loc = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, loc, "rack", "view", conn=conn)
        plan = spatial_layout_service.get_plan_by_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "view", conn=conn)
        return {"success": True, "data": plan, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.patch("/spatial/plans/{plan_id}")
def api_update_spatial_plan(
    plan_id: str,
    body: SpatialPlanUpdate,
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        plan = spatial_layout_service.get_plan(conn, plan_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "update", conn=conn)
        updated = spatial_layout_service.update_plan(
            conn,
            plan_id,
            name=body.name,
            width_m=body.width_m,
            depth_m=body.depth_m,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": updated, "message": "Spatial plan updated"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/spatial/plans/{plan_id}/layout")
def api_get_spatial_plan_layout(plan_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        plan = spatial_layout_service.get_plan(conn, plan_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "view", conn=conn)
        layout = spatial_layout_service.get_plan_layout(conn, plan_id, plan=plan)
        return {"success": True, "data": layout, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.put("/spatial/plans/{plan_id}/layout")
def api_save_spatial_plan_layout(
    plan_id: str,
    body: SpatialLayoutSaveRequest,
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        plan = spatial_layout_service.get_plan(conn, plan_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "update", conn=conn)
        saved = spatial_layout_service.save_plan_layout(
            conn,
            plan_id,
            body.expected_revision,
            [item.model_dump() for item in body.items],
            allow_collisions=body.allow_collisions,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": saved, "message": "Spatial layout saved"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/spatial/plans/{plan_id}/background")
def api_upload_spatial_plan_background(
    plan_id: str,
    file: UploadFile = File(...),
    meters_per_px: Optional[float] = Form(default=None),
    origin_x_m: Optional[float] = Form(default=None),
    origin_y_m: Optional[float] = Form(default=None),
    rotation_deg: Optional[float] = Form(default=None),
    expected_revision: Optional[int] = Form(default=None),
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        plan = spatial_layout_service.get_plan(conn, plan_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "update", conn=conn)
        content = file.file.read(spatial_layout_service.MAX_BACKGROUND_BYTES + 1)
        if len(content) > spatial_layout_service.MAX_BACKGROUND_BYTES:
            raise spatial_layout_service.SpatialLayoutError(
                "BACKGROUND_TOO_LARGE",
                f"Background image exceeds {spatial_layout_service.MAX_BACKGROUND_BYTES} byte limit",
                status_code=422,
            )
        updated = spatial_layout_service.upload_plan_background(
            conn,
            plan_id,
            content=content,
            content_type=file.content_type,
            filename=file.filename,
            meters_per_px=meters_per_px,
            origin_x_m=origin_x_m,
            origin_y_m=origin_y_m,
            rotation_deg=rotation_deg,
            expected_revision=expected_revision,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": updated, "message": "Spatial plan background uploaded"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        try:
            file.file.close()
        except Exception:
            pass
        conn.close()


@router.get("/spatial/plans/{plan_id}/background")
def api_get_spatial_plan_background(plan_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        plan = spatial_layout_service.get_plan(conn, plan_id)
        rack_scope_service.enforce_loaded_resource(user, plan, "rack", "view", conn=conn)
        content, media_type, _ = spatial_layout_service.get_plan_background_content(conn, plan_id)
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Cache-Control": "private, max-age=300",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Content-Disposition": "inline",
            },
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise _spatial_http_exception(exc) from exc
    finally:
        conn.close()
