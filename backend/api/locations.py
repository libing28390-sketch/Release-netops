"""locations.py — Spatial Locations Tree & Backfill API."""

from __future__ import annotations

import logging
from typing import Any, Optional

from core.rbac import require_role
from core.read_cache import RACK_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from services import cmdb_service, location_service, rack_scope_service, rack_service, spatial_layout_service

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


class CustomRackGroupInput(BaseModel):
    prefix: str = Field(default="R", min_length=1, max_length=32)
    count: int = Field(default=1, ge=1, le=64)
    total_u: int = Field(default=42, ge=6, le=60)
    width_mm: int = Field(default=600, ge=300, le=1600)
    depth_mm: int = Field(default=1000, ge=400, le=1600)
    power_capacity_watts: Optional[int] = Field(default=None, ge=0, le=100000)
    row_label: Optional[str] = Field(default=None, max_length=16)
    description: str = Field(default="", max_length=200)


class QuickFloorRoomSpec(BaseModel):
    floor_name: str = Field(..., min_length=1, max_length=128)
    room_names: list[str] = Field(default_factory=list, max_length=24)


class QuickRoomCreate(BaseModel):
    site_id: Optional[str] = Field(default=None, max_length=128)
    new_site_name: Optional[str] = Field(default=None, max_length=100)
    new_site_city: str = Field(default="", max_length=100)
    building_id: Optional[str] = Field(default=None, max_length=128)
    building_name: Optional[str] = Field(default=None, max_length=128)
    floor_id: Optional[str] = Field(default=None, max_length=128)
    floor_name: Optional[str] = Field(default=None, max_length=128)
    extra_floor_names: list[str] = Field(default_factory=list, max_length=32)
    floor_rooms: list[QuickFloorRoomSpec] = Field(default_factory=list, max_length=32)
    apply_to_all_new_floors: bool = False
    attach_to_floor: bool = False
    room_name: Optional[str] = Field(default="", max_length=128)
    location_type: str = Field(default="server_room", max_length=64)
    width_m: float = Field(default=16.0, gt=0, le=5000)
    depth_m: float = Field(default=12.0, gt=0, le=5000)
    rack_count: int = Field(default=0, ge=0, le=64)
    rack_rows: int = Field(default=2, ge=1, le=8)
    rack_prefix: str = Field(default="R", max_length=32)
    rack_total_u: int = Field(default=42, ge=6, le=60)
    custom_racks: list[CustomRackGroupInput] = Field(default_factory=list, max_length=16)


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
        cache_key = f"locations:{scope.cache_key}:{site_id}:{parent_id or ''}:{location_type}:{q}:{1 if include_tree else 0}"
        cache_hit, cached = read_cache.get("rack_page", cache_key)
        if cache_hit:
            return cached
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
        response = {"success": True, "data": items, "message": ""}
        read_cache.set("rack_page", cache_key, response, RACK_CACHE_TTL_SECONDS)
        return response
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


