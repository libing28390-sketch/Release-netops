"""Cross-vendor lightweight BGP VPNv4 route count statistics (per VRF/VPN-Instance)
and VPNv4 BGP peer parsing for NSOT routing neighbors.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

from database import get_db_connection
from services.ip_locator_parsers import _beijing_now_iso

logger = logging.getLogger(__name__)

_CREATE_BGP_ROUTE_STATS_SQL = """
CREATE TABLE IF NOT EXISTS bgp_route_stats (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    address_family TEXT NOT NULL DEFAULT 'vpnv4',
    vrf_name TEXT NOT NULL DEFAULT 'default',
    route_count INTEGER NOT NULL DEFAULT 0,
    prev_day_count INTEGER,
    delta_count INTEGER,
    snapshot_date TEXT NOT NULL,
    last_updated TEXT NOT NULL
)
"""

_VPN_INSTANCE_RE = re.compile(r"VPN[- ]Instance\s+([^,\s:]+)", re.IGNORECASE)
_TOTAL_ROUTES_RE = re.compile(r"Total\s+Number\s+of\s+Routes\s*:\s*(\d+)", re.IGNORECASE)
_TOTAL_ALL_PE_RE = re.compile(r"Total\s+number\s+of\s+routes\s+from\s+all\s+PE\s*:\s*(\d+)", re.IGNORECASE)
_LOCAL_AS_RE = re.compile(r"local\s+AS(?:\s+number)?\s*[:=]?\s*(\d+)", re.IGNORECASE)
_CISCO_VRF_RE = re.compile(r"(?:default\s+for\s+vrf|for\s+VRF|VRF)\s+([^\s,():]+)", re.IGNORECASE)
_CISCO_NET_ENTRIES_RE = re.compile(r"(\d+)\s+network\s+entries", re.IGNORECASE)
_JUNIPER_TABLE_RE = re.compile(r"^([^\s:]+)\.inet\.0\s*:", re.IGNORECASE)
_JUNIPER_BGP_COUNT_RE = re.compile(r"\bBGP\s*:\s*(\d+)\b", re.IGNORECASE)
_JUNIPER_INSTANCE_RE = re.compile(r"Routing\s+instance\s*:\s*([^\s,]+)", re.IGNORECASE)
_BGP_STATES = {"established", "idle", "active", "connect", "opensent", "openconfirm"}


def _beijing_today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _ensure_bgp_route_stats_table(conn) -> None:
    conn.execute(_CREATE_BGP_ROUTE_STATS_SQL)


def _vendor_family(platform: str) -> str:
    p = str(platform or "").strip().lower()
    if p.startswith("huawei") or "vrp" in p:
        return "huawei"
    if p.startswith("hp_comware") or "h3c" in p or "comware" in p:
        return "h3c"
    if p.startswith("juniper") or "junos" in p:
        return "juniper"
    return "cisco_like"


def parse_vrp_comware_vpnv4_stats(output: str) -> list[dict[str, Any]]:
    """Parse Huawei/H3C `display bgp vpnv4 ... statistics` into per-VPN-Instance count rows."""
    text = str(output or "")
    if not text.strip():
        return []
    rows: list[dict[str, Any]] = []
    current_vrf: str | None = None
    seen_vrfs: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if vm := _VPN_INSTANCE_RE.search(line):
            current_vrf = vm.group(1).strip()
            continue
        if (rm := _TOTAL_ROUTES_RE.search(line)) and current_vrf:
            if current_vrf not in seen_vrfs:
                seen_vrfs.add(current_vrf)
                rows.append({"address_family": "vpnv4", "vrf_name": current_vrf, "route_count": int(rm.group(1))})
            current_vrf = None
    if not rows:
        if am := _TOTAL_ALL_PE_RE.search(text):
            rows.append({"address_family": "vpnv4", "vrf_name": "all", "route_count": int(am.group(1))})
    return rows


def parse_vrp_comware_vpnv4_peers(output: str) -> list[dict[str, Any]]:
    """Parse Huawei `display bgp vpnv4 all peer` or H3C `display bgp peer vpnv4`."""
    text = str(output or "")
    if not text.strip():
        return []
    local_as = int(m.group(1)) if (m := _LOCAL_AS_RE.search(text)) else 0
    current_vrf = "default"
    peers: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if vm := _VPN_INSTANCE_RE.search(line):
            current_vrf = vm.group(1).strip()
            continue
        if lm := _LOCAL_AS_RE.search(line):
            local_as = int(lm.group(1))
            continue
        toks = line.split()
        if len(toks) < 4:
            continue
        try:
            ipaddress.ip_address(toks[0])
        except ValueError:
            continue
        peer_ip = toks[0]
        if (current_vrf, peer_ip) in seen:
            continue
        seen.add((current_vrf, peer_ip))
        remote_as = int(toks[2]) if (toks[1] == "4" and toks[2].isdigit()) else (int(toks[1]) if toks[1].isdigit() else 0)
        if len(toks) >= 8 and toks[-2].lower() in _BGP_STATES:
            state, uptime = toks[-2], toks[-3]
        elif toks[-1].lower() in _BGP_STATES:
            state, uptime = toks[-1], toks[-2]
        else:
            state = toks[-2] if len(toks) >= 3 else toks[-1]
            uptime = toks[-3] if len(toks) >= 4 else ""
        peers.append({
            "protocol": "bgp", "vrf_name": current_vrf, "neighbor_id": peer_ip, "neighbor_ip": peer_ip,
            "local_interface": "", "state": state, "uptime": uptime, "local_as": local_as, "remote_as": remote_as, "area_id": "",
        })
    return peers


def parse_cisco_vpnv4_summary(output: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse Cisco IOS/NX-OS/Arista/Ruijie `show bgp vpnv4 unicast all summary` for per-VRF stats and peers."""
    text = str(output or "")
    if not text.strip():
        return [], []
    local_as = int(m.group(1)) if (m := _LOCAL_AS_RE.search(text)) else 0
    current_vrf = "default"
    vrf_counts: dict[str, int] = {}
    peers: list[dict[str, Any]] = []
    seen_peers: set[tuple[str, str]] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if lm := _LOCAL_AS_RE.search(line):
            local_as = int(lm.group(1))
        if vm := _CISCO_VRF_RE.search(line):
            current_vrf = vm.group(1).strip()
            vrf_counts.setdefault(current_vrf, 0)
            continue
        if nm := _CISCO_NET_ENTRIES_RE.search(line):
            vrf_counts[current_vrf] = max(vrf_counts.get(current_vrf, 0), int(nm.group(1)))
            continue
        toks = line.split()
        if len(toks) < 6:
            continue
        try:
            ipaddress.ip_address(toks[0])
        except ValueError:
            continue
        peer_ip = toks[0]
        remote_as = int(toks[2]) if (toks[1] == "4" and toks[2].isdigit()) else (int(toks[1]) if toks[1].isdigit() else 0)
        last_tok = toks[-1]
        if last_tok.isdigit():
            state = "Established"
            vrf_counts[current_vrf] = vrf_counts.get(current_vrf, 0) + int(last_tok)
        else:
            state = last_tok
            vrf_counts.setdefault(current_vrf, 0)
        uptime = toks[-2] if len(toks) >= 2 else ""
        if (current_vrf, peer_ip) not in seen_peers:
            seen_peers.add((current_vrf, peer_ip))
            peers.append({
                "protocol": "bgp", "vrf_name": current_vrf, "neighbor_id": peer_ip, "neighbor_ip": peer_ip,
                "local_interface": "", "state": state, "uptime": uptime, "local_as": local_as, "remote_as": remote_as, "area_id": "",
            })
    stats = [{"address_family": "vpnv4", "vrf_name": vrf, "route_count": cnt} for vrf, cnt in vrf_counts.items()]
    return stats, peers


