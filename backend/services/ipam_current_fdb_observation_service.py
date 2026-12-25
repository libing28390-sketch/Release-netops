"""Store and read the replaceable current FDB projection for IPAM."""
from __future__ import annotations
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
_OBSERVATION_SOURCE = "fdb"

def _normalize_mac(value: Any) -> str:
    compact = str(value or "").strip().lower().replace(":", "").replace("-", "").replace(".", "")
    if len(compact) != 12 or not re.fullmatch(r"[0-9a-f]{12}", compact):
        raise ValueError("mac_address_invalid")
    return compact

def _normalize_observation( record: dict[str, Any],  device_id: str,  context: tuple[str, str, str],  generation: int,  observed_at: str,  run_id: str,) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValueError("observation_invalid")
    ctx = normalize_context_identity(*context)
    interface_name = str( record.get("interface_name") or record.get("interface") or record.get("port") or "").strip()
    if not interface_name:
        raise ValueError("interface_name_required")
    return {
        "source_device_id": device_id,
        "observation_source": _OBSERVATION_SOURCE,
        "context_source": ctx[0],
        "context_type": ctx[1],
        "local_context_key": ctx[2],
        "local_context_name": str(record.get("local_context_name") or "").strip(),
        "mac_address": _normalize_mac(record.get("mac_address") or record.get("mac") or ""),
        "interface_name": interface_name,
        "normalized_interface_name": normalize_interface_name(interface_name).strip().lower(),
        "vlan_key": normalize_vlan_key(record, allow_zero=True),
        "entry_type": str(record.get("entry_type") or record.get("type") or "").strip().lower(),
        "generation": generation,
        "observed_at": iso_datetime(record.get("observed_at") or observed_at, field="observed_at"),
        "run_id": str(record.get("run_id") or run_id or "").strip(),
        "metadata_json": metadata_json(record.get("metadata_json", record.get("metadata"))),
    }

def begin_current_fdb_collection(
    conn,
    *,
    device_id: str,
    context_source: str = "cli",
    context_type: str = "unknown",
    local_context_key: str = "",
    attempted_at: str | datetime,
    run_id: str = "",
) -> int:
    """Reserve a context generation before device I/O; caller owns transaction."""
    return begin_endpoint_collection_state(
        conn,
        device_id=device_id,
        observation_source=_OBSERVATION_SOURCE,
        context_source=context_source,
        context_type=context_type,
        local_context_key=local_context_key,
        attempted_at=attempted_at,
        run_id=run_id,
    )

def finish_current_fdb_collection(
    conn,
    *,
    device_id: str,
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
    """Atomically replace one current context on complete/complete-empty only."""
    return finish_endpoint_collection_state(
        conn,
        device_id=device_id,
        observation_source=_OBSERVATION_SOURCE,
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
        normalizer=_normalize_observation,
        identity_fn=lambda r: ( r["context_source"], r["context_type"], r["local_context_key"],  r["mac_address"], r["normalized_interface_name"], r["vlan_key"],),
    )

def list_current_fdb_observations( conn, *, device_id: str | None = None, target_mac: str | None = None,) -> list[dict[str, Any]]:
    """Read latest successful FDB rows and exact active context mappings only."""
    params: list[Any] = []
    extra_filter = ""
    if device_id:
        extra_filter += " AND observation.source_device_id = ?"
        params.append(str(device_id))
    if target_mac is not None:
        extra_filter += " AND observation.mac_address = ?"
        params.append(_normalize_mac(target_mac))
    rows = conn.execute(
        f"""{ROUTING_CONTEXT_RESOLVED_CTE}SELECT observation.source_device_id, observation.observation_source,
                   observation.context_source, observation.context_type,
                   observation.local_context_key, observation.local_context_name,
                   observation.mac_address, observation.interface_name,
                   observation.normalized_interface_name,
                   NULLIF(observation.vlan_key, 0) AS vlan_id,
                   observation.entry_type, observation.generation,
                   observation.observed_at, observation.run_id, observation.metadata_json,
                   state.latest_status, state.latest_attempt_generation,
                   state.last_attempt_at, state.last_success_generation,
                   state.last_success_at, state.current_row_count, state.last_error_code,
                   device.hostname AS source_device_name,
                   COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default') AS tenant_id,
                   device.site_id, COALESCE(site.site_name, site.site_code, '') AS site_name,
                   resolved_mapping.mapping_id AS routing_context_mapping_id,
                   resolved_mapping.address_space_id,
                   resolved_mapping.context_type AS resolved_context_type,
                   resolved_space.name AS address_space_name,
                   resolved_space.vrf_id AS mapped_vrf_id
              FROM ipam_current_fdb_observations AS observation
              JOIN ipam_endpoint_collection_states AS state
                ON state.device_id = observation.source_device_id
               AND state.observation_source = observation.observation_source
               AND state.context_source = observation.context_source
               AND state.context_type = observation.context_type
               AND state.local_context_key = observation.local_context_key
               AND state.last_success_generation = observation.generation
              JOIN devices AS device ON device.id = observation.source_device_id
              LEFT JOIN sites AS site ON site.id = device.site_id{ROUTING_CONTEXT_RESOLVED_JOIN}
             WHERE observation.observation_source = 'fdb'{extra_filter}
             ORDER BY observation.source_device_id, observation.context_source,
                      observation.context_type, observation.local_context_key,
                      observation.vlan_key, observation.mac_address,
                      observation.normalized_interface_name""",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]

def get_current_fdb_collection_states(conn, *, device_id: str | None = None) -> list[dict[str, Any]]:
    """Return latest attempt/success state rows for current FDB contexts."""
    sql = f"SELECT {ENDPOINT_STATE_COLUMNS} FROM ipam_endpoint_collection_states WHERE observation_source = 'fdb'"
    params: tuple[Any, ...] = ()
    if device_id:
        sql += " AND device_id = ?"
        params = (str(device_id),)
    sql += " ORDER BY device_id, context_source, context_type, local_context_key"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]
