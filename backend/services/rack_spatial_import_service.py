"""Atomic rack import helpers for the building/floor/room location tree."""

from __future__ import annotations

from typing import Any

from services import location_service, rack_scope_service, rack_service


_ROOM_TYPES = frozenset(
    {"server_room", "telecom_closet", "workshop", "zone", "outdoor"}
)
_LocationReference = str | tuple[str, ...]


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        return {key: row[key] for key in row.keys()}
    return dict(row) if isinstance(row, dict) else {}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _matches_reference(node: dict[str, Any], reference: _LocationReference) -> bool:
    references = (reference,) if isinstance(reference, str) else reference
    return bool(references) and all(
        any(
            _clean(node.get(key)).casefold() == item.strip().casefold()
            for key in ("name", "code", "id")
        )
        for item in references
    )


def resolve_import_site(
    conn,
    user: dict,
    *,
    site_id: str = "",
    datacenter: str = "",
    has_spatial_input: bool,
) -> dict[str, Any]:
    """Resolve and authorize a site, reconciling the ID and legacy label."""

    requested_id = _clean(site_id)
    requested_label = _clean(datacenter)
    if requested_id and requested_label:
        by_id = rack_service.resolve_site_record(
            conn,
            requested_id,
            allow_single_active_fallback=False,
        )
        by_label = rack_service.resolve_site_record(
            conn,
            legacy_label=requested_label,
            allow_single_active_fallback=False,
        )
        if str(by_id.get("id") or "") != str(by_label.get("id") or ""):
            raise location_service.LocationError(
                "SITE_LABEL_MISMATCH",
                "site_id and datacenter refer to different sites",
                status_code=422,
                details={"fields": ["site_id", "datacenter"]},
            )

    return rack_scope_service.resolve_and_enforce_site(
        conn,
        user,
        site_id=requested_id,
        legacy_label=requested_label,
        action="create",
        resource_type="rack",
        # Spatial rows must identify a real site explicitly. Legacy unlocated
        # rack rows keep the old single-active-site fallback used by /batch.
        allow_single_active_fallback=not has_spatial_input,
    )


def lock_import_sites(conn, site_ids: set[str] | list[str] | tuple[str, ...]) -> None:
    """Serialize same-site imports and take locks in deterministic order."""

    for site_id in sorted({_clean(value) for value in site_ids if _clean(value)}):
        row = conn.execute(
            "SELECT id FROM sites WHERE id = ? FOR UPDATE",
            (site_id,),
        ).fetchone()
        if not row:
            raise location_service.LocationError(
                "SITE_NOT_FOUND",
                f"Site not found: {site_id}",
                status_code=404,
                details={"site_id": site_id},
            )


def load_location_index(conn, site_id: str) -> dict[str, Any]:
    nodes = [
        _row_to_dict(row)
        for row in conn.execute(
            "SELECT * FROM locations WHERE site_id = ? ORDER BY id",
            (site_id,),
        ).fetchall()
    ]
    return {
        "nodes": nodes,
        "by_id": {str(node.get("id") or ""): node for node in nodes},
    }


def _matches_child(
    index: dict[str, Any],
    *,
    site_id: str,
    parent_id: str | None,
    location_types: set[str] | frozenset[str],
    reference: _LocationReference,
) -> dict[str, Any] | None:
    parent_key = _clean(parent_id)
    matches = [
        node
        for node in index["nodes"]
        if str(node.get("site_id") or "") == site_id
        and _clean(node.get("parent_id")) == parent_key
        and str(node.get("location_type") or "") in location_types
        and _matches_reference(node, reference)
    ]
    if len(matches) > 1:
        raise location_service.LocationError(
            "LOCATION_AMBIGUOUS",
            f"Multiple locations match '{reference}' under the requested parent",
            status_code=409,
            details={
                "site_id": site_id,
                "parent_id": parent_id,
                "reference": reference,
                "location_ids": sorted(str(item.get("id") or "") for item in matches),
            },
        )
    return matches[0] if matches else None


def _path_for(index: dict[str, Any], location_id: str) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = _clean(location_id)
    while cursor:
        if cursor in seen:
            raise location_service.LocationError(
                "LOCATION_CYCLE_DETECTED",
                "Location hierarchy cycle detected",
                status_code=409,
                details={"location_id": location_id},
            )
        seen.add(cursor)
        node = index["by_id"].get(cursor)
        if not node:
            raise location_service.LocationError(
                "LOCATION_NOT_FOUND",
                f"Location not found: {cursor}",
                status_code=404,
                details={"location_id": cursor},
            )
        chain.append(node)
        cursor = _clean(node.get("parent_id"))
    chain.reverse()
    return chain


