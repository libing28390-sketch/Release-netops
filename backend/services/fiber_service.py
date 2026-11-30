"""Physical fiber inventory, endpoint topology, bounded bidirectional optical tracing, and impact analysis."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

VALID_FIBER_MODES = ("OS2", "OM3", "OM4", "OM5", "OTHER")
_FIBER_MODE_ALIASES: dict[str, str] = {
    "OS2": "OS2",
    "OS2_SM": "OS2",
    "OS1": "OS2",
    "OS1_SM": "OS2",
    "SM": "OS2",
    "SMF": "OS2",
    "SINGLEMODE": "OS2",
    "SINGLE_MODE": "OS2",
    "G.652": "OS2",
    "G652": "OS2",
    "G.652D": "OS2",
    "G652D": "OS2",
    "G.657A1": "OS2",
    "G.657A2": "OS2",
    "OM3": "OM3",
    "OM3_MM": "OM3",
    "OM4": "OM4",
    "OM4_MM": "OM4",
    "OM5": "OM5",
    "OM5_MM": "OM5",
    "OM1": "OTHER",
    "OM2": "OTHER",
    "MM": "OTHER",
    "MMF": "OTHER",
    "MULTIMODE": "OTHER",
    "MULTI_MODE": "OTHER",
    "MIXED": "OTHER",
    "OTHER": "OTHER",
}

TIA598_COLORS = (
    "Blue",
    "Orange",
    "Green",
    "Brown",
    "Slate",
    "White",
    "Red",
    "Black",
    "Yellow",
    "Violet",
    "Rose",
    "Aqua",
)

VALID_ENCLOSURE_TYPES = frozenset(
    {"splice_box", "terminal_box", "fdt", "fat", "joint_closure", "patch_panel", "other"}
)
VALID_ENCLOSURE_STATUSES = frozenset({"active", "planned", "maintenance", "retired"})
VALID_CABLE_STATUSES = frozenset({"active", "planned", "maintenance", "fault", "retired"})
VALID_CORE_STATUSES = frozenset({"free", "in_use", "reserved", "fault"})
VALID_ENDPOINT_KINDS = frozenset({"interface_channel", "odf_port", "enclosure_port", "core_end"})
VALID_PORT_FACES = frozenset({"front", "rear", "none"})
VALID_END_SIDES = frozenset({"A", "Z", "none"})
VALID_ENDPOINT_STATUSES = frozenset({"active", "reserved", "fault", "retired"})
VALID_CONNECTION_TYPES = frozenset({"patch", "splice", "pass_through", "breakout"})
VALID_SEGMENT_KINDS = frozenset(
    {"conduit", "tray", "duct", "shaft", "manhole", "aerial", "riser", "direct_buried", "other"}
)
VALID_CIRCUIT_ROLES = frozenset({"primary", "backup", "standalone"})
VALID_CIRCUIT_STATUSES = frozenset({"active", "planned", "degraded", "down", "retired"})
VALID_MEASUREMENT_TARGETS = frozenset({"core", "cable", "connection", "circuit", "endpoint"})
VALID_MEASUREMENT_DIRECTIONS = frozenset({"A_to_Z", "Z_to_A", "bidirectional", "forward", "reverse"})


class FiberError(ValueError):
    """Structured domain error for physical fiber inventory and tracing."""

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
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        return {k: row[k] for k in row.keys()}
    if isinstance(row, dict):
        return dict(row)
    return {}


def _is_pg(conn) -> bool:
    if not conn.__class__.__module__.startswith(("database", "psycopg")):
        return False
    try:
        from database import _USE_PG
        return bool(_USE_PG)
    except Exception:
        return False


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _parse_json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return []


def _enrich_metadata(row_dict: dict[str, Any]) -> dict[str, Any]:
    if not row_dict:
        return row_dict
    item = dict(row_dict)
    if "metadata_json" in item:
        item["metadata"] = _parse_json_dict(item.get("metadata_json"))
    if "core_ids_json" in item:
        item["core_ids"] = _parse_json_list(item.get("core_ids_json"))
    if "cable_ids_json" in item:
        item["cable_ids"] = _parse_json_list(item.get("cable_ids_json"))
    return item


def normalize_fiber_mode(raw_mode: str | None) -> str:
    """Normalize vendor/legacy fiber mode strings into OS2/OM3/OM4/OM5/OTHER."""
    cleaned = str(raw_mode or "OS2").strip().upper().replace("-", "_").replace(" ", "_")
    if not cleaned:
        return "OS2"
    if cleaned in _FIBER_MODE_ALIASES:
        return _FIBER_MODE_ALIASES[cleaned]
    if cleaned.startswith("OS2"):
        return "OS2"
    if cleaned.startswith("OM3"):
        return "OM3"
    if cleaned.startswith("OM4"):
        return "OM4"
    if cleaned.startswith("OM5"):
        return "OM5"
    raise FiberError(
        "INVALID_FIBER_MODE",
        f"Unsupported fiber_mode: {raw_mode}",
        status_code=422,
        details={"fiber_mode": raw_mode, "allowed": list(VALID_FIBER_MODES)},
    )


def _tia_colors_for_core(core_no: int) -> tuple[str, str]:
    idx = max(0, int(core_no) - 1)
    tube_color = TIA598_COLORS[(idx // 12) % len(TIA598_COLORS)]
    core_color = TIA598_COLORS[idx % len(TIA598_COLORS)]
    return tube_color, core_color


def _resolve_site_tenant(conn, site_id: str) -> str:
    row = conn.execute("SELECT id, tenant_id FROM sites WHERE id = ? LIMIT 1", (site_id,)).fetchone()
    if not row:
        raise FiberError(
            "SITE_NOT_FOUND",
            f"Site not found: {site_id}",
            status_code=404,
            details={"site_id": site_id},
        )
    data = _row_to_dict(row)
    return str(data.get("tenant_id") or "tenant-default").strip() or "tenant-default"


def _bump_graph_revision(conn, *, site_ids: list[str] | set[str] | tuple[str, ...] = ()) -> int:
    """Atomically increment graph_revision for global and affected site scope keys."""
    now = _utc_now()
    scope_keys = ["global"] + sorted({f"site:{str(s).strip()}" for s in site_ids if str(s).strip()})
    global_rev = 1
    for key in scope_keys:
        row = conn.execute(
            """INSERT INTO fiber_graph_meta (scope_key, graph_revision, updated_at)
               VALUES (?, 2, ?)
               ON CONFLICT (scope_key) DO UPDATE SET
                   graph_revision = fiber_graph_meta.graph_revision + 1,
                   updated_at = EXCLUDED.updated_at
               RETURNING graph_revision""",
            (key, now),
        ).fetchone()
        if key == "global" and row is not None:
            global_rev = int(_row_to_dict(row).get("graph_revision") or 1)
    return global_rev


def get_graph_revision(
    conn,
    *,
    scope_key: str = "global",
    allowed_site_ids: tuple[str, ...] | None = None,
) -> int:
    """Return current graph revision for global or allowed sites."""
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            return 1
        keys = [f"site:{sid}" for sid in allowed_site_ids]
        ph = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT scope_key, graph_revision FROM fiber_graph_meta WHERE scope_key IN ({ph})",
            tuple(keys),
        ).fetchall()
        by_key = {str(_row_to_dict(r)["scope_key"]): int(_row_to_dict(r)["graph_revision"]) for r in rows}
        # Sum per-site revisions (defaulting unseen site to 1) so any write in an
        # allowed site strictly increases the returned revision without leaking other sites.
        return sum(by_key.get(k, 1) for k in keys)
    row = conn.execute(
        "SELECT graph_revision FROM fiber_graph_meta WHERE scope_key = ?",
        (scope_key,),
    ).fetchone()
    if not row:
        return 1
    return int(_row_to_dict(row).get("graph_revision") or 1)


def _scope_filter_sql(
    *,
    site_col: str = "site_id",
    tenant_col: str = "COALESCE(NULLIF(s.tenant_id, ''), 'tenant-default')",
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if site_id:
        clauses.append(f"{site_col} = ?")
        params.append(str(site_id).strip())
    if tenant_id is not None:
        clauses.append(f"{tenant_col} = ?")
        params.append(str(tenant_id).strip())
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            clauses.append("1 = 0")
        else:
            ph = ",".join("?" for _ in allowed_site_ids)
            clauses.append(f"{site_col} IN ({ph})")
            params.extend(allowed_site_ids)
    return clauses, params


def _is_unique_violation(exc: Exception) -> bool:
    name = exc.__class__.__name__.lower()
    msg = str(exc).lower()
    return "unique" in name or "unique" in msg or "duplicate key" in msg


def _is_fk_violation(exc: Exception) -> bool:
    name = exc.__class__.__name__.lower()
    msg = str(exc).lower()
    return "foreignkey" in name or "foreign key" in msg


def _is_endpoint_in_scope(
    ep: dict[str, Any],
    *,
    allowed_site_ids: tuple[str, ...] | None,
    tenant_id: str | None,
) -> bool:
    if tenant_id is not None:
        ep_tenant = str(ep.get("site_tenant_id") or ep.get("tenant_id") or "tenant-default").strip()
        if ep_tenant != str(tenant_id).strip():
            return False
    if allowed_site_ids is not None:
        if str(ep.get("site_id") or "").strip() not in set(allowed_site_ids):
            return False
    return True


# ---------------------------------------------------------------------------
# Enclosures
# ---------------------------------------------------------------------------

def create_enclosure(
    conn,
    *,
    site_id: str,
    name: str,
    enclosure_code: str = "",
    enclosure_type: str = "splice_box",
    location_id: str | None = None,
    rack_id: str | None = None,
    capacity_cores: int = 24,
    status: str = "active",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    site_id = str(site_id or "").strip()
    name = str(name or "").strip()
    if not site_id or not name:
        raise FiberError("INVALID_ENCLOSURE", "site_id and name are required", status_code=422)
    etype = str(enclosure_type or "splice_box").strip().lower()
    if etype not in VALID_ENCLOSURE_TYPES:
        raise FiberError("INVALID_ENCLOSURE_TYPE", f"Invalid enclosure_type: {enclosure_type}", status_code=422)
    estatus = str(status or "active").strip().lower()
    if estatus not in VALID_ENCLOSURE_STATUSES:
        raise FiberError("INVALID_ENCLOSURE_STATUS", f"Invalid enclosure status: {status}", status_code=422)
    if int(capacity_cores) < 0:
        raise FiberError("INVALID_CAPACITY", "capacity_cores must be >= 0", status_code=422)

    tenant_id = _resolve_site_tenant(conn, site_id)
    enc_id = f"fenc-{uuid.uuid4().hex[:12]}"
    code = str(enclosure_code or "").strip() or f"ENC-{uuid.uuid4().hex[:8].upper()}"
    now = _utc_now()
    try:
        conn.execute(
            """INSERT INTO fiber_enclosures (
                   id, tenant_id, site_id, enclosure_code, name, enclosure_type,
                   location_id, rack_id, capacity_cores, status, metadata_json,
                   created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                enc_id,
                tenant_id,
                site_id,
                code,
                name,
                etype,
                str(location_id).strip() if location_id else None,
                str(rack_id).strip() if rack_id else None,
                int(capacity_cores),
                estatus,
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise FiberError(
                "ENCLOSURE_CODE_CONFLICT",
                f"Enclosure code '{code}' already exists in site {site_id}",
                status_code=409,
                details={"site_id": site_id, "enclosure_code": code},
            ) from exc
        if _is_fk_violation(exc):
            raise FiberError(
                "INVALID_REFERENCE",
                "Referenced site, location, or rack does not exist",
                status_code=422,
            ) from exc
        raise
    return get_enclosure(conn, enc_id)


def get_enclosure(conn, enclosure_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT e.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
             FROM fiber_enclosures e
             LEFT JOIN sites s ON s.id = e.site_id
            WHERE e.id = ?""",
        (str(enclosure_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_ENCLOSURE_NOT_FOUND",
            f"Fiber enclosure not found: {enclosure_id}",
            status_code=404,
            details={"enclosure_id": enclosure_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def list_enclosures(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    clauses, params = _scope_filter_sql(
        site_col="e.site_id",
        site_id=site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""SELECT e.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
              FROM fiber_enclosures e
              LEFT JOIN sites s ON s.id = e.site_id
              {where_sql}
             ORDER BY e.enclosure_code, e.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def delete_enclosure(conn, enclosure_id: str) -> dict[str, Any]:
    enc_id = str(enclosure_id or "").strip()
    if _is_pg(conn):
        row = conn.execute(
            "SELECT id, site_id FROM fiber_enclosures WHERE id = ? FOR UPDATE",
            (enc_id,),
        ).fetchone()
    else:
        row = conn.execute("SELECT id, site_id FROM fiber_enclosures WHERE id = ?", (enc_id,)).fetchone()
    if not row:
        raise FiberError("FIBER_ENCLOSURE_NOT_FOUND", f"Fiber enclosure not found: {enc_id}", status_code=404)
    site_id = str(_row_to_dict(row)["site_id"])

    try:
        ep_rows = conn.execute("SELECT id FROM fiber_endpoints WHERE enclosure_id = ?", (enc_id,)).fetchall()
        ep_ids = [str(_row_to_dict(r)["id"]) for r in ep_rows]
        if ep_ids:
            ph = ",".join("?" for _ in ep_ids)
            conn_hit = conn.execute(
                f"SELECT id FROM fiber_connections WHERE src_endpoint_id IN ({ph}) OR dst_endpoint_id IN ({ph}) LIMIT 1",
                tuple(ep_ids + ep_ids),
            ).fetchone()
            if conn_hit:
                raise FiberError(
                    "FIBER_RESOURCE_IN_USE",
                    "Cannot delete enclosure while its endpoints have active connections",
                    status_code=409,
                    details={"enclosure_id": enc_id},
                )
            circ_hit = conn.execute(
                f"SELECT id FROM fiber_circuits WHERE endpoint_a_id IN ({ph}) OR endpoint_z_id IN ({ph}) LIMIT 1",
                tuple(ep_ids + ep_ids),
            ).fetchone()
            if circ_hit:
                raise FiberError(
                    "FIBER_RESOURCE_IN_USE",
                    "Cannot delete enclosure referenced by a fiber circuit",
                    status_code=409,
                    details={"enclosure_id": enc_id},
                )

        conn.execute("DELETE FROM fiber_enclosures WHERE id = ?", (enc_id,))
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"deleted": True, "enclosure_id": enc_id}


# ---------------------------------------------------------------------------
# Cables & Cores
# ---------------------------------------------------------------------------

def create_cable(
    conn,
    *,
    site_id: str,
    name: str,
    cable_code: str = "",
    fiber_mode: str = "OS2",
    core_count: int = 12,
    length_m: float | None = None,
    status: str = "active",
    a_location_id: str | None = None,
    z_location_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    route_segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    site_id = str(site_id or "").strip()
    name = str(name or "").strip()
    if not site_id or not name:
        raise FiberError("INVALID_CABLE", "site_id and name are required", status_code=422)
    try:
        cores_n = int(core_count)
    except (TypeError, ValueError) as exc:
        raise FiberError("INVALID_CORE_COUNT", "core_count must be a positive integer", status_code=422) from exc
    if cores_n <= 0:
        raise FiberError("INVALID_CORE_COUNT", "core_count must be > 0", status_code=422)
    if length_m is not None and float(length_m) < 0:
        raise FiberError("INVALID_CABLE_LENGTH", "length_m must be >= 0", status_code=422)

    norm_mode = normalize_fiber_mode(fiber_mode)
    cstatus = str(status or "active").strip().lower()
    if cstatus not in VALID_CABLE_STATUSES:
        raise FiberError("INVALID_CABLE_STATUS", f"Invalid cable status: {status}", status_code=422)

    tenant_id = _resolve_site_tenant(conn, site_id)
    cable_id = f"fcab-{uuid.uuid4().hex[:12]}"
    code = str(cable_code or "").strip() or f"CAB-{uuid.uuid4().hex[:8].upper()}"
    now = _utc_now()

    try:
        conn.execute(
            """INSERT INTO fiber_cables (
                   id, tenant_id, site_id, cable_code, name, fiber_mode, core_count,
                   length_m, status, a_location_id, z_location_id, metadata_json,
                   created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                cable_id,
                tenant_id,
                site_id,
                code,
                name,
                norm_mode,
                cores_n,
                float(length_m) if length_m is not None else None,
                cstatus,
                str(a_location_id).strip() if a_location_id else None,
                str(z_location_id).strip() if z_location_id else None,
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        for core_no in range(1, cores_n + 1):
            tube_color, core_color = _tia_colors_for_core(core_no)
            conn.execute(
                """INSERT INTO fiber_cores (
                       id, cable_id, core_no, tube_color, core_color, status,
                       metadata_json, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, 'free', '{}', ?, ?)""",
                (f"{cable_id}:c{core_no:04d}", cable_id, core_no, tube_color, core_color, now, now),
            )
        if route_segments:
            for idx, seg in enumerate(route_segments, start=1):
                _insert_route_segment(
                    conn,
                    cable_id=cable_id,
                    seq_no=int(seg.get("seq_no") or idx),
                    segment_kind=str(seg.get("segment_kind") or "conduit"),
                    location_id=seg.get("location_id"),
                    plan_id=seg.get("plan_id"),
                    shared_duct_code=str(seg.get("shared_duct_code") or ""),
                    notes=str(seg.get("notes") or ""),
                )
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except FiberError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise FiberError(
                "CABLE_CODE_CONFLICT",
                f"Cable code '{code}' already exists in site {site_id}",
                status_code=409,
                details={"site_id": site_id, "cable_code": code},
            ) from exc
        if _is_fk_violation(exc):
            raise FiberError(
                "INVALID_REFERENCE",
                "Referenced site or location does not exist",
                status_code=422,
            ) from exc
        raise

    return get_cable(conn, cable_id)


def get_cable(conn, cable_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
             FROM fiber_cables c
             LEFT JOIN sites s ON s.id = c.site_id
            WHERE c.id = ?""",
        (str(cable_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_CABLE_NOT_FOUND",
            f"Fiber cable not found: {cable_id}",
            status_code=404,
            details={"cable_id": cable_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def list_cables(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    keyword: str = "",
    fiber_mode: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    clauses, params = _scope_filter_sql(
        site_col="c.site_id",
        site_id=site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    if str(fiber_mode or "").strip():
        clauses.append("c.fiber_mode = ?")
        params.append(normalize_fiber_mode(fiber_mode))
    if str(status or "").strip():
        clauses.append("c.status = ?")
        params.append(str(status).strip().lower())
    if str(keyword or "").strip():
        pat = f"%{str(keyword).strip().lower()}%"
        clauses.append("(LOWER(c.name) LIKE ? OR LOWER(c.cable_code) LIKE ?)")
        params.extend([pat, pat])

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
              FROM fiber_cables c
              LEFT JOIN sites s ON s.id = c.site_id
              {where_sql}
             ORDER BY c.cable_code, c.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def list_cable_cores(conn, cable_id: str) -> list[dict[str, Any]]:
    get_cable(conn, cable_id)
    rows = conn.execute(
        """SELECT * FROM fiber_cores
            WHERE cable_id = ?
            ORDER BY core_no ASC""",
        (str(cable_id or "").strip(),),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def get_core(conn, core_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT fc.*, cab.site_id, cab.tenant_id, cab.cable_code, cab.name AS cable_name,
                  cab.fiber_mode, s.tenant_id AS site_tenant_id
             FROM fiber_cores fc
             JOIN fiber_cables cab ON cab.id = fc.cable_id
             LEFT JOIN sites s ON s.id = cab.site_id
            WHERE fc.id = ?""",
        (str(core_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_CORE_NOT_FOUND",
            f"Fiber core not found: {core_id}",
            status_code=404,
            details={"core_id": core_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def _check_core_ids_in_use(conn, core_ids: list[str], *, cable_id: str | None = None) -> None:
    if core_ids:
        ph = ",".join("?" for _ in core_ids)
        ep_rows = conn.execute(
            f"SELECT id FROM fiber_endpoints WHERE core_id IN ({ph})",
            tuple(core_ids),
        ).fetchall()
        ep_ids = [str(_row_to_dict(r)["id"]) for r in ep_rows]
        if ep_ids:
            eph = ",".join("?" for _ in ep_ids)
            conn_hit = conn.execute(
                f"SELECT id FROM fiber_connections WHERE src_endpoint_id IN ({eph}) OR dst_endpoint_id IN ({eph}) LIMIT 1",
                tuple(ep_ids + ep_ids),
            ).fetchone()
            if conn_hit:
                raise FiberError(
                    "FIBER_RESOURCE_IN_USE",
                    "Cannot delete cable/core while a core endpoint is connected",
                    status_code=409,
                    details={"cable_id": cable_id, "connection_id": _row_to_dict(conn_hit)["id"]},
                )
            circ_ep_hit = conn.execute(
                f"SELECT id FROM fiber_circuits WHERE endpoint_a_id IN ({eph}) OR endpoint_z_id IN ({eph}) LIMIT 1",
                tuple(ep_ids + ep_ids),
            ).fetchone()
            if circ_ep_hit:
                raise FiberError(
                    "FIBER_RESOURCE_IN_USE",
                    "Cannot delete cable/core referenced by a fiber circuit",
                    status_code=409,
                    details={"cable_id": cable_id, "circuit_id": _row_to_dict(circ_ep_hit)["id"]},
                )

    core_set = set(core_ids)
    circ_rows = conn.execute("SELECT id, core_ids_json, cable_ids_json FROM fiber_circuits").fetchall()
    for raw in circ_rows:
        circ = _row_to_dict(raw)
        if cable_id and cable_id in _parse_json_list(circ.get("cable_ids_json")):
            raise FiberError(
                "FIBER_RESOURCE_IN_USE",
                "Cannot delete cable referenced by a fiber circuit",
                status_code=409,
                details={"cable_id": cable_id, "circuit_id": circ["id"]},
            )
        if core_set and core_set.intersection(_parse_json_list(circ.get("core_ids_json"))):
            raise FiberError(
                "FIBER_RESOURCE_IN_USE",
                "Cannot delete core referenced by a fiber circuit",
                status_code=409,
                details={"cable_id": cable_id, "circuit_id": circ["id"]},
            )


def delete_cable(conn, cable_id: str) -> dict[str, Any]:
    cid = str(cable_id or "").strip()
    if _is_pg(conn):
        row = conn.execute("SELECT id, site_id FROM fiber_cables WHERE id = ? FOR UPDATE", (cid,)).fetchone()
    else:
        row = conn.execute("SELECT id, site_id FROM fiber_cables WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise FiberError("FIBER_CABLE_NOT_FOUND", f"Fiber cable not found: {cid}", status_code=404)
    site_id = str(_row_to_dict(row)["site_id"])

    try:
        core_rows = conn.execute("SELECT id FROM fiber_cores WHERE cable_id = ?", (cid,)).fetchall()
        core_ids = [str(_row_to_dict(r)["id"]) for r in core_rows]
        _check_core_ids_in_use(conn, core_ids, cable_id=cid)

        conn.execute("DELETE FROM fiber_cables WHERE id = ?", (cid,))
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"deleted": True, "cable_id": cid}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

def create_endpoint(
    conn,
    *,
    site_id: str,
    endpoint_kind: str,
    label: str = "",
    device_id: str | None = None,
    interface_id: str | None = None,
    odf_frame_id: str | None = None,
    odf_port_no: int | None = None,
    enclosure_id: str | None = None,
    enclosure_port_no: int | None = None,
    port_face: str = "none",
    channel: str = "single",
    core_id: str | None = None,
    end_side: str = "none",
    status: str = "active",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    site_id = str(site_id or "").strip()
    kind = str(endpoint_kind or "").strip().lower()
    if not site_id:
        raise FiberError("INVALID_ENDPOINT", "site_id is required", status_code=422)
    if kind not in VALID_ENDPOINT_KINDS:
        raise FiberError("INVALID_ENDPOINT_KIND", f"Invalid endpoint_kind: {endpoint_kind}", status_code=422)
    face = str(port_face or "none").strip().lower()
    if face not in VALID_PORT_FACES:
        raise FiberError("INVALID_PORT_FACE", f"Invalid port_face: {port_face}", status_code=422)
    side = str(end_side or "none").strip()
    if side.lower() == "none":
        side = "none"
    else:
        side = side.upper()
    if side not in VALID_END_SIDES:
        raise FiberError("INVALID_END_SIDE", f"Invalid end_side: {end_side}", status_code=422)
    ep_status = str(status or "active").strip().lower()
    if ep_status not in VALID_ENDPOINT_STATUSES:
        raise FiberError("INVALID_ENDPOINT_STATUS", f"Invalid endpoint status: {status}", status_code=422)

    chan = str(channel or "single").strip() or "single"
    norm_core_id = str(core_id).strip() if core_id else None
    norm_enc_id = str(enclosure_id).strip() if enclosure_id else None
    norm_dev_id = str(device_id).strip() if device_id else None
    norm_if_id = str(interface_id).strip() if interface_id else None
    norm_odf_id = str(odf_frame_id).strip() if odf_frame_id else None

    if kind == "core_end":
        if not norm_core_id or side not in ("A", "Z"):
            raise FiberError(
                "CORE_END_MISMATCH",
                "core_end endpoints require core_id and end_side in ('A', 'Z')",
                status_code=422,
            )
        get_core(conn, norm_core_id)
    elif kind == "enclosure_port" and norm_enc_id:
        get_enclosure(conn, norm_enc_id)

    tenant_id = _resolve_site_tenant(conn, site_id)
    resolved_label = str(label or "").strip()
    if not resolved_label:
        if kind == "core_end":
            resolved_label = f"{norm_core_id}:{side}"
        elif kind == "odf_port":
            resolved_label = f"{norm_odf_id or 'odf'}:{odf_port_no or 0}:{face}"
        elif kind == "enclosure_port":
            resolved_label = f"{norm_enc_id or 'enc'}:{enclosure_port_no or 0}:{face}"
        else:
            resolved_label = f"{norm_dev_id or 'dev'}:{norm_if_id or 'if'}:{chan}"

    ep_id = f"fep-{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    try:
        conn.execute(
            """INSERT INTO fiber_endpoints (
                   id, tenant_id, site_id, endpoint_kind, label,
                   device_id, interface_id, odf_frame_id, odf_port_no,
                   enclosure_id, enclosure_port_no, port_face, channel,
                   core_id, end_side, status, metadata_json, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ep_id,
                tenant_id,
                site_id,
                kind,
                resolved_label,
                norm_dev_id,
                norm_if_id,
                norm_odf_id,
                int(odf_port_no) if odf_port_no is not None else None,
                norm_enc_id,
                int(enclosure_port_no) if enclosure_port_no is not None else None,
                face,
                chan,
                norm_core_id,
                side,
                ep_status,
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise FiberError(
                "ENDPOINT_ALREADY_EXISTS",
                "An endpoint with this physical identity already exists",
                status_code=409,
                details={"endpoint_kind": kind, "site_id": site_id},
            ) from exc
        raise
    return get_endpoint(conn, ep_id)


def get_endpoint(conn, endpoint_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT ep.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id,
                  fc.cable_id, fc.core_no, fc.status AS core_status,
                  cab.cable_code, cab.name AS cable_name, cab.fiber_mode
             FROM fiber_endpoints ep
             LEFT JOIN sites s ON s.id = ep.site_id
             LEFT JOIN fiber_cores fc ON fc.id = ep.core_id
             LEFT JOIN fiber_cables cab ON cab.id = fc.cable_id
            WHERE ep.id = ?""",
        (str(endpoint_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_ENDPOINT_NOT_FOUND",
            f"Fiber endpoint not found: {endpoint_id}",
            status_code=404,
            details={"endpoint_id": endpoint_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def find_endpoint_by_interface(
    conn,
    *,
    interface_id: str,
    channel: str = "single",
) -> dict[str, Any]:
    iface = str(interface_id or "").strip()
    chan = str(channel or "single").strip() or "single"
    row = conn.execute(
        """SELECT id FROM fiber_endpoints
            WHERE endpoint_kind = 'interface_channel'
              AND interface_id = ?
              AND channel = ?
            LIMIT 1""",
        (iface, chan),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_ENDPOINT_NOT_FOUND",
            f"No fiber endpoint registered for interface {iface} (channel={chan})",
            status_code=404,
            details={"interface_id": iface, "channel": chan},
        )
    return get_endpoint(conn, str(_row_to_dict(row)["id"]))


def list_endpoints(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    endpoint_kind: str = "",
) -> list[dict[str, Any]]:
    clauses, params = _scope_filter_sql(
        site_col="ep.site_id",
        site_id=site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    if str(endpoint_kind or "").strip():
        clauses.append("ep.endpoint_kind = ?")
        params.append(str(endpoint_kind).strip().lower())
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""SELECT ep.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id,
                   fc.cable_id, fc.core_no, fc.status AS core_status,
                   cab.cable_code, cab.name AS cable_name, cab.fiber_mode
              FROM fiber_endpoints ep
              LEFT JOIN sites s ON s.id = ep.site_id
              LEFT JOIN fiber_cores fc ON fc.id = ep.core_id
              LEFT JOIN fiber_cables cab ON cab.id = fc.cable_id
              {where_sql}
             ORDER BY ep.created_at, ep.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def delete_endpoint(conn, endpoint_id: str) -> dict[str, Any]:
    ep_id = str(endpoint_id or "").strip()
    if _is_pg(conn):
        row = conn.execute("SELECT id, site_id FROM fiber_endpoints WHERE id = ? FOR UPDATE", (ep_id,)).fetchone()
    else:
        row = conn.execute("SELECT id, site_id FROM fiber_endpoints WHERE id = ?", (ep_id,)).fetchone()
    if not row:
        raise FiberError("FIBER_ENDPOINT_NOT_FOUND", f"Fiber endpoint not found: {ep_id}", status_code=404)
    site_id = str(_row_to_dict(row)["site_id"])

    try:
        conn_hit = conn.execute(
            "SELECT id FROM fiber_connections WHERE src_endpoint_id = ? OR dst_endpoint_id = ? LIMIT 1",
            (ep_id, ep_id),
        ).fetchone()
        if conn_hit:
            raise FiberError(
                "FIBER_RESOURCE_IN_USE",
                "Cannot delete endpoint while it has active fiber connections",
                status_code=409,
                details={"endpoint_id": ep_id, "connection_id": _row_to_dict(conn_hit)["id"]},
            )
        circ_hit = conn.execute(
            "SELECT id FROM fiber_circuits WHERE endpoint_a_id = ? OR endpoint_z_id = ? LIMIT 1",
            (ep_id, ep_id),
        ).fetchone()
        if circ_hit:
            raise FiberError(
                "FIBER_RESOURCE_IN_USE",
                "Cannot delete endpoint referenced by a fiber circuit",
                status_code=409,
                details={"endpoint_id": ep_id, "circuit_id": _row_to_dict(circ_hit)["id"]},
            )

        conn.execute("DELETE FROM fiber_endpoints WHERE id = ?", (ep_id,))
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"deleted": True, "endpoint_id": ep_id}


# ---------------------------------------------------------------------------
# Connections (with atomic PG locking & exclusive endpoint occupancy guard)
# ---------------------------------------------------------------------------

def _slot_connection_types(connection_type: str) -> tuple[str, ...]:
    """Partition connections into internal pass-through vs external termination slots."""
    if connection_type == "pass_through":
        return ("pass_through",)
    return ("patch", "splice", "breakout")


def _sync_core_status_for_endpoints(conn, core_ids: set[str]) -> None:
    now = _utc_now()
    for core_id in sorted(core_ids):
        core_row = conn.execute("SELECT id, status FROM fiber_cores WHERE id = ?", (core_id,)).fetchone()
        if not core_row:
            continue
        cur_status = str(_row_to_dict(core_row).get("status") or "free")
        if cur_status in ("fault", "reserved"):
            continue
        active_conn = conn.execute(
            """SELECT c.id
                 FROM fiber_connections c
                 JOIN fiber_endpoints ep ON ep.id IN (c.src_endpoint_id, c.dst_endpoint_id)
                WHERE ep.core_id = ? AND c.connection_type <> 'pass_through'
                LIMIT 1""",
            (core_id,),
        ).fetchone()
        new_status = "in_use" if active_conn else "free"
        if new_status != cur_status:
            conn.execute(
                "UPDATE fiber_cores SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, core_id),
            )


def create_connection(
    conn,
    *,
    src_endpoint_id: str,
    dst_endpoint_id: str,
    connection_type: str = "patch",
    site_id: str | None = None,
    is_exclusive: int | bool = 1,
    attenuation_db: float | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    src_id = str(src_endpoint_id or "").strip()
    dst_id = str(dst_endpoint_id or "").strip()
    ctype = str(connection_type or "patch").strip().lower()
    if ctype not in VALID_CONNECTION_TYPES:
        raise FiberError("INVALID_CONNECTION_TYPE", f"Invalid connection_type: {connection_type}", status_code=422)
    if not src_id or not dst_id:
        raise FiberError("INVALID_CONNECTION", "src_endpoint_id and dst_endpoint_id are required", status_code=422)
    if src_id == dst_id:
        raise FiberError("SELF_CONNECTION_FORBIDDEN", "Cannot connect an endpoint to itself", status_code=422)
    excl = 1 if int(bool(is_exclusive)) else 0

    lock_ids = sorted({src_id, dst_id})
    lock_sql = (
        "SELECT id, site_id, tenant_id, endpoint_kind, core_id, status FROM fiber_endpoints "
        "WHERE id IN (?, ?) ORDER BY id"
    )
    if _is_pg(conn):
        lock_sql += " FOR UPDATE"

    try:
        ep_rows = conn.execute(lock_sql, tuple(lock_ids)).fetchall()
        eps = {str(_row_to_dict(r)["id"]): _row_to_dict(r) for r in ep_rows}
        if src_id not in eps:
            raise FiberError("FIBER_ENDPOINT_NOT_FOUND", f"Source endpoint not found: {src_id}", status_code=404)
        if dst_id not in eps:
            raise FiberError("FIBER_ENDPOINT_NOT_FOUND", f"Destination endpoint not found: {dst_id}", status_code=404)

        src_ep = eps[src_id]
        dst_ep = eps[dst_id]
        resolved_site_id = str(site_id or src_ep["site_id"]).strip()
        tenant_id = _resolve_site_tenant(conn, resolved_site_id)

        slot_types = _slot_connection_types(ctype)
        tph = ",".join("?" for _ in slot_types)
        existing_sql = (
            f"SELECT id, connection_type, src_endpoint_id, dst_endpoint_id, is_exclusive "
            f"FROM fiber_connections "
            f"WHERE (src_endpoint_id IN (?, ?) OR dst_endpoint_id IN (?, ?)) "
            f"AND connection_type IN ({tph})"
        )
        if _is_pg(conn):
            existing_sql += " FOR UPDATE"
        existing_rows = conn.execute(
            existing_sql,
            (src_id, dst_id, src_id, dst_id, *slot_types),
        ).fetchall()

        for raw in existing_rows:
            ex = _row_to_dict(raw)
            ex_src = str(ex["src_endpoint_id"])
            ex_dst = str(ex["dst_endpoint_id"])
            if {ex_src, ex_dst} == {src_id, dst_id} and str(ex["connection_type"]) == ctype:
                raise FiberError(
                    "CONNECTION_ALREADY_EXISTS",
                    "This connection already exists between the two endpoints",
                    status_code=409,
                    details={"connection_id": ex["id"]},
                )
            if excl == 1 or int(ex.get("is_exclusive") or 0) == 1:
                occupied_id = src_id if src_id in (ex_src, ex_dst) else dst_id
                raise FiberError(
                    "ENDPOINT_OCCUPIED",
                    f"Endpoint {occupied_id} is already occupied by an exclusive connection",
                    status_code=409,
                    details={
                        "endpoint_id": occupied_id,
                        "existing_connection_id": ex["id"],
                        "connection_type": ex["connection_type"],
                    },
                )

        conn_id = f"fcon-{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        conn.execute(
            """INSERT INTO fiber_connections (
                   id, tenant_id, site_id, connection_type,
                   src_endpoint_id, dst_endpoint_id, is_exclusive,
                   attenuation_db, metadata_json, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                conn_id,
                tenant_id,
                resolved_site_id,
                ctype,
                src_id,
                dst_id,
                excl,
                float(attenuation_db) if attenuation_db is not None else None,
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
            ),
        )
        core_ids = {
            str(ep["core_id"])
            for ep in (src_ep, dst_ep)
            if ep.get("core_id") and ctype != "pass_through"
        }
        if core_ids:
            _sync_core_status_for_endpoints(conn, core_ids)
        _bump_graph_revision(conn, site_ids=[resolved_site_id, src_ep["site_id"], dst_ep["site_id"]])
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return get_connection(conn, conn_id)


def get_connection(conn, connection_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
             FROM fiber_connections c
             LEFT JOIN sites s ON s.id = c.site_id
            WHERE c.id = ?""",
        (str(connection_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_CONNECTION_NOT_FOUND",
            f"Fiber connection not found: {connection_id}",
            status_code=404,
            details={"connection_id": connection_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def list_connections(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    clauses, params = _scope_filter_sql(
        site_col="c.site_id",
        site_id=site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
              FROM fiber_connections c
              LEFT JOIN sites s ON s.id = c.site_id
              {where_sql}
             ORDER BY c.created_at, c.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def delete_connection(conn, connection_id: str) -> dict[str, Any]:
    cid = str(connection_id or "").strip()
    sql = "SELECT id, site_id, src_endpoint_id, dst_endpoint_id FROM fiber_connections WHERE id = ?"
    if _is_pg(conn):
        sql += " FOR UPDATE"
    row = conn.execute(sql, (cid,)).fetchone()
    if not row:
        raise FiberError("FIBER_CONNECTION_NOT_FOUND", f"Fiber connection not found: {cid}", status_code=404)
    item = _row_to_dict(row)
    ep_rows = conn.execute(
        "SELECT id, site_id, core_id FROM fiber_endpoints WHERE id IN (?, ?)",
        (item["src_endpoint_id"], item["dst_endpoint_id"]),
    ).fetchall()
    core_ids = {str(_row_to_dict(r)["core_id"]) for r in ep_rows if _row_to_dict(r).get("core_id")}
    site_ids = [item["site_id"]] + [str(_row_to_dict(r)["site_id"]) for r in ep_rows]

    conn.execute("DELETE FROM fiber_connections WHERE id = ?", (cid,))
    if core_ids:
        _sync_core_status_for_endpoints(conn, core_ids)
    _bump_graph_revision(conn, site_ids=site_ids)
    conn.commit()
    return {"deleted": True, "connection_id": cid}


# ---------------------------------------------------------------------------
# Route segments, Circuits, Measurements
# ---------------------------------------------------------------------------

def _insert_route_segment(
    conn,
    *,
    cable_id: str,
    seq_no: int,
    segment_kind: str = "conduit",
    location_id: str | None = None,
    plan_id: str | None = None,
    shared_duct_code: str = "",
    notes: str = "",
) -> dict[str, Any]:
    skind = str(segment_kind or "conduit").strip().lower()
    if skind not in VALID_SEGMENT_KINDS:
        raise FiberError("INVALID_SEGMENT_KIND", f"Invalid segment_kind: {segment_kind}", status_code=422)
    if int(seq_no) <= 0:
        raise FiberError("INVALID_SEQ_NO", "seq_no must be > 0", status_code=422)
    seg_id = f"fseg-{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    conn.execute(
        """INSERT INTO fiber_route_segments (
               id, cable_id, seq_no, segment_kind, location_id, plan_id,
               shared_duct_code, notes, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            seg_id,
            cable_id,
            int(seq_no),
            skind,
            str(location_id).strip() if location_id else None,
            str(plan_id).strip() if plan_id else None,
            str(shared_duct_code or "").strip(),
            str(notes or "").strip(),
            now,
        ),
    )
    return _row_to_dict(conn.execute("SELECT * FROM fiber_route_segments WHERE id = ?", (seg_id,)).fetchone())


def add_route_segment(
    conn,
    *,
    cable_id: str,
    seq_no: int,
    segment_kind: str = "conduit",
    location_id: str | None = None,
    plan_id: str | None = None,
    shared_duct_code: str = "",
    notes: str = "",
) -> dict[str, Any]:
    cable = get_cable(conn, cable_id)
    try:
        seg = _insert_route_segment(
            conn,
            cable_id=cable["id"],
            seq_no=seq_no,
            segment_kind=segment_kind,
            location_id=location_id,
            plan_id=plan_id,
            shared_duct_code=shared_duct_code,
            notes=notes,
        )
        _bump_graph_revision(conn, site_ids=[cable["site_id"]])
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise FiberError(
                "ROUTE_SEGMENT_CONFLICT",
                f"seq_no {seq_no} already exists on cable {cable_id}",
                status_code=409,
            ) from exc
        raise
    return seg


def list_route_segments(conn, cable_id: str) -> list[dict[str, Any]]:
    get_cable(conn, cable_id)
    rows = conn.execute(
        "SELECT * FROM fiber_route_segments WHERE cable_id = ? ORDER BY seq_no ASC",
        (str(cable_id or "").strip(),),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def create_circuit(
    conn,
    *,
    site_id: str,
    name: str,
    circuit_code: str = "",
    role: str = "standalone",
    status: str = "active",
    endpoint_a_id: str | None = None,
    endpoint_z_id: str | None = None,
    core_ids: list[str] | None = None,
    cable_ids: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    site_id = str(site_id or "").strip()
    name = str(name or "").strip()
    if not site_id or not name:
        raise FiberError("INVALID_CIRCUIT", "site_id and name are required", status_code=422)
    crole = str(role or "standalone").strip().lower()
    if crole not in VALID_CIRCUIT_ROLES:
        raise FiberError("INVALID_CIRCUIT_ROLE", f"Invalid circuit role: {role}", status_code=422)
    cstatus = str(status or "active").strip().lower()
    if cstatus not in VALID_CIRCUIT_STATUSES:
        raise FiberError("INVALID_CIRCUIT_STATUS", f"Invalid circuit status: {status}", status_code=422)

    if endpoint_a_id:
        get_endpoint(conn, endpoint_a_id)
    if endpoint_z_id:
        get_endpoint(conn, endpoint_z_id)

    tenant_id = _resolve_site_tenant(conn, site_id)
    circuit_id = f"fcir-{uuid.uuid4().hex[:12]}"
    code = str(circuit_code or "").strip() or f"CIR-{uuid.uuid4().hex[:8].upper()}"
    now = _utc_now()
    try:
        conn.execute(
            """INSERT INTO fiber_circuits (
                   id, tenant_id, site_id, circuit_code, name, role, status,
                   endpoint_a_id, endpoint_z_id, core_ids_json, cable_ids_json,
                   metadata_json, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                circuit_id,
                tenant_id,
                site_id,
                code,
                name,
                crole,
                cstatus,
                str(endpoint_a_id).strip() if endpoint_a_id else None,
                str(endpoint_z_id).strip() if endpoint_z_id else None,
                json.dumps([str(c).strip() for c in (core_ids or []) if str(c).strip()]),
                json.dumps([str(c).strip() for c in (cable_ids or []) if str(c).strip()]),
                json.dumps(metadata or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        _bump_graph_revision(conn, site_ids=[site_id])
        conn.commit()
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise FiberError(
                "CIRCUIT_CODE_CONFLICT",
                f"Circuit code '{code}' already exists in site {site_id}",
                status_code=409,
                details={"site_id": site_id, "circuit_code": code},
            ) from exc
        raise
    return get_circuit(conn, circuit_id)


def get_circuit(conn, circuit_id: str) -> dict[str, Any]:
    row = conn.execute(
        """SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
             FROM fiber_circuits c
             LEFT JOIN sites s ON s.id = c.site_id
            WHERE c.id = ?""",
        (str(circuit_id or "").strip(),),
    ).fetchone()
    if not row:
        raise FiberError(
            "FIBER_CIRCUIT_NOT_FOUND",
            f"Fiber circuit not found: {circuit_id}",
            status_code=404,
            details={"circuit_id": circuit_id},
        )
    return _enrich_metadata(_row_to_dict(row))


def list_circuits(
    conn,
    *,
    site_id: str | None = None,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    clauses, params = _scope_filter_sql(
        site_col="c.site_id",
        site_id=site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""SELECT c.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
              FROM fiber_circuits c
              LEFT JOIN sites s ON s.id = c.site_id
              {where_sql}
             ORDER BY c.circuit_code, c.id""",
        tuple(params),
    ).fetchall()
    return [_enrich_metadata(_row_to_dict(r)) for r in rows]


def delete_circuit(conn, circuit_id: str) -> dict[str, Any]:
    cid = str(circuit_id or "").strip()
    row = conn.execute("SELECT id, site_id FROM fiber_circuits WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise FiberError("FIBER_CIRCUIT_NOT_FOUND", f"Fiber circuit not found: {cid}", status_code=404)
    site_id = str(_row_to_dict(row)["site_id"])
    conn.execute("DELETE FROM fiber_circuits WHERE id = ?", (cid,))
    _bump_graph_revision(conn, site_ids=[site_id])
    conn.commit()
    return {"deleted": True, "circuit_id": cid}


def record_measurement(
    conn,
    *,
    target_type: str,
    target_id: str,
    loss_db: float,
    direction: str = "A_to_Z",
    wavelength_nm: int | None = 1310,
    unit: str = "dB",
    source: str = "otdr",
    site_id: str | None = None,
    tenant_id: str = "tenant-default",
) -> dict[str, Any]:
    ttype = str(target_type or "").strip().lower()
    if ttype not in VALID_MEASUREMENT_TARGETS:
        raise FiberError("INVALID_MEASUREMENT_TARGET", f"Invalid target_type: {target_type}", status_code=422)
    mdir = str(direction or "A_to_Z").strip()
    if mdir not in VALID_MEASUREMENT_DIRECTIONS:
        raise FiberError("INVALID_MEASUREMENT_DIRECTION", f"Invalid direction: {direction}", status_code=422)
    tid = str(target_id or "").strip()
    if not tid:
        raise FiberError("INVALID_MEASUREMENT", "target_id is required", status_code=422)
    mid = f"fmea-{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    conn.execute(
        """INSERT INTO fiber_measurements (
               id, tenant_id, site_id, target_type, target_id,
               direction, wavelength_nm, loss_db, unit, source, measured_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            mid,
            str(tenant_id or "tenant-default"),
            str(site_id).strip() if site_id else None,
            ttype,
            tid,
            mdir,
            int(wavelength_nm) if wavelength_nm is not None else None,
            float(loss_db),
            str(unit or "dB"),
            str(source or "otdr"),
            now,
        ),
    )
    conn.commit()
    return _row_to_dict(conn.execute("SELECT * FROM fiber_measurements WHERE id = ?", (mid,)).fetchone())


# ---------------------------------------------------------------------------
# Bounded Bidirectional Optical Path Tracing
# ---------------------------------------------------------------------------

def _public_node_view(ep: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": ep["id"],
        "endpoint_kind": ep["endpoint_kind"],
        "label": ep.get("label") or "",
        "site_id": ep.get("site_id") or "",
        "device_id": ep.get("device_id"),
        "interface_id": ep.get("interface_id"),
        "odf_frame_id": ep.get("odf_frame_id"),
        "odf_port_no": ep.get("odf_port_no"),
        "enclosure_id": ep.get("enclosure_id"),
        "enclosure_port_no": ep.get("enclosure_port_no"),
        "port_face": ep.get("port_face") or "none",
        "channel": ep.get("channel") or "single",
        "core_id": ep.get("core_id"),
        "core_no": ep.get("core_no"),
        "cable_id": ep.get("cable_id"),
        "cable_code": ep.get("cable_code"),
        "fiber_mode": ep.get("fiber_mode"),
        "end_side": ep.get("end_side") or "none",
        "status": ep.get("status") or "active",
    }


def _missing_termination_break(ep: dict[str, Any], *, reason: str = "missing_termination") -> dict[str, Any]:
    return {
        "endpoint_id": ep["id"],
        "endpoint_kind": ep["endpoint_kind"],
        "label": ep.get("label") or "",
        "site_id": ep.get("site_id") or "",
        "reason": reason,
    }


def _adjacent_edges(
    conn,
    ep: dict[str, Any],
    *,
    direction: str,
) -> list[dict[str, Any]]:
    """Return sorted physical edges adjacent to ``ep`` (connections + physical core)."""
    ep_id = ep["id"]
    candidates: list[dict[str, Any]] = []

    conn_rows = conn.execute(
        """SELECT c.*, s.tenant_id AS site_tenant_id
             FROM fiber_connections c
             LEFT JOIN sites s ON s.id = c.site_id
            WHERE c.src_endpoint_id = ? OR c.dst_endpoint_id = ?
            ORDER BY c.connection_type, c.id""",
        (ep_id, ep_id),
    ).fetchall()
    for raw in conn_rows:
        c = _row_to_dict(raw)
        neighbor_id = c["dst_endpoint_id"] if c["src_endpoint_id"] == ep_id else c["src_endpoint_id"]
        candidates.append(
            {
                "edge_key": f"conn:{c['id']}",
                "edge_id": c["id"],
                "edge_type": c["connection_type"],
                "from_endpoint_id": ep_id,
                "to_endpoint_id": neighbor_id,
                "direction": direction,
                "attenuation_db": c.get("attenuation_db"),
                "is_exclusive": int(c.get("is_exclusive") or 0),
                "connection_id": c["id"],
                "connection_site_id": c["site_id"],
                "connection_tenant_id": c.get("site_tenant_id") or c.get("tenant_id") or "tenant-default",
                "core_id": None,
                "core_no": None,
                "cable_id": None,
                "cable_code": None,
            }
        )

    if ep.get("endpoint_kind") == "core_end" and ep.get("core_id") and ep.get("end_side") in ("A", "Z"):
        peer_side = "Z" if ep["end_side"] == "A" else "A"
        peer_row = conn.execute(
            """SELECT id FROM fiber_endpoints
                WHERE endpoint_kind = 'core_end' AND core_id = ? AND end_side = ?
                LIMIT 1""",
            (ep["core_id"], peer_side),
        ).fetchone()
        if peer_row:
            peer_id = str(_row_to_dict(peer_row)["id"])
            core_dir = "A_to_Z" if ep["end_side"] == "A" else "Z_to_A"
            candidates.append(
                {
                    "edge_key": f"core:{ep['core_id']}",
                    "edge_id": f"core:{ep['core_id']}",
                    "edge_type": "core",
                    "from_endpoint_id": ep_id,
                    "to_endpoint_id": peer_id,
                    "direction": direction,
                    "core_direction": core_dir,
                    "attenuation_db": None,
                    "is_exclusive": 1,
                    "connection_id": None,
                    "connection_site_id": None,
                    "connection_tenant_id": None,
                    "core_id": ep["core_id"],
                    "core_no": ep.get("core_no"),
                    "cable_id": ep.get("cable_id"),
                    "cable_code": ep.get("cable_code"),
                    "core_status": ep.get("core_status"),
                }
            )

    candidates.sort(key=lambda item: (str(item["edge_type"]), str(item["edge_id"])))
    return candidates


def _collect_path_evidence(
    conn,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    *,
    allowed_site_ids: tuple[str, ...] | None,
    tenant_id: str | None,
) -> dict[str, Any]:
    losses = [float(e["attenuation_db"]) for e in edges if e.get("attenuation_db") is not None]
    total_attenuation_db = round(sum(losses), 4) if losses else None

    target_clauses: list[str] = []
    target_params: list[Any] = []
    core_ids = sorted({str(e["core_id"]) for e in edges if e.get("core_id")})
    cable_ids = sorted({str(e["cable_id"]) for e in edges if e.get("cable_id")})
    conn_ids = sorted({str(e["connection_id"]) for e in edges if e.get("connection_id")})
    ep_ids = sorted({str(n["id"]) for n in nodes})
    for ttype, ids in (
        ("core", core_ids),
        ("cable", cable_ids),
        ("connection", conn_ids),
        ("endpoint", ep_ids),
    ):
        if ids:
            ph = ",".join("?" for _ in ids)
            target_clauses.append(f"(target_type = ? AND target_id IN ({ph}))")
            target_params.extend([ttype, *ids])

    measurements: list[dict[str, Any]] = []
    if target_clauses:
        sql = (
            "SELECT * FROM fiber_measurements WHERE ("
            + " OR ".join(target_clauses)
            + ")"
        )
        params = list(target_params)
        if tenant_id is not None:
            sql += " AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?"
            params.append(tenant_id)
        if allowed_site_ids is not None:
            if not allowed_site_ids:
                sql += " AND 1 = 0"
            else:
                ph = ",".join("?" for _ in allowed_site_ids)
                sql += f" AND (site_id IS NULL OR site_id = '' OR site_id IN ({ph}))"
                params.extend(allowed_site_ids)
        sql += " ORDER BY measured_at DESC"
        measurements = [_row_to_dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    measured_loss_db = float(measurements[0]["loss_db"]) if measurements else None
    faulted_cores = [
        {"core_id": e["core_id"], "core_no": e.get("core_no"), "status": e.get("core_status")}
        for e in edges
        if e.get("edge_type") == "core" and e.get("core_status") == "fault"
    ]
    return {
        "hop_count": len(edges),
        "total_attenuation_db": total_attenuation_db,
        "measured_loss_db": measured_loss_db,
        "measurements": measurements,
        "faulted_cores": faulted_cores,
    }


def trace_optical_path(
    conn,
    start_endpoint_id: str | None = None,
    interface_id: str | None = None,
    channel: str = "single",
    direction: str = "forward",
    max_depth: int = 32,
    max_paths: int = 8,
    allowed_site_ids: tuple[str, ...] | None = None,
    tenant_id: str | None = None,
    include_scope_diagnostics: bool = False,
) -> dict[str, Any]:
    """Perform a bounded bidirectional physical optical path trace with fail-closed scope truncation."""
    norm_dir = str(direction or "forward").strip().lower()
    if norm_dir not in ("forward", "reverse"):
        raise FiberError("INVALID_DIRECTION", "direction must be 'forward' or 'reverse'", status_code=422)

    bounded_depth = max(1, min(128, int(max_depth or 32)))
    bounded_paths = max(1, min(64, int(max_paths or 8)))

    if start_endpoint_id:
        start_ep = get_endpoint(conn, start_endpoint_id)
    elif interface_id:
        start_ep = find_endpoint_by_interface(conn, interface_id=interface_id, channel=channel)
    else:
        raise FiberError("INVALID_TRACE_START", "start_endpoint_id or interface_id is required", status_code=422)

    if not _is_endpoint_in_scope(start_ep, allowed_site_ids=allowed_site_ids, tenant_id=tenant_id):
        raise FiberError(
            "RESOURCE_SCOPE_DENIED",
            "Insufficient permission for start endpoint site scope",
            status_code=403,
            details={"endpoint_id": start_ep["id"]},
        )

    ep_cache: dict[str, dict[str, Any]] = {start_ep["id"]: start_ep}

    def _load_ep(ep_id: str) -> dict[str, Any]:
        if ep_id not in ep_cache:
            ep_cache[ep_id] = get_endpoint(conn, ep_id)
        return ep_cache[ep_id]

    collected_paths: list[dict[str, Any]] = []
    truncated_by_limit = False

    def _dfs(
        curr_ep: dict[str, Any],
        path_nodes: list[dict[str, Any]],
        path_edges: list[dict[str, Any]],
        visited_node_ids: set[str],
        visited_edge_keys: set[str],
    ) -> None:
        nonlocal truncated_by_limit
        if len(collected_paths) >= bounded_paths:
            truncated_by_limit = True
            return

        # Reached a peer interface_channel after traversing >= 1 hop -> complete path.
        if path_edges and curr_ep["endpoint_kind"] == "interface_channel":
            collected_paths.append(
                {
                    "status": "complete",
                    "nodes": list(path_nodes),
                    "edges": list(path_edges),
                    "break_point": None,
                }
            )
            return

        all_adj = _adjacent_edges(conn, curr_ep, direction=norm_dir)
        unvisited_adj = [e for e in all_adj if e["edge_key"] not in visited_edge_keys]

        if not unvisited_adj:
            collected_paths.append(
                {
                    "status": "incomplete",
                    "nodes": list(path_nodes),
                    "edges": list(path_edges),
                    "break_point": _missing_termination_break(curr_ep, reason="missing_termination"),
                }
            )
            return

        if len(path_edges) >= bounded_depth:
            collected_paths.append(
                {
                    "status": "incomplete",
                    "nodes": list(path_nodes),
                    "edges": list(path_edges),
                    "break_point": _missing_termination_break(curr_ep, reason="max_depth_exceeded"),
                }
            )
            return

        # Pre-check scope boundary on outgoing edges BEFORE revealing branch counts.
        in_scope_adj: list[tuple[dict[str, Any], dict[str, Any]]] = []
        blocked_adj: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for edge in unvisited_adj:
            next_ep = _load_ep(edge["to_endpoint_id"])
            edge_conn_in_scope = True
            if edge.get("connection_id"):
                if tenant_id is not None and str(edge.get("connection_tenant_id") or "tenant-default") != str(tenant_id):
                    edge_conn_in_scope = False
            if edge_conn_in_scope and _is_endpoint_in_scope(
                next_ep, allowed_site_ids=allowed_site_ids, tenant_id=tenant_id
            ):
                in_scope_adj.append((edge, next_ep))
            else:
                blocked_adj.append((edge, next_ep))

        if blocked_adj:
            if not include_scope_diagnostics:
                # CRITICAL SECURITY RULE: stop immediately matching missing-termination shape
                # without leaking unauthorized site/endpoint IDs or hidden branch counts.
                collected_paths.append(
                    {
                        "status": "incomplete",
                        "nodes": list(path_nodes),
                        "edges": list(path_edges),
                        "break_point": _missing_termination_break(curr_ep, reason="missing_termination"),
                    }
                )
                return
            first_blocked_ep = blocked_adj[0][1]
            bp = _missing_termination_break(curr_ep, reason="scope_boundary")
            bp["blocked_site_id"] = first_blocked_ep["site_id"]
            bp["blocked_endpoint_id"] = first_blocked_ep["id"]
            bp["hidden_branch_count"] = len(blocked_adj)
            if not in_scope_adj:
                collected_paths.append(
                    {
                        "status": "incomplete",
                        "nodes": list(path_nodes),
                        "edges": list(path_edges),
                        "break_point": bp,
                    }
                )
                return

        for edge, next_ep in in_scope_adj:
            if len(collected_paths) >= bounded_paths:
                truncated_by_limit = True
                break
            next_id = next_ep["id"]
            if next_id in visited_node_ids:
                bp = _missing_termination_break(next_ep, reason="loop_detected")
                collected_paths.append(
                    {
                        "status": "loop_detected",
                        "nodes": list(path_nodes) + [_public_node_view(next_ep)],
                        "edges": list(path_edges) + [{k: v for k, v in edge.items() if not k.startswith("connection_")}],
                        "break_point": bp,
                    }
                )
                continue

            clean_edge = {
                k: v
                for k, v in edge.items()
                if k not in ("edge_key", "connection_site_id", "connection_tenant_id")
            }
            _dfs(
                next_ep,
                path_nodes + [_public_node_view(next_ep)],
                path_edges + [clean_edge],
                visited_node_ids | {next_id},
                visited_edge_keys | {edge["edge_key"]},
            )

    _dfs(
        start_ep,
        [_public_node_view(start_ep)],
        [],
        {start_ep["id"]},
        set(),
    )

    if any(p["status"] == "loop_detected" for p in collected_paths):
        overall_status = "loop_detected"
        primary = next(p for p in collected_paths if p["status"] == "loop_detected")
    elif len(collected_paths) > 1 or truncated_by_limit:
        overall_status = "ambiguous"
        primary = next((p for p in collected_paths if p["status"] == "complete"), collected_paths[0])
    elif len(collected_paths) == 1 and collected_paths[0]["status"] == "complete":
        overall_status = "complete"
        primary = collected_paths[0]
    else:
        overall_status = "incomplete"
        primary = collected_paths[0]

    evidence = _collect_path_evidence(
        conn,
        primary["nodes"],
        primary["edges"],
        allowed_site_ids=allowed_site_ids,
        tenant_id=tenant_id,
    )
    graph_rev = get_graph_revision(conn, allowed_site_ids=allowed_site_ids)

    return {
        "status": overall_status,
        "start_endpoint_id": start_ep["id"],
        "direction": norm_dir,
        "nodes": primary["nodes"],
        "edges": primary["edges"],
        "break_point": primary["break_point"],
        "paths": collected_paths,
        "evidence": evidence,
        "graph_revision": graph_rev,
    }


# ---------------------------------------------------------------------------
# Circuit Impact & Non-Mutating LLDP Mismatch Summary
# ---------------------------------------------------------------------------

def get_circuit_impact(
    conn,
    circuit_id: str,
    *,
    allowed_site_ids: tuple[str, ...] | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Compute physical path, shared-duct blast radius, co-routed circuits, and SPOF risks."""
    circuit = get_circuit(conn, circuit_id)
    if not _is_endpoint_in_scope(circuit, allowed_site_ids=allowed_site_ids, tenant_id=tenant_id):
        raise FiberError(
            "RESOURCE_SCOPE_DENIED",
            "Insufficient permission for fiber circuit site scope",
            status_code=403,
            details={"circuit_id": circuit_id},
        )

    trace_result: dict[str, Any] | None = None
    traced_cable_ids: set[str] = set()
    traced_core_ids: set[str] = set()
    if circuit.get("endpoint_a_id"):
        a_ep = get_endpoint(conn, circuit["endpoint_a_id"])
        if _is_endpoint_in_scope(a_ep, allowed_site_ids=allowed_site_ids, tenant_id=tenant_id):
            trace_result = trace_optical_path(
                conn,
                start_endpoint_id=a_ep["id"],
                allowed_site_ids=allowed_site_ids,
                tenant_id=tenant_id,
                include_scope_diagnostics=False,
            )
            for edge in trace_result["edges"]:
                if edge.get("cable_id"):
                    traced_cable_ids.add(str(edge["cable_id"]))
                if edge.get("core_id"):
                    traced_core_ids.add(str(edge["core_id"]))

    affected_cable_ids = sorted(set(circuit.get("cable_ids") or []) | traced_cable_ids)
    affected_core_ids = sorted(set(circuit.get("core_ids") or []) | traced_core_ids)

    shared_ducts: list[str] = []
    co_routed_cables: list[dict[str, Any]] = []
    if affected_cable_ids:
        ph = ",".join("?" for _ in affected_cable_ids)
        duct_rows = conn.execute(
            f"""SELECT DISTINCT shared_duct_code
                  FROM fiber_route_segments
                 WHERE cable_id IN ({ph})
                   AND shared_duct_code IS NOT NULL
                   AND TRIM(shared_duct_code) <> ''""",
            tuple(affected_cable_ids),
        ).fetchall()
        shared_ducts = sorted({str(_row_to_dict(r)["shared_duct_code"]) for r in duct_rows})

    if shared_ducts:
        dph = ",".join("?" for _ in shared_ducts)
        c_clauses, c_params = _scope_filter_sql(
            site_col="cab.site_id",
            tenant_col="COALESCE(NULLIF(s.tenant_id, ''), 'tenant-default')",
            tenant_id=tenant_id,
            allowed_site_ids=allowed_site_ids,
        )
        scope_sql = f" AND {' AND '.join(c_clauses)}" if c_clauses else ""
        cab_rows = conn.execute(
            f"""SELECT DISTINCT cab.id, cab.cable_code, cab.name, cab.site_id, seg.shared_duct_code
                  FROM fiber_route_segments seg
                  JOIN fiber_cables cab ON cab.id = seg.cable_id
                  LEFT JOIN sites s ON s.id = cab.site_id
                 WHERE seg.shared_duct_code IN ({dph})
                   {scope_sql}""",
            tuple(shared_ducts + c_params),
        ).fetchall()
        affected_set = set(affected_cable_ids)
        co_routed_cables = [
            _row_to_dict(r) for r in cab_rows if str(_row_to_dict(r)["id"]) not in affected_set
        ]

    related_cable_ids = set(affected_cable_ids) | {str(c["id"]) for c in co_routed_cables}
    co_routed_circuits: list[dict[str, Any]] = []
    spof_risks: list[dict[str, Any]] = []
    other_circuits = list_circuits(conn, tenant_id=tenant_id, allowed_site_ids=allowed_site_ids)
    for other in other_circuits:
        if other["id"] == circuit["id"]:
            continue
        other_cables = set(other.get("cable_ids") or [])
        other_cores = set(other.get("core_ids") or [])
        overlap_cables = sorted(other_cables & related_cable_ids)
        overlap_cores = sorted(other_cores & set(affected_core_ids))
        if overlap_cables or overlap_cores:
            co_routed_circuits.append(
                {
                    "circuit_id": other["id"],
                    "circuit_code": other["circuit_code"],
                    "name": other["name"],
                    "role": other["role"],
                    "overlap_cable_ids": overlap_cables,
                    "overlap_core_ids": overlap_cores,
                }
            )
            if {circuit["role"], other["role"]} == {"primary", "backup"}:
                spof_risks.append(
                    {
                        "risk_type": "primary_backup_shared_fate",
                        "peer_circuit_id": other["id"],
                        "shared_cable_ids": overlap_cables,
                        "shared_duct_codes": shared_ducts,
                    }
                )

    return {
        "circuit": circuit,
        "trace": trace_result,
        "affected_cable_ids": affected_cable_ids,
        "affected_core_ids": affected_core_ids,
        "shared_duct_codes": shared_ducts,
        "co_routed_cables": co_routed_cables,
        "co_routed_circuits": co_routed_circuits,
        "spof_risks": spof_risks,
        "graph_revision": get_graph_revision(conn, allowed_site_ids=allowed_site_ids),
    }


def summarize_lldp_fiber_mismatches(
    conn,
    *,
    site_id: str | None = None,
    interface_id: str | None = None,
    start_endpoint_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Read-only comparison between physical optical trace and observed LLDP/interface state."""
    if start_endpoint_id:
        endpoints = [get_endpoint(conn, start_endpoint_id)]
    elif interface_id:
        endpoints = [find_endpoint_by_interface(conn, interface_id=interface_id)]
    else:
        endpoints = list_endpoints(
            conn,
            site_id=site_id,
            tenant_id=tenant_id,
            allowed_site_ids=allowed_site_ids,
            endpoint_kind="interface_channel",
        )

    mismatches: list[dict[str, Any]] = []
    checked = 0
    for ep in endpoints:
        if ep["endpoint_kind"] != "interface_channel":
            continue
        if not _is_endpoint_in_scope(ep, allowed_site_ids=allowed_site_ids, tenant_id=tenant_id):
            continue
        checked += 1
        trace = trace_optical_path(
            conn,
            start_endpoint_id=ep["id"],
            allowed_site_ids=allowed_site_ids,
            tenant_id=tenant_id,
            include_scope_diagnostics=False,
        )
        physical_peer_if = (
            trace["nodes"][-1].get("interface_id")
            if trace["status"] == "complete" and trace["nodes"]
            else None
        )
        iface_id = str(ep.get("interface_id") or "").strip()
        lldp_peers: list[dict[str, Any]] = []
        oper_status = ""
        if iface_id:
            if_row = conn.execute(
                "SELECT oper_status FROM interfaces WHERE id = ? LIMIT 1",
                (iface_id,),
            ).fetchone()
            if if_row:
                oper_status = str(_row_to_dict(if_row).get("oper_status") or "").lower()
            link_rows = conn.execute(
                """SELECT source_device_id, source_interface_id, source_site_id,
                          target_device_id, target_interface_id, target_site_id, status
                     FROM topology_links
                    WHERE source_interface_id = ? OR target_interface_id = ?""",
                (iface_id, iface_id),
            ).fetchall()
            for raw in link_rows:
                lk = _row_to_dict(raw)
                if str(lk.get("source_interface_id") or "") == iface_id:
                    peer_if = lk.get("target_interface_id")
                    peer_site = str(lk.get("target_site_id") or "").strip()
                else:
                    peer_if = lk.get("source_interface_id")
                    peer_site = str(lk.get("source_site_id") or "").strip()
                if allowed_site_ids is not None and peer_site and peer_site not in set(allowed_site_ids):
                    continue
                lldp_peers.append({"peer_interface_id": peer_if, "status": lk.get("status")})

        observed_peer_ids = {str(p["peer_interface_id"]) for p in lldp_peers if p.get("peer_interface_id")}
        classification = "unverified"
        if trace["status"] == "complete" and physical_peer_if:
            if observed_peer_ids:
                classification = "matched" if str(physical_peer_if) in observed_peer_ids else "lldp_peer_mismatch"
            elif oper_status == "down":
                classification = "physical_complete_with_link_down"
        elif trace["status"] == "incomplete" and (observed_peer_ids or oper_status == "up"):
            classification = "physical_incomplete_with_lldp_up"

        if classification not in ("matched", "unverified"):
            mismatches.append(
                {
                    "endpoint_id": ep["id"],
                    "interface_id": iface_id,
                    "classification": classification,
                    "physical_status": trace["status"],
                    "physical_peer_interface_id": physical_peer_if,
                    "observed_lldp_peer_interface_ids": sorted(observed_peer_ids),
                    "interface_oper_status": oper_status or None,
                }
            )

    return {
        "status": "mismatch_detected" if mismatches else "ok",
        "checked_count": checked,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "auto_mutated": False,
    }
