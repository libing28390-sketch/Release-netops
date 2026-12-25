"""Formatting and exact mapping shared by current ARP, ND and FDB observations."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import Any
_COLLECTION_STATUSES = { "running", "complete", "partial", "failed", "unsupported", "scope_unknown",}
_CONTEXT_SOURCES = {"cli", "snmp"}
_CONTEXT_TYPES = {"vrf", "global", "unknown"}

def _iso_datetime(value: Any, *, field: str) -> str:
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

def _metadata_json(value: Any) -> str:
    try:
        return json.dumps(value or {}, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("metadata_invalid") from exc

def _observation_metadata(record: dict[str, Any]) -> Any:
    metadata = record.get("metadata_json", record.get("metadata"))
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata_invalid") from exc
    return metadata

def _normalize_context_identity( context_source: str,  context_type: str,  local_context_key: str,) -> tuple[str, str, str]:
    source = str(context_source or "").strip().lower()
    kind = str(context_type or "").strip().lower()
    key = str(local_context_key or "").strip()
    if source not in _CONTEXT_SOURCES:
        raise ValueError("context_source_invalid")
    if kind not in _CONTEXT_TYPES:
        raise ValueError("context_type_invalid")
    if kind in {"vrf", "global"} and not key:
        raise ValueError("known_context_key_required")
    return source, kind, key

def _normalize_completion(generation: int, status: str, context_type: str) -> tuple[int, str]:
    try:
        normalized_generation = int(generation)
    except (TypeError, ValueError) as exc:
        raise ValueError("generation_invalid") from exc
    if normalized_generation < 1:
        raise ValueError("generation_invalid")
    normalized_status = str(status or "").strip().lower()
    if normalized_status not in _COLLECTION_STATUSES - {"running"}:
        raise ValueError("collection_status_invalid")
    if normalized_status == "scope_unknown" and context_type != "unknown":
        raise ValueError("scope_unknown_requires_unknown_context")
    if normalized_status == "complete" and context_type == "unknown":
        raise ValueError("unknown_context_requires_scope_unknown")
    return normalized_generation, normalized_status
# Both readers use fixed observation and device aliases. Ambiguity resolves to no mapping.
RESOLVED_MAPPING_JOIN = """LEFT JOIN LATERAL (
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
