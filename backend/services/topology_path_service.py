"""Snapshot-only verifiable topology path service (TOPO-PR08).

Read-only, strictly snapshot-based hop-by-hop path verification across
authorized devices. Never initiates live SSH/SNMP/device probes, never
substitutes physical shortest path for forwarding path, never auto-mirrors
reverse paths, and never leaks hidden/unauthorized devices.
"""
from __future__ import annotations

import ipaddress
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from core.interface_utils import normalize_interface_name

BOUNDARY_CODES = frozenset({
    "same_subnet_l2",
    "cross_subnet_l3",
    "ambiguous_vrf",
    "duplicate_ip_multi_device",
    "ecmp_divergent",
    "pbr_detected",
    "nat_boundary",
    "routing_loop",
    "missing_arp",
    "missing_nd",
    "missing_mac",
    "device_offline",
    "evidence_conflict",
    "stale_evidence",
    "unauthorized_region",
    "max_hops_exceeded",
})

_DIRECT_PROTOCOLS = frozenset({"direct", "connected", "local", "receive", "directly connected"})
_OFFLINE_STATUSES = frozenset({"offline", "down", "unreachable", "failed", "inactive"})
_INACTIVE_LINK_STATUSES = frozenset({"down", "stale", "inactive", "deleted"})
_LAG_NAME_RE = re.compile(
    r"^(?:eth-?trunk|port-?channel|po|bridge-?aggregation|bagg|route-?aggregation|ragg|bundle-?ether|be|aggregate-?port|ag|ae|agg)\d+$",
    re.IGNORECASE,
)
_NON_HEX_RE = re.compile(r"[^0-9a-f]")
_ZERO_NEXT_HOPS = frozenset({"", "0.0.0.0", "::", "0:0:0:0:0:0:0:0", "direct", "connected", "local", "self", "on-link"})


def _str(value: Any) -> str:
    return str(value or "").strip()


def _norm_vrf(value: Any) -> str:
    raw = _str(value)
    if not raw or raw.lower() in {"default", "global", "grt"}:
        return "default"
    return raw


def _norm_if(value: Any) -> str:
    raw = _str(value)
    if not raw:
        return ""
    return normalize_interface_name(raw).strip().lower()


def _norm_mac(value: Any) -> str:
    hex_only = _NON_HEX_RE.sub("", _str(value).lower())
    if len(hex_only) != 12:
        return hex_only
    return ":".join(hex_only[i:i + 2] for i in range(0, 12, 2))


def _is_lag_interface(name: str) -> bool:
    norm = _norm_if(name)
    if not norm:
        return False
    compact = re.sub(r"\s+", "", norm)
    return bool(_LAG_NAME_RE.match(compact))


def _parse_ip(value: Any) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    raw = _str(value)
    if not raw:
        return None
    if "/" in raw:
        raw = raw.split("/", 1)[0].strip()
    if "%" in raw:
        raw = raw.split("%", 1)[0].strip()
    try:
        return ipaddress.ip_address(raw)
    except ValueError:
        return None


def _parse_network(destination: Any, mask: Any = None) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    dest = _str(destination)
    if not dest:
        return None
    try:
        if "/" in dest:
            return ipaddress.ip_network(dest, strict=False)
        mask_str = _str(mask)
        if mask_str:
            return ipaddress.ip_network(f"{dest}/{mask_str}", strict=False)
        ip = _parse_ip(dest)
        if ip is not None:
            return ipaddress.ip_network(f"{ip}/{ip.max_prefixlen}", strict=False)
    except ValueError:
        return None
    return None


def _parse_interface_network(row: Mapping[str, Any]) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address | None, ipaddress.IPv4Network | ipaddress.IPv6Network | None]:
    raw_ip = _str(row.get("ip_address") or row.get("primary_ip"))
    if not raw_ip:
        return None, None
    prefix_len = row.get("ip_prefix_length")
    if "/" in raw_ip:
        try:
            iface = ipaddress.ip_interface(raw_ip)
            return iface.ip, iface.network
        except ValueError:
            return None, None
    ip = _parse_ip(raw_ip)
    if ip is None:
        return None, None
    if prefix_len is not None and str(prefix_len).strip() != "":
        try:
            net = ipaddress.ip_network(f"{ip}/{int(prefix_len)}", strict=False)
            return ip, net
        except (ValueError, TypeError):
            pass
    return ip, ipaddress.ip_network(f"{ip}/{ip.max_prefixlen}", strict=False)


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    else:
        raw = _str(value)
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_timestamp(value: Any) -> str | None:
    dt = _parse_timestamp(value)
    return dt.isoformat() if dt is not None else (_str(value) or None)


def _is_stale(observed_at: Any, now: datetime, time_window_minutes: int | None) -> bool:
    if time_window_minutes is None:
        return False
    dt = _parse_timestamp(observed_at)
    if dt is None:
        return True
    age = now - dt
    return age > timedelta(minutes=max(0, int(time_window_minutes)))


def _af_of_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    return "ipv6" if ip.version == 6 else "ipv4"


