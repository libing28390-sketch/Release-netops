"""Spatial plans, 2D/3D shared layout engine, and controlled background storage service."""

from __future__ import annotations

import io
import json
import math
import os
import re
import uuid
import zlib
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

PLAN_KINDS = ("room", "floor", "campus")
ITEM_TYPES = ("rack", "odf", "crac", "pdu", "ups", "battery", "column", "door", "wall", "fire", "console", "hotspot", "asset", "fiber_tray")
COLLIDABLE_ITEM_TYPES = frozenset({"rack", "odf", "crac", "pdu", "ups", "battery", "column", "fire", "console", "asset"})
MOUNT_SURFACES = ("floor", "wall", "pillar", "ceiling", "rack_mounted")
AXIS_CONVENTIONS = ("right_forward_up",)

MAX_BACKGROUND_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_BACKGROUND_EDGE_PX = 16_384
MAX_BACKGROUND_PIXELS = 64_000_000
_COLLISION_EPSILON = 1e-6
_SAFE_STORAGE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+\.(png|webp)$")

SPATIAL_PLANS_DIR = Path(__file__).resolve().parents[1] / "data" / "spatial_plans"


class SpatialLayoutError(ValueError):
    """Structured domain exception for spatial plan and layout operations."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        values = {k: row[k] for k in row.keys()}
    elif isinstance(row, dict):
        values = dict(row)
    else:
        return {}
    return {
        key: float(value) if isinstance(value, Decimal) else value
        for key, value in values.items()
    }


def _is_pg(conn) -> bool:
    return conn.__class__.__module__.startswith(("database", "psycopg"))


def _lock_plan(conn, plan_id: str) -> None:
    if not plan_id or not _is_pg(conn):
        return
    conn.execute("SELECT id FROM spatial_plans WHERE id = ? FOR UPDATE", (plan_id,))


def _require_finite_float(value: Any, field: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or value is None:
        raise SpatialLayoutError(
            "INVALID_GEOMETRY",
            f"{field} must be a finite number",
            status_code=422,
            details={"field": field},
        )
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise SpatialLayoutError(
            "INVALID_GEOMETRY",
            f"{field} must be a finite number",
            status_code=422,
            details={"field": field},
        ) from exc
    if not math.isfinite(num):
        raise SpatialLayoutError(
            "INVALID_GEOMETRY",
            f"{field} must be finite (NaN/Inf rejected)",
            status_code=422,
            details={"field": field},
        )
    if positive and num <= 0.0:
        raise SpatialLayoutError(
            "INVALID_GEOMETRY",
            f"{field} must be strictly greater than 0",
            status_code=422,
            details={"field": field, "value": num},
        )
    return num


def _optional_positive_float(value: Any, field: str) -> float | None:
    if value is None:
        return None
    return _require_finite_float(value, field, positive=True)


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _record_change_log(
    conn,
    *,
    tenant_id: str,
    site_id: str,
    entity_type: str,
    entity_id: str,
    actor_id: str,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    revision: int,
) -> None:
    conn.execute(
        """INSERT INTO spatial_change_log (
               id, tenant_id, site_id, entity_type, entity_id,
               actor_id, action, before_json, after_json, revision, occurred_at
           )
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(uuid.uuid4()),
            str(tenant_id or "tenant-default"),
            str(site_id),
            entity_type,
            entity_id,
            str(actor_id or ""),
            action,
            json.dumps(before or {}, ensure_ascii=False, default=str),
            json.dumps(after or {}, ensure_ascii=False, default=str),
            int(revision or 1),
            _utc_now(),
        ),
    )


def item_world_3d(item: dict[str, Any]) -> dict[str, float]:
    """Project a 2D+elevation layout item into canonical Y-up 3D world coordinates.

    Plan coordinates use right-handed 2D (x_m right, y_m forward) with floor
    elevation z_m up (right_forward_up). Three.js / WebGL world space uses +X
    right, +Y up (center = z_m + height_m / 2), and +Z forward (y_m).
    """
    x_m = _require_finite_float(item.get("x_m", 0.0), "x_m")
    y_m = _require_finite_float(item.get("y_m", 0.0), "y_m")
    z_m = _require_finite_float(item.get("z_m", 0.0), "z_m")
    width_m = _require_finite_float(item.get("width_m"), "width_m", positive=True)
    depth_m = _require_finite_float(item.get("depth_m"), "depth_m", positive=True)
    height_m = _require_finite_float(item.get("height_m"), "height_m", positive=True)
    rotation_deg = _require_finite_float(item.get("rotation_deg", 0.0), "rotation_deg")

    return {
        "x": x_m,
        "y": z_m + height_m / 2.0,
        "z": y_m,
        "width": width_m,
        "height": height_m,
        "depth": depth_m,
        "rotation_y_rad": -math.radians(rotation_deg),
    }


