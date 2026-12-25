"""Bounded, positive-only live facts for the IP locator."""
from __future__ import annotations
import asyncio, ipaddress, re, time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping
from core.interface_utils import normalize_interface_name
from database import get_db_connection
_SNMP_VERSIONS = {"1", "v1", "2", "2c", "v2c", "3", "v3", "snmpv3"}
_SNMP_V3 = {"3", "v3", "snmpv3"}
_SVI_RE = re.compile(r"vlan(?:if|[-_ ]?interface)?[-_ ]*\d+", re.I)

@dataclass(frozen=True)
class LocatorFact:
    kind: str
    record: dict[str, Any]
    observed_at: str
    source: str = "snmp_targeted"
    coverage: str = "targeted"

def _text(v: Any) -> str:
    return v.decode("utf-8", errors="strict").strip() if isinstance(v, bytes) else str(v or "").strip()

def _port_key(v: Any) -> str:
    return normalize_interface_name(_text(v)).strip().lower()

def _mac(v: Any) -> str:
    if isinstance(v, (bytes, bytearray, memoryview)):
        v = bytes(v).hex()
    c = re.sub(r"[:.\-]", "", str(v or "").strip().lower())
    return c if (re.fullmatch(r"[0-9a-f]{12}", c) and c != "000000000000" and not (int(c[:2], 16) & 1)) else ""

def _integer(v: Any) -> int:
    if isinstance(v, bool):
        raise ValueError("invalid integer")
    return int(v)

def _scope_profile(device: Mapping[str, Any], tenant_id: str, vrf: str):
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    from services.vault_service import resolve_collector_credentials
    dev_id = str(device.get("id") or "")
    if not dev_id or str(device.get("tenant_id") or "tenant-default") != tenant_id or not is_snmp_collection_enabled(device):
        return None
    profile = dict(resolve_collector_credentials(dict(device)).get("snmp") or {})
    ver = str(profile.get("version") or "2c").lower().strip()
    if not profile.get("configured") or ver not in _SNMP_VERSIONS:
        return None
    with get_db_connection() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT c.local_context_key, c.context_type, c.address_space_id, s.kind, s.status AS space_status, "
            "s.security_tenant_id, s.vrf_id, v.vrf_name FROM ipam_device_routing_contexts c "
            "LEFT JOIN ipam_address_spaces s ON s.id = c.address_space_id LEFT JOIN vrfs v ON v.id = s.vrf_id "
            "WHERE c.device_id = ? AND c.context_source = 'snmp' AND c.status = 'active'", (dev_id,),
        ).fetchall()]
    req = str(vrf or "default").strip().lower()
    is_global = req in {"", "default", "global"}
    matches = [
        r for r in rows if r.get("space_status") == "active" and str(r.get("security_tenant_id") or "tenant-default") == tenant_id
        and ((is_global and r.get("context_type") == r.get("kind") == "global")
             or (not is_global and r.get("context_type") == r.get("kind") == "vrf"  and req in {str(r.get("vrf_id") or "").lower(), str(r.get("vrf_name") or "").lower()}))
    ]
    if len(matches) != 1:
        return None
    sel = matches[0]
    key = str(sel.get("local_context_key") or "")
    if sum(str(r.get("local_context_key") or "") == key for r in rows) != 1:
        return None
    if ver in _SNMP_V3:
        profile["context_name"], auth = key, profile
    else:
        auth = str(profile.get("community") or "")
        if not is_global or len(rows) != 1 or key not in {"", "global"} or not auth:
            return None
    server, port = str(profile.get("server") or device.get("ip_address") or "").strip(), int(profile.get("port") or 161)
    return (server, auth, port, ver, str(sel["address_space_id"]), key) if (server and 1 <= port <= 65535) else None

async def _get(client, oid: str) -> Any:
    from puresnmp import ObjectIdentifier
    raw = await client.get(ObjectIdentifier(oid))
    if raw is None or any(w in type(raw).__name__.lower() for w in ("nosuch", "endofmib")):
        raise ValueError("missing SNMP instance")
    return getattr(raw, "value", raw)

async def _if_name(client, index: int) -> str:
    from services.snmp_service import IF_DESCR, IF_NAME
    try:
        name = _text(await _get(client, f"{IF_NAME}.{index}"))
    except Exception:
        name = ""
    return name or _text(await _get(client, f"{IF_DESCR}.{index}"))

async def _read_arp(client, target_ip: str, if_index: int, expected_port: str, vlan: int):
    from services.snmp_service import IP_NET_TO_MEDIA_PHYS_ADDRESS, IP_NET_TO_MEDIA_TYPE
    suffix = f"{if_index}.{ipaddress.IPv4Address(target_ip)}"
    async def snap():
        name = await _if_name(client, if_index)
        return name, _port_key(name), _integer(await _get(client, f"{IP_NET_TO_MEDIA_TYPE}.{suffix}")), _mac(await _get(client, f"{IP_NET_TO_MEDIA_PHYS_ADDRESS}.{suffix}"))
    name, pkey, kind, mac = await snap()
    if pkey != _port_key(expected_port) or kind != 3 or not mac or (await snap())[1:] != (pkey, 3, mac):
        return None
    return {"ip": target_ip, "mac": mac, "interface": name, "vlan": str(vlan), "type": "dynamic"}

