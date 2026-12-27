"""In-memory Exact_IP_Map and Per-VRF Connected-Subnet Radix Tree index."""
from __future__ import annotations
import ipaddress
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping
from core.interface_utils import normalize_interface_name
from database import get_db_connection
logger = logging.getLogger(__name__)
_DOWN_STATES = frozenset({"down", "admin_down", "administratively down", "shutdown", "notpresent", "lowerlayerdown"})
_DEFAULT_VRF_ALIASES = frozenset({"", "default", "global", "global_table", "--", "-"})
_MASTER_FHRP_STATES = frozenset({"master", "active"})
_BACKUP_FHRP_STATES = frozenset({"backup", "standby"})
try:
    import pytricia as _pytricia  # type: ignore[import-not-found]
except Exception:
    _pytricia = None

def _is_explicitly_down(admin_status: Any, oper_status: Any) -> bool:
    return str(admin_status or "").strip().lower() in _DOWN_STATES or str(oper_status or "").strip().lower() in _DOWN_STATES

def _normalize_vrf(value: Any) -> str:
    raw = str(value or "").strip()
    return "default" if raw.lower() in _DEFAULT_VRF_ALIASES else raw

def _parse_prefix_length(raw_prefix: Any, ip_version: int) -> int | None:
    if raw_prefix is None or isinstance(raw_prefix, bool):
        return None
    text = str(raw_prefix).strip().lstrip("/")
    if not text:
        return None
    try:
        val = ipaddress.IPv4Network(f"0.0.0.0/{text}").prefixlen if ("." in text and ip_version == 4) else int(text)
    except (TypeError, ValueError):
        return None
    return val if 0 <= val <= (32 if ip_version == 4 else 128) else None

def _infer_ip_role(interface_name: str, interface_type: str, prefix_len: int | None, is_mgmt_ip: bool) -> str:
    if is_mgmt_ip:
        return "MGMT"
    ln, lt = str(interface_name or "").strip().lower(), str(interface_type or "").strip().lower()
    if lt == "loopback" or ln.startswith(("loopback", "loop", "lo")):
        return "LOOPBACK"
    if ln.startswith(("mgmt", "meth", "m-gigabit", "mge", "fxp0", "management")):
        return "MGMT"
    if lt == "svi" or ln.startswith(("vlanif", "vlan-interface", "vlan", "bvi", "irb", "vbdif")):
        return "SVI_PRIMARY"
    return "P2P_INTERCONNECT" if prefix_len in (30, 31) else "INTERFACE_IP"

@dataclass(frozen=True)
class IPIndexRecord:
    ip: str
    prefix_len: int | None
    subnet_cidr: str
    vrf_name: str
    device_id: str
    hostname: str
    canonical_mgmt_ip: str
    site_id: str
    tenant_id: str
    interface_name: str
    interface_type: str
    ip_role: str
    vip_role: str | None = None
    admin_status: str = "unknown"
    oper_status: str = "unknown"
    is_down: bool = False
    device_status: str = "online"
    ha_role: str = "STANDALONE"
    vsys_id: str = "default"
    source: str = "cmdb"
    def gateway_priority_key(self) -> tuple[int, int, int, str, str]:
        ha_w = 9 if str(self.ha_role or "").upper() == "STANDBY" else 0
        vip_w = {"MASTER": 0, "ANYCAST_ACTIVE": 1, None: 2, "BACKUP": 9}.get(self.vip_role, 5)
        on_w = 0 if str(self.device_status or "").lower() == "online" else 1
        return (ha_w, vip_w, on_w, self.hostname.lower(), self.interface_name.lower())

class _TrieNode:
    __slots__ = ("left", "right", "cidr", "value")
    def __init__(self) -> None:
        self.left: _TrieNode | None = None
        self.right: _TrieNode | None = None
        self.cidr: str | None = None
        self.value: Any = None