def parse_juniper_vpnv4_stats(output: str) -> list[dict[str, Any]]:
    """Parse Juniper `show route summary` for non-default routing-instance `<vrf>.inet.0` BGP counts."""
    text = str(output or "")
    if not text.strip():
        return []
    rows: list[dict[str, Any]] = []
    current_vrf: str | None = None
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if tm := _JUNIPER_TABLE_RE.match(line):
            tbl = tm.group(1).strip()
            # Exclude global inet.0 / internal tables
            current_vrf = None if tbl.lower() in {"inet", "inet6", "mpls", "bgp", "iso", "inet0"} else tbl
            continue
        if current_vrf and (bm := _JUNIPER_BGP_COUNT_RE.search(line)):
            if current_vrf not in seen:
                seen.add(current_vrf)
                rows.append({"address_family": "vpnv4", "vrf_name": current_vrf, "route_count": int(bm.group(1))})
    return rows


def parse_juniper_bgp_peers(output: str) -> list[dict[str, Any]]:
    """Parse Juniper `show bgp summary` for VPN/routing-instance BGP peers."""
    text = str(output or "")
    if not text.strip():
        return []
    current_vrf = "default"
    peers: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if im := _JUNIPER_INSTANCE_RE.search(line):
            current_vrf = im.group(1).strip()
            continue
        toks = line.split()
        if len(toks) < 5:
            continue
        try:
            ipaddress.ip_address(toks[0])
        except ValueError:
            continue
        peer_ip = toks[0]
        if (current_vrf, peer_ip) in seen:
            continue
        seen.add((current_vrf, peer_ip))
        remote_as = int(toks[1]) if toks[1].isdigit() else 0
        state = "Established" if ("/" in toks[-1] or toks[-1].isdigit()) else toks[-1]
        uptime = toks[-2] if len(toks) >= 2 else ""
        peers.append({
            "protocol": "bgp", "vrf_name": current_vrf, "neighbor_id": peer_ip, "neighbor_ip": peer_ip,
            "local_interface": "", "state": state, "uptime": uptime, "local_as": 0, "remote_as": remote_as, "area_id": "",
        })
    return peers