async def _read_fdb(client, version: str, mac: str, vlan: int):
    from puresnmp import ObjectIdentifier
    from services.snmp_service import ( DOT1D_BASE_PORT_IF_INDEX, DOT1Q_TP_FDB_PORT, DOT1Q_TP_FDB_STATUS, DOT1Q_VLAN_FDB_ID, IF_OPER_STATUS,)
    root = DOT1Q_VLAN_FDB_ID
    walker = client.walk(ObjectIdentifier(root)) if version in {"1", "v1"} else client.bulkwalk([ObjectIdentifier(root)], bulk_size=20)
    by_vlan: dict[int, set[int]] = {}
    count = 0
    async for b in walker:
        oid = str(b.oid).strip(".")
        if not oid.startswith(root + ".") or "endofmib" in type(b.value).__name__.lower():
            break
        count += 1
        parts = oid[len(root) + 1:].split(".")
        if count > 1024 or len(parts) != 2:
            return None
        mark, obs_vlan = map(int, parts)
        fid = _integer(getattr(b.value, "value", b.value))
        if mark < 0 or not 1 <= obs_vlan <= 4094 or fid < 0:
            return None
        by_vlan.setdefault(obs_vlan, set()).add(fid)
    fids = by_vlan.get(vlan, set())
    if len(fids) != 1:
        return None
    fid = next(iter(fids))
    if any(other != vlan and fid in vals for other, vals in by_vlan.items()):
        return None
    suffix = ".".join([str(fid), *(str(x) for x in bytes.fromhex(mac))])
    async def snap():
        bp = _integer(await _get(client, f"{DOT1Q_TP_FDB_PORT}.{suffix}"))
        st = _integer(await _get(client, f"{DOT1Q_TP_FDB_STATUS}.{suffix}"))
        if bp <= 0 or st != 3:
            return None
        idx = _integer(await _get(client, f"{DOT1D_BASE_PORT_IF_INDEX}.{bp}"))
        if idx <= 0 or _integer(await _get(client, f"{IF_OPER_STATUS}.{idx}")) != 1:
            return None
        port = await _if_name(client, idx)
        return (port, bp, idx, _port_key(port)) if port else None
    first = await snap()
    if not first or (second := await snap()) is None or second[1:] != first[1:]:
        return None
    return {"mac": mac, "port": first[0], "vlan": str(vlan), "type": "dynamic", "if_index": first[2], "fdb_id": fid}

class TargetedFactReader:
    """One run's bounded SNMP adapter; all unsupported/missing facts fall back."""
    def __init__(self, *, tenant_id: str, vrf: str, allowed_ids: set[str], deadline: float,  enabled: bool = False, max_attempts: int = 4, cancel_check=None):
        self.tenant_id, self.vrf, self.allowed_ids = tenant_id, vrf, frozenset(allowed_ids)
        self.deadline, self.enabled, self.remaining, self.cancel_check = deadline, enabled, max(0, min(4, int(max_attempts))), cancel_check
    def read(self, kind: str, device: dict[str, Any], *, target_ip: str = "", interface: str = "", mac: str = "", vlan: str = "") -> LocatorFact | None:
        if (not self.enabled or self.remaining <= 0 or str(device.get("id") or "") not in self.allowed_ids  or time.monotonic() >= self.deadline or kind not in {"arp", "mac"}):
            return None
        try:
            if (callable(self.cancel_check) and self.cancel_check()) or not (profile := _scope_profile(device, self.tenant_id, self.vrf)):
                return None
            server, auth, port, ver, space, ctx = profile
            if kind == "arp":
                from services.vlan_discovery_service import parse_vlan_id_from_interface
                addr = str(ipaddress.IPv4Address(target_ip))
                tvlan = parse_vlan_id_from_interface(interface) if _SVI_RE.fullmatch(interface.strip()) else None
                if not tvlan:
                    return None
                with get_db_connection() as conn:
                    rows = [dict(r) for r in conn.execute("SELECT interface_name, if_index FROM interfaces WHERE device_id = ?", (str(device["id"]),)).fetchall()
                            if _port_key(r["interface_name"]) == _port_key(interface)]
                if len(rows) != 1 or int(rows[0].get("if_index") or 0) <= 0:
                    return None
                index = int(rows[0]["if_index"])
            else:
                compact, tvlan = _mac(mac), int(vlan)
                if not compact or not 1 <= tvlan <= 4094:
                    return None
            secs = min(8.0, self.deadline - time.monotonic())
            if secs <= 0:
                return None
            self.remaining -= 1
            async def collect():
                from services import snmp_service as snmp
                async with snmp.get_network_access_limiter().async_snmp(device=server, port=port):
                    c = snmp._build_versioned_snmp_client(server, auth, port, ver)
                    return await (_read_arp(c, addr, index, interface, tvlan) if kind == "arp" else _read_fdb(c, ver, compact, tvlan))
            record = asyncio.run(asyncio.wait_for(collect(), timeout=secs))
            if not record or time.monotonic() > self.deadline or (callable(self.cancel_check) and self.cancel_check()):
                return None
            record.update({"address_space_id": space, "snmp_context_key": ctx, "vrf": self.vrf})
            return LocatorFact(kind, record, datetime.now(timezone.utc).isoformat())
        except Exception:
            return None
