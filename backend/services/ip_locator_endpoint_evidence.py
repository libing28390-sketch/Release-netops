"""Read-only lookup for current, authorized SNMP endpoint location evidence."""
from __future__ import annotations
import json
from datetime import datetime, timedelta
from typing import Any
from database import get_db_connection
from services import ipam_discovery_service as discovery
_LOCATION_BASES = {"same_device_vlan_mac_access", "scoped_vlan_mac_access"}
_PHYSICAL_IF_TYPES = {"physical", "ethernet", "ethernet_port", "port", "access"}
_IF_PROOF_KEYS = ( "id", "interface_name", "interface_type", "switchport_mode", "access_vlan",  "native_vlan", "allowed_vlans", "admin_status", "oper_status", "last_seen",)

def _id(v: Any) -> str:
    return str(v or "").strip()

def _authorized_ids(vals: set[str] | list[str] | tuple[str, ...] | None) -> set[str]:
    return {_id(v) for v in vals if _id(v)} if vals is not None else set()

def _requested_vrf(vrf: str) -> tuple[str, bool]:
    val = _id(vrf).lower()
    return ("", True) if val in {"", "default", "global"} else (_id(vrf), False)

def _iso_utc(v: Any) -> tuple[str, datetime | None]:
    parsed, st = discovery._parse_time(v)
    return (parsed.isoformat(), parsed) if (parsed and st == "valid") else ("", None)

def _is_within_window(v: Any, now: datetime, window: timedelta) -> bool:
    _, stamp = _iso_utc(v)
    return stamp is not None and timedelta(0) <= now - stamp <= window

def _scope_matches(row: dict[str, Any], *, tenant_id: str, site_id: str, authorized_device_ids: set[str], start_device_id: str) -> bool:
    src = _id(row.get("source_device_id"))
    return bool(_id(row.get("tenant_id")) == tenant_id and (not site_id or _id(row.get("site_id")) == site_id)
                and src and src in authorized_device_ids and (not start_device_id or src == start_device_id))

def _validate_args(target_ip: str, tenant_id: str, site_id: str, start_device_id: str, network_domain_id: str, authorized_device_ids):
    norm_ip, tenant, site, start, allowed = ( discovery._normalized_ip(target_ip), _id(tenant_id), _id(site_id), _id(start_device_id), _authorized_ids(authorized_device_ids),)
    if not norm_ip or not tenant or not allowed or _id(network_domain_id) or (start and start not in allowed):
        return None
    return norm_ip, tenant, site, start, allowed

def _load_statuses(conn, collector: str, device_ids: set[str]) -> dict[str, dict[str, Any]]:
    if not device_ids:
        return {}
    marks = ", ".join("?" for _ in device_ids)
    rows = conn.execute(
        f"SELECT device_id, status, transport, source, last_success_at, coverage_total, coverage_supported, metadata_json "
        f"FROM device_collection_status WHERE collector = ? AND device_id IN ({marks})",
        (collector, *sorted(device_ids)),
    ).fetchall()
    return {_id(r["device_id"]): dict(r) for r in rows}

def _metadata(v: Any) -> dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        parsed = json.loads(str(v or "{}"))
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}

def _arp_transport_is_proven(row: dict[str, Any], status: dict[str, Any]) -> bool:
    run_id = _id(row.get("source_run_id"))
    return bool(
        _id(status.get("status")).lower() == "success" and _id(status.get("transport")).lower() == "snmp"
        and _id(status.get("source")) == "arp_sweep" and _id(row.get("source_status")).lower() == "success"
        and _id(row.get("coverage_status")).lower() == "complete"
        and row.get("coverage_complete") in (True, 1, "1", "true", "True")
        and run_id and _id(_metadata(status.get("metadata_json")).get("collection_run_id")) == run_id
    )