class _BitwisePrefixTrie:
    """Pure-Python bitwise binary prefix trie supporting IPv4 (32) and IPv6 (128)."""
    def __init__(self, bits: int) -> None:
        self._bits = bits
        self._root = _TrieNode()
    def insert(self, net: ipaddress.IPv4Network | ipaddress.IPv6Network, value: Any) -> None:
        addr_int, node = int(net.network_address), self._root
        for shift in range(self._bits - 1, self._bits - 1 - net.prefixlen, -1):
            if (addr_int >> shift) & 1 == 0:
                if node.left is None:
                    node.left = _TrieNode()
                node = node.left
            else:
                if node.right is None:
                    node.right = _TrieNode()
                node = node.right
        node.cidr, node.value = str(net), value
    def get_exact(self, net: ipaddress.IPv4Network | ipaddress.IPv6Network) -> Any:
        addr_int, node = int(net.network_address), self._root
        for shift in range(self._bits - 1, self._bits - 1 - net.prefixlen, -1):
            if node is None:
                return None
            node = node.left if ((addr_int >> shift) & 1) == 0 else node.right
        return node.value if node is not None and node.cidr == str(net) else None
    def all_matches(self, addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[tuple[str, Any]]:
        addr_int, node, matches = int(addr), self._root, []
        if node.cidr is not None:
            matches.append((node.cidr, node.value))
        for shift in range(self._bits - 1, -1, -1):
            node = node.left if ((addr_int >> shift) & 1) == 0 else node.right
            if node is None:
                break
            if node.cidr is not None:
                matches.append((node.cidr, node.value))
        matches.reverse()
        return matches

class DualFamilyRadixTree:
    """IPv4 + IPv6 prefix tree (uses pytricia if installed, else pure-Python bitwise trie)."""
    def __init__(self) -> None:
        self._use_pytricia = _pytricia is not None
        if self._use_pytricia:
            self._v4_pyt, self._v6_pyt = _pytricia.PyTricia(32), _pytricia.PyTricia(128)
        else:
            self._v4_trie, self._v6_trie = _BitwisePrefixTrie(32), _BitwisePrefixTrie(128)
        self._items: dict[str, list[IPIndexRecord]] = {}
    def add_record(self, subnet_cidr: str, record: IPIndexRecord) -> None:
        net = ipaddress.ip_network(subnet_cidr, strict=False)
        key = str(net)
        bucket = self._items.get(key)
        if bucket is None:
            bucket = []
            self._items[key] = bucket
            if self._use_pytricia:
                (self._v4_pyt if net.version == 4 else self._v6_pyt)[key] = bucket
            else:
                (self._v4_trie if net.version == 4 else self._v6_trie).insert(net, bucket)
        bucket.append(record)
    def finalize(self) -> None:
        for bucket in self._items.values():
            bucket.sort(key=lambda r: r.gateway_priority_key())
    def all_matches(self, ip_str: str) -> list[tuple[str, list[IPIndexRecord]]]:
        try:
            addr = ipaddress.ip_address(str(ip_str or "").strip())
        except ValueError:
            return []
        if self._use_pytricia:
            tree = self._v4_pyt if addr.version == 4 else self._v6_pyt
            matches, key = [], tree.get_key(str(addr))
            while key is not None:
                matches.append((key, tree[key]))
                key = tree.parent(key)
            return matches
        return (self._v4_trie if addr.version == 4 else self._v6_trie).all_matches(addr)

@dataclass
class IPAMRadixIndexSnapshot:
    built_at: float
    exact_ip_map: dict[str, list[IPIndexRecord]] = field(default_factory=dict)
    per_vrf_trees: dict[str, DualFamilyRadixTree] = field(default_factory=dict)
    p2p_subnets: dict[tuple[str, str], list[IPIndexRecord]] = field(default_factory=dict)
    @staticmethod
    def _matches_scope(
        rec: IPIndexRecord, *, tenant_id: str | None = None, site_id: str | None = None,
        vrf: str | None = None, authorized_device_ids: set[str] | None = None,
    ) -> bool:
        if authorized_device_ids is not None and rec.device_id not in authorized_device_ids:
            return False
        if tenant_id and rec.tenant_id and rec.tenant_id != tenant_id:
            return False
        if site_id and rec.site_id.lower() != site_id.strip().lower():
            return False
        if vrf is not None and str(vrf).strip() != "" and rec.vrf_name.lower() != _normalize_vrf(vrf).lower():
            return False
        return True
    def lookup_exact(
        self, ip: str, *, tenant_id: str | None = None, site_id: str | None = None,
        vrf: str | None = None, authorized_device_ids: Iterable[str] | None = None,
    ) -> list[IPIndexRecord]:
        try:
            normalized = str(ipaddress.ip_address(str(ip or "").strip()))
        except ValueError:
            return []
        allowed = {str(d) for d in authorized_device_ids} if authorized_device_ids is not None else None
        seen: dict[tuple[str, str, str], IPIndexRecord] = {}
        for rec in self.exact_ip_map.get(normalized, []):
            if not self._matches_scope(rec, tenant_id=tenant_id, site_id=site_id, vrf=vrf, authorized_device_ids=allowed):
                continue
            key = (rec.device_id, normalize_interface_name(rec.interface_name).lower(), rec.vrf_name.lower())
            if key not in seen or (seen[key].source == "device_mgmt" and rec.source != "device_mgmt"):
                seen[key] = rec
        devs_with_if = {r.device_id for r in seen.values() if r.source != "device_mgmt"}
        deduped = [r for r in seen.values() if not (r.source == "device_mgmt" and r.device_id in devs_with_if)]
        deduped.sort(key=lambda r: (0 if not r.is_down else 1, r.gateway_priority_key()))
        return deduped
    def lookup_connected_gateways(
        self, ip: str, *, tenant_id: str | None = None, site_id: str | None = None,
        vrf: str | None = None, authorized_device_ids: Iterable[str] | None = None,
    ) -> tuple[str, list[IPIndexRecord]]:
        try:
            normalized = str(ipaddress.ip_address(str(ip or "").strip()))
        except ValueError:
            return "", []
        allowed = {str(d) for d in authorized_device_ids} if authorized_device_ids is not None else None
        if vrf is not None and str(vrf).strip() != "":
            req = _normalize_vrf(vrf).lower()
            trees = [t for k, t in self.per_vrf_trees.items() if k.lower() == req]
        else:
            trees = list(self.per_vrf_trees.values())
        best_plen, best_cidr, best_recs = -1, "", []
        for tree in trees:
            for cidr, bucket in tree.all_matches(normalized):
                scoped = [r for r in bucket if not r.is_down and self._matches_scope(r, tenant_id=tenant_id, site_id=site_id, vrf=vrf, authorized_device_ids=allowed)]
                if not scoped:
                    continue
                plen = int(cidr.rsplit("/", 1)[-1])
                if plen > best_plen:
                    best_plen, best_cidr, best_recs = plen, cidr, list(scoped)
                elif plen == best_plen:
                    best_recs.extend(scoped)
                break
        unique: dict[tuple[str, str], IPIndexRecord] = {}
        for rec in best_recs:
            key = (rec.device_id, normalize_interface_name(rec.interface_name).lower())
            if key not in unique or rec.gateway_priority_key() < unique[key].gateway_priority_key():
                unique[key] = rec
        return best_cidr, sorted(unique.values(), key=lambda r: r.gateway_priority_key())
    def find_p2p_peer(self, record: IPIndexRecord, *, authorized_device_ids: Iterable[str] | None = None) -> IPIndexRecord | None:
        if record.prefix_len not in (30, 31) or not record.subnet_cidr:
            return None
        allowed = {str(d) for d in authorized_device_ids} if authorized_device_ids is not None else None
        for cand in self.p2p_subnets.get((record.vrf_name.lower(), record.subnet_cidr), []):
            if cand.ip != record.ip and (allowed is None or cand.device_id in allowed):
                return cand
        return None
    def infer_sites_for_ip(self, ip: str, *, tenant_id: str | None = None, vrf: str | None = None, authorized_device_ids: Iterable[str] | None = None) -> set[str]:
        _, gws = self.lookup_connected_gateways(ip, tenant_id=tenant_id, vrf=vrf, authorized_device_ids=authorized_device_ids)
        return {r.site_id.lower() for r in gws if r.site_id}

def _row_dict(row: Any) -> dict[str, Any]:
    return row if isinstance(row, dict) else (dict(row) if isinstance(row, Mapping) or hasattr(row, "keys") else {})

def _current_db_url() -> str:
    try:
        from database import core as database_core
        return str(getattr(database_core, "_DATABASE_URL", "") or "")
    except Exception:
        return ""

def _savepoint_query(db: Any, name: str, primary_sql: str, fallback_sql: str | None = None) -> list:
    sp_active = False
    try:
        db.execute(f"SAVEPOINT {name}")
        sp_active = True
    except Exception:
        sp_active = False
    try:
        rows = db.execute(primary_sql).fetchall()
        if sp_active:
            db.execute(f"RELEASE SAVEPOINT {name}")
            sp_active = False
        return rows
    except Exception:
        if sp_active:
            try:
                db.execute(f"ROLLBACK TO SAVEPOINT {name}")
            except Exception:
                pass
        if fallback_sql is None:
            if sp_active:
                try:
                    db.execute(f"RELEASE SAVEPOINT {name}")
                except Exception:
                    pass
            return []
        try:
            rows = db.execute(fallback_sql).fetchall()
            if sp_active:
                db.execute(f"RELEASE SAVEPOINT {name}")
                sp_active = False
            return rows
        except Exception:
            if sp_active:
                try:
                    db.execute(f"ROLLBACK TO SAVEPOINT {name}")
                    db.execute(f"RELEASE SAVEPOINT {name}")
                except Exception:
                    pass
            return []

def build_ipam_radix_index(conn: Any = None) -> IPAMRadixIndexSnapshot:
    """Build a fresh Exact_IP_Map + Per_VRF_Radix_Tree snapshot from PostgreSQL."""
    owns = conn is None
    db = conn if conn is not None else get_db_connection()
    snapshot = IPAMRadixIndexSnapshot(built_at=time.monotonic())
    try:
        dev_base = (
            "COALESCE(NULLIF(BTRIM(d.tenant_id), ''), 'tenant-default') AS tenant_id, "
            "COALESCE(NULLIF(BTRIM(pa.site_id), ''), NULLIF(BTRIM(d.site_id), ''), NULLIF(BTRIM(d.site), ''), '') AS site_id "
            "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id"
        )
        device_rows = _savepoint_query(
            db, "sp_radix_devices",
            f"SELECT d.id, d.hostname, d.ip_address, d.status, COALESCE(NULLIF(BTRIM(d.ha_role), ''), 'STANDALONE') AS ha_role, COALESCE(NULLIF(BTRIM(d.vsys_id), ''), 'default') AS vsys_id, {dev_base}",
            f"SELECT d.id, d.hostname, d.ip_address, d.status, 'STANDALONE' AS ha_role, 'default' AS vsys_id, {dev_base}",
        )
        devices_by_id: dict[str, dict[str, Any]] = {}
        for raw in device_rows:
            d = _row_dict(raw)
            dev_id = str(d.get("id") or "").strip()
            if not dev_id:
                continue
            devices_by_id[dev_id] = d
            if mgmt := str(d.get("ip_address") or "").strip():
                try:
                    parsed = ipaddress.ip_address(mgmt)
                except ValueError:
                    parsed = None
                if parsed is not None:
                    norm_m, plen = str(parsed), (32 if parsed.version == 4 else 128)
                    up_st = "up" if str(d.get("status") or "").lower() == "online" else "unknown"
                    snapshot.exact_ip_map.setdefault(norm_m, []).append(IPIndexRecord(
                        ip=norm_m, prefix_len=plen, subnet_cidr=f"{norm_m}/{plen}", vrf_name="default",
                        device_id=dev_id, hostname=str(d.get("hostname") or dev_id), canonical_mgmt_ip=norm_m,
                        site_id=str(d.get("site_id") or ""), tenant_id=str(d.get("tenant_id") or "tenant-default"),
                        interface_name="Management", interface_type="management", ip_role="MGMT",
                        admin_status=up_st, oper_status=up_st, is_down=False,
                        device_status=str(d.get("status") or "unknown"),
                        ha_role=str(d.get("ha_role") or "STANDALONE"),
                        vsys_id=str(d.get("vsys_id") or "default"), source="device_mgmt",
                    ))
        fhrp_by_dev_if: dict[tuple[str, str], str] = {}
        for raw in _savepoint_query(
            db, "sp_radix_fhrp",
            "SELECT device_id, interface_name, state FROM ipam_current_fhrp_observations",
        ):
            f = _row_dict(raw)
            did, ifk, st = str(f.get("device_id") or "").strip(), normalize_interface_name(str(f.get("interface_name") or "")).lower(), str(f.get("state") or "").strip().lower()
            if did and ifk:
                if st in _MASTER_FHRP_STATES:
                    fhrp_by_dev_if[(did, ifk)] = "MASTER"
                elif st in _BACKUP_FHRP_STATES and fhrp_by_dev_if.get((did, ifk)) != "MASTER":
                    fhrp_by_dev_if[(did, ifk)] = "BACKUP"
        observed_down_ips: set[tuple[str, str, str]] = set()
        def _index_ip(*, device_id: str, interface_name: str, raw_ip: str, raw_prefix: Any,
                      vrf_name: str, interface_type: str, admin_status: str, oper_status: str, source: str) -> None:
            dev = devices_by_id.get(device_id)
            ip_text = str(raw_ip or "").strip()
            if not dev or not ip_text:
                return
            emb = None
            try:
                if "/" in ip_text:
                    pi = ipaddress.ip_interface(ip_text)
                    parsed_ip, emb = pi.ip, pi.network.prefixlen
                else:
                    parsed_ip = ipaddress.ip_address(ip_text)
            except ValueError:
                return
            norm_ip = str(parsed_ip)
            norm_if = normalize_interface_name(interface_name).lower()
            if source == "ip_inventory" and (device_id, norm_if, norm_ip) in observed_down_ips:
                return
            plen = _parse_prefix_length(raw_prefix, parsed_ip.version)
            if plen is None:
                plen = emb
            subnet_cidr = str(ipaddress.ip_network(f"{norm_ip}/{plen}", strict=False)) if plen is not None else ""
            norm_vrf = _normalize_vrf(vrf_name)
            is_down = _is_explicitly_down(admin_status, oper_status)
            if source != "ip_inventory" and is_down:
                observed_down_ips.add((device_id, norm_if, norm_ip))
            mgmt_ip = str(dev.get("ip_address") or "").strip()
            is_mgmt = bool(mgmt_ip == norm_ip and str(interface_name).lower().startswith(("mgmt", "meth", "m-gig", "mge", "fxp0", "management")))
            ip_role = _infer_ip_role(interface_name, interface_type, plen, is_mgmt)
            rec = IPIndexRecord(
                ip=norm_ip, prefix_len=plen, subnet_cidr=subnet_cidr, vrf_name=norm_vrf,
                device_id=device_id, hostname=str(dev.get("hostname") or device_id), canonical_mgmt_ip=mgmt_ip,
                site_id=str(dev.get("site_id") or ""), tenant_id=str(dev.get("tenant_id") or "tenant-default"),
                interface_name=interface_name, interface_type=str(interface_type or ""), ip_role=ip_role,
                vip_role=fhrp_by_dev_if.get((device_id, norm_if)),
                admin_status=str(admin_status or "unknown"), oper_status=str(oper_status or "unknown"),
                is_down=is_down, device_status=str(dev.get("status") or "unknown"),
                ha_role=str(dev.get("ha_role") or "STANDALONE"), vsys_id=str(dev.get("vsys_id") or "default"), source=source,
            )
            snapshot.exact_ip_map.setdefault(norm_ip, []).append(rec)
            if plen in (30, 31) and subnet_cidr:
                snapshot.p2p_subnets.setdefault((norm_vrf.lower(), subnet_cidr), []).append(rec)
            max_len = 32 if parsed_ip.version == 4 else 128
            if not is_down and subnet_cidr and plen is not None and 0 < plen < max_len and ip_role != "LOOPBACK":
                snapshot.per_vrf_trees.setdefault(norm_vrf, DualFamilyRadixTree()).add_record(subnet_cidr, rec)
        for sp_name, sql, src, map_fn in (
            (
                "sp_radix_cmdb_addr",
                """SELECT a.device_id, a.interface_name, host(a.ip_address) AS ip_address, a.ip_prefix_length,
                          a.local_context_key, a.context_type, o.interface_type, o.admin_status, o.oper_status
                     FROM cmdb_device_interface_address_observations a
                     JOIN cmdb_collection_snapshots s ON s.device_id = a.device_id AND s.domain = 'interface_inventory' AND s.successful_generation = a.generation
                     LEFT JOIN cmdb_device_interface_observations o ON o.device_id = a.device_id AND o.generation = a.generation AND o.normalized_interface_name = a.normalized_interface_name""",
                "cmdb_multi_address",
                lambda r: (str(r.get("device_id") or ""), str(r.get("interface_name") or ""), str(r.get("ip_address") or ""), r.get("ip_prefix_length"),
                           str(r.get("local_context_key") or "") if str(r.get("context_type") or "").lower() == "vrf" else "default",
                           str(r.get("interface_type") or ""), str(r.get("admin_status") or "unknown"), str(r.get("oper_status") or "unknown")),
            ),
            (
                "sp_radix_cmdb_if",
                """SELECT o.device_id, o.interface_name, o.ip_address, o.ip_prefix_length, o.interface_type, o.admin_status, o.oper_status
                     FROM cmdb_device_interface_observations o
                     JOIN cmdb_collection_snapshots s ON s.device_id = o.device_id AND s.domain = 'interface_inventory' AND s.successful_generation = o.generation
                    WHERE o.ip_address IS NOT NULL AND o.ip_address <> ''
                      AND NOT EXISTS (SELECT 1 FROM cmdb_device_interface_address_observations a WHERE a.device_id = o.device_id AND a.normalized_interface_name = o.normalized_interface_name AND a.generation = o.generation)""",
                "cmdb_interface",
                lambda r: (str(r.get("device_id") or ""), str(r.get("interface_name") or ""), str(r.get("ip_address") or ""), r.get("ip_prefix_length"),
                           "default", str(r.get("interface_type") or ""), str(r.get("admin_status") or "unknown"), str(r.get("oper_status") or "unknown")),
            ),
            (
                "sp_radix_interfaces",
                """SELECT i.device_id, i.interface_name, COALESCE(NULLIF(BTRIM(i.primary_ip), ''), NULLIF(BTRIM(i.ip_address), '')) AS ip_address,
                          i.ip_prefix_length, i.interface_type, COALESCE(i.certified_admin_status, i.admin_status, 'unknown') AS admin_status,
                          COALESCE(i.certified_oper_status, i.oper_status, 'unknown') AS oper_status, COALESCE(v.vrf_name, 'default') AS vrf_name
                     FROM interfaces i LEFT JOIN vrfs v ON v.id = i.vrf_id
                    WHERE COALESCE(NULLIF(BTRIM(i.primary_ip), ''), NULLIF(BTRIM(i.ip_address), '')) IS NOT NULL""",
                "interfaces",
                lambda r: (str(r.get("device_id") or ""), str(r.get("interface_name") or ""), str(r.get("ip_address") or ""), r.get("ip_prefix_length"),
                           str(r.get("vrf_name") or "default"), str(r.get("interface_type") or ""), str(r.get("admin_status") or "unknown"), str(r.get("oper_status") or "unknown")),
            ),
        ):
            for raw in _savepoint_query(db, sp_name, sql):
                did, ifn, rip, rpl, vrf, ift, adm, op = map_fn(_row_dict(raw))
                _index_ip(device_id=did, interface_name=ifn, raw_ip=rip, raw_prefix=rpl, vrf_name=vrf, interface_type=ift, admin_status=adm, oper_status=op, source=src)
        for raw in _savepoint_query(
            db, "sp_radix_inv",
            "SELECT device_id, interface, ip, mask, COALESCE(vrf_name, 'default') AS vrf_name, type FROM ip_inventory WHERE ip IS NOT NULL AND ip <> ''",
            "SELECT device_id, interface, ip, mask, 'default' AS vrf_name, type FROM ip_inventory WHERE ip IS NOT NULL AND ip <> ''",
        ):
            r = _row_dict(raw)
            _index_ip(
                device_id=str(r.get("device_id") or ""), interface_name=str(r.get("interface") or ""),
                raw_ip=str(r.get("ip") or ""), raw_prefix=r.get("mask"), vrf_name=str(r.get("vrf_name") or "default"),
                interface_type=str(r.get("type") or ""), admin_status="unknown", oper_status="unknown", source="ip_inventory",
            )
        for tree in snapshot.per_vrf_trees.values():
            tree.finalize()
        return snapshot
    finally:
        if owns:
            db.close()
_INDEX_LOCK = threading.RLock()
_CACHED_INDEX: IPAMRadixIndexSnapshot | None = None
_CACHED_DB_URL: str | None = None
_CACHED_STAMP: tuple[Any, ...] | None = None


def _radix_source_stamp(conn: Any) -> tuple[Any, ...] | None:
    owns = conn is None
    db = conn if conn is not None else get_db_connection()
    try:
        rows = _savepoint_query(
            db,
            "sp_radix_stamp",
            """SELECT
                   (SELECT COUNT(*) FROM devices) AS dev_cnt,
                   (SELECT COALESCE(MAX(updated_at)::text, '') FROM devices) AS dev_max,
                   (SELECT COUNT(*) FROM interfaces) AS if_cnt,
                   (SELECT COALESCE(MAX(last_seen)::text, '') FROM interfaces) AS if_max,
                   (SELECT COUNT(*) FROM ipam_current_fhrp_observations) AS fhrp_cnt,
                   (SELECT COALESCE(MAX(successful_generation), 0) FROM cmdb_collection_snapshots) AS snap_gen,
                   (SELECT COUNT(*) FROM ip_inventory) AS inv_cnt""",
            """SELECT
                   (SELECT COUNT(*) FROM devices) AS dev_cnt,
                   (SELECT COUNT(*) FROM interfaces) AS if_cnt""",
        )
        if not rows:
            return None
        r = _row_dict(rows[0])
        return tuple(r.get(k) for k in sorted(r.keys()))
    finally:
        if owns:
            db.close()


def get_ipam_radix_index(conn: Any = None, *, ttl_seconds: float = 60.0, force_rebuild: bool = False) -> IPAMRadixIndexSnapshot:
    global _CACHED_INDEX, _CACHED_DB_URL, _CACHED_STAMP
    db_url = _current_db_url()
    stamp = None if force_rebuild else _radix_source_stamp(conn)
    with _INDEX_LOCK:
        now = time.monotonic()
        if (
            not force_rebuild
            and _CACHED_INDEX is not None
            and _CACHED_DB_URL == db_url
            and stamp is not None
            and _CACHED_STAMP == stamp
            and (now - _CACHED_INDEX.built_at) < max(1.0, float(ttl_seconds))
        ):
            return _CACHED_INDEX
        built = build_ipam_radix_index(conn)
        _CACHED_INDEX = built
        _CACHED_DB_URL = db_url
        _CACHED_STAMP = stamp if stamp is not None else _radix_source_stamp(conn)
        return built

def invalidate_ipam_radix_index() -> None:
    global _CACHED_INDEX, _CACHED_DB_URL, _CACHED_STAMP
    with _INDEX_LOCK:
        _CACHED_INDEX = None
        _CACHED_DB_URL = None
        _CACHED_STAMP = None