def persist_bgp_route_stats(
    device_id: str,
    stats_rows: list[dict[str, Any]],
    *,
    snapshot_date: str | None = None,
    now_iso: str | None = None,
) -> int:
    """Replace per-device VPNv4 BGP route count rows in bgp_route_stats."""
    if not device_id or not stats_rows:
        return 0
    today = snapshot_date or _beijing_today_str()
    ts = now_iso or _beijing_now_iso()
    conn = get_db_connection()
    try:
        _ensure_bgp_route_stats_table(conn)
        conn.execute("DELETE FROM bgp_route_stats WHERE device_id = ?", (device_id,))
        written = 0
        for item in stats_rows:
            vrf = str(item.get("vrf_name") or "default").strip() or "default"
            count = int(item.get("route_count") or 0)
            row_id = f"{device_id}|vpnv4|{vrf}"
            conn.execute(
                """INSERT INTO bgp_route_stats
                   (id, device_id, address_family, vrf_name, route_count, prev_day_count, delta_count, snapshot_date, last_updated)
                   VALUES (?, ?, 'vpnv4', ?, ?, NULL, NULL, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET
                     route_count = EXCLUDED.route_count,
                     snapshot_date = EXCLUDED.snapshot_date,
                     last_updated = EXCLUDED.last_updated""",
                (row_id, device_id, vrf, count, today, ts),
            )
            written += 1
        conn.commit()
        return written
    finally:
        conn.close()


_VERBOSE_VRF_RE = re.compile(r"(?:IPv4-family\s+for\s+VPN\s+instance|VPN[- ]Instance)\s*[:=]?\s*([^,\s:]+)", re.IGNORECASE)
_VERBOSE_PEER_RE = re.compile(r"BGP\s+Peer\s+is\s+([0-9a-fA-F.:]+)", re.IGNORECASE)
_VERBOSE_UPTIME_RE = re.compile(r"Up\s+for\s+([^\s,;]+)", re.IGNORECASE)