def _mac_status_is_proven(status: dict[str, Any]) -> bool:
    try:
        tot, sup = int(status.get("coverage_total") or 0), int(status.get("coverage_supported") or 0)
    except (TypeError, ValueError):
        return False
    return bool(_id(status.get("status")).lower() == "success" and _id(status.get("transport")).lower() == "snmp"
                and _id(status.get("source")) == "endpoint_fact_sweep" and tot > 0 and sup > 0)

def _arp_evidence_item(item: dict[str, Any], *, ip: str, mac: str, vlan: str, vrf_ctx: str, current: bool = False) -> dict[str, Any]:
    src = _id(item.get("source_device_id"))
    dev_name = _id(item.get("source_device_name") or src)
    base = {
        "observation_id": _id(item.get("observation_id") or item.get("id")), "device_id": src, "source_device_id": src,
        "device": dev_name, "source_device": dev_name, "interface": _id(item.get("source_interface_name") or item.get("interface_name")),
        "ip": ip, "mac": mac, "vlan": str(vlan), "site_id": _id(item.get("site_id")), "vrf_id": _id(item.get("vrf_id")),
        "vrf_context_status": vrf_ctx, "observed_at": _id(item.get("observed_at")),
    }
    if current:
        base.update({
            "generation": int(item.get("generation") or 0), "context_source": _id(item.get("context_source")),
            "context_type": _id(item.get("context_type")), "local_context_key": _id(item.get("local_context_key")),
            "address_space_id": _id(item.get("address_space_id")),
        })
    return base

