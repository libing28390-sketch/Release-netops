"""Incident aggregation for the NOC monitoring center."""
from __future__ import annotations
import hashlib
import json
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from database.core import execute_values_batch
from services.rack_scope_service import RackScope, device_scope_predicate
INCIDENT_OPEN_STATUSES = {"open", "acknowledged", "investigating"}
SEVERITY_RANK = {"critical": 0, "major": 1, "warning": 2, "minor": 3, "info": 4}
INCIDENT_PROJECTION_SYNC_INTERVAL_SECONDS = 15
_REACHABILITY_MARKERS = ("offline", "unreachable", "snmp_unreachable", "ssh_unreachable", "ping_unreachable", "probe_failed")
_INCIDENT_COLS = (
    "i.id, i.incident_key, i.title, i.summary, i.severity, i.status, i.source, "
    "i.root_cause_alert_id, i.primary_device_id, i.site, i.first_seen_at, i.last_seen_at, "
    "i.impact_device_count, i.impact_alert_count, i.assigned_to, i.acknowledged_by, "
    "i.acknowledged_at, i.resolved_at, i.created_at, i.updated_at"
)
_ALERT_COLS = (
    "a.id, a.dedupe_key, a.source, a.severity, a.title, a.message, a.device_id, a.interface_name, "
    "a.created_at, a.resolved_at, a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at"
)

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _table_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute( "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?",  (table_name,),).fetchall()
    return {str(row[0]) for row in rows}

def _sync_ticket_source_status(conn, incident_id_value: str, status_value: str) -> None:
    if "source_incident_id" not in _table_columns(conn, "incident_tickets"):
        return
    from services.incident_ticket_service import sync_source_incident_status
    sync_source_incident_status(conn, incident_id_value, status_value)

def _sync_all_ticket_source_statuses(conn) -> None:
    if "source_incident_id" not in _table_columns(conn, "incident_tickets"):
        return
    rows = conn.execute( "SELECT DISTINCT t.source_incident_id, i.status FROM incident_tickets t JOIN monitoring_incidents i ON i.id = t.source_incident_id").fetchall()
    for row in rows:
        _sync_ticket_source_status(conn, str(row[0]), str(row[1] or ""))

def _append_timeline( conn, incident_id_value: str, event_type: str, actor: str, message: str,  details: dict[str, Any] | None = None, created_at: str | None = None,) -> None:
    conn.execute(
        "INSERT INTO monitoring_incident_timeline (id, incident_id, event_type, actor, message, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), incident_id_value, event_type, actor or "", message, json.dumps(details or {}, ensure_ascii=False), created_at or utc_now_iso()),
    )

def _batch_values( conn,  sql_values_pct_s: str,  rows: list[tuple[Any, ...]],  *,  template: str | None = None,  page_size: int = 500,  fetch: bool = False,) -> list[Any]:
    if not rows:
        return []
    if hasattr(conn, "execute_values_batch"):
        res = execute_values_batch(conn, sql_values_pct_s, rows, template=template, page_size=page_size, fetch=fetch)
        return list(res) if fetch else []
    q_tpl = (template or "(" + ", ".join("%s" for _ in rows[0]) + ")").replace("%s", "?")
    fetched: list[Any] = []
    for offset in range(0, len(rows), page_size):
        batch = rows[offset : offset + page_size]
        cur = conn.execute(sql_values_pct_s.replace("%s", ", ".join(q_tpl for _ in batch), 1), tuple(v for r in batch for v in r))
        if fetch:
            fetched.extend(cur.fetchall())
    return fetched

def _append_timeline_batch(conn, rows: list[tuple[str, str, str, str, str, str, str]]) -> None:
    _batch_values( conn,  "INSERT INTO monitoring_incident_timeline (id, incident_id, event_type, actor, message, details_json, created_at) VALUES %s",  rows,  page_size=500,)

def append_incident_timeline( conn, incident_id_value: str, event_type: str, actor: str, message: str, details: dict[str, Any] | None = None,) -> None:
    _append_timeline(conn, incident_id_value, event_type, actor, message, details)

