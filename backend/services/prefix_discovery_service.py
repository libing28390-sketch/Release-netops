"""Discover and classify IP prefixes from read-only device evidence."""
from __future__ import annotations
import ipaddress
import json
import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from core.interface_utils import normalize_interface_name
from database import get_db_connection
from database.core import execute_values_batch
from services.collection_plan_service import should_collect
from services.ipam_address_space_service import ensure_vrf_address_space
from services.ipam_service import ( _allowed_prefix_filter,  _cross_site_reuse_condition,  _pending_cross_site_duplicate_condition,  _prefix_hierarchy_scope_key,  build_prefix_filter_clause,  is_non_routable_ipam_network,  rebuild_prefixes_hierarchy,)
from services.read_only_collection_adapter import collect_read_only_evidence
from services.vlan_discovery_service import is_svi_interface
CLASSIFICATION_RULE_VERSION = "prefix-classification-v1"
ALLOWED_NETWORK_TYPES = frozenset({  "management", "transit", "loopback", "user_access", "network_service",  "wan", "vpn", "vip", "unclassified", })
_GATEWAY_ROLE_PRIORITY = { "gateway": 100, "router": 95, "core": 90, "distribution": 85, "dist": 85,  "aggregation": 80, "l3switch": 75, "switch": 50, "access": 20,}
_PREFIX_LOOKUP_COLS = "id, manual_override, source_type, network_type, classification_confidence"

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _json(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True, default=str)

def _table_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute( "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?",  (table_name,),).fetchall()
    return {str(r[0]) for r in rows}

def _first(record: dict[str, Any], *keys: str) -> str:
    folded = {str(k).lower(): v for k, v in record.items()}
    for k in keys:
        v = folded.get(k.lower())
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""

def _interface_network(record: dict[str, Any]) -> tuple[str, str] | None:
    addr = _first(record, "ip_address", "primary_ip", "main_ip", "ip", "address", "ipv4_address", "ipv6_address")
    pref = _first(record, "prefix", "network", "cidr", "subnet")
    mask = _first(record, "netmask", "mask", "prefix_length", "prefixlen")
    raw = pref if "/" in pref else (f"{addr}/{mask}" if addr and "/" not in addr and mask else addr)
    if "/" not in raw or not raw:
        return None
    try:
        net = ipaddress.ip_interface(raw).network
    except ValueError:
        try:
            net = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            return None
    return str(net), str(net.version)

def _loopback_host_network(record: dict[str, Any], interface: str) -> str | None:
    name = str(interface or '').strip().lower()
    if not (name.startswith('loopback') or name.startswith('lo')):
        return None
    addr = _first(record, "ip_address", "primary_ip", "main_ip", "ip", "address", "ipv4_address", "ipv6_address")
    if not addr or '/' in addr:
        return None
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return None
    return f"{ip}/{32 if ip.version == 4 else 128}"

def _route_network(record: dict[str, Any]) -> tuple[str, str] | None:
    rt = _first(record, "protocol", "route_type", "type", "code").lower()
    if rt and not any(t in rt for t in ("connected", "direct", "local", "interface")):
        return None
    raw = _first(record, "prefix", "network", "destination", "route", "cidr")
    if "/" not in raw:
        return None
    try:
        net = ipaddress.ip_network(raw, strict=False)
    except ValueError:
        return None
    return str(net), str(net.version)

def _record_vlan(record: dict[str, Any], interface: str = "") -> str:
    val = _first(record, "vlan_id", "vlan", "vlanid", "outer_vlan", "vlan_tag")
    if val and (m := re.search(r"\d+", val)):
        return m.group(0)
    m = re.search(r"(?:vlan|irb|bvi)[-_]?(\d+)", str(interface or ""), re.IGNORECASE)
    return m.group(1) if m else ""

def _classify_candidate(candidate: dict[str, Any]) -> tuple[str, float, list[str]]:
    evidence = candidate.get("evidence") or []
    interfaces = [str(item.get("interface") or "").lower() for item in evidence]
    names = " ".join(interfaces)
    reasons: list[str] = []
    if any(t in names for t in ("dns", "ntp", "radius", "tacacs", "wlc", "wireless", "ztp")):
        return "network_service", 0.86, ["network_service_interface"]
    if any(t in names for t in ("tunnel", "vpn", "vti", "gre", "ipsec")):
        return "vpn", 0.9, ["vpn_or_tunnel_interface"]
    if any(t in names for t in ("wan", "mpls", "cellular", "serial")):
        return "wan", 0.86, ["wan_interface"]
    if any("loopback" in i or i.startswith("lo") for i in interfaces):
        return "loopback", 0.98, ["loopback_interface"]
    prefix = ipaddress.ip_network(candidate["prefix"], strict=False)
    if (prefix.version == 4 and prefix.prefixlen in (30, 31)) or (prefix.version == 6 and prefix.prefixlen == 127):
        if any(item.get("neighbor") for item in evidence):
            return "transit", 0.95, ["point_to_point_prefix", "lldp_neighbor"]
        reasons.append("point_to_point_prefix_without_neighbor")
    if any(t in names for t in ("management", "mgmt", "oob", "me0", "mgt")) or any( i.startswith(("mge", "m-gigabitethernet", "m-ge")) for i in interfaces):
        return "management", 0.92, ["management_interface"]
    if any(i.startswith(("vlan", "irb", "bvi")) for i in interfaces):
        return "user_access", 0.78, ["svi_or_irb_interface"]
    return "unclassified", 0.25, reasons or ["insufficient_evidence"]

def _interface_role_hint(interface: str) -> str:
    name = str(interface or '').lower()
    for role, tokens in (
        ('loopback', ('loopback', 'lo')),
        ('management', ('management', 'mgmt', 'oob', 'me0', 'mgt')),
        ('vpn', ('tunnel', 'vpn', 'vti', 'gre', 'ipsec')),
        ('wan', ('wan', 'mpls', 'cellular', 'serial')),
        ('user_access', ('vlan', 'irb', 'bvi')),
        ('network_service', ('dns', 'ntp', 'radius', 'tacacs', 'wlc', 'wireless', 'ztp')),
    ):
        if any(t in name for t in tokens):
            return role
    return ''