def _find_child_location_by_name(
    conn,
    *,
    site_id: str,
    location_type: str,
    name: str,
    parent_id: str | None,
) -> dict[str, Any] | None:
    clean_name = str(name or "").strip().lower()
    if parent_id is None:
        row = conn.execute(
            """SELECT * FROM locations
                WHERE site_id = ?
                  AND LOWER(COALESCE(location_type, '')) = ?
                  AND parent_id IS NULL
                  AND LOWER(TRIM(name)) = ?
                LIMIT 1""",
            (site_id, location_type.lower(), clean_name),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT * FROM locations
                WHERE site_id = ?
                  AND LOWER(COALESCE(location_type, '')) = ?
                  AND parent_id = ?
                  AND LOWER(TRIM(name)) = ?
                LIMIT 1""",
            (site_id, location_type.lower(), parent_id, clean_name),
        ).fetchone()
    return dict(row) if row is not None else None


@router.post("/locations/quick-room")
def api_quick_create_room(body: QuickRoomCreate, user=require_role("Operator")):
    """One-step transactional server room creation: site -> building -> floor -> room -> plan -> optional preset racks."""
    conn = get_db_connection()
    try:
        actor = _actor_id(user)
        created_site: dict[str, Any] | None = None
        if body.new_site_name and body.new_site_name.strip():
            tenant_id = tenant_id_for_write(requested=None, user=user)
            created_site = cmdb_service.create_site(
                conn,
                site_name=body.new_site_name.strip(),
                country="中国" if body.new_site_city.strip() else "",
                city=body.new_site_city.strip(),
                contact_name="",
                contact_phone="",
                contact_email="",
                tenant_id=tenant_id,
                commit=False,
            )
            resolved_site = created_site
        else:
            resolved_site = rack_scope_service.resolve_and_enforce_site(
                conn,
                user,
                site_id=str(body.site_id or "").strip(),
                action="create",
                resource_type="rack",
                allow_single_active_fallback=True,
            )

        site_id = str(resolved_site["id"])
        site_name = str(resolved_site.get("site_name") or resolved_site.get("site_code") or "")

        # 1. Resolve or create Building
        building: dict[str, Any]
        if body.building_id and body.building_id.strip():
            building = location_service.get_location(conn, body.building_id.strip())
            if str(building.get("site_id") or "") != site_id:
                raise location_service.LocationError(
                    "SITE_MISMATCH",
                    "Selected building does not belong to the target site",
                    status_code=422,
                )
        else:
            b_name = (body.building_name or "").strip() or "默认楼栋"
            existing_b = _find_child_location_by_name(
                conn,
                site_id=site_id,
                location_type="building",
                name=b_name,
                parent_id=None,
            )
            if existing_b is not None:
                building = existing_b
            else:
                building = location_service.create_location(
                    conn,
                    site_id=site_id,
                    location_type="building",
                    name=b_name,
                    parent_id=None,
                    actor_id=actor,
                    commit=False,
                )

        # 2. Resolve or create Floor
        floor: dict[str, Any]
        if body.floor_id and body.floor_id.strip():
            floor = location_service.get_location(conn, body.floor_id.strip())
            if str(floor.get("site_id") or "") != site_id:
                raise location_service.LocationError(
                    "SITE_MISMATCH",
                    "Selected floor does not belong to the target site",
                    status_code=422,
                )
        else:
            f_name = (body.floor_name or "").strip() or "1F"
            existing_f = _find_child_location_by_name(
                conn,
                site_id=site_id,
                location_type="floor",
                name=f_name,
                parent_id=str(building["id"]),
            )
            if existing_f is not None:
                floor = existing_f
            else:
                floor = location_service.create_location(
                    conn,
                    site_id=site_id,
                    location_type="floor",
                    name=f_name,
                    parent_id=str(building["id"]),
                    actor_id=actor,
                    commit=False,
                )

        # 2b. Optionally create any additional auto-incremented floors in the same building
        extra_floors: list[dict[str, Any]] = []
        seen_floor_names = {str(floor.get("name") or "").strip().lower()}
        for raw_extra in (body.extra_floor_names or [])[:32]:
            clean_extra = str(raw_extra or "").strip()[:128]
            if not clean_extra or clean_extra.lower() in seen_floor_names:
                continue
            seen_floor_names.add(clean_extra.lower())
            existing_extra = _find_child_location_by_name(
                conn,
                site_id=site_id,
                location_type="floor",
                name=clean_extra,
                parent_id=str(building["id"]),
            )
            if existing_extra is not None:
                extra_floors.append(existing_extra)
            else:
                extra_floors.append(
                    location_service.create_location(
                        conn,
                        site_id=site_id,
                        location_type="floor",
                        name=clean_extra,
                        parent_id=str(building["id"]),
                        actor_id=actor,
                        commit=False,
                    )
                )

        # 3 & 4. Create Room(s) + Initial Spatial Plan(s) + Optional Racks
        # Build unified list of (floor_dict, room_name_or_none_for_attach) tasks
        room_tasks: list[tuple[dict[str, Any], str | None]] = []
        if body.floor_rooms and not body.attach_to_floor:
            floor_by_lower: dict[str, dict[str, Any]] = {
                str(floor.get("name") or "").strip().lower(): floor,
            }
            for ef in extra_floors:
                floor_by_lower[str(ef.get("name") or "").strip().lower()] = ef

            for spec in body.floor_rooms:
                fl_key = spec.floor_name.strip()
                if not fl_key:
                    continue
                target_fl = floor_by_lower.get(fl_key.lower())
                if target_fl is None:
                    existing_fl = _find_child_location_by_name(
                        conn,
                        site_id=site_id,
                        location_type="floor",
                        name=fl_key,
                        parent_id=str(building["id"]),
                    )
                    if existing_fl is not None:
                        target_fl = existing_fl
                    else:
                        target_fl = location_service.create_location(
                            conn,
                            site_id=site_id,
                            location_type="floor",
                            name=fl_key,
                            parent_id=str(building["id"]),
                            actor_id=actor,
                            commit=False,
                        )
                    floor_by_lower[fl_key.lower()] = target_fl
                    if target_fl["id"] != floor["id"] and all(e["id"] != target_fl["id"] for e in extra_floors):
                        extra_floors.append(target_fl)

                seen_rm_in_fl: set[str] = set()
                for raw_rm in spec.room_names:
                    clean_rm = str(raw_rm or "").strip()[:128]
                    if not clean_rm or clean_rm.lower() in seen_rm_in_fl:
                        continue
                    seen_rm_in_fl.add(clean_rm.lower())
                    room_tasks.append((target_fl, clean_rm))

            if not room_tasks:
                raise location_service.LocationError(
                    "ROOM_NAME_REQUIRED",
                    "At least one room name is required",
                    status_code=422,
                )
        else:
            target_floors: list[dict[str, Any]] = [floor]
            if body.apply_to_all_new_floors and extra_floors:
                target_floors.extend(extra_floors)
            multi_floor_apply = len(target_floors) > 1

            if not body.attach_to_floor and not (body.room_name or "").strip():
                raise location_service.LocationError(
                    "ROOM_NAME_REQUIRED",
                    "room_name is required when attach_to_floor is false",
                    status_code=422,
                )

            for target_fl in target_floors:
                if body.attach_to_floor:
                    room_tasks.append((target_fl, None))
                else:
                    fl_label = str(target_fl.get("name") or "1F").strip() or "1F"
                    base_room_name = (body.room_name or "").strip()
                    effective_room_name = (
                        f"{fl_label}-{base_room_name}" if multi_floor_apply else base_room_name
                    )[:128]
                    room_tasks.append((target_fl, effective_room_name))

        multi_room_batch = len(room_tasks) > 1
        created_rooms: list[dict[str, Any]] = []
        created_plans: list[dict[str, Any]] = []
        created_racks: list[dict[str, Any]] = []
        primary_room: dict[str, Any] | None = None
        primary_plan: dict[str, Any] | None = None

        room_type = (body.location_type or "server_room").strip().lower()
        if room_type not in {"server_room", "telecom_closet", "workshop", "zone"}:
            room_type = "server_room"

        for task_idx, (target_fl, requested_room_name) in enumerate(room_tasks):
            fl_label = str(target_fl.get("name") or "1F").strip() or "1F"
            if requested_room_name is None:
                cur_room = target_fl
                existing_plan_row = conn.execute(
                    "SELECT * FROM spatial_plans WHERE location_id = ? ORDER BY created_at ASC LIMIT 1",
                    (str(target_fl["id"]),),
                ).fetchone()
                if existing_plan_row is not None:
                    cur_plan = dict(existing_plan_row)
                else:
                    cur_plan = spatial_layout_service.create_plan(
                        conn,
                        site_id=site_id,
                        location_id=str(target_fl["id"]),
                        plan_kind="room",
                        name=fl_label,
                        width_m=body.width_m,
                        depth_m=body.depth_m,
                        actor_id=actor,
                        commit=False,
                    )
            else:
                cur_room = location_service.create_location(
                    conn,
                    site_id=site_id,
                    location_type=room_type,
                    name=requested_room_name,
                    parent_id=str(target_fl["id"]),
                    actor_id=actor,
                    commit=False,
                )
                cur_plan = spatial_layout_service.create_plan(
                    conn,
                    site_id=site_id,
                    location_id=str(cur_room["id"]),
                    plan_kind="room",
                    name=cur_room["name"],
                    width_m=body.width_m,
                    depth_m=body.depth_m,
                    actor_id=actor,
                    commit=False,
                )

            created_rooms.append({**cur_room, "plan": cur_plan})
            created_plans.append(cur_plan)
            if primary_room is None:
                primary_room = cur_room
                primary_plan = cur_plan

            # Distinguish rack prefixes cleanly when generating across multiple rooms/floors
            scope_prefix_tag = ""
            if multi_room_batch:
                if requested_room_name is None:
                    scope_prefix_tag = fl_label
                else:
                    scope_prefix_tag = f"{fl_label}-M{task_idx + 1}"

            layout_items: list[dict[str, Any]] = []
            if body.custom_racks:
                expanded_specs: list[dict[str, Any]] = []
                for g_idx, grp in enumerate(body.custom_racks):
                    grp_prefix = (grp.prefix or "R").strip() or "R"
                    if scope_prefix_tag:
                        grp_prefix = f"{scope_prefix_tag}-{grp_prefix}"
                    grp_row = (grp.row_label or "").strip() or chr(ord("A") + (g_idx % 26))
                    for item_i in range(grp.count):
                        if len(expanded_specs) >= 64:
                            break
                        expanded_specs.append(
                            {
                                "name": f"{grp_prefix}-{grp_row}{item_i + 1:02d}",
                                "row": grp_row,
                                "row_idx": g_idx,
                                "col_idx": item_i,
                                "total_u": grp.total_u,
                                "width_mm": grp.width_mm,
                                "depth_mm": grp.depth_mm,
                                "power_capacity_watts": grp.power_capacity_watts,
                                "description": (grp.description or "").strip(),
                            }
                        )
                    if len(expanded_specs) >= 64:
                        break

                aisle_y = 2.6
                row_groups: dict[int, list[dict[str, Any]]] = {}
                for sp in expanded_specs:
                    row_groups.setdefault(sp["row_idx"], []).append(sp)
                total_rows = max(1, len(row_groups))
                total_rows_d = (total_rows - 1) * aisle_y + 1.1
                start_y = max(1.5, (body.depth_m - total_rows_d) / 2.0 + 0.55)

                for r_order, (_, grp_items) in enumerate(sorted(row_groups.items())):
                    cursor_x = 0.0
                    widths_m = [max(0.4, round(it["width_mm"] / 1000.0, 2)) for it in grp_items]
                    total_w = sum(w + 0.12 for w in widths_m)
                    base_x = max(1.0, (body.width_m - total_w) / 2.0)
                    y_m = round(min(body.depth_m - 0.8, start_y + r_order * aisle_y), 2)
                    rotation_deg = 180.0 if (r_order % 2 == 1) else 0.0

                    for idx_in_row, sp in enumerate(grp_items):
                        rack_w = widths_m[idx_in_row]
                        rack_d = max(0.4, round(sp["depth_mm"] / 1000.0, 2))
                        rack_h = round(max(1.2, sp["total_u"] * 0.04445 + 0.15), 2)
                        created_rack = rack_service.create_rack(
                            conn,
                            name=sp["name"],
                            datacenter=site_name,
                            floor=fl_label,
                            room=str(cur_room.get("name") or ""),
                            row=sp["row"],
                            total_u=sp["total_u"],
                            power_capacity_watts=sp["power_capacity_watts"],
                            description=sp["description"],
                            site_id=site_id,
                            location_id=str(cur_room["id"]),
                            width_mm=sp["width_mm"],
                            depth_mm=sp["depth_mm"],
                            commit=False,
                        )
                        created_racks.append(created_rack)
                        x_m = round(min(body.width_m - 0.6, base_x + cursor_x + rack_w / 2.0), 2)
                        cursor_x += rack_w + 0.12
                        layout_items.append(
                            {
                                "item_type": "rack",
                                "label": sp["name"],
                                "rack_id": str(created_rack["id"]),
                                "x_m": x_m,
                                "y_m": y_m,
                                "z_m": 0.0,
                                "width_m": rack_w,
                                "depth_m": rack_d,
                                "height_m": rack_h,
                                "rotation_deg": rotation_deg,
                                "mount_surface": "floor",
                                "is_authoritative": 1,
                                "metadata": {},
                            }
                        )
            elif body.rack_count > 0:
                rows_count = max(1, min(body.rack_rows, body.rack_count))
                per_row = (body.rack_count + rows_count - 1) // rows_count
                rack_w = 0.6
                rack_d = 1.0
                rack_h = round(max(1.2, body.rack_total_u * 0.04445 + 0.15), 2)
                pitch_x = 0.72
                aisle_y = 2.6
                total_row_w = per_row * pitch_x
                start_x = max(1.2, (body.width_m - total_row_w) / 2.0 + rack_w / 2.0)
                total_rows_d = (rows_count - 1) * aisle_y + rack_d
                start_y = max(1.5, (body.depth_m - total_rows_d) / 2.0 + rack_d / 2.0)
                prefix = (body.rack_prefix or "R").strip() or "R"
                if scope_prefix_tag:
                    prefix = f"{scope_prefix_tag}-{prefix}"

                for idx in range(body.rack_count):
                    r_idx = idx // per_row
                    c_idx = idx % per_row
                    row_label = chr(ord("A") + (r_idx % 26))
                    rack_name = f"{prefix}-{row_label}{c_idx + 1:02d}"
                    created_rack = rack_service.create_rack(
                        conn,
                        name=rack_name,
                        datacenter=site_name,
                        floor=fl_label,
                        room=str(cur_room.get("name") or ""),
                        row=row_label,
                        total_u=body.rack_total_u,
                        site_id=site_id,
                        location_id=str(cur_room["id"]),
                        width_mm=600,
                        depth_mm=1000,
                        commit=False,
                    )
                    created_racks.append(created_rack)
                    x_m = round(min(body.width_m - 0.8, start_x + c_idx * pitch_x), 2)
                    y_m = round(min(body.depth_m - 0.8, start_y + r_idx * aisle_y), 2)
                    rotation_deg = 180.0 if (r_idx % 2 == 1) else 0.0
                    layout_items.append(
                        {
                            "item_type": "rack",
                            "label": rack_name,
                            "rack_id": str(created_rack["id"]),
                            "x_m": x_m,
                            "y_m": y_m,
                            "z_m": 0.0,
                            "width_m": rack_w,
                            "depth_m": rack_d,
                            "height_m": rack_h,
                            "rotation_deg": rotation_deg,
                            "mount_surface": "floor",
                            "is_authoritative": 1,
                            "metadata": {},
                        }
                    )

            if layout_items:
                spatial_layout_service.save_plan_layout(
                    conn,
                    str(cur_plan["id"]),
                    int(cur_plan.get("revision") or 1),
                    layout_items,
                    allow_collisions=True,
                    actor_id=actor,
                    commit=False,
                )

        room = primary_room or floor
        plan = primary_plan or created_plans[0]

        conn.commit()
        invalidate_read_cache("rack_page")
        invalidate_read_cache("references")
        return {
            "success": True,
            "data": {
                "site": resolved_site,
                "building": building,
                "floor": floor,
                "extra_floors": extra_floors,
                "room": {**room, "plan": plan},
                "rooms": created_rooms,
                "plan": plan,
                "plans": created_plans,
                "racks": created_racks,
                "created_site": created_site is not None,
            },
            "message": "Server room created",
        }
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
def api_delete_location(
    location_id: str,
    cascade_empty: bool = Query(False),
    user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        existing = location_service.get_location(conn, location_id)
        rack_scope_service.enforce_loaded_resource(user, existing, "rack", "delete", conn=conn)
        location_service.delete_location(
            conn,
            location_id,
            actor_id=_actor_id(user),
            cascade_empty=cascade_empty,
        )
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