def _severity(alert: dict[str, Any]) -> str:
    value = str(alert.get("severity") or "warning").strip().lower()
    return value if value in SEVERITY_RANK else "warning"

def incident_group_key(alert: dict[str, Any]) -> str:
    device_id = str(alert.get("device_id") or "").strip()
    text = " ".join(str(alert.get(f) or "").lower() for f in ("dedupe_key", "source", "title", "message"))
    if device_id and any(m in text for m in _REACHABILITY_MARKERS):
        return f"device:{device_id}:reachability"
    return f"alert:{str(alert.get('dedupe_key') or alert.get('id') or '').strip()}"

def incident_id(group_key: str, first_seen_at: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"{group_key}|{first_seen_at}".encode("utf-8")).hexdigest()[:16].upper()
    day = str(first_seen_at or "")[:10].replace("-", "") or "UNKNOWN"
    return f"incident-{digest.lower()}", f"INC-{day}-{digest}"

def _active_alerts(conn) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT {_ALERT_COLS}, d.hostname, d.ip_address,
               COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site
        FROM alert_events a
        LEFT JOIN devices d ON d.id = a.device_id
        LEFT JOIN sites s ON s.id = d.site_id
        WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'
        ORDER BY a.created_at ASC, a.id ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]

def sync_incidents(conn, *, return_incidents: bool = True) -> list[dict[str, Any]] | None:
    now = utc_now_iso()
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for alert in _active_alerts(conn):
        groups[incident_group_key(alert)].append(alert)
    active_ids: list[str] = []
    incident_rows: list[tuple[Any, ...]] = []
    incident_open_details: dict[str, tuple[str, dict[str, Any], str]] = {}
    incident_alert_rows: list[tuple[str, str, str, int]] = []
    for group_key, alerts in groups.items():
        first_seen = str(alerts[0].get("created_at") or now)
        last_seen = str(alerts[-1].get("created_at") or first_seen)
        root_alert = min(alerts, key=lambda it: (SEVERITY_RANK.get(_severity(it), 99), str(it.get("created_at") or ""), str(it.get("id") or "")))
        primary = alerts[0]
        severity = min((_severity(it) for it in alerts), key=lambda v: SEVERITY_RANK.get(v, 99))
        inc_id, inc_key = incident_id(group_key, first_seen)
        related_count = len(alerts)
        device_ids = {str(it.get("device_id") or "") for it in alerts if it.get("device_id")}
        title = str(root_alert.get("title") or "Active monitoring incident")
        if related_count > 1:
            title = f"{title} (+{related_count - 1} related alerts)"
        incident_rows.append((
            inc_id, inc_key, title, str(root_alert.get("message") or title), severity,
            str(root_alert.get("id") or ""), str(primary.get("device_id") or "") or None,
            str(primary.get("site") or ""), first_seen, last_seen,
            len(device_ids), related_count, first_seen, now,
        ))
        incident_open_details[inc_key] = ( title, {"root_alert_id": root_alert.get("id"), "alert_count": related_count, "device_count": len(device_ids)}, first_seen,)
        active_ids.append(inc_id)
        root_id = root_alert.get("id")
        for alert in alerts:
            incident_alert_rows.append((inc_id, str(alert.get("id") or ""), now, 1 if alert.get("id") == root_id else 0))
    timeline_rows: list[tuple[str, str, str, str, str, str, str]] = []
    if incident_rows:
        inserted_rows = _batch_values(
            conn,
            """
            INSERT INTO monitoring_incidents (
                id, incident_key, title, summary, severity, status, source,
                root_cause_alert_id, primary_device_id, site, first_seen_at,
                last_seen_at, impact_device_count, impact_alert_count, created_at, updated_at
            ) VALUES %s
            ON CONFLICT (incident_key) DO UPDATE SET
                title = excluded.title, summary = excluded.summary, severity = excluded.severity,
                root_cause_alert_id = excluded.root_cause_alert_id, primary_device_id = excluded.primary_device_id,
                site = excluded.site, last_seen_at = excluded.last_seen_at,
                impact_device_count = excluded.impact_device_count, impact_alert_count = excluded.impact_alert_count,
                status = CASE WHEN monitoring_incidents.status IN ('acknowledged', 'investigating') THEN monitoring_incidents.status ELSE 'open' END,
                resolved_at = NULL, updated_at = excluded.updated_at
            WHERE monitoring_incidents.title IS DISTINCT FROM excluded.title
               OR monitoring_incidents.summary IS DISTINCT FROM excluded.summary
               OR monitoring_incidents.severity IS DISTINCT FROM excluded.severity
               OR monitoring_incidents.root_cause_alert_id IS DISTINCT FROM excluded.root_cause_alert_id
               OR monitoring_incidents.primary_device_id IS DISTINCT FROM excluded.primary_device_id
               OR monitoring_incidents.site IS DISTINCT FROM excluded.site
               OR monitoring_incidents.last_seen_at IS DISTINCT FROM excluded.last_seen_at
               OR monitoring_incidents.impact_device_count IS DISTINCT FROM excluded.impact_device_count
               OR monitoring_incidents.impact_alert_count IS DISTINCT FROM excluded.impact_alert_count
               OR monitoring_incidents.status IS DISTINCT FROM CASE WHEN monitoring_incidents.status IN ('acknowledged', 'investigating') THEN monitoring_incidents.status ELSE 'open' END
               OR monitoring_incidents.resolved_at IS NOT NULL
            RETURNING (xmax = 0) AS inserted, incident_key, id
            """,
            incident_rows,
            template="(%s, %s, %s, %s, %s, 'open', 'alert_events', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            page_size=500,
            fetch=True,
        )
        for ins in inserted_rows:
            if ins["inserted"]:
                title, details, first_seen = incident_open_details[ins["incident_key"]]
                timeline_rows.append((str(uuid.uuid4()), str(ins["id"]), "incident_opened", "system", title, json.dumps(details, ensure_ascii=False), first_seen))
    _append_timeline_batch(conn, timeline_rows)
    if incident_alert_rows:
        _batch_values(
            conn,
            "INSERT INTO monitoring_incident_alerts (incident_id, alert_id, linked_at, is_root) VALUES %s "
            "ON CONFLICT (incident_id, alert_id) DO UPDATE SET is_root = excluded.is_root "
            "WHERE monitoring_incident_alerts.is_root IS DISTINCT FROM excluded.is_root",
            incident_alert_rows,
            page_size=500,
        )
    if active_ids:
        conn.execute(
            """
            UPDATE monitoring_incident_alerts AS ia
            SET is_root = CASE WHEN ia.alert_id = i.root_cause_alert_id THEN 1 ELSE 0 END
            FROM monitoring_incidents AS i
            WHERE ia.incident_id = i.id AND i.id = ANY(?)
              AND ia.is_root IS DISTINCT FROM CASE WHEN ia.alert_id = i.root_cause_alert_id THEN 1 ELSE 0 END
            """,
            (active_ids,),
        )
        conn.execute(
            "UPDATE monitoring_incidents SET status = 'resolved', resolved_at = COALESCE(resolved_at, ?), updated_at = ? "
            "WHERE status IN ('open', 'acknowledged', 'investigating') AND id <> ALL(?)",
            (now, now, active_ids),
        )
    else:
        conn.execute(
            "UPDATE monitoring_incidents SET status = 'resolved', resolved_at = COALESCE(resolved_at, ?), updated_at = ? "
            "WHERE status IN ('open', 'acknowledged', 'investigating')",
            (now, now),
        )
    _sync_all_ticket_source_statuses(conn)
    conn.commit()
    return list_incidents(conn, status="all", sync=False)["items"] if return_incidents else None