def build_prefix_candidates( payload: dict[str, Any], *, tenant_id: str = "tenant-default", site_id: str = "", vrf_id: str = "",) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    device = payload.get("device") or {}
    device_id = str(device.get("id") or "")
    hostname = str(device.get("hostname") or device_id)
    cat_map = {str(i.get("key")): i for i in payload.get("categories") or []}
    def attach(item: dict[str, Any], raw: dict[str, Any], src: str, iface: str, neighbor: str = "") -> None:
        item["evidence"].append({  "source_type": src, "device_id": device_id, "hostname": hostname,  "interface": iface, "neighbor": neighbor, "raw": raw, })
        if vlan := _record_vlan(raw, iface):
            item["observed_vlans"].add(vlan)
        if vrf := _first(raw, "vrf", "vrf_name", "routing_instance", "virtual_router"):
            item["observed_vrfs"].add(vrf)
    def add(raw: dict[str, Any], prefix: str, src: str, iface: str = "") -> None:
        net = ipaddress.ip_network(prefix, strict=False)
        if is_non_routable_ipam_network(net):
            return
        key = (tenant_id, site_id, vrf_id, str(net.version), str(net))
        item = grouped.setdefault(key, {
            "candidate_id": f"candidate-{uuid.uuid4().hex[:12]}",
            "tenant_id": tenant_id, "site_id": site_id, "vrf_id": vrf_id,
            "prefix": str(net), "ip_version": net.version, "prefix_len": net.prefixlen,
            "evidence": [], "observed_devices": set(), "observed_interfaces": set(),
            "observed_vlans": set(), "observed_vrfs": set(),
        })
        item["observed_devices"].add(device_id)
        if iface:
            item["observed_interfaces"].add(iface)
        attach(item, raw, src, iface, _first(raw, "neighbor_name", "neighbor", "system_name"))
    for rec in cat_map.get("interfaces", {}).get("records") or []:
        if not isinstance(rec, dict):
            continue
        iface = _first(rec, "interface", "local_interface", "ifname", "name")
        if parsed := _interface_network(rec):
            add(rec, parsed[0], "interface", iface)
        elif lb := _loopback_host_network(rec, iface):
            add(rec, lb, "interface_loopback_host", iface)
    for rec in cat_map.get("routing_table", {}).get("records") or []:
        if isinstance(rec, dict) and (parsed := _route_network(rec)):
            add(rec, parsed[0], "connected_route", _first(rec, "interface", "outgoing_interface", "next_hop_interface"))
    nbr_ifaces = { _first(r, "local_interface", "interface", "local_port")  for r in (cat_map.get("neighbors", {}).get("records") or []) if isinstance(r, dict)}
    parsed_nets = {k: ipaddress.ip_network(v["prefix"], strict=False) for k, v in grouped.items()}
    for item in grouped.values():
        for ev in item["evidence"]:
            if ev["source_type"] == "interface" and (ev.get("interface") or "") in nbr_ifaces:
                ev["neighbor"] = "lldp"
    for rec in cat_map.get("arp", {}).get("records") or []:
        if not isinstance(rec, dict):
            continue
        try:
            addr = ipaddress.ip_address(_first(rec, "ip_address", "address", "ip", "ipv4_address", "ipv6_address").split("/", 1)[0])
        except ValueError:
            continue
        iface = _first(rec, "interface", "interface_name", "local_interface")
        for k, item in grouped.items():
            if addr.version == parsed_nets[k].version and addr in parsed_nets[k]:
                attach(item, rec, "arp", iface)
    for rec in cat_map.get("mac_table", {}).get("records") or []:
        if isinstance(rec, dict) and (vlan := _record_vlan(rec)):
            iface = _first(rec, "interface", "interface_name", "port")
            for item in grouped.values():
                if vlan in item["observed_vlans"]:
                    attach(item, rec, "mac_table", iface)
    for item in grouped.values():
        ntype, conf, reasons = _classify_candidate(item)
        hints = {h for ev in item['evidence'] if (h := _interface_role_hint(ev.get('interface')))}
        item['mixed_network'] = int(len(hints) > 1)
        if item['mixed_network']:
            reasons, conf = [*reasons, 'mixed_interface_roles'], min(conf, 0.65)
        item["network_type"] = ntype if ntype in ALLOWED_NETWORK_TYPES else "unclassified"
        item["confidence"] = conf
        item["classification_reasons"] = reasons
        for field in ("observed_devices", "observed_interfaces", "observed_vlans", "observed_vrfs"):
            item[field] = sorted(item[field])
    return list(grouped.values())

def _resolve_candidate_global_routing_context(conn, candidate: dict[str, Any], tenant_id: str) -> tuple[str, str]:
    """Resolve an active Global address space from explicit candidate metadata or device routing contexts."""
    explicit_space = str(candidate.get('address_space_id') or '').strip()
    if explicit_space:
        row = conn.execute(
            """SELECT id FROM ipam_address_spaces
                WHERE id = ? AND security_tenant_id = ? AND kind = 'global' AND status = 'active'""",
            (explicit_space, tenant_id),
        ).fetchone()
        if row:
            return str(row['id']), ''
        return '', 'Source candidate address space is missing, inactive, or not Global'
    dev_ids = sorted({str(v).strip() for v in (candidate.get('observed_devices') or []) if str(v or '').strip()})
    if not dev_ids:
        return '', ''
    if not {'device_id', 'context_type', 'address_space_id', 'status'}.issubset(_table_columns(conn, 'ipam_device_routing_contexts')):
        return '', ''
    rows = conn.execute(
        """SELECT DISTINCT c.address_space_id
             FROM ipam_device_routing_contexts c
             JOIN ipam_address_spaces sp ON sp.id = c.address_space_id
            WHERE c.device_id = ANY(?) AND c.status = 'active' AND c.context_type = 'global'
              AND sp.kind = 'global' AND sp.status = 'active' AND sp.security_tenant_id = ?""",
        (dev_ids, tenant_id),
    ).fetchall()
    space_ids = sorted({str(r['address_space_id'] or '').strip() for r in rows if str(r['address_space_id'] or '').strip()})
    if len(space_ids) == 1:
        return space_ids[0], ''
    if len(space_ids) > 1:
        return '', 'Observed devices map to multiple Global address spaces'
    return '', ''

