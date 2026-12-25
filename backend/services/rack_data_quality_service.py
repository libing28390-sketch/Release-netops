"""RackVision data-quality audit and issue lifecycle helpers."""
from __future__ import annotations
import json
import uuid
from typing import Any
from database.core import execute_values_batch
from services import rack_placement_service
from services.rack_placement_service import _clean, _row_to_dict, _utc_now
ISSUE_CODES = frozenset({
    "RACK_NOT_FOUND", "RACK_NOT_UNIQUE", "RACK_TYPE_NOT_FOUND", "DEVICE_TYPE_NOT_FOUND",
    "ASSET_NOT_FOUND", "DUPLICATE_ASSET_INSTALLATION", "STACK_PLACEMENT_MEMBER_UNVERIFIED",
    "INVALID_POSITION", "U_OVERFLOW", "U_CONFLICT", "LEGACY_LOCATION_CONFLICT",
    "UNKNOWN_HEIGHT", "UNKNOWN_MOUNT", "POWER_FIELD_CONFLICT", "SITE_SCOPE_MISSING",
})
_ISSUE_COLS = "id, entity_type, entity_id, issue_code, severity, details_json, status, detected_at, resolved_at, resolved_by, resolution_note"

def _decode_details(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        dec = json.loads(str(value))
        return dec if isinstance(dec, dict) else {"value": dec}
    except (TypeError, ValueError):
        return {"raw": str(value)}

def _format_issue(row: Any) -> dict[str, Any]:
    item = _row_to_dict(row)
    item["details"] = _decode_details(item.pop("details_json", None))
    return item

def _json_expression() -> str:
    from database import _USE_PG
    return "CAST(? AS JSONB)" if _USE_PG else "?"

def _issue_id(entity_type: str, entity_id: str, issue_code: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"rackvision:quality:{entity_type}:{entity_id}:{issue_code}"))

def _as_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

def _normalized(value: Any) -> str:
    return _clean(value).casefold()

def _power_conflict(row: dict[str, Any]) -> dict[str, Any] | None:
    can, leg = _as_int(row.get("power_capacity_watts")), _as_int(row.get("power_capacity_w"))
    if can in (None, 0) or leg in (None, 0) or can == leg:
        return None
    return {"power_capacity_watts": can, "power_capacity_w": leg, "effective_source": "power_capacity_watts"}

def _prepare_issue_tuple(entity_type: str, entity_id: str, issue_code: str, severity: str = "warning", details: dict[str, Any] | None = None, status: str = "open", now: str | None = None) -> tuple[Any, ...]:
    code = _clean(issue_code).upper()
    if code not in ISSUE_CODES:
        raise ValueError(f"Unsupported rack data quality issue code: {code}")
    etype, eid = _clean(entity_type).lower(), _clean(entity_id)
    if not etype or not eid:
        raise ValueError("entity_type and entity_id are required")
    return (
        _issue_id(etype, eid, code), etype, eid, code, str(severity or "warning").lower(),
        json.dumps(details or {}, ensure_ascii=False, sort_keys=True, default=str),
        str(status or "open").lower(), now or _utc_now(),
    )

