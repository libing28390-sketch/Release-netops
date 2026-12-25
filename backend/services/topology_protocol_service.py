"""Protocol evidence collection for the evidence-first topology graph."""
from __future__ import annotations
import hashlib
import ipaddress
import json
import re
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services.topology_graph_service import normalize_observation
PROTOCOL_CATEGORIES = ("ospf", "isis", "bgp", "routing_table", "interface_description", "stp")
_INVALID_TARGETS = {"0.0.0.0", "::", "0", "none", "null", "-", "self", "local"}
_VALID_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{2,128}")
_DESC_TARGET_RE = re.compile(r"(?:to|uplink|downlink|upstream|downstream|peer|parent|child)\s*[:=\-]?\s*([A-Za-z0-9_.:/-]+)", re.IGNORECASE)
_HIER_DESC_RE = re.compile(r"\b(parent|child|uplink|downlink|upstream|downstream|to[-_ ]?(core|agg|aggregation|access|fw|firewall|isp|wan|mpls))\b")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_TARGET_FIELDS = {
    "routing_table": ("next_hop", "nexthop", "gateway", "via"),
    "interface_description": ("neighbor", "neighbor_id", "remote_device", "remote_hostname", "peer"),
    "stp": ("neighbor", "neighbor_id", "designated_bridge", "root_bridge", "remote_device"),
}
_DEFAULT_TARGET_FIELDS = (
    "neighbor", "neighbor_id", "neighbor_ip", "peer", "peer_ip", "peer_address",
    "bgp_neighbor", "bgp_neigh", "address", "ip", "ip_address", "remote_address",
    "remote_router_id", "router_id", "remote_system_id", "system_id",
)

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _value(record: dict[str, Any], *names: str) -> Any:
    normalized = {_NON_ALNUM_RE.sub("", str(k).lower()): v for k, v in record.items()}
    for name in names:
        val = normalized.get(_NON_ALNUM_RE.sub("", name.lower()))
        if val not in (None, ""):
            return val
    return ""

def _valid_target(value: Any, local_ip: str = "") -> str:
    text = str(value or "").strip()
    if not text or text.lower() in _INVALID_TARGETS or (local_ip and text == str(local_ip).strip()):
        return ""
    try:
        ipaddress.ip_address(text)
    except ValueError:
        if not _VALID_ID_RE.fullmatch(text):
            return ""
    return text

def _description_target(record: dict[str, Any]) -> str:
    desc = str(_value(record, "description", "desc", "interface_description") or "")
    m = _DESC_TARGET_RE.search(desc) if desc else None
    return m.group(1) if m else ""

def _target_identity(category: str, record: dict[str, Any], local_ip: str) -> tuple[str, str]:
    target = _value(record, *_TARGET_FIELDS.get(category, _DEFAULT_TARGET_FIELDS))
    if not target and category == "interface_description":
        target = _description_target(record)
    target = _valid_target(target, local_ip)
    if not target:
        return "", ""
    try:
        ipaddress.ip_address(target)
        return target, target
    except ValueError:
        return target, ""

def _build_device_lookup(conn: Any) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    by_ip: dict[str, str] = {}
    by_host: dict[str, str] = {}
    by_sn: dict[str, str] = {}
    for row in conn.execute("SELECT id, hostname, ip_address, sn FROM devices").fetchall():
        did = str(row["id"])
        dip = str(row["ip_address"] or "").strip().lower()
        host = str(row["hostname"] or "").strip()
        sn = str(row["sn"] or "").strip().lower()
        if dip:
            by_ip.setdefault(dip, did)
        if host:
            by_host.setdefault(host, did)
        if sn:
            by_sn.setdefault(sn, did)
    return by_ip, by_host, by_sn

def _resolve_target_device(conn: Any, identity: str, ip: str, _lookup: tuple[dict[str, str], dict[str, str], dict[str, str]] | None = None) -> str | None:
    if not identity and not ip:
        return None
    by_ip, by_host, by_sn = _lookup if _lookup is not None else _build_device_lookup(conn)
    id_text = str(identity or "").strip()
    id_lower = id_text.lower()
    ip_lower = str(ip or "").strip().lower()
    return (
        (by_ip.get(ip_lower) if ip_lower else None)
        or (by_ip.get(id_lower) if id_lower else None)
        or (by_host.get(id_text) if id_text else None)
        or (by_sn.get(id_lower) if id_lower else None)
    )

