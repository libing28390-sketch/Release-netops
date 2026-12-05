"""Spatial location tree, rack backfill, and one-way compatibility projection service."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

LOCATION_TYPES = (
    "building",
    "floor",
    "server_room",
    "telecom_closet",
    "workshop",
    "zone",
    "column",
    "outdoor",
    "shaft",
    "manhole",
)
LOCATION_STATUSES = ("active", "planned", "decommissioned")
RACK_MOUNT_FORMS = ("floor_standing", "wall_mount", "pillar_mount", "outdoor_cabinet")
_ROOM_PROJECTION_TYPES = frozenset(
    {"server_room", "telecom_closet", "workshop", "zone", "outdoor"}
)


class LocationError(ValueError):
    """Structured domain exception for spatial location operations."""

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
        return {k: row[k] for k in row.keys()}
    if isinstance(row, dict):
        return dict(row)
    return {}


def _is_pg(conn) -> bool:
    return conn.__class__.__module__.startswith(("database", "psycopg"))


def _lock_locations(conn, location_ids: list[str] | set[str] | tuple[str, ...]) -> None:
    cleaned = sorted({str(lid or "").strip() for lid in location_ids if str(lid or "").strip()})
    if not cleaned or not _is_pg(conn):
        return
    for lid in cleaned:
        conn.execute("SELECT id FROM locations WHERE id = ? FOR UPDATE", (lid,))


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


def _enrich_location(row_dict: dict[str, Any]) -> dict[str, Any]:
    if not row_dict:
        return row_dict
    item = dict(row_dict)
    item["metadata"] = _parse_metadata(item.get("metadata_json"))
    item["revision"] = int(item.get("revision") or 1)
    return item


def _slug_code(location_type: str, name: str, suffix: str = "") -> str:
    prefix_map = {
        "building": "BLD",
        "floor": "FLR",
        "server_room": "RM",
        "telecom_closet": "TC",
        "workshop": "WS",
        "zone": "ZN",
        "column": "COL",
        "outdoor": "OUT",
        "shaft": "SHF",
        "manhole": "MH",
    }
    prefix = prefix_map.get(location_type, "LOC")
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-").upper()[:20]
    digest = hashlib.sha1(f"{location_type}:{name.strip().lower()}".encode("utf-8")).hexdigest()[:6].upper()
    core = cleaned or digest
    base = f"{prefix}-{core}"
    return f"{base}-{suffix}" if suffix else base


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


def get_location(conn, location_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT l.*, s.site_code, s.site_name
             FROM locations l
             LEFT JOIN sites s ON s.id = l.site_id
            WHERE l.id = ?""",
        (location_id,),
    ).fetchone()
    if not row:
        raise LocationError(
            "LOCATION_NOT_FOUND",
            f"Location not found: {location_id}",
            status_code=404,
            details={"location_id": location_id},
        )
    return _enrich_location(_row_to_dict(row))


def get_location_ancestry(conn, location_id: str, *, max_depth: int = 32) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor_id: str | None = str(location_id or "").strip()
    while cursor_id:
        if cursor_id in seen or len(chain) >= max_depth:
            raise LocationError(
                "LOCATION_CYCLE_DETECTED",
                "Location hierarchy cycle or excessive depth detected",
                status_code=409,
                details={"location_id": location_id},
            )
        seen.add(cursor_id)
        node = get_location(conn, cursor_id)
        chain.append(node)
        cursor_id = str(node.get("parent_id") or "").strip() or None
    chain.reverse()
    return chain


def get_descendant_ids(conn, location_id: str) -> list[str]:
    root = get_location(conn, location_id)
    rows = conn.execute(
        "SELECT id, parent_id FROM locations WHERE site_id = ?",
        (root["site_id"],),
    ).fetchall()
    children_map: dict[str, list[str]] = {}
    for raw in rows:
        item = _row_to_dict(raw)
        pid = str(item.get("parent_id") or "").strip()
        if pid:
            children_map.setdefault(pid, []).append(str(item["id"]))

    ordered: list[str] = []
    seen: set[str] = set()
    queue = [str(root["id"])]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        ordered.append(current)
        for child_id in sorted(children_map.get(current, [])):
            if child_id not in seen:
                queue.append(child_id)
    return ordered


def project_location_to_rack_fields(conn, location_id: str) -> dict[str, str]:
    ancestry = get_location_ancestry(conn, location_id)
    floor_name = ""
    room_name = ""
    for node in reversed(ancestry):
        ltype = str(node.get("location_type") or "")
        if not floor_name and ltype == "floor":
            floor_name = str(node.get("name") or "")
        if not room_name and ltype in _ROOM_PROJECTION_TYPES:
            room_name = str(node.get("name") or "")
    if not room_name and ancestry:
        leaf = ancestry[-1]
        if str(leaf.get("location_type") or "") not in {"building", "floor"}:
            room_name = str(leaf.get("name") or "")
    return {
        "floor": floor_name,
        "room": room_name,
        "room_name": room_name,
        "location_path": " / ".join(str(node.get("name") or "") for node in ancestry),
    }