def _batch_upsert_issues(conn, specs: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    if not specs:
        return []
    # Deduplicate by deterministic issue_id preserving last occurrence (matches sequential ON CONFLICT updates).
    dedup: dict[str, tuple[Any, ...]] = {}
    for s in specs:
        dedup[s[0]] = s
    unique_rows = list(dedup.values())
    jexpr = _json_expression().replace("?", "%s")
    returned = execute_values_batch(
        conn,
        "INSERT INTO rack_data_quality_issues (id, entity_type, entity_id, issue_code, severity, details_json, status, detected_at) "
        "VALUES ? "
        "ON CONFLICT (id) DO UPDATE SET severity = excluded.severity, details_json = excluded.details_json, detected_at = excluded.detected_at "
        f"RETURNING {_ISSUE_COLS}",
        unique_rows,
        template=f"(%s, %s, %s, %s, %s, {jexpr}, %s, %s)",
        fetch=True,
    )
    by_id = {str(_row_to_dict(r)["id"]): _format_issue(r) for r in returned}
    return [by_id[s[0]] for s in unique_rows if s[0] in by_id]

def upsert_issue(conn, *, entity_type: str, entity_id: str, issue_code: str, severity: str = "warning", details: dict[str, Any] | None = None, status: str = "open", commit: bool = False) -> dict[str, Any]:
    tup = _prepare_issue_tuple(entity_type, entity_id, issue_code, severity=severity, details=details, status=status)
    jexpr = _json_expression()
    row = conn.execute(
        f"INSERT INTO rack_data_quality_issues (id, entity_type, entity_id, issue_code, severity, details_json, status, detected_at) "
        f"VALUES (?, ?, ?, ?, ?, {jexpr}, ?, ?) "
        "ON CONFLICT (id) DO UPDATE SET severity = excluded.severity, details_json = excluded.details_json, detected_at = excluded.detected_at "
        f"RETURNING {_ISSUE_COLS}",
        tup,
    ).fetchone()
    if commit:
        conn.commit()
    return _format_issue(row) if row else get_issue(conn, tup[0])

def get_issue(conn, issue_id: str) -> dict[str, Any]:
    row = conn.execute(f"SELECT {_ISSUE_COLS} FROM rack_data_quality_issues WHERE id = ?", (issue_id,)).fetchone()
    if not row:
        raise ValueError(f"Rack data quality issue not found: {issue_id}")
    return _format_issue(row)

def _rack_scope_sql(rack_id: str, rack_ids: tuple[str, ...] | None = None, *, tenant_id: str | None = None, allowed_site_ids: tuple[str, ...] | None = None) -> tuple[str, list[Any]]:
    if rack_id:
        return (
            " AND ((q.entity_type = 'rack' AND q.entity_id = ?) "
            "OR (q.entity_type = 'rack_device' AND EXISTS (SELECT 1 FROM rack_devices rd_s WHERE rd_s.id = q.entity_id AND rd_s.rack_id = ?)) "
            "OR (q.entity_type = 'physical_asset' AND EXISTS (SELECT 1 FROM rack_devices rd_a WHERE rd_a.asset_id = q.entity_id AND rd_a.rack_id = ?)))",
            [rack_id, rack_id, rack_id],
        )
    if rack_ids is not None:
        if not rack_ids:
            return " AND 1 = 0", []
        ph = ",".join("?" for _ in rack_ids)
        return (
            f" AND ((q.entity_type = 'rack' AND q.entity_id IN ({ph})) "
            f"OR (q.entity_type = 'rack_device' AND EXISTS (SELECT 1 FROM rack_devices rd_s WHERE rd_s.id = q.entity_id AND rd_s.rack_id IN ({ph}))) "
            f"OR (q.entity_type = 'physical_asset' AND EXISTS (SELECT 1 FROM rack_devices rd_a WHERE rd_a.asset_id = q.entity_id AND rd_a.rack_id IN ({ph}))))",
            [*rack_ids, *rack_ids, *rack_ids],
        )
    if tenant_id is None and allowed_site_ids is None:
        return "", []
    if allowed_site_ids is not None and not allowed_site_ids:
        return " AND 1 = 0", []
    rf, rp = [], []
    if tenant_id is not None:
        rf.append("COALESCE(s_s.tenant_id, 'tenant-default') = ?")
        rp.append(tenant_id)
    if allowed_site_ids is not None:
        rf.append(f"r_s.site_id IN ({','.join('?' for _ in allowed_site_ids)})")
        rp.extend(allowed_site_ids)
    pred = " AND ".join(rf)
    return (
        f" AND ((q.entity_type = 'rack' AND EXISTS (SELECT 1 FROM racks r_s LEFT JOIN sites s_s ON s_s.id = r_s.site_id WHERE r_s.id = q.entity_id AND {pred})) "
        f"OR (q.entity_type = 'rack_device' AND EXISTS (SELECT 1 FROM rack_devices rd_s JOIN racks r_s ON r_s.id = rd_s.rack_id LEFT JOIN sites s_s ON s_s.id = r_s.site_id WHERE rd_s.id = q.entity_id AND {pred})) "
        f"OR (q.entity_type = 'physical_asset' AND EXISTS (SELECT 1 FROM rack_devices rd_a JOIN racks r_s ON r_s.id = rd_a.rack_id LEFT JOIN sites s_s ON s_s.id = r_s.site_id WHERE rd_a.asset_id = q.entity_id AND {pred})))",
        [*rp, *rp, *rp],
    )

def list_issues(
    conn, *, rack_id: str = "", status: str = "open", issue_code: str = "", entity_type: str = "",
    severity: str = "", page: int = 1, page_size: int = 100, rack_ids: tuple[str, ...] | None = None,
    tenant_id: str | None = None, allowed_site_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    page, page_size = max(1, int(page)), min(500, max(1, int(page_size)))
    filters, params = [], []
    if status and status != "all":
        filters.append("q.status = ?"); params.append(status.lower())
    if issue_code:
        filters.append("q.issue_code = ?"); params.append(_clean(issue_code).upper())
    if entity_type:
        filters.append("q.entity_type = ?"); params.append(_clean(entity_type).lower())
    if severity:
        filters.append("q.severity = ?"); params.append(_clean(severity).lower())
    scope_sql, scope_params = _rack_scope_sql(rack_id.strip(), rack_ids, tenant_id=tenant_id, allowed_site_ids=allowed_site_ids)
    where_sql = (f" WHERE {' AND '.join(filters)}" if filters else " WHERE 1=1") + scope_sql
    all_p = [*params, *scope_params]
    crow = conn.execute(f"SELECT COUNT(*) AS total FROM rack_data_quality_issues q{where_sql}", tuple(all_p)).fetchone()
    total = int(crow["total"] if hasattr(crow, "keys") else crow[0])
    rows = conn.execute(
        f"SELECT {', '.join(f'q.{c.strip()}' for c in _ISSUE_COLS.split(','))} FROM rack_data_quality_issues q{where_sql} "
        "ORDER BY CASE q.status WHEN 'open' THEN 0 ELSE 1 END, q.detected_at DESC, q.id LIMIT ? OFFSET ?",
        tuple([*all_p, page_size, (page - 1) * page_size]),
    ).fetchall()
    return {"items": [_format_issue(r) for r in rows], "total": total, "page": page, "page_size": page_size}

def summarize(conn, *, rack_id: str = "", rack_ids: tuple[str, ...] | None = None, tenant_id: str | None = None, allowed_site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    scope_sql, scope_params = _rack_scope_sql(rack_id.strip(), rack_ids, tenant_id=tenant_id, allowed_site_ids=allowed_site_ids)
    total = open_cnt = 0
    by_code: dict[str, int] = {}
    by_sev: dict[str, int] = {}
    for raw in conn.execute(f"SELECT q.issue_code, q.severity, q.status, COUNT(*) AS cnt FROM rack_data_quality_issues q WHERE 1=1{scope_sql} GROUP BY q.issue_code, q.severity, q.status", tuple(scope_params)).fetchall():
        r = _row_to_dict(raw)
        cnt = int(r.get("cnt") or 0)
        total += cnt
        if str(r.get("status") or "") == "open":
            open_cnt += cnt
        by_code[str(r.get("issue_code") or "")] = by_code.get(str(r.get("issue_code") or ""), 0) + cnt
        by_sev[str(r.get("severity") or "")] = by_sev.get(str(r.get("severity") or ""), 0) + cnt
    return {"total": total, "open": open_cnt, "by_code": by_code, "by_severity": by_sev}

def resolve_issue(conn, issue_id: str, *, resolved_by: str = "", resolution_note: str = "", commit: bool = True) -> dict[str, Any]:
    get_issue(conn, issue_id)
    row = conn.execute(
        f"UPDATE rack_data_quality_issues SET status = 'resolved', resolved_at = ?, resolved_by = ?, resolution_note = ? WHERE id = ? RETURNING {_ISSUE_COLS}",
        (_utc_now(), _clean(resolved_by), _clean(resolution_note), issue_id),
    ).fetchone()
    if commit:
        conn.commit()
    return _format_issue(row) if row else get_issue(conn, issue_id)

def _classify_validation_error(text: str) -> str:
    low = text.lower()
    if "conflict" in low:
        return "U_CONFLICT"
    if "exceed" in low or "capacity" in low:
        return "U_OVERFLOW"
    if "position" in low or "mount" in low:
        return "INVALID_POSITION"
    if "height" in low:
        return "UNKNOWN_HEIGHT"
    return "LEGACY_LOCATION_CONFLICT"

def audit_rack(conn, rack_id: str, *, commit: bool = False) -> dict[str, Any]:
    rack = conn.execute(
        "SELECT r.id, r.site_id, r.rack_type_id, r.total_u, r.power_capacity_w, r.power_capacity_watts, "
        "s.id AS site_row_id, s.tenant_id AS site_tenant_id, rt.id AS rack_type_row_id "
        "FROM racks r LEFT JOIN sites s ON s.id = r.site_id LEFT JOIN rack_types rt ON rt.id = r.rack_type_id WHERE r.id = ?",
        (rack_id,),
    ).fetchone()
    if not rack:
        raise ValueError(f"Rack not found: {rack_id}")
    rdict = _row_to_dict(rack)
    row_dicts = [
        _row_to_dict(r) for r in conn.execute(
            "SELECT rd.id, rd.rack_id, rd.device_type_id, rd.asset_id, rd.stack_member_id, rd.start_u, rd.position, "
            "rd.mount_kind, rd.height_u, rd.placement_status, rd.location_note, dt.u_height, dt.default_mount_kind, "
            "pa.id AS physical_asset_row_id, pa.rack_id AS projected_rack_id, pa.rack_position AS projected_position, "
            "pa.rack_mount_kind AS projected_mount_kind, pa.rack_location_status AS projected_status, pa.planned_start_u AS projected_start_u "
            "FROM rack_devices rd LEFT JOIN device_types dt ON dt.id = rd.device_type_id LEFT JOIN physical_assets pa ON pa.id = rd.asset_id "
            "WHERE rd.rack_id = ? ORDER BY rd.id", (rack_id,),
        ).fetchall()
    ]
    asset_ids = sorted({_clean(it.get("asset_id")) for it in row_dicts if _clean(it.get("asset_id"))})
    active_m_cnt, asset_p_cnt = {}, {}
    if asset_ids:
        ph = ",".join("?" for _ in asset_ids)
        active_m_cnt = {_clean(_row_to_dict(r)["asset_id"]): int(_row_to_dict(r)["cnt"] or 0) for r in conn.execute(f"SELECT TRIM(asset_id) AS asset_id, COUNT(*) AS cnt FROM asset_stack_members WHERE status = 'active' AND TRIM(asset_id) IN ({ph}) GROUP BY TRIM(asset_id)", tuple(asset_ids)).fetchall()}
        asset_p_cnt = {_clean(_row_to_dict(r)["asset_id"]): int(_row_to_dict(r)["cnt"] or 0) for r in conn.execute(f"SELECT TRIM(asset_id) AS asset_id, COUNT(*) AS cnt FROM rack_devices WHERE TRIM(asset_id) IN ({ph}) GROUP BY TRIM(asset_id)", tuple(asset_ids)).fetchall()}
    now = _utc_now()
    specs: list[tuple[Any, ...]] = []
    add = lambda et, eid, code, sev, det: specs.append(_prepare_issue_tuple(et, eid, code, severity=sev, details=det, now=now))
    if not (_normalized(rdict.get("site_id")) and _normalized(rdict.get("site_row_id")) and _normalized(rdict.get("site_tenant_id"))):
        add("rack", str(rack_id), "SITE_SCOPE_MISSING", "error", {"rack_id": rack_id, "site_id": rdict.get("site_id"), "site_row_id": rdict.get("site_row_id"), "site_tenant_id": rdict.get("site_tenant_id")})
    if _normalized(rdict.get("rack_type_id")) and not _normalized(rdict.get("rack_type_row_id")):
        add("rack", str(rack_id), "RACK_TYPE_NOT_FOUND", "error", {"rack_id": rack_id, "rack_type_id": rdict.get("rack_type_id")})
    pc = _power_conflict(rdict)
    if pc:
        add("rack", str(rack_id), "POWER_FIELD_CONFLICT", "error", pc)
    for row in row_dicts:
        if not row.get("device_type_id") or row.get("u_height") is None:
            add("rack_device", str(row["id"]), "DEVICE_TYPE_NOT_FOUND" if not row.get("u_height") else "UNKNOWN_HEIGHT", "error", {"rack_id": rack_id, "device_type_id": row.get("device_type_id")})
            continue
        mk = str(row.get("mount_kind") or row.get("default_mount_kind") or "u_mount").lower()
        pos = str(row.get("position") or "unknown").lower()
        su, hu = row.get("start_u"), row.get("height_u") or row.get("u_height")
        res = rack_placement_service.validate(
            conn, rack_id=rack_id, device_type_id=str(row["device_type_id"]), start_u=su, position=pos,
            mount_kind=mk, height_u=hu, exclude_device_id=str(row["id"]), location_note=row.get("location_note") or "",
            placement_status=row.get("placement_status") or "unknown", check_asset=False,
        )
        for err in res.get("errors") or []:
            add("rack_device", str(row["id"]), _classify_validation_error(str(err)), "error", {"rack_id": rack_id, "message": str(err), "row": row})
        raw_aid = _clean(row.get("asset_id"))
        if raw_aid and not _normalized(row.get("physical_asset_row_id")):
            add("rack_device", str(row["id"]), "ASSET_NOT_FOUND", "error", {"rack_id": rack_id, "asset_id": row.get("asset_id")})
        elif raw_aid:
            if not _clean(row.get("stack_member_id")) and active_m_cnt.get(raw_aid, 0) >= 2:
                add("rack_device", str(row["id"]), "STACK_PLACEMENT_MEMBER_UNVERIFIED", "warning", {"rack_id": rack_id, "asset_id": raw_aid, "active_member_count": active_m_cnt[raw_aid], "message": "Standalone rack placement belongs to a multi-member stack asset and requires member verification"})
            pa_eid = str(row.get("physical_asset_row_id") or row.get("asset_id"))
            if asset_p_cnt.get(raw_aid, 0) > 1:
                if _normalized(row.get("projected_status")) != "multi_placed":
                    add("physical_asset", pa_eid, "LEGACY_LOCATION_CONFLICT", "warning", {"rack_id": rack_id, "asset_id": row.get("asset_id"), "projection_mismatches": {"rack_location_status": {"expected": "multi_placed", "actual": row.get("projected_status")}}})
            else:
                exp = {"rack_id": rack_id, "rack_position": pos, "rack_mount_kind": mk, "rack_location_status": row.get("placement_status") or "unknown", "planned_start_u": su if mk == "u_mount" else None}
                act = {"rack_id": row.get("projected_rack_id"), "rack_position": row.get("projected_position"), "rack_mount_kind": row.get("projected_mount_kind"), "rack_location_status": row.get("projected_status"), "planned_start_u": row.get("projected_start_u")}
                mism = {k: {"expected": exp[k], "actual": act[k]} for k in exp if (_as_int(exp[k]) != _as_int(act[k]) if k == "planned_start_u" else _normalized(exp[k]) != _normalized(act[k]))}
                if mism:
                    add("physical_asset", pa_eid, "LEGACY_LOCATION_CONFLICT", "warning", {"rack_id": rack_id, "asset_id": row.get("asset_id"), "projection_mismatches": mism})
    for dup in conn.execute("SELECT TRIM(asset_id) AS asset_id, COUNT(*) AS cnt FROM rack_devices WHERE rack_id = ? AND asset_id IS NOT NULL AND TRIM(asset_id) <> '' AND (stack_member_id IS NULL OR TRIM(stack_member_id) = '') GROUP BY TRIM(asset_id) HAVING COUNT(*) > 1", (rack_id,)).fetchall():
        d = _row_to_dict(dup)
        add("physical_asset", _clean(d["asset_id"]), "DUPLICATE_ASSET_INSTALLATION", "error", {"rack_id": rack_id, "count": int(d["cnt"])})
    for dup in conn.execute("SELECT TRIM(stack_member_id) AS smid, MIN(TRIM(COALESCE(asset_id, ''))) AS aid, MIN(id) AS sid, COUNT(*) AS cnt FROM rack_devices WHERE rack_id = ? AND stack_member_id IS NOT NULL AND TRIM(stack_member_id) <> '' GROUP BY TRIM(stack_member_id) HAVING COUNT(*) > 1", (rack_id,)).fetchall():
        d = _row_to_dict(dup)
        smid, aid, sid = _clean(d["smid"]), _clean(d["aid"]), _clean(d["sid"])
        add("physical_asset" if aid else "rack_device", aid or sid or smid, "DUPLICATE_ASSET_INSTALLATION", "error", {"rack_id": rack_id, "stack_member_id": smid, "asset_id": aid or None, "count": int(d["cnt"])})
    issues = _batch_upsert_issues(conn, specs)
    if commit:
        conn.commit()
    return {"rack_id": rack_id, "checked_devices": len(row_dicts), "issues_detected": len(issues), "issues": issues, "summary": summarize(conn, rack_id=rack_id)}

def audit_all(conn, *, rack_ids: tuple[str, ...] | None = None, commit: bool = False) -> dict[str, Any]:
    norm_rids = tuple(sorted({_clean(v) for v in (rack_ids or ()) if _clean(v)}))
    if rack_ids is not None and not norm_rids:
        return {"mode": "audit", "racks_checked": 0, "rack_devices_checked": 0, "physical_assets_checked": 0, "issues_detected": 0, "by_code": {}, "by_entity_type": {}, "issues": [], "summary": {"total": 0, "open": 0, "by_code": {}, "by_severity": {}}}
    ph = ",".join("?" for _ in norm_rids) if rack_ids is not None else ""
    r_scope, r_params = (f" AND r.id IN ({ph})", list(norm_rids)) if rack_ids is not None else ("", [])
    rd_scope, rd_params = (f" AND rd.rack_id IN ({ph})", list(norm_rids)) if rack_ids is not None else ("", [])
    pa_scope, pa_params = (f" AND pa.rack_id IN ({ph})", list(norm_rids)) if rack_ids is not None else ("", [])
    rids_to_check = [str(r["id"] if hasattr(r, "keys") else r[0]) for r in conn.execute(f"SELECT r.id FROM racks r WHERE 1 = 1{r_scope} ORDER BY r.id", tuple(r_params)).fetchall()]
    issues, seen_keys = [], set()
    def collect(item: dict[str, Any]) -> None:
        k = (str(item.get("entity_type") or ""), str(item.get("entity_id") or ""), str(item.get("issue_code") or ""))
        if k not in seen_keys:
            seen_keys.add(k)
            issues.append(item)
    checked_devices = 0
    for rid in rids_to_check:
        res = audit_rack(conn, rid, commit=False)
        checked_devices += int(res.get("checked_devices") or 0)
        for it in res.get("issues") or []:
            collect(it)
    now = _utc_now()
    global_specs: list[tuple[Any, ...]] = []
    rec = lambda et, eid, code, det, sev="error": global_specs.append(_prepare_issue_tuple(et, eid, code, severity=sev, details=det, now=now))
    for dup in conn.execute(f"SELECT TRIM(rd.asset_id) AS aid, COUNT(*) AS cnt FROM rack_devices rd WHERE rd.asset_id IS NOT NULL AND TRIM(rd.asset_id) <> '' AND (rd.stack_member_id IS NULL OR TRIM(rd.stack_member_id) = ''){rd_scope} GROUP BY TRIM(rd.asset_id) HAVING COUNT(*) > 1", tuple(rd_params)).fetchall():
        d = _row_to_dict(dup)
        aid = _clean(d["aid"])
        inst = [_row_to_dict(r) for r in conn.execute(f"SELECT id, rack_id, start_u, position, stack_member_id FROM rack_devices rd WHERE TRIM(rd.asset_id) = ? AND (rd.stack_member_id IS NULL OR TRIM(rd.stack_member_id) = ''){rd_scope} ORDER BY id", tuple([aid, *rd_params])).fetchall()]
        rec("physical_asset", aid, "DUPLICATE_ASSET_INSTALLATION", {"asset_id": aid, "count": int(d["cnt"]), "installations": inst})
    for dup in conn.execute(f"SELECT TRIM(rd.stack_member_id) AS smid, MIN(TRIM(COALESCE(rd.asset_id, ''))) AS aid, MIN(rd.id) AS sid, COUNT(*) AS cnt FROM rack_devices rd WHERE rd.stack_member_id IS NOT NULL AND TRIM(rd.stack_member_id) <> ''{rd_scope} GROUP BY TRIM(rd.stack_member_id) HAVING COUNT(*) > 1", tuple(rd_params)).fetchall():
        d = _row_to_dict(dup)
        smid, aid, sid = _clean(d["smid"]), _clean(d["aid"]), _clean(d["sid"])
        inst = [_row_to_dict(r) for r in conn.execute(f"SELECT id, rack_id, start_u, position, asset_id, stack_member_id FROM rack_devices rd WHERE TRIM(rd.stack_member_id) = ?{rd_scope} ORDER BY id", tuple([smid, *rd_params])).fetchall()]
        rec("physical_asset" if aid else "rack_device", aid or sid or smid, "DUPLICATE_ASSET_INSTALLATION", {"stack_member_id": smid, "asset_id": aid or None, "count": int(d["cnt"]), "installations": inst})
    for sql, p, et, code, sev, det_fn in (
        (f"SELECT rd.id, rd.rack_id, rd.device_type_id FROM rack_devices rd LEFT JOIN racks r ON r.id = rd.rack_id WHERE r.id IS NULL{rd_scope}", rd_params, "rack_device", "RACK_NOT_FOUND", "error", lambda x: {"rack_id": x.get("rack_id"), "device_type_id": x.get("device_type_id")}),
        (f"SELECT rd.id, rd.rack_id, rd.device_type_id FROM rack_devices rd LEFT JOIN device_types dt ON dt.id = rd.device_type_id WHERE dt.id IS NULL{rd_scope}", rd_params, "rack_device", "DEVICE_TYPE_NOT_FOUND", "error", lambda x: {"rack_id": x.get("rack_id"), "device_type_id": x.get("device_type_id")}),
        (f"SELECT rd.id, rd.rack_id, rd.asset_id FROM rack_devices rd LEFT JOIN physical_assets pa ON pa.id = rd.asset_id WHERE rd.asset_id IS NOT NULL AND TRIM(rd.asset_id) <> '' AND pa.id IS NULL{rd_scope}", rd_params, "rack_device", "ASSET_NOT_FOUND", "error", lambda x: {"rack_id": x.get("rack_id"), "asset_id": x.get("asset_id")}),
        (f"SELECT pa.id, pa.rack_id FROM physical_assets pa LEFT JOIN racks r ON r.id = pa.rack_id WHERE pa.rack_id IS NOT NULL AND TRIM(pa.rack_id) <> '' AND r.id IS NULL{pa_scope}", pa_params, "physical_asset", "RACK_NOT_FOUND", "error", lambda x: {"rack_id": x.get("rack_id"), "source": "physical_assets.rack_id"}),
        (f"SELECT pa.id, pa.rack_id, pa.rack_position, pa.rack_mount_kind, pa.rack_location_status FROM physical_assets pa JOIN racks r ON r.id = pa.rack_id WHERE pa.rack_id IS NOT NULL AND TRIM(pa.rack_id) <> '' AND NOT EXISTS (SELECT 1 FROM rack_devices rd WHERE rd.asset_id = pa.id){pa_scope}", pa_params, "physical_asset", "LEGACY_LOCATION_CONFLICT", "warning", lambda x: {"rack_id": x.get("rack_id"), "source": "physical_assets_without_rack_device", "projection": {"rack_position": x.get("rack_position"), "rack_mount_kind": x.get("rack_mount_kind"), "rack_location_status": x.get("rack_location_status")}}),
    ):
        for raw in conn.execute(sql, tuple(p)).fetchall():
            it = _row_to_dict(raw)
            rec(et, str(it["id"]), code, det_fn(it), sev)
    for raw in conn.execute(f"SELECT r.id, r.power_capacity_w, r.power_capacity_watts FROM racks r{' WHERE r.id IN (' + ph + ')' if rack_ids is not None else ''}", tuple(r_params)).fetchall():
        it = _row_to_dict(raw)
        c = _power_conflict(it)
        if c:
            rec("rack", str(it["id"]), "POWER_FIELD_CONFLICT", c)
    for it in _batch_upsert_issues(conn, global_specs):
        collect(it)
    ac_sql, ac_p = (f" JOIN racks r_ac ON r_ac.site_id = pa.site_id AND r_ac.id IN ({ph})", list(norm_rids)) if rack_ids is not None else ("", [])
    ac_row = conn.execute(f"SELECT COUNT(DISTINCT pa.id) AS cnt FROM physical_assets pa{ac_sql}", tuple(ac_p)).fetchone()
    asset_cnt = int(ac_row["cnt"] if hasattr(ac_row, "keys") else ac_row[0])
    by_code: dict[str, int] = {}
    by_et: dict[str, int] = {}
    for it in issues:
        by_code[str(it.get("issue_code") or "")] = by_code.get(str(it.get("issue_code") or ""), 0) + 1
        by_et[str(it.get("entity_type") or "")] = by_et.get(str(it.get("entity_type") or ""), 0) + 1
    if commit:
        conn.commit()
    return {
        "mode": "audit", "racks_checked": len(rids_to_check), "rack_devices_checked": checked_devices,
        "physical_assets_checked": asset_cnt, "issues_detected": len(issues), "by_code": by_code,
        "by_entity_type": by_et, "issues": issues, "summary": summarize(conn, rack_ids=norm_rids if rack_ids is not None else None),
    }
__all__ = ["ISSUE_CODES", "audit_all", "audit_rack", "get_issue", "list_issues", "resolve_issue", "summarize", "upsert_issue"]