def _current_cross_device_fdb_path( conn, *, arp: dict[str, Any], first_fdb: dict[str, Any], allowed: set[str], tenant: str, mac: str, vlan: str,) -> list[dict[str, Any]] | None:
    """Follow a strictly scoped, fresh, physical tagged VLAN path."""
    from core.interface_utils import normalize_interface_name
    from services.vlan_discovery_service import parse_vlan_values
    site, space, now, max_age = _id(arp.get("site_id")), _id(arp.get("address_space_id")), discovery._utc_now(), timedelta(seconds=300)
    if (not site or not space or arp.get("scope_status") != "resolved"
            or arp.get("source_vrf_context_status") not in {"global", "vrf"}
            or (_id(arp.get("source_device_id")) and _id(arp.get("source_device_id")) != _id(first_fdb.get("source_device_id")))
            or discovery._normalized_mac(arp.get("mac")) != mac or discovery._normalize_vlan_number(arp.get("vlan")) != vlan
            or not _is_within_window(arp.get("observed_at"), now, max_age)):
        return None
    target_vlan = int(vlan)
    pkey = lambda v: normalize_interface_name(_id(v)).strip().lower()
    iface_cache: dict[str, dict[str, list[dict[str, Any]]]] = {}
    link_cache: dict[str, list[dict[str, Any]]] = {}
    def get_links(dev_id: str) -> list[dict[str, Any]]:
        if dev_id not in link_cache:
            rows = conn.execute( "SELECT row_to_json(t) AS row_data FROM topology_links t WHERE source_device_id = ? OR target_device_id = ?",  (dev_id, dev_id),).fetchall()
            parsed: list[dict[str, Any]] = []
            for r in rows:
                row_d = dict(r) if isinstance(r, dict) or hasattr(r, "keys") else {"row_data": r[0]}
                data = row_d["row_data"] if "row_data" in row_d else row_d
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict):
                    parsed.append(data)
            link_cache[dev_id] = parsed
        return link_cache[dev_id]
    def interface(dev_id: str, port: str) -> dict[str, Any] | None:
        if dev_id not in iface_cache:
            idx: dict[str, list[dict[str, Any]]] = {}
            for raw in conn.execute(
                "SELECT id, interface_name, interface_type, switchport_mode, access_vlan, native_vlan, allowed_vlans, "
                "admin_status, oper_status, last_seen FROM interfaces WHERE device_id = ?", (dev_id,),
            ).fetchall():
                r = dict(raw)
                idx.setdefault(pkey(r.get("interface_name")), []).append(r)
            iface_cache[dev_id] = idx
        rows = iface_cache[dev_id].get(pkey(port), [])
        if len(rows) != 1:
            return None
        r = rows[0]
        if (_id(r.get("interface_type")).lower() not in _PHYSICAL_IF_TYPES or _id(r.get("oper_status")).lower() != "up"
                or _id(r.get("admin_status")).lower() != "up" or not _is_within_window(r.get("last_seen"), now, max_age)):
            return None
        return r
    def tagged(r: dict[str, Any] | None) -> bool:
        nat = discovery._normalize_vlan_number(r.get("native_vlan")) if r else ""
        return bool(r and _id(r.get("switchport_mode")).lower() == "trunk" and target_vlan in parse_vlan_values(r.get("allowed_vlans")) and nat and nat != vlan)
    visited, path, current, ingress = set(), [], first_fdb, ""
    for _ in range(16):
        dev, port = _id(current.get("source_device_id")), _id(current.get("switch_port"))
        if (not dev or dev in visited or dev not in allowed or not port or pkey(port) == pkey(ingress)
                or _id(current.get("tenant_id")) != tenant or _id(current.get("site_id")) != site
                or _id(current.get("address_space_id")) != space or current.get("scope_status") != "resolved"
                or discovery._normalized_mac(current.get("mac")) != mac or discovery._normalize_vlan_number(current.get("vlan")) != vlan
                or _id(current.get("entry_type")).lower() != "dynamic" or not current.get("coverage_complete")
                or current.get("path_ambiguity") or current.get("virtual_gateway_mac")
                or _id(current.get("evidence_status")) != "recent" or _id(current.get("timestamp_status")) != "valid"
                or not _is_within_window(current.get("observed_at"), now, max_age)):
            return None
        visited.add(dev)
        row = interface(dev, port)
        if row is None:
            return None
        rec = {**current, "interface_proof": {k: _id(row.get(k)) for k in _IF_PROOF_KEYS}}
        path.append(rec)
        cls = _id(current.get("path_classification"))
        if cls == "access_edge":
            if _id(row.get("switchport_mode")).lower() != "access" or discovery._normalize_vlan_number(row.get("access_vlan")) != vlan:
                return None
            if any(_id(lk.get("status")).lower() in {"up", "degraded"}
                   and any(_id(lk.get(f"{s}_device_id")) == dev and pkey(lk.get(f"{s}_port_normalized") or lk.get(f"{s}_port")) == pkey(port)
                           for s in ("source", "target")) for lk in get_links(dev)):
                return None
            return path if len(path) > 1 else None
        if cls != "trunk_tagged_interface" or not tagged(row):
            return None
        links = []
        for lk in get_links(dev):
            for side, other in (("source", "target"), ("target", "source")):
                if _id(lk.get(f"{side}_device_id")) != dev or pkey(lk.get(f"{side}_port_normalized") or lk.get(f"{side}_port")) != pkey(port):
                    continue
                st = _id(lk.get("status")).lower()
                if st == "degraded":
                    return None
                if st != "up":
                    continue
                if (_id(lk.get("link_kind")).lower() != "physical" or _id(lk.get("discovery_source")).lower() not in {"lldp", "cdp"}
                        or lk.get("is_inferred") or lk.get("is_unmanaged") or not _id(lk.get("id"))
                        or lk.get("source_aggregation_name") or lk.get("target_aggregation_name")
                        or not _is_within_window(lk.get("last_seen"), now, max_age)):
                    return None
                links.append((lk, other))
        if len(links) != 1:
            return None
        lk, other = links[0]
        next_dev, ingress = _id(lk.get(f"{other}_device_id")), _id(lk.get(f"{other}_port_normalized") or lk.get(f"{other}_port"))
        if not next_dev or next_dev not in allowed or next_dev in visited or not ingress:
            return None
        remote = interface(next_dev, ingress)
        if not tagged(remote):
            return None
        rec["transit"] = {"link_id": _id(lk.get("id")), "last_seen": _id(lk.get("last_seen")), "next_device_id": next_dev,
                          "next_port": ingress, "remote_interface": {k: _id(remote.get(k)) for k in _IF_PROOF_KEYS}}
        nxt = [c for c in discovery._current_fdb_endpoint_projection(conn, device_id=next_dev, target_mac=mac)
               if discovery._normalized_mac(c.get("mac")) == mac and discovery._normalize_vlan_number(c.get("vlan")) == vlan]
        if len(nxt) != 1:
            return None
        current = nxt[0]
    return None