def _upsert_candidate(conn, candidate: dict[str, Any], collection_run_id: str, now: str) -> tuple[str | None, str, str]:
    tenant_id = str(candidate.get('tenant_id') or '').strip()
    raw_vrf_id = str(candidate.get('vrf_id') or '').strip()
    site_id = str(candidate.get('site_id') or '').strip()
    address_space_id = persisted_vrf_id = scope_conflict = ''
    persisted_tenant_id = tenant_id or None
    if not tenant_id:
        scope_conflict = 'Source tenant context is unknown'
    elif not conn.execute('SELECT 1 FROM tenants WHERE id = ?', (tenant_id,)).fetchone():
        scope_conflict, persisted_tenant_id, tenant_id = 'Source tenant does not resolve to a CMDB tenant', None, ''
    elif raw_vrf_id:
        try:
            space = ensure_vrf_address_space(conn, vrf_id=raw_vrf_id, security_tenant_id=tenant_id)
            address_space_id, persisted_vrf_id = str(space['id']), raw_vrf_id
        except ValueError as exc:
            scope_conflict = str(exc)
    else:
        resolved_global, ctx_conflict = _resolve_candidate_global_routing_context(conn, candidate, tenant_id)
        if resolved_global:
            address_space_id = resolved_global
        else:
            scope_conflict = ctx_conflict or 'Source candidate has no explicit VRF/address-space context'
    existing, action = None, 'created'
    if address_space_id:
        mapped = conn.execute(
            f"SELECT {_PREFIX_LOOKUP_COLS} FROM prefixes WHERE address_space_id = ? AND prefix_cidr = ? ORDER BY id",
            (address_space_id, candidate['prefix']),
        ).fetchall()
        if len(mapped) == 1:
            existing, action = mapped[0], 'updated'
        elif len(mapped) > 1:
            return None, 'scope_pending', 'Multiple mapped Prefix rows share this address-space CIDR'
        else:
            legacy = conn.execute(
                """SELECT id FROM prefixes
                    WHERE address_space_id IS NULL AND prefix_cidr = ?
                      AND COALESCE(tenant_id, 'tenant-default') = ? AND COALESCE(vrf_id, '') = ?
                    ORDER BY id""",
                (candidate['prefix'], tenant_id, persisted_vrf_id),
            ).fetchall()
            if len(legacy) > 1:
                return None, 'scope_pending', 'Multiple unmapped legacy Prefix rows share this tenant/VRF/CIDR'
            if len(legacy) == 1:
                return None, 'scope_pending', 'Unmapped legacy Prefix requires explicit address-space confirmation before automatic mapping'
    elif tenant_id:
        rows = conn.execute(
            f"""SELECT {_PREFIX_LOOKUP_COLS} FROM prefixes
                 WHERE address_space_id IS NULL AND prefix_cidr = ?
                   AND COALESCE(tenant_id, 'tenant-default') = ? AND COALESCE(site_id, '') = ?
                   AND COALESCE(vrf_id, '') = ? ORDER BY updated_at DESC""",
            (candidate['prefix'], tenant_id, site_id, persisted_vrf_id),
        ).fetchall()
        if len(rows) > 1:
            return None, 'scope_pending', 'Multiple unmapped Prefix rows match this discovery candidate'
        if len(rows) == 1:
            existing, action = rows[0], 'updated'
        elif not persisted_vrf_id:
            # Avoid creating a duplicate unconfirmed prefix when this tenant/site already has a confirmed Global prefix.
            global_rows = conn.execute(
                f"""SELECT p.{_PREFIX_LOOKUP_COLS.replace(', ', ', p.')}, p.address_space_id
                      FROM prefixes p
                      JOIN ipam_address_spaces sp ON sp.id = p.address_space_id
                     WHERE p.address_space_id IS NOT NULL AND p.prefix_cidr = ?
                       AND COALESCE(p.tenant_id, 'tenant-default') = ? AND COALESCE(p.site_id, '') = ?
                       AND COALESCE(p.vrf_id, '') = '' AND COALESCE(p.is_active, 1) = 1
                       AND COALESCE(p.status, 'active') <> 'stale'
                       AND sp.kind = 'global' AND sp.status = 'active'
                     ORDER BY p.id""",
                (candidate['prefix'], tenant_id, site_id),
            ).fetchall()
            if len(global_rows) == 1:
                existing, action = global_rows[0], 'updated'
                address_space_id = str(global_rows[0]['address_space_id'] or '')
                scope_conflict = ''
            elif len(global_rows) > 1:
                return None, 'scope_pending', 'Multiple mapped Global Prefix rows share this site CIDR'
    else:
        rows = conn.execute(
            f"""SELECT {_PREFIX_LOOKUP_COLS} FROM prefixes
                 WHERE address_space_id IS NULL AND prefix_cidr = ?
                   AND tenant_id IS NULL AND COALESCE(site_id, '') = ?
                   AND COALESCE(vrf_id, '') = ? ORDER BY updated_at DESC""",
            (candidate['prefix'], site_id, persisted_vrf_id),
        ).fetchall()
        if len(rows) > 1:
            return None, 'scope_pending', 'Multiple unmapped Prefix rows match this tenantless discovery candidate'
        if len(rows) == 1:
            existing, action = rows[0], 'updated'
    net_obj = ipaddress.ip_network(candidate["prefix"], strict=False)
    ev_json = _json(candidate.get("evidence"))
    manual = bool(existing and (existing["manual_override"] or existing["source_type"] == "manual"))
    prefix_id = str(existing["id"]) if existing else f"prefix-{uuid.uuid4().hex[:12]}"
    eff_type = str(existing["network_type"] or "unclassified") if manual else candidate["network_type"]
    roles_j, devs_j = _json(candidate.get('address_roles') or []), _json(candidate["observed_devices"])
    ifs_j, vlans_j = _json(candidate["observed_interfaces"]), _json(candidate.get("observed_vlans") or [])
    vrfs_j, scores_j = _json(candidate.get("observed_vrfs") or []), _json({candidate["network_type"]: candidate["confidence"]})
    if existing:
        conn.execute(
            """UPDATE prefixes SET prefix_cidr = ?, ip_version = ?, prefix_len = ?,
                   address_space_id = COALESCE(address_space_id, ?),
                   vrf_id = CASE WHEN ? <> '' THEN ? ELSE vrf_id END,
                   network_type = ?, classification_status = ?, classification_source = ?,
                   classification_confidence = ?, classification_rule_version = ?, mixed_network = ?,
                   address_roles_json = ?, discovered_devices_json = ?, observed_interfaces_json = ?,
                   observed_vlans_json = ?, observed_vrfs_json = ?, evidence_json = ?,
                   candidate_scores_json = ?, last_seen_at = ?, miss_count = 0, is_active = 1,
                   last_observed_at = ?, updated_at = ?
                WHERE id = ?""",
            (candidate["prefix"], net_obj.version, net_obj.prefixlen, address_space_id or None, persisted_vrf_id, persisted_vrf_id,
             eff_type, "manual" if manual else "auto", "manual" if manual else "evidence",
             float(existing["classification_confidence"] or 0) if manual else candidate["confidence"],
             CLASSIFICATION_RULE_VERSION, int(candidate.get('mixed_network') or 0),
             roles_j, devs_j, ifs_j, vlans_j, vrfs_j, ev_json, scores_j, now, now, now, prefix_id),
        )
        if not manual and str(existing["network_type"] or "unclassified") != eff_type:
            conn.execute(
                """INSERT INTO prefix_classification_history
                   (id, prefix_id, collection_run_id, previous_type, next_type, confidence, source, evidence_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'evidence', ?, ?)""",
                (f"prefix-classification-{uuid.uuid4().hex[:12]}", prefix_id, collection_run_id,
                 str(existing["network_type"] or "unclassified"), eff_type, candidate["confidence"], ev_json, now),
            )
    else:
        conn.execute(
            """INSERT INTO prefixes (
                   id, prefix, prefix_cidr, ip_version, prefix_len, address_space_id, vrf_id, site_id, tenant_id, status, name, network_type,
                   traceable, source_type, source_ref, confidence, last_observed_at,
                   classification_status, classification_source, classification_confidence,
                   classification_rule_version, manual_override, mixed_network,
                   address_roles_json, discovered_devices_json, observed_interfaces_json,
                   observed_vlans_json, observed_vrfs_json, evidence_json, candidate_scores_json,
                   first_seen_at, last_seen_at, miss_count, is_active, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', '', ?, 1, 'discovery', ?, ?, ?, 'auto', 'evidence', ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)""",
            (prefix_id, candidate["prefix"], candidate["prefix"], net_obj.version, net_obj.prefixlen, address_space_id or None,
             persisted_vrf_id or None, site_id or None, persisted_tenant_id, eff_type,
             collection_run_id, candidate["confidence"], now, candidate["confidence"],
             CLASSIFICATION_RULE_VERSION, int(candidate.get('mixed_network') or 0),
             roles_j, devs_j, ifs_j, vlans_j, vrfs_j, ev_json, scores_j, now, now, now, now),
        )
    return prefix_id, action, scope_conflict

