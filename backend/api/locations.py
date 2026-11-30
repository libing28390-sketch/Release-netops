"""locations.py — Spatial Locations Tree & Backfill API."""

from __future__ import annotations

import logging
from typing import Any, Optional

from core.rbac import require_role
from core.read_cache import invalidate_read_cache
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from services import location_service, rack_scope_service

logger = logging.getLogger(__name__)

router = APIRouter()


class LocationCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    location_type: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    code: str = Field(default="", max_length=64)
    parent_id: Optional[str] = Field(default=None, max_length=128)
    status: str = Field(default="active", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)


class LocationUpdate(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    location_type: Optional[str] = Field(default=None, min_length=1, max_length=64)
    status: Optional[str] = Field(default=None, min_length=1, max_length=32)
    metadata: Optional[dict[str, Any]] = None
    parent_id: Optional[str] = None
    site_id: Optional[str] = None


class LocationMove(BaseModel):
    new_parent_id: Optional[str] = Field(default=None, max_length=128)
    expected_revision: Optional[int] = Field(default=None, ge=1)


class RackBackfillRequest(BaseModel):
    site_id: Optional[str] = Field(default=None, max_length=128)
    dry_run: bool = True


def _location_http_exception(exc: ValueError) -> HTTPException:
    if isinstance(exc, location_service.LocationError):
        return HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )
    return HTTPException(
        status_code=400,
        detail={"code": "LOCATION_VALIDATION_ERROR", "message": str(exc) or "Invalid location request"},
    )


def _actor_id(user: dict) -> str:
    return str(user.get("id") or user.get("user_id") or user.get("username") or "").strip()


@router.get("/locations")
def api_list_locations(
    site_id: str = Query("", max_length=128),
    parent_id: Optional[str] = Query(None, max_length=128),
    location_type: str = Query("", max_length=64),
    q: str = Query("", max_length=128),
    include_tree: bool = Query(False),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        scope = rack_scope_service.allowed_rack_scope(conn, user, "view")
        items = location_service.list_locations(
            conn,
            site_id=site_id or None,
            tenant_id=scope.tenant_id,
            allowed_site_ids=scope.site_ids,
            parent_id=parent_id,
            location_type=location_type or None,
            q=q or None,
            include_tree=include_tree,
        )
        return {"success": True, "data": items, "message": ""}
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/locations")
def api_create_location(body: LocationCreate, user=require_role("Operator")):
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
        created = location_service.create_location(
            conn,
            site_id=str(resolved_site["id"]),
            location_type=body.location_type,
            name=body.name,
            code=body.code,
            parent_id=body.parent_id,
            status=body.status,
            metadata=body.metadata,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": created, "message": "Location created"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/locations/migration/audit")
def api_audit_rack_location_migration(
    site_id: str = Query("", max_length=128),
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        if site_id:
            rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=site_id,
                action="update",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
            allowed_sites = None
        else:
            scope = rack_scope_service.allowed_rack_scope(conn, user, "update")
            allowed_sites = scope.site_ids
        report = location_service.audit_rack_location_readiness(
            conn,
            site_id=site_id or None,
            allowed_site_ids=allowed_sites,
        )
        return {"success": True, "data": report, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/locations/migration/backfill")
def api_backfill_rack_locations(
    body: RackBackfillRequest,
    user=require_role("Administrator"),
):
    conn = get_db_connection()
    try:
        requested_site = str(body.site_id or "").strip()
        if requested_site:
            resolved = rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=requested_site,
                action="update",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
            requested_site = str(resolved["id"])
            allowed_sites = None
        else:
            scope = rack_scope_service.allowed_rack_scope(conn, user, "update")
            allowed_sites = scope.site_ids
        result = location_service.backfill_rack_locations(
            conn,
            site_id=requested_site or None,
            allowed_site_ids=allowed_sites,
            dry_run=body.dry_run,
            actor_id=_actor_id(user) or "system-backfill",
        )
        if not body.dry_run:
            invalidate_read_cache("rack_page")
        return {"success": True, "data": result, "message": "Rack location backfill completed"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/locations/{location_id}")
def api_get_location(location_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        loc = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, loc, "rack", "view", conn=conn)
        return {"success": True, "data": loc, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.patch("/locations/{location_id}")
def api_update_location(location_id: str, body: LocationUpdate, user=require_role("Operator")):
    fields_set = getattr(body, "model_fields_set", set())
    if "parent_id" in fields_set or "site_id" in fields_set:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "LOCATION_MOVE_REQUIRED",
                "message": "parent_id and site_id cannot be edited via PATCH; use /move within a site",
            },
        )
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "update", conn=conn)
        updated = location_service.update_location(
            conn,
            location_id,
            expected_revision=body.expected_revision,
            name=body.name,
            code=body.code,
            location_type=body.location_type,
            status=body.status,
            metadata=body.metadata,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": updated, "message": "Location updated"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.post("/locations/{location_id}/move")
def api_move_location(location_id: str, body: LocationMove, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "update", conn=conn)
        if body.new_parent_id:
            target_parent = location_service.get_location(conn, body.new_parent_id)
            rack_scope_service.enforce_loaded_resource(user, target_parent, "rack", "update", conn=conn)
        moved = location_service.move_location(
            conn,
            location_id,
            new_parent_id=body.new_parent_id,
            expected_revision=body.expected_revision,
            actor_id=_actor_id(user),
        )
        invalidate_read_cache("rack_page")
        return {"success": True, "data": moved, "message": "Location moved"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.delete("/locations/{location_id}")
def api_delete_location(location_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "delete", conn=conn)
        location_service.delete_location(conn, location_id, actor_id=_actor_id(user))
        invalidate_read_cache("rack_page")
        return {"success": True, "data": None, "message": "Location deleted"}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()


@router.get("/locations/{location_id}/overview")
def api_get_location_overview(location_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "view", conn=conn)
        overview = location_service.get_location_overview(conn, location_id)
        return {"success": True, "data": overview, "message": ""}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _location_http_exception(exc) from exc
    finally:
        conn.close()
