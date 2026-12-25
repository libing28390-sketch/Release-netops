"""Atomic rack import helpers for the building/floor/room location tree."""
from __future__ import annotations
from typing import Any
from services import location_service, rack_scope_service, rack_service
from services.rack_placement_service import _clean, _is_pg, _row_to_dict
_ROOM_TYPES = frozenset({"server_room", "telecom_closet", "workshop", "zone", "outdoor"})
_LocationReference = str | tuple[str, ...]

def _matches_reference(node: dict[str, Any], reference: _LocationReference) -> bool:
    refs = (reference,) if isinstance(reference, str) else reference
    return bool(refs) and all(any(_clean(node.get(k)).casefold() == it.strip().casefold() for k in ("name", "code", "id")) for it in refs)

def resolve_import_site(conn, user: dict, *, site_id: str = "", datacenter: str = "", has_spatial_input: bool) -> dict[str, Any]:
    req_id, req_lbl = _clean(site_id), _clean(datacenter)
    if req_id and req_lbl:
        by_id = rack_service.resolve_site_record(conn, req_id, allow_single_active_fallback=False)
        by_lbl = rack_service.resolve_site_record(conn, legacy_label=req_lbl, allow_single_active_fallback=False)
        if str(by_id.get("id") or "") != str(by_lbl.get("id") or ""):
            raise location_service.LocationError("SITE_LABEL_MISMATCH", "site_id and datacenter refer to different sites", status_code=422, details={"fields": ["site_id", "datacenter"]})
    return rack_scope_service.resolve_and_enforce_site(
        conn, user, site_id=req_id, legacy_label=req_lbl, action="create", resource_type="rack",
        allow_single_active_fallback=not has_spatial_input,
    )

def lock_import_sites(conn, site_ids: set[str] | list[str] | tuple[str, ...]) -> None:
    """Serialize same-site imports and acquire locks in deterministic order via 1 batched query."""
    ids = sorted({_clean(v) for v in site_ids if _clean(v)})
    if not ids:
        return
    if _is_pg(conn):
        rows = conn.execute("SELECT id FROM sites WHERE id = ANY(?) ORDER BY id FOR UPDATE", (ids,)).fetchall()
    else:
        rows = conn.execute(f"SELECT id FROM sites WHERE id IN ({','.join('?' for _ in ids)}) ORDER BY id", tuple(ids)).fetchall()
    found = {str(_row_to_dict(r)["id"]) for r in rows}
    for sid in ids:
        if sid not in found:
            raise location_service.LocationError("SITE_NOT_FOUND", f"Site not found: {sid}", status_code=404, details={"site_id": sid})

def load_location_index(conn, site_id: str) -> dict[str, Any]:
    nodes = [_row_to_dict(r) for r in conn.execute("SELECT id, site_id, parent_id, location_type, name, code FROM locations WHERE site_id = ? ORDER BY id", (site_id,)).fetchall()]
    return {"nodes": nodes, "by_id": {str(n.get("id") or ""): n for n in nodes}}

def _matches_child(index: dict[str, Any], *, site_id: str, parent_id: str | None, location_types: set[str] | frozenset[str], reference: _LocationReference) -> dict[str, Any] | None:
    pkey = _clean(parent_id)
    matches = [n for n in index["nodes"] if str(n.get("site_id") or "") == site_id and _clean(n.get("parent_id")) == pkey and str(n.get("location_type") or "") in location_types and _matches_reference(n, reference)]
    if len(matches) > 1:
        raise location_service.LocationError("LOCATION_AMBIGUOUS", f"Multiple locations match '{reference}' under the requested parent", status_code=409, details={"site_id": site_id, "parent_id": parent_id, "reference": reference, "location_ids": sorted(str(i.get("id") or "") for i in matches)})
    return matches[0] if matches else None

def _path_for(index: dict[str, Any], location_id: str) -> list[dict[str, Any]]:
    chain, seen, cur = [], set(), _clean(location_id)
    while cur:
        if cur in seen:
            raise location_service.LocationError("LOCATION_CYCLE_DETECTED", "Location hierarchy cycle detected", status_code=409, details={"location_id": location_id})
        seen.add(cur)
        node = index["by_id"].get(cur)
        if not node:
            raise location_service.LocationError("LOCATION_NOT_FOUND", f"Location not found: {cur}", status_code=404, details={"location_id": cur})
        chain.append(node)
        cur = _clean(node.get("parent_id"))
    chain.reverse()
    return chain

def _location_path(index: dict[str, Any], location_id: str) -> str:
    return " / ".join(_clean(n.get("name")) for n in _path_for(index, location_id))

def _find_or_create_child(conn, index: dict[str, Any], *, site_id: str, location_type: str, name: str, parent_id: str | None, actor_id: str, match_types: set[str] | frozenset[str] | None = None) -> tuple[dict[str, Any], bool]:
    existing = _matches_child(index, site_id=site_id, parent_id=parent_id, location_types=match_types or {location_type}, reference=name)
    if existing:
        return existing, False
    created = location_service.create_location(conn, site_id=site_id, location_type=location_type, name=name, parent_id=parent_id, actor_id=actor_id, commit=False)
    lid = _clean(created.get("id"))
    if not lid:
        raise RuntimeError("Location creation returned no id")
    if lid not in index["by_id"]:
        node = dict(created)
        index["nodes"].append(node)
        index["by_id"][lid] = node
    return created, True