def _infer_discovered_gateway(conn, candidate: dict[str, Any], *, expected_vrf_id: str) -> tuple[str, str, str] | None:
    try:
        network = ipaddress.ip_network(str(candidate.get("prefix") or ""), strict=False)
    except ValueError:
        return None
    expected_vrf = str(expected_vrf_id or '').strip()
    dev_ids = [str(v) for v in (candidate.get("observed_devices") or []) if str(v or "").strip()]
    if_names = {normalize_interface_name(str(v or "")).strip().lower() for v in (candidate.get("observed_interfaces") or []) if str(v or "").strip()}
    if not expected_vrf or not dev_ids or not if_names:
        return None
    if not {"id", "device_id", "interface_name", "primary_ip", "ip_address", "ip_prefix_length", "interface_type", "is_l3", "vrf_id"}.issubset(_table_columns(conn, "interfaces")):
        return None
    if not {"id", "hostname", "role"}.issubset(_table_columns(conn, "devices")):
        return None
    rows = conn.execute(
        """SELECT i.id, i.device_id, i.interface_name, i.primary_ip, i.ip_address,
                  i.ip_prefix_length, i.interface_type, i.is_l3, i.vrf_id, d.hostname, d.role
             FROM interfaces i LEFT JOIN devices d ON d.id = i.device_id
            WHERE i.device_id = ANY(?)""",
        (dev_ids,),
    ).fetchall()
    hits: list[tuple[tuple[int, int, int], tuple[str, str, str]]] = []
    for row in rows:
        if str(row['vrf_id'] or '').strip() != expected_vrf:
            continue
        if_name = str(row["interface_name"] or "").strip()
        if normalize_interface_name(if_name).strip().lower() not in if_names:
            continue
        if not is_svi_interface(if_name) and str(row["interface_type"] or "").strip().lower() not in {"svi", "vlanif"}:
            continue
        raw_ip = str(row["primary_ip"] or row["ip_address"] or "").strip()
        if not raw_ip:
            continue
        try:
            addr = ipaddress.ip_interface(raw_ip).ip if "/" in raw_ip else ipaddress.ip_address(raw_ip)
            plen = ipaddress.ip_interface(raw_ip).network.prefixlen if "/" in raw_ip else int(row["ip_prefix_length"])
            if ipaddress.ip_network(f"{addr}/{plen}", strict=False) != network:
                continue
        except (TypeError, ValueError):
            continue
        pri = _GATEWAY_ROLE_PRIORITY.get(str(row["role"] or "").strip().lower(), 0)
        hits.append(((pri, int(bool(row["is_l3"])), -int(addr)), (str(addr), str(row["device_id"] or ""), str(row["id"] or ""))))
    return max(hits, key=lambda x: x[0])[1] if hits else None

