"""Per-circuit probe execution and evidence-first SLA aggregation.

The ordinary outbound probe service is intentionally target-scoped.  This
module adds the missing line identity at the execution boundary: every call is
made for one tenant/link/target/context tuple and every persisted sample keeps
that tuple and the configuration/policy/path versions used for the result.

The platform executor can measure whether a target answered, but it cannot
claim that the answer travelled through a configured WAN circuit without a
fresh, reviewable route proof.  Such samples remain visible as target evidence
while their quality slot is ``unknown`` and the SLA is ``insufficient_data``.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import ipaddress
import json
import logging
import math
import platform
import subprocess
import threading
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import _USE_PG, get_db_connection
from services import outbound_probe_service
from services.wan_vrf import is_linux_vrf, validate_vrf_probe

logger = logging.getLogger(__name__)

SLA_ALGORITHM_VERSION = "wan-sla-v1"
DEFAULT_CADENCE_SECONDS = 60
DEFAULT_MAX_CONCURRENCY = 16
DEFAULT_EVIDENCE_MAX_AGE_SECONDS = 24 * 60 * 60
DEFAULT_SLA_POLICY: dict[str, Any] = {
    "availability_target_pct": 99.9,
    "minimum_coverage_pct": 99.0,
    "availability_rule": "any_success",
}

_PROBE_PURPOSES = {"availability", "quality", "application"}
_PURPOSE_PROTOCOLS = {
    "availability": {"ICMP_PING", "TCP_CONNECT"},
    "quality": {"ICMP_PING"},
    "application": {"HTTP_GET", "HTTPS_GET", "DNS_RESOLVE"},
}

_RUN_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso(value: datetime | None = None) -> str:
    current = value or _now()
    return current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _probe_purpose(value: Any) -> str:
    """Normalize a binding purpose while keeping old rows availability-safe."""

    purpose = _text(value).lower() or "availability"
    return purpose if purpose in _PROBE_PURPOSES else "availability"


def _canonical_probe_protocol(value: Any) -> str:
    normalized = _text(value).upper().replace("-", "_").replace(" ", "_")
    return {
        "ICMP": "ICMP_PING",
        "PING": "ICMP_PING",
        "TCP": "TCP_CONNECT",
        "HTTP": "HTTP_GET",
        "HTTPS": "HTTPS_GET",
        "DNS": "DNS_RESOLVE",
    }.get(normalized, normalized)


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return list(parsed) if isinstance(parsed, list) else []


def _json_dump(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _digest(value: Any, *, prefix: str = "") -> str:
    payload = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)
    return f"{prefix}{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:32]}"


def _evidence_version(evidence: dict[str, Any]) -> str:
    return _text(evidence.get("version") or evidence.get("evidence_version")) or _digest(evidence, prefix="ev-")


def _source_ip_matches(expected: Any, actual: Any) -> bool:
    """Compare source addresses without accepting an absent binding."""

    expected_text = _text(expected)
    actual_text = _text(actual)
    if not expected_text or not actual_text:
        return False
    try:
        return ipaddress.ip_address(expected_text).compressed == ipaddress.ip_address(actual_text).compressed
    except ValueError:
        return False


def _resolve_current_device_site(conn, device_id: str) -> tuple[bool, dict[str, Any] | None]:
    if not device_id:
        return False, None
    row = conn.execute(
        "SELECT id, tenant_id, site_id, site, hostname FROM devices WHERE id = ?",
        (device_id,),
    ).fetchone()
    if not row:
        return False, None
    from services.wan_circuit_service import _site_for_device

    device = dict(row)
    try:
        site = _site_for_device(conn, device)
    except ValueError:
        return False, None
    if site and (_text(site.get("tenant_id")) or "tenant-default") != (_text(device.get("tenant_id")) or "tenant-default"):
        return False, None
    return True, site


def _require_postgres() -> None:
    if not _USE_PG:
        raise RuntimeError("WAN line probe/SLA service requires PostgreSQL")


def _slot_start(value: datetime | str | None = None) -> datetime:
    parsed = value if isinstance(value, datetime) else _parse_datetime(value)
    current = parsed or _now()
    current = current.astimezone(timezone.utc)
    return current.replace(second=(current.second // DEFAULT_CADENCE_SECONDS) * DEFAULT_CADENCE_SECONDS, microsecond=0)


def _probe_target_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Build the same target shape consumed by ``_probe_target``."""

    return {
        "id": row.get("target_id") or row.get("id"),
        "target_id": row.get("target_id") or row.get("id"),
        "target_name": row.get("target_name") or "",
        "host": row.get("host") or "",
        "port": row.get("port") or 0,
        "probe_type": row.get("probe_type") or "TCP_CONNECT",
        "group_name": row.get("group_name") or "business",
        "url": row.get("url") or "",
        "expected_status_code": row.get("expected_status_code") or 200,
        "expected_keyword": row.get("expected_keyword") or "",
        "timeout_ms": row.get("timeout_ms") or 2000,
    }