def run_scheduled_incident_projection_sync() -> None:
    conn = get_db_connection()
    try:
        sync_incidents(conn, return_incidents=False)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _incident_scope_clauses(
    tenant_id: str | None,
    site_ids: tuple[str, ...] | list[str] | None,
    device_group_ids: tuple[str, ...] | list[str] | None,
) -> tuple[list[str], list[Any]]:
    norm_sites = tuple(site_ids) if site_ids is not None else None
    norm_groups = tuple(device_group_ids) if device_group_ids is not None else None
    if tenant_id is None and norm_sites is None and norm_groups is None:
        return [], []
    scope = RackScope(tenant_id=tenant_id, site_ids=norm_sites, device_group_ids=norm_groups)
    p_scope, p_params = device_scope_predicate(scope, device_alias="primary_device")
    a_scope, a_params = device_scope_predicate(scope, device_alias="scope_device")
    p_conds = ["primary_device.id = i.primary_device_id", *([p_scope] if p_scope else []), *(["COALESCE(primary_device.tenant_id, 'tenant-default') = ?"] if tenant_id else [])]
    a_conds = ["scope_device.id = scope_alert.device_id", *([a_scope] if a_scope else []), *(["COALESCE(scope_device.tenant_id, 'tenant-default') = ?"] if tenant_id else [])]
    clauses = [
        f"EXISTS (SELECT 1 FROM devices primary_device WHERE {' AND '.join(p_conds)})",
        "NOT EXISTS (SELECT 1 FROM monitoring_incident_alerts scope_ia JOIN alert_events scope_alert ON scope_alert.id = scope_ia.alert_id "
        f"WHERE scope_ia.incident_id = i.id AND (scope_alert.device_id IS NULL OR NOT EXISTS (SELECT 1 FROM devices scope_device WHERE {' AND '.join(a_conds)})))",
    ]
    params = [*p_params, *([tenant_id] if tenant_id else []), *a_params, *([tenant_id] if tenant_id else [])]
    return clauses, params