def parse_vrp_comware_vpnv4_peer_verbose_uptimes(output: str) -> dict[tuple[str, str], str]:
    """Extract exact uptime (e.g. 584d16h12m11s) from `display bgp vpnv4 all peer verbose` when summary overflows with `****h`."""
    text = str(output or "")
    if not text.strip():
        return {}
    current_vrf = "default"
    current_peer = ""
    uptimes: dict[tuple[str, str], str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if vm := _VERBOSE_VRF_RE.search(line):
            current_vrf = vm.group(1).strip()
            current_peer = ""
            continue
        if pm := _VERBOSE_PEER_RE.search(line):
            current_peer = pm.group(1).strip()
            continue
        if current_peer and (um := _VERBOSE_UPTIME_RE.search(line)):
            val = um.group(1).strip()
            uptimes[(current_vrf, current_peer)] = val
            uptimes.setdefault(("*", current_peer), val)
    return uptimes


def _fill_overflow_uptimes_on_cli(cli, peers: list[dict[str, Any]], *, family: str, is_vpnv4: bool = True) -> None:
    """For Huawei/H3C peers whose summary uptime overflowed (>9999h -> `****h`), fetch exact `Up for ...` per peer."""
    overflow_peers = [p for p in peers if "*" in str(p.get("uptime") or "") and str(p.get("neighbor_ip") or "").strip()]
    if not overflow_peers:
        return
    seen_ips: list[str] = []
    for p in overflow_peers:
        ip = str(p.get("neighbor_ip") or "").strip()
        if ip and ip not in seen_ips:
            seen_ips.append(ip)
    exact_uptimes: dict[tuple[str, str], str] = {}
    for ip in seen_ips[:20]:
        if family == "huawei":
            cmd = f"display bgp vpnv4 all peer {ip} verbose" if is_vpnv4 else f"display bgp peer {ip} verbose"
        else:
            cmd = f"display bgp peer {ip} vpnv4 verbose" if is_vpnv4 else f"display bgp peer {ip} verbose"
        try:
            out_v = cli.send_command(cmd, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
            exact_uptimes.update(parse_vrp_comware_vpnv4_peer_verbose_uptimes(out_v))
        except Exception:
            continue
    for p in overflow_peers:
        vrf = str(p.get("vrf_name") or "")
        ip = str(p.get("neighbor_ip") or "").strip()
        exact = exact_uptimes.get((vrf, ip)) or exact_uptimes.get(("*", ip))
        if exact:
            p["uptime"] = exact


def resolve_overflow_bgp_uptimes(dev: dict[str, Any], peers: list[dict[str, Any]], *, is_vpnv4: bool = False) -> None:
    """Resolve `****h` overflowed BGP peer uptimes via targeted per-peer verbose CLI."""
    if not any("*" in str(p.get("uptime") or "") for p in peers):
        return
    from core.platform_utils import normalize_device_platform
    from netmiko import ConnectHandler
    from services.network_access_limiter import limited_connect_handler
    from services.operational_data_service import _build_connection_params

    plat = normalize_device_platform(str(dev.get("vendor") or ""), str(dev.get("platform") or ""))
    family = _vendor_family(plat)
    if family not in {"huawei", "h3c"}:
        return
    try:
        cp = _build_connection_params(dev)
        cp.update({"fast_cli": True, "global_delay_factor": 0.3, "timeout": 8, "conn_timeout": 8, "auth_timeout": 10, "banner_timeout": 10, "session_timeout": 20, "blocking_timeout": 15})
        with limited_connect_handler(dev, ConnectHandler, **cp) as cli:
            if cp.get("secret"):
                try:
                    cli.enable()
                except Exception:
                    pass
            _fill_overflow_uptimes_on_cli(cli, peers, family=family, is_vpnv4=is_vpnv4)
    except Exception:
        pass


def collect_device_bgp_stats_and_vpnv4_peers(dev: dict[str, Any]) -> dict[str, Any]:
    """Collect VPNv4 BGP route count statistics and VPNv4 BGP peers across all vendors in one SSH session."""
    from core.platform_utils import normalize_device_platform
    from drivers.ssh_compat import is_ssh_port_open
    from netmiko import ConnectHandler
    from services.network_access_limiter import limited_connect_handler
    from services.operational_data_service import _build_connection_params

    did = str(dev.get("id") or "")
    plat = normalize_device_platform(str(dev.get("vendor") or ""), str(dev.get("platform") or ""))
    port = int(dev.get("management_port") or dev.get("port") or 22)
    if not did or not is_ssh_port_open(dev.get("ip_address"), port):
        return {"device_id": did, "stats": [], "vpnv4_peers": []}

    family = _vendor_family(plat)
    stats: list[dict[str, Any]] = []
    vpnv4_peers: list[dict[str, Any]] = []

    try:
        cp = _build_connection_params(dev)
        cp.update({
            "fast_cli": True,
            "global_delay_factor": 0.3,
            "timeout": 8,
            "conn_timeout": 8,
            "auth_timeout": 10,
            "banner_timeout": 10,
            "session_timeout": 20,
            "blocking_timeout": 15,
        })
        with limited_connect_handler(dev, ConnectHandler, **cp) as cli:
            if cp.get("secret"):
                try:
                    cli.enable()
                except Exception:
                    pass
            if family == "huawei":
                out_vpn = cli.send_command("display bgp vpnv4 all routing-table statistics", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                stats.extend(parse_vrp_comware_vpnv4_stats(out_vpn))
                out_peers = cli.send_command("display bgp vpnv4 all peer", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                vpnv4_peers.extend(parse_vrp_comware_vpnv4_peers(out_peers))
                _fill_overflow_uptimes_on_cli(cli, vpnv4_peers, family="huawei", is_vpnv4=True)
            elif family == "h3c":
                out_vpn = cli.send_command("display bgp routing-table vpnv4 statistics", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                stats.extend(parse_vrp_comware_vpnv4_stats(out_vpn))
                out_peers = cli.send_command("display bgp peer vpnv4", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                vpnv4_peers.extend(parse_vrp_comware_vpnv4_peers(out_peers))
                _fill_overflow_uptimes_on_cli(cli, vpnv4_peers, family="h3c", is_vpnv4=True)
            elif family == "juniper":
                out_sum = cli.send_command("show route summary", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                stats.extend(parse_juniper_vpnv4_stats(out_sum))
                out_peers = cli.send_command("show bgp summary", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                vpnv4_peers.extend(parse_juniper_bgp_peers(out_peers))
            else:
                out_vpn = cli.send_command("show bgp vpnv4 unicast all summary", cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=15)
                c_stats, c_peers = parse_cisco_vpnv4_summary(out_vpn)
                stats.extend(c_stats)
                vpnv4_peers.extend(c_peers)
    except Exception as exc:
        logger.warning("[BGP Stats] SSH collection failed for %s (%s): %s", dev.get("hostname") or did, family, exc)

    return {"device_id": did, "stats": stats, "vpnv4_peers": vpnv4_peers}


def sync_bgp_route_stats_job(device_ids: set[str] | None = None) -> dict[str, Any]:
    """Collect lightweight VPNv4 BGP route counts for online L3 devices across all vendors."""
    from services.collection_plan_service import normalize_device_role, should_collect
    from services.scheduler_service import _L3_ROLES, _fetch_online_devices

    conn = get_db_connection()
    try:
        devices = _fetch_online_devices(conn, device_ids)
    finally:
        conn.close()
    targets = [
        d for d in devices
        if normalize_device_role(d.get("role")) in _L3_ROLES or should_collect(d, "bgp")
    ]
    if not targets:
        return {"target_count": 0, "updated_devices": 0, "rows_written": 0}

    updated_devices = 0
    rows_written = 0
    with ThreadPoolExecutor(max_workers=min(12, len(targets))) as ex:
        fmap = {ex.submit(collect_device_bgp_stats_and_vpnv4_peers, d): d for d in targets}
        for fut in as_completed(fmap):
            try:
                res = fut.result()
                did = res["device_id"]
                if res["stats"]:
                    rows_written += persist_bgp_route_stats(did, res["stats"])
                    updated_devices += 1
            except Exception as exc:
                logger.debug("[BGP Stats] Worker error: %s", exc)
    return {"target_count": len(targets), "updated_devices": updated_devices, "rows_written": rows_written}