def _item_aabb_3d(item: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    x_m = float(item["x_m"])
    y_m = float(item["y_m"])
    z_m = float(item["z_m"])
    width_m = float(item["width_m"])
    depth_m = float(item["depth_m"])
    height_m = float(item["height_m"])
    rotation_deg = float(item.get("rotation_deg") or 0.0)

    rad = math.radians(rotation_deg)
    cos_a = abs(math.cos(rad))
    sin_a = abs(math.sin(rad))
    half_x = (width_m * cos_a + depth_m * sin_a) / 2.0
    half_y = (width_m * sin_a + depth_m * cos_a) / 2.0
    return (
        x_m - half_x,
        x_m + half_x,
        y_m - half_y,
        y_m + half_y,
        z_m,
        z_m + height_m,
    )


def detect_collisions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect rotated 2D AABB + Z-interval overlaps among collidable items.

    Touching faces and vertically stacked items with disjoint Z intervals
    (up to floating-point epsilon) are permitted and do not collide.
    """
    collidables: list[tuple[dict[str, Any], tuple[float, float, float, float, float, float]]] = []
    for item in items:
        item_type = str(item.get("item_type") or "").strip().lower()
        if item_type in COLLIDABLE_ITEM_TYPES:
            collidables.append((item, _item_aabb_3d(item)))

    collisions: list[dict[str, Any]] = []
    count = len(collidables)
    for i in range(count):
        item_a, box_a = collidables[i]
        ax0, ax1, ay0, ay1, az0, az1 = box_a
        for j in range(i + 1, count):
            item_b, box_b = collidables[j]
            bx0, bx1, by0, by1, bz0, bz1 = box_b
            if (
                min(ax1, bx1) - max(ax0, bx0) > _COLLISION_EPSILON
                and min(ay1, by1) - max(ay0, by0) > _COLLISION_EPSILON
                and min(az1, bz1) - max(az0, bz0) > _COLLISION_EPSILON
            ):
                collisions.append(
                    {
                        "item_a_id": str(item_a.get("id") or ""),
                        "item_b_id": str(item_b.get("id") or ""),
                        "item_a_label": str(item_a.get("label") or ""),
                        "item_b_label": str(item_b.get("label") or ""),
                        "item_a_type": str(item_a.get("item_type") or ""),
                        "item_b_type": str(item_b.get("item_type") or ""),
                    }
                )
    return collisions


def _enrich_plan(row_dict: dict[str, Any]) -> dict[str, Any]:
    if not row_dict:
        return row_dict
    plan = dict(row_dict)
    plan["revision"] = int(plan.get("revision") or 1)
    plan["calibration_revision"] = int(plan.get("calibration_revision") or 1)
    plan["meters_per_px"] = float(plan["meters_per_px"]) if plan.get("meters_per_px") is not None else None
    plan["calibrated"] = plan["meters_per_px"] is not None
    storage_key = str(plan.get("background_storage_key") or "").strip()
    plan["background_storage_key"] = storage_key
    plan["has_background"] = bool(storage_key)
    return plan


def _enrich_item(row_dict: dict[str, Any]) -> dict[str, Any]:
    item = dict(row_dict)
    item["x_m"] = float(item.get("x_m") or 0.0)
    item["y_m"] = float(item.get("y_m") or 0.0)
    item["z_m"] = float(item.get("z_m") or 0.0)
    item["width_m"] = float(item.get("width_m") or 0.0)
    item["depth_m"] = float(item.get("depth_m") or 0.0)
    item["height_m"] = float(item.get("height_m") or 0.0)
    item["rotation_deg"] = float(item.get("rotation_deg") or 0.0)
    item["is_authoritative"] = bool(int(item.get("is_authoritative") or 0))
    item["revision"] = int(item.get("revision") or 1)
    item["metadata"] = _parse_metadata(item.get("metadata_json"))
    item["world_3d"] = item_world_3d(item)
    return item


def get_plan(conn, plan_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT p.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id,
                  l.name AS location_name, l.location_type
             FROM spatial_plans p
             LEFT JOIN sites s ON s.id = p.site_id
             LEFT JOIN locations l ON l.id = p.location_id
            WHERE p.id = ?""",
        (str(plan_id or "").strip(),),
    ).fetchone()
    if not row:
        raise SpatialLayoutError(
            "PLAN_NOT_FOUND",
            f"Spatial plan not found: {plan_id}",
            status_code=404,
            details={"plan_id": plan_id},
        )
    return _enrich_plan(_row_to_dict(row))


def get_plan_by_location(conn, location_id: str) -> dict[str, Any]:
    clean_loc = str(location_id or "").strip()
    row = conn.execute(
        """SELECT p.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id,
                  l.name AS location_name, l.location_type
             FROM spatial_plans p
             LEFT JOIN sites s ON s.id = p.site_id
             LEFT JOIN locations l ON l.id = p.location_id
            WHERE p.location_id = ?""",
        (clean_loc,),
    ).fetchone()
    if not row:
        raise SpatialLayoutError(
            "PLAN_NOT_FOUND",
            f"No spatial plan found for location: {location_id}",
            status_code=404,
            details={"location_id": location_id},
        )
    return _enrich_plan(_row_to_dict(row))