def _bind_discovered_gateway(conn, prefix_id: str, candidate: dict[str, Any], now: str) -> bool:
    if not {"id", "gateway", "gateway_device_id", "gateway_interface_id", "manual_override", "source_type", "updated_at", "address_space_id", "vrf_id"}.issubset(_table_columns(conn, "prefixes")):
        return False
    cur = conn.execute(
        "SELECT gateway, gateway_device_id, gateway_interface_id, address_space_id, vrf_id, manual_override, source_type FROM prefixes WHERE id = ?",
        (prefix_id,),
    ).fetchone()
    if not cur or not str(cur['address_space_id'] or '').strip():
        return False
    space = conn.execute("SELECT kind, vrf_id FROM ipam_address_spaces WHERE id = ?", (str(cur['address_space_id']).strip(),)).fetchone()
    if not space or str(space['kind'] or '') != 'vrf' or not str(space['vrf_id'] or '').strip() or str(space['vrf_id']) != str(cur['vrf_id'] or ''):
        return False
    if bool(cur["manual_override"]) or str(cur["source_type"] or "").lower() == "manual":
        return False
    if any(str(cur[k] or "").strip() for k in ("gateway", "gateway_device_id", "gateway_interface_id")):
        return False
    binding = _infer_discovered_gateway(conn, candidate, expected_vrf_id=str(space['vrf_id']))
    if not binding:
        return False
    gw, dev_id, if_id = binding
    conn.execute(
        "UPDATE prefixes SET gateway = ?, gateway_device_id = ?, gateway_interface_id = ?, updated_at = ?, revision = revision + 1 WHERE id = ?",
        (gw, dev_id, if_id, now, prefix_id),
    )
    return True

def _derive_address_roles(conn, candidate: dict[str, Any], *, vip_cache: dict[str, list] | None = None, lease_cache: dict[str, list] | None = None) -> list[dict[str, Any]]:
    net = ipaddress.ip_network(candidate['prefix'], strict=False)
    tid = str(candidate['tenant_id'] or '')
    roles: list[dict[str, Any]] = []
    if vip_cache is not None and tid in vip_cache:
        vip_rows = vip_cache[tid]
    else:
        vip_rows = (
            conn.execute("SELECT address, vip_type, status FROM ipam_vips WHERE COALESCE(tenant_id, 'tenant-default') = ?", (tid,)).fetchall()
            if {"address", "vip_type", "status", "tenant_id"}.issubset(_table_columns(conn, "ipam_vips")) else []
        )
        if vip_cache is not None:
            vip_cache[tid] = vip_rows
    for row in vip_rows:
        try:
            addr = ipaddress.ip_address(str(row['address']))
        except ValueError:
            continue
        if addr.version == net.version and addr in net:
            roles.append({'address': str(addr), 'address_role': str(row['vip_type'] or 'service_vip'), 'status': str(row['status'] or 'active')})
    if lease_cache is not None and tid in lease_cache:
        lease_rows = lease_cache[tid]
    else:
        lease_rows = (
            conn.execute(
                "SELECT address, mac_address, hostname, dhcp_server, lease_state FROM ipam_dhcp_leases WHERE COALESCE(tenant_id, 'tenant-default') = ? AND COALESCE(lease_state, 'active') NOT IN ('released', 'deprecated')",
                (tid,),
            ).fetchall()
            if {"address", "mac_address", "hostname", "dhcp_server", "lease_state", "tenant_id"}.issubset(_table_columns(conn, "ipam_dhcp_leases")) else []
        )
        if lease_cache is not None:
            lease_cache[tid] = lease_rows
    for row in lease_rows:
        try:
            addr = ipaddress.ip_address(str(row['address']))
        except ValueError:
            continue
        if addr.version == net.version and addr in net:
            roles.append({
                'address': str(addr), 'address_role': 'dhcp_lease', 'status': str(row['lease_state'] or 'active'),
                'mac_address': str(row['mac_address'] or ''), 'hostname': str(row['hostname'] or ''),
                'dhcp_server': str(row['dhcp_server'] or ''),
            })
    return roles

