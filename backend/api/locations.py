"""locations.py — Spatial Locations Tree & Backfill API."""

from __future__ import annotations

import logging
from typing import Any, Optional

from core.rbac import require_role
from core.read_cache import invalidate_read_cache
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from services import location_service, rack_scope_service, spatial_layout_service

logger = logging.getLogger(__name__)

router = APIRouter()


class InitialSpatialPlanInput(BaseModel):
    plan_kind: str = Field(default="room", max_length=32)
    name: Optional[str] = Field(default=None, max_length=128)
    width_m: float = 16.0
    depth_m: float = 12.0


class LocationCreate(BaseModel):
    site_id: str = Field(..., min_length=1, max_length=128)
    location_type: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    code: str = Field(default="", max_length=64)
    parent_id: Optional[str] = Field(default=None, max_length=128)
    status: str = Field(default="active", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)
    initial_plan: Optional[InitialSpatialPlanInput] = None


class LocationUpdate(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    location_type: Optional[str] = Field(default=None, min_length=1, max_length=64)
    status: Optional[str] = Field(default=None, min_length=1, max_length=32)
    metadata: Optional[dict[str, Any]] = None
    parent_id: Optional[str] = None
    site_id: Optional[str] = None


class LocationAtomicEdit(BaseModel):
    expected_revision: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    location_type: Optional[str] = Field(default=None, min_length=1, max_length=64)
    status: Optional[str] = Field(default=None, min_length=1, max_length=32)
    metadata: Optional[dict[str, Any]] = None
    parent_id: Optional[str] = Field(default=None, max_length=128)
    move_parent: bool = False


class LocationMove(BaseModel):
    new_parent_id: Optional[str] = Field(default=None, max_length=128)
    new_site_id: Optional[str] = Field(default=None, max_length=128)
    expected_revision: Optional[int] = Field(default=None, ge=1)


class RackBackfillRequest(BaseModel):
    site_id: Optional[str] = Field(default=None, max_length=128)
    dry_run: bool = True


def _location_http_exception(exc: ValueError) -> HTTPException:
    if isinstance(exc, (location_service.LocationError, spatial_layout_service.SpatialLayoutError)):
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
        actor = _actor_id(user)
        created = location_service.create_location(
            conn,
            site_id=str(resolved_site["id"]),
            location_type=body.location_type,
            name=body.name,
            code=body.code,
            parent_id=body.parent_id,
            status=body.status,
            metadata=body.metadata,
            actor_id=actor,
            commit=False,
        )
        result_data = dict(created)
        if body.initial_plan is not None:
            created_plan = spatial_layout_service.create_plan(
                conn,
                site_id=str(resolved_site["id"]),
                location_id=str(created["id"]),
                plan_kind=body.initial_plan.plan_kind,
                name=(body.initial_plan.name or created["name"]),
                width_m=body.initial_plan.width_m,
                depth_m=body.initial_plan.depth_m,
                actor_id=actor,
                commit=False,
            )
            result_data["plan"] = created_plan
        conn.commit()
        invalidate_read_cache("rack_page")
        return {"success": True, "data": result_data, "message": "Location created"}
    except HTTPException:
        conn.rollback()
        raise
    except ValueError as exc:
        conn.rollback()
        raise _location_http_exception(exc) from exc
    except Exception:
        conn.rollback()
        raise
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


@router.put("/locations/{location_id}")
def api_atomic_edit_location(location_id: str, body: LocationAtomicEdit, user=require_role("Operator")):
    """Atomically apply location field updates and optional parent move in one transaction."""
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "update", conn=conn)
        fields_set = getattr(body, "model_fields_set", set())
        should_move = bool(body.move_parent or "parent_id" in fields_set)
        target_parent_id = str(body.parent_id or "").strip() or None
        if should_move and target_parent_id:
            target_parent = location_service.get_location(conn, target_parent_id)
            rack_scope_service.enforce_loaded_resource(user, target_parent, "rack", "update", conn=conn)

        actor = _actor_id(user)
        current = existing
        next_expected_rev = body.expected_revision

        has_field_updates = any(
            k in fields_set for k in ("name", "code", "location_type", "status", "metadata")
        )
        if has_field_updates:
            current = location_service.update_location(
                conn,
                location_id,
                expected_revision=next_expected_rev,
                name=body.name,
                code=body.code,
                location_type=body.location_type,
                status=body.status,
                metadata=body.metadata,
                actor_id=actor,
                commit=False,
            )
            next_expected_rev = int(current["revision"])

        current_parent = str(current.get("parent_id") or "").strip() or None
        if should_move and target_parent_id != current_parent:
            current = location_service.move_location(
                conn,
                location_id,
                new_parent_id=target_parent_id,
                expected_revision=next_expected_rev,
                actor_id=actor,
                commit=False,
            )
        elif not has_field_updates and next_expected_rev is not None:
            if int(existing["revision"]) != int(next_expected_rev):
                raise location_service.LocationError(
                    "REVISION_CONFLICT",
                    "Location was modified concurrently; refresh and retry with the latest revision",
                    status_code=409,
                    details={
                        "location_id": location_id,
                        "expected_revision": next_expected_rev,
                        "actual_revision": int(existing["revision"]),
                    },
                )

        conn.commit()
        invalidate_read_cache("rack_page")
        return {"success": True, "data": current, "message": "Location updated"}
    except HTTPException:
        conn.rollback()
        raise
    except ValueError as exc:
        conn.rollback()
        raise _location_http_exception(exc) from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/locations/{location_id}/move")
def api_move_location(location_id: str, body: LocationMove, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "update", conn=conn)
        target_site_id = str(body.new_site_id or "").strip() or None
        if body.new_parent_id:
            target_parent = location_service.get_location(conn, body.new_parent_id)
            rack_scope_service.enforce_loaded_resource(user, target_parent, "rack", "update", conn=conn)
            target_site_id = str(target_parent["site_id"])
        elif target_site_id and target_site_id != str(existing["site_id"]):
            rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=target_site_id,
                action="update",
                resource_type="rack",
                allow_single_active_fallback=False,
            )
        moved = location_service.move_location(
            conn,
            location_id,
            new_parent_id=body.new_parent_id,
            new_site_id=target_site_id,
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