def list_plans(
    conn,
    *,
    site_id: str | None = None,
    location_id: str | None = None,
    plan_kind: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    if allowed_site_ids is not None and len(allowed_site_ids) == 0:
        return []

    filters: list[str] = []
    params: list[Any] = []
    if site_id:
        filters.append("p.site_id = ?")
        params.append(site_id.strip())
    if location_id:
        filters.append("p.location_id = ?")
        params.append(location_id.strip())
    if plan_kind:
        filters.append("p.plan_kind = ?")
        params.append(plan_kind.strip().lower())
    if tenant_id is not None:
        filters.append("COALESCE(p.tenant_id, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        placeholders = ",".join("?" for _ in allowed_site_ids)
        filters.append(f"p.site_id IN ({placeholders})")
        params.extend(allowed_site_ids)

    where_sql = f" WHERE {' AND '.join(filters)}" if filters else ""
    rows = conn.execute(
        f"""SELECT p.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id,
                   l.name AS location_name, l.location_type
              FROM spatial_plans p
              LEFT JOIN sites s ON s.id = p.site_id
              LEFT JOIN locations l ON l.id = p.location_id
              {where_sql}
             ORDER BY s.site_code, p.plan_kind, p.name, p.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_plan(_row_to_dict(r)) for r in rows]


def create_plan(
    conn,
    *,
    site_id: str,
    location_id: str | None = None,
    plan_kind: str = "room",
    name: str,
    width_m: float,
    depth_m: float,
    origin_x_m: float = 0.0,
    origin_y_m: float = 0.0,
    axis_convention: str = "right_forward_up",
    meters_per_px: float | None = None,
    rotation_deg: float = 0.0,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    norm_kind = str(plan_kind or "room").strip().lower()
    if norm_kind not in PLAN_KINDS:
        raise SpatialLayoutError(
            "INVALID_PLAN_KIND",
            f"plan_kind must be one of {PLAN_KINDS}",
            status_code=422,
        )
    clean_name = str(name or "").strip()
    if not clean_name:
        raise SpatialLayoutError("INVALID_PLAN_NAME", "name is required", status_code=422)

    norm_axis = str(axis_convention or "right_forward_up").strip()
    if norm_axis not in AXIS_CONVENTIONS:
        raise SpatialLayoutError(
            "INVALID_AXIS_CONVENTION",
            f"axis_convention must be one of {AXIS_CONVENTIONS}",
            status_code=422,
        )

    w_m = _require_finite_float(width_m, "width_m", positive=True)
    d_m = _require_finite_float(depth_m, "depth_m", positive=True)
    ox_m = _require_finite_float(origin_x_m, "origin_x_m")
    oy_m = _require_finite_float(origin_y_m, "origin_y_m")
    rot_deg = _require_finite_float(rotation_deg, "rotation_deg")
    mpp = _optional_positive_float(meters_per_px, "meters_per_px")

    clean_site_id = str(site_id or "").strip()
    site_row = conn.execute(
        "SELECT id, tenant_id FROM sites WHERE id = ?",
        (clean_site_id,),
    ).fetchone()
    if not site_row:
        raise SpatialLayoutError(
            "SITE_NOT_FOUND",
            f"Site not found: {clean_site_id}",
            status_code=404,
            details={"site_id": clean_site_id},
        )
    site_dict = _row_to_dict(site_row)
    tenant_id = str(site_dict.get("tenant_id") or "tenant-default")

    clean_loc_id = str(location_id or "").strip() or None
    if clean_loc_id is not None:
        loc_row = conn.execute(
            "SELECT id, site_id, tenant_id FROM locations WHERE id = ?",
            (clean_loc_id,),
        ).fetchone()
        if not loc_row:
            raise SpatialLayoutError(
                "LOCATION_NOT_FOUND",
                f"Location not found: {clean_loc_id}",
                status_code=404,
                details={"location_id": clean_loc_id},
            )
        loc_dict = _row_to_dict(loc_row)
        if (
            str(loc_dict.get("site_id") or "") != clean_site_id
            or str(loc_dict.get("tenant_id") or "tenant-default") != tenant_id
        ):
            raise SpatialLayoutError(
                "CROSS_SITE_LOCATION",
                "Location must belong to the same tenant and site as the spatial plan",
                status_code=422,
                details={"site_id": clean_site_id, "location_id": clean_loc_id},
            )
        existing_plan = conn.execute(
            "SELECT id FROM spatial_plans WHERE location_id = ? LIMIT 1",
            (clean_loc_id,),
        ).fetchone()
        if existing_plan:
            raise SpatialLayoutError(
                "PLAN_ALREADY_EXISTS",
                "A spatial plan already exists for this location",
                status_code=409,
                details={"location_id": clean_loc_id, "plan_id": str(_row_to_dict(existing_plan)["id"])},
            )

    plan_id = str(uuid.uuid4())
    now = _utc_now()
    conn.execute(
        """INSERT INTO spatial_plans (
               id, tenant_id, site_id, location_id, plan_kind, name,
               width_m, depth_m, origin_x_m, origin_y_m, axis_convention,
               meters_per_px, rotation_deg, background_storage_key,
               background_width_px, background_height_px,
               calibration_revision, revision, created_at, updated_at
           )
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL, NULL, 1, 1, ?, ?)""",
        (
            plan_id,
            tenant_id,
            clean_site_id,
            clean_loc_id,
            norm_kind,
            clean_name,
            w_m,
            d_m,
            ox_m,
            oy_m,
            norm_axis,
            mpp,
            rot_deg,
            now,
            now,
        ),
    )
    created = get_plan(conn, plan_id)
    _record_change_log(
        conn,
        tenant_id=tenant_id,
        site_id=clean_site_id,
        entity_type="spatial_plan",
        entity_id=plan_id,
        actor_id=actor_id,
        action="create",
        before=None,
        after=created,
        revision=1,
    )
    if commit:
        conn.commit()
    return created


def update_plan(
    conn,
    plan_id: str,
    *,
    name: str | None = None,
    width_m: float | None = None,
    depth_m: float | None = None,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    plan = get_plan(conn, plan_id)
    next_name = str(name).strip() if name is not None else str(plan.get("name") or "")
    if not next_name or len(next_name) > 128:
        raise SpatialLayoutError(
            "INVALID_PLAN_NAME",
            "Plan name must be between 1 and 128 characters",
            status_code=422,
        )
    next_width = float(width_m) if width_m is not None else float(plan.get("width_m") or 16.0)
    next_depth = float(depth_m) if depth_m is not None else float(plan.get("depth_m") or 12.0)
    if next_width <= 0 or next_width > 5000 or next_depth <= 0 or next_depth > 5000:
        raise SpatialLayoutError(
            "INVALID_PLAN_DIMENSIONS",
            "Plan width_m and depth_m must be between 0 and 5000 meters",
            status_code=422,
            details={"width_m": next_width, "depth_m": next_depth},
        )
    now = _utc_now()
    conn.execute(
        """UPDATE spatial_plans
              SET name = ?,
                  width_m = ?,
                  depth_m = ?,
                  revision = COALESCE(revision, 1) + 1,
                  updated_at = ?
            WHERE id = ?""",
        (next_name, next_width, next_depth, now, plan["id"]),
    )
    if commit:
        conn.commit()
    return get_plan(conn, plan["id"])


def get_plan_layout(conn, plan_id: str, *, plan: dict[str, Any] | None = None) -> dict[str, Any]:
    plan = plan if plan is not None else get_plan(conn, plan_id)
    rows = conn.execute(
        "SELECT * FROM spatial_layout_items WHERE plan_id = ? ORDER BY created_at, id",
        (plan["id"],),
    ).fetchall()
    items = [_enrich_item(_row_to_dict(r)) for r in rows]
    collisions = detect_collisions(items)
    return {
        "plan": plan,
        "plan_id": plan["id"],
        "revision": plan["revision"],
        "calibration_revision": plan["calibration_revision"],
        "calibrated": bool(plan["calibrated"]),
        "items": items,
        "collisions": collisions,
    }


def _normalize_and_validate_items(
    conn,
    *,
    plan: dict[str, Any],
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    plan_site_id = str(plan["site_id"])
    plan_id = str(plan["id"])
    seen_ids: set[str] = set()
    seen_auth_racks: set[str] = set()
    normalized: list[dict[str, Any]] = []

    odf_table_exists: bool | None = None

    for idx, raw in enumerate(items or []):
        if not isinstance(raw, dict):
            raise SpatialLayoutError(
                "INVALID_LAYOUT_ITEM",
                f"Layout item at index {idx} must be an object",
                status_code=422,
            )
        item_type = str(raw.get("item_type") or "").strip().lower()
        if item_type not in ITEM_TYPES:
            raise SpatialLayoutError(
                "INVALID_ITEM_TYPE",
                f"item_type must be one of {ITEM_TYPES}",
                status_code=422,
                details={"index": idx, "item_type": item_type},
            )
        mount_surface = str(raw.get("mount_surface") or "floor").strip().lower()
        if mount_surface not in MOUNT_SURFACES:
            raise SpatialLayoutError(
                "INVALID_MOUNT_SURFACE",
                f"mount_surface must be one of {MOUNT_SURFACES}",
                status_code=422,
                details={"index": idx, "mount_surface": mount_surface},
            )

        x_m = _require_finite_float(raw.get("x_m", 0.0), "x_m")
        y_m = _require_finite_float(raw.get("y_m", 0.0), "y_m")
        z_m = _require_finite_float(raw.get("z_m", 0.0), "z_m")
        width_m = _require_finite_float(raw.get("width_m"), "width_m", positive=True)
        depth_m = _require_finite_float(raw.get("depth_m"), "depth_m", positive=True)
        height_m = _require_finite_float(raw.get("height_m"), "height_m", positive=True)
        rotation_deg = _require_finite_float(raw.get("rotation_deg", 0.0), "rotation_deg")

        raw_id = str(raw.get("id") or "").strip()
        item_id = raw_id or str(uuid.uuid4())
        if item_id in seen_ids:
            raise SpatialLayoutError(
                "DUPLICATE_ITEM_ID",
                f"Duplicate layout item id in payload: {item_id}",
                status_code=422,
                details={"item_id": item_id},
            )
        seen_ids.add(item_id)

        raw_auth = raw.get("is_authoritative", 1)
        is_auth = 1 if bool(int(raw_auth) if isinstance(raw_auth, (int, float)) else raw_auth) else 0

        rack_id = str(raw.get("rack_id") or "").strip() or None
        asset_id = str(raw.get("asset_id") or "").strip() or None
        odf_frame_id = str(raw.get("odf_frame_id") or "").strip() or None
        anchor_location_id = str(raw.get("anchor_location_id") or "").strip() or None

        if rack_id is not None:
            rack_row = conn.execute(
                "SELECT id, site_id, location_id FROM racks WHERE id = ?",
                (rack_id,),
            ).fetchone()
            if not rack_row:
                raise SpatialLayoutError(
                    "RACK_NOT_FOUND",
                    f"Rack not found: {rack_id}",
                    status_code=422,
                    details={"rack_id": rack_id},
                )
            rack_dict = _row_to_dict(rack_row)
            if str(rack_dict.get("site_id") or "") != plan_site_id:
                raise SpatialLayoutError(
                    "CROSS_SITE_RACK",
                    "Rack must belong to the same site as the spatial plan",
                    status_code=422,
                    details={"rack_id": rack_id, "plan_site_id": plan_site_id},
                )
            if is_auth == 1:
                plan_location_id = str(plan.get("location_id") or "").strip() or None
                rack_location_id = str(rack_dict.get("location_id") or "").strip() or None
                if plan_location_id is not None and rack_location_id != plan_location_id:
                    raise SpatialLayoutError(
                        "RACK_LOCATION_MISMATCH",
                        "Authoritative rack placement requires the rack to belong directly to this spatial plan's location",
                        status_code=422,
                        details={
                            "rack_id": rack_id,
                            "rack_location_id": rack_location_id,
                            "plan_location_id": plan_location_id,
                        },
                    )
                if rack_id in seen_auth_racks:
                    raise SpatialLayoutError(
                        "RACK_ALREADY_PLACED",
                        f"Rack {rack_id} appears multiple times as authoritative in layout",
                        status_code=409,
                        details={"rack_id": rack_id},
                    )
                seen_auth_racks.add(rack_id)

        if anchor_location_id is not None:
            loc_row = conn.execute(
                "SELECT id, site_id FROM locations WHERE id = ?",
                (anchor_location_id,),
            ).fetchone()
            if not loc_row:
                raise SpatialLayoutError(
                    "LOCATION_NOT_FOUND",
                    f"Anchor location not found: {anchor_location_id}",
                    status_code=422,
                    details={"anchor_location_id": anchor_location_id},
                )
            if str(_row_to_dict(loc_row).get("site_id") or "") != plan_site_id:
                raise SpatialLayoutError(
                    "CROSS_SITE_LOCATION",
                    "Anchor location must belong to the same site as the spatial plan",
                    status_code=422,
                    details={"anchor_location_id": anchor_location_id, "plan_site_id": plan_site_id},
                )

        if asset_id is not None:
            asset_row = conn.execute(
                "SELECT id, site_id FROM physical_assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if asset_row:
                asset_site = str(_row_to_dict(asset_row).get("site_id") or "").strip()
                if asset_site and asset_site != plan_site_id:
                    raise SpatialLayoutError(
                        "CROSS_SITE_ASSET",
                        "Asset must belong to the same site as the spatial plan",
                        status_code=422,
                        details={"asset_id": asset_id, "plan_site_id": plan_site_id},
                    )

        if odf_frame_id is not None:
            if odf_table_exists is None:
                reg = conn.execute("SELECT to_regclass('odf_frames')").fetchone()
                odf_table_exists = bool(reg and reg[0])
            if odf_table_exists:
                odf_row = conn.execute(
                    "SELECT id, site_id FROM odf_frames WHERE id = ?",
                    (odf_frame_id,),
                ).fetchone()
                if odf_row and str(_row_to_dict(odf_row).get("site_id") or "") != plan_site_id:
                    raise SpatialLayoutError(
                        "CROSS_SITE_ODF",
                        "ODF frame must belong to the same site as the spatial plan",
                        status_code=422,
                        details={"odf_frame_id": odf_frame_id, "plan_site_id": plan_site_id},
                    )

        meta = raw.get("metadata")
        if meta is None:
            meta = _parse_metadata(raw.get("metadata_json"))
        elif not isinstance(meta, dict):
            raise SpatialLayoutError(
                "INVALID_METADATA",
                "metadata must be a JSON object",
                status_code=422,
            )

        normalized.append(
            {
                "id": item_id,
                "plan_id": plan_id,
                "item_type": item_type,
                "label": str(raw.get("label") or "").strip(),
                "rack_id": rack_id,
                "asset_id": asset_id,
                "odf_frame_id": odf_frame_id,
                "anchor_location_id": anchor_location_id,
                "x_m": x_m,
                "y_m": y_m,
                "z_m": z_m,
                "width_m": width_m,
                "depth_m": depth_m,
                "height_m": height_m,
                "rotation_deg": rotation_deg,
                "mount_surface": mount_surface,
                "is_authoritative": is_auth,
                "metadata_json": json.dumps(meta, ensure_ascii=False),
            }
        )

    if seen_auth_racks:
        rack_list = sorted(seen_auth_racks)
        placeholders = ",".join("?" for _ in rack_list)
        conflict = conn.execute(
            f"""SELECT id, plan_id, rack_id
                  FROM spatial_layout_items
                 WHERE rack_id IN ({placeholders})
                   AND is_authoritative = 1
                   AND plan_id <> ?
                 LIMIT 1""",
            (*rack_list, plan_id),
        ).fetchone()
        if conflict:
            cdict = _row_to_dict(conflict)
            raise SpatialLayoutError(
                "RACK_ALREADY_PLACED",
                f"Rack {cdict['rack_id']} already has an authoritative placement on another plan",
                status_code=409,
                details={
                    "rack_id": cdict["rack_id"],
                    "existing_plan_id": cdict["plan_id"],
                    "existing_item_id": cdict["id"],
                },
            )

    return normalized


def save_plan_layout(
    conn,
    plan_id: str,
    expected_revision: int | None,
    items: list[dict[str, Any]],
    *,
    allow_collisions: bool = True,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    """Atomically replace a plan's layout items without deleting underlying CMDB assets."""
    clean_plan_id = str(plan_id or "").strip()
    _lock_plan(conn, clean_plan_id)
    existing = get_plan(conn, clean_plan_id)
    current_rev = int(existing["revision"])

    if expected_revision is not None and int(expected_revision) != current_rev:
        raise SpatialLayoutError(
            "REVISION_CONFLICT",
            "Spatial plan was modified concurrently; refresh and retry with the latest revision",
            status_code=409,
            details={
                "plan_id": clean_plan_id,
                "expected_revision": expected_revision,
                "actual_revision": current_rev,
            },
        )

    normalized_items = _normalize_and_validate_items(conn, plan=existing, items=items)
    collisions = detect_collisions(normalized_items)
    if not allow_collisions and collisions:
        raise SpatialLayoutError(
            "LAYOUT_COLLISION",
            "Spatial layout items overlap in 3D space",
            status_code=409,
            details={"collisions": collisions},
        )

    before_rows = conn.execute(
        "SELECT * FROM spatial_layout_items WHERE plan_id = ? ORDER BY created_at, id",
        (clean_plan_id,),
    ).fetchall()
    before_items = [_row_to_dict(r) for r in before_rows]

    now = _utc_now()
    next_rev = current_rev + 1

    try:
        # Non-destructive replace: removes only layout placement rows for this plan;
        # racks, physical_assets, odf_frames, and locations remain untouched.
        conn.execute("DELETE FROM spatial_layout_items WHERE plan_id = ?", (clean_plan_id,))
        for item in normalized_items:
            conn.execute(
                """INSERT INTO spatial_layout_items (
                       id, plan_id, item_type, label, rack_id, asset_id, odf_frame_id,
                       anchor_location_id, x_m, y_m, z_m, width_m, depth_m, height_m,
                       rotation_deg, mount_surface, is_authoritative, metadata_json,
                       revision, created_at, updated_at
                   )
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item["id"],
                    clean_plan_id,
                    item["item_type"],
                    item["label"],
                    item["rack_id"],
                    item["asset_id"],
                    item["odf_frame_id"],
                    item["anchor_location_id"],
                    item["x_m"],
                    item["y_m"],
                    item["z_m"],
                    item["width_m"],
                    item["depth_m"],
                    item["height_m"],
                    item["rotation_deg"],
                    item["mount_surface"],
                    item["is_authoritative"],
                    item["metadata_json"],
                    next_rev,
                    now,
                    now,
                ),
            )
        conn.execute(
            "UPDATE spatial_plans SET revision = ?, updated_at = ? WHERE id = ?",
            (next_rev, now, clean_plan_id),
        )
    except Exception as exc:
        msg = str(exc).lower()
        if "uq_spatial_layout_items_auth_rack" in msg or "unique" in msg:
            try:
                conn.rollback()
            except Exception:
                pass
            raise SpatialLayoutError(
                "RACK_ALREADY_PLACED",
                "One or more racks already have an authoritative placement on another plan",
                status_code=409,
            ) from exc
        raise

    _record_change_log(
        conn,
        tenant_id=str(existing.get("tenant_id") or "tenant-default"),
        site_id=str(existing["site_id"]),
        entity_type="spatial_plan",
        entity_id=clean_plan_id,
        actor_id=actor_id,
        action="save_layout",
        before={"revision": current_rev, "item_count": len(before_items), "items": before_items},
        after={"revision": next_rev, "item_count": len(normalized_items), "items": normalized_items},
        revision=next_rev,
    )
    if commit:
        conn.commit()
    return get_plan_layout(conn, clean_plan_id)


def _detect_magic_format(content: bytes) -> str:
    if len(content) >= 8 and content[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "WEBP"
    raise SpatialLayoutError(
        "UNSUPPORTED_BACKGROUND_FORMAT",
        "Background image must be a valid PNG or WebP file",
        status_code=422,
    )


def _validate_png_fallback(content: bytes) -> tuple[int, int]:
    if len(content) < 45 or content[:8] != b"\x89PNG\r\n\x1a\n":
        raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Invalid PNG header", status_code=422)
    offset = 8
    width = height = 0
    saw_ihdr = saw_idat = saw_iend = False
    while offset + 12 <= len(content):
        chunk_len = int.from_bytes(content[offset:offset + 4], "big")
        chunk_type = content[offset + 4:offset + 8]
        data_start = offset + 8
        data_end = data_start + chunk_len
        crc_end = data_end + 4
        if crc_end > len(content):
            raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Truncated PNG chunk", status_code=422)
        chunk_data = content[data_start:data_end]
        expected_crc = int.from_bytes(content[data_end:crc_end], "big")
        if (zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF) != expected_crc:
            raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Invalid PNG chunk CRC", status_code=422)
        if not saw_ihdr:
            if chunk_type != b"IHDR" or chunk_len != 13:
                raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "PNG must start with IHDR", status_code=422)
            width = int.from_bytes(chunk_data[0:4], "big")
            height = int.from_bytes(chunk_data[4:8], "big")
            saw_ihdr = True
        elif chunk_type == b"IDAT":
            saw_idat = True
        elif chunk_type == b"IEND":
            if chunk_len != 0 or not saw_idat or crc_end != len(content):
                raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Invalid PNG IEND chunk", status_code=422)
            saw_iend = True
            break
        offset = crc_end
    if not (saw_ihdr and saw_idat and saw_iend):
        raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Incomplete PNG image", status_code=422)
    return width, height


def _validate_webp_fallback(content: bytes) -> tuple[int, int]:
    if len(content) < 24 or content[:4] != b"RIFF" or content[8:12] != b"WEBP":
        raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Invalid WebP header", status_code=422)
    chunk_tag = content[12:16]
    chunk_size = int.from_bytes(content[16:20], "little")
    if 20 + chunk_size > len(content):
        raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Truncated WebP payload", status_code=422)
    payload = content[20:20 + chunk_size]
    if chunk_tag == b"VP8 " and len(payload) >= 10 and payload[3:6] == b"\x9d\x01\x2a":
        width = int.from_bytes(payload[6:8], "little") & 0x3FFF
        height = int.from_bytes(payload[8:10], "little") & 0x3FFF
        return width, height
    if chunk_tag == b"VP8L" and len(payload) >= 5 and payload[0] == 0x2F:
        bits = int.from_bytes(payload[1:5], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    if chunk_tag == b"VP8X" and len(payload) >= 10:
        width = int.from_bytes(payload[4:7], "little") + 1
        height = int.from_bytes(payload[7:10], "little") + 1
        return width, height
    raise SpatialLayoutError("UNSUPPORTED_BACKGROUND_FORMAT", "Unsupported or corrupt WebP bitstream", status_code=422)


def validate_and_reencode_background(
    content: bytes,
    *,
    content_type: str | None = None,
    filename: str | None = None,
) -> tuple[bytes, int, int, str, str]:
    """Validate PNG/WebP magic bytes, dimensions, and size, then cleanly re-encode."""
    if not content:
        raise SpatialLayoutError("EMPTY_BACKGROUND", "Background file is empty", status_code=422)
    if len(content) > MAX_BACKGROUND_BYTES:
        raise SpatialLayoutError(
            "BACKGROUND_TOO_LARGE",
            f"Background image exceeds {MAX_BACKGROUND_BYTES} byte limit",
            status_code=422,
        )

    fmt = _detect_magic_format(content)
    expected_mime = "image/png" if fmt == "PNG" else "image/webp"
    expected_ext = "png" if fmt == "PNG" else "webp"

    supplied_mime = str(content_type or "").split(";", 1)[0].strip().lower()
    if supplied_mime not in {"", "application/octet-stream", expected_mime}:
        raise SpatialLayoutError(
            "UNSUPPORTED_BACKGROUND_FORMAT",
            f"Content-Type '{supplied_mime}' does not match detected {fmt} payload",
            status_code=422,
        )

    if filename:
        ext = str(filename).rsplit(".", 1)[-1].strip().lower() if "." in str(filename) else ""
        if ext and ext != expected_ext:
            raise SpatialLayoutError(
                "UNSUPPORTED_BACKGROUND_FORMAT",
                f"Filename extension '.{ext}' does not match detected {fmt} payload",
                status_code=422,
            )

    try:
        from PIL import Image
    except ImportError:
        Image = None  # type: ignore[assignment]

    if Image is not None:
        previous_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = MAX_BACKGROUND_PIXELS
        try:
            with Image.open(io.BytesIO(content)) as probe:
                if probe.format != fmt:
                    raise SpatialLayoutError(
                        "UNSUPPORTED_BACKGROUND_FORMAT",
                        "Decoded image format does not match header",
                        status_code=422,
                    )
                probe.verify()
            with Image.open(io.BytesIO(content)) as img:
                img.load()
                width, height = img.size
                if (
                    width <= 0
                    or height <= 0
                    or width > MAX_BACKGROUND_EDGE_PX
                    or height > MAX_BACKGROUND_EDGE_PX
                    or width * height > MAX_BACKGROUND_PIXELS
                ):
                    raise SpatialLayoutError(
                        "INVALID_BACKGROUND_DIMENSIONS",
                        "Background image dimensions exceed safety bounds",
                        status_code=422,
                    )
                out = io.BytesIO()
                if fmt == "PNG":
                    clean_img = img.convert("RGBA") if img.mode not in {"RGB", "RGBA", "L", "LA"} else img
                    clean_img.save(out, format="PNG", optimize=False)
                else:
                    clean_img = img.convert("RGBA") if img.mode not in {"RGB", "RGBA"} else img
                    clean_img.save(out, format="WEBP", lossless=True)
                clean_bytes = out.getvalue()
        except SpatialLayoutError:
            raise
        except Exception as exc:
            raise SpatialLayoutError(
                "UNSUPPORTED_BACKGROUND_FORMAT",
                "Background image could not be decoded as valid PNG/WebP",
                status_code=422,
            ) from exc
        finally:
            Image.MAX_IMAGE_PIXELS = previous_max
        return clean_bytes, int(width), int(height), expected_mime, expected_ext

    width, height = (
        _validate_png_fallback(content) if fmt == "PNG" else _validate_webp_fallback(content)
    )
    if (
        width <= 0
        or height <= 0
        or width > MAX_BACKGROUND_EDGE_PX
        or height > MAX_BACKGROUND_EDGE_PX
        or width * height > MAX_BACKGROUND_PIXELS
    ):
        raise SpatialLayoutError(
            "INVALID_BACKGROUND_DIMENSIONS",
            "Background image dimensions exceed safety bounds",
            status_code=422,
        )
    return content, int(width), int(height), expected_mime, expected_ext


def _safe_background_path(storage_key: str) -> Path:
    key = str(storage_key or "").strip()
    if not _SAFE_STORAGE_KEY_RE.fullmatch(key):
        raise SpatialLayoutError(
            "INVALID_STORAGE_KEY",
            "Invalid background storage key",
            status_code=404,
        )
    base_dir = SPATIAL_PLANS_DIR.resolve()
    target = (base_dir / key).resolve()
    if target.parent != base_dir:
        raise SpatialLayoutError(
            "INVALID_STORAGE_KEY",
            "Background storage path escaped root directory",
            status_code=404,
        )
    return target


def upload_plan_background(
    conn,
    plan_id: str,
    *,
    content: bytes,
    content_type: str | None = None,
    filename: str | None = None,
    meters_per_px: float | None = None,
    origin_x_m: float | None = None,
    origin_y_m: float | None = None,
    rotation_deg: float | None = None,
    expected_revision: int | None = None,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    """Validate/re-encode PNG or WebP floorplan background and update calibration metadata."""
    clean_plan_id = str(plan_id or "").strip()
    _lock_plan(conn, clean_plan_id)
    existing = get_plan(conn, clean_plan_id)
    current_rev = int(existing["revision"])
    current_cal_rev = int(existing["calibration_revision"])

    if expected_revision is not None and int(expected_revision) != current_rev:
        raise SpatialLayoutError(
            "REVISION_CONFLICT",
            "Spatial plan was modified concurrently; refresh and retry with the latest revision",
            status_code=409,
            details={
                "plan_id": clean_plan_id,
                "expected_revision": expected_revision,
                "actual_revision": current_rev,
            },
        )

    new_mpp = (
        _require_finite_float(meters_per_px, "meters_per_px", positive=True)
        if meters_per_px is not None
        else existing.get("meters_per_px")
    )
    new_ox = (
        _require_finite_float(origin_x_m, "origin_x_m")
        if origin_x_m is not None
        else float(existing.get("origin_x_m") or 0.0)
    )
    new_oy = (
        _require_finite_float(origin_y_m, "origin_y_m")
        if origin_y_m is not None
        else float(existing.get("origin_y_m") or 0.0)
    )
    new_rot = (
        _require_finite_float(rotation_deg, "rotation_deg")
        if rotation_deg is not None
        else float(existing.get("rotation_deg") or 0.0)
    )

    clean_bytes, width_px, height_px, _mime, ext = validate_and_reencode_background(
        content,
        content_type=content_type,
        filename=filename,
    )

    storage_key = f"{uuid.uuid4().hex}.{ext}"
    SPATIAL_PLANS_DIR.mkdir(parents=True, exist_ok=True)
    dest_path = _safe_background_path(storage_key)
    tmp_path = dest_path.with_name(f".tmp_{uuid.uuid4().hex}")
    tmp_path.write_bytes(clean_bytes)
    os.replace(tmp_path, dest_path)

    next_rev = current_rev + 1
    next_cal_rev = current_cal_rev + 1
    now = _utc_now()
    old_key = str(existing.get("background_storage_key") or "").strip()

    try:
        conn.execute(
            """UPDATE spatial_plans
                  SET background_storage_key = ?,
                      background_width_px = ?,
                      background_height_px = ?,
                      meters_per_px = ?,
                      origin_x_m = ?,
                      origin_y_m = ?,
                      rotation_deg = ?,
                      calibration_revision = ?,
                      revision = ?,
                      updated_at = ?
                WHERE id = ?""",
            (
                storage_key,
                width_px,
                height_px,
                new_mpp,
                new_ox,
                new_oy,
                new_rot,
                next_cal_rev,
                next_rev,
                now,
                clean_plan_id,
            ),
        )
        updated = get_plan(conn, clean_plan_id)
        _record_change_log(
            conn,
            tenant_id=str(existing.get("tenant_id") or "tenant-default"),
            site_id=str(existing["site_id"]),
            entity_type="spatial_plan",
            entity_id=clean_plan_id,
            actor_id=actor_id,
            action="upload_background",
            before=existing,
            after=updated,
            revision=next_rev,
        )
        if commit:
            conn.commit()
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise

    if old_key and old_key != storage_key and _SAFE_STORAGE_KEY_RE.fullmatch(old_key):
        try:
            _safe_background_path(old_key).unlink(missing_ok=True)
        except Exception:
            pass
    return updated


def get_plan_background_content(conn, plan_id: str) -> tuple[bytes, str, dict[str, Any]]:
    plan = get_plan(conn, plan_id)
    storage_key = str(plan.get("background_storage_key") or "").strip()
    if not storage_key:
        raise SpatialLayoutError(
            "BACKGROUND_NOT_FOUND",
            "Spatial plan has no uploaded background image",
            status_code=404,
            details={"plan_id": plan_id},
        )
    path = _safe_background_path(storage_key)
    if not path.is_file():
        raise SpatialLayoutError(
            "BACKGROUND_NOT_FOUND",
            "Spatial plan background file is missing on storage",
            status_code=404,
            details={"plan_id": plan_id},
        )
    content = path.read_bytes()
    media_type = "image/webp" if storage_key.lower().endswith(".webp") else "image/png"
    return content, media_type, plan