def persist_prefix_candidates(candidates: list[dict[str, Any]], *, collection_run_id: str | None = None) -> dict[str, Any]:
    run_id = collection_run_id or f"prefix-discovery-{uuid.uuid4().hex[:12]}"
    now = _now()
    conn = get_db_connection()
    created = updated = scope_pending = 0
    scope_conflicts: list[dict[str, str]] = []
    vip_cache: dict[str, list] = {}
    lease_cache: dict[str, list] = {}
    obs_by_key: dict[tuple[str, str, str, str], tuple] = {}
    affected_scopes: set[tuple] = set()
    try:
        for candidate in candidates:
            candidate = {**candidate, 'address_roles': _derive_address_roles(conn, candidate, vip_cache=vip_cache, lease_cache=lease_cache)}
            prefix_id, action, scope_conflict = _upsert_candidate(conn, candidate, run_id, now)
            if not prefix_id:
                scope_pending += 1
                scope_conflicts.append({
                    'prefix': str(candidate.get('prefix') or ''), 'tenant_id': str(candidate.get('tenant_id') or ''),
                    'site_id': str(candidate.get('site_id') or ''), 'reason': scope_conflict or 'Address-space target is ambiguous',
                })
                continue
            updated += int(action == 'updated')
            created += int(action != 'updated')
            if scope_conflict:
                scope_pending += 1
                scope_conflicts.append({
                    'prefix': str(candidate.get('prefix') or ''), 'tenant_id': str(candidate.get('tenant_id') or ''),
                    'site_id': str(candidate.get('site_id') or ''), 'reason': scope_conflict,
                })
            ps = conn.execute('SELECT site_id, address_space_id, tenant_id, vrf_id FROM prefixes WHERE id = ?', (prefix_id,)).fetchone()
            if ps:
                affected_scopes.add(_prefix_hierarchy_scope_key(dict(ps)))
            if ps and ps['address_space_id'] and str(ps['site_id'] or '') == str(candidate.get('site_id') or ''):
                _bind_discovered_gateway(conn, prefix_id, candidate, now)
            for ev in candidate.get("evidence") or []:
                dev_id, src_type = ev.get("device_id") or "", ev.get("source_type") or ""
                obs_by_key[(prefix_id, dev_id, src_type, candidate["prefix"])] = (
                    f"prefix-observation-{uuid.uuid4().hex[:12]}", prefix_id, run_id,
                    dev_id, src_type, candidate["prefix"], _json(ev), candidate["confidence"], now, now,
                )
        if obs_by_key:
            execute_values_batch(
                conn,
                """INSERT INTO prefix_observations
                       (id, prefix_id, collection_run_id, source_device_id, source_type,
                        observed_value, evidence_json, confidence, first_seen_at, last_seen_at,
                        miss_count, is_active)
                   VALUES %s
                   ON CONFLICT(prefix_id, source_device_id, source_type, observed_value)
                   DO UPDATE SET collection_run_id = excluded.collection_run_id,
                       evidence_json = excluded.evidence_json, confidence = excluded.confidence,
                       last_seen_at = excluded.last_seen_at, miss_count = 0, is_active = 1""",
                list(obs_by_key.values()),
                template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,1)",
            )
        if affected_scopes:
            rebuild_prefixes_hierarchy(conn, scope_keys=affected_scopes, commit=False)
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return {
            "ok": True, "collection_run_id": run_id, "created": created, "updated": updated,
            "scope_pending": scope_pending, "scope_conflicts": scope_conflicts, "count": len(candidates),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _normalise_device_ids(value: Any) -> tuple[set[str], bool]:
    if value is None:
        return set(), False
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return set(), False
        try:
            value = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return set(), True
    if not isinstance(value, (list, tuple, set)):
        return set(), True
    dev_ids, unknown = set(), False
    for item in value:
        if isinstance(item, (str, int)) and str(item).strip():
            dev_ids.add(str(item).strip())
        else:
            unknown = True
    return dev_ids, unknown

def _normalise_covered_device_ids(value: Any) -> set[str]:
    if isinstance(value, (str, int)):
        value = [value]
    if value is None:
        return set()
    try:
        return {str(i).strip() for i in value if isinstance(i, (str, int)) and str(i).strip()}
    except TypeError:
        return set()

def age_missing_prefixes( *, collection_run_id: str, started_at: str, covered_device_ids: set[str] | list[str] | tuple[str, ...] | None = None,) -> int:
    """Age only prefixes whose complete owner set was covered by this run."""
    covered_ids = _normalise_covered_device_ids(covered_device_ids)
    if not covered_ids:
        return 0
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """SELECT id, miss_count, discovered_devices_json FROM prefixes
                WHERE COALESCE(source_type, '') = 'discovery' AND COALESCE(manual_override, 0) = 0
                  AND COALESCE(last_seen_at, '') < ? AND COALESCE(is_active, 1) = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM prefix_observations co
                       WHERE co.prefix_id = prefixes.id AND co.collection_run_id = ?
                  )""",
            (started_at, collection_run_id),
        ).fetchall()
        if not rows:
            return 0
        candidate_ids = [str(r["id"]) for r in rows]
        obs_owners: dict[str, tuple[set[str], bool]] = {}
        for obs in conn.execute( "SELECT prefix_id, source_device_id FROM prefix_observations WHERE prefix_id = ANY(?)",  (candidate_ids,),).fetchall():
            pid = str(obs["prefix_id"] or "")
            oids, unk = obs_owners.setdefault(pid, (set(), False))
            src = str(obs["source_device_id"] or "").strip()
            if src:
                oids.add(src)
            else:
                unk = True
            obs_owners[pid] = (oids, unk)
        now = _now()
        updates: list[tuple[int, int, str, str, str]] = []
        for row in rows:
            d_ids, d_unk = _normalise_device_ids(row["discovered_devices_json"])
            o_ids, o_unk = obs_owners.get(str(row["id"]), (set(), False))
            owners = d_ids | o_ids
            if d_unk or o_unk or not owners or not owners.issubset(covered_ids):
                continue
            mc = int(row["miss_count"] or 0) + 1
            stale = mc >= 3
            updates.append((mc, 0 if stale else 1, "stale" if stale else "active", now, str(row["id"])))
        if updates:
            execute_values_batch(
                conn,
                """UPDATE prefixes AS p
                      SET miss_count = v.mc, is_active = v.act, status = v.st, updated_at = v.ts
                     FROM (VALUES %s) AS v(mc, act, st, ts, id)
                    WHERE p.id = v.id""",
                updates,
                template="(%s::integer,%s::integer,%s,%s,%s)",
            )
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return len(updates)
    finally:
        conn.close()

def get_prefix_classification_summary(
    *, site: str = 'all', status: str = 'all', q: str = '', family: str = 'all',
    allowed_prefix_ids: list[str] | None = None,
) -> dict[str, Any]:
    from services.ipam_read_cache import get_or_load, normalize_prefix_scope_key
    def _load() -> dict[str, Any]:
        conn = get_db_connection()
        try:
            where_sql, params = build_prefix_filter_clause(site=site, status=status, q=q, family=family, classification='all')
            allowed_sql, allowed_params = _allowed_prefix_filter(allowed_prefix_ids)
            reuse_cond, reuse_p = _cross_site_reuse_condition(allowed_prefix_ids)
            pg_cond, pg_p = _pending_cross_site_duplicate_condition(allowed_prefix_ids)
            pr_cond, pr_p = _pending_cross_site_duplicate_condition(allowed_prefix_ids)
            row = conn.execute(
                f"""SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN COALESCE(p.classification_status, 'manual') = 'auto' THEN 1 ELSE 0 END) AS auto_count,
                        SUM(CASE WHEN COALESCE(p.manual_override, 0) = 1 OR COALESCE(p.source_type, '') = 'manual' THEN 1 ELSE 0 END) AS manual_count,
                        SUM(CASE WHEN COALESCE(p.network_type, 'unclassified') = 'unclassified' THEN 1 ELSE 0 END) AS unclassified_count,
                        SUM(CASE WHEN COALESCE(p.mixed_network, 0) = 1 THEN 1 ELSE 0 END) AS mixed_count,
                        SUM(CASE WHEN COALESCE(p.conflict_status, '') NOT IN ('', 'cross_site_prefix') THEN 1 ELSE 0 END) AS conflict_count,
                        SUM(CASE WHEN {reuse_cond} THEN 1 ELSE 0 END) AS reuse_count,
                        SUM(CASE WHEN COALESCE(NULLIF(p.address_space_id, ''), '') = '' THEN 1 ELSE 0 END) AS address_space_pending_count,
                        COUNT(DISTINCT CASE WHEN {pg_cond} THEN p.prefix END) AS pending_duplicate_group_count,
                        SUM(CASE WHEN {pr_cond} THEN 1 ELSE 0 END) AS pending_duplicate_record_count,
                        SUM(CASE WHEN COALESCE(p.is_active, 1) = 0 OR COALESCE(p.status, '') = 'stale' THEN 1 ELSE 0 END) AS stale_count
                      FROM prefixes p WHERE {where_sql}{allowed_sql}""",
                (*reuse_p, *pg_p, *pr_p, *params, *allowed_params),
            ).fetchone()
            return {k: int(row[k] or 0) for k in row.keys()} if row else {}
        finally:
            conn.close()
    return get_or_load(
        'prefix_classification_summary',
        scope_key=normalize_prefix_scope_key(allowed_prefix_ids),
        params_key=(site, status, q, family),
        loader=_load,
    )