def _resolve_current_vrf_id(conn, tenant: str, requested: str) -> str | None:
    rows = conn.execute("SELECT id FROM vrfs WHERE tenant_id = ? AND (id = ? OR LOWER(TRIM(vrf_name)) = LOWER(?))", (tenant, requested, requested)).fetchall()
    ids = {_id(r["id"]) for r in rows if _id(r["id"])}
    return next(iter(ids)) if len(ids) == 1 else None

def _select_current_arp_scope(rows: list[dict[str, Any]], requested_vrf: str, is_default: bool) -> list[dict[str, Any]] | None:
    selected = []
    for row in rows:
        src, eff = _id(row.get("source_vrf_context_status")).lower() or "unknown", _id(row.get("vrf_context_status")).lower() or "unknown"
        scope, space, vrf_id = _id(row.get("scope_status")), _id(row.get("address_space_id")), _id(row.get("vrf_id"))
        if scope == "conflict" or row.get("ip_mac_conflict"):
            return None
        if src == "global" and eff == "explicit_global" and scope == "resolved" and space and not vrf_id:
            if is_default:
                selected.append(row)
        elif src == "vrf" and eff == "explicit_vrf" and scope == "resolved" and space and vrf_id:
            if not is_default and vrf_id == requested_vrf:
                selected.append(row)
        elif src == eff == "unknown" and scope == "scope_pending" and not space and not vrf_id and is_default:
            selected.append(row)
        else:
            return None
    return selected

def _current_facts_are_compatible(arp: dict[str, Any], fdb: dict[str, Any]) -> bool:
    if _id(fdb.get("entry_type")).lower() != "dynamic":
        return False
    if arp.get("scope_status") == "resolved":
        return bool(fdb.get("scope_status") == "resolved" and _id(arp.get("address_space_id"))  and _id(arp.get("address_space_id")) == _id(fdb.get("address_space_id")))
    return bool(arp.get("scope_status") == fdb.get("scope_status") == "scope_pending"
                and arp.get("source_vrf_context_status") == fdb.get("source_vrf_context_status") == "unknown"
                and not arp.get("address_space_id") and not fdb.get("address_space_id"))

def _current_fact_is_fresh(row: dict[str, Any], now: datetime) -> bool:
    return _is_within_window(row.get("observed_at"), now, timedelta(seconds=300))