def _category_relation(category: str, record: dict[str, Any]) -> tuple[str, str, str]:
    if category in {"ospf", "isis", "bgp"}:
        session_type = str(_value(record, "session_type", "type", "external") or "").lower()
        local_as = _value(record, "local_as", "local_asn", "localas")
        remote_as = _value(record, "asn", "remote_as", "remote_asn", "neigh_as")
        is_ext = session_type in {"ebgp", "external", "ebgp_multihop"}
        if category == "bgp" and not is_ext and local_as and remote_as:
            try:
                is_ext = int(str(local_as)) != int(str(remote_as))
            except (TypeError, ValueError):
                is_ext = False
        rel = "WAN" if (category == "bgp" and is_ext) else "L3_NEIGHBOR"
        return rel, rel, "undirected"
    if category == "routing_table":
        return "LOGICAL", "ROUTE_NEXT_HOP", "directed"
    if category == "stp":
        return "L2_NEIGHBOR", "STP_ADJACENCY", "undirected"
    if category == "interface_description":
        desc = str(_value(record, "description", "desc", "interface_description") or "").lower()
        semantic = "HIERARCHICAL" if _HIER_DESC_RE.search(desc) else ""
        return ("HIERARCHICAL" if semantic else "UNKNOWN"), semantic, ("directed" if semantic else "undirected")
    return "UNKNOWN", "", "undirected"

def normalize_protocol_records(device: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, Any]]:
    source_id = str(device.get("id") or "")
    local_ip = str(device.get("ip_address") or "")
    collected_at = str(payload.get("collected_at") or _now())
    normalized_rows: list[dict[str, Any]] = []
    for cat_res in payload.get("categories") or ():
        category = str(cat_res.get("key") or "").strip().lower()
        if category not in PROTOCOL_CATEGORIES or not cat_res.get("success", True):
            continue
        for raw_rec in cat_res.get("records") or ():
            record = dict(raw_rec or {})
            identity, target_ip = _target_identity(category, record, local_ip)
            if not identity:
                continue
            relation_type, semantic_relation, direction = _category_relation(category, record)
            src_intf = str(_value(record, "interface", "local_interface", "source_interface", "port") or "")
            tgt_intf = str(_value(record, "remote_interface", "target_interface", "neighbor_interface") or "")
            meta_raw = {
                "category": category,
                "state": _value(record, "state", "status", "peer_state", "session_state"),
                "role": _value(record, "role", "stp_role"),
                "instance": _value(record, "instance", "mst_instance", "vlan"),
                "area": _value(record, "area", "area_id"),
                "level": _value(record, "level", "isis_level"),
                "prefix": _value(record, "prefix", "network", "destination"),
                "metric": _value(record, "metric", "cost"),
                "remote_as": _value(record, "asn", "remote_as", "remote_asn"),
                "session_type": _value(record, "session_type", "type", "external"),
                "description": _value(record, "description", "desc", "interface_description"),
            }
            graph_obs = normalize_observation({
                "source_device_id": source_id, "target_device_id": None,
                "target_identity": identity, "target_ip": target_ip,
                "source_interface": src_intf, "target_interface": tgt_intf,
                "protocol": "routing" if category == "routing_table" else category,
                "relation_type": relation_type, "semantic_relation": semantic_relation,
                "direction": direction,
                "metadata": {k: v for k, v in meta_raw.items() if v not in (None, "")},
                "observed_at": collected_at,
            }, _ts=collected_at)
            normalized_rows.append({
                "source_device_id": source_id, "target_device_id": None,
                "target_identity": identity, "target_ip": target_ip,
                "source_interface": src_intf, "target_interface": tgt_intf,
                "protocol": graph_obs["protocol"],
                "relation_type": graph_obs["relation_type"],
                "direction": graph_obs["direction"],
                "semantic_relation": graph_obs.get("semantic_relation") or "",
                "observation": {
                    "category": category,
                    "metadata": graph_obs.get("metadata") or {},
                    "source_interface": graph_obs.get("source_interface") or "",
                    "target_interface": graph_obs.get("target_interface") or "",
                },
                "confidence": 0.75 if category in {"ospf", "isis", "bgp"} else 0.6,
                "observed_at": collected_at,
                "collector": "operational_data_service",
            })
    return normalized_rows