def discover_prefixes_from_interface_snapshot(device_id: str, *, collection_run_id: str | None = None) -> dict[str, Any]:
    """Upsert prefixes immediately after a successful interface collection."""
    conn = get_db_connection()
    try:
        rows = list(conn.execute(
            """SELECT i.interface_name, i.primary_ip, i.ip_address, i.ip_prefix_length, i.vrf_id,
                      d.id AS device_id, d.hostname, d.ip_address AS device_ip, d.platform, d.site_id, d.tenant_id
                 FROM interfaces i JOIN devices d ON d.id = i.device_id
                WHERE i.device_id = ? AND (COALESCE(i.primary_ip, '') <> '' OR COALESCE(i.ip_address, '') <> '')
                ORDER BY i.interface_name""",
            (device_id,),
        ).fetchall())
        inv_rows = conn.execute(
            """SELECT inv.ip, inv.interface, inv.mask, d.id AS device_id, d.hostname,
                      d.ip_address AS device_ip, d.platform, d.site_id, d.tenant_id
                 FROM ip_inventory inv JOIN devices d ON d.id = inv.device_id
                WHERE inv.device_id = ? AND COALESCE(inv.ip, '') <> '' ORDER BY inv.last_seen DESC""",
            (device_id,),
        ).fetchall()
    finally:
        conn.close()
    inv_masks: dict[str, str] = {}
    for r in inv_rows:
        if key := normalize_interface_name(r['interface']):
            inv_masks.setdefault(key, str(r['mask'] or ''))
    known = {(normalize_interface_name(str(r['interface_name'] or '')).lower(), str(r['primary_ip'] or r['ip_address'] or '').strip().split('/', 1)[0]) for r in rows}
    for ir in inv_rows:
        if_name, addr = str(ir['interface'] or '').strip(), str(ir['ip'] or '').strip()
        key = (normalize_interface_name(if_name).lower(), addr.split('/', 1)[0])
        if if_name and addr and key not in known:
            rows.append({
                'interface_name': if_name, 'primary_ip': addr, 'ip_address': addr,
                'ip_prefix_length': str(ir['mask'] or ''), 'vrf_id': '',
                'device_id': ir['device_id'], 'hostname': ir['hostname'],
                'device_ip': ir['device_ip'], 'platform': ir['platform'],
                'site_id': ir['site_id'], 'tenant_id': ir['tenant_id'],
            })
            known.add(key)
    by_scope: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    device = dict(rows[0]) if rows else (dict(inv_rows[0]) if inv_rows else {'id': device_id, 'hostname': device_id})
    for r in rows:
        if_name, raw_ip = str(r['interface_name'] or ''), str(r['primary_ip'] or r['ip_address'] or '').strip()
        if not raw_ip:
            continue
        plen = str(r['ip_prefix_length'] or '').strip() or inv_masks.get(normalize_interface_name(if_name), '')
        rec: dict[str, Any] = {'INTERFACE': if_name, 'IP_ADDRESS': raw_ip, 'VRF': str(r['vrf_id'] or '')}
        if plen and '/' not in raw_ip:
            rec['PREFIX_LENGTH'] = plen
        by_scope[(str(r['tenant_id'] or 'tenant-default'), str(r['site_id'] or ''), str(r['vrf_id'] or ''))].append(rec)
    run_id = collection_run_id or f"prefix-interface-{uuid.uuid4().hex[:12]}"
    created = updated = count = 0
    for (tid, sid, vid), recs in by_scope.items():
        payload = {
            'device': {
                'id': str(device.get('device_id') or device.get('id') or device_id),
                'hostname': device.get('hostname') or device_id,
                'ip_address': device.get('device_ip') or device.get('ip_address') or '',
                'platform': device.get('platform') or '',
            },
            'categories': [{'key': 'interfaces', 'records': recs}],
        }
        cands = build_prefix_candidates(payload, tenant_id=tid, site_id=sid, vrf_id=vid)
        res = persist_prefix_candidates(cands, collection_run_id=run_id)
        created += int(res.get('created') or 0)
        updated += int(res.get('updated') or 0)
        count += len(cands)
    return {'ok': True, 'collection_run_id': run_id, 'device_id': device_id, 'created': created, 'updated': updated, 'count': count}

def discover_prefixes_for_device(
    device_info: dict[str, Any], *, tenant_id: str = "tenant-default", site_id: str = "",
    vrf_id: str = "", payload: dict[str, Any] | None = None, collection_run_id: str | None = None,
) -> dict[str, Any]:
    if payload is None:
        if dev_id := str(device_info.get("id") or "").strip():
            snap = discover_prefixes_from_interface_snapshot(dev_id, collection_run_id=collection_run_id)
            if int(snap.get("count") or 0) > 0:
                return {**snap, "candidates": [], "collection_status": "success", "source": "interface_snapshot"}
        ro_payload = collect_read_only_evidence(device_info, categories=["interfaces", "interface_description", "vlan"])
    else:
        ro_payload = payload
    cands = build_prefix_candidates(ro_payload, tenant_id=tenant_id, site_id=site_id, vrf_id=vrf_id)
    res = persist_prefix_candidates(cands, collection_run_id=collection_run_id)
    res.update({"device_id": device_info.get("id"), "candidates": cands, "collection_status": ro_payload.get("status")})
    return res