def find_current_endpoint_evidence(
    target_ip: str, *, tenant_id: str, site_id: str = "", vrf: str = "default",
    authorized_device_ids: set[str] | list[str] | tuple[str, ...] | None = None,
    start_device_id: str = "", network_domain_id: str = "", conn=None,
) -> dict[str, Any] | None:
    """Resolve an endpoint from current ARP/FDB generations without history."""
    validated = _validate_args(target_ip, tenant_id, site_id, start_device_id, network_domain_id, authorized_device_ids)
    if not validated:
        return None
    norm_ip, tenant, site, start, allowed = validated
    req_vrf, is_default = _requested_vrf(vrf)
    owns_conn, db = conn is None, (conn if conn is not None else get_db_connection())
    try:
        if owns_conn:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if not is_default and (req_vrf := _resolve_current_vrf_id(db, tenant, req_vrf)) is None:
            return None
        now, allowed_ids = discovery._utc_now(), sorted(allowed)
        marks = ", ".join("?" for _ in allowed_ids)
        arp_sources = db.execute(
            f"SELECT DISTINCT o.source_device_id FROM ipam_current_endpoint_observations AS o "
            f"JOIN ipam_endpoint_collection_states AS s ON s.device_id = o.source_device_id AND s.observation_source = o.observation_source "
            f"AND s.context_source = o.context_source AND s.context_type = o.context_type AND s.local_context_key = o.local_context_key "
            f"AND s.last_success_generation = o.generation JOIN devices AS d ON d.id = o.source_device_id "
            f"WHERE o.observation_source = 'arp' AND o.ip_address = CAST(? AS inet) AND o.source_device_id IN ({marks}) "
            f"AND COALESCE(NULLIF(btrim(d.tenant_id), ''), 'tenant-default') = ? AND (? = '' OR COALESCE(d.site_id, '') = ?) "
            f"ORDER BY o.source_device_id",
            (norm_ip, *allowed_ids, tenant, site, site),
        ).fetchall()
        if not arp_sources:
            return None
        scoped_arps: list[dict[str, Any]] = []
        for src in arp_sources:
            src_dev = _id(src.get("source_device_id"))
            if not src_dev or (start and src_dev != start):
                continue
            rows = [r for r in discovery._current_endpoint_projection(db, device_id=src_dev, observation_source="arp", target_ip=norm_ip)
                    if discovery._normalized_ip(r.get("ip")) == norm_ip
                    and _scope_matches(r, tenant_id=tenant, site_id=site, authorized_device_ids=allowed, start_device_id=start)]
            if not rows:
                return None
            scoped_arps.extend(rows)
        relevant = _select_current_arp_scope(scoped_arps, req_vrf, is_default)
        if relevant is None or len(relevant) != 1:
            return None
        arp = relevant[0]
        src_dev, mac, vlan = _id(arp.get("source_device_id")), discovery._normalized_mac(arp.get("mac")), discovery._normalize_vlan_number(arp.get("vlan"))
        eff_ctx = _id(arp.get("vrf_context_status")).lower() or "unknown"
        if (not mac or not vlan or discovery._is_virtual_gateway_mac(mac) or not arp.get("coverage_complete")
                or _id(arp.get("evidence_status")).lower() != "recent" or _id(arp.get("timestamp_status")).lower() != "valid"
                or not _current_fact_is_fresh(arp, now)):
            return None
        fdb_rows = [
            r for r in discovery._current_fdb_endpoint_projection(db, device_id=src_dev, target_mac=mac)
            if _id(r.get("source_device_id")) == src_dev and _id(r.get("tenant_id")) == tenant and (not site or _id(r.get("site_id")) == site)
            and discovery._normalized_mac(r.get("mac")) == mac and discovery._normalize_vlan_number(r.get("vlan")) == vlan
            and all(_id(r.get(k)) == _id(arp.get(k)) for k in ("context_source", "context_type", "local_context_key"))
        ]
        if len(fdb_rows) != 1 or not _current_facts_are_compatible(arp, fdb_rows[0]) or not _current_fact_is_fresh(fdb_rows[0], now):
            return None
        fdb, fdb_path = fdb_rows[0], [fdb_rows[0]]
        if _id(fdb.get("path_classification")).lower() != "access_edge":
            cross = _current_cross_device_fdb_path(db, arp=arp, first_fdb=fdb, allowed=allowed, tenant=tenant, mac=mac, vlan=vlan)
            if not cross:
                return None
            fdb_path, fdb = cross, cross[-1]
        term_dev = _id(fdb.get("source_device_id"))
        if (not fdb.get("coverage_complete") or _id(fdb.get("evidence_status")).lower() != "recent"
                or _id(fdb.get("timestamp_status")).lower() != "valid" or fdb.get("path_ambiguity")
                or fdb.get("virtual_gateway_mac") or _id(fdb.get("path_classification")).lower() != "access_edge"
                or not _id(fdb.get("switch_port"))):
            return None
        from core.interface_utils import normalize_interface_name
        pkey = normalize_interface_name(_id(fdb.get("switch_port"))).strip().lower()
        if_rows = [dict(r) for r in db.execute(
            "SELECT interface_name, interface_type, switchport_mode, access_vlan, admin_status, oper_status FROM interfaces WHERE device_id = ?", (term_dev,),
        ).fetchall() if normalize_interface_name(_id(r.get("interface_name"))).strip().lower() == pkey]
        if len(if_rows) != 1:
            return None
        iface = if_rows[0]
        if (_id(iface.get("interface_type")).lower() not in _PHYSICAL_IF_TYPES or _id(iface.get("switchport_mode")).lower() != "access"
                or discovery._normalize_vlan_number(iface.get("access_vlan")) != vlan
                or _id(iface.get("admin_status")).lower() in {"down", "shutdown", "admin_down", "administratively down"}
                or _id(iface.get("oper_status")).lower() in {"down", "notpresent", "lowerlayerdown"}):
            return None
        stamps = [s for s, _ in (_iso_utc(arp.get("observed_at")), _iso_utc(fdb.get("observed_at"))) if s]
        for h in fdb_path:
            for obs in (h.get("observed_at"), (h.get("interface_proof") or {}).get("last_seen"),
                        (h.get("transit") or {}).get("last_seen"), ((h.get("transit") or {}).get("remote_interface") or {}).get("last_seen")):
                if (st := _iso_utc(obs)[0]):
                    stamps.append(st)
        return {
            "location": {"device_id": term_dev, "device": _id(fdb.get("switch_name") or fdb.get("source_device_name") or term_dev),
                         "port": _id(fdb.get("switch_port")), "mac": mac, "vlan": str(vlan)},
            "arp_evidence": [_arp_evidence_item(arp, ip=norm_ip, mac=mac, vlan=vlan, vrf_ctx=eff_ctx, current=True)],
            "fdb_evidence": [{
                "observation_id": _id(h.get("observation_id") or h.get("id")), "context_source": _id(h.get("context_source")),
                "context_type": _id(h.get("context_type")), "local_context_key": _id(h.get("local_context_key")),
                "device_id": _id(h.get("source_device_id")), "interface": _id(h.get("switch_port")), "mac": mac, "vlan": str(vlan),
                "entry_type": _id(h.get("entry_type")), "path_classification": _id(h.get("path_classification")),
                "path_evidence": _id(h.get("path_evidence")), "address_space_id": _id(h.get("address_space_id")),
                "generation": int(h.get("generation") or 0), "observed_at": _id(h.get("observed_at")),
                **({"interface_proof": h["interface_proof"]} if h.get("interface_proof") else {}),
                **({"transit": h["transit"]} if h.get("transit") else {}),
            } for h in fdb_path],
            "evidence_collected_at": min(stamps) if stamps else "", "vrf_context_status": eff_ctx,
            "source_device_ids": sorted({_id(h.get("source_device_id")) for h in fdb_path} | {src_dev}),
            "collection_source": _id(arp.get("context_source")),
        }
    finally:
        if owns_conn:
            db.close()