def _location_path(index: dict[str, Any], location_id: str) -> str:
    return " / ".join(
        _clean(node.get("name")) for node in _path_for(index, location_id)
    )


def _append_created_location(index: dict[str, Any], location: dict[str, Any]) -> None:
    node = dict(location)
    location_id = _clean(node.get("id"))
    if not location_id:
        raise RuntimeError("Location creation returned no id")
    if location_id not in index["by_id"]:
        index["nodes"].append(node)
        index["by_id"][location_id] = node


def _find_or_create_child(
    conn,
    index: dict[str, Any],
    *,
    site_id: str,
    location_type: str,
    name: str,
    parent_id: str | None,
    actor_id: str,
    match_types: set[str] | frozenset[str] | None = None,
) -> tuple[dict[str, Any], bool]:
    existing = _matches_child(
        index,
        site_id=site_id,
        parent_id=parent_id,
        location_types=match_types or {location_type},
        reference=name,
    )
    if existing:
        return existing, False
    created = location_service.create_location(
        conn,
        site_id=site_id,
        location_type=location_type,
        name=name,
        parent_id=parent_id,
        actor_id=actor_id,
        commit=False,
    )
    _append_created_location(index, created)
    return created, True


def _segment_positions(
    chain: list[dict[str, Any]],
    *,
    location_types: set[str] | frozenset[str],
    reference: _LocationReference,
) -> list[int]:
    return [
        position
        for position, node in enumerate(chain)
        if str(node.get("location_type") or "") in location_types
        and _matches_reference(node, reference)
    ]


def _candidate_matches_partial_path(
    index: dict[str, Any],
    candidate: dict[str, Any],
    *,
    building: _LocationReference,
    floor: _LocationReference,
    room: str,
) -> bool:

    if str(candidate.get("location_type") or "") not in _ROOM_TYPES:
        return False
    if room and not _matches_reference(candidate, room):
        return False
    chain = _path_for(index, str(candidate.get("id") or ""))
    leaf = len(chain) - 1
    building_positions = _segment_positions(chain, location_types={"building"}, reference=building) if building else []
    floor_positions = _segment_positions(chain, location_types={"floor"}, reference=floor) if floor else []
    if building and not building_positions:
        return False
    if floor and not floor_positions:
        return False
    if building and floor and not any(b < f for b in building_positions for f in floor_positions):
        return False
    if building and not floor and not any(b < leaf for b in building_positions):
        return False
    return not floor or building or any(f < leaf for f in floor_positions)


def _resolve_existing_partial_path(
    index: dict[str, Any],
    *,
    site_id: str,
    building: _LocationReference,
    floor: _LocationReference,
    room: str,
) -> dict[str, Any]:
    # A rack always binds to an eligible room leaf. Building/floor-only rows
    # can still resolve safely when that ancestor contains exactly one room.
    candidates = [
        node for node in index["nodes"]
        if str(node.get("site_id") or "") == site_id
        and str(node.get("location_type") or "") in _ROOM_TYPES
        and (not room or _matches_reference(node, room))
        and _candidate_matches_partial_path(
            index, node, building=building, floor=floor, room=room
        )
    ]
    if len(candidates) > 1:
        raise location_service.LocationError(
            "LOCATION_AMBIGUOUS",
            "The partial location path matches multiple existing locations; provide more path segments",
            status_code=409,
            details={
                "site_id": site_id,
                "building": building,
                "floor": floor,
                "room": room,
                "location_ids": sorted(str(node.get("id") or "") for node in candidates),
            },
        )
    if not candidates:
        raise location_service.LocationError(
            "LOCATION_PATH_NOT_FOUND",
            "A partial location path must resolve to an existing room or ancestor; provide building, floor, and room to create a new path",
            status_code=422,
            details={
                "site_id": site_id,
                "building": building,
                "floor": floor,
                "room": room,
            },
        )
    return candidates[0]