def list_incidents(
    conn,
    *,
    status: str = "active",
    severity: str = "all",
    site: str = "all",
    device_id: str | None = None,
    page: int = 1,
    page_size: int = 20,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
    sync: bool = False,
) -> dict[str, Any]:
    if sync:
        sync_incidents(conn, return_incidents=False)
    clauses: list[str] = []
    params: list[Any] = []
    status_val = (status or "active").lower()
    if status_val == "active":
        clauses.append("i.status IN ('open', 'acknowledged', 'investigating')")
    elif status_val != "all":
        clauses.append("i.status = ?")
        params.append(status_val)
    if severity and severity.lower() != "all":
        clauses.append("i.severity = ?")
        params.append(severity.lower())
    if site and site.lower() != "all":
        clauses.append("COALESCE(i.site, '') = ?")
        params.append(site)
    if device_id:
        clauses.append("EXISTS (SELECT 1 FROM monitoring_incident_alerts ia2 JOIN alert_events a2 ON a2.id = ia2.alert_id WHERE ia2.incident_id = i.id AND a2.device_id = ?)")
        params.append(device_id)
    s_clauses, s_params = _incident_scope_clauses(tenant_id, site_ids, device_group_ids)
    clauses.extend(s_clauses)
    params.extend(s_params)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    offset = (page - 1) * page_size
    rows = conn.execute(
        f"""
        SELECT {_INCIDENT_COLS}, d.hostname, d.ip_address,
               COUNT(ia.alert_id) AS related_alert_count,
               COUNT(*) OVER() AS __total_count
        FROM monitoring_incidents i
        LEFT JOIN devices d ON d.id = i.primary_device_id
        LEFT JOIN monitoring_incident_alerts ia ON ia.incident_id = i.id
        {where_sql}
        GROUP BY i.id, d.hostname, d.ip_address
        ORDER BY CASE i.status WHEN 'open' THEN 0 WHEN 'investigating' THEN 1 WHEN 'acknowledged' THEN 2 ELSE 3 END,
                 CASE i.severity WHEN 'critical' THEN 0 WHEN 'major' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
                 i.last_seen_at DESC
        LIMIT ? OFFSET ?
        """,
        tuple([*params, page_size, offset]),
    ).fetchall()
    if rows:
        total = int(rows[0]["__total_count"] or 0)
    elif offset > 0:
        total = int(conn.execute(f"SELECT COUNT(*) AS c FROM monitoring_incidents i {where_sql}", tuple(params)).fetchone()["c"])
    else:
        total = 0
    items = []
    for row in rows:
        item = dict(row)
        item.pop("__total_count", None)
        items.append(item)
    return {"items": items, "total": total, "page": page, "page_size": page_size}

