"""Persist the current successful per-device ARP/ND endpoint observation projection."""
from __future__ import annotations
import ipaddress
import re
from datetime import datetime
from typing import Any
from core.interface_utils import normalize_interface_name
from services.ipam_snapshot_write_service import (
    ENDPOINT_STATE_COLUMNS,
    ROUTING_CONTEXT_RESOLVED_CTE,
    ROUTING_CONTEXT_RESOLVED_JOIN,
    begin_endpoint_collection_state,
    finish_endpoint_collection_state,
    iso_datetime,
    metadata_json,
    normalize_context_identity,
    normalize_vlan_key,
)
_ADDRESS_OBSERVATION_SOURCES = {"arp", "ndp"}

def _normalize_mac(value: Any) -> str:
    raw = str(value or "").strip().lower()
    hex_digits = re.sub(r"[^0-9a-f]", "", raw)
    unseparated = raw.replace(":", "").replace("-", "").replace(".", "")
    if len(hex_digits) not in {12, 16} or len(hex_digits) != len(unseparated):
        raise ValueError("mac_address_invalid")
    return hex_digits

def _normalize_observation_source(value: Any) -> str:
    source = str(value or "").strip().lower()
    if source not in _ADDRESS_OBSERVATION_SOURCES:
        raise ValueError("observation_source_invalid")
    return source

def _normalize_observation( record: dict[str, Any],  *,  device_id: str,  observation_source: str,  generation: int,  observed_at: str,  run_id: str,) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValueError("observation_invalid")
    try:
        parsed_address = ipaddress.ip_address(str(record.get("ip_address") or record.get("ip") or "").strip())
    except ValueError as exc:
        raise ValueError("ip_address_invalid") from exc
    if observation_source == "arp" and parsed_address.version != 4:
        raise ValueError("arp_requires_ipv4")
    if observation_source == "ndp" and parsed_address.version != 6:
        raise ValueError("ndp_requires_ipv6")
    ctx_source, ctx_type, ctx_key = normalize_context_identity(
        record.get("context_source") or "cli",
        record.get("context_type") or "unknown",
        record.get("local_context_key") or "",
    )
    interface_name = str(record.get("interface_name") or record.get("interface") or "").strip()
    return {
        "source_device_id": device_id,
        "observation_source": observation_source,
        "context_source": ctx_source,
        "context_type": ctx_type,
        "local_context_key": ctx_key,
        "local_context_name": str(record.get("local_context_name") or "").strip(),
        "ip_address": str(parsed_address),
        "mac_address": _normalize_mac(record.get("mac_address") or record.get("mac") or record.get("mac_raw")),
        "interface_name": interface_name,
        "normalized_interface_name": normalize_interface_name(interface_name).strip().lower(),
        "vlan_key": normalize_vlan_key(record),
        "generation": generation,
        "observed_at": iso_datetime(record.get("observed_at") or observed_at, field="observed_at"),
        "run_id": str(record.get("run_id") or run_id or "").strip(),
        "metadata_json": metadata_json(record.get("metadata_json", record.get("metadata"))),
    }

def begin_current_endpoint_collection(
    conn,
    *,
    device_id: str,
    observation_source: str = "arp",
    context_source: str = "cli",
    context_type: str = "unknown",
    local_context_key: str = "",
    attempted_at: str | datetime,
    run_id: str = "",
) -> int:
    """Reserve the next device/source generation before collection starts."""
    return begin_endpoint_collection_state(
        conn,
        device_id=device_id,
        observation_source=_normalize_observation_source(observation_source),
        context_source=context_source,
        context_type=context_type,
        local_context_key=local_context_key,
        attempted_at=attempted_at,
        run_id=run_id,
    )

def finish_current_endpoint_collection(
    conn,
    *,
    device_id: str,
    observation_source: str = "arp",
    context_source: str = "cli",
    context_type: str = "unknown",
    local_context_key: str = "",
    generation: int,
    status: str,
    attempted_at: str | datetime,
    completed_at: str | datetime,
    observations: list[dict[str, Any]] | None = None,
    run_id: str = "",
    error_code: str = "",
) -> int:
    """Record an attempt and atomically replace rows for complete snapshots."""
    normalized_source = _normalize_observation_source(observation_source)
    result = finish_endpoint_collection_state(
        conn,
        device_id=device_id,
        observation_source=normalized_source,
        context_source=context_source,
        context_type=context_type,
        local_context_key=local_context_key,
        generation=generation,
        status=status,
        attempted_at=attempted_at,
        completed_at=completed_at,
        observations=observations,
        run_id=run_id,
        error_code=error_code,
        normalizer=lambda item, dev, _ctx, gen, obs_at, rid: _normalize_observation(
            item, device_id=dev, observation_source=normalized_source,
            generation=gen, observed_at=obs_at, run_id=rid,
        ),
        identity_fn=lambda r: ( r["context_source"], r["context_type"], r["local_context_key"],  r["ip_address"], r["mac_address"], r["normalized_interface_name"], r["vlan_key"],),
        validate_context_match=True,
    )
    return result