def sync_racks_for_location_subtree(conn, location_id: str) -> int:
    descendant_ids = get_descendant_ids(conn, location_id)
    if not descendant_ids:
        return 0
    placeholders = ",".join("?" for _ in descendant_ids)
    used_rows = conn.execute(
        f"SELECT DISTINCT location_id FROM racks WHERE location_id IN ({placeholders})",
        tuple(descendant_ids),
    ).fetchall()
    updated_count = 0
    now = _utc_now()
    for raw in used_rows:
        loc_id = str(_row_to_dict(raw).get("location_id") or "").strip()
        if not loc_id:
            continue
        proj = project_location_to_rack_fields(conn, loc_id)
        cur = conn.execute(
            """UPDATE racks
                  SET floor = ?, room = ?, room_name = ?, updated_at = ?
                WHERE location_id = ?""",
            (proj["floor"], proj["room"], proj["room_name"], now, loc_id),
        )
        updated_count += int(getattr(cur, "rowcount", 0) or 0)
    return updated_count


def list_locations(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    parent_id: str | None = None,
    location_type: str | None = None,
    q: str | None = None,
    include_tree: bool = False,
) -> list[dict[str, Any]]:
    if allowed_site_ids is not None and len(allowed_site_ids) == 0:
        return []

    filters: list[str] = []
    params: list[Any] = []
    if site_id:
        filters.append("l.site_id = ?")
        params.append(site_id.strip())
    if tenant_id is not None:
        filters.append("COALESCE(l.tenant_id, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        placeholders = ",".join("?" for _ in allowed_site_ids)
        filters.append(f"l.site_id IN ({placeholders})")
        params.extend(allowed_site_ids)
    if parent_id is not None:
        if parent_id == "":
            filters.append("l.parent_id IS NULL")
        else:
            filters.append("l.parent_id = ?")
            params.append(parent_id)
    if location_type:
        filters.append("l.location_type = ?")
        params.append(location_type.strip())
    if q:
        pattern = f"%{q.strip().lower()}%"
        filters.append("(LOWER(l.name) LIKE ? OR LOWER(l.code) LIKE ?)")
        params.extend((pattern, pattern))

    where_sql = f" WHERE {' AND '.join(filters)}" if filters else ""
    rows = conn.execute(
        f"""SELECT l.*, s.site_code, s.site_name
              FROM locations l
              LEFT JOIN sites s ON s.id = l.site_id
              {where_sql}
             ORDER BY s.site_code, l.name, l.code""",
        tuple(params),
    ).fetchall()

    rack_counts = {
        str(_row_to_dict(r)["location_id"]): int(_row_to_dict(r)["cnt"])
        for r in conn.execute(
            "SELECT location_id, COUNT(*) AS cnt FROM racks WHERE location_id IS NOT NULL GROUP BY location_id"
        ).fetchall()
    }
    child_counts = {
        str(_row_to_dict(r)["parent_id"]): int(_row_to_dict(r)["cnt"])
        for r in conn.execute(
            "SELECT parent_id, COUNT(*) AS cnt FROM locations WHERE parent_id IS NOT NULL GROUP BY parent_id"
        ).fetchall()
    }

    items: list[dict[str, Any]] = []
    for raw in rows:
        item = _enrich_location(_row_to_dict(raw))
        lid = str(item["id"])
        item["rack_count"] = rack_counts.get(lid, 0)
        item["child_count"] = child_counts.get(lid, 0)
        items.append(item)

    if not include_tree:
        return items

    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        item["children"] = []
        by_id[str(item["id"])] = item
    roots: list[dict[str, Any]] = []
    for item in items:
        pid = str(item.get("parent_id") or "").strip()
        if pid and pid in by_id:
            by_id[pid]["children"].append(item)
        else:
            roots.append(item)
    return roots


def create_location(
    conn,
    *,
    site_id: str,
    location_type: str,
    name: str,
    code: str = "",
    parent_id: str | None = None,
    status: str = "active",
    metadata: dict[str, Any] | None = None,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    norm_type = str(location_type or "").strip().lower()
    if norm_type not in LOCATION_TYPES:
        raise LocationError(
            "INVALID_LOCATION_TYPE",
            f"location_type must be one of {LOCATION_TYPES}",
            status_code=422,
        )
    norm_status = str(status or "active").strip().lower()
    if norm_status not in LOCATION_STATUSES:
        raise LocationError(
            "INVALID_LOCATION_STATUS",
            f"status must be one of {LOCATION_STATUSES}",
            status_code=422,
        )
    clean_name = str(name or "").strip()
    if not clean_name:
        raise LocationError("INVALID_LOCATION_NAME", "name is required", status_code=422)

    clean_site_id = str(site_id or "").strip()
    site_row = conn.execute(
        "SELECT id, site_code, site_name, tenant_id FROM sites WHERE id = ?",
        (clean_site_id,),
    ).fetchone()
    if not site_row:
        raise LocationError(
            "SITE_NOT_FOUND",
            f"Site not found: {clean_site_id}",
            status_code=404,
            details={"site_id": clean_site_id},
        )
    site_dict = _row_to_dict(site_row)
    tenant_id = str(site_dict.get("tenant_id") or "tenant-default")

    clean_parent_id = str(parent_id or "").strip() or None
    if clean_parent_id:
        parent = get_location(conn, clean_parent_id)
        if str(parent["site_id"]) != clean_site_id or str(parent.get("tenant_id") or "tenant-default") != tenant_id:
            raise LocationError(
                "CROSS_SITE_PARENT",
                "Parent location must belong to the same tenant and site",
                status_code=422,
                details={"site_id": clean_site_id, "parent_id": clean_parent_id},
            )

    explicit_code = str(code or "").strip()
    if explicit_code:
        existing_code = conn.execute(
            "SELECT id FROM locations WHERE site_id = ? AND code = ? LIMIT 1",
            (clean_site_id, explicit_code),
        ).fetchone()
        if existing_code:
            raise LocationError(
                "LOCATION_CODE_CONFLICT",
                "Location code already exists in this site",
                status_code=409,
                details={"site_id": clean_site_id, "code": explicit_code},
            )
        final_code = explicit_code
    else:
        final_code = _slug_code(norm_type, clean_name)
        idx = 1
        while conn.execute(
            "SELECT 1 FROM locations WHERE site_id = ? AND code = ? LIMIT 1",
            (clean_site_id, final_code),
        ).fetchone():
            idx += 1
            final_code = _slug_code(norm_type, clean_name, suffix=str(idx))

    loc_id = str(uuid.uuid4())
    now = _utc_now()
    meta_json = json.dumps(metadata or {}, ensure_ascii=False)
    conn.execute(
        """INSERT INTO locations (
               id, tenant_id, site_id, parent_id, location_type,
               code, name, status, revision, metadata_json, created_at, updated_at
           )
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
        (
            loc_id,
            tenant_id,
            clean_site_id,
            clean_parent_id,
            norm_type,
            final_code,
            clean_name,
            norm_status,
            meta_json,
            now,
            now,
        ),
    )
    created = get_location(conn, loc_id)
    _record_change_log(
        conn,
        tenant_id=tenant_id,
        site_id=clean_site_id,
        entity_type="location",
        entity_id=loc_id,
        actor_id=actor_id,
        action="create",
        before=None,
        after=created,
        revision=1,
    )
    if commit:
        conn.commit()
    return created


def update_location(
    conn,
    location_id: str,
    *,
    expected_revision: int | None = None,
    name: str | None = None,
    code: str | None = None,
    location_type: str | None = None,
    status: str | None = None,
    metadata: dict[str, Any] | None = None,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    _lock_locations(conn, [location_id])
    existing = get_location(conn, location_id)
    current_rev = int(existing["revision"])
    if expected_revision is not None and int(expected_revision) != current_rev:
        raise LocationError(
            "REVISION_CONFLICT",
            "Location was modified concurrently; refresh and retry with the latest revision",
            status_code=409,
            details={"location_id": location_id, "expected_revision": expected_revision, "actual_revision": current_rev},
        )

    updates: list[str] = []
    params: list[Any] = []
    should_sync_racks = False

    if name is not None:
        clean_name = str(name).strip()
        if not clean_name:
            raise LocationError("INVALID_LOCATION_NAME", "name cannot be empty", status_code=422)
        if clean_name != existing["name"]:
            should_sync_racks = True
        updates.append("name = ?")
        params.append(clean_name)

    if code is not None:
        clean_code = str(code).strip()
        if not clean_code:
            raise LocationError("INVALID_LOCATION_CODE", "code cannot be empty", status_code=422)
        if clean_code != existing["code"]:
            conflict = conn.execute(
                "SELECT id FROM locations WHERE site_id = ? AND code = ? AND id <> ? LIMIT 1",
                (existing["site_id"], clean_code, location_id),
            ).fetchone()
            if conflict:
                raise LocationError(
                    "LOCATION_CODE_CONFLICT",
                    "Location code already exists in this site",
                    status_code=409,
                    details={"site_id": existing["site_id"], "code": clean_code},
                )
        updates.append("code = ?")
        params.append(clean_code)

    if location_type is not None:
        norm_type = str(location_type).strip().lower()
        if norm_type not in LOCATION_TYPES:
            raise LocationError(
                "INVALID_LOCATION_TYPE",
                f"location_type must be one of {LOCATION_TYPES}",
                status_code=422,
            )
        if norm_type != existing["location_type"]:
            should_sync_racks = True
        updates.append("location_type = ?")
        params.append(norm_type)

    if status is not None:
        norm_status = str(status).strip().lower()
        if norm_status not in LOCATION_STATUSES:
            raise LocationError(
                "INVALID_LOCATION_STATUS",
                f"status must be one of {LOCATION_STATUSES}",
                status_code=422,
            )
        updates.append("status = ?")
        params.append(norm_status)

    if metadata is not None:
        updates.append("metadata_json = ?")
        params.append(json.dumps(metadata, ensure_ascii=False))

    if not updates:
        return existing

    next_rev = current_rev + 1
    updates.extend(["revision = ?", "updated_at = ?"])
    params.extend([next_rev, _utc_now(), location_id])
    conn.execute(f"UPDATE locations SET {', '.join(updates)} WHERE id = ?", tuple(params))

    if should_sync_racks:
        sync_racks_for_location_subtree(conn, location_id)

    updated = get_location(conn, location_id)
    _record_change_log(
        conn,
        tenant_id=str(existing.get("tenant_id") or "tenant-default"),
        site_id=str(existing["site_id"]),
        entity_type="location",
        entity_id=location_id,
        actor_id=actor_id,
        action="update",
        before=existing,
        after=updated,
        revision=next_rev,
    )
    if commit:
        conn.commit()
    return updated


def move_location(
    conn,
    location_id: str,
    *,
    new_parent_id: str | None = None,
    new_site_id: str | None = None,
    expected_revision: int | None = None,
    actor_id: str = "",
    commit: bool = True,
) -> dict[str, Any]:
    target_parent = str(new_parent_id or "").strip() or None
    requested_site_id = str(new_site_id or "").strip() or None
    _lock_locations(conn, [location_id, target_parent or ""])

    existing = get_location(conn, location_id)
    current_rev = int(existing["revision"])
    if expected_revision is not None and int(expected_revision) != current_rev:
        raise LocationError(
            "REVISION_CONFLICT",
            "Location was modified concurrently; refresh and retry with the latest revision",
            status_code=409,
            details={"location_id": location_id, "expected_revision": expected_revision, "actual_revision": current_rev},
        )

    source_site_id = str(existing["site_id"])
    source_tenant_id = str(existing.get("tenant_id") or "tenant-default")
    target_site_id = requested_site_id or source_site_id
    descendants = get_descendant_ids(conn, location_id)
    descendant_set = set(descendants)

    if target_parent is not None:
        parent = get_location(conn, target_parent)
        if str(parent.get("tenant_id") or "tenant-default") != source_tenant_id:
            raise LocationError(
                "CROSS_TENANT_MOVE_DENIED",
                "Cannot move a location under a parent from another tenant",
                status_code=409,
                details={"location_id": location_id, "new_parent_id": target_parent},
            )
        parent_site_id = str(parent["site_id"])
        if requested_site_id and requested_site_id != parent_site_id:
            raise LocationError(
                "SITE_PARENT_MISMATCH",
                "Target parent does not belong to the requested target site",
                status_code=409,
                details={"location_id": location_id, "new_site_id": requested_site_id, "new_parent_id": target_parent},
            )
        target_site_id = parent_site_id
        if target_parent in descendant_set:
            raise LocationError(
                "LOCATION_CYCLE_DETECTED",
                "Cannot move a location under itself or one of its descendants",
                status_code=409,
                details={"location_id": location_id, "new_parent_id": target_parent},
            )

    is_cross_site = target_site_id != source_site_id
    now = _utc_now()
    next_rev = current_rev + 1

    if is_cross_site:
        site_row = conn.execute(
            "SELECT id, site_code, site_name FROM sites WHERE id = ?",
            (target_site_id,),
        ).fetchone()
        if not site_row:
            raise LocationError(
                "TARGET_SITE_NOT_FOUND",
                "Target site does not exist",
                status_code=404,
                details={"new_site_id": target_site_id},
            )
        target_site = _row_to_dict(site_row)
        target_dc_label = str(target_site.get("site_code") or target_site.get("site_name") or target_site_id)

        # Pre-check rack name collisions in target site before mutating anything.
        placeholders = ",".join("?" for _ in descendants)
        moving_racks = [
            _row_to_dict(r)
            for r in conn.execute(
                f"SELECT id, name FROM racks WHERE location_id IN ({placeholders})",
                tuple(descendants),
            ).fetchall()
        ]
        if moving_racks:
            moving_names = [str(r["name"]) for r in moving_racks if str(r.get("name") or "").strip()]
            if moving_names:
                name_ph = ",".join("?" for _ in moving_names)
                conflicts = [
                    str(_row_to_dict(c)["name"])
                    for c in conn.execute(
                        f"SELECT name FROM racks WHERE site_id = ? AND name IN ({name_ph})",
                        (target_site_id, *moving_names),
                    ).fetchall()
                ]
                if conflicts:
                    raise LocationError(
                        "RACK_NAME_CONFLICT",
                        f"Target site already has rack(s) with the same name: {', '.join(conflicts[:5])}",
                        status_code=409,
                        details={"conflicting_racks": conflicts, "new_site_id": target_site_id},
                    )

        # Avoid location code collisions in target site.
        moving_loc_rows = [
            _row_to_dict(r)
            for r in conn.execute(
                f"SELECT id, code FROM locations WHERE id IN ({placeholders})",
                tuple(descendants),
            ).fetchall()
        ]
        existing_target_codes = {
            str(_row_to_dict(r)["code"])
            for r in conn.execute(
                "SELECT code FROM locations WHERE site_id = ?",
                (target_site_id,),
            ).fetchall()
            if str(_row_to_dict(r).get("code") or "")
        }
        for loc_row in moving_loc_rows:
            loc_id = str(loc_row["id"])
            loc_code = str(loc_row.get("code") or "")
            new_code = loc_code
            if new_code and new_code in existing_target_codes:
                suffix = loc_id.replace("-", "")[:6]
                new_code = f"{loc_code[:56]}-{suffix}"
            if new_code:
                existing_target_codes.add(new_code)
            conn.execute(
                "UPDATE locations SET site_id = ?, code = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
                (target_site_id, new_code, now, loc_id),
            )

        # Update root parent_id (revision already incremented above for all descendants; align root revision cleanly).
        conn.execute(
            "UPDATE locations SET parent_id = ?, revision = ?, updated_at = ? WHERE id = ?",
            (target_parent, next_rev, now, location_id),
        )

        # Relocate all racks in subtree to target site.
        conn.execute(
            f"UPDATE racks SET site_id = ?, datacenter = ?, updated_at = ? WHERE location_id IN ({placeholders})",
            (target_site_id, target_dc_label, now, *descendants),
        )

        # Keep internal 2D floorplans of relocated nodes aligned with target site.
        moved_plan_rows = conn.execute(
            f"SELECT id FROM spatial_plans WHERE location_id IN ({placeholders})",
            tuple(descendants),
        ).fetchall()
        moved_plan_ids = [str(_row_to_dict(r)["id"]) for r in moved_plan_rows if _row_to_dict(r).get("id")]
        conn.execute(
            f"UPDATE spatial_plans SET site_id = ?, updated_at = ? WHERE location_id IN ({placeholders})",
            (target_site_id, now, *descendants),
        )

        # Remove stale external floorplan anchors referencing moved nodes on the old site's plans.
        if moved_plan_ids:
            mp_ph = ",".join("?" for _ in moved_plan_ids)
            conn.execute(
                f"DELETE FROM spatial_layout_items WHERE anchor_location_id IN ({placeholders}) AND plan_id NOT IN ({mp_ph})",
                (*descendants, *moved_plan_ids),
            )
        else:
            conn.execute(
                f"DELETE FROM spatial_layout_items WHERE anchor_location_id IN ({placeholders})",
                tuple(descendants),
            )
    else:
        conn.execute(
            "UPDATE locations SET parent_id = ?, revision = ?, updated_at = ? WHERE id = ?",
            (target_parent, next_rev, now, location_id),
        )

    sync_racks_for_location_subtree(conn, location_id)
    moved = get_location(conn, location_id)
    _record_change_log(
        conn,
        tenant_id=source_tenant_id,
        site_id=target_site_id,
        entity_type="location",
        entity_id=location_id,
        actor_id=actor_id,
        action="relocate" if is_cross_site else "move",
        before=existing,
        after=moved,
        revision=next_rev,
    )
    if commit:
        conn.commit()
    return moved


def delete_location(
    conn,
    location_id: str,
    *,
    actor_id: str = "",
    commit: bool = True,
    cascade_empty: bool = False,
) -> None:
    _lock_locations(conn, [location_id])
    existing = get_location(conn, location_id)

    if cascade_empty:
        # Collect full descendant subtree (BFS) so rooms, floors, or buildings with
        # zero installed devices can be deleted in one atomic operation.
        subtree_ids: list[str] = [location_id]
        frontier: list[str] = [location_id]
        while frontier:
            ph = ",".join("?" for _ in frontier)
            rows = conn.execute(
                f"SELECT id FROM locations WHERE parent_id IN ({ph})",
                tuple(frontier),
            ).fetchall()
            next_frontier: list[str] = []
            for r in rows:
                cid = str(_row_to_dict(r).get("id") or "")
                if cid and cid not in subtree_ids:
                    subtree_ids.append(cid)
                    next_frontier.append(cid)
            frontier = next_frontier

        if len(subtree_ids) > 1:
            _lock_locations(conn, sorted(subtree_ids))

        loc_ph = ",".join("?" for _ in subtree_ids)
        rack_rows = conn.execute(
            f"SELECT id FROM racks WHERE location_id IN ({loc_ph})",
            tuple(subtree_ids),
        ).fetchall()
        rack_ids = [str(_row_to_dict(r).get("id") or "") for r in rack_rows if _row_to_dict(r).get("id")]

        if rack_ids:
            rack_ph = ",".join("?" for _ in rack_ids)
            if conn.__class__.__module__.startswith(("database", "psycopg")):
                for rid in sorted(rack_ids):
                    conn.execute("SELECT id FROM racks WHERE id = ? FOR UPDATE", (rid,))
            dev_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM rack_devices WHERE rack_id IN ({rack_ph})",
                tuple(rack_ids),
            ).fetchone()
            dev_cnt = int(_row_to_dict(dev_row).get("cnt") or 0)
            if dev_cnt > 0:
                raise LocationError(
                    "LOCATION_HAS_DEVICES",
                    f"Cannot delete location while {dev_cnt} installed device(s) remain inside its racks",
                    status_code=409,
                    details={"location_id": location_id, "device_count": dev_cnt},
                )

            # Clear any 2D floorplan items referencing these empty racks (FK ON DELETE RESTRICT)
            conn.execute(
                f"DELETE FROM spatial_layout_items WHERE rack_id IN ({rack_ph})",
                tuple(rack_ids),
            )

        # Clear 2D layout items & plans belonging to or anchored to any location in the subtree
        plan_rows = conn.execute(
            f"SELECT id FROM spatial_plans WHERE location_id IN ({loc_ph})",
            tuple(subtree_ids),
        ).fetchall()
        plan_ids = [str(_row_to_dict(r).get("id") or "") for r in plan_rows if _row_to_dict(r).get("id")]
        if plan_ids:
            plan_ph = ",".join("?" for _ in plan_ids)
            conn.execute(
                f"DELETE FROM spatial_layout_items WHERE plan_id IN ({plan_ph})",
                tuple(plan_ids),
            )
        conn.execute(
            f"DELETE FROM spatial_layout_items WHERE anchor_location_id IN ({loc_ph})",
            tuple(subtree_ids),
        )
        if plan_ids:
            conn.execute(
                f"DELETE FROM spatial_plans WHERE location_id IN ({loc_ph})",
                tuple(subtree_ids),
            )
        if rack_ids:
            rack_ph = ",".join("?" for _ in rack_ids)
            conn.execute(
                f"DELETE FROM racks WHERE id IN ({rack_ph})",
                tuple(rack_ids),
            )
        # Delete locations bottom-up (deepest descendants first) to satisfy parent_id FK
        for del_loc_id in reversed(subtree_ids):
            conn.execute("DELETE FROM locations WHERE id = ?", (del_loc_id,))

        _record_change_log(
            conn,
            tenant_id=str(existing.get("tenant_id") or "tenant-default"),
            site_id=str(existing["site_id"]),
            entity_type="location",
            entity_id=location_id,
            actor_id=actor_id,
            action="delete",
            before=existing,
            after=None,
            revision=int(existing["revision"]),
        )
        if commit:
            conn.commit()
        return

    child_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM locations WHERE parent_id = ?",
        (location_id,),
    ).fetchone()
    child_cnt = int(_row_to_dict(child_row).get("cnt") or 0)
    if child_cnt > 0:
        raise LocationError(
            "LOCATION_IN_USE",
            "Cannot delete location while child locations still exist",
            status_code=409,
            details={"location_id": location_id, "child_count": child_cnt},
        )
    rack_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM racks WHERE location_id = ?",
        (location_id,),
    ).fetchone()
    rack_cnt = int(_row_to_dict(rack_row).get("cnt") or 0)
    if rack_cnt > 0:
        raise LocationError(
            "LOCATION_IN_USE",
            "Cannot delete location while racks are assigned to it",
            status_code=409,
            details={"location_id": location_id, "rack_count": rack_cnt},
        )

    plan_rows = conn.execute(
        "SELECT id FROM spatial_plans WHERE location_id = ?",
        (location_id,),
    ).fetchall()
    for plan_row in plan_rows:
        plan_id = str(_row_to_dict(plan_row).get("id") or "")
        if not plan_id:
            continue
        item_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM spatial_layout_items WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()
        item_cnt = int(_row_to_dict(item_row).get("cnt") or 0)
        if item_cnt > 0:
            raise LocationError(
                "LOCATION_IN_USE",
                "Cannot delete location while its 2D floorplan still has layout items",
                status_code=409,
                details={"location_id": location_id, "plan_id": plan_id, "plan_item_count": item_cnt},
            )
    anchor_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM spatial_layout_items WHERE anchor_location_id = ?",
        (location_id,),
    ).fetchone()
    anchor_cnt = int(_row_to_dict(anchor_row).get("cnt") or 0)
    if anchor_cnt > 0:
        raise LocationError(
            "LOCATION_IN_USE",
            "Cannot delete location while referenced by floorplan items",
            status_code=409,
            details={"location_id": location_id, "anchor_item_count": anchor_cnt},
        )
    if plan_rows:
        conn.execute("DELETE FROM spatial_plans WHERE location_id = ?", (location_id,))

    conn.execute("DELETE FROM locations WHERE id = ?", (location_id,))
    _record_change_log(
        conn,
        tenant_id=str(existing.get("tenant_id") or "tenant-default"),
        site_id=str(existing["site_id"]),
        entity_type="location",
        entity_id=location_id,
        actor_id=actor_id,
        action="delete",
        before=existing,
        after=None,
        revision=int(existing["revision"]),
    )
    if commit:
        conn.commit()


def get_location_overview(conn, location_id: str) -> dict[str, Any]:
    location = get_location(conn, location_id)
    subtree_ids = get_descendant_ids(conn, location_id)
    placeholders = ",".join("?" for _ in subtree_ids)
    rack_stats_row = conn.execute(
        f"""SELECT COUNT(*) AS rack_count,
                   COALESCE(SUM(total_u), 0) AS total_u,
                   COALESCE(SUM(used_u), 0) AS used_u,
                   COALESCE(SUM(available_u), 0) AS available_u,
                   COALESCE(SUM(power_capacity_watts), 0) AS power_capacity_watts,
                   COALESCE(SUM(current_power_w), 0) AS current_power_w
              FROM racks
             WHERE location_id IN ({placeholders})""",
        tuple(subtree_ids),
    ).fetchone()
    dev_stats_row = conn.execute(
        f"""SELECT COUNT(*) AS device_count
              FROM rack_devices rd
              JOIN racks r ON r.id = rd.rack_id
             WHERE r.location_id IN ({placeholders})""",
        tuple(subtree_ids),
    ).fetchone()
    rs = _row_to_dict(rack_stats_row)
    ds = _row_to_dict(dev_stats_row)
    total_u = int(rs.get("total_u") or 0)
    used_u = int(rs.get("used_u") or 0)
    return {
        "location": location,
        "descendant_location_count": max(0, len(subtree_ids) - 1),
        "rack_count": int(rs.get("rack_count") or 0),
        "device_count": int(ds.get("device_count") or 0),
        "total_u": total_u,
        "used_u": used_u,
        "available_u": int(rs.get("available_u") or 0),
        "u_utilization_pct": round((used_u / total_u) * 100.0, 2) if total_u > 0 else 0.0,
        "power_capacity_watts": int(rs.get("power_capacity_watts") or 0),
        "current_power_w": int(rs.get("current_power_w") or 0),
    }


def _scope_rack_filter(
    *,
    site_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    alias: str = "r",
) -> tuple[str, list[Any], bool]:
    if allowed_site_ids is not None and len(allowed_site_ids) == 0:
        return "", [], True
    filters: list[str] = []
    params: list[Any] = []
    if site_id:
        filters.append(f"{alias}.site_id = ?")
        params.append(site_id.strip())
    if allowed_site_ids is not None:
        placeholders = ",".join("?" for _ in allowed_site_ids)
        filters.append(f"{alias}.site_id IN ({placeholders})")
        params.extend(allowed_site_ids)
    where_sql = f" WHERE {' AND '.join(filters)}" if filters else ""
    return where_sql, params, False


def audit_rack_location_readiness(
    conn,
    *,
    site_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    where_sql, params, empty = _scope_rack_filter(site_id=site_id, allowed_site_ids=allowed_site_ids, alias="r")
    if empty:
        return {
            "total_racks": 0,
            "mapped_racks": 0,
            "unmapped_racks": 0,
            "empty_site_racks": 0,
            "ambiguous_room_racks": 0,
            "ambiguous_racks": [],
            "total_assets": 0,
            "total_rack_devices": 0,
            "total_odf_frames": 0,
            "duplicate_asset_bindings": 0,
            "ready_for_backfill": True,
        }

    rack_rows = [
        _row_to_dict(r)
        for r in conn.execute(
            f"""SELECT r.id, r.site_id, r.rack_code, r.name, r.floor, r.room, r.room_name, r.location_id
                  FROM racks r
                  {where_sql}
                 ORDER BY r.id""",
            tuple(params),
        ).fetchall()
    ]
    total_racks = len(rack_rows)
    mapped_racks = 0
    unmapped_racks = 0
    empty_site_racks = 0
    ambiguous_racks: list[dict[str, Any]] = []

    for rack in rack_rows:
        if not str(rack.get("site_id") or "").strip():
            empty_site_racks += 1
        if str(rack.get("location_id") or "").strip():
            mapped_racks += 1
        else:
            unmapped_racks += 1
        room_a = str(rack.get("room") or "").strip()
        room_b = str(rack.get("room_name") or "").strip()
        if room_a and room_b and room_a.lower() != room_b.lower():
            ambiguous_racks.append(
                {
                    "rack_id": rack["id"],
                    "rack_code": rack.get("rack_code") or "",
                    "room": room_a,
                    "room_name": room_b,
                }
            )

    rack_ids = [str(r["id"]) for r in rack_rows]
    total_rack_devices = 0
    duplicate_asset_bindings = 0
    if rack_ids:
        ph = ",".join("?" for _ in rack_ids)
        total_rack_devices = int(
            _row_to_dict(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM rack_devices WHERE rack_id IN ({ph})",
                    tuple(rack_ids),
                ).fetchone()
            ).get("cnt")
            or 0
        )
        dup_rows = conn.execute(
            """SELECT asset_id, COUNT(*) AS cnt
                 FROM rack_devices
                WHERE asset_id IS NOT NULL AND TRIM(asset_id) <> ''
                GROUP BY asset_id
               HAVING COUNT(*) > 1""",
        ).fetchall()
        duplicate_asset_bindings = len(dup_rows)

    asset_where, asset_params, _ = _scope_rack_filter(site_id=site_id, allowed_site_ids=allowed_site_ids, alias="a")
    total_assets = int(
        _row_to_dict(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM physical_assets a {asset_where}",
                tuple(asset_params),
            ).fetchone()
        ).get("cnt")
        or 0
    )

    total_odf_frames = 0
    relation = conn.execute("SELECT to_regclass('odf_frames')").fetchone()
    has_odf_table = bool(relation and relation[0])
    if has_odf_table:
        odf_where, odf_params, _ = _scope_rack_filter(site_id=site_id, allowed_site_ids=allowed_site_ids, alias="o")
        total_odf_frames = int(
            _row_to_dict(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM odf_frames o {odf_where}",
                    tuple(odf_params),
                ).fetchone()
            ).get("cnt")
            or 0
        )

    return {
        "total_racks": total_racks,
        "mapped_racks": mapped_racks,
        "unmapped_racks": unmapped_racks,
        "empty_site_racks": empty_site_racks,
        "ambiguous_room_racks": len(ambiguous_racks),
        "ambiguous_racks": ambiguous_racks,
        "total_assets": total_assets,
        "total_rack_devices": total_rack_devices,
        "total_odf_frames": total_odf_frames,
        "duplicate_asset_bindings": duplicate_asset_bindings,
        "ready_for_backfill": empty_site_racks == 0 and duplicate_asset_bindings == 0,
    }


def _find_or_create_deterministic_location(
    conn,
    *,
    site_id: str,
    location_type: str,
    name: str,
    parent_id: str | None,
    actor_id: str,
) -> dict[str, Any]:
    rows = conn.execute(
        """SELECT * FROM locations
            WHERE site_id = ?
              AND location_type = ?
              AND COALESCE(parent_id, '') = COALESCE(?, '')""",
        (site_id, location_type, parent_id),
    ).fetchall()
    norm_name = name.strip().lower()
    for raw in rows:
        item = _row_to_dict(raw)
        if str(item.get("name") or "").strip().lower() == norm_name:
            return _enrich_location(item)
    return create_location(
        conn,
        site_id=site_id,
        location_type=location_type,
        name=name.strip(),
        parent_id=parent_id,
        actor_id=actor_id,
        commit=False,
    )


def _upsert_backfill_record(
    conn,
    *,
    rack: dict[str, Any],
    status: str,
    location_id: str | None,
    reason: str,
) -> None:
    now = _utc_now()
    existing = conn.execute(
        "SELECT rack_id FROM rack_location_backfill_records WHERE rack_id = ?",
        (rack["id"],),
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE rack_location_backfill_records
                  SET site_id = ?, status = ?, location_id = ?,
                      source_datacenter = ?, source_floor = ?, source_room = ?,
                      reason = ?, updated_at = ?
                WHERE rack_id = ?""",
            (
                str(rack.get("site_id") or ""),
                status,
                location_id,
                str(rack.get("datacenter") or ""),
                str(rack.get("floor") or ""),
                str(rack.get("room") or rack.get("room_name") or ""),
                reason,
                now,
                rack["id"],
            ),
        )
    else:
        conn.execute(
            """INSERT INTO rack_location_backfill_records (
                   rack_id, site_id, status, location_id,
                   source_datacenter, source_floor, source_room, reason, updated_at
               )
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rack["id"],
                str(rack.get("site_id") or ""),
                status,
                location_id,
                str(rack.get("datacenter") or ""),
                str(rack.get("floor") or ""),
                str(rack.get("room") or rack.get("room_name") or ""),
                reason,
                now,
            ),
        )


def backfill_rack_locations(
    conn,
    *,
    site_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    dry_run: bool = False,
    actor_id: str = "system-backfill",
) -> dict[str, Any]:
    where_sql, params, empty = _scope_rack_filter(site_id=site_id, allowed_site_ids=allowed_site_ids, alias="r")
    if empty:
        return {
            "dry_run": dry_run,
            "processed_racks": 0,
            "mapped_count": 0,
            "unassigned_count": 0,
            "ambiguous_count": 0,
            "already_mapped_count": 0,
            "records": [],
        }

    # Execute inside an isolated savepoint when dry_run=True so zero DB changes persist.
    savepoint_name = "sp_rack_location_backfill" if dry_run else None
    if savepoint_name:
        conn.execute(f"SAVEPOINT {savepoint_name}")

    try:
        racks = [
            _row_to_dict(r)
            for r in conn.execute(
                f"""SELECT r.* FROM racks r {where_sql} ORDER BY r.site_id, r.id""",
                tuple(params),
            ).fetchall()
        ]
        mapped_count = 0
        unassigned_count = 0
        ambiguous_count = 0
        already_mapped_count = 0
        records: list[dict[str, Any]] = []
        now = _utc_now()

        for rack in racks:
            if str(rack.get("location_id") or "").strip():
                already_mapped_count += 1
                continue

            rack_site_id = str(rack.get("site_id") or "").strip()
            room_a = str(rack.get("room") or "").strip()
            room_b = str(rack.get("room_name") or "").strip()
            floor_val = str(rack.get("floor") or "").strip()

            if room_a and room_b and room_a.lower() != room_b.lower():
                ambiguous_count += 1
                reason = f"Conflicting legacy room ('{room_a}') vs room_name ('{room_b}')"
                _upsert_backfill_record(conn, rack=rack, status="ambiguous", location_id=None, reason=reason)
                records.append({"rack_id": rack["id"], "status": "ambiguous", "location_id": None, "reason": reason})
                continue

            room_val = room_a or room_b
            if not floor_val and not room_val:
                unassigned_count += 1
                reason = "Both legacy floor and room are empty; kept unassigned"
                _upsert_backfill_record(conn, rack=rack, status="unassigned", location_id=None, reason=reason)
                records.append({"rack_id": rack["id"], "status": "unassigned", "location_id": None, "reason": reason})
                continue

            if not rack_site_id:
                ambiguous_count += 1
                reason = "Rack has empty site_id"
                _upsert_backfill_record(conn, rack=rack, status="ambiguous", location_id=None, reason=reason)
                records.append({"rack_id": rack["id"], "status": "ambiguous", "location_id": None, "reason": reason})
                continue

            # If only room is given without floor, verify there aren't already multiple
            # rooms with the same normalized name under different parents in this site.
            if not floor_val and room_val:
                existing_rooms = [
                    _row_to_dict(r)
                    for r in conn.execute(
                        "SELECT id, parent_id, name FROM locations WHERE site_id = ? AND location_type = 'server_room'",
                        (rack_site_id,),
                    ).fetchall()
                    if str(_row_to_dict(r).get("name") or "").strip().lower() == room_val.lower()
                ]
                if len(existing_rooms) > 1:
                    ambiguous_count += 1
                    reason = f"Multiple server_room nodes match '{room_val}' without floor disambiguation"
                    _upsert_backfill_record(conn, rack=rack, status="ambiguous", location_id=None, reason=reason)
                    records.append({"rack_id": rack["id"], "status": "ambiguous", "location_id": None, "reason": reason})
                    continue
                if len(existing_rooms) == 1:
                    target_loc = get_location(conn, str(existing_rooms[0]["id"]))
                else:
                    target_loc = _find_or_create_deterministic_location(
                        conn,
                        site_id=rack_site_id,
                        location_type="server_room",
                        name=room_val,
                        parent_id=None,
                        actor_id=actor_id,
                    )
            else:
                floor_loc = _find_or_create_deterministic_location(
                    conn,
                    site_id=rack_site_id,
                    location_type="floor",
                    name=floor_val,
                    parent_id=None,
                    actor_id=actor_id,
                )
                if room_val:
                    target_loc = _find_or_create_deterministic_location(
                        conn,
                        site_id=rack_site_id,
                        location_type="server_room",
                        name=room_val,
                        parent_id=str(floor_loc["id"]),
                        actor_id=actor_id,
                    )
                else:
                    target_loc = floor_loc

            target_loc_id = str(target_loc["id"])
            proj = project_location_to_rack_fields(conn, target_loc_id)
            conn.execute(
                """UPDATE racks
                      SET location_id = ?, floor = ?, room = ?, room_name = ?, updated_at = ?
                    WHERE id = ?""",
                (target_loc_id, proj["floor"], proj["room"], proj["room_name"], now, rack["id"]),
            )
            _upsert_backfill_record(
                conn,
                rack=rack,
                status="mapped",
                location_id=target_loc_id,
                reason="Deterministic backfill from legacy floor/room",
            )
            mapped_count += 1
            records.append(
                {
                    "rack_id": rack["id"],
                    "status": "mapped",
                    "location_id": target_loc_id,
                    "reason": "Deterministic backfill from legacy floor/room",
                }
            )

        if savepoint_name:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint_name}")
        else:
            conn.commit()

        return {
            "dry_run": dry_run,
            "processed_racks": mapped_count + unassigned_count + ambiguous_count,
            "mapped_count": mapped_count,
            "unassigned_count": unassigned_count,
            "ambiguous_count": ambiguous_count,
            "already_mapped_count": already_mapped_count,
            "records": records,
        }
    except Exception:
        if savepoint_name:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            except Exception:
                pass
        raise