def _segment_positions(chain: list[dict[str, Any]], *, location_types: set[str] | frozenset[str], reference: _LocationReference) -> list[int]:
    return [pos for pos, n in enumerate(chain) if str(n.get("location_type") or "") in location_types and _matches_reference(n, reference)]

def _candidate_matches_partial_path(index: dict[str, Any], candidate: dict[str, Any], *, building: _LocationReference, floor: _LocationReference, room: str) -> bool:
    if str(candidate.get("location_type") or "") not in _ROOM_TYPES or (room and not _matches_reference(candidate, room)):
        return False
    chain = _path_for(index, str(candidate.get("id") or ""))
    leaf = len(chain) - 1
    b_pos = _segment_positions(chain, location_types={"building"}, reference=building) if building else []
    f_pos = _segment_positions(chain, location_types={"floor"}, reference=floor) if floor else []
    if (building and not b_pos) or (floor and not f_pos):
        return False
    if building and floor and not any(b < f for b in b_pos for f in f_pos):
        return False
    if building and not floor and not any(b < leaf for b in b_pos):
        return False
    return not floor or bool(building) or any(f < leaf for f in f_pos)

def resolve_or_create_import_location(
    conn, *, site_id: str, location_index: dict[str, Any], building: str = "", floor: str = "",
    room: str = "", location_id: str = "", actor_id: str = "", lookup_only: bool = False,
) -> tuple[dict[str, Any] | None, str, list[str]]:
    building, floor, room, location_id = _clean(building), _clean(floor), _clean(room), _clean(location_id)
    b_ref: _LocationReference = building
    f_ref: _LocationReference = floor
    parts = [p.strip() for p in room.split("/")]
    if len(parts) > 1:
        if len(parts) != 3 or not all(parts):
            raise location_service.LocationError("INVALID_LOCATION_PATH", "A slash-separated room path must be Building/Floor/Room", status_code=422, details={"room": room})
        pb, pf, pr = parts
        b_ref, f_ref = tuple(dict.fromkeys(filter(None, (building, pb)))), tuple(dict.fromkeys(filter(None, (floor, pf))))
        building, floor, room, lookup_only = building or pb, floor or pf, pr, True
    has_hier = bool(building or floor or room)
    created_paths: list[str] = []
    if location_id:
        loc = location_service.get_location(conn, location_id)
        if str(loc.get("site_id") or "") != site_id:
            raise location_service.LocationError("LOCATION_SITE_MISMATCH", "Location does not belong to the target rack site", status_code=422, details={"site_id": site_id, "location_id": location_id})
        if str(loc.get("location_type") or "") not in _ROOM_TYPES:
            raise location_service.LocationError("RACK_LOCATION_NOT_ROOM", "Rack location must be a room or other eligible room leaf", status_code=422, details={"location_id": location_id})
        if has_hier:
            chain = _path_for(location_index, str(loc.get("id") or ""))
            ok = not (
                (b_ref and not _segment_positions(chain, location_types={"building"}, reference=b_ref))
                or (f_ref and not _segment_positions(chain, location_types={"floor"}, reference=f_ref))
                or (room and (str(loc.get("location_type") or "") not in _ROOM_TYPES or not _matches_reference(loc, room)))
            )
            if not ok:
                raise location_service.LocationError("LOCATION_PATH_MISMATCH", "location_id does not match the supplied building, floor, and room", status_code=422, details={"location_id": location_id, "building": building, "floor": floor, "room": room})
        return loc, _location_path(location_index, location_id), created_paths
    if not has_hier:
        return None, "", created_paths
    if building and floor and room and not lookup_only:
        parent: str | None = None
        last_node: dict[str, Any] = {}
        for ltype, lname, mtypes in (("building", building, None), ("floor", floor, None), ("server_room", room, _ROOM_TYPES)):
            node, was_new = _find_or_create_child(conn, location_index, site_id=site_id, location_type=ltype, name=lname, parent_id=parent, actor_id=actor_id, match_types=mtypes)
            parent, last_node = str(node["id"]), node
            if was_new:
                created_paths.append(_location_path(location_index, parent))
        return last_node, _location_path(location_index, parent), created_paths
    cands = [
        n for n in location_index["nodes"]
        if str(n.get("site_id") or "") == site_id and str(n.get("location_type") or "") in _ROOM_TYPES
        and (not room or _matches_reference(n, room))
        and _candidate_matches_partial_path(location_index, n, building=b_ref, floor=f_ref, room=room)
    ]
    if len(cands) > 1:
        raise location_service.LocationError("LOCATION_AMBIGUOUS", "The partial location path matches multiple existing locations; provide more path segments", status_code=409, details={"site_id": site_id, "building": b_ref, "floor": f_ref, "room": room, "location_ids": sorted(str(n.get("id") or "") for n in cands)})
    if not cands:
        raise location_service.LocationError("LOCATION_PATH_NOT_FOUND", "A partial location path must resolve to an existing room or ancestor; provide building, floor, and room to create a new path", status_code=422, details={"site_id": site_id, "building": b_ref, "floor": f_ref, "room": room})
    return cands[0], _location_path(location_index, str(cands[0].get("id") or "")), created_paths