def _explicit_location_matches_labels(
    index: dict[str, Any],
    location: dict[str, Any],
    *,
    building: _LocationReference,
    floor: _LocationReference,
    room: str,
) -> bool:
    chain = _path_for(index, str(location.get("id") or ""))
    if building and not _segment_positions(chain, location_types={"building"}, reference=building):
        return False
    if floor and not _segment_positions(chain, location_types={"floor"}, reference=floor):
        return False
    if room and (
        str(location.get("location_type") or "") not in _ROOM_TYPES
        or not _matches_reference(location, room)
    ):
        return False
    return True


def resolve_or_create_import_location(
    conn,
    *,
    site_id: str,
    location_index: dict[str, Any],
    building: str = "",
    floor: str = "",
    room: str = "",
    location_id: str = "",
    actor_id: str = "",
    lookup_only: bool = False,
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """Resolve a supplied location path or create a complete missing path.

    Partial paths are lookup-only and must uniquely identify an existing room
    or ancestor. New hierarchy nodes are created only for complete paths.
    """

    building = _clean(building)
    floor = _clean(floor)
    room = _clean(room)
    location_id = _clean(location_id)
    building_reference: _LocationReference = building
    floor_reference: _LocationReference = floor
    room_path_parts = [part.strip() for part in room.split("/")]
    if len(room_path_parts) > 1:
        if len(room_path_parts) != 3 or not all(room_path_parts):
            raise location_service.LocationError(
                "INVALID_LOCATION_PATH",
                "A slash-separated room path must be Building/Floor/Room",
                status_code=422,
                details={"room": room},
            )
        path_building, path_floor, path_room = room_path_parts
        building_reference = tuple(dict.fromkeys(filter(None, (building, path_building))))
        floor_reference = tuple(dict.fromkeys(filter(None, (floor, path_floor))))
        building = building or path_building
        floor = floor or path_floor
        room = path_room
        lookup_only = True
    has_hierarchy = bool(building or floor or room)
    created_paths: list[str] = []

    if location_id:
        location = location_service.get_location(conn, location_id)
        if str(location.get("site_id") or "") != site_id:
            raise location_service.LocationError(
                "LOCATION_SITE_MISMATCH",
                "Location does not belong to the target rack site",
                status_code=422,
                details={"site_id": site_id, "location_id": location_id},
            )
        if str(location.get("location_type") or "") not in _ROOM_TYPES:
            raise location_service.LocationError(
                "RACK_LOCATION_NOT_ROOM",
                "Rack location must be a room or other eligible room leaf",
                status_code=422,
                details={"location_id": location_id},
            )
        if has_hierarchy and not _explicit_location_matches_labels(
            location_index,
            location,
            building=building_reference,
            floor=floor_reference,
            room=room,
        ):
            raise location_service.LocationError(
                "LOCATION_PATH_MISMATCH",
                "location_id does not match the supplied building, floor, and room",
                status_code=422,
                details={
                    "location_id": location_id,
                    "building": building,
                    "floor": floor,
                    "room": room,
                },
            )
        return location, _location_path(location_index, location_id), created_paths

    if not has_hierarchy:
        return None, "", created_paths

    if building and floor and room and not lookup_only:
        building_node, created = _find_or_create_child(
            conn,
            location_index,
            site_id=site_id,
            location_type="building",
            name=building,
            parent_id=None,
            actor_id=actor_id,
        )
        if created:
            created_paths.append(_location_path(location_index, str(building_node["id"])))

        floor_node, created = _find_or_create_child(
            conn,
            location_index,
            site_id=site_id,
            location_type="floor",
            name=floor,
            parent_id=str(building_node["id"]),
            actor_id=actor_id,
        )
        if created:
            created_paths.append(_location_path(location_index, str(floor_node["id"])))

        room_node, created = _find_or_create_child(
            conn,
            location_index,
            site_id=site_id,
            location_type="server_room",
            name=room,
            parent_id=str(floor_node["id"]),
            actor_id=actor_id,
            match_types=_ROOM_TYPES,
        )
        if created:
            created_paths.append(_location_path(location_index, str(room_node["id"])))
        return room_node, _location_path(location_index, str(room_node["id"])), created_paths

    target = _resolve_existing_partial_path(
        location_index,
        site_id=site_id,
        building=building_reference,
        floor=floor_reference,
        room=room,
    )
    target_id = str(target.get("id") or "")
    return target, _location_path(location_index, target_id), created_paths
