"""Bulk reconciliation and shared state-machine helpers for current ARP/ND/FDB/FHRP snapshots.

Caller must hold the collection-state row lock and own the transaction.
Every surviving row is refreshed to the new generation, even if its identity
is unchanged. Never invoke reconciliation for partial or unsuccessful collections.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import Any, Callable
_BATCH_SIZE = 500
_SCOPE_FIELDS = ( "source_device_id", "observation_source", "context_source",  "context_type", "local_context_key",)
_COMMON_FIELDS = ("mac_address", "interface_name", "normalized_interface_name", "vlan_key")
_FRESH_FIELDS = ("generation", "observed_at", "run_id", "metadata_json")
_CASTS = {"ip_address": "?::inet", "metadata_json": "?::jsonb", "observed_at": "?::timestamptz"}
COLLECTION_STATUSES = {"running", "complete", "partial", "failed", "unsupported", "scope_unknown"}
REPLACE_STATUSES = {"complete", "scope_unknown"}
CONTEXT_SOURCES = {"cli", "snmp"}
CONTEXT_TYPES = {"vrf", "global", "unknown"}
ENDPOINT_STATE_COLUMNS = (
    "device_id, observation_source, context_source, context_type, local_context_key, "
    "latest_attempt_generation, latest_status, last_attempt_at, last_success_generation, "
    "last_success_at, current_row_count, last_error_code, last_run_id, updated_at"
)
ROUTING_CONTEXT_RESOLVED_CTE = """WITH _rc_valid AS (
                  SELECT mapping.device_id,
                         mapping.context_source,
                         mapping.local_context_key,
                         COALESCE(NULLIF(btrim(address_space.security_tenant_id), ''), 'tenant-default') AS tenant_key,
                         mapping.context_type,
                         mapping.id AS mapping_id,
                         address_space.id AS address_space_id
                    FROM ipam_device_routing_contexts AS mapping
                    JOIN ipam_address_spaces AS address_space
                      ON address_space.id = mapping.address_space_id
                     AND address_space.status = 'active'
                     AND (
                         (mapping.context_type = 'global' AND address_space.kind = 'global')
                         OR (mapping.context_type = 'vrf' AND address_space.kind = 'vrf')
                     )
                   WHERE mapping.status = 'active'
                     AND mapping.context_type IN ('vrf', 'global')
              ),
              _rc_resolved AS (
                  SELECT device_id, context_source, local_context_key, tenant_key,
                         context_type AS match_context_type,
                         MIN(mapping_id) AS mapping_id,
                         MIN(address_space_id) AS address_space_id,
                         MIN(context_type) AS context_type
                    FROM _rc_valid
                   GROUP BY device_id, context_source, local_context_key, tenant_key, context_type
                  HAVING COUNT(*) = 1
                  UNION ALL
                  SELECT device_id, context_source, local_context_key, tenant_key,
                         'unknown'::text AS match_context_type,
                         MIN(mapping_id) AS mapping_id,
                         MIN(address_space_id) AS address_space_id,
                         MIN(context_type) AS context_type
                    FROM _rc_valid
                   GROUP BY device_id, context_source, local_context_key, tenant_key
                  HAVING COUNT(*) = 1
              )
              """
ROUTING_CONTEXT_RESOLVED_JOIN = """
              LEFT JOIN _rc_resolved AS resolved_mapping
                ON resolved_mapping.device_id = observation.source_device_id
               AND resolved_mapping.context_source = observation.context_source
               AND resolved_mapping.local_context_key = observation.local_context_key
               AND resolved_mapping.tenant_key = COALESCE(NULLIF(btrim(device.tenant_id), ''), 'tenant-default')
               AND resolved_mapping.match_context_type = observation.context_type
              LEFT JOIN ipam_address_spaces AS resolved_space
                ON resolved_space.id = resolved_mapping.address_space_id"""
ROUTING_CONTEXT_LATERAL_JOIN = """
              LEFT JOIN LATERAL (
                  SELECT MIN(candidate.mapping_id) AS mapping_id,
                         MIN(candidate.address_space_id) AS address_space_id,
                         MIN(candidate.context_type) AS context_type
                    FROM (
                        SELECT mapping.id AS mapping_id,
                               address_space.id AS address_space_id,
                               mapping.context_type
                          FROM ipam_device_routing_contexts AS mapping
                          JOIN ipam_address_spaces AS address_space
                            ON address_space.id = mapping.address_space_id
                           AND address_space.status = 'active'
                           AND COALESCE(
                                   NULLIF(btrim(address_space.security_tenant_id), ''),
                                   'tenant-default'
                               ) = COALESCE(
                                   NULLIF(btrim(device.tenant_id), ''), 'tenant-default'
                               )
                           AND (
                               (mapping.context_type = 'global' AND address_space.kind = 'global')
                               OR (mapping.context_type = 'vrf' AND address_space.kind = 'vrf')
                           )
                         WHERE mapping.device_id = observation.source_device_id
                           AND mapping.context_source = observation.context_source
                           AND mapping.local_context_key = observation.local_context_key
                           AND mapping.status = 'active'
                           AND mapping.context_type IN ('vrf', 'global')
                           AND (
                               observation.context_type = 'unknown'
                               OR mapping.context_type = observation.context_type
                           )
                    ) AS candidate
                   HAVING COUNT(*) = 1
              ) AS resolved_mapping ON TRUE
              LEFT JOIN ipam_address_spaces AS resolved_space
                ON resolved_space.id = resolved_mapping.address_space_id"""

def iso_datetime(value: Any, *, field: str) -> str:
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or "").strip()
        if not raw:
            raise ValueError(f"{field}_required")
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{field}_invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field}_timezone_required")
    return parsed.astimezone(timezone.utc).isoformat()

def metadata_json(value: Any, *, require_dict: bool = False) -> str:
    if value is None:
        value = {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata_invalid") from exc
    if require_dict and not isinstance(value, dict):
        raise ValueError("metadata_invalid")
    try:
        return json.dumps(value or {}, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("metadata_invalid") from exc

def normalize_context_identity( context_source: str, context_type: str, local_context_key: str,) -> tuple[str, str, str]:
    source = str(context_source or "").strip().lower()
    kind = str(context_type or "").strip().lower()
    key = str(local_context_key or "").strip()
    if source not in CONTEXT_SOURCES:
        raise ValueError("context_source_invalid")
    if kind not in CONTEXT_TYPES:
        raise ValueError("context_type_invalid")
    if kind in {"vrf", "global"} and not key:
        raise ValueError("known_context_key_required")
    return source, kind, key

def normalize_vlan_key(record: dict[str, Any], *, allow_zero: bool = False) -> int:
    raw = record.get("vlan_key")
    if raw is None:
        raw = record.get("vlan_id")
    if raw is None:
        raw = record.get("vlan")
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        vlan_id = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("vlan_id_invalid") from exc
    if allow_zero and vlan_id == 0:
        return 0
    if not 1 <= vlan_id <= 4094:
        raise ValueError("vlan_id_invalid")
    return vlan_id

def begin_endpoint_collection_state(
    conn,
    *,
    device_id: str,
    observation_source: str,
    context_source: str,
    context_type: str,
    local_context_key: str,
    attempted_at: str | datetime,
    run_id: str = "",
) -> int:
    normalized_device_id = str(device_id or "").strip()
    if not normalized_device_id:
        raise ValueError("device_id_required")
    context = normalize_context_identity(context_source, context_type, local_context_key)
    attempted = iso_datetime(attempted_at, field="attempted_at")
    scope_params = (normalized_device_id, observation_source, *context)
    conn.execute(
        """INSERT INTO ipam_endpoint_collection_states (
                   device_id, observation_source, context_source, context_type, local_context_key
               ) VALUES (?, ?, ?, ?, ?)
             ON CONFLICT (device_id, observation_source, context_source, context_type, local_context_key)
             DO NOTHING""",
        scope_params,
    )
    row = conn.execute(
        """SELECT latest_attempt_generation
             FROM ipam_endpoint_collection_states
            WHERE device_id = ? AND observation_source = ?
              AND context_source = ? AND context_type = ? AND local_context_key = ?
            FOR UPDATE""",
        scope_params,
    ).fetchone()
    generation = int(row["latest_attempt_generation"] or 0) + 1
    conn.execute(
        """UPDATE ipam_endpoint_collection_states
              SET latest_attempt_generation = ?, latest_status = 'running',
                  last_attempt_at = ?, last_run_id = ?, last_error_code = '',
                  updated_at = CURRENT_TIMESTAMP
            WHERE device_id = ? AND observation_source = ?
              AND context_source = ? AND context_type = ? AND local_context_key = ?""",
        (generation, attempted, str(run_id or "").strip(), *scope_params),
    )
    return generation

def finish_endpoint_collection_state(
    conn,
    *,
    device_id: str,
    observation_source: str,
    context_source: str,
    context_type: str,
    local_context_key: str,
    generation: int,
    status: str,
    attempted_at: str | datetime,
    completed_at: str | datetime,
    observations: list[dict[str, Any]] | None,
    run_id: str,
    error_code: str,
    normalizer: Callable[[dict[str, Any], str, tuple[str, str, str], int, str, str], dict[str, Any]],
    identity_fn: Callable[[dict[str, Any]], tuple],
    validate_context_match: bool = False,
) -> int:
    normalized_device_id = str(device_id or "").strip()
    if not normalized_device_id:
        raise ValueError("device_id_required")
    context = normalize_context_identity(context_source, context_type, local_context_key)
    try:
        normalized_generation = int(generation)
    except (TypeError, ValueError) as exc:
        raise ValueError("generation_invalid") from exc
    if normalized_generation < 1:
        raise ValueError("generation_invalid")
    normalized_status = str(status or "").strip().lower()
    if normalized_status not in COLLECTION_STATUSES - {"running"}:
        raise ValueError("collection_status_invalid")
    if normalized_status == "scope_unknown" and context[1] != "unknown":
        raise ValueError("scope_unknown_requires_unknown_context")
    if normalized_status == "complete" and context[1] == "unknown":
        raise ValueError("unknown_context_requires_scope_unknown")
    attempted = iso_datetime(attempted_at, field="attempted_at")
    completed = iso_datetime(completed_at, field="completed_at")
    input_rows = observations or []
    if not isinstance(input_rows, list):
        raise ValueError("observations_invalid")
    replacing = normalized_status in REPLACE_STATUSES
    if not replacing and input_rows:
        raise ValueError("incomplete_snapshot_must_not_include_observations")
    normalized_rows = [ normalizer(item, normalized_device_id, context, normalized_generation, completed, run_id)  for item in input_rows] if replacing else []
    if validate_context_match and any( (r["context_source"], r["context_type"], r["local_context_key"]) != context  for r in normalized_rows):
        raise ValueError("observation_context_mismatch")
    if len({identity_fn(r) for r in normalized_rows}) != len(normalized_rows):
        raise ValueError("duplicate_observation_identity")
    scope_params = (normalized_device_id, observation_source, *context)
    state = conn.execute(
        """SELECT latest_attempt_generation, latest_status, current_row_count
             FROM ipam_endpoint_collection_states
            WHERE device_id = ? AND observation_source = ?
              AND context_source = ? AND context_type = ? AND local_context_key = ?
            FOR UPDATE""",
        scope_params,
    ).fetchone()
    if ( not state  or int(state["latest_attempt_generation"] or 0) != normalized_generation  or str(state["latest_status"] or "") != "running"):
        raise ValueError("collection_generation_superseded")
    if replacing:
        reconcile_current_snapshot( conn, scope=scope_params, generation=normalized_generation, rows=normalized_rows,)
    conn.execute(
        """UPDATE ipam_endpoint_collection_states
              SET latest_status = ?, last_attempt_at = ?, last_run_id = ?, last_error_code = ?,
                  last_success_generation = CASE WHEN ? THEN ? ELSE last_success_generation END,
                  last_success_at = CASE WHEN ? THEN ? ELSE last_success_at END,
                  current_row_count = CASE WHEN ? THEN ? ELSE current_row_count END,
                  updated_at = CURRENT_TIMESTAMP
            WHERE device_id = ? AND observation_source = ?
              AND context_source = ? AND context_type = ? AND local_context_key = ?""",
        (
            normalized_status, attempted, str(run_id or "").strip(), str(error_code or "").strip(),
            replacing, normalized_generation,
            replacing, completed,
            replacing, len(normalized_rows),
            *scope_params,
        ),
    )
    from services.ipam_read_cache import bump_ipam_read_cache
    bump_ipam_read_cache()
    return len(normalized_rows) if replacing else int(state["current_row_count"] or 0)

def reconcile_current_snapshot( conn, *, scope: tuple[str, str, str, str, str], generation: int,  rows: list[dict[str, Any]],) -> None:
    """Upsert the new generation in bounded batches, then delete absent rows."""
    if len(scope) != 5 or scope[1] not in {"arp", "ndp", "fdb"} or type(generation) is not int or generation < 1:
        raise ValueError("invalid_snapshot_scope_or_generation")
    is_fdb = scope[1] == "fdb"
    table = "ipam_current_fdb_observations" if is_fdb else "ipam_current_endpoint_observations"
    address = () if is_fdb else ("ip_address",)
    fields = _SCOPE_FIELDS + ("local_context_name",) + address + _COMMON_FIELDS + ( ("entry_type",) if is_fdb else ()) + _FRESH_FIELDS
    identity = _SCOPE_FIELDS + address + ("mac_address", "normalized_interface_name", "vlan_key")
    update_fields = tuple(field for field in fields if field not in identity)
    seen = set()
    for row in rows:
        if tuple(row[field] for field in _SCOPE_FIELDS) != scope or row["generation"] != generation:
            raise ValueError("snapshot_scope_or_generation_mismatch")
        key = tuple(row[field] for field in identity)
        if key in seen:
            raise ValueError("duplicate_observation_identity")
        seen.add(key)
        if any(field not in row for field in fields):
            raise ValueError("snapshot_field_missing")
    placeholders = "(" + ", ".join(_CASTS.get(field, "?") for field in fields) + ")"
    prefix = f"INSERT INTO {table} ({', '.join(fields)}) VALUES "
    suffix = (f" ON CONFLICT ({', '.join(identity)}) DO UPDATE SET "  + ", ".join(f"{field} = EXCLUDED.{field}" for field in update_fields))
    for start in range(0, len(rows), _BATCH_SIZE):
        batch = rows[start:start + _BATCH_SIZE]
        params = tuple(row[field] for row in batch for field in fields)
        conn.execute(prefix + ", ".join([placeholders] * len(batch)) + suffix, params)
    conn.execute( f"DELETE FROM {table} WHERE " + " AND ".join(f"{field} = ?" for field in _SCOPE_FIELDS)  + " AND generation <> ?", (*scope, generation),)