def list_current_endpoint_observations(
    conn,
    *,
    device_id: str | None = None,
    observation_source: str = "arp",
    observation_sources: list[str] | tuple[str, ...] | None = None,
    target_ip: str | None = None,
    target_ips: list[str] | tuple[str, ...] | None = None,
    target_mac: str | None = None,
    page_cidrs: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """Read current ARP/ND rows and resolve only exact active context mappings."""
    if observation_sources is not None:
        norm_sources = sorted({_normalize_observation_source(s) for s in observation_sources})
        if not norm_sources:
            return []
        source_clause = "observation.observation_source = ANY(?)"
        params: list[Any] = [norm_sources]
    else:
        normalized_source = _normalize_observation_source(observation_source)
        source_clause = "observation.observation_source = ?"
        params = [normalized_source]
    extra_filter = ""
    if device_id:
        extra_filter += " AND observation.source_device_id = ?"
        params.append(str(device_id))
    if target_ip is not None:
        extra_filter += " AND observation.ip_address = ?::inet"
        params.append(str(ipaddress.ip_address(target_ip)))
    if target_ips is not None:
        norm_ips: set[str] = set()
        for raw_ip in target_ips:
            text = str(raw_ip or "").strip()
            if not text:
                continue
            try:
                norm_ips.add(str(ipaddress.ip_address(text)))
            except ValueError:
                continue
        if not norm_ips:
            return []
        extra_filter += " AND observation.ip_address = ANY(?::inet[])"
        params.append(sorted(norm_ips))
    if target_mac is not None:
        extra_filter += " AND LOWER(COALESCE(observation.mac_address, '')) = ?"
        params.append(_normalize_mac(target_mac))
    if page_cidrs is not None:
        clean_cidrs = [str(c).strip() for c in page_cidrs if str(c or "").strip()]
        if not clean_cidrs:
            return []
        if len(clean_cidrs) <= 64:
            extra_filter += " AND observation.ip_address <<= ANY(?::cidr[])"
            params.append(clean_cidrs)
    rows = conn.execute(
        f"""{ROUTING_CONTEXT_RESOLVED_CTE}SELECT observation.source_device_id, observation.observation_source,
                   observation.context_source, observation.context_type,
                   observation.local_context_key, observation.local_context_name,
                   host(observation.ip_address) AS ip_address,
                   observation.mac_address, observation.interface_name,
                   observation.normalized_interface_name,
                   NULLIF(observation.vlan_key, 0) AS vlan_id,
                   observation.generation, observation.observed_at,
                   observation.run_id, observation.metadata_json,
                   state.latest_status, state.latest_attempt_generation,
                   state.last_attempt_at, state.last_success_generation,
                   state.last_success_at, state.current_row_count, state.last_error_code,
                   device.hostname AS source_device_name,
                   COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') AS tenant_id,
                   device.site_id AS device_site_id, device.site AS device_site,
                   asset.site_id AS asset_site_id,
                   resolved_mapping.mapping_id AS routing_context_mapping_id,
                   resolved_mapping.address_space_id,
                   resolved_mapping.context_type AS resolved_context_type,
                   resolved_space.name AS address_space_name,
                   resolved_space.vrf_id AS mapped_vrf_id
              FROM ipam_current_endpoint_observations AS observation
              JOIN ipam_endpoint_collection_states AS state
                ON state.device_id = observation.source_device_id
               AND state.observation_source = observation.observation_source
               AND state.context_source = observation.context_source
               AND state.context_type = observation.context_type
               AND state.local_context_key = observation.local_context_key
               AND state.last_success_generation = observation.generation
              JOIN devices AS device ON device.id = observation.source_device_id
              LEFT JOIN physical_assets AS asset ON asset.id = device.asset_id{ROUTING_CONTEXT_RESOLVED_JOIN}
             WHERE {source_clause}{extra_filter}
             ORDER BY observation.source_device_id, observation.ip_address,
                      observation.context_source, observation.context_type,
                      observation.local_context_key, observation.mac_address,
                      observation.normalized_interface_name""",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]

def get_current_endpoint_collection_states(
    conn,
    *,
    device_id: str | None = None,
    observation_source: str = "arp",
    context_source: str | None = None,
    context_type: str | None = None,
    local_context_key: str | None = None,
) -> list[dict[str, Any]]:
    """Return the latest attempt/success state per device/source/context."""
    filters = ["observation_source = ?"]
    params: list[Any] = [_normalize_observation_source(observation_source)]
    for col, val, lower in ( ("device_id", device_id, False),  ("context_source", context_source, True),  ("context_type", context_type, True),):
        if val:
            filters.append(f"{col} = ?")
            params.append(str(val).strip().lower() if lower else str(val))
    if local_context_key is not None:
        filters.append("local_context_key = ?")
        params.append(str(local_context_key).strip())
    rows = conn.execute(
        f"""SELECT {ENDPOINT_STATE_COLUMNS}
              FROM ipam_endpoint_collection_states
             WHERE {' AND '.join(filters)}
             ORDER BY device_id, context_source, context_type, local_context_key""",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]