def run_prefix_discovery_job() -> dict[str, Any]:
    """Run a bounded full prefix-evidence sweep for online devices."""
    conn = get_db_connection()
    try:
        devices = [dict(r) for r in conn.execute(
            """SELECT id, hostname, ip_address, platform, vendor, status, role, site_id, tenant_id,
                      management_port, credential_id, admin_credential_id, snmp_credential_id,
                      credential_source, vault_path, auth_model, username, password,
                      normal_username, normal_password, admin_username, admin_password, enable_password,
                      collection_policy_json, snmp_collection_enabled, asset_id
                 FROM devices WHERE status = 'online' ORDER BY hostname, ip_address"""
        ).fetchall()]
    finally:
        conn.close()
    started_at, run_id = _now(), f"prefix-discovery-{uuid.uuid4().hex[:12]}"
    res = { "collection_run_id": run_id, "devices": 0, "successful_devices": 0, "failed_devices": 0,  "created": 0, "updated": 0, "skipped_devices": 0, "partial_devices": 0,}
    covered: set[str] = set()
    for dev in devices:
        res["devices"] += 1
        try:
            if not should_collect(dev, "prefix_projection"):
                res["skipped_devices"] += 1
                continue
            item = discover_prefixes_for_device( dev, tenant_id=str(dev.get("tenant_id") or "tenant-default"),  site_id=str(dev.get("site_id") or ""), collection_run_id=run_id,)
            res["created"] += int(item.get("created") or 0)
            res["updated"] += int(item.get("updated") or 0)
            st = str(item.get("collection_status") or "unknown").strip().lower()
            if st == "success":
                res["successful_devices"] += 1
                if dev_id := str(dev.get("id") or "").strip():
                    covered.add(dev_id)
            elif st == "partial":
                res["partial_devices"] += 1
            else:
                res["failed_devices"] += 1
        except Exception:
            res["failed_devices"] += 1
    res["aged_prefixes"] = age_missing_prefixes(collection_run_id=run_id, started_at=started_at, covered_device_ids=covered)
    return res

def cleanup_duplicate_pending_prefixes(*, dry_run: bool = False) -> dict[str, Any]:
    """Safely remove redundant unconfirmed discovery prefixes shadowed by a unique active Global prefix in the same site."""
    conn = get_db_connection()
    try:
        candidates = conn.execute(
            """SELECT p.id AS duplicate_id, p.prefix, p.tenant_id, p.site_id,
                      MIN(t.id) AS target_id, COUNT(DISTINCT t.id) AS target_count
                 FROM prefixes p
                 JOIN prefixes t
                   ON t.prefix_cidr = p.prefix_cidr
                  AND COALESCE(t.tenant_id, 'tenant-default') = COALESCE(p.tenant_id, 'tenant-default')
                  AND COALESCE(t.site_id, '') = COALESCE(p.site_id, '')
                  AND COALESCE(t.vrf_id, '') = ''
                  AND t.address_space_id IS NOT NULL
                  AND COALESCE(t.is_active, 1) = 1
                  AND COALESCE(t.status, 'active') <> 'stale'
                 JOIN ipam_address_spaces sp
                   ON sp.id = t.address_space_id AND sp.kind = 'global' AND sp.status = 'active'
                WHERE p.address_space_id IS NULL
                  AND COALESCE(p.vrf_id, '') = ''
                  AND COALESCE(p.manual_override, 0) = 0
                  AND COALESCE(p.source_type, '') = 'discovery'
                GROUP BY p.id, p.prefix, p.tenant_id, p.site_id
               HAVING COUNT(DISTINCT t.id) = 1
                ORDER BY p.prefix, p.id"""
        ).fetchall()
        removable: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        for row in candidates:
            dup_id, tgt_id = str(row["duplicate_id"]), str(row["target_id"])
            dep_checks = (
                ("ip_addresses", "SELECT 1 FROM ip_addresses WHERE subnet_id = ? LIMIT 1"),
                ("ipam_pools", "SELECT 1 FROM ipam_pools WHERE prefix_id = ? LIMIT 1"),
                ("ipam_vips", "SELECT 1 FROM ipam_vips WHERE prefix_id = ? LIMIT 1"),
                ("child_prefixes", "SELECT 1 FROM prefixes WHERE parent_prefix_id = ? LIMIT 1"),
            )
            blockers = [name for name, sql in dep_checks if conn.execute(sql, (dup_id,)).fetchone()]
            item = {"duplicate_id": dup_id, "target_id": tgt_id, "prefix": str(row["prefix"]), "site_id": str(row["site_id"] or "")}
            if blockers:
                skipped.append({**item, "reason": f"has dependencies: {', '.join(blockers)}"})
            else:
                removable.append(item)
        removed = 0
        if not dry_run and removable:
            for item in removable:
                dup_id, tgt_id = item["duplicate_id"], item["target_id"]
                conn.execute(
                    """INSERT INTO prefix_observations
                           (id, prefix_id, collection_run_id, source_device_id, source_type,
                            observed_value, evidence_json, confidence, first_seen_at, last_seen_at,
                            miss_count, is_active)
                       SELECT 'prefix-observation-' || substr(md5(random()::text || id), 1, 12),
                              ?, collection_run_id, source_device_id, source_type,
                              observed_value, evidence_json, confidence, first_seen_at, last_seen_at,
                              miss_count, is_active
                         FROM prefix_observations WHERE prefix_id = ?
                       ON CONFLICT (prefix_id, source_device_id, source_type, observed_value) DO NOTHING""",
                    (tgt_id, dup_id),
                )
                conn.execute("DELETE FROM prefix_observations WHERE prefix_id = ?", (dup_id,))
                conn.execute("DELETE FROM prefix_classification_history WHERE prefix_id = ?", (dup_id,))
                conn.execute("DELETE FROM prefixes WHERE id = ? AND address_space_id IS NULL", (dup_id,))
                removed += 1
            conn.commit()
            from services.ipam_read_cache import bump_ipam_read_cache
            bump_ipam_read_cache()
        return {"ok": True, "dry_run": dry_run, "matched": len(candidates), "removed": removed, "removable": removable, "skipped": skipped}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