def _current_snmp_mac_rows(conn, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mac_rows = [r for r in rows if r.get("source_type") == "mac" and discovery._normalized_mac(r.get("mac")) and _id(r.get("source_device_id"))]
    statuses = _load_statuses(conn, "mac_table", {_id(r.get("source_device_id")) for r in mac_rows})
    cur_by_dev: dict[str, dict[str, set[tuple[str, str, str, str]]]] = {}
    out: list[dict[str, Any]] = []
    for row in mac_rows:
        dev, mac = _id(row.get("source_device_id")), discovery._normalized_mac(row.get("mac"))
        if not _mac_status_is_proven(statuses.get(dev, {})):
            continue
        if dev not in cur_by_dev:
            cur_by_dev[dev] = {}
            for raw in conn.execute(
                "SELECT device_id, mac_address, interface_name, vlan_id, last_updated FROM mac_table "
                "WHERE device_id = ? AND LOWER(regexp_replace(mac_address, '[^0-9a-fA-F]', '', 'g')) = ?", (dev, mac.replace(":", "")),
            ).fetchall():
                item = dict(raw)
                rmac, (parsed, pst) = discovery._normalized_mac(item.get("mac_address")), discovery._parse_time(item.get("last_updated"))
                if rmac and parsed and pst == "valid":
                    cur_by_dev[dev].setdefault(rmac, set()).add((_id(item.get("interface_name")), discovery._normalize_vlan_number(item.get("vlan_id")), parsed.isoformat(), rmac))
        parsed, pst = discovery._parse_time(row.get("source_observed_at"))
        if parsed and pst == "valid" and (_id(row.get("interface_name")), discovery._normalize_vlan_number(row.get("vlan")), parsed.isoformat(), mac) in cur_by_dev[dev].get(mac, set()):
            out.append(row)
    return out

def _vrf_matches(item: dict[str, Any], requested_vrf: str, is_default: bool) -> bool:
    src = _id(item.get("source_vrf_context_status")).lower() or "unknown"
    eff = _id(item.get("vrf_context_status")).lower() or src
    if is_default:
        return (eff == "explicit_global" and not _id(item.get("vrf_id"))) if src == "explicit_global" else (
            src == "unknown" and eff == "unknown" and _id(item.get("switch_location_basis")) == "same_device_vlan_mac_access"
        )
    return src == "explicit_vrf" and eff == "explicit_vrf" and _id(item.get("vrf_id")) == requested_vrf

def endpoint_source_device_ids(
    target_ip: str, *, tenant_id: str, site_id: str = "", vrf: str = "default",
    authorized_device_ids: set[str] | list[str] | tuple[str, ...] | None = None,
    start_device_id: str = "", network_domain_id: str = "",
) -> list[str]:
    validated = _validate_args(target_ip, tenant_id, site_id, start_device_id, network_domain_id, authorized_device_ids)
    if not validated:
        return []
    norm_ip, tenant, site, start, allowed = validated
    conn = get_db_connection()
    try:
        return sorted({_id(r.get("source_device_id")) for r in discovery._load_projected_observations(conn, ip=norm_ip)
                       if r.get("source_type") == "arp" and discovery._normalized_ip(r.get("ip")) == norm_ip
                       and _scope_matches(r, tenant_id=tenant, site_id=site, authorized_device_ids=allowed, start_device_id=start)})
    finally:
        conn.close()

def find_endpoint_evidence(
    target_ip: str, *, tenant_id: str, site_id: str = "", vrf: str = "default",
    authorized_device_ids: set[str] | list[str] | tuple[str, ...] | None = None,
    start_device_id: str = "", network_domain_id: str = "", conn=None,
) -> dict[str, Any] | None:
    """Find one current, authorized physical endpoint location from SNMP evidence."""
    validated = _validate_args(target_ip, tenant_id, site_id, start_device_id, network_domain_id, authorized_device_ids)
    if not validated:
        return None
    norm_ip, tenant, site, start, allowed = validated
    req_vrf, is_default = _requested_vrf(vrf)
    owns_conn, db = conn is None, (conn if conn is not None else get_db_connection())
    try:
        arp_rows = [r for r in discovery._load_projected_observations(db, ip=norm_ip)
                    if r.get("source_type") == "arp" and discovery._normalized_ip(r.get("ip")) == norm_ip
                    and _scope_matches(r, tenant_id=tenant, site_id=site, authorized_device_ids=allowed, start_device_id=start)]
        if not arp_rows:
            return None
        now, window = discovery._utc_now(), timedelta(minutes=discovery._recent_minutes())
        cur_arps = [r for r in arp_rows if _id(r.get("timestamp_status")).lower() == "valid" and _is_within_window(r.get("source_observed_at"), now, window)]
        if not cur_arps:
            return None
        arp_sites = {_id(r.get("site_id")) for r in cur_arps}
        mac_set = sorted({m for r in cur_arps if (m := discovery._normalized_mac(r.get("mac")))})
        mac_rows = _current_snmp_mac_rows(db, [
            r for mac in mac_set for r in discovery._load_projected_observations(db, mac=mac)
            if r.get("source_type") == "mac" and discovery._normalized_mac(r.get("mac")) == mac
            and _scope_matches(r, tenant_id=tenant, site_id=site, authorized_device_ids=allowed, start_device_id="")
            and _id(r.get("site_id")) in arp_sites
        ])
        arp_statuses = _load_statuses(db, "arp", {_id(r.get("source_device_id")) for r in cur_arps})
        if any(not _arp_transport_is_proven(r, arp_statuses.get(_id(r.get("source_device_id")), {})) for r in cur_arps):
            return None
        dec_arp = [i for i in discovery._decorate_observations([*cur_arps, *mac_rows], db, now, {})
                   if i.get("source_type") == "arp" and discovery._normalized_ip(i.get("ip")) == norm_ip]
        if len(dec_arp) != len(cur_arps) or any(
            i.get("evidence_status") != "recent" or i.get("timestamp_status") != "valid"
            or not _scope_matches(i, tenant_id=tenant, site_id=site, authorized_device_ids=allowed, start_device_id=start)
            for i in dec_arp
        ):
            return None
        macs, vlans, sites = ({discovery._normalized_mac(i.get("mac")) for i in dec_arp},
                              {discovery._normalize_vlan_number(i.get("vlan")) for i in dec_arp},
                              {_id(i.get("site_id")) for i in dec_arp})
        if "" in macs or len(macs) != 1 or "" in vlans or len(vlans) != 1 or "" in sites or len(sites) != 1:
            return None
        locations: set[tuple[str, str]] = set()
        for item in dec_arp:
            sw, port = _id(item.get("switch_id")), _id(item.get("switch_port"))
            if (not _vrf_matches(item, req_vrf, is_default) or item.get("switch_location_status") != "matched"
                    or _id(item.get("switch_location_basis")) not in _LOCATION_BASES or not port or not sw or sw not in allowed):
                return None
            locations.add((sw, port))
        if len(locations) != 1:
            return None
        sw_id, port = next(iter(locations))
        mac_val, vlan_val = next(iter(macs)), next(iter(vlans))
        ctx_set = {_id(i.get("source_vrf_context_status")).lower() or "unknown" for i in dec_arp}
        ts_list = [ts for i in dec_arp for v in (i.get("observed_at"), i.get("mac_observed_at")) for _, ts in [_iso_utc(v)] if ts]
        return {
            "location": {"device_id": sw_id, "device": _id(dec_arp[0].get("switch_name") or sw_id), "port": port, "mac": mac_val, "vlan": vlan_val},
            "arp_evidence": [
                _arp_evidence_item(i, ip=norm_ip, mac=mac_val, vlan=vlan_val, vrf_ctx=_id(i.get("source_vrf_context_status")).lower() or "unknown")
                for i in sorted(dec_arp, key=lambda v: (_id(v.get("source_device_id")), _id(v.get("observation_id") or v.get("id"))))
            ],
            "evidence_collected_at": min(ts_list).isoformat() if ts_list else "",
            "vrf_context_status": "unknown" if "unknown" in ctx_set else ("explicit_global" if is_default else "explicit_vrf"),
            "source_device_ids": sorted({_id(i.get("source_device_id")) for i in dec_arp}),
        }
    finally:
        if owns_conn:
            db.close()
