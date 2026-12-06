"""SNMP-only BFD session snapshots for protocol alerting."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from services.routing_neighbor_service import _snmp_transport


_BFD_STD_COLUMNS = {
    "discriminator": "1.3.6.1.2.1.222.1.2.1.4",
    "oper_status": "1.3.6.1.2.1.222.1.2.1.10",
    "interface_index": "1.3.6.1.2.1.222.1.2.1.18",
    "remote_address_type": "1.3.6.1.2.1.222.1.2.1.21",
    "remote_address": "1.3.6.1.2.1.222.1.2.1.22",
}
_H3C_BFD_COLUMNS = {
    "interface_index": "1.3.6.1.4.1.25506.2.72.1.3.1.2",
    "discriminator": "1.3.6.1.4.1.25506.2.72.1.3.1.4",
    "remote_address_type": "1.3.6.1.4.1.25506.2.72.1.3.1.8",
    "remote_address": "1.3.6.1.4.1.25506.2.72.1.3.1.10",
    "state": "1.3.6.1.4.1.25506.2.72.1.3.1.12",
}
_HUAWEI_BFD_COLUMNS = {
    "interface_name": "1.3.6.1.4.1.2011.5.25.38.2.3.1.7",
    "state": "1.3.6.1.4.1.2011.5.25.38.2.3.1.17",
    "remote_address_type": "1.3.6.1.4.1.2011.5.25.38.2.3.1.55",
    "remote_address": "1.3.6.1.4.1.2011.5.25.38.2.3.1.56",
}


def _normalized_state(raw_value: Any, *, vendor: str) -> str:
    from services.snmp_service import _snmp_integer_value

    value = _snmp_integer_value(raw_value)
    states = {
        "standard": {1: "up", 2: "down", 3: "adminDown"},
        "h3c": {0: "adminDown", 1: "down", 2: "init", 3: "up"},
        "huawei": {0: "adminDown", 1: "down", 2: "init", 3: "up"},
    }.get(vendor, {})
    if value not in states:
        raise RuntimeError(f"{vendor} BFD SNMP row has an unknown session state")
    return states[value]


def _optional_peer_address(address_type: Any, raw_value: Any, *, label: str) -> str:
    from services.snmp_service import _snmp_integer_value, _snmp_inet_address_value

    normalized_type = _snmp_integer_value(address_type)
    if normalized_type in (None, 0) or raw_value in (None, b"", ""):
        return ""
    return _snmp_inet_address_value(normalized_type, raw_value, label)


def _records_from_columns(
    columns: dict[str, dict[str, Any]], *, vendor: str, interface_names: Mapping[int, str],
) -> list[dict[str, Any]]:
    from services.snmp_service import _snmp_integer_value, _snmp_text_value

    state_column = "oper_status" if vendor == "standard" else "state"
    records: list[dict[str, Any]] = []
    for suffix, raw_state in columns[state_column].items():
        session_index = _snmp_integer_value(suffix)
        if session_index is None or not 1 <= session_index <= 4294967295:
            raise RuntimeError(f"{vendor} BFD SNMP row has an invalid session index")
        session_id = _snmp_integer_value(columns.get("discriminator", {}).get(suffix)) or session_index
        peer = _optional_peer_address(
            columns["remote_address_type"][suffix],
            columns["remote_address"][suffix],
            label=f"{vendor} BFD remote address",
        )
        if vendor == "huawei":
            interface_name = _snmp_text_value(columns["interface_name"][suffix])
        else:
            interface_index = _snmp_integer_value(columns["interface_index"][suffix])
            interface_name = interface_names.get(interface_index, "")
        peer_label = peer or f"BFD session {session_id}"
        records.append({
            "protocol": "bfd",
            "peer": peer_label,
            "peer_ip": peer,
            "neighbor_ip": peer,
            "interface": interface_name,
            "state": _normalized_state(raw_state, vendor=vendor),
            "session_id": session_id,
            "peer_key": f"{peer_label}|session={session_id}",
            "snmp_mib": {
                "standard": "BFD-STD-MIB",
                "h3c": "HH3C-BFD-STD-MIB",
                "huawei": "HUAWEI-BFD-MIB",
            }[vendor],
        })
    return records


async def _walk_bfd_table(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    *,
    version: str,
    timeout: float,
    vendor: str,
) -> dict[str, dict[str, Any]]:
    from services.snmp_service import _snmp_walk_columns_complete

    columns = {
        "standard": _BFD_STD_COLUMNS,
        "h3c": _H3C_BFD_COLUMNS,
        "huawei": _HUAWEI_BFD_COLUMNS,
    }[vendor]
    return await _snmp_walk_columns_complete(
        ip,
        community_or_profile,
        columns,
        port,
        version=version,
        timeout=timeout,
        allow_empty=True,
    )


async def _collect_bfd_rows(
    ip: str,
    community_or_profile: str | Mapping[str, Any],
    port: int,
    *,
    version: str,
    timeout: float,
    platform: str,
) -> list[dict[str, Any]]:
    platform_key = str(platform or "").strip().lower()
    vendors = (
        ["h3c", "standard"] if "h3c" in platform_key or "comware" in platform_key
        else ["huawei", "standard"] if "huawei" in platform_key or "vrp" in platform_key
        else ["standard"]
    )
    from services.snmp_service import _snmp_integer_value, _snmp_map_if_indexes

    failures: list[str] = []
    for vendor in vendors:
        try:
            columns = await _walk_bfd_table(
                ip,
                community_or_profile,
                port,
                version=version,
                timeout=timeout,
                vendor=vendor,
            )
            state_column = "oper_status" if vendor == "standard" else "state"
            if not columns[state_column]:
                failures.append(f"{vendor}: no visible rows")
                continue
            indexes = set()
            for value in columns.get("interface_index", {}).values():
                index = _snmp_integer_value(value)
                if index is None or index < 0:
                    raise RuntimeError("BFD SNMP row has an invalid interface index")
                if index:
                    indexes.add(index)
            interface_names = await _snmp_map_if_indexes(
                ip, community_or_profile, indexes, port, version=version, timeout=timeout,
            )
            return _records_from_columns(columns, vendor=vendor, interface_names=interface_names)
        except Exception as exc:
            failures.append(f"{vendor}: {type(exc).__name__}")
    raise RuntimeError(
        "No complete BFD SNMP session table was available (" + ", ".join(failures) + ")"
    )


async def _collect_bfd_with_transport(
    device: Mapping[str, Any],
    snmp_credentials: Mapping[str, Any] | None,
    timeout: float,
) -> list[dict[str, Any]]:
    ip, community_or_profile, port, version = _snmp_transport(device, snmp_credentials)
    return await _collect_bfd_rows(
        ip,
        community_or_profile,
        port,
        version=version,
        timeout=max(1.0, float(timeout)),
        platform=str(device.get("platform") or device.get("vendor") or ""),
    )


def collect_device_bfd_sessions_snmp(
    device: Mapping[str, Any],
    *,
    snmp_credentials: Mapping[str, Any] | None = None,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Return one complete BFD SNMP snapshot; failures never become no-session rows."""
    try:
        records = asyncio.run(_collect_bfd_with_transport(device, snmp_credentials, timeout))
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"BFD SNMP collection failed ({type(exc).__name__})") from exc
    return {
        "protocol": "bfd",
        "status": "success" if records else "no_neighbors",
        "records": records,
    }