def _path_evidence(
    binding: dict[str, Any],
    *,
    context_version: str,
    executor_id: str,
    route_mode: str = "default",
    source_ip: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Classify route evidence without promoting configuration to proof."""

    current = now or _now()
    evidence = _json_object(binding.get("route_evidence_json") or binding.get("path_evidence"))
    raw_status = _text(
        evidence.get("path_status")
        or evidence.get("status")
        or evidence.get("evidence_status")
    ).lower()
    capability = evidence.get("capability_status") or evidence.get("path_capability")
    if capability is False or _text(capability).lower() in {"unsupported", "not_supported", "false"}:
        return {
            "status": "unsupported",
            "reason_code": "path_capability_unsupported",
            "reason": "Configured executor cannot verify the requested route path",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if raw_status in {"unsupported", "not_supported", "capability_unsupported"}:
        return {
            "status": "unsupported",
            "reason_code": "path_capability_unsupported",
            "reason": "Configured executor cannot verify the requested route path",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if raw_status in {"invalid", "mismatch", "expired"}:
        return {
            "status": "invalid",
            "reason_code": f"path_evidence_{raw_status}",
            "reason": "Stored path evidence does not match the active binding",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if raw_status != "verified":
        reason_code = "path_evidence_unavailable"
        if raw_status in {"source_ip_configured_unverified", "source_configured"}:
            reason_code = "source_ip_only"
        elif raw_status in {"insufficient_default_route", "default_route_unverified"}:
            reason_code = "default_route_unverified"
        return {
            "status": "unverified",
            "reason_code": reason_code,
            "reason": "Target response or source-IP configuration does not prove the circuit path",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }

    verified_at = _parse_datetime(evidence.get("verified_at"))
    expires_at = _parse_datetime(evidence.get("expires_at"))
    if verified_at is None or expires_at is None:
        return {
            "status": "invalid",
            "reason_code": "path_evidence_missing_expiry",
            "reason": "Verified path evidence must include verified_at and expires_at",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if verified_at > current or expires_at <= current:
        return {
            "status": "invalid",
            "reason_code": "path_evidence_expired",
            "reason": "Path evidence is outside its effective time window",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if verified_at < current - timedelta(seconds=DEFAULT_EVIDENCE_MAX_AGE_SECONDS):
        return {
            "status": "invalid",
            "reason_code": "path_evidence_stale",
            "reason": "Path evidence is older than the maximum accepted age",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }

    expected_values = {
        "link_id": _text(binding.get("link_id")),
        "target_id": _text(binding.get("target_id")),
        "executor_id": _text(executor_id),
        "configuration_version": int(binding.get("configuration_version") or 1),
        "context_version": context_version,
        "binding_configuration_version": int(binding.get("binding_configuration_version") or 1),
        "endpoint_id": _text(binding.get("endpoint_id")),
        "endpoint_version": int(binding.get("endpoint_version") or 1),
        "measurement_binding_version": int(binding.get("measurement_binding_version") or 1),
        "probe_scope": _text(binding.get("probe_scope") or "access_segment"),
        "endpoint_side": _text(binding.get("endpoint_side") or "A"),
        "executor_type": _text(binding.get("executor_type") or "platform"),
        "executor_registry_version": _text(binding.get("executor_registry_version")),
        "route_mode": _text(route_mode or binding.get("route_mode") or "default"),
        "source_interface_id": _text(binding.get("source_interface_id")),
        "vrf_name": _text(binding.get("vrf_name")),
    }
    aliases = {
        "link_id": ("link_id", "circuit_id"),
        "target_id": ("target_id", "probe_target_id"),
        "executor_id": ("executor_id", "source_executor"),
        "configuration_version": ("configuration_version", "config_version"),
        "context_version": ("context_version",),
        "binding_configuration_version": ("binding_configuration_version",),
        "endpoint_id": ("endpoint_id",),
        "endpoint_version": ("endpoint_version",),
        "measurement_binding_version": ("measurement_binding_version",),
        "probe_scope": ("probe_scope",),
        "endpoint_side": ("endpoint_side",),
        "executor_type": ("executor_type",),
        "executor_registry_version": ("executor_registry_version",),
        "route_mode": ("route_mode",),
        "source_interface_id": ("source_interface_id",),
        "vrf_name": ("vrf_name",),
    }
    for key, expected in expected_values.items():
        present_values = [
            evidence.get(name)
            for name in aliases[key]
            if name in evidence
        ]
        if not present_values:
            return {
                "status": "invalid",
                "reason_code": f"path_evidence_{key}_missing",
                "reason": "Path evidence must identify the active execution context",
                "evidence": evidence,
                "evidence_version": _evidence_version(evidence),
            }
        if expected == "":
            mismatched = any(_text(present) for present in present_values)
        else:
            mismatched = any(str(present) != str(expected) for present in present_values)
        if mismatched:
            return {
                "status": "invalid",
                "reason_code": f"path_evidence_{key}_mismatch",
                "reason": "Path evidence identity does not match the active execution context",
                "evidence": evidence,
                "evidence_version": _evidence_version(evidence),
            }

    normalized_route_mode = _text(route_mode or binding.get("route_mode") or "default").lower()
    configured_source_ip = _text(source_ip or binding.get("source_ip"))
    if normalized_route_mode == "source_ip":
        source_values = [
            evidence.get(name)
            for name in ("source_ip", "source_address", "bound_source_ip", "egress_source_ip")
            if name in evidence and evidence.get(name) not in (None, "")
        ]
        if not configured_source_ip:
            return {
                "status": "invalid",
                "reason_code": "source_ip_missing",
                "reason": "Source-IP route mode requires an active source address",
                "evidence": evidence,
                "evidence_version": _evidence_version(evidence),
            }
        if not source_values:
            return {
                "status": "invalid",
                "reason_code": "path_evidence_source_ip_missing",
                "reason": "Source-IP path evidence must identify the bound source address",
                "evidence": evidence,
                "evidence_version": _evidence_version(evidence),
            }
        if any(not _source_ip_matches(configured_source_ip, value) for value in source_values):
            return {
                "status": "invalid",
                "reason_code": "path_evidence_source_ip_mismatch",
                "reason": "Path evidence source address does not match the active binding",
                "evidence": evidence,
                "evidence_version": _evidence_version(evidence),
            }

    # A status label, free-form reference, next hop, or gateway alone is not
    # route proof. Require an executor observation tied to the resolved target
    # and the selected egress interface.
    if _text(evidence.get("evidence_source")) != "trusted_executor":
        return {
            "status": "unverified",
            "reason_code": "path_evidence_source_untrusted",
            "reason": "Path evidence was not emitted by a trusted executor",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    target_ip = _text(evidence.get("target_ip"))
    try:
        ipaddress.ip_address(target_ip)
    except ValueError:
        target_ip = ""
    proof_fields = ("observation_id", "route_fingerprint", "egress_interface_id", "path_direction")
    if not target_ip or not all(_text(evidence.get(key)) for key in proof_fields):
        return {
            "status": "unverified",
            "reason_code": "path_proof_missing",
            "reason": "Verified label lacks a target-bound route observation and egress identity",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    expected_egress = _text(binding.get("endpoint_interface_id"))
    if expected_egress and _text(evidence.get("egress_interface_id")) != expected_egress:
        return {
            "status": "invalid",
            "reason_code": "path_evidence_egress_interface_mismatch",
            "reason": "Observed route egress does not match the selected circuit endpoint interface",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    if _text(evidence.get("path_direction")).lower() not in {"forward_only", "bidirectional"}:
        return {
            "status": "invalid",
            "reason_code": "path_direction_invalid",
            "reason": "Path evidence must state whether it proves forward or bidirectional forwarding",
            "evidence": evidence,
            "evidence_version": _evidence_version(evidence),
        }
    return {
        "status": "verified",
        "reason_code": "path_verified",
        "reason": "Fresh route/path evidence matches the active execution context",
        "evidence": evidence,
        "evidence_version": _evidence_version(evidence),
    }


def _load_executor(conn, requested_id: str = "") -> dict[str, Any]:
    try:
        selector = _text(requested_id) or "platform-server"
        row = conn.execute(
            """SELECT id, node_name, node_type, enabled, last_seen_at,
                      capabilities_json, registry_version
                 FROM outbound_probe_nodes
                WHERE (id = ? OR node_name = ?)
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END
                LIMIT 1""",
            (selector, selector, selector),
        ).fetchone()
        if not row:
            return {"id": "", "status": "unavailable", "capabilities": {}, "registry_version": ""}
        item = dict(row)
        last_seen = _parse_datetime(item.get("last_seen_at"))
        age_seconds = (datetime.now(timezone.utc) - last_seen).total_seconds() if last_seen else None
        item["capabilities"] = _json_object(item.get("capabilities_json"))
        item["registry_version"] = _text(item.get("registry_version")) or "1"
        item["status"] = (
            "online"
            if bool(item.get("enabled")) and age_seconds is not None and 0 <= age_seconds <= 180
            else "offline"
        )
        return item
    except Exception:
        logger.info("Unable to resolve WAN probe executor status", exc_info=True)
        return {"id": "", "status": "unavailable", "capabilities": {}, "registry_version": ""}


def _load_contexts(
    conn, *, link_id: str = "", tenant_id: str = "",
    scheduled_at: datetime | None = None, schedule_owner: str = "legacy",
) -> list[dict[str, Any]]:
    clauses = ["b.enabled IS TRUE", "l.enabled IS TRUE", "(t.enabled IS TRUE OR t.is_active IS TRUE)"]
    params: list[Any] = []
    if link_id:
        clauses.append("b.link_id = ?")
        params.append(link_id)
    if tenant_id:
        clauses.append("l.tenant_id = ?")
        params.append(tenant_id)
    if scheduled_at is not None:
        clauses.append("""COALESCE((
            SELECT owner FROM wan_probe_schedule_owners
            WHERE link_id = l.id AND effective_at <= ?
            ORDER BY effective_at DESC LIMIT 1
        ), 'legacy') = ?""")
        params.extend((scheduled_at, schedule_owner))
    rows = conn.execute(
        f"""
        SELECT b.*, l.tenant_id AS link_tenant_id, l.configuration_version,
               l.enabled AS link_enabled, l.link_name,
               t.target_name, t.host, t.port, t.probe_type, t.group_name, t.url,
               t.expected_status_code, t.expected_keyword, t.timeout_ms,
               t.tenant_id AS target_tenant_id, t.updated_at AS target_updated_at,
               e.id AS current_endpoint_id, e.endpoint_type AS endpoint_type,
               e.tenant_id AS endpoint_tenant_id, e.device_id AS endpoint_device_id,
               e.interface_id AS endpoint_interface_id, e.if_index AS endpoint_if_index,
               ed.id AS endpoint_cmdb_device_id, ed.tenant_id AS endpoint_cmdb_device_tenant_id,
               es.id AS endpoint_cmdb_site_id, es.tenant_id AS endpoint_cmdb_site_tenant_id,
               ei.id AS endpoint_cmdb_interface_id, ei.device_id AS endpoint_cmdb_interface_device_id,
               ei.if_index AS endpoint_cmdb_if_index,
               e.site_id AS endpoint_site_id,
               e.binding_version AS current_endpoint_version,
               e.measurement_binding_version AS current_measurement_binding_version,
               p.policy_version, p.policy_json
          FROM wan_probe_bindings b
          JOIN wan_links l ON l.id = b.link_id
          JOIN outbound_probe_targets t ON t.id = b.target_id
          LEFT JOIN wan_link_endpoints e
            ON e.link_id = b.link_id AND e.side = b.endpoint_side AND e.tenant_id = l.tenant_id
          LEFT JOIN devices ed ON ed.id = e.device_id
          LEFT JOIN sites es ON es.id = e.site_id
          LEFT JOIN interfaces ei ON ei.id = e.interface_id AND ei.device_id = e.device_id
          LEFT JOIN wan_link_sla_policies p ON p.link_id = b.link_id
         WHERE {' AND '.join(clauses)}
         ORDER BY b.link_id, b.priority, b.id
        """,
        tuple(params),
    ).fetchall()
    contexts: list[dict[str, Any]] = []
    executor_cache: dict[str, dict[str, Any]] = {}
    endpoint_device_site_cache: dict[str, tuple[bool, dict[str, Any] | None]] = {}
    for raw in rows:
        item = dict(raw)
        target_tenant = _text(item.get("target_tenant_id")) or "tenant-default"
        link_tenant = _text(item.get("link_tenant_id")) or "tenant-default"
        policy = _json_object(item.get("policy_json"))
        try:
            endpoint_if_index = int(item.get("endpoint_if_index"))
            cmdb_if_index = int(item.get("endpoint_cmdb_if_index"))
            endpoint_index_matches = endpoint_if_index > 0 and endpoint_if_index == cmdb_if_index
        except (TypeError, ValueError):
            endpoint_index_matches = False
        endpoint_device_id = _text(item.get("endpoint_device_id"))
        if endpoint_device_id not in endpoint_device_site_cache:
            endpoint_device_site_cache[endpoint_device_id] = _resolve_current_device_site(conn, endpoint_device_id)
        device_site_valid, cmdb_device_site = endpoint_device_site_cache[endpoint_device_id]
        cmdb_device_site_id = _text((cmdb_device_site or {}).get("id"))
        cmdb_device_site_tenant_id = _text((cmdb_device_site or {}).get("tenant_id"))
        endpoint_binding_valid = bool(
            _text(item.get("endpoint_type")) == "managed"
            and (_text(item.get("endpoint_tenant_id")) or "tenant-default") == link_tenant
            and _text(item.get("endpoint_device_id"))
            and _text(item.get("endpoint_interface_id"))
            and _text(item.get("endpoint_cmdb_device_id")) == _text(item.get("endpoint_device_id"))
            and (_text(item.get("endpoint_cmdb_device_tenant_id")) or "tenant-default") == link_tenant
            and device_site_valid
            and (not _text(item.get("endpoint_site_id")) or _text(item.get("endpoint_cmdb_site_id")) == _text(item.get("endpoint_site_id")))
            and (not _text(item.get("endpoint_site_id")) or (_text(item.get("endpoint_cmdb_site_tenant_id")) or "tenant-default") == link_tenant)
            and (not cmdb_device_site_id or not _text(item.get("endpoint_site_id")) or cmdb_device_site_id == _text(item.get("endpoint_site_id")))
            and _text(item.get("endpoint_cmdb_interface_id")) == _text(item.get("endpoint_interface_id"))
            and _text(item.get("endpoint_cmdb_interface_device_id")) == _text(item.get("endpoint_device_id"))
            and endpoint_index_matches
        )
        binding_endpoint_id = _text(item.get("endpoint_id"))
        binding_endpoint_version = int(item.get("endpoint_version") or 1)
        binding_measurement_binding_version = int(item.get("measurement_binding_version") or 1)
        endpoint_snapshot_matches = bool(
            binding_endpoint_id
            and binding_endpoint_id == _text(item.get("current_endpoint_id"))
            and binding_endpoint_version == int(item.get("current_endpoint_version") or 1)
            and binding_measurement_binding_version == int(item.get("current_measurement_binding_version") or 1)
        )
        requested_executor_id = _text(item.get("executor_id")) or "platform-server"
        if requested_executor_id not in executor_cache:
            executor_cache[requested_executor_id] = _load_executor(conn, requested_executor_id)
        executor = executor_cache[requested_executor_id]
        base = {
            "link_id": _text(item.get("link_id")),
            "binding_id": _text(item.get("id")),
            "target_id": _text(item.get("target_id")),
            "tenant_id": link_tenant,
            "target_tenant_id": target_tenant,
            "configuration_version": int(item.get("configuration_version") or 1),
            "policy_version": int(item.get("policy_version") or 0),
            "policy": policy,
            "route_mode": _text(item.get("route_mode") or "default").lower(),
            "source_ip": _text(item.get("source_ip")),
            "binding_configuration_version": int(item.get("binding_configuration_version") or 1),
            "route_evidence": _json_object(item.get("route_evidence_json")),
            "target_updated_at": _text(item.get("target_updated_at")),
            "purpose": _probe_purpose(item.get("purpose")),
            "probe_scope": _text(item.get("probe_scope") or "access_segment"),
            "endpoint_side": _text(item.get("endpoint_side") or "A").upper(),
            "executor_type": _text(item.get("executor_type") or "platform").lower(),
            "executor_id": _text(executor.get("id")),
            "executor_node_type": _text(executor.get("node_type")),
            "executor_registry_version": _text(executor.get("registry_version")),
            "executor_status": _text(executor.get("status") or "unavailable"),
            "executor_capabilities": dict(executor.get("capabilities") or {}),
            "source_interface_id": _text(item.get("source_interface_id")),
            "vrf_name": _text(item.get("vrf_name")),
            "endpoint_id": _text(item.get("current_endpoint_id")),
            "endpoint_type": _text(item.get("endpoint_type")),
            "binding_endpoint_id": binding_endpoint_id,
            "binding_endpoint_version": binding_endpoint_version,
            "binding_measurement_binding_version": binding_measurement_binding_version,
            "endpoint_snapshot_matches": endpoint_snapshot_matches,
            "endpoint_tenant_id": _text(item.get("endpoint_tenant_id")),
            "endpoint_device_id": _text(item.get("endpoint_device_id")),
            "endpoint_interface_id": _text(item.get("endpoint_interface_id")),
            "endpoint_if_index": item.get("endpoint_if_index"),
            "endpoint_cmdb_device_id": _text(item.get("endpoint_cmdb_device_id")),
            "endpoint_cmdb_device_tenant_id": _text(item.get("endpoint_cmdb_device_tenant_id")),
            "endpoint_cmdb_device_site_id": cmdb_device_site_id,
            "endpoint_cmdb_device_site_tenant_id": cmdb_device_site_tenant_id,
            "endpoint_cmdb_site_id": _text(item.get("endpoint_cmdb_site_id")),
            "endpoint_cmdb_site_tenant_id": _text(item.get("endpoint_cmdb_site_tenant_id")),
            "endpoint_cmdb_interface_id": _text(item.get("endpoint_cmdb_interface_id")),
            "endpoint_cmdb_interface_device_id": _text(item.get("endpoint_cmdb_interface_device_id")),
            "endpoint_cmdb_if_index": item.get("endpoint_cmdb_if_index"),
            "endpoint_site_id": _text(item.get("endpoint_site_id")),
            "endpoint_binding_valid": endpoint_binding_valid,
            "endpoint_version": int(item.get("current_endpoint_version") or 1),
            "measurement_binding_version": int(item.get("current_measurement_binding_version") or 1),
        }
        # The active context version is derived from the current binding,
        # circuit configuration and target.  Evidence may attest to this
        # version, but it must never be allowed to define it retroactively.
        context_version = _digest(
            {
                **{key: value for key, value in base.items() if key != "route_evidence"},
                "target": {
                    "host": item.get("host"),
                    "port": item.get("port"),
                    "probe_type": item.get("probe_type"),
                    "url": item.get("url"),
                    "expected_status_code": item.get("expected_status_code"),
                    "expected_keyword": item.get("expected_keyword"),
                    "timeout_ms": item.get("timeout_ms"),
                    "updated_at": base["target_updated_at"],
                },
                "endpoint": {
                    "id": base["endpoint_id"],
                    "binding_id": base["binding_endpoint_id"],
                    "type": base["endpoint_type"],
                    "device_id": base["endpoint_device_id"],
                    "interface_id": base["endpoint_interface_id"],
                    "if_index": base["endpoint_if_index"],
                    "binding_version": base["endpoint_version"],
                    "binding_endpoint_version": base["binding_endpoint_version"],
                    "measurement_binding_version": base["measurement_binding_version"],
                    "binding_measurement_binding_version": base["binding_measurement_binding_version"],
                    "cmdb_device_id": base["endpoint_cmdb_device_id"],
                    "cmdb_device_tenant_id": base["endpoint_cmdb_device_tenant_id"],
                    "cmdb_interface_id": base["endpoint_cmdb_interface_id"],
                    "cmdb_interface_device_id": base["endpoint_cmdb_interface_device_id"],
                    "cmdb_if_index": base["endpoint_cmdb_if_index"],
                    "binding_valid": base["endpoint_binding_valid"],
                },
                "probe_scope": base["probe_scope"],
                "endpoint_side": base["endpoint_side"],
                "executor_type": base["executor_type"],
                "executor_id": base["executor_id"],
                "executor_node_type": base["executor_node_type"],
                "executor_registry_version": base["executor_registry_version"],
                "source_interface_id": base["source_interface_id"],
                "vrf_name": base["vrf_name"],
            },
            prefix="ctxv-",
        )
        evidence_binding = {
            **item,
            **base,
            "configuration_version": base["configuration_version"],
        }
        path = _path_evidence(
            evidence_binding,
            context_version=context_version,
            executor_id=base["executor_id"],
            route_mode=base["route_mode"],
            source_ip=base["source_ip"],
        )
        if not base["endpoint_id"] or base["endpoint_tenant_id"] != link_tenant:
            path = {**path, "status": "invalid", "reason_code": "endpoint_binding_missing", "reason": "Probe binding has no current endpoint in the circuit tenant"}
        elif base["endpoint_type"] != "managed":
            path = {**path, "status": "unsupported", "reason_code": "endpoint_unmanaged", "reason": "The selected circuit endpoint is not managed by this system"}
        elif not base["endpoint_device_id"] or not base["endpoint_interface_id"]:
            path = {**path, "status": "invalid", "reason_code": "endpoint_binding_incomplete", "reason": "The selected endpoint does not identify a managed device interface"}
        elif not base["endpoint_binding_valid"]:
            path = {**path, "status": "invalid", "reason_code": "endpoint_cmdb_binding_stale", "reason": "The selected endpoint no longer matches the current CMDB device and interface identity"}
        elif not base["endpoint_snapshot_matches"]:
            path = {**path, "status": "invalid", "reason_code": "endpoint_binding_snapshot_stale", "reason": "The bound endpoint identity or measurement version changed and requires revalidation"}
        elif base["executor_status"] != "online":
            path = {**path, "status": "unsupported", "reason_code": "executor_unavailable", "reason": "The registered probe executor is offline or has a stale heartbeat"}
        elif base["executor_node_type"] != "platform-server":
            path = {**path, "status": "unsupported", "reason_code": "executor_node_type_unsupported", "reason": "The selected executor is not a platform probe server"}
        elif base["executor_type"] != "platform":
            path = {**path, "status": "unsupported", "reason_code": "executor_type_unsupported", "reason": "No adapter is registered for the selected executor type"}
        elif base["probe_scope"] not in {"access_segment", "application"}:
            path = {**path, "status": "unsupported", "reason_code": "probe_scope_unsupported", "reason": "No executor is configured for this measurement scope"}
        elif base["source_interface_id"] and base["source_interface_id"] != base["endpoint_interface_id"]:
            path = {**path, "status": "invalid", "reason_code": "source_interface_mismatch", "reason": "Source interface does not match the selected circuit endpoint"}
        elif base["route_mode"] == "vrf":
            try:
                validate_vrf_probe(link_tenant, base["vrf_name"], _canonical_probe_protocol(item.get("probe_type")), _text(item.get("host")))
            except ValueError as exc:
                path = {**path, "status": "unsupported", "reason_code": "vrf_adapter_unsupported", "reason": str(exc)}
            else:
                path = {**path, "status": "unverified", "reason_code": "vrf_execution_only", "reason": "A Linux VRF binds execution without proving the circuit path"}
        elif base["vrf_name"]:
            path = {**path, "status": "unsupported", "reason_code": "vrf_route_mode_required", "reason": "Select VRF mode for the configured routing domain"}
        elif base["route_mode"] not in set(base["executor_capabilities"].get("route_modes") or []):
            path = {**path, "status": "unsupported", "reason_code": "route_mode_unsupported", "reason": "The registered executor does not support this route mode"}
        elif not bool(base["executor_capabilities"].get("path_verification")) and path["status"] == "verified":
            path = {**path, "status": "unverified", "reason_code": "path_observer_unavailable", "reason": "The executor can run a probe but has no trusted route-observation adapter"}
        target_protocol = _canonical_probe_protocol(item.get("probe_type"))
        executor_probe_types = {
            _canonical_probe_protocol(value)
            for value in base["executor_capabilities"].get("probe_types", [])
            if value
        }
        if target_protocol not in _PURPOSE_PROTOCOLS.get(base["purpose"], set()):
            path = {**path, "status": "invalid", "reason_code": "target_protocol_incompatible", "reason": "The current target protocol is incompatible with the configured probe purpose"}
        elif target_protocol not in executor_probe_types:
            path = {**path, "status": "unsupported", "reason_code": "target_protocol_unsupported", "reason": "The selected executor does not advertise support for the current target protocol"}
        elif base["route_mode"] == "source_ip" and target_protocol == "DNS_RESOLVE":
            try:
                ipaddress.ip_address(_text(item.get("host")))
            except ValueError:
                path = {**path, "status": "unsupported", "reason_code": "source_ip_dns_hostname_unsupported", "reason": "Source-IP binding is unsupported for hostname DNS targets"}
        if base["route_mode"] == "source_ip" and not base["source_ip"]:
            path = {
                "status": "invalid",
                "reason_code": "source_ip_missing",
                "reason": "Source-IP route mode requires a configured source address",
                "evidence": path["evidence"],
                "evidence_version": path["evidence_version"],
            }
        context_id = _digest(
            {
                "link_id": base["link_id"],
                "target_id": base["target_id"],
                "binding_id": base["binding_id"],
                "purpose": base["purpose"],
                "context_version": context_version,
            },
            prefix="wanctx-",
        )
        context = {
            **base,
            "context_id": context_id,
            "context_version": context_version,
            "executor_id": base["executor_id"],
            "path_status": path["status"],
            "path_reason_code": path["reason_code"],
            "path_reason": path["reason"],
            "path_evidence": path["evidence"],
            "evidence_version": path["evidence_version"],
            "target": _probe_target_payload(item),
            "target_name": _text(item.get("target_name")),
            "target_host": _text(item.get("host")),
            "link_name": _text(item.get("link_name")),
            "tenant_mismatch": target_tenant != link_tenant,
        }
        if context["tenant_mismatch"]:
            context.update(
                path_status="invalid",
                path_reason_code="tenant_mismatch",
                path_reason="Probe target and circuit belong to different tenants",
            )
        contexts.append(context)

    availability_boundaries: dict[str, set[tuple[str, str]]] = {}
    for context in contexts:
        if _probe_purpose(context.get("purpose")) == "availability":
            availability_boundaries.setdefault(str(context.get("link_id") or ""), set()).add(
                (str(context.get("probe_scope") or ""), str(context.get("endpoint_side") or ""))
            )
    mixed_links = {link for link, boundaries in availability_boundaries.items() if len(boundaries) > 1}
    for context in contexts:
        if str(context.get("link_id") or "") in mixed_links and _probe_purpose(context.get("purpose")) == "availability":
            context.update(
                path_status="unsupported",
                path_reason_code="mixed_measurement_boundary",
                path_reason="Availability probes for one circuit must use one endpoint and measurement scope",
            )
    return contexts


def _platform_path_observer(context: dict[str, Any]) -> dict[str, Any]:
    """Record a Linux route lookup for diagnostics without certifying a circuit."""
    from core.subprocess_utils import run_console_command

    unavailable = {
        "status": "unverified",
        "diagnostic_only": True,
        "reason_code": "path_observer_unavailable",
        "reason": "A Linux route lookup is unavailable for this probe context",
    }
    if platform.system() != "Linux":
        return unavailable
    target = context["target"]
    try:
        vrf = _text(context.get("vrf_name"))
        if context.get("route_mode") == "vrf":
            validate_vrf_probe(_text(context.get("tenant_id")), vrf, _canonical_probe_protocol(target.get("probe_type")), target["host"])
            if not is_linux_vrf(vrf):
                return {**unavailable, "reason_code": "vrf_unavailable"}
        elif vrf:
            return unavailable
        destination = ipaddress.ip_address(
            outbound_probe_service._resolve_and_validate(target["host"], int(target.get("port") or 80))[0],
        )
        command = ["ip", "-j", f"-{destination.version}", "route", "get", str(destination)]
        if vrf:
            command.extend(["vrf", vrf])
        if context.get("route_mode") == "source_ip":
            source = ipaddress.ip_address(context["source_ip"])
            if source.version != destination.version:
                return {**unavailable, "reason_code": "route_lookup_family_mismatch"}
            command.extend(["from", str(source)])
        process = run_console_command(command, timeout=2.0)
        if process.returncode:
            return {**unavailable, "reason_code": "route_lookup_failed", "reason": "The kernel did not return a usable route"}
        routes = json.loads(process.stdout)
        route = routes[0] if isinstance(routes, list) and routes and isinstance(routes[0], dict) else {}
        interface = _text(route.get("dev"))
        if not interface:
            return {**unavailable, "reason_code": "route_lookup_device_missing"}
        lookup = {
            "target_ip": str(destination),
            "requested_source_ip": _text(context.get("source_ip")) if context.get("route_mode") == "source_ip" else "",
            "lookup_source_ip": _text(route.get("prefsrc") or route.get("from") or route.get("src")),
            "local_interface": interface,
            **({"vrf_name": vrf} if vrf else {}),
            "gateway": _text(route.get("gateway")),
        }
    except FileNotFoundError:
        return {**unavailable, "reason_code": "route_lookup_tool_missing"}
    except (IndexError, KeyError, ValueError, PermissionError, subprocess.TimeoutExpired):
        return {**unavailable, "reason_code": "route_lookup_failed"}

    return {
        "status": "unverified",
        "diagnostic_only": True,
        "reason_code": "local_route_lookup_only",
        "reason": "The local routing table selected an egress. This does not prove the configured circuit or return path.",
        "observed_at": _now_iso(),
        "local_route_lookup": {**lookup, "fingerprint": _digest(lookup, prefix="route-")},
    }


def _build_route_evidence(
    context: dict[str, Any],
    observation: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Normalize a trusted executor observation and validate its identity."""
    current = now or _now()
    status = _text(observation.get("status") or "unverified").lower()
    observation_time = _parse_datetime(observation.get("observed_at"))
    capabilities = context.get("executor_capabilities")
    if not isinstance(capabilities, dict) or not bool(capabilities.get("path_verification")):
        if status not in {"invalid", "unsupported"} and not (
            status == "unverified" and observation.get("diagnostic_only")
        ):
            status = "unsupported"
            observation = {
                **observation,
                "reason_code": "path_observer_unavailable",
                "reason": "The registered executor does not advertise trusted route observation",
            }
    elif status == "verified":
        if observation_time is None:
            status = "unverified"
            observation = {
                **observation,
                "reason_code": "path_observation_time_missing",
                "reason": "The route observer did not provide an observation timestamp",
            }
        elif observation_time > current:
            status = "invalid"
            observation = {
                **observation,
                "reason_code": "path_observation_time_in_future",
                "reason": "The route observation timestamp is in the future",
            }
        elif current - observation_time > timedelta(seconds=max(60, DEFAULT_CADENCE_SECONDS * 2)):
            status = "unverified"
            observation = {
                **observation,
                "reason_code": "path_observation_stale",
                "reason": "The route observation is older than the accepted freshness window",
            }
    evidence = {
        "evidence_status": status,
        "evidence_source": "trusted_executor",
        "observation_id": _text(observation.get("observation_id")),
        "observed_at": _now_iso(observation_time) if observation_time else _text(observation.get("observed_at")),
        "verified_at": _now_iso(observation_time) if status == "verified" and observation_time else "",
        "expires_at": _now_iso(observation_time + timedelta(seconds=max(60, DEFAULT_CADENCE_SECONDS * 2))) if status == "verified" and observation_time else "",
        "target_ip": _text(observation.get("target_ip")),
        "route_fingerprint": _text(observation.get("route_fingerprint")),
        "egress_interface_id": _text(observation.get("egress_interface_id")),
        "path_direction": _text(observation.get("path_direction")),
        "route_mode": context.get("route_mode") or "default",
        "source_ip": _text(observation.get("source_ip")),
        "source_interface_id": _text(context.get("source_interface_id")),
        "vrf_name": _text(context.get("vrf_name")),
        "link_id": context.get("link_id"),
        "target_id": context.get("target_id"),
        "executor_id": context.get("executor_id"),
        "configuration_version": context.get("configuration_version"),
        "binding_configuration_version": context.get("binding_configuration_version"),
        "context_version": context.get("context_version"),
        "endpoint_id": context.get("endpoint_id"),
        "endpoint_version": context.get("endpoint_version"),
        "measurement_binding_version": context.get("measurement_binding_version"),
        "probe_scope": context.get("probe_scope"),
        "endpoint_side": context.get("endpoint_side"),
        "executor_type": context.get("executor_type"),
        "executor_registry_version": context.get("executor_registry_version"),
    }
    if status == "unverified" and observation.get("diagnostic_only"):
        evidence["evidence_source"] = "local_route_lookup"
        if observation.get("local_route_lookup"):
            evidence["local_route_lookup"] = observation["local_route_lookup"]
    checked = _path_evidence(
        {**context, "route_evidence_json": evidence},
        context_version=str(context.get("context_version") or ""),
        executor_id=str(context.get("executor_id") or ""),
        route_mode=str(context.get("route_mode") or "default"),
        source_ip=str(context.get("source_ip") or ""),
        now=current,
    )
    evidence["evidence_status"] = checked["status"]
    observer_reason_code = _text(observation.get("reason_code"))
    observer_reason = _text(observation.get("reason"))
    if checked["status"] in {"unsupported", "unverified", "invalid"} and observer_reason_code and status != "verified":
        evidence["reason_code"] = observer_reason_code
        evidence["reason"] = observer_reason or checked["reason"]
    else:
        evidence["reason_code"] = checked["reason_code"]
        evidence["reason"] = checked["reason"]
    evidence["evidence_version"] = checked["evidence_version"]
    return evidence


def refresh_probe_binding_evidence(
    binding_id: str,
    *,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | None = None,
    path_observer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Refresh path evidence through a server-owned observer, never request data."""
    _require_postgres()
    conn = get_db_connection()
    try:
        row = conn.execute(
            """SELECT b.link_id, b.binding_configuration_version, l.tenant_id, l.site_id
                 FROM wan_probe_bindings b JOIN wan_links l ON l.id = b.link_id
                WHERE b.id = ?""",
            (binding_id,),
        ).fetchone()
        if not row:
            return None
        binding = dict(row)
        effective_tenant = _text(binding.get("tenant_id")) or "tenant-default"
        if tenant_id and effective_tenant != tenant_id:
            return None
        if site_ids is not None and str(binding.get("site_id") or "") not in {str(value) for value in site_ids}:
            return None
        contexts = _load_contexts(conn, link_id=str(binding["link_id"]), tenant_id=effective_tenant)
        context = next((item for item in contexts if str(item.get("binding_id")) == binding_id), None)
        if not context:
            evidence = {
                "evidence_status": "unverified",
                "reason_code": "probe_context_unavailable",
                "reason": "The binding is disabled or has no current supported probe context",
                "binding_id": binding_id,
            }
        else:
            observer = path_observer or _platform_path_observer
            capabilities = context.get("executor_capabilities")
            path_status = _text(context.get("path_status"))
            path_reason_code = _text(context.get("path_reason_code"))
            invalid_context = path_status == "invalid" and not path_reason_code.startswith("path_evidence_")
            unsupported_context = path_status == "unsupported" and path_reason_code != "path_capability_unsupported"
            if invalid_context or unsupported_context:
                observation = {
                    "status": path_status,
                    "reason_code": path_reason_code or "probe_context_invalid",
                    "reason": _text(context.get("path_reason")) or "The current probe context cannot verify this route",
                }
            elif context.get("executor_status") != "online" or (
                path_observer is not None and (not isinstance(capabilities, dict) or not capabilities.get("path_verification"))
            ):
                observation = {
                    "status": "unsupported",
                    "reason_code": "path_observer_unavailable",
                    "reason": "The registered executor does not advertise trusted route observation",
                }
            else:
                try:
                    observation = observer(context)
                    if not isinstance(observation, dict):
                        raise TypeError("path observer must return a mapping")
                except Exception as exc:
                    logger.info("WAN route observation failed for binding %s (%s)", binding_id, type(exc).__name__)
                    observation = {
                        "status": "unverified",
                        "reason_code": "path_observation_failed",
                        "reason": "The configured route observer did not return a usable observation",
                    }
            evidence = _build_route_evidence(context, observation)

        now = _now_iso()
        before = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ? FOR UPDATE", (binding_id,)).fetchone()
        if not before:
            return None
        updated = conn.execute(
            """UPDATE wan_probe_bindings
                  SET route_evidence_json = ?::jsonb, evidence_updated_at = ?
                WHERE id = ? AND binding_configuration_version = ?""",
            (
                _json_dump(evidence), now, binding_id,
                int(binding.get("binding_configuration_version") or 1),
            ),
        )
        if getattr(updated, "rowcount", 1) == 0:
            conn.rollback()
            raise ValueError("binding_version_conflict")
        after = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ?", (binding_id,)).fetchone()
        conn.execute(
            """INSERT INTO wan_probe_binding_audit
                   (id, binding_id, action, actor_id, actor_name, before_json, after_json, created_at)
               VALUES (?, ?, 'evidence_refresh', '', 'probe-scheduler', ?, ?, ?)""",
            (
                f"wan-binding-audit-{uuid.uuid4().hex}", binding_id,
                json.dumps(dict(before), default=str), json.dumps(dict(after), default=str), now,
            ),
        )
        conn.commit()
        return {
            "binding_id": binding_id,
            "configuration_version": int(binding.get("binding_configuration_version") or 1),
            "evidence_updated_at": now,
            "route_evidence": evidence,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _coerce_count(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            normalized = value.strip()
            if not normalized.isdecimal():
                return None
            parsed = int(normalized)
        else:
            parsed = int(value)
            if value != parsed:
                return None
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _coerce_packet_loss(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or not 0 <= parsed <= 100:
        return None
    return round(parsed, 2)


def _execute_context(
    context: dict[str, Any],
    *,
    probe_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    started = _now_iso()
    if context.get("tenant_mismatch"):
        return {
            "execution_status": "skipped",
            "success": None,
            "started_at": started,
            "finished_at": _now_iso(),
            "error_type": "TENANT_SCOPE_MISMATCH",
            "error_message": context["path_reason"],
            "result": {},
        }
    if context["path_status"] == "unsupported":
        return {
            "execution_status": "unsupported",
            "success": None,
            "started_at": started,
            "finished_at": _now_iso(),
            "error_type": "PATH_UNSUPPORTED",
            "error_message": context["path_reason"],
            "result": {},
        }
    if context.get("executor_status") in {"offline", "unavailable"}:
        return {
            "execution_status": "skipped",
            "success": None,
            "started_at": started,
            "finished_at": _now_iso(),
            "error_type": "EXECUTOR_UNAVAILABLE",
            "error_message": "The registered probe executor is offline or has a stale heartbeat",
            "result": {},
        }
    capabilities = context.get("executor_capabilities")
    if isinstance(capabilities, dict):
        allowed_route_modes = {str(value).lower() for value in capabilities.get("route_modes", []) if value}
        if context.get("route_mode") != "vrf" and context.get("route_mode") not in allowed_route_modes:
            return {
                "execution_status": "unsupported",
                "success": None,
                "started_at": started,
                "finished_at": _now_iso(),
                "error_type": "ROUTE_MODE_UNSUPPORTED",
                "error_message": "The selected executor does not support this route mode",
                "result": {},
            }
    try:
        runner = probe_runner or outbound_probe_service._probe_target
        # A configured source address is meaningful only for an explicit
        # source-ip route mode.  Keep the configured value in the sample for
        # auditability, but never let it silently alter default-route probes.
        source_ip = context.get("source_ip") if context.get("route_mode") == "source_ip" else None
        source_ip = source_ip or None
        if context.get("route_mode") == "vrf":
            result = runner(context["target"], vrf_name=context["vrf_name"], tenant_id=context["tenant_id"])
        elif source_ip:
            result = runner(context["target"], source_ip=source_ip)
        else:
            # Preserve the legacy callable contract for default-route targets.
            result = runner(context["target"])
        if not isinstance(result, dict):
            raise TypeError("probe runner must return a mapping")
        if result.get("success") is None and result.get("error_type"):
            return {
                "execution_status": "unsupported" if result.get("unsupported") or result["error_type"] == "SOURCE_BIND_UNSUPPORTED" else "internal_error",
                "success": None,
                "started_at": started,
                "finished_at": _now_iso(),
                "error_type": _text(result["error_type"]),
                "error_message": _text(result.get("error_message")),
                "result": result,
            }
        if source_ip and not _source_ip_matches(source_ip, result.get("source_ip_used")):
            return {
                "execution_status": "unsupported",
                "success": None,
                "started_at": started,
                "finished_at": _now_iso(),
                "error_type": "SOURCE_BINDING_UNCONFIRMED",
                "error_message": "Probe result did not confirm the configured source address",
                "result": result,
            }
        if result.get("unsupported") or result.get("error_type") == "SOURCE_BIND_UNSUPPORTED":
            return {
                "execution_status": "unsupported",
                "success": None,
                "started_at": started,
                "finished_at": _now_iso(),
                "error_type": _text(result.get("error_type") or "PATH_UNSUPPORTED"),
                "error_message": _text(result.get("error_message") or "Probe path execution is unsupported"),
                "result": result,
            }
        if not isinstance(result.get("success"), bool):
            return {
                "execution_status": "internal_error",
                "success": None,
                "started_at": started,
                "finished_at": _now_iso(),
                "error_type": "PROBE_RESULT_INCOMPLETE",
                "error_message": "Probe executor did not return an explicit boolean success value",
                "result": result,
            }
        return {
            "execution_status": "completed",
            "success": result["success"],
            "started_at": started,
            "finished_at": _now_iso(),
            "error_type": _text(result.get("error_type")),
            "error_message": _text(result.get("error_message")),
            "result": result,
        }
    except Exception as exc:
        return {
            "execution_status": "internal_error",
            "success": None,
            "started_at": started,
            "finished_at": _now_iso(),
            "error_type": "INTERNAL_PROBE_ERROR",
            "error_message": type(exc).__name__,
            "result": {},
        }


def _sample_record(context: dict[str, Any], execution: dict[str, Any], scheduled_at: datetime) -> dict[str, Any]:
    result = execution.get("result") or {}
    sent_raw = result.get("sent_count", result.get("packets_sent"))
    received_raw = result.get("received_count", result.get("packets_received"))
    counts_present = sent_raw not in (None, "") or received_raw not in (None, "")
    sent = _coerce_count(sent_raw)
    received = _coerce_count(received_raw)
    packet_loss = _coerce_packet_loss(result.get("packet_loss_percent"))
    packet_loss_source = _text(result.get("packet_loss_source") or "unknown")
    packet_loss_quality = _text(result.get("packet_loss_quality") or "unknown")
    target_protocol = _canonical_probe_protocol(context["target"].get("probe_type"))
    valid_counts = sent is not None and received is not None and sent > 0 and received <= sent
    if target_protocol != "ICMP_PING":
        sent = received = packet_loss = None
        packet_loss_source = "unknown"
        packet_loss_quality = "unknown"
    elif valid_counts:
        packet_loss = round((sent - received) / sent * 100, 2)
        packet_loss_source = "packet_counts"
        packet_loss_quality = "measured"
    elif counts_present or packet_loss_source == "packet_counts" or packet_loss_quality == "measured":
        sent = received = packet_loss = None
        packet_loss_source = "invalid_counts"
        packet_loss_quality = "invalid"
    elif packet_loss_quality == "invalid" or packet_loss_source.startswith("invalid"):
        sent = received = packet_loss = None
        packet_loss_source = packet_loss_source if packet_loss_source.startswith("invalid") else "invalid_percentage"
        packet_loss_quality = "invalid"
    elif result.get("packet_loss_percent") not in (None, "") and packet_loss is None:
        packet_loss_source = "invalid_percentage"
        packet_loss_quality = "invalid"
    elif packet_loss is not None:
        packet_loss_source = "summary_percentage"
        packet_loss_quality = "unweighted_legacy"
    else:
        sent = received = None
        packet_loss = None
        packet_loss_source = "unknown"
        packet_loss_quality = "unknown"
    success = execution.get("success") if execution.get("execution_status") == "completed" else None
    source_binding_mismatch = False
    if context.get("route_mode") == "source_ip":
        source_binding_mismatch = not _source_ip_matches(context.get("source_ip"), result.get("source_ip_used"))
    path_status = "invalid" if source_binding_mismatch else context["path_status"]
    path_evidence = _json_object(context.get("path_evidence"))
    resolved_ip = _text(result.get("resolved_ip"))
    evidence_target_ip = _text(path_evidence.get("target_ip"))
    target_resolution_mismatch = bool(
        path_status == "verified" and (not resolved_ip or evidence_target_ip != resolved_ip)
    )
    if target_resolution_mismatch:
        path_status = "invalid"
    forward_only = _text(path_evidence.get("path_direction")).lower() == "forward_only"
    sla_eligible = bool(
        _probe_purpose(context.get("purpose")) == "availability"
        and
        path_status == "verified"
        and execution.get("execution_status") == "completed"
        and isinstance(success, bool)
        and not source_binding_mismatch
        and not forward_only
    )
    target_address_family = "unknown"
    if resolved_ip:
        try:
            target_address_family = "ipv6" if ipaddress.ip_address(resolved_ip).version == 6 else "ipv4"
        except ValueError:
            target_address_family = "invalid"
    sample_id = _digest(
        {"context_id": context["context_id"], "scheduled_at": _now_iso(scheduled_at)},
        prefix="wanprobe-",
    )
    return {
        "id": sample_id,
        "tenant_id": context["tenant_id"],
        "link_id": context["link_id"],
        "target_id": context["target_id"],
        "purpose": _probe_purpose(context.get("purpose")),
        "context_id": context["context_id"],
        "context_version": context["context_version"],
        "configuration_version": context["configuration_version"],
        "binding_configuration_version": context.get("binding_configuration_version", 1),
        "policy_version": context["policy_version"],
        "executor_id": context["executor_id"],
        "executor_type": context.get("executor_type", "platform"),
        "executor_registry_version": context.get("executor_registry_version", "1"),
        "endpoint_id": context.get("endpoint_id", ""),
        "endpoint_version": context.get("endpoint_version", 1),
        "measurement_binding_version": context.get("measurement_binding_version", 1),
        "endpoint_side": context.get("endpoint_side", "A"),
        "probe_scope": context.get("probe_scope", "access_segment"),
        "source_interface_id": context.get("source_interface_id", ""),
        "vrf_name": context.get("vrf_name", ""),
        "target_address_family": target_address_family,
        "protocol": _text(context["target"].get("probe_type") or "TCP_CONNECT").upper(),
        "route_mode": context["route_mode"],
        "source_ip": context["source_ip"],
        "path_status": path_status,
        "evidence_version": context["evidence_version"],
        "path_evidence": path_evidence,
        "target_name": context["target_name"],
        "target_host": context["target_host"],
        "scheduled_at": _now_iso(scheduled_at),
        "started_at": execution.get("started_at"),
        "finished_at": execution.get("finished_at"),
        "execution_status": execution.get("execution_status") or "internal_error",
        "success": success,
        "sla_eligible": sla_eligible,
        "latency_ms": result.get("latency_ms"),
        "sent_count": sent,
        "received_count": received,
        "packet_loss_percent": packet_loss,
        "rtt_jitter_ms": result.get("rtt_jitter_ms"),
        "error_type": _text(
            "SOURCE_BINDING_UNCONFIRMED"
            if source_binding_mismatch
            else "TARGET_ROUTE_MISMATCH"
            if target_resolution_mismatch
            else execution.get("error_type") or result.get("error_type")
        ),
        "error_message": _text(
            "Probe result did not confirm the configured source address"
            if source_binding_mismatch
            else "Probe resolved target did not match the trusted route observation"
            if target_resolution_mismatch
            else execution.get("error_message") or result.get("error_message")
        ),
        "resolved_ip": resolved_ip,
        "packet_loss_source": packet_loss_source,
        "packet_loss_quality": packet_loss_quality,
        "result_json": result,
    }


def _persist_sample(conn, sample: dict[str, Any]) -> None:
    values = dict(sample)
    values["path_evidence"] = _json_dump(values.get("path_evidence") or {})
    values["result_json"] = _json_dump(values.get("result_json") or {})
    columns = list(values)
    placeholders = ", ".join(
        "?::jsonb" if column in {"path_evidence", "result_json"} else "?"
        for column in columns
    )
    updates = ", ".join(
        f"{column} = EXCLUDED.{column}"
        for column in columns
        if column not in {"id", "tenant_id", "link_id", "context_id", "scheduled_at"}
    )
    conn.execute(
        f"""INSERT INTO wan_line_probe_samples ({', '.join(columns)})
             VALUES ({placeholders})
             ON CONFLICT (context_id, scheduled_at) DO UPDATE SET {updates}""",
        tuple(values[column] for column in columns),
    )


def _slot_for_contexts(
    contexts: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    *,
    slot_start: datetime,
) -> dict[str, Any]:
    # Quality and application probes remain durable evidence, but cannot
    # change the availability denominator or slot status.
    contexts = [item for item in contexts if _probe_purpose(item.get("purpose")) == "availability"]
    samples = [item for item in samples if _probe_purpose(item.get("purpose")) == "availability"]
    if not contexts:
        raise ValueError("availability slot requires at least one availability probe context")
    first = contexts[0]
    policy = dict(DEFAULT_SLA_POLICY)
    policy.update(first.get("policy") or {})
    rule = _text(policy.get("availability_rule") or "any_success").lower()
    if rule not in {"any_success", "all_success"}:
        rule = "any_success"
    sample_by_context = {str(item["context_id"]): item for item in samples}
    expected = len(contexts)
    verified = [
        item for item in samples
        if item.get("path_status") == "verified" and item.get("sla_eligible") is True
    ]
    executable = [
        item for item in verified
        if item.get("execution_status") == "completed" and isinstance(item.get("success"), bool)
    ]
    status = "unknown"
    reason_code = "path_evidence_unavailable"
    reason = "At least one configured context lacks fresh verifiable path evidence"
    if len(verified) == expected and len(executable) == expected:
        successes = [bool(item.get("success")) for item in executable]
        if (rule == "all_success" and all(successes)) or (rule == "any_success" and any(successes)):
            status = "up"
            reason_code = "required_probe_success"
            reason = "All required contexts produced valid evidence and the availability rule passed"
        elif all(not value for value in successes):
            status = "down"
            reason_code = "required_probe_failure"
            reason = "All required contexts produced valid evidence and failed"
        else:
            status = "unknown"
            reason_code = "availability_rule_not_satisfied"
            reason = "Context results do not satisfy the configured availability rule"
    elif len(verified) == expected:
        reason_code = "probe_execution_incomplete"
        reason = "Path evidence is valid but one or more contexts did not complete"
    elif any(item.get("path_status") == "verified" and item.get("sla_eligible") is not True for item in samples):
        reason_code = "path_evidence_not_sla_eligible"
        reason = "The observation does not prove the configured availability path"
    elif any(item.get("path_status") == "unsupported" for item in samples):
        reason_code = "path_evidence_unsupported"
        reason = "The configured executor cannot verify at least one circuit path"
    elif any(item.get("path_status") == "invalid" for item in samples):
        reason_code = "path_evidence_invalid"
        reason = "At least one path evidence record is stale or mismatched"
    if not first.get("policy_version"):
        status = "unknown"
        reason_code = "policy_not_configured"
        reason = "No versioned SLA policy is configured for this circuit"

    sent = sum(int(item.get("sent_count") or 0) for item in samples)
    received = sum(int(item.get("received_count") or 0) for item in samples)
    coverage = round(len(executable) / expected * 100, 2) if expected else 0.0
    evidence_refs = [
        {
            "sample_id": item["id"],
            "context_id": item["context_id"],
            "path_status": item["path_status"],
            "evidence_version": item.get("evidence_version") or "",
        }
        for item in samples
    ]
    return {
        "id": _digest(
            {
                "link_id": first["link_id"],
                "slot_start": _now_iso(slot_start),
                "configuration_version": first["configuration_version"],
                "policy_version": first["policy_version"],
            },
            prefix="wanslot-",
        ),
        "tenant_id": first["tenant_id"],
        "link_id": first["link_id"],
        "slot_start": _now_iso(slot_start),
        "slot_end": _now_iso(slot_start + timedelta(seconds=DEFAULT_CADENCE_SECONDS)),
        "configuration_version": first["configuration_version"],
        "policy_version": first["policy_version"],
        "context_ids": [item["context_id"] for item in contexts],
        "context_versions": [item["context_version"] for item in contexts],
        "status": status,
        "reason_code": reason_code,
        "reason": reason,
        "evidence_refs": evidence_refs,
        "sample_count": len(samples),
        "eligible_sample_count": len(executable),
        "sent_count": sent,
        "received_count": received,
        "coverage_percent": coverage,
        "algorithm_version": SLA_ALGORITHM_VERSION,
        "policy": policy,
        "sample_by_context": sample_by_context,
    }


def _persist_slot(conn, slot: dict[str, Any]) -> None:
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO wan_line_quality_slots (
            id, tenant_id, link_id, slot_start, slot_end, configuration_version,
            policy_version, context_ids, context_versions, status, reason_code,
            reason, evidence_refs, sample_count, eligible_sample_count,
            sent_count, received_count, coverage_percent, created_at, updated_at,
            algorithm_version
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?, ?, ?, ?::jsonb,
                  ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (link_id, slot_start, configuration_version, policy_version, algorithm_version)
        DO UPDATE SET
            id = EXCLUDED.id,
            tenant_id = EXCLUDED.tenant_id,
            slot_end = EXCLUDED.slot_end,
            context_ids = EXCLUDED.context_ids,
            context_versions = EXCLUDED.context_versions,
            status = EXCLUDED.status,
            reason_code = EXCLUDED.reason_code,
            reason = EXCLUDED.reason,
            evidence_refs = EXCLUDED.evidence_refs,
            sample_count = EXCLUDED.sample_count,
            eligible_sample_count = EXCLUDED.eligible_sample_count,
            sent_count = EXCLUDED.sent_count,
            received_count = EXCLUDED.received_count,
            coverage_percent = EXCLUDED.coverage_percent,
            updated_at = EXCLUDED.updated_at
        """,
        (
            slot["id"], slot["tenant_id"], slot["link_id"], slot["slot_start"], slot["slot_end"],
            slot["configuration_version"], slot["policy_version"], _json_dump(slot["context_ids"]),
            _json_dump(slot["context_versions"]), slot["status"], slot["reason_code"], slot["reason"],
            _json_dump(slot["evidence_refs"]), slot["sample_count"], slot["eligible_sample_count"],
            slot["sent_count"], slot["received_count"], slot["coverage_percent"], now, now,
            slot["algorithm_version"],
        ),
    )


def _live_probe_status(
    contexts: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    *,
    purpose: str,
) -> tuple[str, str, bool]:
    """Return a fail-closed live signal from fresh, version-matched probe rows."""
    selected = [item for item in contexts if _probe_purpose(item.get("purpose")) == purpose]
    if not selected:
        return "unknown", "probe_not_configured", False
    by_context = {str(item.get("context_id") or ""): item for item in samples}
    results: list[bool] = []
    for context in selected:
        sample = by_context.get(str(context.get("context_id") or ""))
        if not sample:
            return "unknown", "probe_sample_missing", False
        if sample.get("path_status") != "verified":
            path_status = _text(sample.get("path_status") or "unverified")
            return "unknown", f"path_evidence_{path_status}", False
        if purpose == "availability" and sample.get("sla_eligible") is not True:
            return "unknown", "path_evidence_not_sla_eligible", False
        if sample.get("execution_status") != "completed" or not isinstance(sample.get("success"), bool):
            return "unknown", "probe_execution_incomplete", False
        results.append(bool(sample["success"]))

    if not results:
        return "unknown", "probe_sample_missing", False
    if purpose == "application":
        return ("up", "application_probe_success", False) if all(results) else ("down", "application_probe_failure", False)

    policy = _json_object(selected[0].get("policy"))
    rule = _text(policy.get("availability_rule") or "any_success").lower()
    if rule not in {"any_success", "all_success"}:
        rule = "any_success"
    mixed = any(results) and not all(results)
    if rule == "all_success":
        if all(results):
            return "up", "availability_probe_success", False
        if not any(results):
            return "down", "availability_probe_failure", False
        return "unknown", "availability_rule_not_satisfied", False
    if any(results):
        return "up", "availability_probe_success", mixed
    return "down", "availability_probe_failure", False


def _persist_application_probe_status(
    conn,
    *,
    link_id: str,
    application_status: str,
    evaluated_at: str,
) -> None:
    """Persist application reachability without overriding IF-MIB link health."""
    conn.execute(
        """INSERT INTO wan_link_current_status
               (link_id, application_status, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(link_id) DO UPDATE SET
               application_status = excluded.application_status,
               updated_at = excluded.updated_at""",
        (link_id, application_status, evaluated_at),
    )


def _reset_application_status_without_probe_contexts(
    conn,
    *,
    evaluated_at: str,
    link_id: str = "",
    tenant_id: str = "",
) -> None:
    conn.execute(
        """UPDATE wan_link_current_status AS cs
              SET application_status = 'unknown', updated_at = ?
            WHERE (? = '' OR cs.link_id = ?)
              AND EXISTS (
                  SELECT 1 FROM wan_links l
                   WHERE l.id = cs.link_id
                     AND (? = '' OR l.tenant_id = ?)
              )
              AND NOT EXISTS (
                  SELECT 1
                    FROM wan_probe_bindings b
                    JOIN wan_links l ON l.id = b.link_id
                    JOIN outbound_probe_targets t ON t.id = b.target_id
                   WHERE b.link_id = cs.link_id
                     AND b.enabled IS TRUE AND b.purpose = 'application'
                     AND l.enabled IS TRUE AND (t.enabled IS TRUE OR t.is_active IS TRUE)
                     AND (? = '' OR l.tenant_id = ?)
              )""",
        (evaluated_at, link_id, link_id, tenant_id, tenant_id, tenant_id, tenant_id),
    )


def _window_bounds(window: str, now: datetime | None = None) -> tuple[str, datetime, datetime]:
    # A slot is eligible only after its 60-second interval has completed.  A
    # rounded end also keeps repeated snapshot reads idempotent within a slot.
    current = _slot_start((now or _now()).astimezone(timezone.utc))
    key = _text(window or "24h").lower()
    if key in {"month", "current_month", "mtd"}:
        start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return key, start, current
    if key.endswith("d"):
        try:
            amount = max(1, min(366, int(key[:-1])))
        except ValueError:
            amount = 1
        return key, current - timedelta(days=amount), current
    if key.endswith("h"):
        try:
            amount = max(1, min(24 * 366, int(key[:-1])))
        except ValueError:
            amount = 24
        return key, current - timedelta(hours=amount), current
    return "24h", current - timedelta(hours=24), current


def _first_completed_slot(value: datetime) -> datetime:
    """Round an activation time up so partial activation minutes are excluded."""

    rounded = _slot_start(value)
    return rounded if rounded >= value else rounded + timedelta(seconds=DEFAULT_CADENCE_SECONDS)


def _effective_sla_start(conn, link: dict[str, Any], policy_row: dict[str, Any], start: datetime) -> datetime:
    """Return the first minute for which this link/policy could be measured."""

    candidates = [start]
    for value in (link.get("created_at"), policy_row.get("updated_at")):
        parsed = _parse_datetime(value)
        if parsed is not None:
            candidates.append(parsed.astimezone(timezone.utc))
    policy_version = int(policy_row.get("policy_version") or 0)
    if policy_version:
        history_row = conn.execute(
            """
            SELECT created_at FROM wan_link_sla_policy_history
             WHERE link_id = ? AND policy_version = ?
             ORDER BY created_at ASC LIMIT 1
            """,
            (link.get("id"), policy_version),
        ).fetchone()
        if history_row:
            parsed = _parse_datetime(history_row[0])
            if parsed is not None:
                candidates.append(parsed.astimezone(timezone.utc))
    return _first_completed_slot(max(candidates))


def _maintenance_intervals(
    conn,
    link: dict[str, Any],
    *,
    start: datetime,
    end: datetime,
) -> list[tuple[datetime, datetime]]:
    """Expand matching one-time and recurring maintenance into UTC intervals."""
    if end <= start:
        return []
    link_id = _text(link.get("id"))
    site_id = _text(link.get("site_id"))
    device_id = _text(link.get("device_id"))
    group_ids = {
        str(row[0]) for row in conn.execute(
            "SELECT group_id FROM wan_link_group_members WHERE link_id = ?",
            (link_id,),
        ).fetchall()
    }
    rows = conn.execute(
        "SELECT * FROM wan_maintenance_windows WHERE enabled = TRUE AND deleted_at IS NULL"
    ).fetchall()
    result: list[tuple[datetime, datetime]] = []
    for raw_row in rows:
        window = dict(raw_row)
        scopes = [
            ("link", _text(window.get("link_id"))),
            ("site", _text(window.get("site_id"))),
            ("device", _text(window.get("device_id"))),
            ("group", _text(window.get("link_group_id"))),
        ]
        configured_scopes = [(kind, value) for kind, value in scopes if value]
        matches = any(
            (kind == "link" and value == link_id)
            or (kind == "site" and value == site_id)
            or (kind == "device" and value == device_id)
            or (kind == "group" and value in group_ids)
            for kind, value in configured_scopes
        )
        if configured_scopes and not matches:
            continue
        window_start = _parse_datetime(window.get("starts_at"))
        window_end = _parse_datetime(window.get("ends_at"))
        if window_start is None or window_end is None or window_end <= window_start:
            continue
        recurrence = _text(window.get("recurrence") or "once").lower()
        if recurrence == "once":
            intervals = [(window_start, window_end)]
        else:
            try:
                local_zone = ZoneInfo(_text(window.get("timezone") or "UTC"))
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                continue
            local_start = window_start.astimezone(local_zone)
            local_end = end.astimezone(local_zone)
            duration = window_end - window_start
            lookback = max(1, int(duration.total_seconds() // 86400) + 1)
            day = max(local_start.date(), (start.astimezone(local_zone) - timedelta(days=lookback)).date())
            intervals = []
            if recurrence in {"daily", "weekly"}:
                while day <= local_end.date():
                    days_from_start = (day - local_start.date()).days
                    is_occurrence = recurrence == "daily" or days_from_start % 7 == 0
                    if days_from_start >= 0 and is_occurrence:
                        occurrence = datetime.combine(day, local_start.timetz())
                        intervals.append((occurrence.astimezone(timezone.utc), occurrence.astimezone(timezone.utc) + duration))
                    day += timedelta(days=1)
            elif recurrence == "monthly":
                month = max(local_start.year * 12 + local_start.month - 1, day.year * 12 + day.month - 1)
                last_month = local_end.year * 12 + local_end.month - 1
                while month <= last_month:
                    year, month0 = divmod(month, 12)
                    month_number = month0 + 1
                    occurrence_day = min(local_start.day, monthrange(year, month_number)[1])
                    occurrence = local_start.replace(year=year, month=month_number, day=occurrence_day)
                    if occurrence >= local_start:
                        intervals.append((occurrence.astimezone(timezone.utc), occurrence.astimezone(timezone.utc) + duration))
                    month += 1
            else:
                continue
        for interval_start, interval_end in intervals:
            clipped_start = max(start, interval_start.astimezone(timezone.utc))
            clipped_end = min(end, interval_end.astimezone(timezone.utc))
            if clipped_end > clipped_start:
                result.append((clipped_start, clipped_end))

    merged: list[tuple[datetime, datetime]] = []
    for interval_start, interval_end in sorted(result):
        if not merged or interval_start > merged[-1][1]:
            merged.append((interval_start, interval_end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], interval_end))
    return merged


def _eligible_slot_seconds(
    slot_start: datetime,
    slot_end: datetime,
    excluded: list[tuple[datetime, datetime]],
) -> int:
    slot_seconds = max(0.0, (slot_end - slot_start).total_seconds())
    excluded_seconds = sum(
        max(0.0, (min(slot_end, interval_end) - max(slot_start, interval_start)).total_seconds())
        for interval_start, interval_end in excluded
    )
    return max(0, int(round(slot_seconds - excluded_seconds)))


def _calculate_sla(conn, link_id: str, *, tenant_id: str | None, window: str, now: datetime | None = None) -> dict[str, Any]:
    window_key, start, end = _window_bounds(window, now)
    link = conn.execute("SELECT id, tenant_id, configuration_version, created_at, site_id, device_id FROM wan_links WHERE id = ?", (link_id,)).fetchone()
    link_item = dict(link) if link else {}
    if not link_item or (tenant_id and _text(link_item.get("tenant_id")) != _text(tenant_id)):
        return None  # type: ignore[return-value]
    policy_row = conn.execute(
        "SELECT policy_version, policy_json, updated_at FROM wan_link_sla_policies WHERE link_id = ?",
        (link_id,),
    ).fetchone()
    policy_item = dict(policy_row) if policy_row else {}
    policy = _json_object(policy_item.get("policy_json"))
    policy_version = int(policy_item.get("policy_version") or 0)
    effective_start = _effective_sla_start(conn, link_item, policy_item, start) if policy_version else end
    maintenance_intervals = (
        _maintenance_intervals(conn, link_item, start=effective_start, end=end)
        if policy_version and bool(policy.get("maintenance_excluded", False)) and effective_start < end
        else []
    )
    slots = [
        dict(row)
        for row in conn.execute(
            """
            SELECT * FROM wan_line_quality_slots
             WHERE link_id = ? AND slot_start >= ? AND slot_start < ?
             ORDER BY slot_start
            """,
            (link_id, _now_iso(effective_start), _now_iso(end)),
        ).fetchall()
    ]
    # Configuration/policy changes can produce two rows for one timestamp.
    # Count each completed time slot once while retaining all observed version
    # pairs for the mixed-version decision below.
    slots_by_start: dict[str, dict[str, Any]] = {}
    for slot in slots:
        slot_key = _now_iso(_parse_datetime(slot.get("slot_start")) or effective_start)
        previous = slots_by_start.get(slot_key)
        current_updated = _parse_datetime(slot.get("updated_at")) or effective_start
        previous_updated = _parse_datetime(previous.get("updated_at")) if previous else None
        if previous is None or current_updated >= (previous_updated or effective_start):
            slots_by_start[slot_key] = slot
    stats = {"up": 0, "down": 0, "unknown": 0, "up_seconds": 0, "down_seconds": 0, "unknown_seconds": 0}
    evidence_refs: list[Any] = []
    versions: set[tuple[int, int]] = set()
    eligible_slot_count = 0
    observed_slots = 0
    missing_slot_count = 0
    fully_excluded_slot_count = 0
    cursor = effective_start
    while cursor + timedelta(seconds=DEFAULT_CADENCE_SECONDS) <= end:
        slot_end = cursor + timedelta(seconds=DEFAULT_CADENCE_SECONDS)
        eligible_seconds = _eligible_slot_seconds(cursor, slot_end, maintenance_intervals)
        slot_key = _now_iso(cursor)
        slot = slots_by_start.get(slot_key)
        if eligible_seconds <= 0:
            fully_excluded_slot_count += 1
            cursor = slot_end
            continue
        eligible_slot_count += 1
        if slot is None:
            missing_slot_count += 1
            stats["unknown"] += 1
            stats["unknown_seconds"] += eligible_seconds
            cursor = slot_end
            continue
        observed_slots += 1
        status = _text(slot.get("status")) if _text(slot.get("status")) in {"up", "down", "unknown"} else "unknown"
        stats[status] += 1
        stats[f"{status}_seconds"] += eligible_seconds
        evidence_refs.extend(_json_list(slot.get("evidence_refs")))
        versions.add((int(slot.get("configuration_version") or 1), int(slot.get("policy_version") or 0)))
        cursor = slot_end
    eligible_seconds = stats["up_seconds"] + stats["down_seconds"] + stats["unknown_seconds"]
    total_window_seconds = max(0, int((end - effective_start).total_seconds()))
    maintenance_excluded_seconds = max(0, total_window_seconds - eligible_seconds)
    observed_denominator = stats["up_seconds"] + stats["down_seconds"]
    observed = round(stats["up_seconds"] / observed_denominator * 100, 6) if observed_denominator else None
    lower = round(stats["up_seconds"] / eligible_seconds * 100, 6) if eligible_seconds else None
    upper = round((stats["up_seconds"] + stats["unknown_seconds"]) / eligible_seconds * 100, 6) if eligible_seconds else None
    coverage = round(observed_denominator / eligible_seconds * 100, 6) if eligible_seconds else None

    target = float(policy.get("availability_target_pct", DEFAULT_SLA_POLICY["availability_target_pct"]) or 0)
    minimum_coverage = float(policy.get("minimum_coverage_pct", DEFAULT_SLA_POLICY["minimum_coverage_pct"]) or 0)
    if not policy_version:
        status = "insufficient_data"
        reason_code = "policy_not_configured"
        reason = "No versioned SLA policy is configured for this circuit"
    elif eligible_slot_count <= 0:
        status = "not_applicable"
        reason_code = "maintenance_excluded_period" if maintenance_excluded_seconds > 0 else "no_completed_slots"
        reason = "The requested period is fully excluded by maintenance policy" if maintenance_excluded_seconds > 0 else "No completed quality slots are available in the requested window"
    elif not observed_slots:
        status = "insufficient_data"
        reason_code = "no_completed_slots"
        reason = "The active link and SLA policy have no completed quality measurements in the requested window"
    elif upper is not None and upper < target:
        status = "breached"
        reason_code = "availability_upper_below_target"
        reason = "Even the optimistic availability bound is below the configured target"
    elif stats["unknown_seconds"] > 0:
        # Unknown intervals prevent a trusted met conclusion, but a sufficiently
        # low optimistic bound still proves a breach.
        status = "insufficient_data"
        reason_code = "coverage_or_unknown_slots"
        reason = "Unknown slots or missing intervals prevent a trusted SLA conclusion"
    elif coverage is not None and coverage >= minimum_coverage and lower is not None and lower >= target:
        status = "met"
        reason_code = "availability_lower_meets_target"
        reason = "Coverage and the conservative availability bound meet the configured target"
    else:
        status = "insufficient_data"
        reason_code = "coverage_or_unknown_slots"
        reason = "Unknown slots or insufficient coverage prevent a trusted SLA conclusion"
    if observed_slots and stats["up"] + stats["down"] == 0:
        status = "insufficient_data"
        reason_code = "path_evidence_unavailable"
        reason = "All completed slots are unknown because path evidence is unavailable or invalid"

    verified_sample_rows = conn.execute(
        """
        SELECT scheduled_at FROM wan_line_probe_samples
         WHERE link_id = ? AND scheduled_at >= ? AND scheduled_at < ?
           AND purpose = 'availability'
           AND path_status = 'verified' AND sla_eligible IS TRUE
        """,
        (link_id, _now_iso(effective_start), _now_iso(end)),
    ).fetchall()
    verified_sample_count = 0
    for row in verified_sample_rows:
        sample_at = _parse_datetime(row[0])
        if sample_at is None:
            continue
        sample_slot = sample_at.replace(second=(sample_at.second // DEFAULT_CADENCE_SECONDS) * DEFAULT_CADENCE_SECONDS, microsecond=0)
        if _eligible_slot_seconds(sample_slot, sample_slot + timedelta(seconds=DEFAULT_CADENCE_SECONDS), maintenance_intervals) > 0:
            verified_sample_count += 1
    configuration_versions = sorted({version[0] for version in versions})
    policy_versions = sorted({version[1] for version in versions})
    result = {
        "link_id": link_id,
        "tenant_id": _text(link_item.get("tenant_id")) or "tenant-default",
        "window": window_key,
        "window_start": _now_iso(start),
        "window_end": _now_iso(end),
        "status": status,
        "reason_code": reason_code,
        "reason": reason,
        "observed": observed,
        "lower": lower,
        "upper": upper,
        "observed_availability": observed,
        "lower_bound": lower,
        "upper_bound": upper,
        "availability": {"value": observed, "lower_bound": lower, "upper_bound": upper},
        "coverage": coverage,
        "coverage_percent": coverage,
        "slots": eligible_slot_count,
        "slot_stats": {
            **stats,
            "eligible_seconds": eligible_seconds,
            "observed_seconds": observed_denominator,
            "observed_slots": observed_slots,
            "expected_slots": eligible_slot_count,
            "missing_slots": missing_slot_count,
            "fully_excluded_slots": fully_excluded_slot_count,
            "maintenance_excluded_seconds": maintenance_excluded_seconds,
            "maintenance_exclusion_count": len(maintenance_intervals),
            "effective_start": _now_iso(effective_start) if policy_version else None,
        },
        "policy_version": policy_version or None,
        "configuration_version": int(link_item.get("configuration_version") or 1),
        "configuration_versions": configuration_versions,
        "policy_versions": policy_versions,
        "policy": policy or None,
        "evidence": {
            "source": "wan_line_probe_samples",
            "path_proven": bool(verified_sample_count and stats["unknown_seconds"] == 0),
            "verified_sample_count": verified_sample_count,
            "evidence_refs": evidence_refs[:500],
            "version_segments": [
                {"configuration_version": config, "policy_version": policy_v}
                for config, policy_v in sorted(versions)
            ],
        },
        "version_segments": [
            {"configuration_version": config, "policy_version": policy_v}
            for config, policy_v in sorted(versions)
        ],
    }
    if len(versions) > 1 and status in {"met", "breached"}:
        result["status"] = "insufficient_data"
        result["reason_code"] = "mixed_configuration_or_policy_versions"
        result["reason"] = "The requested window contains multiple configuration or policy versions"
    current_configuration_version = int(link_item.get("configuration_version") or 1)
    if slots and (
        (configuration_versions and current_configuration_version not in configuration_versions)
        or (policy_versions and policy_version and policy_version not in policy_versions)
    ):
        result["status"] = "insufficient_data"
        result["reason_code"] = "current_version_not_observed"
        result["reason"] = "The requested window does not contain samples for the current configuration or policy version"
    return result


def _persist_sla_snapshot(conn, result: dict[str, Any]) -> None:
    configuration_version = int(result.get("configuration_version") or 1)
    policy_version = int(result.get("policy_version") or 0)
    snapshot_id = _digest(
        {
            "link_id": result["link_id"],
            "window": result["window"],
            "window_start": result["window_start"],
            "window_end": result["window_end"],
            "configuration_version": configuration_version,
            "policy_version": policy_version,
        },
        prefix="wansla-",
    )
    stats = result.get("slot_stats") or {}
    evidence = result.get("evidence") or {}
    conn.execute(
        """
        INSERT INTO wan_line_sla_snapshots (
            id, tenant_id, link_id, window_key, window_start, window_end,
            configuration_version, policy_version, algorithm_version, status,
            reason_code, reason, observed_availability, lower_bound, upper_bound,
            coverage_percent, eligible_seconds, up_seconds, down_seconds,
            unknown_seconds, slot_count, up_slot_count, down_slot_count,
            unknown_slot_count, slot_stats, evidence, revision, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, 1, ?, ?)
        ON CONFLICT (link_id, window_key, window_start, window_end, configuration_version, policy_version, algorithm_version)
        DO UPDATE SET
            tenant_id = EXCLUDED.tenant_id,
            status = EXCLUDED.status,
            reason_code = EXCLUDED.reason_code,
            reason = EXCLUDED.reason,
            observed_availability = EXCLUDED.observed_availability,
            lower_bound = EXCLUDED.lower_bound,
            upper_bound = EXCLUDED.upper_bound,
            coverage_percent = EXCLUDED.coverage_percent,
            eligible_seconds = EXCLUDED.eligible_seconds,
            up_seconds = EXCLUDED.up_seconds,
            down_seconds = EXCLUDED.down_seconds,
            unknown_seconds = EXCLUDED.unknown_seconds,
            slot_count = EXCLUDED.slot_count,
            up_slot_count = EXCLUDED.up_slot_count,
            down_slot_count = EXCLUDED.down_slot_count,
            unknown_slot_count = EXCLUDED.unknown_slot_count,
            slot_stats = EXCLUDED.slot_stats,
            evidence = EXCLUDED.evidence,
            revision = wan_line_sla_snapshots.revision + 1,
            updated_at = EXCLUDED.updated_at
        """,
        (
            snapshot_id, result["tenant_id"], result["link_id"], result["window"], result["window_start"],
            result["window_end"], configuration_version, policy_version, SLA_ALGORITHM_VERSION,
            result["status"], result["reason_code"], result["reason"], result.get("observed"),
            result.get("lower"), result.get("upper"), result.get("coverage"), stats.get("eligible_seconds", 0),
            stats.get("up_seconds", 0), stats.get("down_seconds", 0), stats.get("unknown_seconds", 0),
            result.get("slots", 0), stats.get("up", 0), stats.get("down", 0), stats.get("unknown", 0),
            _json_dump(stats), _json_dump(evidence), _now_iso(), _now_iso(),
        ),
    )


def run_wan_line_probe_once(
    *,
    scheduled_at: datetime | str | None = None,
    link_id: str = "",
    tenant_id: str = "",
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    probe_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute one bounded, idempotent circuit-probe slot.

    ``probe_runner`` is an injection seam for isolated tests.  Production uses
    the SSRF-protected outbound probe implementation.  A concurrent scheduler
    invocation is coalesced by the in-process lock and by the scheduler's
    cross-instance lock wrapper.
    """

    _require_postgres()
    if not _RUN_LOCK.acquire(blocking=False):
        return {"status": "skipped", "reason_code": "overlap", "contexts": 0, "samples": 0}
    conn = None
    try:
        slot_start = _slot_start(scheduled_at)
        conn = get_db_connection()
        contexts = _load_contexts(conn, link_id=link_id, tenant_id=tenant_id, scheduled_at=slot_start)
        evaluated_at = _now_iso(slot_start)
        _reset_application_status_without_probe_contexts(
            conn,
            evaluated_at=evaluated_at,
            link_id=link_id,
            tenant_id=tenant_id,
        )
        if not contexts:
            conn.commit()
            return {
                "status": "completed",
                "reason_code": "no_enabled_probe_contexts",
                "scheduled_at": _now_iso(slot_start),
                "contexts": 0,
                "samples": 0,
                "links": 0,
            }
        workers = max(1, min(DEFAULT_MAX_CONCURRENCY, int(max_concurrency or DEFAULT_MAX_CONCURRENCY), len(contexts)))
        executions: dict[str, dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wan-line-probe") as executor:
            future_map = {
                executor.submit(_execute_context, context, probe_runner=probe_runner): context
                for context in contexts
            }
            for future in concurrent.futures.as_completed(future_map):
                context = future_map[future]
                try:
                    executions[context["context_id"]] = future.result()
                except Exception as exc:
                    executions[context["context_id"]] = {
                        "execution_status": "internal_error",
                        "success": None,
                        "started_at": _now_iso(),
                        "finished_at": _now_iso(),
                        "error_type": "INTERNAL_PROBE_ERROR",
                        "error_message": type(exc).__name__,
                        "result": {},
                    }
        samples = []
        for context in contexts:
            sample = _sample_record(context, executions[context["context_id"]], slot_start)
            _persist_sample(conn, sample)
            samples.append(sample)
        by_link: dict[str, list[dict[str, Any]]] = {}
        contexts_by_link: dict[str, list[dict[str, Any]]] = {}
        for context in contexts:
            contexts_by_link.setdefault(context["link_id"], []).append(context)
        for sample in samples:
            by_link.setdefault(sample["link_id"], []).append(sample)
        availability_contexts_by_link = {
            current_link: [item for item in current_contexts if _probe_purpose(item.get("purpose")) == "availability"]
            for current_link, current_contexts in contexts_by_link.items()
        }
        availability_samples_by_link = {
            current_link: [item for item in current_samples if _probe_purpose(item.get("purpose")) == "availability"]
            for current_link, current_samples in by_link.items()
        }
        results_by_link: dict[str, dict[str, Any]] = {}
        for current_link, current_contexts in contexts_by_link.items():
            availability_contexts = availability_contexts_by_link.get(current_link, [])
            current_samples = by_link.get(current_link, [])
            application_status, _, _ = _live_probe_status(
                current_contexts,
                current_samples,
                purpose="application",
            )
            if availability_contexts:
                slot = _slot_for_contexts(
                    availability_contexts,
                    availability_samples_by_link.get(current_link, []),
                    slot_start=slot_start,
                )
                _persist_slot(conn, slot)
                sla = _calculate_sla(conn, current_link, tenant_id=availability_contexts[0]["tenant_id"], window="24h")
                if sla:
                    _persist_sla_snapshot(conn, sla)
                    results_by_link[current_link] = sla
            _persist_application_probe_status(
                conn,
                link_id=current_link,
                application_status=application_status,
                evaluated_at=evaluated_at,
            )
        conn.commit()
        return {
            "status": "completed",
            "scheduled_at": _now_iso(slot_start),
            "contexts": len(contexts),
            "samples": len(samples),
            "links": len(contexts_by_link),
            "up": sum(1 for current in by_link if results_by_link.get(current, {}).get("status") == "met"),
            "sla": results_by_link,
        }
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.exception("WAN line probe slot failed")
        return {"status": "failed", "reason_code": "internal_error"}
    finally:
        if conn is not None:
            conn.close()
        _RUN_LOCK.release()


def get_wan_line_sla(
    link_id: str,
    *,
    tenant_id: str | None = None,
    window: str = "24h",
    persist_snapshot: bool = True,
) -> dict[str, Any] | None:
    """Read a versioned SLA summary and optionally refresh its durable snapshot."""

    _require_postgres()
    conn = get_db_connection()
    try:
        result = _calculate_sla(conn, link_id, tenant_id=tenant_id, window=window)
        if result is not None and persist_snapshot:
            _persist_sla_snapshot(conn, result)
            conn.commit()
        return result
    finally:
        conn.close()


def calculate_wan_line_sla(*args: Any, **kwargs: Any) -> dict[str, Any] | None:
    """Compatibility alias for callers that name the operation explicitly."""

    return get_wan_line_sla(*args, **kwargs)


def run_wan_circuit_probe_once(**kwargs: Any) -> dict[str, Any]:
    """Compatibility alias used by early S2 scheduler integrations."""

    return run_wan_line_probe_once(**kwargs)


__all__ = [
    "SLA_ALGORITHM_VERSION",
    "calculate_wan_line_sla",
    "get_wan_line_sla",
    "run_wan_circuit_probe_once",
    "run_wan_line_probe_once",
]
