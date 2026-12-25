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
    "local_address_type": "1.3.6.1.2.1.222.1.2.1.19",
    "local_address": "1.3.6.1.2.1.222.1.2.1.20",
    "remote_address_type": "1.3.6.1.2.1.222.1.2.1.21",
    "remote_address": "1.3.6.1.2.1.222.1.2.1.22",
}
_H3C_BFD_COLUMNS = {
    "interface_index": "1.3.6.1.4.1.25506.2.72.1.3.1.2",
    "discriminator": "1.3.6.1.4.1.25506.2.72.1.3.1.4",
    "remote_address_type": "1.3.6.1.4.1.25506.2.72.1.3.1.8",
    "local_address": "1.3.6.1.4.1.25506.2.72.1.3.1.9",
    "remote_address": "1.3.6.1.4.1.25506.2.72.1.3.1.10",
    "state": "1.3.6.1.4.1.25506.2.72.1.3.1.12",
}
_HUAWEI_BFD_COLUMNS = {
    "session_name": "1.3.6.1.4.1.2011.5.25.38.2.3.1.4",
    "peer_ipv4": "1.3.6.1.4.1.2011.5.25.38.2.3.1.5",
    "interface_name": "1.3.6.1.4.1.2011.5.25.38.2.3.1.7",
    "state": "1.3.6.1.4.1.2011.5.25.38.2.3.1.17",
    "local_ipv4": "1.3.6.1.4.1.2011.5.25.38.2.3.1.19",
    "vrf_name": "1.3.6.1.4.1.2011.5.25.38.2.3.1.40",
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

def _valid_ip_or_empty(raw: Any) -> str:
    import ipaddress
    text = str(raw or "").strip()
    if not text or text in {"0.0.0.0", "::"}:
        return ""
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return ""


def _optional_peer_address(address_type: Any, raw_value: Any, *, label: str) -> str:
    from services.snmp_service import _snmp_integer_value, _snmp_inet_address_value
    normalized_type = _snmp_integer_value(address_type)
    if normalized_type in (None, 0) or raw_value in (None, b"", ""):
        return ""
    return _snmp_inet_address_value(normalized_type, raw_value, label)

def _records_from_columns( columns: dict[str, dict[str, Any]], *, vendor: str, interface_names: Mapping[int, str],) -> list[dict[str, Any]]:
    from services.snmp_service import _snmp_integer_value, _snmp_text_value
    state_column = "oper_status" if vendor == "standard" else "state"
    records: list[dict[str, Any]] = []
    for suffix, raw_state in columns[state_column].items():
        session_index = _snmp_integer_value(suffix)
        if session_index is None or not 1 <= session_index <= 4294967295:
            raise RuntimeError(f"{vendor} BFD SNMP row has an invalid session index")
        session_id = _snmp_integer_value(columns.get("discriminator", {}).get(suffix)) or session_index
        peer = _optional_peer_address(
            columns.get("remote_address_type", {}).get(suffix),
            columns.get("remote_address", {}).get(suffix),
            label=f"{vendor} BFD remote address",
        )
        session_name = ""
        local_ip = ""
        vrf_name = ""
        if vendor == "huawei":
            raw_sname = columns.get("session_name", {}).get(suffix)
            session_name = _snmp_text_value(raw_sname) if raw_sname not in (None, b"", "") else ""
            raw_vrf = columns.get("vrf_name", {}).get(suffix)
            vrf_name = _snmp_text_value(raw_vrf) if raw_vrf not in (None, b"", "") else ""
            raw_lip = columns.get("local_ipv4", {}).get(suffix)
            if raw_lip not in (None, b"", ""):
                try:
                    cand_lip = _optional_peer_address(1, raw_lip, label="huawei BFD IPv4 local")
                except Exception:
                    cand_lip = _snmp_text_value(raw_lip)
                local_ip = _valid_ip_or_empty(cand_lip)
            if not peer:
                raw_ipv4 = columns.get("peer_ipv4", {}).get(suffix)
                if raw_ipv4 not in (None, b"", ""):
                    try:
                        cand_peer = _optional_peer_address(1, raw_ipv4, label="huawei BFD IPv4 peer")
                    except Exception:
                        cand_peer = _snmp_text_value(raw_ipv4)
                    peer = _valid_ip_or_empty(cand_peer)
            raw_if = columns.get("interface_name", {}).get(suffix)
            interface_name = _snmp_text_value(raw_if) if raw_if not in (None, b"", "") else ""
        else:
            local_addr_type = columns.get("local_address_type", {}).get(suffix)
            if local_addr_type is None and vendor == "h3c":
                local_addr_type = columns.get("remote_address_type", {}).get(suffix)
            try:
                local_ip = _optional_peer_address(
                    local_addr_type,
                    columns.get("local_address", {}).get(suffix),
                    label=f"{vendor} BFD local address",
                )
            except Exception:
                local_ip = ""
            if local_ip in {"0.0.0.0", "::"}:
                local_ip = ""
            interface_index = _snmp_integer_value(columns.get("interface_index", {}).get(suffix))
            interface_name = interface_names.get(interface_index, "") if interface_index is not None else ""
        peer_label = peer or session_name or f"BFD session {session_id}"
        is_dynamic = (
            not session_name
            or session_name.lower().startswith("dyn_")
            or session_name.lower().startswith("dyn-")
        )
        vrf_key = (vrf_name or "default").strip()
        if is_dynamic and peer:
            peer_key = f"{peer}|{interface_name}|{vrf_key}" if (interface_name or vrf_key != "default") else peer
        elif session_name:
            peer_key = f"{peer_label}|{session_name}" if peer_label != session_name else session_name
        else:
            peer_key = f"{peer_label}|session={session_id}"
        records.append({
            "protocol": "bfd",
            "peer": peer_label,
            "peer_ip": peer,
            "neighbor_ip": peer,
            "local_ip": local_ip,
            "session_name": session_name,
            "vrf_name": vrf_key,
            "interface": interface_name,
            "state": _normalized_state(raw_state, vendor=vendor),
            "session_id": session_id,
            "peer_key": peer_key,
            "snmp_mib": { "standard": "BFD-STD-MIB",  "h3c": "HH3C-BFD-STD-MIB",  "huawei": "HUAWEI-BFD-MIB",}[vendor],
        })
    return records

async def _walk_bfd_table( ip: str,  community_or_profile: str | Mapping[str, Any],  port: int,  *,  version: str,  timeout: float,  vendor: str,  deadline: float | None = None,) -> dict[str, dict[str, Any]]:
    import time
    from core.config import settings
    from services.snmp_service import _index_snmp_rows, _snmp_bulk_walk_complete, _snmp_walk_columns_complete
    budget = max(1.0, float(timeout))
    eff_deadline = time.monotonic() + budget if deadline is None else deadline
    columns = { "standard": _BFD_STD_COLUMNS,  "h3c": _H3C_BFD_COLUMNS,  "huawei": _HUAWEI_BFD_COLUMNS,}[vendor]
    state_column = "oper_status" if vendor == "standard" else "state"
    # Anchor on the session state column; auxiliary columns (such as Huawei's
    # .55/.56 InetAddress columns on older VRP5) may be sparse or unsupported.
    anchor = await _snmp_walk_columns_complete(
        ip, community_or_profile, {state_column: columns[state_column]}, port,
        version=version, timeout=budget, allow_empty=True, deadline=eff_deadline,
    )
    out: dict[str, dict[str, Any]] = {name: {} for name in columns}
    out[state_column] = anchor[state_column]
    if not out[state_column]:
        return out
    critical_aux = {"peer_ipv4", "interface_name", "session_name", "vrf_name"} if vendor == "huawei" else {"remote_address", "interface_index"}
    # Walk critical columns before optional ones so failures abort early.
    aux_names = sorted((name for name in columns if name != state_column), key=lambda n: (n not in critical_aux, n))
    if settings.NETWORK_SNMP_FABRIC or settings.NETWORK_SNMP_PER_DEVICE_CONCURRENCY <= 1:
        aux_results: list[Any] = []
        for name in aux_names:
            if eff_deadline - time.monotonic() <= 0:
                if name in critical_aux:
                    aux_results.append(TimeoutError(f"SNMP {name} column deadline expired during BFD walk"))
                else:
                    aux_results.append(TimeoutError(f"SNMP optional {name} column skipped after deadline"))
                continue
            try:
                rows = await _snmp_bulk_walk_complete(ip, community_or_profile, columns[name], port, timeout=budget, version=version, deadline=eff_deadline)
            except Exception as exc:
                aux_results.append(exc)
                if name in critical_aux:
                    raise RuntimeError(f"SNMP {name} column failed during BFD walk ({type(exc).__name__})") from exc
            else:
                aux_results.append(rows)
    else:
        aux_results = await asyncio.gather(
            *(
                _snmp_bulk_walk_complete(ip, community_or_profile, columns[name], port, timeout=budget, version=version, deadline=eff_deadline)
                for name in aux_names
            ),
            return_exceptions=True,
        )
    for name, rows in zip(aux_names, aux_results):
        if isinstance(rows, Exception):
            if name in critical_aux:
                raise RuntimeError(f"SNMP {name} column failed during BFD walk ({type(rows).__name__})") from rows
            continue
        try:
            out[name] = _index_snmp_rows(rows, f"SNMP {name} table column has an invalid or duplicate row index")
        except Exception:
            out[name] = {}
    if vendor == "huawei" and out[state_column] and not out.get("session_name") and not out.get("peer_ipv4") and not out.get("remote_address"):
        raise RuntimeError("Huawei BFD identity columns (session_name/peer_ipv4) returned empty for non-empty state table")
    return out

async def _collect_bfd_rows( ip: str,  community_or_profile: str | Mapping[str, Any],  port: int,  *,  version: str,  timeout: float,  platform: str,  deadline: float | None = None,) -> list[dict[str, Any]]:
    import time
    budget = max(1.0, float(timeout))
    eff_deadline = time.monotonic() + budget if deadline is None else deadline
    platform_key = str(platform or "").strip().lower()
    vendors = (
        ["h3c", "standard"] if "h3c" in platform_key or "comware" in platform_key
        else ["huawei", "standard"] if "huawei" in platform_key or "vrp" in platform_key
        else ["standard"]
    )
    from services.snmp_service import _snmp_integer_value, _snmp_map_if_indexes
    failures: list[str] = []
    saw_empty_table = False
    for vendor in vendors:
        if eff_deadline - time.monotonic() <= 0:
            failures.append(f"{vendor}: TimeoutError")
            break
        try:
            columns = await _walk_bfd_table( ip,  community_or_profile,  port,  version=version,  timeout=budget,  vendor=vendor,  deadline=eff_deadline,)
            state_column = "oper_status" if vendor == "standard" else "state"
            if not columns[state_column]:
                saw_empty_table = True
                continue
            indexes = set()
            for value in columns.get("interface_index", {}).values():
                index = _snmp_integer_value(value)
                if index is None or index < 0:
                    raise RuntimeError("BFD SNMP row has an invalid interface index")
                if index:
                    indexes.add(index)
            interface_names = await _snmp_map_if_indexes( ip, community_or_profile, indexes, port, version=version, timeout=budget, deadline=eff_deadline,)
            return _records_from_columns(columns, vendor=vendor, interface_names=interface_names)
        except Exception as exc:
            failures.append(f"{vendor}: {type(exc).__name__}")
            if eff_deadline - time.monotonic() <= 0:
                break
    if saw_empty_table and not failures:
        return []
    raise RuntimeError( "No complete BFD SNMP session table was available (" + ", ".join(failures or ["no visible rows"]) + ")")

async def _collect_bfd_with_transport( device: Mapping[str, Any],  snmp_credentials: Mapping[str, Any] | None,  timeout: float,  deadline: float | None = None,) -> list[dict[str, Any]]:
    import time
    budget = max(1.0, float(timeout))
    eff_deadline = time.monotonic() + budget if deadline is None else deadline
    if eff_deadline - time.monotonic() <= 0:
        raise TimeoutError("BFD SNMP collection deadline expired")
    ip, community_or_profile, port, version = await asyncio.to_thread(_snmp_transport, device, snmp_credentials)
    return await _collect_bfd_rows(
        ip,
        community_or_profile,
        port,
        version=version,
        timeout=budget,
        platform=str(device.get("platform") or device.get("vendor") or ""),
        deadline=eff_deadline,
    )

async def collect_device_bfd_sessions_snmp_async(
    device: Mapping[str, Any],
    *,
    snmp_credentials: Mapping[str, Any] | None = None,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Async BFD SNMP snapshot collector honoring a shared monotonic deadline."""
    try:
        records = await _collect_bfd_with_transport(device, snmp_credentials, timeout, deadline=deadline)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"BFD SNMP collection failed ({type(exc).__name__})") from exc
    return { "protocol": "bfd",  "status": "success" if records else "no_neighbors",  "records": records,}

def collect_device_bfd_sessions_snmp(
    device: Mapping[str, Any],
    *,
    snmp_credentials: Mapping[str, Any] | None = None,
    timeout: float = SNMP_COLLECTION_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Return one complete BFD SNMP snapshot; failures never become no-session rows."""
    return asyncio.run(collect_device_bfd_sessions_snmp_async(device, snmp_credentials=snmp_credentials, timeout=timeout))
