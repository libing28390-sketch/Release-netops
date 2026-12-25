"""Collect the current device's own interface IP identities (read-only, run-scoped)."""
from __future__ import annotations
import asyncio
import ipaddress
import logging
import re
from typing import Any, Iterable
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
logger = logging.getLogger(__name__)
IP_AD_ENT_ADDR_OID = "1.3.6.1.2.1.4.20.1.1"
IP_ADDRESS_IF_INDEX_OID = "1.3.6.1.2.1.4.34.1.3"
MAX_IP_ADDRESSES = 2048
SNMP_TIMEOUT_SECONDS = SNMP_COLLECTION_TIMEOUT_SECONDS
_SUFFIX_RE = re.compile(r"\d+(?:\.\d+)*")
_SPLIT_RE = re.compile(r"[\s,;]+")
_IP_FIELD_NAMES = {
    "ip", "ip_address", "ip_addresses", "ipaddress", "ipv4", "ipv6",
    "ipv4_address", "ipv6_address", "primary_ip", "secondary_ip", "main_ip",
    "ip_address_primary", "ip_address_secondary", "ip_address_pri", "ip_address_sec",
}

def _snmp_walk(*args: Any, **kwargs: Any) -> Any:
    from services.snmp_service import _snmp_walk as walk
    return walk(*args, **kwargs)

def execute_platform_action(*args: Any, **kwargs: Any) -> Any:
    from services.platform_registry_service import execute_platform_action as execute
    return execute(*args, **kwargs)

def collect_operational_data(*args: Any, **kwargs: Any) -> Any:
    from services.operational_data_service import collect_operational_data as collect
    return collect(*args, **kwargs)

def _protocol_status(protocol_results: Any, protocol: str) -> str:
    res = protocol_results.get(protocol) if isinstance(protocol_results, dict) else None
    return str(res.get("status") or "").strip().lower() if isinstance(res, dict) else ""

def _credential_section(credentials: Any, name: str) -> dict[str, Any]:
    sec = credentials.get(name) if isinstance(credentials, dict) else None
    return dict(sec) if isinstance(sec, dict) else {}

def _snmp_parameters(device: dict[str, Any], credentials: Any) -> tuple[str, str, int, str] | None:
    snmp = _credential_section(credentials, "snmp")
    community = str( snmp.get("community") or snmp.get("snmp_community")  or (credentials.get("snmp_community") if isinstance(credentials, dict) else "") or "").strip()
    server = str(snmp.get("server") or device.get("ip_address") or "").strip()
    if not community or not server:
        return None
    try:
        port = int(snmp.get("port", device.get("snmp_port", 161)))
    except (TypeError, ValueError):
        return None
    if not 1 <= port <= 65535:
        return None
    return server, community, port, (str(snmp.get("version") or "2c").strip().lower() or "2c")

def _normalise_snmp_suffix(raw_suffix: Any) -> list[int] | None:
    text = str(raw_suffix or "").strip().strip(".")
    if not text or not _SUFFIX_RE.fullmatch(text):
        return None
    return [int(p) for p in text.split(".")]

def _ip_from_ip_address_if_index_suffix(raw_suffix: Any) -> str | None:
    text = str(raw_suffix or "").strip()
    if ":" in text:
        return text.split("/", 1)[0]
    parts = _normalise_snmp_suffix(text)
    if not parts or len(parts) < 2:
        return None
    addr_type = parts[0]
    for expected_len, offset, width in ((6, 2, 4), (5, 1, 4), (18, 2, 16), (17, 1, 16)):
        if len(parts) != expected_len:
            continue
        if (width == 4 and addr_type != 1) or (width == 16 and addr_type != 2):
            continue
        if offset == 2 and parts[1] != width:
            continue
        octets = parts[offset:offset + width]
        if not all(0 <= v <= 255 for v in octets):
            return None
        if width == 4:
            return ".".join(str(v) for v in octets)
        try:
            return str(ipaddress.IPv6Address(bytes(octets)))
        except ipaddress.AddressValueError:
            return None
    return None

def _canonical_ip(value: Any) -> str | None:
    text = str(value or "").strip().strip("[](),;").split("/", 1)[0].strip()
    if not text:
        return None
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if addr.is_unspecified or addr.is_loopback or addr.is_multicast or addr.is_link_local:
        return None
    return addr.compressed