def persist_protocol_observations( device: dict[str, Any], observations: list[dict[str, Any]],  *, run_id: str | None = None, protocols: list[str] | None = None,) -> int:
    source_device_id = str(device.get("id") or "")
    tenant_id = str(device.get("tenant_id") or "tenant-default")
    now = _now()
    protocol_set = {str(p or "").strip().lower() for p in (protocols or ()) if str(p or "").strip()}
    protocol_set.update(str(i.get("protocol") or "").strip().lower() for i in observations if str(i.get("protocol") or "").strip())
    collected_protocols = sorted(protocol_set)
    if not source_device_id or not collected_protocols:
        return 0
    with get_db_connection() as conn:
        device_lookup = _build_device_lookup(conn) if observations else ({}, {}, {})
        rows_by_id: dict[str, tuple[Any, ...]] = {}
        for item in observations:
            stable = "|".join([
                tenant_id, source_device_id, str(item.get("protocol") or ""),
                str(item.get("target_identity") or ""), str(item.get("target_ip") or ""),
                str(item.get("source_interface") or ""), str(item.get("target_interface") or ""),
                str(item.get("relation_type") or ""),
            ])
            obs_id = "protocol_obs_" + hashlib.sha256(stable.encode()).hexdigest()[:32]
            target_device_id = _resolve_target_device( conn, str(item.get("target_identity") or ""), str(item.get("target_ip") or ""), device_lookup,)
            item["target_device_id"] = target_device_id
            obs_at = item.get("observed_at") or now
            rows_by_id[obs_id] = (
                obs_id, tenant_id, run_id, source_device_id, target_device_id,
                item.get("target_identity") or "", item.get("target_ip") or "",
                item.get("source_interface") or "", item.get("target_interface") or "",
                item.get("protocol") or "", item.get("relation_type") or "UNKNOWN",
                item.get("direction") or "undirected",
                json.dumps({**(item.get("observation") or {}), "semantic_relation": item.get("semantic_relation") or ""}, ensure_ascii=False),
                float(item.get("confidence") or 0), obs_at, obs_at, now, now,
            )
        if rows_by_id:
            upsert_sql = """
                INSERT INTO topology_protocol_observations (
                    id, tenant_id, discovery_run_id, source_device_id, target_device_id,
                    target_identity, target_ip, source_interface, target_interface,
                    protocol, relation_type, direction, observation_json, confidence,
                    status, first_seen, last_seen, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    discovery_run_id = excluded.discovery_run_id, target_device_id = excluded.target_device_id,
                    target_identity = excluded.target_identity, target_ip = excluded.target_ip,
                    source_interface = excluded.source_interface, target_interface = excluded.target_interface,
                    relation_type = excluded.relation_type, direction = excluded.direction,
                    observation_json = excluded.observation_json, confidence = excluded.confidence,
                    status = 'active', last_seen = excluded.last_seen, is_active = 1, updated_at = excluded.updated_at
            """
            fn = getattr(conn, "execute_values_batch", None)
            if callable(fn):
                fn(upsert_sql, list(rows_by_id.values()))
            else:
                conn.executemany(upsert_sql, list(rows_by_id.values()))
        active_ids = sorted(rows_by_id)
        if active_ids:
            conn.execute(
                "UPDATE topology_protocol_observations SET is_active = 0, status = 'stale', updated_at = ? "
                "WHERE tenant_id = ? AND source_device_id = ? AND protocol = ANY(?) AND NOT (id = ANY(?))",
                (now, tenant_id, source_device_id, collected_protocols, active_ids),
            )
        else:
            conn.execute(
                "UPDATE topology_protocol_observations SET is_active = 0, status = 'stale', updated_at = ? "
                "WHERE tenant_id = ? AND source_device_id = ? AND protocol = ANY(?)",
                (now, tenant_id, source_device_id, collected_protocols),
            )
        conn.commit()
    return len(observations)

def collect_protocol_evidence( device: dict[str, Any], *, run_id: str | None = None, platform_action_session: Any = None,) -> dict[str, Any]:
    from services.operational_data_service import collect_operational_data
    try:
        payload = collect_operational_data(
            device, categories=list(PROTOCOL_CATEGORIES),
            policy_override_categories=set(PROTOCOL_CATEGORIES),
            _platform_action_session=platform_action_session,
        )
        observations = normalize_protocol_records(device, payload)
        collected_protocols = [
            ("routing" if str(i.get("key") or "") == "routing_table" else str(i.get("key") or "").lower())
            for i in payload.get("categories") or () if i.get("success")
        ]
        count = persist_protocol_observations(device, observations, run_id=run_id, protocols=collected_protocols)
        return {
            "success": True, "observations_count": count,
            "protocols": sorted({str(i.get("protocol") or "") for i in observations}),
            "categories": [
                {"key": i.get("key"), "success": bool(i.get("success")), "count": int(i.get("count") or 0), "parse_status": i.get("parse_status")}
                for i in payload.get("categories") or ()
            ],
        }
    except Exception as exc:
        return {"success": False, "observations_count": 0, "protocols": [], "error": str(exc)[:500]}

def get_active_protocol_observations(*, tenant_id: str = "tenant-default") -> list[dict[str, Any]]:
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT source_device_id, target_device_id, target_identity, target_ip, "
            "source_interface, target_interface, protocol, relation_type, direction, "
            "observation_json, confidence, last_seen "
            "FROM topology_protocol_observations WHERE tenant_id = ? AND is_active = 1 ORDER BY last_seen DESC",
            (tenant_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                obs = json.loads(item.pop("observation_json") or "{}")
            except Exception:
                obs = {}
            result.append({**item, "observation": obs})
        return result
