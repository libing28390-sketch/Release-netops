"""Credential-safe helpers for polling routing protocol neighbors over SNMP."""
from __future__ import annotations
import asyncio
import time
from collections.abc import Mapping
from typing import Any
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from services.vault_service import resolve_collector_credentials

def _snmp_transport(device: Mapping[str, Any], credentials: Mapping[str, Any] | None = None) -> tuple[str, str | Mapping[str, Any], int, str]:
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    if not is_snmp_collection_enabled(device):
        raise RuntimeError("SNMP collection is disabled for this device")
    resolved = dict(credentials or resolve_collector_credentials(dict(device)).get("snmp") or {})
    version = str(resolved.get("version") or "2c").strip().casefold()
    is_v3 = version in {"3", "v3", "snmpv3"}
    host = str(resolved.get("server") or device.get("ip_address") or "").strip()
    community_or_profile: str | Mapping[str, Any] = dict(resolved) if is_v3 else str(resolved.get("community") or "")
    try:
        port = int(resolved.get("port") or 161)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("SNMP port is invalid") from exc
    if not resolved.get("configured"):
        raise RuntimeError("SNMP credentials are not configured")
    if not host:
        raise RuntimeError("SNMP target address is missing")
    if not 1 <= port <= 65535:
        raise ValueError("SNMP port is outside the valid range")
    if is_v3:
        if not str(resolved.get("username") or "").strip():
            raise RuntimeError("SNMPv3 username is missing")
    elif not str(community_or_profile).strip():
        raise RuntimeError("SNMP community is missing")
    return host, community_or_profile, port, "3" if is_v3 else version

async def collect_device_routing_neighbors_snmp_async(
    device: Mapping[str, Any],
    protocol: str,
    *,
    snmp_credentials: Mapping[str, Any] | None = None,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Async BGP/OSPF SNMP snapshot collector honoring a shared monotonic deadline."""
    normalized_protocol = str(protocol or "").strip().casefold()
    if normalized_protocol not in {"bgp", "ospf"}:
        raise ValueError("Only BGP and OSPF neighbor polling is supported here")
    budget = max(1.0, float(timeout))
    eff_deadline = time.monotonic() + budget if deadline is None else deadline
    if eff_deadline - time.monotonic() <= 0:
        raise TimeoutError("SNMP routing-neighbor collection deadline expired")
    host, community_or_profile, port, version = await asyncio.to_thread(_snmp_transport, device, snmp_credentials)
    from services.snmp_service import collect_snmp_routing_neighbors
    records = await collect_snmp_routing_neighbors(
        host,
        community_or_profile,
        normalized_protocol,
        port,
        version=version,
        timeout=budget,
        deadline=eff_deadline,
        **({"platform": str(device.get("platform") or device.get("vendor") or "")}  if normalized_protocol == "bgp" else {}),
    )
    if not isinstance(records, list):
        raise RuntimeError("SNMP routing-neighbor collector returned an invalid result")
    collection_status = str(getattr(records, "collection_status", "success") or "success")
    if not records:
        if collection_status != "no_neighbors":
            raise RuntimeError("SNMP routing-neighbor collector returned an empty unverified snapshot")
        return {"protocol": normalized_protocol, "status": "no_neighbors", "records": []}
    if any(not isinstance(record, dict) for record in records):
        raise RuntimeError("SNMP routing-neighbor snapshot contains invalid rows")
    return {"protocol": normalized_protocol, "status": "success", "records": records}

def collect_device_routing_neighbors_snmp(
    device: Mapping[str, Any],
    protocol: str,
    *,
    snmp_credentials: Mapping[str, Any] | None = None,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Return one complete BGP/OSPF SNMP snapshot or raise without partial rows.

    Call from a synchronous worker thread. The underlying collector validates
    table-column completeness before returning; callers must not treat an
    exception or an empty table as evidence that previous neighbors went down.
    """
    return asyncio.run(collect_device_routing_neighbors_snmp_async(
        device,
        protocol,
        snmp_credentials=snmp_credentials,
        timeout=timeout,
    ))