def _canonical_ips(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        nested = raw if isinstance(raw, (list, tuple, set)) else _SPLIT_RE.split(str(raw or ""))
        for val in nested:
            cand = _canonical_ip(val)
            if cand and cand not in seen:
                seen.add(cand)
                result.append(cand)
    return result

def _ips_from_snmp_rows(rows: Any, *, ip_address_if_index: bool) -> list[str]:
    if not isinstance(rows, (list, tuple)):
        return []
    candidates: list[Any] = []
    for row in rows:
        if isinstance(row, dict):
            suffix = row.get("oid") or row.get("index") or row.get("suffix")
        elif isinstance(row, (list, tuple)) and row:
            suffix = row[0]
        else:
            suffix = row
        if ip_address_if_index:
            decoded = _ip_from_ip_address_if_index_suffix(suffix)
            if decoded:
                candidates.append(decoded)
        else:
            candidates.append(str(suffix or ""))
    return _canonical_ips(candidates)

async def _collect_snmp_ips(device: dict[str, Any], collector_credentials: Any) -> list[str]:
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    if not is_snmp_collection_enabled(device):
        return []
    params = _snmp_parameters(device, collector_credentials)
    if params is None:
        return []
    server, community, port, version = params
    addresses: list[str] = []
    seen: set[str] = set()
    for oid, is_if_index in ((IP_AD_ENT_ADDR_OID, False), (IP_ADDRESS_IF_INDEX_OID, True)):
        try:
            rows = await _snmp_walk( server, community, oid, port=port, timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,  max_rows=MAX_IP_ADDRESSES, version=version, raise_on_error=True,)
            if isinstance(rows, (list, tuple)) and len(rows) >= MAX_IP_ADDRESSES:
                logger.warning("Local identity SNMP walk discarded as truncated (error_type=TruncatedWalk)")
                continue
            for addr in _ips_from_snmp_rows(rows, ip_address_if_index=is_if_index):
                if addr not in seen:
                    seen.add(addr)
                    addresses.append(addr)
                    if len(addresses) >= MAX_IP_ADDRESSES:
                        return addresses
        except Exception as exc:  # noqa: BLE001
            logger.warning("Local identity SNMP walk failed (error_type=%s)", type(exc).__name__)
    return addresses[:MAX_IP_ADDRESSES]

def _is_explicit_ip_field(name: Any) -> bool:
    return str(name or "").strip().replace("-", "_").lower() in _IP_FIELD_NAMES

def _ips_from_cli_records(records: Any) -> list[str]:
    if not isinstance(records, (list, tuple)):
        return []
    values = [v for rec in records if isinstance(rec, dict) for k, v in rec.items() if _is_explicit_ip_field(k)]
    return _canonical_ips(values)[:MAX_IP_ADDRESSES]

def _ssh_is_available(device: dict[str, Any], collector_credentials: Any) -> bool:
    if device.get("platform_profile_id") or not isinstance(collector_credentials, dict) or "ssh" not in collector_credentials:
        return True
    ssh = _credential_section(collector_credentials, "ssh")
    return bool(ssh.get("username") and ssh.get("password"))

async def _collect_ssh_ips(device: dict[str, Any], collector_credentials: Any, platform_action_session: Any = None) -> list[str]:
    if not _ssh_is_available(device, collector_credentials):
        return []
    try:
        if device.get("platform_profile_id"):
            kwargs: dict[str, Any] = {
                "user": {
                    "id": f"topology-local-identity:{device.get('id') or 'unknown'}",
                    "username": "topology-local-identity", "role": "Operator",
                    "tenant_id": device.get("tenant_id") or "",
                }
            }
            if platform_action_session is not None:
                kwargs["_session"] = platform_action_session
            res = await asyncio.to_thread(execute_platform_action, str(device.get("id") or ""), "get_ip_interfaces", **kwargs)
            return _ips_from_cli_records(res.get("records") or []) if isinstance(res, dict) and res.get("success") else []
        payload = await asyncio.to_thread( collect_operational_data, device, categories=["interfaces"], auth_role="normal",  _platform_action_session=platform_action_session,)
        for cat in (payload.get("categories") or []) if isinstance(payload, dict) else ():
            if isinstance(cat, dict) and cat.get("key") == "interfaces":
                return [] if cat.get("success") is False else _ips_from_cli_records(cat.get("records") or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Local identity SSH collection failed (error_type=%s)", type(exc).__name__)
    return []

async def collect_topology_local_identity(
    device: dict[str, Any], collector_credentials: Any,
    *, protocol_results: dict[str, Any] | None = None, platform_action_session: Any = None,
) -> dict[str, Any]:
    if _protocol_status(protocol_results, "snmp") != "failed":
        snmp_ips = await _collect_snmp_ips(device, collector_credentials)
        if snmp_ips:
            return {"ip_addresses": snmp_ips[:MAX_IP_ADDRESSES], "collection_sources": ["snmp"], "status": "success"}
    if _protocol_status(protocol_results, "ssh") not in {"failed", "not_attempted", "not_configured"}:
        ssh_ips = await _collect_ssh_ips(device, collector_credentials, platform_action_session)
        if ssh_ips:
            return {"ip_addresses": ssh_ips[:MAX_IP_ADDRESSES], "collection_sources": ["ssh"], "status": "success"}
    return {"ip_addresses": [], "collection_sources": [], "status": "unavailable"}