def _int_or_none(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _boundary(
    code: str,
    *,
    layer: str,
    detail: str,
    severity: str = "warning",
    device_id: str | None = None,
    hostname: str | None = None,
    vrf: str | None = None,
    interface: str | None = None,
    observed_at: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "layer": layer,
        "device_id": device_id,
        "hostname": hostname,
        "vrf": vrf,
        "interface": interface,
        "observed_at": observed_at,
        "detail": detail,
    }
    if extra:
        item.update(extra)
    return item


def _parse_members(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [dict(item) for item in parsed if isinstance(item, Mapping)]
        except ValueError:
            return []
    return []


def _link_endpoints_for_device(link: Mapping[str, Any], dev_id: str) -> tuple[str, str, str, str, str, str, list[str]] | None:
    """Return (local_port, local_agg, remote_dev_id, remote_port, remote_agg, edge_key, member_local_ports) if link touches dev_id."""
    src_id = _str(link.get("source_device_id"))
    tgt_id = _str(link.get("target_device_id"))
    edge_key = _str(link.get("link_key") or link.get("id"))
    members = _parse_members(link.get("members") or link.get("members_json"))
    if src_id == dev_id:
        local_port = _str(link.get("source_port") or link.get("source_port_normalized"))
        local_agg = _str(link.get("source_aggregation_name"))
        remote_port = _str(link.get("target_port") or link.get("target_port_normalized"))
        remote_agg = _str(link.get("target_aggregation_name"))
        member_ports = [_str(m.get("source_port") or m.get("local_port")) for m in members if _str(m.get("source_port") or m.get("local_port"))]
        return local_port, local_agg, tgt_id, remote_port, remote_agg, edge_key, member_ports
    if tgt_id == dev_id:
        local_port = _str(link.get("target_port") or link.get("target_port_normalized"))
        local_agg = _str(link.get("target_aggregation_name"))
        remote_port = _str(link.get("source_port") or link.get("source_port_normalized"))
        remote_agg = _str(link.get("source_aggregation_name"))
        member_ports = [_str(m.get("target_port") or m.get("remote_port")) for m in members if _str(m.get("target_port") or m.get("remote_port"))]
        return local_port, local_agg, src_id, remote_port, remote_agg, edge_key, member_ports
    return None


def _resolve_interface_aggregate(dev_interfaces: list[dict[str, Any]], port: str) -> str | None:
    norm_port = _norm_if(port)
    if not norm_port:
        return None
    if _is_lag_interface(port):
        return _str(port)
    for iface in dev_interfaces:
        if _norm_if(iface.get("interface_name")) == norm_port:
            lag = _str(iface.get("lag_id") or iface.get("aggregate_group"))
            if lag:
                return lag
            cg = iface.get("channel_group")
            if cg is not None and str(cg).strip() != "":
                return f"Port-Channel{cg}"
    return None


def _link_matches_port(
    local_port: str,
    local_agg: str,
    member_ports: list[str],
    target_port: str,
    target_agg: str | None,
) -> bool:
    norm_target = _norm_if(target_port)
    norm_agg = _norm_if(target_agg) if target_agg else ""
    if norm_target and norm_target in {_norm_if(local_port), _norm_if(local_agg)}:
        return True
    if norm_agg and norm_agg in {_norm_if(local_port), _norm_if(local_agg)}:
        return True
    if norm_target and any(_norm_if(mp) == norm_target for mp in member_ports):
        return True
    return False


def _policy_matches_flow(
    policy: Mapping[str, Any],
    *,
    vrf: str,
    src_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    dst_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    in_interface: str | None,
) -> bool:
    pol_vrf = _str(policy.get("vrf") or policy.get("vrf_name"))
    if pol_vrf and _norm_vrf(pol_vrf) != vrf:
        return False
    pol_in_if = _str(policy.get("in_interface") or policy.get("interface_name"))
    if pol_in_if and in_interface and _norm_if(pol_in_if) != _norm_if(in_interface):
        return False
    src_prefix = _str(policy.get("source_prefix") or policy.get("src_prefix"))
    if src_prefix:
        net = _parse_network(src_prefix)
        if net is None or net.version != src_ip.version or src_ip not in net:
            return False
    dst_prefix = _str(policy.get("destination_prefix") or policy.get("dst_prefix"))
    if dst_prefix:
        net = _parse_network(dst_prefix)
        if net is None or net.version != dst_ip.version or dst_ip not in net:
            return False
    return True


def _nat_matches_flow(
    rule: Mapping[str, Any],
    *,
    vrf: str,
    src_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    dst_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    out_interface: str | None,
) -> bool:
    rule_vrf = _str(rule.get("vrf") or rule.get("vrf_name"))
    if rule_vrf and _norm_vrf(rule_vrf) != vrf:
        return False
    rule_out_if = _str(rule.get("out_interface") or rule.get("interface_name"))
    if rule_out_if and out_interface and _norm_if(rule_out_if) != _norm_if(out_interface):
        return False
    src_prefix = _str(rule.get("source_prefix") or rule.get("inside_prefix") or rule.get("src_prefix"))
    if src_prefix:
        net = _parse_network(src_prefix)
        if net is None or net.version != src_ip.version or src_ip not in net:
            return False
    dst_prefix = _str(rule.get("destination_prefix") or rule.get("outside_prefix") or rule.get("dst_prefix"))
    if dst_prefix:
        net = _parse_network(dst_prefix)
        if net is None or net.version != dst_ip.version or dst_ip not in net:
            return False
    return True


def _resolve_endpoint_string_to_ip(
    raw_query: str,
    *,
    address_family: str,
    auth_devices: Mapping[str, dict[str, Any]],
    auth_interfaces_by_dev: Mapping[str, list[dict[str, Any]]],
    unauth_devices: Mapping[str, dict[str, Any]],
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address | None, str | None]:
    """Resolve raw endpoint query (IP, device ID, or hostname) to an IP without leaking unauthorized devices."""
    ip = _parse_ip(raw_query)
    if ip is not None:
        return ip, None
    token = _str(raw_query).lower()
    if not token:
        return None, None
    # Match authorized devices by id or hostname
    for dev_id, dev in auth_devices.items():
        if dev_id.lower() == token or _str(dev.get("hostname")).lower() == token:
            # Prefer interface matching requested address family, then device mgmt IP
            for iface in auth_interfaces_by_dev.get(dev_id, []):
                if_ip, _ = _parse_interface_network(iface)
                if if_ip is not None and (address_family == "auto" or _af_of_ip(if_ip) == address_family):
                    return if_ip, dev_id
            mgmt_ip = _parse_ip(dev.get("ip_address"))
            if mgmt_ip is not None and (address_family == "auto" or _af_of_ip(mgmt_ip) == address_family):
                return mgmt_ip, dev_id
    # Check unauthorized devices strictly to signal unauthorized_region (without returning any data)
    for dev_id, dev in unauth_devices.items():
        if dev_id.lower() == token or _str(dev.get("hostname")).lower() == token:
            return None, "__unauthorized__"
    return None, None


def verify_path_from_snapshots(
    *,
    source: str,
    destination: str,
    devices: Iterable[Mapping[str, Any]] = (),
    interfaces: Iterable[Mapping[str, Any]] = (),
    routes: Iterable[Mapping[str, Any]] = (),
    arp_entries: Iterable[Mapping[str, Any]] = (),
    nd_entries: Iterable[Mapping[str, Any]] = (),
    mac_entries: Iterable[Mapping[str, Any]] = (),
    topology_links: Iterable[Mapping[str, Any]] = (),
    neighbor_entries: Iterable[Mapping[str, Any]] = (),
    pbr_policies: Iterable[Mapping[str, Any]] = (),
    nat_rules: Iterable[Mapping[str, Any]] = (),
    vrf: str | None = None,
    address_family: str = "auto",
    time_window_minutes: int | None = None,
    authorized_device_ids: Iterable[str] | None = None,
    max_hops: int = 16,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Deterministic snapshot-only hop-by-hop path verification engine.

    Separates endpoint_location, physical_adjacency, and forwarding_path.
    Never fabricates forwarding from shortest physical path, never auto-mirrors
    reverse direction, and never leaks unauthorized device metadata.
    """
    ref_now = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    req_af = _str(address_family or "auto").lower()
    if req_af not in {"auto", "ipv4", "ipv6"}:
        req_af = "auto"
    req_vrf_raw = _str(vrf)
    req_vrf = _norm_vrf(req_vrf_raw) if req_vrf_raw else None
    safe_max_hops = max(1, min(int(max_hops or 16), 64))

    all_devices: dict[str, dict[str, Any]] = {}
    for raw_dev in devices:
        dev = dict(raw_dev)
        dev_id = _str(dev.get("id") or dev.get("device_id"))
        if dev_id:
            dev["id"] = dev_id
            all_devices[dev_id] = dev

    if authorized_device_ids is None:
        auth_ids = set(all_devices.keys())
    else:
        auth_ids = {_str(d) for d in authorized_device_ids if _str(d)}

    auth_devices: dict[str, dict[str, Any]] = {k: v for k, v in all_devices.items() if k in auth_ids}
    unauth_devices: dict[str, dict[str, Any]] = {k: v for k, v in all_devices.items() if k not in auth_ids}

    # Partition interfaces & build internal-only unauthorized IP index (never emitted)
    auth_interfaces_by_dev: dict[str, list[dict[str, Any]]] = {}
    unauth_ip_keys: set[tuple[str, str]] = set()  # (vrf, ip_str)
    unauth_ip_any: set[str] = set()
    for dev_id, dev in unauth_devices.items():
        mip = _parse_ip(dev.get("ip_address"))
        if mip is not None:
            unauth_ip_any.add(str(mip))
            unauth_ip_keys.add(("default", str(mip)))

    for raw_iface in interfaces:
        iface = dict(raw_iface)
        dev_id = _str(iface.get("device_id"))
        if not dev_id:
            continue
        if dev_id in auth_ids:
            auth_interfaces_by_dev.setdefault(dev_id, []).append(iface)
        else:
            ip_obj, _ = _parse_interface_network(iface)
            if ip_obj is not None:
                vrf_name = _norm_vrf(iface.get("vrf_name") or iface.get("vrf"))
                unauth_ip_any.add(str(ip_obj))
                unauth_ip_keys.add((vrf_name, str(ip_obj)))

    # Index interface VRF lookup per authorized device
    iface_vrf_map: dict[tuple[str, str], str] = {}
    iface_mac_map: dict[tuple[str, str], str] = {}
    iface_vlan_map: dict[tuple[str, str], int] = {}
    for dev_id, ifaces in auth_interfaces_by_dev.items():
        for iface in ifaces:
            if_key = _norm_if(iface.get("interface_name"))
            if not if_key:
                continue
            vrf_val = _str(iface.get("vrf_name") or iface.get("vrf"))
            if vrf_val:
                iface_vrf_map[(dev_id, if_key)] = _norm_vrf(vrf_val)
            mac_val = _norm_mac(iface.get("mac_address"))
            if mac_val:
                iface_mac_map[(dev_id, if_key)] = mac_val
            av = _int_or_none(iface.get("access_vlan"))
            if av is not None:
                iface_vlan_map[(dev_id, if_key)] = av

    # Normalize neighbor resolution entries (ARP for IPv4, ND for IPv6)
    auth_arp_nd: list[dict[str, Any]] = []
    unauth_arp_nd_ips: set[str] = set()
    for kind, raw_rows in (("arp", arp_entries), ("nd", nd_entries)):
        for raw in raw_rows:
            row = dict(raw)
            dev_id = _str(row.get("device_id"))
            ip_obj = _parse_ip(row.get("ip_address") or row.get("ip"))
            if not dev_id or ip_obj is None:
                continue
            if dev_id not in auth_ids:
                unauth_arp_nd_ips.add(str(ip_obj))
                continue
            if_name = _str(row.get("interface_name") or row.get("interface"))
            row_vrf = _str(row.get("vrf_name") or row.get("vrf"))
            resolved_vrf = _norm_vrf(row_vrf) if row_vrf else iface_vrf_map.get((dev_id, _norm_if(if_name)), "default")
            vlan_id = _int_or_none(row.get("vlan_id") if row.get("vlan_id") is not None else row.get("vlan"))
            if vlan_id is None and if_name:
                vlan_match = re.search(r"vlan(?:if)?\s*(\d+)", if_name, re.IGNORECASE)
                if vlan_match:
                    vlan_id = int(vlan_match.group(1))
            auth_arp_nd.append({
                "kind": "nd" if ip_obj.version == 6 else kind,
                "af": _af_of_ip(ip_obj),
                "device_id": dev_id,
                "ip": str(ip_obj),
                "ip_obj": ip_obj,
                "mac": _norm_mac(row.get("mac_address") or row.get("mac")),
                "interface_name": if_name,
                "vlan_id": vlan_id,
                "vrf": resolved_vrf,
                "observed_at": _iso_timestamp(row.get("observed_at") or row.get("last_updated")),
            })

    # Normalize MAC entries (authorized devices only)
    auth_mac_by_dev: dict[str, list[dict[str, Any]]] = {}
    for raw in mac_entries:
        row = dict(raw)
        dev_id = _str(row.get("device_id"))
        mac = _norm_mac(row.get("mac_address") or row.get("mac"))
        if not dev_id or dev_id not in auth_ids or not mac:
            continue
        auth_mac_by_dev.setdefault(dev_id, []).append({
            "device_id": dev_id,
            "mac": mac,
            "interface_name": _str(row.get("interface_name") or row.get("port")),
            "vlan_id": _int_or_none(row.get("vlan_id") if row.get("vlan_id") is not None else row.get("vlan")),
            "entry_type": _str(row.get("entry_type") or "dynamic").lower(),
            "observed_at": _iso_timestamp(row.get("observed_at") or row.get("last_updated")),
        })

    # Normalize routes (authorized devices only)
    auth_routes_by_dev: dict[str, list[dict[str, Any]]] = {}
    for raw in routes:
        row = dict(raw)
        dev_id = _str(row.get("device_id"))
        if not dev_id or dev_id not in auth_ids:
            continue
        if row.get("active") in (0, False, "0", "false", "False"):
            continue
        net = _parse_network(row.get("destination") or row.get("prefix"), row.get("mask"))
        if net is None:
            continue
        nh_raw = _str(row.get("next_hop"))
        nh_ip = _parse_ip(nh_raw)
        auth_routes_by_dev.setdefault(dev_id, []).append({
            "device_id": dev_id,
            "vrf": _norm_vrf(row.get("vrf_name") or row.get("vrf")),
            "network": net,
            "destination": str(net),
            "af": "ipv6" if net.version == 6 else "ipv4",
            "next_hop": str(nh_ip) if nh_ip is not None else nh_raw,
            "next_hop_ip": nh_ip,
            "out_interface": _str(row.get("outgoing_interface") or row.get("out_interface") or row.get("interface")),
            "protocol": _str(row.get("protocol") or "static").lower(),
            "preference": int(row.get("preference") or 0),
            "metric": int(row.get("metric") or 0),
            "observed_at": _iso_timestamp(row.get("observed_at") or row.get("last_updated") or row.get("last_update")),
        })

    # Index PBR & NAT rules (authorized devices only)
    auth_pbr_by_dev: dict[str, list[dict[str, Any]]] = {}
    for raw in pbr_policies:
        row = dict(raw)
        dev_id = _str(row.get("device_id"))
        if dev_id and dev_id in auth_ids:
            auth_pbr_by_dev.setdefault(dev_id, []).append(row)

    auth_nat_by_dev: dict[str, list[dict[str, Any]]] = {}
    for raw in nat_rules:
        row = dict(raw)
        dev_id = _str(row.get("device_id"))
        if dev_id and dev_id in auth_ids:
            auth_nat_by_dev.setdefault(dev_id, []).append(row)

    # Topology links: keep full active list internally for unauthorized boundary detection,
    # but build physical_adjacency ONLY from links where BOTH endpoints are authorized!
    active_links: list[dict[str, Any]] = []
    authorized_physical_adjacencies: list[dict[str, Any]] = []
    for raw in topology_links:
        link = dict(raw)
        status = _str(link.get("status") or "up").lower()
        if status in _INACTIVE_LINK_STATUSES:
            continue
        active_links.append(link)
        src_id = _str(link.get("source_device_id"))
        tgt_id = _str(link.get("target_device_id"))
        if src_id in auth_ids and tgt_id in auth_ids:
            src_dev = auth_devices.get(src_id, {})
            tgt_dev = auth_devices.get(tgt_id, {})
            agg = _str(link.get("source_aggregation_name") or link.get("target_aggregation_name")) or None
            authorized_physical_adjacencies.append({
                "link_key": _str(link.get("link_key") or link.get("id")),
                "source_device_id": src_id,
                "source_hostname": _str(src_dev.get("hostname") or link.get("source_hostname") or src_id),
                "source_port": _str(link.get("source_port") or link.get("source_port_normalized")),
                "target_device_id": tgt_id,
                "target_hostname": _str(tgt_dev.get("hostname") or link.get("target_hostname") or tgt_id),
                "target_port": _str(link.get("target_port") or link.get("target_port_normalized")),
                "link_kind": _str(link.get("link_kind") or "physical"),
                "aggregate_group": agg,
                "discovery_source": _str(link.get("discovery_source") or "lldp"),
                "observed_at": _iso_timestamp(link.get("last_seen") or link.get("updated_at")),
            })

    # Also incorporate neighbor_table records when both endpoints are authorized (for adjacency fallback)
    auth_hostname_to_id = {_str(d.get("hostname")).lower(): did for did, d in auth_devices.items() if _str(d.get("hostname"))}
    unauth_hostnames = {_str(d.get("hostname")).lower() for d in unauth_devices.values() if _str(d.get("hostname"))}
    for raw in neighbor_entries:
        row = dict(raw)
        dev_id = _str(row.get("device_id"))
        if dev_id not in auth_ids:
            continue
        nbr_host = _str(row.get("neighbor_hostname")).lower()
        nbr_ip = _parse_ip(row.get("neighbor_ip"))
        nbr_id = auth_hostname_to_id.get(nbr_host, "")
        if not nbr_id and nbr_ip is not None:
            for did, dev in auth_devices.items():
                if _parse_ip(dev.get("ip_address")) == nbr_ip:
                    nbr_id = did
                    break
        if nbr_id and nbr_id in auth_ids:
            synthetic = {
                "id": _str(row.get("id") or f"nbr:{dev_id}:{row.get('local_interface')}:{nbr_id}"),
                "link_key": _str(row.get("id") or f"nbr:{dev_id}:{row.get('local_interface')}:{nbr_id}"),
                "source_device_id": dev_id,
                "source_hostname": _str(auth_devices[dev_id].get("hostname") or dev_id),
                "source_port": _str(row.get("local_interface")),
                "target_device_id": nbr_id,
                "target_hostname": _str(auth_devices[nbr_id].get("hostname") or nbr_id),
                "target_port": _str(row.get("neighbor_interface")),
                "discovery_source": _str(row.get("protocol") or "lldp").lower(),
                "status": "up",
                "link_kind": "physical",
                "last_seen": _iso_timestamp(row.get("last_updated")),
            }
            active_links.append(synthetic)
        elif (nbr_host and nbr_host in unauth_hostnames) or (nbr_ip is not None and str(nbr_ip) in unauth_ip_any):
            active_links.append({
                "id": "",
                "link_key": "",
                "source_device_id": dev_id,
                "source_port": _str(row.get("local_interface")),
                "target_device_id": "__unauthorized__",
                "target_port": "",
                "status": "up",
                "link_kind": "physical",
            })

    boundaries: list[dict[str, Any]] = []
    hops: list[dict[str, Any]] = []
    ecmp_branches_top: list[dict[str, Any]] = []
    ecmp_divergent_flag = False
    stale_seen = False

    def _build_response(
        *,
        status: str,
        stop_reason: str | None,
        path_type: str,
        resolved_af: str,
        resolved_vrf: str | None,
        src_loc: dict[str, Any],
        dst_loc: dict[str, Any],
        src_canonical: str,
        dst_canonical: str,
    ) -> dict[str, Any]:
        complete = status == "verified"
        hop_device_ids: list[str] = []
        hop_edge_keys: list[str] = []
        for h in hops:
            did = _str(h.get("device_id"))
            if did and did in auth_ids and did not in hop_device_ids:
                hop_device_ids.append(did)
            ek = _str(h.get("edge_key"))
            if ek and ek not in hop_edge_keys:
                hop_edge_keys.append(ek)
        return {
            "mode": "snapshot_only",
            "direction": "forward",
            "auto_mirrored_reverse": False,
            "source": src_canonical,
            "destination": dst_canonical,
            "requested_vrf": req_vrf_raw or None,
            "resolved_vrf": resolved_vrf,
            "address_family": resolved_af,
            "time_window_minutes": time_window_minutes,
            "status": status,
            "complete": complete,
            "stop_reason": stop_reason,
            "path_type": path_type,
            "boundaries": boundaries,
            "endpoint_location": {
                "layer": "endpoint_location",
                "source": src_loc,
                "destination": dst_loc,
            },
            "physical_adjacency": {
                "layer": "physical_only",
                "is_forwarding_path": False,
                "disclaimer": "Physical adjacency is derived from authorized LLDP/topology snapshots only and is NOT a verified forwarding path.",
                "adjacencies": authorized_physical_adjacencies,
            },
            "forwarding_path": {
                "layer": "forwarding_path",
                "verified": complete,
                "path_type": path_type,
                "hops": hops,
                "ecmp_divergent": ecmp_divergent_flag,
                "branches": ecmp_branches_top,
            },
            "highlight": {
                "hopDeviceIds": hop_device_ids,
                "hopEdgeKeys": hop_edge_keys,
                "complete": complete,
                "stopReason": stop_reason,
            },
            "verified_at": ref_now.isoformat(),
        }

    def _empty_loc(query: str, ip_str: str | None = None) -> dict[str, Any]:
        return {
            "query": query,
            "ip": ip_str,
            "resolved": False,
            "device_id": None,
            "hostname": None,
            "interface": None,
            "mac": None,
            "vlan": None,
            "vrf": None,
            "gateway_device_id": None,
            "gateway_hostname": None,
            "gateway_interface": None,
            "subnet": None,
            "evidence_type": None,
            "observed_at": None,
            "candidates": [],
        }

    # Resolve source & destination IPs
    src_ip, src_ref_dev = _resolve_endpoint_string_to_ip(
        source,
        address_family=req_af,
        auth_devices=auth_devices,
        auth_interfaces_by_dev=auth_interfaces_by_dev,
        unauth_devices=unauth_devices,
    )
    dst_ip, dst_ref_dev = _resolve_endpoint_string_to_ip(
        destination,
        address_family=req_af,
        auth_devices=auth_devices,
        auth_interfaces_by_dev=auth_interfaces_by_dev,
        unauth_devices=unauth_devices,
    )

    if src_ref_dev == "__unauthorized__" or dst_ref_dev == "__unauthorized__":
        boundaries.append(_boundary(
            "unauthorized_region",
            layer="endpoint_location",
            severity="error",
            detail="Endpoint belongs to an unauthorized region; verification stopped without disclosing restricted objects.",
        ))
        return _build_response(
            status="blocked",
            stop_reason="unauthorized_region",
            path_type="unknown",
            resolved_af=req_af if req_af != "auto" else "ipv4",
            resolved_vrf=req_vrf,
            src_loc=_empty_loc(source),
            dst_loc=_empty_loc(destination),
            src_canonical=_str(source),
            dst_canonical=_str(destination),
        )

    if src_ip is None or dst_ip is None:
        boundaries.append(_boundary(
            "evidence_conflict",
            layer="endpoint_location",
            severity="error",
            detail="Source or destination could not be parsed as a valid IP address or authorized device.",
        ))
        return _build_response(
            status="unverifiable",
            stop_reason="evidence_conflict",
            path_type="unknown",
            resolved_af=req_af if req_af != "auto" else "ipv4",
            resolved_vrf=req_vrf,
            src_loc=_empty_loc(source, str(src_ip) if src_ip else None),
            dst_loc=_empty_loc(destination, str(dst_ip) if dst_ip else None),
            src_canonical=str(src_ip) if src_ip else _str(source),
            dst_canonical=str(dst_ip) if dst_ip else _str(destination),
        )

    src_af = _af_of_ip(src_ip)
    dst_af = _af_of_ip(dst_ip)
    if src_af != dst_af or (req_af != "auto" and req_af != src_af):
        boundaries.append(_boundary(
            "evidence_conflict",
            layer="endpoint_location",
            severity="error",
            detail=f"Address family mismatch: source={src_af}, destination={dst_af}, requested={req_af}.",
        ))
        return _build_response(
            status="unverifiable",
            stop_reason="evidence_conflict",
            path_type="unknown",
            resolved_af=src_af if req_af == "auto" else req_af,
            resolved_vrf=req_vrf,
            src_loc=_empty_loc(source, str(src_ip)),
            dst_loc=_empty_loc(destination, str(dst_ip)),
            src_canonical=str(src_ip),
            dst_canonical=str(dst_ip),
        )

    resolved_af = src_af
    missing_nbr_code = "missing_nd" if resolved_af == "ipv6" else "missing_arp"

    # Helper: find all authorized endpoint candidates for an IP (device interfaces + ARP/ND + connected subnets)
    def _locate_endpoint_candidates(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, vrf_filter: str | None) -> list[dict[str, Any]]:
        ip_str = str(ip_obj)
        candidates: list[dict[str, Any]] = []
        # 1) Direct device interface IP ownership
        for dev_id, ifaces in auth_interfaces_by_dev.items():
            dev = auth_devices[dev_id]
            for iface in ifaces:
                if_ip, if_net = _parse_interface_network(iface)
                if if_ip != ip_obj:
                    continue
                if_vrf = _norm_vrf(iface.get("vrf_name") or iface.get("vrf"))
                if vrf_filter is not None and if_vrf != vrf_filter:
                    continue
                if_name = _str(iface.get("interface_name"))
                candidates.append({
                    "kind": "device_interface",
                    "device_id": dev_id,
                    "hostname": _str(dev.get("hostname") or dev_id),
                    "interface": if_name,
                    "mac": _norm_mac(iface.get("mac_address")) or None,
                    "vlan": _int_or_none(iface.get("access_vlan")),
                    "vrf": if_vrf,
                    "gateway_device_id": dev_id,
                    "gateway_hostname": _str(dev.get("hostname") or dev_id),
                    "gateway_interface": if_name,
                    "subnet": str(if_net) if if_net is not None else None,
                    "evidence_type": "device_interface",
                    "observed_at": _iso_timestamp(iface.get("last_seen")),
                })
        # 1b) Device management IP if not already matched via interfaces
        if not candidates:
            for dev_id, dev in auth_devices.items():
                if _parse_ip(dev.get("ip_address")) == ip_obj:
                    dev_vrf = _norm_vrf(dev.get("vrf_name") or dev.get("vrf"))
                    if vrf_filter is not None and dev_vrf != vrf_filter:
                        continue
                    candidates.append({
                        "kind": "device_mgmt",
                        "device_id": dev_id,
                        "hostname": _str(dev.get("hostname") or dev_id),
                        "interface": None,
                        "mac": None,
                        "vlan": None,
                        "vrf": dev_vrf,
                        "gateway_device_id": dev_id,
                        "gateway_hostname": _str(dev.get("hostname") or dev_id),
                        "gateway_interface": None,
                        "subnet": None,
                        "evidence_type": "device_management",
                        "observed_at": _iso_timestamp(dev.get("updated_at") or dev.get("last_seen")),
                    })

        # 2) ARP / ND entries on authorized gateways
        for entry in auth_arp_nd:
            if entry["ip"] != ip_str or entry["af"] != resolved_af:
                continue
            if vrf_filter is not None and entry["vrf"] != vrf_filter:
                continue
            gw_id = entry["device_id"]
            gw_dev = auth_devices[gw_id]
            gw_iface = entry["interface_name"]
            # Determine subnet from matching gateway interface
            subnet_str: str | None = None
            for iface in auth_interfaces_by_dev.get(gw_id, []):
                if_ip, if_net = _parse_interface_network(iface)
                if if_net is not None and if_net.version == ip_obj.version and ip_obj in if_net:
                    if not gw_iface or _norm_if(iface.get("interface_name")) == _norm_if(gw_iface):
                        subnet_str = str(if_net)
                        break
            if subnet_str is None:
                for iface in auth_interfaces_by_dev.get(gw_id, []):
                    _, if_net = _parse_interface_network(iface)
                    if if_net is not None and if_net.version == ip_obj.version and ip_obj in if_net:
                        subnet_str = str(if_net)
                        break
            # Locate access switch port via MAC table (prefer non-uplink access edge port)
            access_dev_id = gw_id
            access_hostname = _str(gw_dev.get("hostname") or gw_id)
            access_port = gw_iface or None
            mac = entry["mac"]
            vlan_id = entry["vlan_id"]
            if mac:
                access_matches: list[tuple[int, str, dict[str, Any]]] = []
                for m_dev_id, m_rows in auth_mac_by_dev.items():
                    for m_row in m_rows:
                        if m_row["mac"] != mac:
                            continue
                        if vlan_id is not None and m_row["vlan_id"] is not None and m_row["vlan_id"] != vlan_id:
                            continue
                        m_port = m_row["interface_name"]
                        # Check if m_port is a switch-to-switch uplink in topology_links
                        is_uplink = False
                        m_agg = _resolve_interface_aggregate(auth_interfaces_by_dev.get(m_dev_id, []), m_port)
                        for lk in active_links:
                            ep = _link_endpoints_for_device(lk, m_dev_id)
                            if ep is not None and _link_matches_port(ep[0], ep[1], ep[6], m_port, m_agg):
                                is_uplink = True
                                break
                        # Priority 0: non-uplink access edge port; Priority 1: uplink port
                        access_matches.append((0 if not is_uplink else 1, m_dev_id, m_row))
                access_matches.sort(key=lambda item: (item[0], item[1]))
                if access_matches and access_matches[0][0] == 0:
                    _, best_dev_id, best_m_row = access_matches[0]
                    access_dev_id = best_dev_id
                    access_hostname = _str(auth_devices[best_dev_id].get("hostname") or best_dev_id)
                    access_port = best_m_row["interface_name"] or access_port
                    if vlan_id is None:
                        vlan_id = best_m_row["vlan_id"]
            candidates.append({
                "kind": "endpoint_arp_nd",
                "device_id": access_dev_id,
                "hostname": access_hostname,
                "interface": access_port,
                "mac": mac or None,
                "vlan": vlan_id,
                "vrf": entry["vrf"],
                "gateway_device_id": gw_id,
                "gateway_hostname": _str(gw_dev.get("hostname") or gw_id),
                "gateway_interface": gw_iface or None,
                "subnet": subnet_str,
                "evidence_type": "nd_mac_snapshot" if resolved_af == "ipv6" else "arp_mac_snapshot",
                "observed_at": entry["observed_at"],
            })

        # 3) Connected subnet match without ARP/ND (used to identify gateway when ARP/ND is missing)
        if not candidates:
            for dev_id, ifaces in auth_interfaces_by_dev.items():
                dev = auth_devices[dev_id]
                for iface in ifaces:
                    _, if_net = _parse_interface_network(iface)
                    if if_net is None or if_net.version != ip_obj.version or ip_obj not in if_net:
                        continue
                    if if_net.prefixlen == ip_obj.max_prefixlen:
                        continue
                    if_vrf = _norm_vrf(iface.get("vrf_name") or iface.get("vrf"))
                    if vrf_filter is not None and if_vrf != vrf_filter:
                        continue
                    if_name = _str(iface.get("interface_name"))
                    vlan_id = _int_or_none(iface.get("access_vlan"))
                    if vlan_id is None and if_name:
                        vm = re.search(r"vlan(?:if)?\s*(\d+)", if_name, re.IGNORECASE)
                        if vm:
                            vlan_id = int(vm.group(1))
                    candidates.append({
                        "kind": "connected_subnet_only",
                        "device_id": dev_id,
                        "hostname": _str(dev.get("hostname") or dev_id),
                        "interface": if_name or None,
                        "mac": None,
                        "vlan": vlan_id,
                        "vrf": if_vrf,
                        "gateway_device_id": dev_id,
                        "gateway_hostname": _str(dev.get("hostname") or dev_id),
                        "gateway_interface": if_name or None,
                        "subnet": str(if_net),
                        "evidence_type": "connected_subnet_no_neighbor",
                        "observed_at": _iso_timestamp(iface.get("last_seen")),
                    })
        return candidates

    src_candidates = _locate_endpoint_candidates(src_ip, req_vrf)
    dst_candidates = _locate_endpoint_candidates(dst_ip, req_vrf)

    def _to_endpoint_summary(query: str, ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, cands: list[dict[str, Any]]) -> dict[str, Any]:
        if len(cands) == 1:
            c = cands[0]
            return {
                "query": query,
                "ip": str(ip_obj),
                "resolved": c["kind"] != "connected_subnet_only",
                "device_id": c["device_id"],
                "hostname": c["hostname"],
                "interface": c["interface"],
                "mac": c["mac"],
                "vlan": c["vlan"],
                "vrf": c["vrf"],
                "gateway_device_id": c["gateway_device_id"],
                "gateway_hostname": c["gateway_hostname"],
                "gateway_interface": c["gateway_interface"],
                "subnet": c["subnet"],
                "evidence_type": c["evidence_type"],
                "observed_at": c["observed_at"],
                "candidates": [],
            }
        loc = _empty_loc(query, str(ip_obj))
        if cands:
            loc["candidates"] = [
                {
                    "device_id": c["device_id"],
                    "hostname": c["hostname"],
                    "interface": c["interface"],
                    "vrf": c["vrf"],
                    "vlan": c["vlan"],
                    "evidence_type": c["evidence_type"],
                }
                for c in cands
            ]
        return loc

    # Check VRF ambiguity & duplicate IP across multiple devices BEFORE forwarding
    def _check_endpoint_ambiguity(label: str, ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, cands: list[dict[str, Any]]) -> tuple[str | None, dict[str, Any] | None]:
        if not cands:
            return None, None
        # Deduplicate identical (vrf, gateway_device_id, device_id, interface) entries
        vrfs = sorted({c["vrf"] for c in cands})
        if req_vrf is None and len(vrfs) > 1:
            boundaries.append(_boundary(
                "ambiguous_vrf",
                layer="endpoint_location",
                severity="error",
                detail=f"{label} IP {ip_obj} exists in multiple VRFs ({', '.join(vrfs)}); specify VRF explicitly.",
                extra={"candidate_vrfs": vrfs},
            ))
            return "ambiguous_vrf", None
        # Check same-VRF duplicate IP across multiple distinct devices (for same VRF)
        distinct_owner_devices = sorted({c["gateway_device_id"] for c in cands if c["kind"] != "connected_subnet_only"})
        if len(distinct_owner_devices) > 1:
            # Allow multiple switches only if same gateway or same MAC? No, distinct gateway/owner devices for same IP in same VRF = duplicate IP
            boundaries.append(_boundary(
                "duplicate_ip_multi_device",
                layer="endpoint_location",
                severity="error",
                vrf=vrfs[0] if vrfs else req_vrf,
                detail=f"{label} IP {ip_obj} is observed on multiple devices in the same VRF.",
            ))
            return "duplicate_ip_multi_device", None
        return None, cands[0]

    src_ambig, src_chosen = _check_endpoint_ambiguity("Source", src_ip, src_candidates)
    dst_ambig, dst_chosen = _check_endpoint_ambiguity("Destination", dst_ip, dst_candidates)

    if src_ambig or dst_ambig:
        stop = src_ambig or dst_ambig
        return _build_response(
            status="blocked",
            stop_reason=stop,
            path_type="unknown",
            resolved_af=resolved_af,
            resolved_vrf=req_vrf,
            src_loc=_to_endpoint_summary(source, src_ip, src_candidates),
            dst_loc=_to_endpoint_summary(destination, dst_ip, dst_candidates),
            src_canonical=str(src_ip),
            dst_canonical=str(dst_ip),
        )

    # Check if source or destination exists ONLY in unauthorized region
    if src_chosen is None and (str(src_ip) in unauth_ip_any or str(src_ip) in unauth_arp_nd_ips):
        boundaries.append(_boundary(
            "unauthorized_region",
            layer="endpoint_location",
            severity="error",
            detail="Source endpoint resides in an unauthorized region; verification stopped without disclosing restricted objects.",
        ))
        return _build_response(
            status="blocked",
            stop_reason="unauthorized_region",
            path_type="unknown",
            resolved_af=resolved_af,
            resolved_vrf=req_vrf,
            src_loc=_empty_loc(source, str(src_ip)),
            dst_loc=_to_endpoint_summary(destination, dst_ip, dst_candidates),
            src_canonical=str(src_ip),
            dst_canonical=str(dst_ip),
        )

    if src_chosen is None:
        boundaries.append(_boundary(
            missing_nbr_code,
            layer="endpoint_location",
            severity="error",
            vrf=req_vrf,
            detail=f"Source endpoint {src_ip} has no snapshot interface or {'ND' if resolved_af == 'ipv6' else 'ARP'} evidence in authorized scope.",
        ))
        return _build_response(
            status="unverifiable",
            stop_reason=missing_nbr_code,
            path_type="unknown",
            resolved_af=resolved_af,
            resolved_vrf=req_vrf,
            src_loc=_empty_loc(source, str(src_ip)),
            dst_loc=_to_endpoint_summary(destination, dst_ip, dst_candidates),
            src_canonical=str(src_ip),
            dst_canonical=str(dst_ip),
        )

    active_vrf = req_vrf or src_chosen["vrf"] or "default"

    # Re-check destination under active_vrf if destination had multiple VRF candidates matching source VRF
    if dst_chosen is not None and dst_chosen["vrf"] != active_vrf and req_vrf is None:
        dst_in_vrf = _locate_endpoint_candidates(dst_ip, active_vrf)
        dst_chosen = dst_in_vrf[0] if len(dst_in_vrf) == 1 else None

    src_loc = _to_endpoint_summary(source, src_ip, [src_chosen])
    dst_loc = _to_endpoint_summary(destination, dst_ip, [dst_chosen] if dst_chosen is not None else [])

    # Check source freshness
    if src_chosen.get("observed_at") and _is_stale(src_chosen["observed_at"], ref_now, time_window_minutes):
        stale_seen = True
        boundaries.append(_boundary(
            "stale_evidence",
            layer="endpoint_location",
            severity="warning",
            device_id=src_chosen["device_id"],
            hostname=src_chosen["hostname"],
            vrf=active_vrf,
            interface=src_chosen["interface"],
            observed_at=src_chosen["observed_at"],
            detail=f"Source endpoint evidence exceeds freshness window ({time_window_minutes}m).",
        ))

    # Helper: lookup L2 MAC forwarding entry on device
    def _find_mac_entry(dev_id: str, mac: str, vlan: int | None) -> dict[str, Any] | None:
        rows = [
            r for r in auth_mac_by_dev.get(dev_id, [])
            if r["mac"] == mac and (vlan is None or r["vlan_id"] is None or r["vlan_id"] == vlan)
        ]
        if not rows:
            return None
        # Prefer exact VLAN match and freshest timestamp
        rows.sort(key=lambda r: (0 if (vlan is not None and r["vlan_id"] == vlan) else 1, r["observed_at"] or ""), reverse=False)
        return rows[0]

    # Helper: find link leaving dev_id via out_port (including LAG/aggregate support)
    def _find_outgoing_link(dev_id: str, out_port: str) -> tuple[str | None, str | None, str | None, str | None, bool, str | None]:
        """Return (remote_dev_id, remote_port, edge_key, aggregate_group, is_unauthorized, observed_at)."""
        agg_group = _resolve_interface_aggregate(auth_interfaces_by_dev.get(dev_id, []), out_port)
        for lk in active_links:
            ep = _link_endpoints_for_device(lk, dev_id)
            if ep is None:
                continue
            local_port, local_agg, remote_dev_id, remote_port, remote_agg, edge_key, member_ports = ep
            if _link_matches_port(local_port, local_agg, member_ports, out_port, agg_group):
                eff_agg = local_agg or agg_group or (remote_agg if _is_lag_interface(remote_agg) else None)
                obs = _iso_timestamp(lk.get("last_seen") or lk.get("updated_at"))
                if remote_dev_id == "__unauthorized__" or remote_dev_id not in auth_ids:
                    return None, None, None, eff_agg, True, obs
                return remote_dev_id, (remote_agg or remote_port or None), edge_key, eff_agg, False, obs
        return None, None, None, agg_group, False, None

    # Helper: verify L2 forwarding chain from start_dev to target_mac (in vlan)
    # Stops at target_stop_dev if specified (e.g., reaching gateway), else continues to access edge port.
    def _walk_l2_to_mac(
        *,
        start_dev_id: str,
        initial_in_interface: str | None,
        target_mac: str,
        vlan: int | None,
        target_ip_label: str,
        stop_at_device_id: str | None = None,
    ) -> tuple[bool, str | None, str | None]:
        """Returns (success, stop_reason, terminal_in_interface_if_stopped_at_device)."""
        nonlocal stale_seen
        curr_dev_id = start_dev_id
        curr_in_if = initial_in_interface
        visited_l2: set[str] = set()

        while True:
            if len(hops) >= safe_max_hops:
                boundaries.append(_boundary(
                    "max_hops_exceeded",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_dev_id,
                    hostname=_str(auth_devices[curr_dev_id].get("hostname") or curr_dev_id),
                    vrf=active_vrf,
                    detail=f"Exceeded maximum hop limit ({safe_max_hops}) during L2 forwarding.",
                ))
                return False, "max_hops_exceeded", None

            if curr_dev_id in visited_l2:
                boundaries.append(_boundary(
                    "routing_loop",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_dev_id,
                    hostname=_str(auth_devices[curr_dev_id].get("hostname") or curr_dev_id),
                    vrf=active_vrf,
                    detail=f"Forwarding loop detected revisiting device {auth_devices[curr_dev_id].get('hostname') or curr_dev_id}.",
                ))
                return False, "routing_loop", None
            visited_l2.add(curr_dev_id)

            dev = auth_devices[curr_dev_id]
            dev_host = _str(dev.get("hostname") or curr_dev_id)
            if _str(dev.get("status")).lower() in _OFFLINE_STATUSES:
                boundaries.append(_boundary(
                    "device_offline",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    detail=f"Device {dev_host} is offline in current snapshot.",
                ))
                return False, "device_offline", None

            if stop_at_device_id and curr_dev_id == stop_at_device_id:
                return True, None, curr_in_if

            mac_entry = _find_mac_entry(curr_dev_id, target_mac, vlan)
            if mac_entry is None:
                boundaries.append(_boundary(
                    "missing_mac",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    detail=f"MAC table on {dev_host} has no forwarding entry for {target_mac}" + (f" (VLAN {vlan})" if vlan is not None else "") + ".",
                ))
                return False, "missing_mac", None

            if _is_stale(mac_entry["observed_at"], ref_now, time_window_minutes):
                stale_seen = True
                boundaries.append(_boundary(
                    "stale_evidence",
                    layer="forwarding_path",
                    severity="warning",
                    device_id=curr_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=mac_entry["interface_name"],
                    observed_at=mac_entry["observed_at"],
                    detail=f"MAC forwarding evidence on {dev_host} exceeds freshness window ({time_window_minutes}m).",
                ))

            out_port = mac_entry["interface_name"]
            remote_dev_id, remote_port, edge_key, agg_group, is_unauth, link_obs = _find_outgoing_link(curr_dev_id, out_port)
            if is_unauth:
                hops.append({
                    "hop_index": len(hops) + 1,
                    "device_id": curr_dev_id,
                    "hostname": dev_host,
                    "in_interface": curr_in_if,
                    "out_interface": out_port,
                    "next_hop": None,
                    "vrf": active_vrf,
                    "vlan": vlan if vlan is not None else mac_entry["vlan_id"],
                    "evidence_type": "l2_lag_mac" if agg_group else "l2_mac_vlan",
                    "observed_at": mac_entry["observed_at"],
                    "aggregate_group": agg_group,
                    "ecmp_branches": [],
                    "edge_key": None,
                })
                boundaries.append(_boundary(
                    "unauthorized_region",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=out_port,
                    observed_at=mac_entry["observed_at"],
                    detail="L2 forwarding egress crosses into an unauthorized region; stopped without disclosing restricted objects.",
                ))
                return False, "unauthorized_region", None

            if link_obs and _is_stale(link_obs, ref_now, time_window_minutes):
                stale_seen = True
                boundaries.append(_boundary(
                    "stale_evidence",
                    layer="forwarding_path",
                    severity="warning",
                    device_id=curr_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=out_port,
                    observed_at=link_obs,
                    detail=f"LLDP/topology link evidence on {dev_host}:{out_port} exceeds freshness window ({time_window_minutes}m).",
                ))

            if remote_dev_id is None:
                # Reached access edge port
                if stop_at_device_id and curr_dev_id != stop_at_device_id:
                    boundaries.append(_boundary(
                        "evidence_conflict",
                        layer="forwarding_path",
                        severity="error",
                        device_id=curr_dev_id,
                        hostname=dev_host,
                        vrf=active_vrf,
                        interface=out_port,
                        detail=f"L2 MAC egress {out_port} on {dev_host} has no topology link toward gateway.",
                    ))
                    return False, "evidence_conflict", None
                hops.append({
                    "hop_index": len(hops) + 1,
                    "device_id": curr_dev_id,
                    "hostname": dev_host,
                    "in_interface": curr_in_if,
                    "out_interface": out_port,
                    "next_hop": target_ip_label,
                    "vrf": active_vrf,
                    "vlan": vlan if vlan is not None else mac_entry["vlan_id"],
                    "evidence_type": "l2_lag_mac" if agg_group else "l2_mac_vlan",
                    "observed_at": mac_entry["observed_at"],
                    "aggregate_group": agg_group,
                    "ecmp_branches": [],
                    "edge_key": None,
                })
                return True, None, None

            # Transit L2 hop to next authorized device
            remote_host = _str(auth_devices[remote_dev_id].get("hostname") or remote_dev_id)
            hops.append({
                "hop_index": len(hops) + 1,
                "device_id": curr_dev_id,
                "hostname": dev_host,
                "in_interface": curr_in_if,
                "out_interface": out_port,
                "next_hop": remote_host,
                "vrf": active_vrf,
                "vlan": vlan if vlan is not None else mac_entry["vlan_id"],
                "evidence_type": "l2_lag_mac" if agg_group else "l2_mac_vlan",
                "observed_at": mac_entry["observed_at"],
                "aggregate_group": agg_group,
                "ecmp_branches": [],
                "edge_key": edge_key,
            })
            curr_dev_id = remote_dev_id
            curr_in_if = remote_port

    # Determine whether source and destination are in the same subnet (L2) vs cross-subnet (L3)
    src_net = _parse_network(src_chosen.get("subnet")) if src_chosen.get("subnet") else None
    same_subnet = False
    if src_net is not None and src_net.version == dst_ip.version and dst_ip in src_net:
        same_subnet = True
    elif (
        dst_chosen is not None
        and src_chosen.get("vlan") is not None
        and dst_chosen.get("vlan") is not None
        and src_chosen["vlan"] == dst_chosen["vlan"]
        and src_chosen.get("gateway_device_id") == dst_chosen.get("gateway_device_id")
        and src_chosen.get("kind") == "endpoint_arp_nd"
        and dst_chosen.get("kind") == "endpoint_arp_nd"
    ):
        same_subnet = True

    # ------------------------------------------------------------------
    # PATH A: Same-subnet L2 verification
    # ------------------------------------------------------------------
    if same_subnet:
        vlan = src_chosen.get("vlan") if src_chosen.get("vlan") is not None else (dst_chosen.get("vlan") if dst_chosen else None)
        if dst_chosen is None or (dst_chosen["kind"] == "connected_subnet_only" and not dst_chosen.get("mac")):
            # Missing ARP/ND for destination in same subnet
            boundaries.append(_boundary(
                missing_nbr_code,
                layer="forwarding_path",
                severity="error",
                device_id=src_chosen["gateway_device_id"],
                hostname=src_chosen["gateway_hostname"],
                vrf=active_vrf,
                detail=f"Missing {'ND' if resolved_af == 'ipv6' else 'ARP'} snapshot for destination {dst_ip} in subnet {src_chosen.get('subnet') or ''}.",
            ))
            return _build_response(
                status="partial" if hops else "unverifiable",
                stop_reason=missing_nbr_code,
                path_type="same_subnet_l2",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        dst_mac = dst_chosen.get("mac")
        if not dst_mac:
            boundaries.append(_boundary(
                missing_nbr_code,
                layer="forwarding_path",
                severity="error",
                device_id=src_chosen["device_id"],
                hostname=src_chosen["hostname"],
                vrf=active_vrf,
                detail=f"Destination {dst_ip} has no resolved MAC address in snapshot {'ND' if resolved_af == 'ipv6' else 'ARP'} evidence.",
            ))
            return _build_response(
                status="unverifiable",
                stop_reason=missing_nbr_code,
                path_type="same_subnet_l2",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        if dst_chosen.get("observed_at") and _is_stale(dst_chosen["observed_at"], ref_now, time_window_minutes):
            stale_seen = True
            boundaries.append(_boundary(
                "stale_evidence",
                layer="endpoint_location",
                severity="warning",
                device_id=dst_chosen["device_id"],
                hostname=dst_chosen["hostname"],
                vrf=active_vrf,
                interface=dst_chosen["interface"],
                observed_at=dst_chosen["observed_at"],
                detail=f"Destination endpoint evidence exceeds freshness window ({time_window_minutes}m).",
            ))

        ok, stop, _ = _walk_l2_to_mac(
            start_dev_id=src_chosen["device_id"],
            initial_in_interface=src_chosen["interface"],
            target_mac=dst_mac,
            vlan=vlan,
            target_ip_label=str(dst_ip),
        )
        if not ok:
            status = "blocked" if stop in {"device_offline", "unauthorized_region", "routing_loop"} else ("partial" if hops else "unverifiable")
            return _build_response(
                status=status,
                stop_reason=stop,
                path_type="same_subnet_l2",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        boundaries.append(_boundary(
            "same_subnet_l2",
            layer="forwarding_path",
            severity="info",
            vrf=active_vrf,
            detail=f"Verified same-subnet L2 forwarding path across {len(hops)} hop(s)" + (f" in VLAN {vlan}" if vlan is not None else "") + ".",
        ))
        final_status = "partial" if stale_seen else "verified"
        final_stop = "stale_evidence" if stale_seen else None
        return _build_response(
            status=final_status,
            stop_reason=final_stop,
            path_type="same_subnet_l2",
            resolved_af=resolved_af,
            resolved_vrf=active_vrf,
            src_loc=src_loc,
            dst_loc=dst_loc,
            src_canonical=str(src_ip),
            dst_canonical=str(dst_ip),
        )

    # ------------------------------------------------------------------
    # PATH B: Cross-subnet L3 verification
    # ------------------------------------------------------------------
    # Step B1: If source sits on an access switch distinct from its L3 gateway, walk L2 to gateway
    curr_l3_dev_id = src_chosen["gateway_device_id"]
    curr_l3_in_if = src_chosen["gateway_interface"]

    if src_chosen["device_id"] != curr_l3_dev_id:
        gw_mac = iface_mac_map.get((curr_l3_dev_id, _norm_if(curr_l3_in_if)))
        if gw_mac:
            ok_gw, stop_gw, arrived_in_if = _walk_l2_to_mac(
                start_dev_id=src_chosen["device_id"],
                initial_in_interface=src_chosen["interface"],
                target_mac=gw_mac,
                vlan=src_chosen.get("vlan"),
                target_ip_label=_str(auth_devices[curr_l3_dev_id].get("hostname") or curr_l3_dev_id),
                stop_at_device_id=curr_l3_dev_id,
            )
            if not ok_gw:
                status = "blocked" if stop_gw in {"device_offline", "unauthorized_region", "routing_loop"} else ("partial" if hops else "unverifiable")
                return _build_response(
                    status=status,
                    stop_reason=stop_gw,
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )
            if arrived_in_if:
                curr_l3_in_if = arrived_in_if
        else:
            # Verify via source MAC entry on gateway pointing toward access switch (without fabricating physical path)
            src_mac = src_chosen.get("mac")
            if src_mac:
                gw_mac_row = _find_mac_entry(curr_l3_dev_id, src_mac, src_chosen.get("vlan"))
                if gw_mac_row is not None:
                    rem_dev, rem_port, edge_key, agg_group, is_unauth, _ = _find_outgoing_link(curr_l3_dev_id, gw_mac_row["interface_name"])
                    if not is_unauth and rem_dev == src_chosen["device_id"]:
                        hops.append({
                            "hop_index": len(hops) + 1,
                            "device_id": src_chosen["device_id"],
                            "hostname": src_chosen["hostname"],
                            "in_interface": src_chosen["interface"],
                            "out_interface": rem_port,
                            "next_hop": _str(auth_devices[curr_l3_dev_id].get("hostname") or curr_l3_dev_id),
                            "vrf": active_vrf,
                            "vlan": src_chosen.get("vlan"),
                            "evidence_type": "l2_lag_mac" if agg_group else "l2_mac_vlan",
                            "observed_at": gw_mac_row["observed_at"],
                            "aggregate_group": agg_group,
                            "ecmp_branches": [],
                            "edge_key": edge_key,
                        })
                        curr_l3_in_if = gw_mac_row["interface_name"]

    # Step B2: L3 RIB/VRF hop-by-hop forwarding walk
    visited_l3: set[tuple[str, str]] = set()

    def _select_best_routes(dev_id: str, vrf_name: str, target_ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[dict[str, Any]]:
        matches = [
            r for r in auth_routes_by_dev.get(dev_id, [])
            if r["af"] == resolved_af and r["vrf"] == vrf_name and target_ip in r["network"]
        ]
        if not matches:
            return []
        max_prefix = max(r["network"].prefixlen for r in matches)
        lpm = [r for r in matches if r["network"].prefixlen == max_prefix]
        min_pref = min(r["preference"] for r in lpm)
        best_pref = [r for r in lpm if r["preference"] == min_pref]
        min_metric = min(r["metric"] for r in best_pref)
        best = [r for r in best_pref if r["metric"] == min_metric]
        # Deduplicate identical (next_hop, out_interface)
        dedup: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for r in best:
            key = (_str(r["next_hop"]).lower(), _norm_if(r["out_interface"]))
            if key not in seen_keys:
                seen_keys.add(key)
                dedup.append(r)
        return dedup

    def _resolve_next_hop_device(
        curr_dev_id: str,
        next_hop_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
        out_if: str,
        vrf_name: str,
    ) -> tuple[str | None, str | None, str | None, str | None, str | None]:
        """Return (next_dev_id, next_in_if, edge_key, aggregate_group, error_code)."""
        nh_str = str(next_hop_ip)
        link_dev, link_port, edge_key, agg_group, is_unauth, link_obs = _find_outgoing_link(curr_dev_id, out_if) if out_if else (None, None, None, None, False, None)
        if is_unauth:
            return None, None, None, agg_group, "unauthorized_region"

        # Check if next-hop IP belongs to an unauthorized device
        if (vrf_name, nh_str) in unauth_ip_keys or nh_str in unauth_ip_any:
            return None, None, None, agg_group, "unauthorized_region"

        # Find authorized devices owning next_hop_ip (in vrf_name)
        owners: list[tuple[str, str | None]] = []
        for did, ifaces in auth_interfaces_by_dev.items():
            for iface in ifaces:
                if_ip, _ = _parse_interface_network(iface)
                if if_ip == next_hop_ip:
                    if_vrf = _norm_vrf(iface.get("vrf_name") or iface.get("vrf"))
                    if if_vrf == vrf_name:
                        owners.append((did, _str(iface.get("interface_name")) or None))
        if not owners:
            for did, dev in auth_devices.items():
                if _parse_ip(dev.get("ip_address")) == next_hop_ip:
                    owners.append((did, None))

        distinct_owners = list(dict.fromkeys(did for did, _ in owners))
        if len(distinct_owners) > 1:
            if link_dev and link_dev in distinct_owners:
                owner_if = next((iname for did, iname in owners if did == link_dev and iname), link_port)
                return link_dev, owner_if, edge_key, agg_group, None
            return None, None, edge_key, agg_group, "duplicate_ip_multi_device"

        if len(distinct_owners) == 1:
            target_dev_id = distinct_owners[0]
            owner_if = next((iname for did, iname in owners if did == target_dev_id and iname), link_port)
            # If outgoing interface link points to a different device than the next-hop IP owner, check conflict
            if link_dev and link_dev != target_dev_id:
                return None, None, None, agg_group, "evidence_conflict"
            # If out_if was empty, try finding a link between curr_dev_id and target_dev_id for highlight edge_key
            if not edge_key:
                for lk in active_links:
                    ep = _link_endpoints_for_device(lk, curr_dev_id)
                    if ep is not None and ep[2] == target_dev_id:
                        edge_key = ep[5]
                        if not agg_group:
                            agg_group = ep[1] or None
                        if not owner_if:
                            owner_if = ep[4] or ep[3] or None
                        break
            return target_dev_id, owner_if, edge_key, agg_group, None

        # Next-hop IP not found on any authorized or unauthorized device
        return None, None, edge_key, agg_group, missing_nbr_code

    while True:
        if len(hops) >= safe_max_hops:
            boundaries.append(_boundary(
                "max_hops_exceeded",
                layer="forwarding_path",
                severity="error",
                device_id=curr_l3_dev_id,
                hostname=_str(auth_devices[curr_l3_dev_id].get("hostname") or curr_l3_dev_id),
                vrf=active_vrf,
                detail=f"Exceeded maximum hop limit ({safe_max_hops}) during L3 forwarding.",
            ))
            return _build_response(
                status="partial",
                stop_reason="max_hops_exceeded",
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        state_key = (curr_l3_dev_id, active_vrf)
        if state_key in visited_l3:
            dev_host = _str(auth_devices[curr_l3_dev_id].get("hostname") or curr_l3_dev_id)
            boundaries.append(_boundary(
                "routing_loop",
                layer="forwarding_path",
                severity="error",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                detail=f"Routing loop detected: forwarding revisited {dev_host} in VRF '{active_vrf}'.",
            ))
            return _build_response(
                status="blocked",
                stop_reason="routing_loop",
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )
        visited_l3.add(state_key)

        dev = auth_devices[curr_l3_dev_id]
        dev_host = _str(dev.get("hostname") or curr_l3_dev_id)
        if _str(dev.get("status")).lower() in _OFFLINE_STATUSES:
            boundaries.append(_boundary(
                "device_offline",
                layer="forwarding_path",
                severity="error",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                detail=f"Intermediate/egress device {dev_host} is offline in snapshot.",
            ))
            return _build_response(
                status="blocked",
                stop_reason="device_offline",
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        # Check PBR policy boundary on current device
        for pbr in auth_pbr_by_dev.get(curr_l3_dev_id, []):
            if _policy_matches_flow(pbr, vrf=active_vrf, src_ip=src_ip, dst_ip=dst_ip, in_interface=curr_l3_in_if):
                boundaries.append(_boundary(
                    "pbr_detected",
                    layer="forwarding_path",
                    severity="warning",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=curr_l3_in_if,
                    observed_at=_iso_timestamp(pbr.get("observed_at")),
                    detail=f"Policy-based routing ({_str(pbr.get('policy_name') or 'PBR')}) overrides normal RIB lookup on {dev_host}.",
                ))
                return _build_response(
                    status="partial",
                    stop_reason="pbr_detected",
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

        # Check if destination IP is directly hosted on this device's interface
        local_dst_if = None
        for iface in auth_interfaces_by_dev.get(curr_l3_dev_id, []):
            if_ip, _ = _parse_interface_network(iface)
            if if_ip == dst_ip and _norm_vrf(iface.get("vrf_name") or iface.get("vrf")) == active_vrf:
                local_dst_if = iface
                break
        if local_dst_if is not None or _parse_ip(dev.get("ip_address")) == dst_ip:
            hops.append({
                "hop_index": len(hops) + 1,
                "device_id": curr_l3_dev_id,
                "hostname": dev_host,
                "in_interface": curr_l3_in_if,
                "out_interface": _str(local_dst_if.get("interface_name")) if local_dst_if else None,
                "next_hop": str(dst_ip),
                "vrf": active_vrf,
                "vlan": None,
                "evidence_type": "l3_local_interface",
                "observed_at": _iso_timestamp(local_dst_if.get("last_seen")) if local_dst_if else None,
                "aggregate_group": None,
                "ecmp_branches": [],
                "edge_key": None,
            })
            boundaries.append(_boundary(
                "cross_subnet_l3",
                layer="forwarding_path",
                severity="info",
                vrf=active_vrf,
                detail=f"Verified cross-subnet L3 path to device interface {dst_ip} in {len(hops)} hop(s).",
            ))
            return _build_response(
                status="partial" if stale_seen else "verified",
                stop_reason="stale_evidence" if stale_seen else None,
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        best_routes = _select_best_routes(curr_l3_dev_id, active_vrf, dst_ip)
        if not best_routes:
            # Check if destination belongs to a directly connected interface subnet on this device
            conn_if = None
            for iface in auth_interfaces_by_dev.get(curr_l3_dev_id, []):
                _, if_net = _parse_interface_network(iface)
                if if_net is not None and if_net.version == dst_ip.version and dst_ip in if_net and _norm_vrf(iface.get("vrf_name") or iface.get("vrf")) == active_vrf:
                    conn_if = iface
                    break
            if conn_if is not None:
                best_routes = [{
                    "device_id": curr_l3_dev_id,
                    "vrf": active_vrf,
                    "network": _parse_interface_network(conn_if)[1],
                    "destination": str(_parse_interface_network(conn_if)[1]),
                    "af": resolved_af,
                    "next_hop": "",
                    "next_hop_ip": None,
                    "out_interface": _str(conn_if.get("interface_name")),
                    "protocol": "connected",
                    "preference": 0,
                    "metric": 0,
                    "observed_at": _iso_timestamp(conn_if.get("last_seen")),
                }]
            else:
                boundaries.append(_boundary(
                    "evidence_conflict",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    detail=f"No matching {resolved_af.upper()} route for {dst_ip} in VRF '{active_vrf}' on {dev_host}.",
                ))
                return _build_response(
                    status="partial" if hops else "unverifiable",
                    stop_reason="evidence_conflict",
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

        # Check NAT boundary on current device for primary route out_interface
        for nat in auth_nat_by_dev.get(curr_l3_dev_id, []):
            if _nat_matches_flow(nat, vrf=active_vrf, src_ip=src_ip, dst_ip=dst_ip, out_interface=best_routes[0]["out_interface"]):
                boundaries.append(_boundary(
                    "nat_boundary",
                    layer="forwarding_path",
                    severity="warning",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=best_routes[0]["out_interface"] or None,
                    observed_at=_iso_timestamp(nat.get("observed_at")),
                    detail=f"NAT translation boundary detected on {dev_host}; post-NAT forwarding cannot be assumed without translated flow context.",
                ))
                return _build_response(
                    status="partial",
                    stop_reason="nat_boundary",
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

        # Check ECMP divergence (multiple equal-cost best routes)
        if len(best_routes) > 1:
            ecmp_divergent_flag = True
            branch_summaries: list[dict[str, Any]] = []
            for route_item in best_routes:
                nh_ip = route_item["next_hop_ip"]
                out_if = route_item["out_interface"]
                if nh_ip is not None:
                    ndev_id, nin_if, ek, agg, err = _resolve_next_hop_device(curr_l3_dev_id, nh_ip, out_if, active_vrf)
                else:
                    ndev_id, nin_if, ek, agg, err = None, None, None, _resolve_interface_aggregate(auth_interfaces_by_dev.get(curr_l3_dev_id, []), out_if), None
                is_unauth_branch = err == "unauthorized_region"
                branch_summaries.append({
                    "out_interface": out_if or None,
                    "next_hop": None if is_unauth_branch else (route_item["next_hop"] or None),
                    "next_device_id": None if is_unauth_branch else ndev_id,
                    "next_hostname": None if (is_unauth_branch or not ndev_id) else _str(auth_devices[ndev_id].get("hostname") or ndev_id),
                    "next_in_interface": None if is_unauth_branch else nin_if,
                    "protocol": route_item["protocol"],
                    "prefix": route_item["destination"],
                    "metric": route_item["metric"],
                    "aggregate_group": agg,
                    "edge_key": None if is_unauth_branch else ek,
                    "observed_at": route_item["observed_at"],
                    "unauthorized": is_unauth_branch,
                })
            ecmp_branches_top = branch_summaries
            hops.append({
                "hop_index": len(hops) + 1,
                "device_id": curr_l3_dev_id,
                "hostname": dev_host,
                "in_interface": curr_l3_in_if,
                "out_interface": best_routes[0]["out_interface"] or None,
                "next_hop": None,
                "vrf": active_vrf,
                "vlan": None,
                "evidence_type": "l3_route_ecmp",
                "observed_at": best_routes[0]["observed_at"],
                "aggregate_group": None,
                "ecmp_branches": branch_summaries,
                "edge_key": None,
            })
            boundaries.append(_boundary(
                "ecmp_divergent",
                layer="forwarding_path",
                severity="warning",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                observed_at=best_routes[0]["observed_at"],
                detail=f"ECMP divergence on {dev_host}: {len(branch_summaries)} equal-cost routes match {best_routes[0]['destination']}.",
                extra={"branch_count": len(branch_summaries)},
            ))
            return _build_response(
                status="partial",
                stop_reason="ecmp_divergent",
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        route = best_routes[0]
        if _is_stale(route["observed_at"], ref_now, time_window_minutes):
            stale_seen = True
            boundaries.append(_boundary(
                "stale_evidence",
                layer="forwarding_path",
                severity="warning",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                interface=route["out_interface"] or None,
                observed_at=route["observed_at"],
                detail=f"Route evidence for {route['destination']} on {dev_host} exceeds freshness window ({time_window_minutes}m).",
            ))

        is_direct_route = (
            route["protocol"] in _DIRECT_PROTOCOLS
            or _str(route["next_hop"]).lower() in _ZERO_NEXT_HOPS
            or route["next_hop_ip"] == dst_ip
        )

        # Direct / Connected egress gateway -> resolve ARP/ND and final L2 delivery
        if is_direct_route:
            # Find ARP (IPv4) or ND (IPv6) on curr_l3_dev_id for dst_ip
            nbr_matches = [
                e for e in auth_arp_nd
                if e["device_id"] == curr_l3_dev_id and e["ip"] == str(dst_ip) and e["af"] == resolved_af and e["vrf"] == active_vrf
            ]
            if not nbr_matches:
                boundaries.append(_boundary(
                    missing_nbr_code,
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=route["out_interface"] or None,
                    observed_at=route["observed_at"],
                    detail=f"Egress gateway {dev_host} has connected route {route['destination']} but no {'ND' if resolved_af == 'ipv6' else 'ARP'} entry for {dst_ip}.",
                ))
                return _build_response(
                    status="partial",
                    stop_reason=missing_nbr_code,
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

            nbr = nbr_matches[0]
            if _is_stale(nbr["observed_at"], ref_now, time_window_minutes):
                stale_seen = True
                boundaries.append(_boundary(
                    "stale_evidence",
                    layer="forwarding_path",
                    severity="warning",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=nbr["interface_name"] or route["out_interface"] or None,
                    observed_at=nbr["observed_at"],
                    detail=f"{'ND' if resolved_af == 'ipv6' else 'ARP'} evidence for {dst_ip} on {dev_host} exceeds freshness window ({time_window_minutes}m).",
                ))

            dst_mac = nbr["mac"]
            egress_vlan = nbr["vlan_id"]
            if not dst_mac:
                boundaries.append(_boundary(
                    missing_nbr_code,
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    detail=f"Incomplete {'ND' if resolved_af == 'ipv6' else 'ARP'} entry (missing MAC) for {dst_ip} on {dev_host}.",
                ))
                return _build_response(
                    status="partial",
                    stop_reason=missing_nbr_code,
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

            # Check if gateway's egress interface is a direct L3 routed interface (non-SVI physical/LAG with no MAC table needed)
            gw_out_if = nbr["interface_name"] or route["out_interface"]
            gw_mac_entry = _find_mac_entry(curr_l3_dev_id, dst_mac, egress_vlan)
            if gw_mac_entry is None:
                # Check if gw_out_if is an explicit L3 point-to-point/routed port (is_l3=True and not SVI/VLAN)
                is_routed_p2p = False
                for iface in auth_interfaces_by_dev.get(curr_l3_dev_id, []):
                    if _norm_if(iface.get("interface_name")) == _norm_if(gw_out_if):
                        if iface.get("is_l3") in (True, 1, "1", "true") and "vlan" not in _norm_if(gw_out_if) and egress_vlan is None:
                            is_routed_p2p = True
                        break
                if is_routed_p2p:
                    agg_group = _resolve_interface_aggregate(auth_interfaces_by_dev.get(curr_l3_dev_id, []), gw_out_if)
                    hops.append({
                        "hop_index": len(hops) + 1,
                        "device_id": curr_l3_dev_id,
                        "hostname": dev_host,
                        "in_interface": curr_l3_in_if,
                        "out_interface": gw_out_if or None,
                        "next_hop": str(dst_ip),
                        "vrf": active_vrf,
                        "vlan": None,
                        "evidence_type": "l3_connected_nd" if resolved_af == "ipv6" else "l3_connected_arp",
                        "observed_at": nbr["observed_at"] or route["observed_at"],
                        "aggregate_group": agg_group,
                        "ecmp_branches": [],
                        "edge_key": None,
                    })
                    boundaries.append(_boundary(
                        "cross_subnet_l3",
                        layer="forwarding_path",
                        severity="info",
                        vrf=active_vrf,
                        detail=f"Verified cross-subnet L3 path ({resolved_af.upper()}) in {len(hops)} hop(s).",
                    ))
                    return _build_response(
                        status="partial" if stale_seen else "verified",
                        stop_reason="stale_evidence" if stale_seen else None,
                        path_type="cross_subnet_l3",
                        resolved_af=resolved_af,
                        resolved_vrf=active_vrf,
                        src_loc=src_loc,
                        dst_loc=dst_loc,
                        src_canonical=str(src_ip),
                        dst_canonical=str(dst_ip),
                    )
                boundaries.append(_boundary(
                    "missing_mac",
                    layer="forwarding_path",
                    severity="error",
                    device_id=curr_l3_dev_id,
                    hostname=dev_host,
                    vrf=active_vrf,
                    interface=gw_out_if or None,
                    observed_at=nbr["observed_at"],
                    detail=f"Egress gateway {dev_host} resolved {'ND' if resolved_af == 'ipv6' else 'ARP'} ({dst_mac}) but has no MAC forwarding entry.",
                ))
                return _build_response(
                    status="partial",
                    stop_reason="missing_mac",
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

            # Walk L2 from egress gateway down to destination access port
            hops_before_egress = len(hops)
            ok_egress, stop_egress, _ = _walk_l2_to_mac(
                start_dev_id=curr_l3_dev_id,
                initial_in_interface=curr_l3_in_if,
                target_mac=dst_mac,
                vlan=egress_vlan,
                target_ip_label=str(dst_ip),
            )
            if len(hops) > hops_before_egress:
                # Annotate the gateway hop's evidence_type to reflect L3 connected + ARP/ND + MAC
                gw_hop = hops[hops_before_egress]
                if gw_hop["evidence_type"] == "l2_mac_vlan":
                    gw_hop["evidence_type"] = "l3_connected_nd_mac" if resolved_af == "ipv6" else "l3_connected_arp_mac"
            if not ok_egress:
                status = "blocked" if stop_egress in {"device_offline", "unauthorized_region", "routing_loop"} else "partial"
                return _build_response(
                    status=status,
                    stop_reason=stop_egress,
                    path_type="cross_subnet_l3",
                    resolved_af=resolved_af,
                    resolved_vrf=active_vrf,
                    src_loc=src_loc,
                    dst_loc=dst_loc,
                    src_canonical=str(src_ip),
                    dst_canonical=str(dst_ip),
                )

            boundaries.append(_boundary(
                "cross_subnet_l3",
                layer="forwarding_path",
                severity="info",
                vrf=active_vrf,
                detail=f"Verified cross-subnet L3 path ({resolved_af.upper()}) across {len(hops)} hop(s).",
            ))
            return _build_response(
                status="partial" if stale_seen else "verified",
                stop_reason="stale_evidence" if stale_seen else None,
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        # Remote next-hop L3 transit
        nh_ip = route["next_hop_ip"]
        out_if = route["out_interface"]
        if nh_ip is None:
            boundaries.append(_boundary(
                "evidence_conflict",
                layer="forwarding_path",
                severity="error",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                interface=out_if or None,
                detail=f"Invalid next-hop '{route['next_hop']}' in route {route['destination']} on {dev_host}.",
            ))
            return _build_response(
                status="partial" if hops else "unverifiable",
                stop_reason="evidence_conflict",
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        next_dev_id, next_in_if, edge_key, agg_group, err_code = _resolve_next_hop_device(
            curr_l3_dev_id, nh_ip, out_if, active_vrf
        )
        if err_code is not None:
            # Record current authorized hop (masking next_hop when unauthorized!)
            hops.append({
                "hop_index": len(hops) + 1,
                "device_id": curr_l3_dev_id,
                "hostname": dev_host,
                "in_interface": curr_l3_in_if,
                "out_interface": out_if or None,
                "next_hop": None if err_code == "unauthorized_region" else str(nh_ip),
                "vrf": active_vrf,
                "vlan": None,
                "evidence_type": "l3_route_lag" if agg_group else ("l3_route_ipv6" if resolved_af == "ipv6" else "l3_route_ipv4"),
                "observed_at": route["observed_at"],
                "aggregate_group": agg_group,
                "ecmp_branches": [],
                "edge_key": None if err_code == "unauthorized_region" else edge_key,
            })
            if err_code == "unauthorized_region":
                detail = "Next hop crosses into an unauthorized region; verification stopped without disclosing restricted objects."
                status = "blocked"
            elif err_code == "duplicate_ip_multi_device":
                detail = f"Next-hop IP {nh_ip} is owned by multiple devices in VRF '{active_vrf}'."
                status = "blocked"
            elif err_code == "evidence_conflict":
                detail = f"Route next-hop {nh_ip} via {out_if} conflicts with snapshot topology adjacency on {dev_host}."
                status = "partial"
            else:
                detail = f"Next-hop {nh_ip} from {dev_host} has no authorized device or {'ND' if resolved_af == 'ipv6' else 'ARP'} snapshot resolution."
                status = "partial"
            boundaries.append(_boundary(
                err_code,
                layer="forwarding_path",
                severity="error",
                device_id=curr_l3_dev_id,
                hostname=dev_host,
                vrf=active_vrf,
                interface=out_if or None,
                observed_at=route["observed_at"],
                detail=detail,
            ))
            return _build_response(
                status=status,
                stop_reason=err_code,
                path_type="cross_subnet_l3",
                resolved_af=resolved_af,
                resolved_vrf=active_vrf,
                src_loc=src_loc,
                dst_loc=dst_loc,
                src_canonical=str(src_ip),
                dst_canonical=str(dst_ip),
            )

        hops.append({
            "hop_index": len(hops) + 1,
            "device_id": curr_l3_dev_id,
            "hostname": dev_host,
            "in_interface": curr_l3_in_if,
            "out_interface": out_if or None,
            "next_hop": str(nh_ip),
            "vrf": active_vrf,
            "vlan": None,
            "evidence_type": "l3_route_lag" if agg_group else ("l3_route_ipv6" if resolved_af == "ipv6" else "l3_route_ipv4"),
            "observed_at": route["observed_at"],
            "aggregate_group": agg_group,
            "ecmp_branches": [],
            "edge_key": edge_key,
        })
        assert next_dev_id is not None
        curr_l3_dev_id = next_dev_id
        curr_l3_in_if = next_in_if


def _fetchall_dicts(conn, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(sql, params).fetchall()
    except Exception:
        return []
    return [dict(r) for r in rows]


def verify_topology_path(
    conn,
    *,
    tenant_id: str,
    source: str,
    destination: str,
    vrf: str | None = None,
    address_family: str = "auto",
    time_window_minutes: int | None = None,
    device_ids: list[str] | None = None,
    max_hops: int = 16,
) -> dict[str, Any]:
    """Load read-only snapshots from DB and verify path strictly within tenant & authorized device scope.

    Never initiates live device probes (SSH/SNMP) and never calls /api/ip-locator.
    """
    clean_tenant = _str(tenant_id)
    if clean_tenant:
        devices = _fetchall_dicts(
            conn,
            "SELECT id, hostname, ip_address, status, role, site, site_id, tenant_id "
            "FROM devices WHERE COALESCE(tenant_id, 'tenant-default') = ? ORDER BY id",
            (clean_tenant,),
        )
    else:
        devices = _fetchall_dicts(
            conn,
            "SELECT id, hostname, ip_address, status, role, site, site_id, tenant_id "
            "FROM devices ORDER BY id",
        )

    tenant_dev_ids = [_str(d.get("id")) for d in devices if _str(d.get("id"))]
    if not tenant_dev_ids:
        return verify_path_from_snapshots(
            source=source,
            destination=destination,
            devices=[],
            vrf=vrf,
            address_family=address_family,
            time_window_minutes=time_window_minutes,
            authorized_device_ids=device_ids,
            max_hops=max_hops,
        )

    marks = ", ".join("?" for _ in tenant_dev_ids)
    dev_params = tuple(tenant_dev_ids)

    interfaces = _fetchall_dicts(
        conn,
        f"SELECT i.id, i.device_id, i.interface_name, i.admin_status, i.oper_status, "
        f"i.mac_address, i.interface_type, i.channel_group, i.vrf_id, "
        f"COALESCE(v.vrf_name, 'default') AS vrf_name, "
        f"i.switchport_mode, i.access_vlan, i.native_vlan, i.allowed_vlans, "
        f"i.primary_ip, i.ip_address, i.ip_prefix_length, i.ip_version, i.is_l3, "
        f"i.last_seen, i.lag_id "
        f"FROM interfaces i LEFT JOIN vrfs v ON v.id = i.vrf_id "
        f"WHERE i.device_id IN ({marks})",
        dev_params,
    )

    if device_ids is not None:
        auth_dev_ids = [d for d in tenant_dev_ids if d in set(str(x) for x in device_ids)]
    else:
        auth_dev_ids = tenant_dev_ids

    if auth_dev_ids:
        auth_marks = ", ".join("?" for _ in auth_dev_ids)
        auth_params = tuple(auth_dev_ids)
        routes = _fetchall_dicts(
            conn,
            f"SELECT id, device_id, vrf_name, destination, next_hop, outgoing_interface, "
            f"protocol, metric, preference, active, last_updated "
            f"FROM route_table WHERE device_id IN ({auth_marks}) AND COALESCE(active, 1) = 1",
            auth_params,
        )
        cached_routes = _fetchall_dicts(
            conn,
            f"SELECT id, device_id, vrf_name, prefix, mask, next_hop, protocol, "
            f"interface AS outgoing_interface, metric, last_update AS last_updated "
            f"FROM route_cache WHERE device_id IN ({auth_marks})",
            auth_params,
        )
        if cached_routes:
            existing_devs = {(_str(r.get("device_id")), _norm_vrf(r.get("vrf_name"))) for r in routes}
            for cr in cached_routes:
                key = (_str(cr.get("device_id")), _norm_vrf(cr.get("vrf_name")))
                if key not in existing_devs:
                    routes.append(cr)
        mac_entries = _fetchall_dicts(
            conn,
            f"SELECT id, device_id, mac_address, interface_name, vlan_id, entry_type, last_updated "
            f"FROM mac_table WHERE device_id IN ({auth_marks})",
            auth_params,
        )
        neighbor_entries = _fetchall_dicts(
            conn,
            f"SELECT id, device_id, local_interface, neighbor_hostname, neighbor_interface, "
            f"neighbor_ip, protocol, last_updated "
            f"FROM neighbor_table WHERE device_id IN ({auth_marks})",
            auth_params,
        )
    else:
        routes = []
        mac_entries = []
        neighbor_entries = []

    # ARP/ND table: read for tenant devices so unauthorized endpoint boundary can be detected safely
    # (verify_path_from_snapshots strictly strips/never discloses unauthorized ARP/ND rows)
    arp_all = _fetchall_dicts(
        conn,
        f"SELECT id, device_id, ip_address, mac_address, interface_name, vlan_id, last_updated "
        f"FROM arp_table WHERE device_id IN ({marks})",
        dev_params,
    )
    arp_entries: list[dict[str, Any]] = []
    nd_entries: list[dict[str, Any]] = []
    for row in arp_all:
        ip_obj = _parse_ip(row.get("ip_address"))
        if ip_obj is not None and ip_obj.version == 6:
            nd_entries.append(row)
        else:
            arp_entries.append(row)

    # Topology links touching tenant devices (verify_path_from_snapshots filters strictly to authorized_device_ids)
    topology_links = _fetchall_dicts(
        conn,
        f"SELECT id, link_key, source_device_id, source_hostname, source_port, source_port_normalized, "
        f"target_device_id, target_hostname, target_port, target_port_normalized, "
        f"discovery_source, status, is_inferred, last_seen, updated_at, "
        f"link_kind, source_aggregation_name, target_aggregation_name, members_json "
        f"FROM topology_links WHERE source_device_id IN ({marks}) OR target_device_id IN ({marks})",
        dev_params + dev_params,
    )

    return verify_path_from_snapshots(
        source=source,
        destination=destination,
        devices=devices,
        interfaces=interfaces,
        routes=routes,
        arp_entries=arp_entries,
        nd_entries=nd_entries,
        mac_entries=mac_entries,
        topology_links=topology_links,
        neighbor_entries=neighbor_entries,
        vrf=vrf,
        address_family=address_family,
        time_window_minutes=time_window_minutes,
        authorized_device_ids=device_ids,
        max_hops=max_hops,
    )