def get_incident(conn, incident_id_value: str, *, sync: bool = False) -> dict[str, Any] | None:
    if sync:
        sync_incidents(conn, return_incidents=False)
    row = conn.execute(
        f"SELECT {_INCIDENT_COLS}, d.hostname, d.ip_address FROM monitoring_incidents i LEFT JOIN devices d ON d.id = i.primary_device_id WHERE i.id = ?",
        (incident_id_value,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    alerts = [dict(a) for a in conn.execute(
        f"""
        SELECT {_ALERT_COLS}, ia.is_root, d.hostname, d.ip_address,
               COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site
        FROM monitoring_incident_alerts ia
        JOIN alert_events a ON a.id = ia.alert_id
        LEFT JOIN devices d ON d.id = a.device_id
        LEFT JOIN sites s ON s.id = d.site_id
        WHERE ia.incident_id = ? ORDER BY a.created_at ASC
        """,
        (incident_id_value,),
    ).fetchall()]
    item["alerts"] = alerts
    events = []
    for ev in conn.execute(
        "SELECT id, event_type, actor, message, details_json, created_at FROM monitoring_incident_timeline WHERE incident_id = ? ORDER BY created_at ASC",
        (incident_id_value,),
    ).fetchall():
        ev_item = dict(ev)
        try:
            ev_item["details"] = json.loads(ev_item.get("details_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            ev_item["details"] = {}
        events.append(ev_item)
    alert_timeline = [{**a, "event_type": "alert", "actor": "system", "message": a.get("message") or a.get("title") or ""} for a in alerts]
    item["timeline"] = sorted(events + alert_timeline, key=lambda e: str(e.get("created_at") or ""))
    item["impact_devices"] = [
        {"device_id": did, "hostname": next((str(a.get("hostname") or "") for a in alerts if str(a.get("device_id") or "") == did), "")}
        for did in sorted({str(a.get("device_id") or "") for a in alerts if a.get("device_id")})
    ]
    return item

def get_incident_impact(conn, incident_id_value: str, *, sync: bool = False) -> dict[str, Any] | None:
    incident = get_incident(conn, incident_id_value, sync=sync)
    if incident is None:
        return None
    device_ids = sorted({str(a.get("device_id") or "") for a in incident.get("alerts", []) if a.get("device_id")})
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    if device_ids:
        nodes = [dict(r) for r in conn.execute("SELECT id, hostname, ip_address, site, site_id, role FROM devices WHERE id = ANY(?)", (device_ids,)).fetchall()]
        links = [dict(r) for r in conn.execute(
            "SELECT id, source_device_id, target_device_id, source_hostname, target_hostname, source_port, target_port, status, confidence, discovery_source "
            "FROM topology_links WHERE source_device_id = ANY(?) OR target_device_id = ANY(?) ORDER BY confidence DESC, updated_at DESC LIMIT 200",
            (device_ids, device_ids),
        ).fetchall()]
        dev_set = set(device_ids)
        neighbor_ids = sorted({  str(l.get(k) or "") for l in links for k in ("source_device_id", "target_device_id")  if l.get(k) and str(l.get(k)) not in dev_set })
        if neighbor_ids:
            nodes.extend(dict(r) for r in conn.execute("SELECT id, hostname, ip_address, site, site_id, role FROM devices WHERE id = ANY(?)", (neighbor_ids,)).fetchall())
    affected_set = set(device_ids)
    nodes = [{**n, "impact_scope": "affected" if str(n.get("id") or "") in affected_set else "neighbor"} for n in nodes]
    root_alert = next(
        (a for a in incident.get("alerts", []) if a.get("is_root")),
        next((a for a in incident.get("alerts", []) if str(a.get("id") or "") == str(incident.get("root_cause_alert_id") or "")), None),
    )
    evidence = []
    if root_alert:
        evidence.append(f"Root alert: {root_alert.get('title') or root_alert.get('message') or root_alert.get('id')}")
    if links:
        evidence.append(f"Topology evidence: {len(links)} related link(s)")
    if incident.get("source"):
        evidence.append(f"Alert source: {incident.get('source')}")
    degree: dict[str, int] = defaultdict(int)
    for l in links:
        for f in ("source_device_id", "target_device_id"):
            did = str(l.get(f) or "").strip()
            if did:
                degree[did] += 1
    scores: dict[str, int] = {}
    for n in nodes:
        nid = str(n.get("id") or "").strip()
        if not nid:
            continue
        role = str(n.get("role") or "").lower()
        rw = 30 if "core" in role else 20 if any(v in role for v in ("distribution", "aggregation", "汇聚")) else 10 if any(v in role for v in ("firewall", "router", "load", "出口", "路由")) else 0
        scores[nid] = degree.get(nid, 0) * 10 + rw
    if root_alert and root_alert.get("device_id"):
        rid = str(root_alert["device_id"])
        scores[rid] = scores.get(rid, 0) + 40
    root_cand_id = max(scores, key=scores.get) if scores else None
    root_cand = next((n for n in nodes if str(n.get("id") or "") == root_cand_id), None)
    if root_cand:
        evidence.append(f"Topology heuristic candidate: {root_cand.get('hostname') or root_cand_id} ({scores.get(root_cand_id, 0)} points from alert, role, and link degree)")
    site_ids = sorted({str(n.get("site_id") or "") for n in nodes if n.get("site_id")})
    site_names = sorted({str(n.get("site") or "") for n in nodes if n.get("site")})
    site_contacts: list[dict[str, Any]] = []
    biz_systems: set[str] = set()
    biz_units: set[str] = set()
    biz_owners: set[str] = set()
    data_gaps: list[str] = []
    if site_ids:
        if {"id", "site_name", "contact_name", "contact_phone", "contact_email"}.issubset(_table_columns(conn, "sites")):
            for r in conn.execute("SELECT id, site_name, contact_name, contact_phone, contact_email FROM sites WHERE id = ANY(?)", (site_ids,)).fetchall():
                it = dict(r)
                if it.get("site_name"):
                    site_names.append(str(it["site_name"]))
                if any(it.get(k) for k in ("contact_name", "contact_phone", "contact_email")):
                    site_contacts.append({
                        "site_id": it.get("id"), "site_name": it.get("site_name") or it.get("id"),
                        "name": it.get("contact_name") or "", "phone": it.get("contact_phone") or "", "email": it.get("contact_email") or "",
                    })
        else:
            data_gaps.append("Site contact details are unavailable in the current CMDB snapshot.")
        if {"site_id", "business_system", "department", "owner", "business_level", "status"}.issubset(_table_columns(conn, "vlan_business_bindings")):
            for r in conn.execute(
                "SELECT business_system, department, owner, business_level FROM vlan_business_bindings WHERE site_id = ANY(?) AND COALESCE(status, 'active') = 'active'",
                (site_ids,),
            ).fetchall():
                biz_systems.add(str(r["business_system"] or "").strip())
                biz_units.add(str(r["department"] or "").strip())
                biz_owners.add(str(r["owner"] or "").strip())
        else:
            data_gaps.append("No VLAN business binding data is available for the affected site scope.")
    if not site_names:
        data_gaps.append("Affected devices do not have a user-defined site mapping.")
    if not biz_systems:
        data_gaps.append("No active business-system binding is configured for the affected sites.")
    return {
        "incident_id": incident_id_value,
        "nodes": nodes,
        "links": links,
        "summary": {
            "affected_devices": len(device_ids), "incident_devices": len(device_ids),
            "topology_nodes": len(nodes), "related_links": len(links), "topology_available": bool(links),
        },
        "inference": {
            "root_cause_alert_id": incident.get("root_cause_alert_id"),
            "candidate_device_id": root_cand_id,
            "candidate_hostname": root_cand.get("hostname") if root_cand else None,
            "candidate_score": scores.get(root_cand_id) if root_cand_id else None,
            "method": "topology_role_alert_heuristic",
            "confidence": "high" if root_alert and links and root_cand_id else "medium" if root_alert or links else "low",
            "evidence": evidence,
            "disclaimer": "The candidate is an evidence-based topology heuristic, not a confirmed root cause; an operator must verify it.",
        },
        "business_impact": {
            "sites": sorted(set(site_names)),
            "services": sorted(v for v in biz_systems if v),
            "business_units": sorted(v for v in biz_units if v),
            "owners": sorted(v for v in biz_owners if v),
            "contacts": site_contacts,
            "confidence": "high" if biz_systems and site_contacts else "medium" if biz_systems or site_contacts else "low",
            "data_gaps": data_gaps or ["Business impact is derived from current CMDB relationships and may be incomplete."],
        },
    }

def update_incident_status(conn, incident_id_value: str, status: str, actor: str) -> dict[str, Any] | None:
    status_val = status.lower().strip()
    if status_val not in {"acknowledged", "investigating", "resolved"}:
        raise ValueError("Unsupported incident status")
    if not conn.execute("SELECT id FROM monitoring_incidents WHERE id = ?", (incident_id_value,)).fetchone():
        return None
    now = utc_now_iso()
    if status_val == "resolved":
        conn.execute("UPDATE monitoring_incidents SET status = 'resolved', resolved_at = COALESCE(resolved_at, ?), updated_at = ? WHERE id = ?", (now, now, incident_id_value))
        _append_timeline(conn, incident_id_value, "incident_resolved", actor, "Incident resolved", {"status": status_val})
        conn.execute(
            "UPDATE alert_events SET resolved_at = COALESCE(resolved_at, ?), workflow_status = 'resolved', updated_at = ? "
            "WHERE id IN (SELECT alert_id FROM monitoring_incident_alerts WHERE incident_id = ?) AND resolved_at IS NULL",
            (now, now, incident_id_value),
        )
    else:
        conn.execute(
            "UPDATE monitoring_incidents SET status = ?, acknowledged_by = COALESCE(acknowledged_by, ?), acknowledged_at = COALESCE(acknowledged_at, ?), updated_at = ? WHERE id = ?",
            (status_val, actor, now, now, incident_id_value),
        )
        _append_timeline(conn, incident_id_value, f"incident_{status_val}", actor, f"Incident status changed to {status_val}", {"status": status_val})
        conn.execute(
            "UPDATE alert_events SET workflow_status = ?, ack_by = COALESCE(ack_by, ?), ack_at = COALESCE(ack_at, ?), updated_at = ? "
            "WHERE id IN (SELECT alert_id FROM monitoring_incident_alerts WHERE incident_id = ?) AND resolved_at IS NULL",
            (status_val, actor, now, now, incident_id_value),
        )
    _sync_ticket_source_status(conn, incident_id_value, status_val)
    conn.commit()
    return get_incident(conn, incident_id_value, sync=False)

def assign_incident(conn, incident_id_value: str, assignee: str) -> dict[str, Any] | None:
    if not conn.execute("SELECT id FROM monitoring_incidents WHERE id = ?", (incident_id_value,)).fetchone():
        return None
    now = utc_now_iso()
    conn.execute("UPDATE monitoring_incidents SET assigned_to = ?, updated_at = ? WHERE id = ?", (assignee, now, incident_id_value))
    conn.execute(
        "UPDATE alert_events SET assignee = ?, updated_at = ? WHERE id IN (SELECT alert_id FROM monitoring_incident_alerts WHERE incident_id = ?)",
        (assignee, now, incident_id_value),
    )
    _append_timeline(conn, incident_id_value, "incident_assigned", assignee, f"Incident assigned to {assignee}", {"assignee": assignee})
    conn.commit()
    return get_incident(conn, incident_id_value, sync=False)

def recommend_incident_playbooks(conn, incident_id_value: str) -> dict[str, Any] | None:
    incident = get_incident(conn, incident_id_value, sync=False)
    if incident is None:
        return None
    device_id = str(incident.get("primary_device_id") or "").strip()
    dev_row = conn.execute("SELECT id, hostname, platform, vendor FROM devices WHERE id = ?", (device_id,)).fetchone() if device_id else None
    device = dict(dev_row) if dev_row else None
    if not device:
        return {"incident_id": incident_id_value, "device": None, "items": [], "message": "No primary device is available for platform-bound recommendations."}
    from api.playbooks.scenarios import _all_scenarios, _normalize_playbook_platform, resolve_platform_phases
    platform = _normalize_playbook_platform(device.get("platform"), device.get("vendor"))
    inc_text = " ".join(str(incident.get(f) or "") for f in ("title", "summary", "source")).lower()
    markers = {
        "reachability": ("offline", "unreachable", "snmp", "ssh", "ping", "probe", "connect", "采集", "连通"),
        "hardware": ("fan", "power", "temperature", "hardware", "风扇", "电源", "温度"),
        "routing": ("bgp", "ospf", "route", "routing", "路由", "邻居"),
        "interface": ("interface", "port", "link", "flap", "error", "接口", "链路"),
    }
    matched_domains = [k for k, vals in markers.items() if any(v in inc_text for v in vals)]
    recs: list[dict[str, Any]] = []
    for sc in _all_scenarios():
        sc_id = str(sc.get("id") or "").strip()
        if not sc_id:
            continue
        try:
            phases, resolved_platform = resolve_platform_phases(sc.get("platform_phases") or {}, platform, device.get("vendor"))
        except KeyError:
            continue
        pre_check = phases.get("pre_check") or []
        if phases.get("execute") or not pre_check:
            continue
        sc_text = " ".join(str(sc.get(f) or "") for f in ("id", "name", "description", "name_zh", "description_zh", "category")).lower()
        dom = next((d for d in matched_domains if any(m in sc_text for m in markers[d])), None)
        score = (100 if dom else 10) + (20 if sc_id == "domestic-readonly-inspection" and "reachability" in matched_domains else 0)
        recs.append({
            "scenario_id": sc_id,
            "name": sc.get("name") or sc_id,
            "name_zh": sc.get("name_zh") or sc.get("name") or sc_id,
            "description": sc.get("description") or "",
            "description_zh": sc.get("description_zh") or sc.get("description") or "",
            "category": sc.get("category") or "Operations",
            "risk": str(sc.get("risk") or "low").lower(),
            "platform": resolved_platform,
            "vendor": device.get("vendor") or "",
            "device_id": device_id,
            "device_hostname": device.get("hostname") or device_id,
            "read_only": True, "execution_allowed": False, "manual_execution_allowed": True,
            "command_count": len(pre_check), "matched_domain": dom,
            "reason": f"Matches the incident signal domain: {dom}." if dom else "Platform-compatible read-only checks are available; execution still requires an explicit automation workflow.",
            "score": score,
        })
    recs.sort(key=lambda it: (-int(it.get("score") or 0), str(it.get("name") or "")))
    return {
        "incident_id": incident_id_value,
        "device": {"id": device_id, "hostname": device.get("hostname") or device_id, "platform": platform, "vendor": device.get("vendor") or ""},
        "matched_domains": matched_domains,
        "items": recs[:5],
        "policy": {
            "read_only_only": True, "automatic_execution": False, "manual_execution": True,
            "message": "Only platform-compatible read-only Playbooks are shown. Configuration Playbooks must continue through the change-order approval workflow.",
        },
    }
