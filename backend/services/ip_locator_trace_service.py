"""SNMP endpoint evidence first, with bounded CLI path tracing as fallback.

The legacy locator predates shared cache/task coordination and is kept for
compatibility.  This module provides a small, deterministic engine for the
new flow:

    core -> target route/Direct -> ARP target IP -> MAC target -> topology
    recursion

The fallback uses the existing vendor command catalog and parsers. The engine is synchronous so callers can
run it in the existing worker pool; the API layer is responsible for
offloading it from the event loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import ipaddress
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from database import get_db_connection
from services import ip_locator_service as legacy

logger = logging.getLogger(__name__)

# Freeze the validated transport registry at import time so parser/driver
# adapters may be replaced in tests without changing the accepted platform
# contract.
_PLATFORM_DEVICE_TYPE_MAP = dict(legacy.PLATFORM_DEVICE_TYPE_MAP)


DIRECT_PROTOCOLS = {"direct", "connected", "local", "receive", "directly connected"}
LOCAL_DEVICE_PROTOCOLS = {"local", "receive"}
DISCARD_PROTOCOLS = {"blackhole", "discard", "reject", "unreachable", "prohibit"}
CORE_ROLES = {"core"}
_ROUTE_UNSUPPORTED_MARKERS = (
    "unrecognized command", "unknown command", "command not found",
    "not supported", "unsupported", "invalid input", "invalid command",
    "incomplete command", "wrong parameter", "too many parameters",
    "% invalid", "% incomplete",
)
_ROUTE_NOT_FOUND_MARKERS = (
    "network not in table", "no route to host", "no matching route",
    "no route information", "route not found", "no route found",
    "not in routing table", "destination unreachable",
)
_INCOMPLETE_CLI_MARKERS = (
    "--more--", "--- more ---", "press any key", "output truncated",
    "command timed out", "timeout",
)
_VIRTUAL_GATEWAY_MAC_PREFIXES = (
    "00005e0001",  # VRRP IPv4
    "00005e0002",  # VRRP IPv6
    "00000c07ac",  # HSRP v1
    "00000c9f",    # HSRP v2
    "0007b4",      # GLBP
)


class UnsupportedLocatorPlatform(ValueError):
    """Raised instead of silently issuing Cisco commands for an unknown platform."""


class _LocatorNeighborRecords(list[dict[str, Any]]):
    def __init__(self, records: Iterable[dict[str, Any]] = (), status: dict[str, Any] | None = None):
        super().__init__(records)
        self.status = dict(status or {})


@dataclass(frozen=True)
class TraceLimits:
    """Safety limits for one user initiated trace."""

    max_l3_hops: int = 16
    max_l2_hops: int = 16
    max_devices: int = 32
    max_candidates_per_hop: int = 4


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _cache_for_scope(scope: dict[str, Any]) -> tuple[Any, str] | tuple[None, str]:
    """Return the optional shared locator cache and a scope hash.

    The trace engine remains usable when Redis is not installed/configured;
    callers then fall through to PostgreSQL facts and CLI collection.
    """
    try:
        from services.ip_locator_cache_service import get_locator_cache

        cache = get_locator_cache()
        scope_hash = cache.scope_hash(scope)
        return cache, scope_hash
    except Exception as exc:  # pragma: no cover - optional dependency path
        logger.debug("[IPLocatorV2] shared cache unavailable: %s", type(exc).__name__)
        return None, ""


def _cache_key(cache: Any, kind: str, scope_hash: str, *parts: Any) -> str:
    if cache is None or not scope_hash:
        return ""
    try:
        return cache.build_key(kind, scope_hash, *parts)
    except Exception:
        return ""


def _redis_write_configured(cache: Any, key: Any) -> bool:
    """Only label a Redis write attempt when this adapter targets Redis."""
    return bool(
        cache is not None
        and key
        and str(getattr(cache, "backend", "redis") or "redis").strip().lower() == "redis"
    )


def _set_cache_source(
    result: dict[str, Any],
    stage: str,
    device: Mapping[str, Any] | None,
    source: str,
    *,
    vrf: str = "",
    variant: str = "target",
    redis_write_attempted: bool = False,
    redis_write_ack: Any = None,
) -> dict[str, Any]:
    """Keep the legacy stage summary and append/update per-device provenance.

    ``result.cache[stage]`` is intentionally retained for API compatibility,
    but a trace can visit several devices and that scalar is last-writer-wins.
    The detailed list lets operators distinguish mixed Redis, PostgreSQL, and
    CLI evidence without inspecting internal cache keys.
    """
    stage_name = str(stage or "").strip().lower()
    device = device if isinstance(device, Mapping) else {}
    device_id = str(device.get("id") or device.get("device_id") or "").strip()
    device_name = str(device.get("hostname") or device.get("ip_address") or device_id or "unknown")
    normalized_vrf = _normalise_vrf(vrf) if vrf else ""
    variant_name = str(variant or "target").strip().lower()

    summary = result.setdefault("cache", {})
    if isinstance(summary, dict):
        summary[stage_name] = str(source or "unknown")

    entries = result.setdefault("cache_provenance", [])
    if not isinstance(entries, list):
        entries = []
        result["cache_provenance"] = entries
    entry = next((item for item in reversed(entries) if (
        isinstance(item, dict)
        and item.get("stage") == stage_name
        and item.get("device_id") == device_id
        and item.get("vrf") == normalized_vrf
        and item.get("variant") == variant_name
    )), None)
    if entry is None:
        entry = {
            "stage": stage_name,
            "device_id": device_id,
            "device": device_name,
            "vrf": normalized_vrf,
            "variant": variant_name,
        }
        entries.append(entry)
    entry["source"] = str(source or "unknown")
    if redis_write_attempted:
        entry["redis_write_attempted"] = True
        entry["redis_write_ack"] = redis_write_ack is True
    return entry


def _copy_cached_result_for_request(cached: Mapping[str, Any]) -> dict[str, Any]:
    """Copy mutable provenance containers before annotating a cache hit."""
    result = dict(cached)
    cache_summary = result.get("cache")
    result["cache"] = dict(cache_summary) if isinstance(cache_summary, Mapping) else {}
    provenance = result.get("cache_provenance")
    if isinstance(provenance, list):
        result["cache_provenance"] = [
            dict(entry) if isinstance(entry, Mapping) else entry
            for entry in provenance
        ]
    return result


_OBSERVATION_SCHEMA_FIELDS = {
    "route": ("device_id", "vrf_name", "prefix", "protocol", "next_hop", "out_interface", "last_updated"),
    "arp": ("ip", "mac", "interface", "vlan", "vrf_name", "status"),
    "mac": ("mac", "port", "interface", "vlan", "bridge_domain", "status"),
    "neighbor": ("local_port", "neighbor_id", "neighbor_name", "neighbor_ip", "remote_port", "protocol", "status"),
    "path": ("device_id", "port", "ip", "mac", "vlan", "confidence", "l3_path", "l2_path"),
}


def _callable_fingerprint(function: Any) -> str:
    if not callable(function):
        return "missing"
    try:
        material = inspect.getsource(function)
    except (OSError, TypeError):
        code = getattr(function, "__code__", None)
        material = repr((getattr(function, "__module__", ""), getattr(function, "__qualname__", ""), getattr(code, "co_code", b"").hex(), getattr(code, "co_consts", ())))
    return hashlib.sha256(str(material).encode("utf-8")).hexdigest()


def _schema_version(kind: str) -> str:
    fields = _OBSERVATION_SCHEMA_FIELDS.get(str(kind or "").lower(), ())
    material = json.dumps(
        {"kind": str(kind or "").lower(), "fields": fields, "coverage": ("targeted", "full", "partial", "failed")},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"locator-schema:{hashlib.sha256(material.encode('utf-8')).hexdigest()}"


def _pipeline_versions(
    operation: str,
    device: Mapping[str, Any] | None = None,
    target: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Fingerprint the selected CLI action, parser implementation and fact schema."""

    operation = str(operation or "").strip().lower()
    device = device if isinstance(device, Mapping) else {}
    target = target if isinstance(target, Mapping) else {}
    platform = str(target.get("platform") or device.get("platform") or "").strip().lower()
    profile_fields = {
        key: str(device.get(key) or target.get(key) or "")
        for key in (
            "platform_profile_id", "platform_release_id", "release_checksum",
            "command_checksum", "parser_template_version_id",
        )
        if device.get(key) or target.get(key)
    }
    if operation == "route":
        action_functions = (legacy._send_command, _route_command)
        parser_functions = (legacy.parse_routing_table, _parse_target_route_output, _route_row, _best_routes)
        schema_kind = "route"
    elif operation == "arp":
        action_functions = tuple(
            function for function in (
                getattr(legacy, "_targeted_arp_query_status", None),
                getattr(legacy, "_targeted_arp_query", None),
                getattr(legacy, "_collect_arp_snapshot", None) if target.get("snapshot") == "full" else None,
            ) if callable(function)
        )
        parser_functions = tuple(
            function for function in (
                _arp_query_parts,
                getattr(legacy, "_parse_arp_output_fallback", None),
                getattr(legacy, "_targeted_arp_query_status", None),
            ) if callable(function)
        )
        schema_kind = "arp"
    elif operation == "mac":
        action_functions = tuple(
            function for function in (
                _targeted_mac_query_for_trace,
                getattr(legacy, "_targeted_mac_query", None),
                getattr(legacy, "_collect_mac_table_snapshot", None) if target.get("snapshot") == "full" else None,
            ) if callable(function)
        )
        parser_functions = tuple(
            function for function in (
                getattr(legacy, "_parse_mac_output", None),
                getattr(legacy, "_parse_mac_table_line", None),
                _targeted_mac_query_for_trace,
            ) if callable(function)
        )
        schema_kind = "mac"
    elif operation == "path":
        action_functions = (_trace_contract_version,)
        parser_functions = (_trace_contract_version,)
        schema_kind = "path"
    else:
        action_functions = tuple(
            function for function in (getattr(legacy, "_collect_lldp_from_device", None),) if callable(function)
        )
        parser_functions = tuple(
            function for function in (
                getattr(legacy, "_collect_lldp_from_device", None), _lldp_neighbors,
            ) if callable(function)
        )
        if target.get("snapshot") == "port":
            action_functions = (_lldp_interface_verbose_command, legacy._send_command)
            parser_functions = (_parse_lldp_verbose_neighbors,)
        elif target.get("snapshot") == "lag_members":
            action_functions = (_lag_member_command, legacy._send_command)
            parser_functions = (_parse_lag_member_ports, _parse_lag_member_states)
        schema_kind = "neighbor"
    if target.get("transport") == "snmp_targeted":
        from services import ip_locator_fact_access as fact_access
        action_functions = (fact_access.TargetedFactReader.read, fact_access._scope_profile)
        parser_functions = (fact_access._read_arp if operation == "arp" else fact_access._read_fdb,)
    action_material = {
        "contract": "locator-cli-action-v2",
        "operation": operation,
        "platform": platform,
        "profile": profile_fields,
        "target_mode": str(target.get("snapshot") or "targeted"),
        "transport": str(target.get("transport") or "ssh_cli"),
        # Keep command material out of task metadata; the digest still fences
        # changes to exact route commands and vendor command selection.
        "command_digest": hashlib.sha256(str(target.get("command") or "").encode("utf-8")).hexdigest(),
        "functions": [_callable_fingerprint(function) for function in action_functions],
    }
    parser_material = {
        "contract": "locator-cli-parser-v2",
        "operation": operation,
        "platform": platform,
        "functions": [_callable_fingerprint(function) for function in parser_functions],
        "schema_version": _schema_version(schema_kind),
    }
    encode = lambda value: json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "action_version": f"locator-action:{hashlib.sha256(encode(action_material).encode('utf-8')).hexdigest()}",
        "parser_version": f"locator-parser:{hashlib.sha256(encode(parser_material).encode('utf-8')).hexdigest()}",
        "schema_version": _schema_version(schema_kind),
    }


def _trace_contract_version() -> str:
    from services.topology_lldp_snapshot_service import lldp_snapshot_versions
    from services.ip_locator_endpoint_evidence import (
        find_current_endpoint_evidence, _current_cross_device_fdb_path,
        _resolve_current_vrf_id, _select_current_arp_scope,
        _current_facts_are_compatible, _current_fact_is_fresh,
    )
    from services import ip_locator_fact_access as fact_access
    from core.config import settings

    all_functions = (
        _route_command, legacy.parse_routing_table, _parse_target_route_output, _route_row, _best_routes,
        _arp_query_parts, getattr(legacy, "_targeted_arp_query_status", None),
        getattr(legacy, "_parse_arp_output_fallback", None), _targeted_mac_query_for_trace,
        getattr(legacy, "_targeted_mac_query", None), _try_snmp_endpoint,
        getattr(legacy, "_parse_mac_output", None), getattr(legacy, "_parse_mac_table_line", None),
        getattr(legacy, "_collect_lldp_from_device", None), _lldp_neighbors,
        _load_lldp_snapshot, _record_topology_snapshot_dependency, lldp_snapshot_versions,
        _trace_ip_uncached, _may_reuse_locator_facts, _request_budget_status, find_current_endpoint_evidence, _current_cross_device_fdb_path,
        _resolve_current_vrf_id, _select_current_arp_scope,
        _current_facts_are_compatible, _current_fact_is_fresh,
        _parse_lag_member_ports, _parse_lag_member_states, _expand_lag_member_ports_live, _leased_lag_member_query, _topology_neighbors,
        fact_access.TargetedFactReader.read, fact_access._scope_profile,
        fact_access._read_arp, fact_access._read_fdb,
    )
    material = {
        "functions": [_callable_fingerprint(function) for function in all_functions],
        "targeted_snmp_enabled": bool(getattr(settings, "IP_LOCATOR_TARGETED_SNMP_ENABLED", False)),
        "schemas": {kind: _schema_version(kind) for kind in sorted(_OBSERVATION_SCHEMA_FIELDS)},
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _record_observation(result: dict[str, Any] | None, observation: Mapping[str, Any] | None) -> None:
    if not isinstance(result, dict) or not isinstance(observation, Mapping):
        return
    key = str(observation.get("observation_key") or "").strip()
    if not key:
        return
    manifest = result.get("dependency_manifest")
    if not isinstance(manifest, dict):
        return
    entries = manifest.setdefault("observations", [])
    if not isinstance(entries, list):
        entries = []
        manifest["observations"] = entries
    item = {
        "observation_key": key,
        "generation": int(observation.get("generation") or 0),
        "observation_kind": str(observation.get("observation_kind") or ""),
        "device_id": str(observation.get("device_id") or ""),
        "target_ip": str(observation.get("target_ip") or ""),
        "target_mac": str(observation.get("target_mac") or ""),
        "action_version": str(observation.get("action_version") or ""),
        "parser_version": str(observation.get("parser_version") or ""),
        "schema_version": str(observation.get("schema_version") or ""),
    }
    if item not in entries:
        entries.append(item)


def _manifest_is_current_for_code(manifest: Any) -> bool:
    if not isinstance(manifest, Mapping) or str(manifest.get("contract_version") or "") != _trace_contract_version():
        return False
    try:
        from services.ip_locator_task_service import locator_dependency_manifest_is_current

        return locator_dependency_manifest_is_current(manifest)
    except Exception:
        return False


def _cached_observation_is_current(
    cached: Any,
    *,
    expected_versions: Mapping[str, str],
    result: dict[str, Any],
    cache: Any,
    kind: str,
) -> dict[str, Any] | None:
    if not isinstance(cached, Mapping):
        return None
    metadata = cached.get("_locator_dependency")
    if not isinstance(metadata, Mapping):
        return None
    manifest = result.get("dependency_manifest")
    topology = manifest.get("topology") if isinstance(manifest, Mapping) else None
    if not isinstance(topology, Mapping):
        return None
    if (
        metadata.get("scope") != "global"
        or metadata.get("topology_generation") != topology.get("generation")
        or any(str(metadata.get(key) or "") != str(expected_versions.get(key) or "") for key in (
            "action_version", "parser_version", "schema_version",
        ))
    ):
        return None
    try:
        freshness_kind = "negative" if cached.get("negative") else str(kind or "")
        if not freshness_kind or not cache.is_fresh(
            freshness_kind,
            cached.get("collected_at"),
        ):
            return None
    except Exception:
        return None
    key = str(metadata.get("observation_key") or "").strip()
    if not key:
        return None
    try:
        from services.ip_locator_task_service import (
            get_locator_dependency_generation,
            get_locator_observation,
        )

        current_topology = get_locator_dependency_generation("topology:global")
        if not current_topology or int(current_topology.get("generation") or 0) != int(topology.get("generation") or 0):
            return None
        observation = get_locator_observation(key)
    except Exception:
        return None
    if not isinstance(observation, Mapping) or any(
        str(observation.get(name) or "") != str(metadata.get(name) or "")
        for name in ("observation_key", "action_version", "parser_version", "schema_version")
    ) or int(observation.get("generation") or 0) != int(metadata.get("generation") or 0):
        return None
    _record_observation(result, observation)
    return dict(cached)


def _fenced_observation_payload(
    result: Mapping[str, Any],
    payload: Mapping[str, Any],
    observation: Mapping[str, Any],
) -> dict[str, Any]:
    manifest = result.get("dependency_manifest")
    topology = manifest.get("topology") if isinstance(manifest, Mapping) else {}
    return {
        **dict(payload),
        "_locator_dependency": {
            "scope": "global",
            "topology_generation": int((topology or {}).get("generation") or 0),
            "observation_key": str(observation.get("observation_key") or ""),
            "generation": int(observation.get("generation") or 0),
            "action_version": str(observation.get("action_version") or ""),
            "parser_version": str(observation.get("parser_version") or ""),
            "schema_version": str(observation.get("schema_version") or ""),
        },
    }


def _pending_fact_invalidation(scope_hash: str, target_ip: str) -> bool:
    try:
        from services.ip_locator_task_service import has_pending_locator_invalidation

        return has_pending_locator_invalidation(scope_hash=scope_hash, target_ip=target_ip)
    except Exception as exc:
        # Do not trust a complete Redis result if PG cannot confirm its
        # dependency-invalidation state.
        logger.debug("[IPLocatorV2] invalidation state unavailable (%s)", type(exc).__name__)
        return True


def _may_reuse_locator_facts(force_refresh: bool, scope_hash: str, target_ip: str) -> bool:
    """One freshness/invalidation policy for Redis and PostgreSQL lookup tiers."""
    return not force_refresh and not _pending_fact_invalidation(scope_hash, target_ip)


def _authorization_scope_hash(device_ids: Iterable[str] | None) -> str:
    if device_ids is None:
        return "unrestricted-internal"
    try:
        from services.ip_locator_cache_service import IPLocatorCacheService

        return IPLocatorCacheService.scope_hash({
            "authorized_device_ids": sorted({str(item) for item in device_ids if str(item)}),
        })
    except Exception:
        return "restricted"


def _normalise_vrf(value: Any) -> str:
    text = str(value or "").strip()
    return text or "default"


def _device_label(device: dict[str, Any]) -> str:
    return str(device.get("hostname") or device.get("ip_address") or device.get("id") or "unknown")


def _normalise_platform(device: dict[str, Any]) -> str:
    vendor = str(device.get("vendor") or "").strip()
    raw_platform = str(device.get("platform") or "").strip().lower()
    if not raw_platform and not vendor:
        raise UnsupportedLocatorPlatform("device vendor/platform is missing")
    try:
        resolved = legacy.resolve_device_platform_context(device)
        platform = str(resolved.get("catalog_platform") or resolved.get("public_platform") or "").strip().lower()
    except Exception:
        from core.platform_utils import normalize_device_platform

        platform = str(normalize_device_platform(vendor, raw_platform) or "").strip().lower()
    if not platform or platform not in _PLATFORM_DEVICE_TYPE_MAP:
        raise UnsupportedLocatorPlatform(f"no registered CLI driver for platform {platform or '<empty>'}")
    return platform


def _route_command(device: dict[str, Any], target_ip: str, vrf: str) -> str:
    """Build a read-only exact route lookup for the canonical platform."""
    platform = _normalise_platform(device)
    if vrf != "default":
        if "juniper" in platform or "junos" in platform:
            return f"show route table {vrf}.inet.0 {target_ip}"
        if any(token in platform for token in ("huawei", "vrp", "comware", "h3c", "hp")):
            return f"display ip routing-table vpn-instance {vrf} {target_ip}"
        return f"show ip route vrf {vrf} {target_ip}"
    if "juniper" in platform or "junos" in platform:
        return f"show route {target_ip}"
    if any(token in platform for token in ("huawei", "vrp", "comware", "h3c", "hp")):
        return f"display ip routing-table {target_ip}"
    if platform in {
        "cisco_ios", "cisco_nxos", "cisco_iosxr", "arista_eos", "ruijie_rgos",
        "dptech_ios", "zte_zxros", "raisecom_ros", "maipu",
    }:
        return f"show ip route {target_ip}"
    raise UnsupportedLocatorPlatform(f"no target-route command for platform {platform}")


def _prefix_from_values(prefix: Any, mask: Any) -> str:
    raw_prefix = str(prefix or "").strip()
    raw_mask = str(mask or "").strip()
    if "/" in raw_prefix:
        return raw_prefix
    if raw_prefix and raw_mask:
        try:
            if raw_mask.isdigit():
                return f"{raw_prefix}/{raw_mask}"
            return str(ipaddress.ip_network(f"{raw_prefix}/{raw_mask}", strict=False))
        except ValueError:
            return ""
    return raw_prefix


def _route_row(raw: Any, *, device_id: str, vrf: str, target_ip: str = "") -> dict[str, Any] | None:
    def value(key: str, default: Any = "") -> Any:
        if isinstance(raw, dict):
            return raw.get(key, default)
        try:
            return raw[key]
        except (KeyError, IndexError, TypeError):
            return default

    prefix = _prefix_from_values(
        value("prefix") or value("destination"),
        value("mask") or value("prefix_length"),
    )
    if not prefix and target_ip:
        prefix = f"{target_ip}/32"
    if not prefix:
        return None
    try:
        network = ipaddress.ip_network(prefix, strict=False)
    except ValueError:
        return None
    return {
        "device_id": str(value("device_id") or device_id),
        "vrf_name": _normalise_vrf(value("vrf_name") or value("vrf") or vrf),
        "prefix": str(network.network_address),
        "mask": str(network.netmask),
        "destination": str(network),
        "next_hop": str(value("next_hop") or value("nexthop") or "").strip(),
        "protocol": str(value("protocol") or value("route_type") or "").strip().lower(),
        "interface": str(value("interface") or value("outgoing_interface") or "").strip(),
        "metric": value("metric") or 0,
        "preference": value("preference") or 0,
        "last_updated": value("last_updated") or value("last_update") or "",
        "source": value("source") or "cache",
    }


def _is_direct(row: dict[str, Any]) -> bool:
    protocol = str(row.get("protocol") or "").strip().lower()
    next_hop = str(row.get("next_hop") or "").strip().lower()
    return protocol in DIRECT_PROTOCOLS or next_hop in DIRECT_PROTOCOLS or next_hop in {"on-link", "onlink"}


def _route_age_seconds(value: Any) -> int | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return None


def _is_newer_evidence(candidate_at: Any, current_at: Any) -> bool:
    candidate_age = _route_age_seconds(candidate_at)
    current_age = _route_age_seconds(current_at)
    return bool(candidate_age is not None and (current_age is None or candidate_age < current_age))


def _cached_route_rows(device_id: str, target_ip: str, vrf: str, fresh_seconds: int) -> list[dict[str, Any]]:
    """Read only fresh route facts from the existing PG projections."""
    rows: list[dict[str, Any]] = []
    try:
        conn = get_db_connection()
        try:
            for table, ts_column in (("route_cache", "last_update"), ("route_table", "last_updated")):
                try:
                    found = conn.execute(
                        f"SELECT * FROM {table} WHERE device_id = ? AND vrf_name = ?",
                        (device_id, vrf),
                    ).fetchall()
                except Exception:
                    continue
                for item in found:
                    normalised = _route_row(item, device_id=device_id, vrf=vrf, target_ip=target_ip)
                    if not normalised:
                        continue
                    normalised["source"] = table
                    normalised["last_updated"] = normalised.get("last_updated") or item[ts_column]
                    age = _route_age_seconds(normalised.get("last_updated"))
                    if age is not None and age <= max(1, int(fresh_seconds)):
                        try:
                            if ipaddress.ip_address(target_ip) in ipaddress.ip_network(normalised["destination"], strict=False):
                                rows.append(normalised)
                        except ValueError:
                            continue
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("[IPLocatorV2] route cache read failed: %s", exc)
    # The two legacy projections may contain the same fact.
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for raw_row in rows:
        row = dict(raw_row)
        key = (row["destination"], row["next_hop"], row["interface"], row["protocol"])
        unique.setdefault(key, row)
    return list(unique.values())


def _parse_target_route_output(output: str, device: dict[str, Any], target_ip: str, vrf: str) -> list[dict[str, Any]]:
    """Parse exact or small route command output using existing vendor parsers."""
    platform = _normalise_platform(device)
    parsed: list[dict[str, Any]] = []
    try:
        for raw in legacy.parse_routing_table(output or "", platform):
            row = _route_row(raw, device_id=str(device.get("id") or ""), vrf=vrf, target_ip=target_ip)
            if row:
                parsed.append(row)
    except Exception as exc:
        logger.debug("[IPLocatorV2] route parser failed for %s: %s", _device_label(device), exc)

    # Targeted command output is not uniform across vendors.  The diagnostic
    # parser can still recover next-hop/interface pairs when the full parser
    # did not recognise a line; the destination remains the requested IP and
    # is marked as CLI evidence rather than pretending to know a prefix.
    if not parsed:
        try:
            from services.diagnose_service import parse_route_output

            for next_hop, interface in parse_route_output(output or "", platform):
                row = _route_row(
                    {
                        "prefix": f"{target_ip}/32",
                        "next_hop": next_hop,
                        "interface": interface,
                        "protocol": "direct" if str(next_hop).lower() in DIRECT_PROTOCOLS else "cli",
                        "source": "cli",
                    },
                    device_id=str(device.get("id") or ""),
                    vrf=vrf,
                    target_ip=target_ip,
                )
                if row:
                    parsed.append(row)
        except Exception as exc:
            logger.debug("[IPLocatorV2] diagnostic route parser failed: %s", exc)
    # Some exact-output variants expose the destination on a heading while
    # the continuation line only carries next-hop/interface.  Recover that
    # prefix so longest-prefix selection does not degrade every result to a
    # synthetic /32.
    if parsed:
        headings = re.findall(r"(?<!\d)(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})(?!\d)", output or "")
        for heading in headings:
            try:
                network = ipaddress.ip_network(heading, strict=False)
            except ValueError:
                continue
            if ipaddress.ip_address(target_ip) not in network:
                continue
            for row in parsed:
                try:
                    row_network = ipaddress.ip_network(row.get("destination") or "", strict=False)
                except ValueError:
                    continue
                if row_network.prefixlen == 32 and row_network.network_address == ipaddress.ip_address(target_ip):
                    row.update({
                        "prefix": str(network.network_address),
                        "mask": str(network.netmask),
                        "destination": str(network),
                    })
            break
    return parsed


def _route_output_status(output: Any) -> str:
    """Classify an empty targeted route response without inventing negatives."""
    normalized = str(output or "").strip().lower()
    if not normalized:
        return "query_failed"
    if any(marker in normalized for marker in _ROUTE_UNSUPPORTED_MARKERS):
        return "unsupported"
    if any(marker in normalized for marker in _INCOMPLETE_CLI_MARKERS):
        return "incomplete"
    if any(marker in normalized for marker in _ROUTE_NOT_FOUND_MARKERS):
        return "not_found"
    return "parse_incomplete"


def _is_virtual_gateway_mac(value: Any) -> bool:
    try:
        normalized = legacy._normalize_mac(str(value or ""))
    except Exception:
        normalized = re.sub(r"[^0-9a-f]", "", str(value or "").lower())
    return any(normalized.startswith(prefix) for prefix in _VIRTUAL_GATEWAY_MAC_PREFIXES)


def _local_interface_for_mac(device_id: str, mac: str) -> str:
    """Match an ARP MAC against the source device's own interface inventory."""
    if not device_id or not mac:
        return ""
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT interface_name, mac_address FROM interfaces WHERE device_id = ?",
                (device_id,),
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("[IPLocatorV2] local MAC inventory lookup failed (%s)", type(exc).__name__)
        return ""
    for row in rows:
        raw_mac = str(row.get("mac_address") or "")
        try:
            candidate = legacy._normalize_mac(raw_mac)
        except Exception:
            candidate = re.sub(r"[^0-9a-f]", "", raw_mac.lower())
        if candidate and candidate == mac:
            return str(row.get("interface_name") or "").strip()
    return ""


def _best_routes(rows: Iterable[dict[str, Any]], target_ip: str) -> list[dict[str, Any]]:
    target = ipaddress.ip_address(target_ip)
    matching: list[dict[str, Any]] = []
    for row in rows:
        try:
            network = ipaddress.ip_network(row.get("destination") or "", strict=False)
        except ValueError:
            continue
        if target.version == network.version and target in network:
            item = dict(row)
            item["prefix_length"] = network.prefixlen
            matching.append(item)
    if not matching:
        return []
    longest = max(int(row.get("prefix_length") or 0) for row in matching)
    selected = [row for row in matching if int(row.get("prefix_length") or 0) == longest]
    unique: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in selected:
        key = (
            str(row.get("destination") or ""),
            str(row.get("next_hop") or ""),
            str(row.get("interface") or ""),
            str(row.get("protocol") or ""),
        )
        unique.setdefault(key, row)
    selected = list(unique.values())
    selected.sort(key=lambda row: (
        0 if _is_direct(row) else 1,
        str(row.get("next_hop") or ""),
        str(row.get("interface") or ""),
    ))
    return selected


def _load_devices(
    *,
    tenant_id: str = "tenant-default",
    start_device_id: str = "",
    site_id: str = "",
    authorized_device_ids: Iterable[str] | None = None,
    allow_snmp_only: bool = False,
) -> list[dict[str, Any]]:
    try:
        devices = [
            dict(item)
            for item in legacy._load_eligible_devices(
                tenant_id=str(tenant_id or "tenant-default"),
                site_id=str(site_id) if site_id else None,
                device_ids=authorized_device_ids,
                **({"allow_snmp_only": True} if allow_snmp_only else {}),
            )
        ]
    except Exception as exc:
        logger.warning("[IPLocatorV2] eligible device load failed: %s", exc)
        return []
    expected_tenant = str(tenant_id or "tenant-default").strip()
    devices = [
        item for item in devices
        if str(item.get("tenant_id") or "tenant-default").strip() == expected_tenant
    ]
    if site_id:
        requested_site = str(site_id).strip().lower()
        devices = [
            item for item in devices
            if str(item.get("site_id") or item.get("site") or "").strip().lower() == requested_site
        ]
    if authorized_device_ids is not None:
        allowed_ids = {str(item) for item in authorized_device_ids if str(item)}
        devices = [item for item in devices if str(item.get("id") or "") in allowed_ids]
    # Return the complete in-scope inventory.  The trace selects its starting
    # frontier separately so an explicit core can still resolve downstream
    # next hops from the same managed-device map.
    selected_id = str(start_device_id or "")
    return sorted(
        devices,
        key=lambda item: (
            0 if selected_id and str(item.get("id") or "") == selected_id else 1,
            str(item.get("id") or item.get("ip_address") or ""),
        ),
    )


def _device_map(devices: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("id") or ""): item for item in devices if item.get("id")}


def _device_site_key(device: Mapping[str, Any] | None) -> str:
    if not isinstance(device, Mapping):
        return ""
    return str(device.get("site_id") or device.get("site") or "").strip().lower()


def _infer_target_ip_sites(
    conn: Any,
    target_ip: str,
    by_id: Mapping[str, dict[str, Any]],
) -> set[str]:
    """Infer likely site keys for ``target_ip`` from CMDB ARP and L3 interface subnets.

    Used strictly as a priority hint when global ``role=core`` seed devices span
    multiple sites; callers fall back to all other sites if the hinted site(s)
    yield no direct gateway.
    """
    sites: set[str] = set()
    try:
        target_addr = ipaddress.ip_address(str(target_ip).strip())
    except ValueError:
        return sites

    # 1. Exact ARP hit in CMDB
    try:
        arp_rows = conn.execute(
            "SELECT DISTINCT device_id FROM arp_table WHERE ip_address = ? LIMIT 10",
            (str(target_ip).strip(),),
        ).fetchall()
        for row in arp_rows:
            dev_id = str(row["device_id"] if isinstance(row, Mapping) or hasattr(row, "keys") else row[0] or "")
            site_key = _device_site_key(by_id.get(dev_id))
            if site_key:
                sites.add(site_key)
    except Exception:
        pass
    if sites:
        return sites

    # 2. Longest-prefix L3 interface subnet match in CMDB (interfaces + CMDB observations)
    # Exclude explicitly down / shutdown interfaces so decommissioned cutover
    # interfaces cannot hijack site selection or create false multi-site ties.
    try:
        intf_rows = list(conn.execute(
            """SELECT device_id, ip_address, ip_prefix_length
               FROM interfaces
               WHERE ip_address IS NOT NULL AND ip_address != ''
                 AND ip_prefix_length IS NOT NULL
                 AND LOWER(COALESCE(certified_admin_status, admin_status, 'unknown')) NOT IN ('down', 'admin_down', 'administratively down', 'shutdown')
                 AND LOWER(COALESCE(certified_oper_status, oper_status, 'unknown')) NOT IN ('down', 'notpresent', 'lowerlayerdown')"""
        ).fetchall())
        try:
            intf_rows.extend(conn.execute(
                """SELECT i.device_id, i.ip_address, i.ip_prefix_length
                   FROM cmdb_device_interface_observations i
                   JOIN cmdb_collection_snapshots s
                     ON s.device_id = i.device_id
                    AND s.domain = 'interface_inventory'
                    AND s.successful_generation = i.generation
                   WHERE i.ip_address IS NOT NULL AND i.ip_address != ''
                     AND i.ip_prefix_length IS NOT NULL
                     AND LOWER(COALESCE(i.admin_status, 'unknown')) NOT IN ('down', 'admin_down', 'administratively down', 'shutdown')
                     AND LOWER(COALESCE(i.oper_status, 'unknown')) NOT IN ('down', 'notpresent', 'lowerlayerdown')"""
            ).fetchall())
        except Exception:
            pass
        best_prefix_len = -1
        best_sites: set[str] = set()
        for row in intf_rows:
            dev_id = str(row["device_id"] if isinstance(row, Mapping) or hasattr(row, "keys") else row[0] or "")
            site_key = _device_site_key(by_id.get(dev_id))
            if not site_key:
                continue
            raw_ip = str(row["ip_address"] if isinstance(row, Mapping) or hasattr(row, "keys") else row[1] or "").strip()
            raw_plen = row["ip_prefix_length"] if isinstance(row, Mapping) or hasattr(row, "keys") else row[2]
            try:
                net = ipaddress.ip_network(f"{raw_ip}/{int(raw_plen)}", strict=False)
            except (ValueError, TypeError):
                continue
            if net.version == target_addr.version and target_addr in net and net.prefixlen > 0:
                if net.prefixlen > best_prefix_len:
                    best_prefix_len = net.prefixlen
                    best_sites = {site_key}
                elif net.prefixlen == best_prefix_len:
                    best_sites.add(site_key)
        sites.update(best_sites)
    except Exception:
        pass
    return sites


def _run_cli_with_device_lease(
    device: dict[str, Any],
    operation: str,
    callback: Any,
    *,
    owner_id: str,
    task_context: dict[str, Any],
    wait_seconds: int = 30,
) -> Any:
    """Execute or join the scoped PostgreSQL task under a pooled SSH lease."""
    del owner_id  # Task and retained session owners have their own fencing IDs.
    from services.ip_locator_cli_service import run_locator_cli_query

    return run_locator_cli_query(
        device,
        operation,
        callback,
        task_context=task_context,
        wait_seconds=wait_seconds,
    )


def _cli_result_parts(value: Any) -> tuple[Any, str, str, dict[str, Any]]:
    """Unwrap a shared task without resetting its original observation age."""
    try:
        from services.ip_locator_cli_service import LocatorCLIResult

        if isinstance(value, LocatorCLIResult):
            return value.value, value.collected_at, value.task_id, value.status
    except Exception:
        pass
    status = getattr(value, "status", {}) or {}
    return value, _now_iso(), "", dict(status) if isinstance(status, dict) else {}


def _arp_query_parts(value: Any, metadata: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    """Unwrap a structured ARP query while keeping legacy test adapters usable."""
    statuses = {"found", "not_found", "unsupported", "query_failed", "parse_incomplete", "ambiguous"}
    if isinstance(value, dict) and value.get("status") in statuses and "record" in value:
        record = value.get("record")
        return (dict(record) if isinstance(record, dict) else None), str(value.get("status"))
    status = str((metadata or {}).get("status") or "").strip().lower()
    if status in statuses:
        return (dict(value) if isinstance(value, dict) else None), status
    if isinstance(value, dict) and value:
        return dict(value), "found"
    return None, "not_found"


def _targeted_mac_query_for_trace(device: dict[str, Any], target_mac: str) -> Any:
    """Disable legacy per-target full-table scans for the bounded V2 trace."""
    query = getattr(legacy, "_targeted_mac_query")
    try:
        return query(
            device,
            target_mac,
            force_refresh=True,
            allow_full_table_fallback=False,
        )
    except TypeError as exc:
        # Keep simple legacy test doubles compatible; production uses the
        # explicit bounded-fallback parameter above.
        if "allow_full_table_fallback" not in str(exc):
            raise
        return query(device, target_mac, force_refresh=True)


def _cli_task_context(
    *,
    scope: dict[str, Any],
    scope_hash: str,
    target_ip: str,
    operation: str,
    device: Mapping[str, Any] | None = None,
    force_refresh: bool,
    durable_run_id: str = "",
    run_owner_id: str = "",
    target_mac: str = "",
    vlan_id: Any = None,
    bridge_domain: str = "",
    target: dict[str, Any] | None = None,
    cancel_check: Any = None,
) -> dict[str, Any]:
    versions = _pipeline_versions(operation, device, target)
    return {
        "tenant_id": str(scope.get("tenant_id") or "tenant-default"),
        "scope_hash": str(scope_hash or ""),
        "network_domain_id": str(scope.get("network_domain_id") or ""),
        "site_id": str(scope.get("site_id") or ""),
        "vrf_name": str(scope.get("vrf") or "default"),
        "start_device_id": str(scope.get("start_device_id") or ""),
        "authorization_scope_hash": str(scope.get("authorization_scope_hash") or ""),
        "target_ip": str(target_ip or ""),
        "target_mac": str(target_mac or ""),
        "vlan_id": vlan_id,
        "bridge_domain": str(bridge_domain or ""),
        "target": dict(target or {}),
        "force_refresh": bool(force_refresh),
        "durable_run_id": str(durable_run_id or ""),
        "run_owner_id": str(run_owner_id or ""),
        "cancel_check": cancel_check,
        "action_version": versions["action_version"],
        "parser_version": versions["parser_version"],
        "schema_version": versions["schema_version"],
    }


def _persist_observation(
    *,
    tenant_id: str,
    scope_hash: str,
    network_domain_id: str,
    site_id: str,
    vrf: str,
    device_id: str,
    kind: str,
    target_ip: str = "",
    target_mac: str = "",
    bridge_domain: str = "",
    vlan_id: Any = None,
    records: Any = None,
    coverage: str = "targeted",
    collected_at: str | None = None,
    query_task_id: str = "",
    fresh_seconds: int | None = None,
    retain_seconds: int | None = None,
    result: dict[str, Any] | None = None,
    device: Mapping[str, Any] | None = None,
    target: Mapping[str, Any] | None = None,
    source: str = "ssh_cli",
) -> dict[str, Any] | None:
    """Persist a scoped locator observation before using it in a result."""
    try:
        from services.ip_locator_task_service import upsert_locator_observation
        from core.config import settings

        cache, _ = _cache_for_scope({"tenant_id": tenant_id})
        policy = cache.policy(kind) if cache is not None else None
        default_fresh = int(getattr(settings, f"IP_LOCATOR_{kind.upper()}_FRESH_SECONDS", 300))
        default_retain = int(getattr(settings, f"IP_LOCATOR_{kind.upper()}_RETAIN_SECONDS", default_fresh))
        observed_at = collected_at or _now_iso()
        action_version = ""
        parser_version = ""
        if query_task_id:
            try:
                from services.ip_locator_task_service import get_locator_task

                task = get_locator_task(query_task_id) or {}
                action_version = str(task.get("action_version") or "")
                parser_version = str(task.get("parser_version") or "")
            except Exception:
                pass
        versions = _pipeline_versions(kind, device, target)
        persisted = upsert_locator_observation(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf_name=vrf,
            device_id=str(device_id),
            observation_kind=kind,
            target_ip=target_ip,
            target_mac=target_mac,
            bridge_domain=bridge_domain,
            vlan_id=vlan_id,
            records=records if records is not None else {},
            coverage=coverage,
            source=source,
            collected_at=observed_at,
            action_version=action_version or versions["action_version"],
            parser_version=parser_version or versions["parser_version"],
            schema_version=versions["schema_version"],
            fresh_seconds=(fresh_seconds if fresh_seconds is not None else (policy.fresh_seconds if policy else default_fresh)),
            retain_seconds=(retain_seconds if retain_seconds is not None else (policy.retain_seconds if policy else default_retain)),
            query_task_id=query_task_id or None,
        )
        if bool((persisted or {}).get("stale_ignored")):
            return None
        _record_observation(result, persisted)
        return persisted
    except Exception as exc:
        # PostgreSQL is the source of truth. A successful device response is
        # not eligible for Redis projection if its durable fact could not be
        # committed.
        logger.warning("[IPLocatorV2] observation persistence failed (%s)", type(exc).__name__)
        return None


def _is_complete_full_snapshot(status: Any, records: Any) -> bool:
    """Require an explicit successful full-coverage marker before reconciling."""
    if not isinstance(status, dict):
        return False
    status_name = str(status.get("status") or "").strip().lower()
    coverage = str(status.get("coverage") or "").strip().lower()
    if status_name not in {"found", "not_found"} or coverage != "full":
        return False
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        return False
    return bool(records) if status_name == "found" else not records


def _configured_observation_retain_seconds(cache: Any, kind: str) -> int:
    try:
        policy = cache.policy(kind) if cache is not None else None
        if policy is not None:
            return max(15, int(policy.retain_seconds))
        from core.config import settings

        default_retain = 1800 if kind == "arp" else 900
        return max(15, int(getattr(settings, f"IP_LOCATOR_{kind.upper()}_RETAIN_SECONDS", default_retain)))
    except Exception:
        return 1800 if kind == "arp" else 900


def _snapshot_retain_seconds(cache: Any, kind: str, negative: bool) -> int:
    return 15 if negative else _configured_observation_retain_seconds(cache, kind)


def _snapshot_failure_reason(status: Any, records: Any) -> str:
    if not isinstance(status, dict):
        return "status_missing"
    status_name = str(status.get("status") or "").strip().lower()
    coverage = str(status.get("coverage") or "").strip().lower()
    if status_name in {"found", "not_found"}:
        if coverage != "full":
            return f"coverage_{coverage or 'unspecified'}"
        return "records_invalid"
    return status_name or "status_missing"


def _reconcile_full_snapshot_absences(
    *,
    tenant_id: str,
    scope_hash: str,
    network_domain_id: str,
    site_id: str,
    vrf: str,
    device_id: str,
    kind: str,
    records: list[dict[str, Any]],
    status: dict[str, Any],
    collected_at: str,
    query_task_id: str,
    retain_seconds: int,
    versions: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not _is_complete_full_snapshot(status, records):
        return {"applied": False, "reason": _snapshot_failure_reason(status, records)}
    try:
        from services.ip_locator_task_service import reconcile_locator_snapshot_absences

        return reconcile_locator_snapshot_absences(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf_name=vrf,
            device_id=device_id,
            observation_kind=kind,
            records=records,
            snapshot_status=status,
            collected_at=collected_at,
            query_task_id=query_task_id or None,
            action_version=str((versions or {}).get("action_version") or ""),
            parser_version=str((versions or {}).get("parser_version") or ""),
            schema_version=str((versions or {}).get("schema_version") or ""),
            retain_seconds=retain_seconds,
        )
    except Exception as exc:
        logger.warning("[IPLocatorV2] full snapshot reconciliation failed (%s)", type(exc).__name__)
        return None


def _find_fresh_observation(
    *,
    tenant_id: str,
    scope_hash: str,
    network_domain_id: str,
    site_id: str,
    vrf: str,
    device_id: str,
    kind: str,
    target_ip: str = "",
    target_mac: str = "",
    vlan_id: Any = None,
    versions: Mapping[str, str] | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        from services.ip_locator_task_service import find_locator_observation

        observation = find_locator_observation(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf_name=vrf,
            device_id=device_id,
            observation_kind=kind,
            target_ip=target_ip,
            target_mac=target_mac,
            vlan_id=vlan_id,
            action_version=(versions or {}).get("action_version"),
            parser_version=(versions or {}).get("parser_version"),
            schema_version=(versions or {}).get("schema_version"),
        )
        _record_observation(result, observation)
        return observation
    except Exception as exc:
        logger.debug("[IPLocatorV2] PostgreSQL observation lookup skipped (%s)", type(exc).__name__)
        return None


def _include_evidence_timestamp(result: dict[str, Any], collected_at: Any) -> None:
    if not collected_at:
        return
    current = result.get("evidence_collected_at")
    if not current:
        result["evidence_collected_at"] = str(collected_at)
        return
    current_age = _route_age_seconds(current)
    new_age = _route_age_seconds(collected_at)
    if new_age is not None and (current_age is None or new_age > current_age):
        result["evidence_collected_at"] = str(collected_at)


def _find_next_hop_device_candidates(
    conn: Any,
    next_hop: str,
    eligible_devices: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve every in-scope device matching a next-hop IP.

    The legacy helper uses ``fetchone`` across three projections, which can
    silently select the first device when overlapping management/loopback IPs
    exist. Keep the locator boundary explicit and let the caller report
    ambiguity instead of guessing.
    """
    if not next_hop or str(next_hop).strip().lower() in DIRECT_PROTOCOLS:
        return []
    eligible_ids = {str(device_id) for device_id in eligible_devices if str(device_id)}
    if not eligible_ids:
        return []
    placeholders = ", ".join("?" for _ in eligible_ids)
    allowed_ids = sorted(eligible_ids)
    ip_text = str(next_hop).strip()
    cidr_like = f"{ip_text}/%"
    queries = (
        (
            "SELECT id, hostname, role, platform, ip_address FROM devices "
            f"WHERE (TRIM(ip_address) = ? OR TRIM(ip_address) LIKE ?) AND id IN ({placeholders})",
            [ip_text, cidr_like, *allowed_ids],
        ),
        (
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM cmdb_device_interface_address_observations a "
            "JOIN cmdb_collection_snapshots s "
            "  ON s.device_id = a.device_id "
            " AND s.domain = 'interface_inventory' "
            " AND s.successful_generation = a.generation "
            "JOIN devices d ON a.device_id = d.id "
            f"WHERE host(a.ip_address) = ? AND d.id IN ({placeholders})",
            [ip_text, *allowed_ids],
        ),
        (
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM interfaces i JOIN devices d ON i.device_id = d.id "
            "WHERE ("
            "  COALESCE(NULLIF(TRIM(i.primary_ip), ''), NULLIF(TRIM(i.ip_address), '')) = ? "
            "  OR COALESCE(NULLIF(TRIM(i.primary_ip), ''), NULLIF(TRIM(i.ip_address), '')) LIKE ?"
            ") "
            f"AND d.id IN ({placeholders})",
            [ip_text, cidr_like, *allowed_ids],
        ),
        (
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM ip_addresses ip JOIN devices d ON ip.device_id = d.id "
            f"WHERE (TRIM(ip.address) = ? OR TRIM(ip.address) LIKE ?) AND d.id IN ({placeholders})",
            [ip_text, cidr_like, *allowed_ids],
        ),
        (
            "SELECT d.id, d.hostname, d.role, d.platform, d.ip_address "
            "FROM ip_inventory inv JOIN devices d ON inv.device_id = d.id "
            f"WHERE (TRIM(inv.ip) = ? OR TRIM(inv.ip) LIKE ?) AND d.id IN ({placeholders})",
            [ip_text, cidr_like, *allowed_ids],
        ),
    )
    matches: dict[str, dict[str, Any]] = {}
    for query, query_params in queries:
        try:
            rows = conn.execute(query, query_params).fetchall()
        except Exception:
            continue
        for raw in rows:
            item = dict(raw)
            device_id = str(item.get("id") or "")
            if device_id in eligible_ids and device_id in eligible_devices:
                # Prefer the authorized inventory record; database projections
                # only establish the address-to-ID relation.
                matches[device_id] = dict(eligible_devices[device_id])
    return [matches[device_id] for device_id in sorted(matches)]


def _brief_query_error(exc: Exception) -> str:
    """Summarize a CLI/route query exception without exposing credentials or internals."""
    text = f"{type(exc).__name__} {exc}".lower()
    if any(k in text for k in ("timeout", "timed out")):
        return "连接或命令超时"
    if any(k in text for k in ("auth", "permission denied", "login failed", "credential")):
        return "SSH 认证失败"
    if any(k in text for k in ("unsupported", "action_code", "not supported", "no published")):
        return "平台未配置路由查询动作"
    if any(k in text for k in ("refused", "unreachable", "no route to host", "eof", "reset by peer")):
        return "设备不可达或连接中断"
    return type(exc).__name__


def _fallback_direct_gateways_from_arp(
    conn: Any,
    target_ip: str,
    eligible_devices: dict[str, dict[str, Any]],
    vrf: str = "",
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Recover direct gateway candidates from current ARP tables when L3 route queries fail."""
    ip_text = str(target_ip or "").strip()
    if not ip_text or not eligible_devices:
        return []
    allowed_ids = sorted(str(dev_id) for dev_id in eligible_devices if str(dev_id))
    if not allowed_ids:
        return []
    placeholders = ", ".join("?" for _ in allowed_ids)
    hits: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    queries = (
        (
            "SELECT a.source_device_id AS device_id, a.interface_name AS interface, a.vlan_id AS vlan, a.observed_at AS last_updated "
            "FROM ipam_current_arp_observations a "
            f"WHERE TRIM(a.ip_address) = ? AND a.source_device_id IN ({placeholders}) "
            "ORDER BY a.observed_at DESC",
            [ip_text, *allowed_ids],
        ),
        (
            "SELECT device_id, interface, vlan, last_updated "
            "FROM arp_table "
            f"WHERE TRIM(ip_address) = ? AND device_id IN ({placeholders}) "
            "ORDER BY last_updated DESC",
            [ip_text, *allowed_ids],
        ),
    )
    for query, params in queries:
        try:
            rows = conn.execute(query, params).fetchall()
        except Exception:
            continue
        for raw in rows:
            item = dict(raw)
            dev_id = str(item.get("device_id") or "")
            if dev_id and dev_id in eligible_devices and dev_id not in hits:
                route_stub = {
                    "destination": f"{ip_text}/32",
                    "protocol": "direct",
                    "next_hop": "directly connected",
                    "interface": str(item.get("interface") or ""),
                    "source": "arp_fallback",
                    "vrf": vrf,
                    "last_updated": str(item.get("last_updated") or ""),
                }
                hits[dev_id] = (dict(eligible_devices[dev_id]), route_stub)
        if hits:
            break
    return [hits[dev_id] for dev_id in sorted(hits)]


def _log_trace_step(result: dict[str, Any] | None, message: str) -> None:
    """Append a human-readable step line to result['trace_steps'] for UI diagnostics."""
    if not isinstance(result, dict):
        return
    text = str(message or "").strip()
    if not text:
        return
    steps = result.setdefault("trace_steps", [])
    if len(steps) >= 120:
        return
    if steps and steps[-1] == text:
        return
    steps.append(text)


_PHYSICAL_MEMBER_TOKEN_RE = re.compile(
    r"\b((?:Ten-?GigabitEthernet|FortyGigE|HundredGigE|TwentyFiveGigE|GigabitEthernet|FastEthernet|"
    r"100GE|40GE|25GE|10GE|XGE|FGE|HGE|MGE|GE|Eth|Ethernet|Gi|Te|Fo|Hu|Fa)\d+(?:/\d+){1,3})\b",
    re.IGNORECASE,
)


def _lag_member_command(device: dict[str, Any], port: str) -> str:
    """Return a lightweight vendor CLI command to list physical member ports of a LAG."""
    norm = re.sub(r"\s+", "", legacy.normalize_interface_name(port))
    match = _LAG_NAME_RE.match(norm)
    if not match:
        return ""
    lag_num = match.group(1)
    plat = _normalise_platform(device)
    if plat in {"hp_comware", "h3c_comware", "h3c"} or "comware" in plat or "h3c" in plat:
        prefix = "Route-Aggregation" if norm.lower().startswith(("route-agg", "ragg")) else "Bridge-Aggregation"
        return f"display link-aggregation verbose {prefix}{lag_num}"
    if "huawei" in plat or "vrp" in plat:
        return f"display eth-trunk {lag_num}"
    if "cisco" in plat or "ruijie" in plat or "nxos" in plat:
        return f"show etherchannel {lag_num} summary"
    return ""


def _parse_lag_member_states(output: str, lag_norm: str = "") -> tuple[list[str], list[str]]:
    """Return positively selected members and unresolved member-state hints.

    Recognize Comware S/U, VRP Selected/Unselected or Up/Down, and IOS
    bundled (P) / nonforwarding flags. A bare interface token is not proof.
    """
    selected: dict[str, str] = {}
    unresolved: dict[str, str] = {}
    inactive: set[str] = set()
    lines = str(output or "").splitlines()
    has_local_section = any(re.match(r"^\s*Local\s*:\s*$", line, re.IGNORECASE) for line in lines)
    in_local_section = not has_local_section
    for line in lines:
        stripped = line.strip()
        # Comware's verbose output repeats physical member names in both
        # Local and Remote actor tables. Only the Local table carries this
        # device's S/U/I forwarding state; treating Remote rows as unknown
        # local observations incorrectly invalidates a selected member.
        if re.match(r"^Local\s*:\s*$", stripped, re.IGNORECASE):
            in_local_section = True
            continue
        if re.match(r"^Remote\s*:\s*$", stripped, re.IGNORECASE):
            in_local_section = False
            continue
        if has_local_section and not in_local_section:
            continue
        if not stripped or stripped.startswith(("Loadsharing", "Aggregate Interface", "Aggregation Mode", "System ID")):
            continue
        for match in _PHYSICAL_MEMBER_TOKEN_RE.finditer(stripped):
            raw_port = match.group(1)
            norm = legacy.normalize_interface_name(raw_port).lower()
            if not norm or norm == lag_norm or _LAG_NAME_RE.match(re.sub(r"\s+", "", norm)):
                continue
            tail = stripped[match.end():]
            # Comware marks the reference port (R), followed by S/U/I.
            tail = re.sub(r"^\s*\(R\)\s+", " ", tail)
            flag = re.match(r"^\s*\(([A-Za-z]+)\)", tail)
            word = re.match(r"^\s+([A-Za-z]+)\b", tail)
            marker = word.group(1).lower() if word else ""
            if flag:
                marker = flag.group(1)
                state = ("selected" if marker == "P" else
                         "inactive" if marker in {"D", "I", "s", "H", "w", "u", "f", "M"} else "unknown")
            else:
                state = ("selected" if marker in {"s", "selected", "up"} else
                         "inactive" if marker in {"u", "i", "unselected", "unselect", "down", "individual", "standby"}
                         else "unknown")
            if state == "selected":
                selected.setdefault(norm, raw_port)
            elif state == "inactive":
                inactive.add(norm)
            else:
                unresolved.setdefault(norm, raw_port)
    # Conflicting or unknown observations of the same port are not positive evidence.
    for norm in selected.keys() & (inactive | unresolved.keys()):
        unresolved[norm] = selected[norm]
    return (
        [name for norm, name in selected.items() if norm not in inactive and norm not in unresolved],
        list(unresolved.values()),
    )


def _parse_lag_member_ports(output: str, lag_norm: str = "") -> list[str]:
    return _parse_lag_member_states(output, lag_norm)[0]


def _lldp_interface_verbose_command(device: dict[str, Any], port: str) -> str:
    """Return a per-interface LLDP verbose/detail command for targeted neighbor lookup."""
    clean_port = str(port or "").strip()
    if not clean_port:
        return ""
    plat = _normalise_platform(device)
    if plat in {"hp_comware", "h3c_comware", "h3c"} or "comware" in plat or "h3c" in plat:
        # Expand common H3C abbreviations (XGE -> Ten-GigabitEthernet, GE -> GigabitEthernet)
        expanded = re.sub(r"^XGE(?=\d)", "Ten-GigabitEthernet", clean_port, flags=re.IGNORECASE)
        expanded = re.sub(r"^GE(?=\d)", "GigabitEthernet", expanded, flags=re.IGNORECASE)
        return f"display lldp neighbor-information interface {expanded} verbose"
    if "huawei" in plat or "vrp" in plat:
        return f"display lldp neighbor interface {clean_port}"
    if "cisco" in plat or "ruijie" in plat or "nxos" in plat:
        return f"show lldp neighbors {clean_port} detail"
    return ""


_EXPLICIT_NO_LLDP_NEIGHBOR_RE = re.compile(
    r"(?i)(?:there\s+is\s+no\s+neighbor\s+on\s+the\s+interface"
    r"|no\s+lldp\s+neighbor(?:s|\s+information)?\b"
    r"|info:\s*no\s+neighbor\b"
    r"|total\s+entries\s+displayed\s*:\s*0\b"
    r"|no\s+neighbors?\s+found\b"
    r"|\b0\s+neighbors?\b"
    r"|lldp\s+neighbor\s+information\s+is\s+empty)",
)


def _is_explicit_no_lldp_neighbor(output: str) -> bool:
    """Return True only when a device explicitly confirms 0 LLDP neighbors on the port."""
    text = str(output or "").strip()
    if not text:
        return False
    return bool(_EXPLICIT_NO_LLDP_NEIGHBOR_RE.search(text))


def _parse_lldp_verbose_neighbors(output: str, local_port: str) -> list[dict[str, Any]]:
    """Parse neighbor name, management IP, and remote port from per-interface LLDP verbose output."""
    text = str(output or "")
    if not text.strip():
        return []
    # Split multi-neighbor blocks if present
    blocks = re.split(r"(?im)^\s*(?:LLDP neighbor-information of port|Neighbor index\s*:|Chassis ID\s*:)", text)
    if len(blocks) <= 1:
        blocks = [text]
    neighbors: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for blk in blocks:
        if not blk.strip():
            continue
        sys_m = re.search(r"(?im)^\s*System\s+name\s*[:=]\s*([^\r\n]+)", blk)
        mgmt_m = re.search(
            r"(?im)^\s*Management\s+address(?:\s+value)?\s*[:=]\s*(\d{1,3}(?:\.\d{1,3}){3})",
            blk,
        )
        port_m = re.search(r"(?im)^\s*Port\s+ID\s*[:=]\s*([^\r\n]+)", blk)
        cap_m = re.search(r"(?im)^\s*System\s+capabilities\s+enabled\s*[:=]\s*([^\r\n]+)", blk)
        desc_m = re.search(r"(?im)^\s*System\s+description\s*[:=]\s*(?:([^\r\n]+)|\r?\n\s+([^\r\n]+))", blk)
        sys_name = sys_m.group(1).strip() if sys_m else ""
        mgmt_ip = mgmt_m.group(1).strip() if mgmt_m else ""
        remote_port = port_m.group(1).strip() if port_m else ""
        capabilities = cap_m.group(1).strip() if cap_m else ""
        sys_desc = ((desc_m.group(1) or desc_m.group(2) or "").strip()) if desc_m else ""
        if not sys_name and not mgmt_ip:
            continue
        key = (sys_name.lower(), mgmt_ip)
        if key in seen:
            continue
        seen.add(key)
        neighbors.append({
            "local_port": local_port,
            "neighbor_name": sys_name or mgmt_ip,
            "neighbor_ip": mgmt_ip,
            "neighbor_port": remote_port,
            "capabilities": capabilities,
            "system_description": sys_desc,
            "evidence": "lldp_interface_verbose",
        })
    return neighbors


def _can_run_live_cli(device: Mapping[str, Any]) -> bool:
    """Return True when live CLI commands can be executed for ``device`` without hanging on dead probes."""
    send_fn = getattr(legacy, "_send_command", None)
    if not callable(send_fn):
        return False
    # Allow monkeypatched / test stubs regardless of credential fields
    if getattr(send_fn, "__module__", "") != "services.ip_locator_service":
        return True
    try:
        from services.ip_locator_session_pool import get_active_locator_session

        if get_active_locator_session(dict(device)) is not None:
            return True
    except Exception:
        pass
    has_primary = bool(
        (device.get("_ssh_username") or device.get("username"))
        and (device.get("_ssh_password") or device.get("password"))
    )
    has_fallback = any(all(pair) for pair in (device.get("_ssh_fallback_credentials") or []))
    return has_primary or has_fallback


def _expand_lag_member_ports_live(
    conn: Any,
    device: dict[str, Any],
    port: str,
    *,
    result: dict[str, Any] | None = None,
    force_refresh: bool = False,
    live_query: Any = None,
) -> tuple[set[str], list[str], bool]:
    """Expand a LAG to physical members via DB first, then live CLI if DB has no members.

    Returns ``(expanded_normalized_ports, physical_display_names, members_resolved)``.
    """
    device_id = str(device.get("id") or "")
    label = _device_label(device)
    normalized = legacy.normalize_interface_name(port).lower()
    is_lag = bool(_LAG_NAME_RE.match(re.sub(r"\s+", "", normalized)))
    expanded = _expand_lag_member_ports(conn, device_id, port)
    physical_norms = sorted(p for p in expanded if p != normalized and not _LAG_NAME_RE.match(re.sub(r"\s+", "", p)))
    if not is_lag:
        return expanded, [port] if port else [], True

    # Secondary DB fallback: inspect topology_links.members_json for this LAG name
    if not physical_norms and conn is not None and device_id:
        try:
            rows = conn.execute(
                """SELECT source_device_id, target_device_id, source_aggregation_name, target_aggregation_name, members_json
                     FROM topology_links
                    WHERE (source_device_id = ? OR target_device_id = ?)
                      AND members_json IS NOT NULL""",
                (device_id, device_id),
            ).fetchall()
            for raw in rows:
                row = dict(raw)
                for side in ("source", "target"):
                    if str(row.get(f"{side}_device_id") or "") != device_id:
                        continue
                    agg_norm = legacy.normalize_interface_name(str(row.get(f"{side}_aggregation_name") or "")).lower()
                    if agg_norm != normalized:
                        continue
                    raw_m = row.get("members_json")
                    m_list = json.loads(raw_m) if isinstance(raw_m, str) else list(raw_m or [])
                    for m in m_list:
                        if not isinstance(m, Mapping):
                            continue
                        for mk in (f"{side}_port", f"{side}_port_normalized", f"{side}_interface"):
                            mv = legacy.normalize_interface_name(str(m.get(mk) or "")).lower()
                            if mv and mv != normalized:
                                expanded.add(mv)
        except Exception:
            pass
        physical_norms = sorted(p for p in expanded if p != normalized and not _LAG_NAME_RE.match(re.sub(r"\s+", "", p)))

    if physical_norms and not force_refresh:
        _log_trace_step(result, f"[{label}] 聚合口 {port} 展开成员物理接口: {', '.join(physical_norms)}")
        return expanded, physical_norms, True

    # Live CLI fallback: run lightweight vendor LAG member command
    cmd = _lag_member_command(device, port)
    if cmd and _can_run_live_cli(device) and callable(live_query):
        try:
            output = live_query(cmd)
            parsed_members = _parse_lag_member_ports(str(output or ""), lag_norm=normalized)
            if parsed_members:
                if force_refresh:
                    expanded = {normalized}
                for mp in parsed_members:
                    expanded.add(legacy.normalize_interface_name(mp).lower())
                _log_trace_step(result, f"[{label}] 聚合成员查询 `{cmd}` 返回成员: {', '.join(parsed_members)}")
                _log_trace_step(result, f"[{label}] 聚合接口 {port} 不执行 LLDP 查询，仅查询成员物理接口")
                return expanded, parsed_members, True
            _log_trace_step(result, f"[{label}] 聚合成员查询 `{cmd}` 未返回物理成员接口")
        except Exception as exc:
            _log_trace_step(result, f"[{label}] 聚合成员查询 `{cmd}` 失败（{_brief_query_error(exc)}）")
            logger.debug("[IPLocatorV2] live LAG member query failed for %s/%s: %s", label, port, exc)

    if isinstance(result, dict):
        result.setdefault("coverage_gaps", []).append(f"neighbor_parse_incomplete:{device_id}:lag_members")
    if physical_norms and force_refresh:
        # Stale members are hints only. Do not query them as current evidence.
        return {normalized}, [], False
    return expanded, [], False


_LAG_NAME_RE = re.compile(
    r"^(?:eth-?trunk|port-?channel|po|bridge-?aggregation|bagg|route-?aggregation|ragg|ae|agg)(\d+)$",
    re.IGNORECASE,
)


def _expand_lag_member_ports(conn: Any, device_id: str, port: str) -> set[str]:
    """Expand a logical LAG interface (Eth-Trunk/Port-Channel/BAGG) to physical member ports."""
    normalized = legacy.normalize_interface_name(port).lower()
    expanded: set[str] = {normalized} if normalized else set()
    if not normalized or conn is None or not device_id:
        return expanded
    lag_match = _LAG_NAME_RE.match(re.sub(r"\s+", "", normalized))
    lag_num = int(lag_match.group(1)) if lag_match else None
    try:
        if_rows = conn.execute(
            """SELECT id, interface_name, parent_interface_id, channel_group
                 FROM interfaces
                WHERE device_id = ?""",
            (device_id,),
        ).fetchall()
    except Exception:
        if_rows = []
    parent_ids: set[str] = set()
    parsed_rows = [dict(r) if isinstance(r, Mapping) or hasattr(r, "keys") else {} for r in if_rows]
    for r in parsed_rows:
        r_norm = legacy.normalize_interface_name(str(r.get("interface_name") or "")).lower()
        if r_norm == normalized and r.get("id"):
            parent_ids.add(str(r["id"]))
    for r in parsed_rows:
        r_norm = legacy.normalize_interface_name(str(r.get("interface_name") or "")).lower()
        if not r_norm:
            continue
        p_id = str(r.get("parent_interface_id") or "")
        cg = r.get("channel_group")
        if (p_id and p_id in parent_ids) or (
            lag_num is not None and cg is not None and str(cg).strip().isdigit() and int(cg) == lag_num
        ):
            expanded.add(r_norm)
    return expanded


def _topology_neighbors(conn: Any, device_id: str, port: str) -> list[dict[str, Any]]:
    """Return all active topology candidates for a canonical local port (with LAG member expansion)."""
    normalized = legacy.normalize_interface_name(port).lower()
    if not normalized:
        return []
    wanted_ports = _expand_lag_member_ports(conn, device_id, port)
    try:
        from core.config import settings

        topology_fresh_seconds = int(getattr(settings, "IP_LOCATOR_TOPOLOGY_FRESH_SECONDS", 172800))
    except Exception:
        topology_fresh_seconds = 172800
    matches: list[dict[str, Any]] = []
    try:
        rows = conn.execute(
            """SELECT * FROM topology_links
               WHERE (source_device_id = ? OR target_device_id = ?)
                 AND COALESCE(status, 'up') NOT IN ('down', 'stale', 'inactive', 'deleted')""",
            (device_id, device_id),
        ).fetchall()
    except Exception:
        rows = []
    for raw in rows:
        row = dict(raw)
        observed_at = row.get("last_seen") or row.get("updated_at")
        observed_age = _route_age_seconds(observed_at)
        if observed_age is None or observed_age > topology_fresh_seconds:
            continue
        for side, other in (("source", "target"), ("target", "source")):
            if str(row.get(f"{side}_device_id") or "") != str(device_id):
                continue
            candidates = {
                legacy.normalize_interface_name(str(row.get(f"{side}_port") or "")).lower(),
                str(row.get(f"{side}_port_normalized") or "").strip().lower(),
                legacy.normalize_interface_name(str(row.get(f"{side}_aggregation_name") or "")).lower(),
            }
            raw_members = row.get("members_json")
            if raw_members:
                try:
                    members_list = json.loads(raw_members) if isinstance(raw_members, str) else list(raw_members)
                except Exception:
                    members_list = []
                for member in members_list or []:
                    if not isinstance(member, Mapping):
                        continue
                    for mk in (f"{side}_port", f"{side}_port_normalized", f"{side}_interface"):
                        mv = legacy.normalize_interface_name(str(member.get(mk) or "")).lower()
                        if mv:
                            candidates.add(mv)
            candidates.discard("")
            if not (wanted_ports & candidates):
                continue
            neighbor_id = str(row.get(f"{other}_device_id") or "")
            if not neighbor_id or neighbor_id == str(device_id):
                continue
            matches.append({
                "neighbor_id": neighbor_id,
                "neighbor_name": row.get(f"{other}_hostname") or neighbor_id,
                "neighbor_port": row.get(f"{other}_port") or row.get(f"{other}_port_normalized") or "",
                "evidence": row.get("discovery_source") or "topology",
                "confidence": float(row.get("confidence") or 0),
                "last_seen": row.get("last_seen") or row.get("updated_at") or "",
            })
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for item in matches:
        unique.setdefault((str(item["neighbor_id"]), str(item["neighbor_port"])), item)
    return sorted(unique.values(), key=lambda item: (-float(item.get("confidence") or 0), str(item["neighbor_id"])))


def _lldp_neighbors(
    device: dict[str, Any],
    port: str,
    *,
    records: Any = None,
    source_status: dict[str, Any] | None = None,
    member_ports: Iterable[str] | None = None,
    all_ports: bool = False,
) -> list[dict[str, Any]]:
    """Normalize LLDP neighbors for one local port, or all local ports when requested."""
    if records is None:
        try:
            records = legacy._collect_lldp_from_device(device)
        except Exception as exc:
            logger.debug("[IPLocatorV2] neighbor CLI fallback failed (%s)", type(exc).__name__)
            return _LocatorNeighborRecords([], {"status": "query_failed"})
    status = dict(
        source_status
        or getattr(records, "status", {})
        or {}
    )
    if str(status.get("status") or "").lower() in {
        "unsupported", "query_failed", "parse_incomplete", "parse_failed",
        "unsupported_command", "truncated", "lldp_disabled", "command_failed",
    }:
        return _LocatorNeighborRecords([], status)
    wanted_ports = set() if all_ports else {legacy.normalize_interface_name(port).lower()}
    if member_ports and not all_ports:
        wanted_ports.update(
            legacy.normalize_interface_name(str(mp)).lower()
            for mp in member_ports
            if str(mp or "").strip()
        )
    wanted_ports.discard("")
    result = []
    for item in records or []:
        local = legacy.normalize_interface_name(item.get("local_interface") or "").lower()
        if (not all_ports and local not in wanted_ports) or not item.get("neighbor"):
            continue
        normalized = {
            "neighbor_id": item.get("neighbor_id") or "",
            "neighbor_name": item.get("neighbor") or "",
            "neighbor_port": item.get("neighbor_port") or "",
            "neighbor_ip": item.get("neighbor_ip") or "",
            "evidence": item.get("evidence") or "lldp_cli",
            "confidence": 0.6,
            "protocol": item.get("protocol") or "",
        }
        if all_ports:
            normalized["local_interface"] = item.get("local_interface") or ""
        result.append(normalized)
    return _LocatorNeighborRecords(
        result,
        {
            **status,
            "status": "found" if result else "not_found",
            "record_count": len(result),
        },
    )


def _snapshot_cache_is_after_latest_attempt(collected_at: Any, marker: Mapping[str, Any] | None) -> bool:
    if not isinstance(marker, Mapping):
        return True
    state = str(marker.get("state") or "")
    cutoff = (
        marker.get("completed_at")
        if state == "complete"
        else marker.get("started_at")
        if state in {"collecting", "failed"}
        else None
    )
    if not cutoff:
        return True
    collected_age = _route_age_seconds(collected_at)
    cutoff_age = _route_age_seconds(cutoff)
    return collected_age is not None and cutoff_age is not None and collected_age <= cutoff_age


def _snapshot_is_newer(candidate_at: Any, current_at: Any) -> bool:
    candidate_age = _route_age_seconds(candidate_at)
    current_age = _route_age_seconds(current_at)
    return candidate_age is not None and (current_age is None or candidate_age < current_age)


def _record_topology_snapshot_dependency(result: dict[str, Any], marker: Mapping[str, Any]) -> None:
    manifest = result.get("dependency_manifest")
    if not isinstance(manifest, dict):
        return
    try:
        from services.topology_lldp_snapshot_service import snapshot_dependency

        dependency = snapshot_dependency(marker)
    except Exception:
        return
    dependencies = manifest.setdefault("topology_snapshots", [])
    if not isinstance(dependencies, list):
        dependencies = []
        manifest["topology_snapshots"] = dependencies
    if dependency not in dependencies:
        dependencies.append(dependency)


def _leased_lag_member_query(
    device: dict[str, Any], command: str, *, port: str,
    scope: dict[str, Any], scope_hash: str, target_ip: str,
    force_refresh: bool, durable_run_id: str, run_owner_id: str,
    cancel_check: Any, result: dict[str, Any], deadline: float,
) -> str:
    """Share the same durable task and exclusive SSH lease as other CLI reads."""
    remaining = deadline - time.monotonic()
    if remaining <= 0 or (callable(cancel_check) and cancel_check()):
        raise TimeoutError("locator aggregation query budget exhausted")
    target = {"snapshot": "lag_members", "port": legacy.normalize_interface_name(port).lower(),
              "command": command, "platform": _normalise_platform(device)}
    raw = _run_cli_with_device_lease(
        device, "interface", lambda: legacy._send_command(device, command, force_refresh=True),
        owner_id=f"{result.get('run_id')}:lag-members",
        task_context=_cli_task_context(
            device=device, scope=scope, scope_hash=scope_hash, target_ip="",
            operation="interface", force_refresh=force_refresh,
            durable_run_id=durable_run_id, run_owner_id=run_owner_id,
            bridge_domain=f"lag-members:{target['port']}", target=target, cancel_check=cancel_check,
        ),
        wait_seconds=max(1, min(30, int(remaining))),
    )
    value, collected_at, task_id, _ = _cli_result_parts(raw)
    if not collected_at or time.monotonic() >= deadline:
        raise TimeoutError("locator aggregation query has no valid timestamp or exceeded deadline")
    members, unresolved = _parse_lag_member_states(str(value or ""), target["port"])
    if unresolved:
        result["coverage_gaps"].append(f"lag_member_state_unverified:{device['id']}:{target['port']}")
    if not members:
        return ""
    observation = _persist_observation(
        tenant_id=str(scope.get("tenant_id") or "tenant-default"), scope_hash=scope_hash,
        network_domain_id=str(scope.get("network_domain_id") or ""),
        site_id=str(scope.get("site_id") or ""), vrf=str(scope.get("vrf") or "default"),
        device_id=str(device["id"]), kind="interface",
        bridge_domain=f"lag-members:{target['port']}", records={"members": members, "unresolved_members": unresolved},
        collected_at=collected_at, query_task_id=task_id, result=result,
        device=device, target=target, fresh_seconds=120, retain_seconds=120,
    )
    if not observation:
        result["coverage_gaps"].append(f"observation_persist_failed:{device['id']}:lag_members")
        return ""
    _include_evidence_timestamp(result, collected_at)
    return str(value or "")


def _h3c_interface_config_command(device: Mapping[str, Any], port: str) -> str:
    """Return a read-only H3C command for confirming a physical access port."""
    plat = _normalise_platform(device)
    if not (plat in {"hp_comware", "h3c_comware", "h3c"} or "comware" in plat or "h3c" in plat):
        return ""
    clean_port = re.sub(r"\s+", "", str(port or ""))
    if not clean_port or not _PHYSICAL_MEMBER_TOKEN_RE.fullmatch(clean_port):
        return ""
    expanded = re.sub(r"^XGE(?=\d)", "Ten-GigabitEthernet", clean_port, flags=re.IGNORECASE)
    expanded = re.sub(r"^GE(?=\d)", "GigabitEthernet", expanded, flags=re.IGNORECASE)
    return f"display current-configuration interface {expanded}"


def _parse_h3c_interface_config(output: str, expected_port: str, vlan_id: Any) -> dict[str, Any]:
    """Accept only explicit Comware interface config matching the learned VLAN."""
    text = str(output or "")
    expected_norm = legacy.normalize_interface_name(expected_port).lower()
    headers = list(re.finditer(r"(?im)^\s*interface\s+([^\r\n]+?)\s*$", text))
    selected_block = ""
    for index, header in enumerate(headers):
        header_norm = legacy.normalize_interface_name(header.group(1).strip()).lower()
        if header_norm != expected_norm:
            continue
        block_end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        selected_block = text[header.end():block_end]
        break
    if not selected_block:
        return {
            "mode": "unknown",
            "is_access": False,
            "is_trunk": False,
            "access_evidence": [],
            "reason": "interface_scope_unconfirmed",
        }

    text = selected_block
    link_match = re.search(r"(?im)^\s*port\s+link-type\s+(access|trunk|hybrid)\b", text)
    access_vlan_match = re.search(r"(?im)^\s*port\s+access\s+vlan\s+(\d+)\b", text)
    mode = link_match.group(1).casefold() if link_match else ""
    if mode in {"trunk", "hybrid"}:
        return {
            "mode": mode,
            "is_access": False,
            "is_trunk": True,
            "access_evidence": [f"live_config:port_link_type_{mode}"],
            "reason": "non_access_mode",
        }

    # `port access vlan` is valid on a Comware access interface and also
    # appears when the default access link type is omitted from config.
    if not mode and access_vlan_match:
        mode = "access"
    if mode != "access":
        return {
            "mode": mode or "unknown",
            "is_access": False,
            "is_trunk": False,
            "access_evidence": [],
            "reason": "mode_unconfirmed",
        }

    try:
        target_vlan = int(str(vlan_id).strip())
    except (TypeError, ValueError, OverflowError):
        target_vlan = None
    # Comware's default access VLAN is 1 when access mode is explicit and no
    # `port access vlan` override is present.
    access_vlan = int(access_vlan_match.group(1)) if access_vlan_match else 1
    if target_vlan != access_vlan:
        return {
            "mode": "access",
            "access_vlan": access_vlan,
            "is_access": False,
            "is_trunk": False,
            "access_evidence": [],
            "reason": "vlan_mismatch",
        }

    evidence = ["live_config:port_link_type_access" if link_match else "live_config:port_access_vlan"]
    if access_vlan_match:
        evidence.append(f"live_config:access_vlan_{access_vlan}")
    else:
        evidence.append("live_config:default_access_vlan_1")
    return {
        "mode": "access",
        "access_vlan": access_vlan,
        "is_access": True,
        "is_trunk": False,
        "access_evidence": evidence,
        "reason": "access_vlan_confirmed",
    }


def _query_h3c_interface_config(
    device: dict[str, Any],
    port: str,
    vlan_id: Any,
    *,
    scope: dict[str, Any],
    scope_hash: str,
    target_mac: str,
    durable_run_id: str,
    run_owner_id: str,
    cancel_check: Any,
    result: dict[str, Any],
    deadline: float,
) -> tuple[str, dict[str, Any]]:
    """Read one physical port's current Comware config under the locator lease."""
    command = _h3c_interface_config_command(device, port)
    if not command:
        return "", {
            "mode": "unknown",
            "is_access": False,
            "is_trunk": False,
            "access_evidence": [],
            "reason": "unsupported_interface",
        }
    remaining = deadline - time.monotonic()
    if remaining <= 0 or (callable(cancel_check) and cancel_check()):
        raise TimeoutError("locator interface-config query budget exhausted")

    normalized_port = legacy.normalize_interface_name(port).lower()
    target = {
        "snapshot": "terminal_port_config",
        "port": normalized_port,
        "platform": _normalise_platform(device),
        "command": command,
        "vlan_id": str(vlan_id or ""),
    }
    raw = _run_cli_with_device_lease(
        device,
        "interface",
        lambda: legacy._send_command(device, command, force_refresh=True),
        owner_id=f"{result.get('run_id')}:terminal-port-config",
        task_context=_cli_task_context(
            device=device,
            scope=scope,
            scope_hash=scope_hash,
            target_ip="",
            target_mac=target_mac,
            vlan_id=vlan_id,
            operation="interface",
            force_refresh=True,
            durable_run_id=durable_run_id,
            run_owner_id=run_owner_id,
            bridge_domain=f"terminal-port-config:{normalized_port}:{vlan_id or ''}",
            target=target,
            cancel_check=cancel_check,
        ),
        wait_seconds=max(1, min(30, int(remaining))),
    )
    output, collected_at, _, _ = _cli_result_parts(raw)
    if not collected_at or time.monotonic() >= deadline:
        raise TimeoutError("locator interface-config query has no valid timestamp or exceeded deadline")
    _include_evidence_timestamp(result, collected_at)
    return command, _parse_h3c_interface_config(str(output or ""), port, vlan_id)


def _load_lldp_snapshot(
    device: dict[str, Any],
    port: str,
    *,
    cache: Any,
    scope: dict[str, Any],
    scope_hash: str,
    tenant_id: str,
    target_ip: str,
    network_domain_id: str,
    site_id: str,
    vrf: str,
    force_refresh: bool,
    durable_run_id: str,
    run_owner_id: str,
    cancel_check: Any,
    result: dict[str, Any],
    wait_seconds: int,
    expanded_member_ports: set[str] | None = None,
    physical_member_names: list[str] | None = None,
    all_ports: bool = False,
) -> tuple[list[dict[str, Any]], str, str, dict[str, Any]]:
    """Reuse a complete topology snapshot before falling back to device CLI."""
    device_id = str(device.get("id") or "")
    snapshot_deadline = time.monotonic() + max(1, wait_seconds)
    key = _cache_key(cache, "topology", scope_hash, device_id, "full")
    neighbor_target = {
        "snapshot": "full",
        "platform": _normalise_platform(device),
        "profile_id": str(device.get("platform_profile_id") or ""),
    }
    neighbor_versions = _pipeline_versions("neighbor", device, neighbor_target)
    snapshot: list[dict[str, Any]] = []
    collected_at = ""
    task_id = ""
    snapshot_status: dict[str, Any] = {}
    loaded = False
    negative = False
    shared_marker: dict[str, Any] | None = None
    shared_dependency_marker: Mapping[str, Any] | None = None
    shared_selected = False
    pending_invalidation = _pending_fact_invalidation(scope_hash, target_ip)

    if not force_refresh:
        try:
            from services.topology_lldp_snapshot_service import (
                get_lldp_snapshot_marker,
                load_complete_lldp_snapshot,
            )

            shared_marker = get_lldp_snapshot_marker(device_id)
            if shared_marker and not pending_invalidation:
                shared = load_complete_lldp_snapshot(
                    device,
                    cache=cache,
                    marker=shared_marker,
                )
                if shared:
                    snapshot = list(shared.get("neighbors") or [])
                    collected_at = str(shared.get("collected_at") or "")
                    snapshot_status = {
                        "status": "found" if snapshot else "not_found",
                        "coverage": "full",
                        "source": "topology_collector",
                    }
                    loaded = True
                    shared_selected = True
                    shared_dependency_marker = shared.get("marker") or shared_marker
                    shared_source = str(shared.get("source") or "postgres")
                    _set_cache_source(
                        result,
                        "topology",
                        device,
                        shared_source,
                        vrf=vrf,
                        variant="shared_snapshot",
                        redis_write_attempted=shared.get("redis_write_attempted") is True,
                        redis_write_ack=shared.get("redis_written"),
                    )
        except Exception as exc:
            logger.debug("[IPLocatorV2] shared topology snapshot unavailable (%s)", type(exc).__name__)

    if (
        cache is not None
        and key
        and not force_refresh
        and not pending_invalidation
    ):
        candidate_result = dict(result)
        candidate_manifest = dict(result.get("dependency_manifest") or {})
        candidate_manifest["observations"] = list(candidate_manifest.get("observations") or [])
        candidate_result["dependency_manifest"] = candidate_manifest
        cached = cache.get_json(key)
        cached = _cached_observation_is_current(
            cached,
            expected_versions=neighbor_versions,
            result=candidate_result,
            cache=cache,
            kind="topology",
        )
        cached_at = str(cached.get("collected_at") or "") if isinstance(cached, dict) else ""
        cached_negative = bool(cached.get("negative")) if isinstance(cached, dict) else False
        if (
            isinstance(cached, dict)
            and cached_at
            and _snapshot_cache_is_after_latest_attempt(cached_at, shared_marker)
            and cache.is_fresh("negative" if cached_negative else "topology", cached_at)
            and (not loaded or _snapshot_is_newer(cached_at, collected_at))
        ):
            snapshot = list(cached.get("neighbors") or [])
            collected_at = cached_at
            negative = cached_negative
            snapshot_status = {"status": "not_found" if negative else "found"}
            loaded = True
            shared_selected = False
            for observation in candidate_manifest.get("observations") or []:
                _record_observation(result, observation)
            _set_cache_source(
                result,
                "topology",
                device,
                "negative_redis" if negative else "redis",
                vrf=vrf,
                variant="port_neighbor",
            )

    if not force_refresh and not pending_invalidation:
        observation = _find_fresh_observation(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf=vrf,
            device_id=device_id,
            kind="neighbor",
            versions=neighbor_versions,
            result=None if loaded else result,
        )
        if observation:
            stored = observation.get("records") or []
            observation_at = str(observation.get("collected_at") or "")
            observation_negative = not stored or (isinstance(stored, dict) and bool(stored.get("not_found")))
            if (
                observation_at
                and _snapshot_cache_is_after_latest_attempt(observation_at, shared_marker)
                and (not loaded or _snapshot_is_newer(observation_at, collected_at))
            ):
                snapshot = list(stored) if isinstance(stored, list) else []
                collected_at = observation_at
                negative = observation_negative
                snapshot_status = {"status": "not_found" if negative else "found"}
                loaded = True
                if shared_selected:
                    shared_selected = False
                _record_observation(result, observation)
                redis_write_attempted = _redis_write_configured(cache, key)
                redis_write_ack = None
                if cache is not None and key:
                    redis_write_ack = cache.set_json(
                        key,
                        _fenced_observation_payload(
                            result,
                            {"negative": negative, "neighbors": snapshot, "collected_at": collected_at},
                            observation,
                        ),
                        kind="negative" if negative else "topology",
                        collected_at=collected_at,
                        retain_seconds=15 if negative else None,
                    ) is True
                _set_cache_source(
                    result,
                    "topology",
                    device,
                    "negative_postgres" if negative else "postgres",
                    vrf=vrf,
                    variant="port_neighbor",
                    redis_write_attempted=redis_write_attempted,
                    redis_write_ack=redis_write_ack,
                )

    if not loaded:
        collect_full_neighbors = getattr(legacy, "_collect_lldp_from_device", None)
        if not callable(collect_full_neighbors):
            return [], "", "", {"status": "unsupported", "error_code": "NEIGHBOR_ACTION_UNSUPPORTED"}
        query = _run_cli_with_device_lease(
            device,
            "neighbor",
            lambda: collect_full_neighbors(device),
            owner_id=f"{result.get('run_id')}:neighbor",
            task_context=_cli_task_context(
                device=device,
                scope=scope,
                scope_hash=scope_hash,
                target_ip="",
                operation="neighbor",
                force_refresh=force_refresh,
                durable_run_id=durable_run_id,
                run_owner_id=run_owner_id,
                target=neighbor_target,
                cancel_check=cancel_check,
            ),
            wait_seconds=max(1, min(30, int(wait_seconds))),
        )
        value, collected_at, task_id, snapshot_status = _cli_result_parts(query)
        snapshot = list(value or [])
        if not snapshot_status.get("status"):
            snapshot_status = {
                "status": "found" if snapshot else "not_found",
            }
        status_name = str(snapshot_status.get("status") or "").strip().lower()
        coverage = str(snapshot_status.get("coverage") or "").strip().lower()
        full_snapshot_failed = status_name not in {"found", "not_found"} or (bool(coverage) and coverage != "full")
        result["queried_devices"]["lldp"].append(_device_label(device))
        if not full_snapshot_failed:
            collected_at = collected_at or _now_iso()
            negative = status_name == "not_found" or not snapshot
            persisted = _persist_observation(
                tenant_id=tenant_id,
                scope_hash=scope_hash,
                network_domain_id=network_domain_id,
                site_id=site_id,
                vrf=vrf,
                device_id=device_id,
                kind="neighbor",
                records=snapshot,
                coverage="full",
                collected_at=collected_at,
                query_task_id=task_id,
                fresh_seconds=15 if negative else None,
                retain_seconds=15 if negative else None,
                result=result,
                device=device,
                target=neighbor_target,
            )
            if not persisted:
                result["coverage_gaps"].append(f"observation_persist_failed:{device_id}:neighbor")
                return [], collected_at, task_id, {"status": "query_failed", "error_code": "OBSERVATION_PERSIST_FAILED"}
            redis_write_attempted = _redis_write_configured(cache, key)
            redis_write_ack = None
            if cache is not None and key:
                redis_write_ack = cache.set_json(
                    key,
                    _fenced_observation_payload(
                        result,
                        {"negative": negative, "neighbors": snapshot, "collected_at": collected_at},
                        persisted,
                    ),
                    kind="negative" if negative else "topology",
                    collected_at=collected_at,
                    retain_seconds=15 if negative else None,
                ) is True
            _set_cache_source(
                result,
                "topology",
                device,
                "negative_cli" if negative else "cli",
                vrf=vrf,
                variant="full_snapshot",
                redis_write_attempted=redis_write_attempted,
                redis_write_ack=redis_write_ack,
            )
    else:
        full_snapshot_failed = False

    if shared_selected and shared_dependency_marker:
        _record_topology_snapshot_dependency(result, shared_dependency_marker)

    member_ports: set[str] | None = (
        set(expanded_member_ports)
        if expanded_member_ports is not None
        else set() if all_ports else None
    )
    phys_ports: list[str] = (
        list(physical_member_names)
        if physical_member_names is not None
        else []
    )
    if not all_ports and (member_ports is None or physical_member_names is None):
        try:
            lag_conn = get_db_connection()
            try:
                member_ports, phys_ports, _ = _expand_lag_member_ports_live(
                    lag_conn, device, port, result=result, force_refresh=force_refresh,
                    live_query=lambda command: _leased_lag_member_query(
                        device, command, port=port, scope=scope, scope_hash=scope_hash,
                        target_ip=target_ip, force_refresh=force_refresh,
                        durable_run_id=durable_run_id, run_owner_id=run_owner_id,
                        cancel_check=cancel_check, result=result, deadline=snapshot_deadline,
                    ),
                )
            finally:
                lag_conn.close()
        except Exception:
            if member_ports is None:
                member_ports = None
            if not phys_ports and port and not _LAG_NAME_RE.match(re.sub(r"\s+", "", legacy.normalize_interface_name(port).lower())):
                phys_ports = [port]

    selected = (
        []
        if full_snapshot_failed
        else _lldp_neighbors(
            device,
            port,
            records=snapshot,
            source_status=snapshot_status,
            member_ports=member_ports,
            all_ports=all_ports,
        )
    )
    should_try_per_port_lldp = (
        not all_ports
        and not selected
        and bool(phys_ports)
        and _can_run_live_cli(device)
    )
    if should_try_per_port_lldp:
        # A successful full-device snapshot can still omit this target port.
        # Query the unmatched physical port(s) before treating the path as empty.
        label = _device_label(device)
        member_budget = 16
        member_deadline = snapshot_deadline
        distinct_ports = list(dict.fromkeys(phys_ports))
        incomplete = len(distinct_ports) > member_budget
        by_neighbor = {}
        member_timestamps: list[str] = []
        confirmed_empty_ports = 0
        for phys_port in distinct_ports[:member_budget]:
            if time.monotonic() >= member_deadline or (callable(cancel_check) and cancel_check()):
                incomplete = True
                break
            lldp_cmd = _lldp_interface_verbose_command(device, phys_port)
            if not lldp_cmd:
                incomplete = True
                continue
            _log_trace_step(result, f"[{label}] 开始查询接口 {phys_port} 的 LLDP")
            try:
                port_identity = legacy.normalize_interface_name(phys_port).lower()
                port_target = {"snapshot": "port", "port": port_identity,
                               "platform": _normalise_platform(device), "command": lldp_cmd}
                query = _run_cli_with_device_lease(
                    device, "neighbor",
                    lambda cmd=lldp_cmd: legacy._send_command(device, cmd, force_refresh=True),
                    owner_id=f"{result.get('run_id')}:neighbor-port",
                    task_context=_cli_task_context(
                        device=device, scope=scope, scope_hash=scope_hash, target_ip="",
                        operation="neighbor", force_refresh=force_refresh,
                        durable_run_id=durable_run_id, run_owner_id=run_owner_id,
                        bridge_domain=f"lldp-port:{port_identity}",
                        target=port_target, cancel_check=cancel_check,
                    ),
                    wait_seconds=max(1, min(30, int(member_deadline - time.monotonic()))),
                )
                lldp_out, port_at, port_task_id, _ = _cli_result_parts(query)
                parsed_neighbors = _parse_lldp_verbose_neighbors(str(lldp_out or ""), phys_port)
                explicit_empty = (not parsed_neighbors) and _is_explicit_no_lldp_neighbor(str(lldp_out or ""))
                if not port_at:
                    incomplete = True
                    continue
                persisted = _persist_observation(
                    tenant_id=tenant_id, scope_hash=scope_hash,
                    network_domain_id=network_domain_id, site_id=site_id, vrf=vrf,
                    device_id=device_id, kind="neighbor", bridge_domain=f"lldp-port:{port_identity}",
                    records=parsed_neighbors, coverage="targeted" if (parsed_neighbors or explicit_empty) else "partial",
                    collected_at=port_at, query_task_id=port_task_id,
                    result=result, device=device, target=port_target,
                )
                if not persisted:
                    incomplete = True
                    result["coverage_gaps"].append(f"observation_persist_failed:{device_id}:neighbor:{port_identity}")
                else:
                    _include_evidence_timestamp(result, port_at)
                if parsed_neighbors:
                    member_timestamps.append(port_at)
                if not parsed_neighbors:
                    if explicit_empty:
                        confirmed_empty_ports += 1
                        member_timestamps.append(port_at)
                        _log_trace_step(result, f"[{label}] `{lldp_cmd}` 确认无 LLDP 邻居")
                    else:
                        incomplete = True
                        _log_trace_step(result, f"[{label}] `{lldp_cmd}` 未解析到 LLDP 邻居，结果未确认")
                    continue
                summary_nb = ", ".join(
                    f"{n.get('neighbor_name')} ({n.get('neighbor_ip')})" if n.get("neighbor_ip") else str(n.get("neighbor_name"))
                    for n in parsed_neighbors
                )
                _log_trace_step(result, f"[{label}] `{lldp_cmd}` 返回 {len(parsed_neighbors)} 个邻居: {summary_nb}")
                for neighbor in parsed_neighbors:
                    key = (neighbor.get("neighbor_name"), neighbor.get("neighbor_ip"), neighbor.get("neighbor_port"))
                    by_neighbor.setdefault(key, neighbor)
            except Exception as exc:
                incomplete = True
                _log_trace_step(result, f"[{label}] `{lldp_cmd}` 查询失败（{_brief_query_error(exc)}）")
                logger.debug("[IPLocatorV2] per-port LLDP verbose failed for %s/%s: %s", label, phys_port, exc)
        if by_neighbor:
            selected = list(by_neighbor.values())
            collected_at = min(member_timestamps)
            snapshot_status = {"status": "found", "source": "per_port_lldp_verbose",
                               "coverage": "partial" if incomplete else "targeted"}
        elif confirmed_empty_ports > 0 and not incomplete:
            selected = []
            collected_at = min(member_timestamps)
            snapshot_status = {"status": "empty", "source": "per_port_lldp_verbose",
                               "coverage": "targeted"}
            _set_cache_source(result, "topology", device, "cli", vrf=vrf, variant="port_neighbor")
        elif incomplete:
            selected = []
            snapshot_status = {"status": "parse_incomplete", "source": "per_port_lldp_verbose",
                               "coverage": "partial"}
        # Per-port evidence is independently fenced in PostgreSQL. Never
        # publish it under the full-device snapshot key.
        if by_neighbor:
            _set_cache_source(result, "topology", device, "cli", vrf=vrf, variant="port_neighbor")
        if incomplete:
            result["coverage_gaps"].append(f"neighbor_parse_incomplete:{device_id}")
    elif full_snapshot_failed and not selected:
        return [], collected_at, task_id, snapshot_status
    if collected_at:
        _include_evidence_timestamp(result, collected_at)
        age = _route_age_seconds(collected_at)
        if age is not None:
            result["freshness"]["topology"] = max(
                int(result["freshness"].get("topology") or 0),
                age,
            )
    return list(selected), collected_at, task_id, dict(getattr(selected, "status", {}) or snapshot_status)


def _neighbor_device_candidates(
    conn: Any,
    neighbor: dict[str, Any],
    by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    neighbor_id = str(neighbor.get("neighbor_id") or "")
    if neighbor_id:
        candidate = by_id.get(neighbor_id)
        return [candidate] if candidate else []

    ip_candidates = _find_next_hop_device_candidates(
        conn,
        str(neighbor.get("neighbor_ip") or ""),
        by_id,
    )
    ip_ids = {str(item.get("id") or "") for item in ip_candidates}

    neighbor_name = str(neighbor.get("neighbor_name") or "").strip().rstrip(".").lower()
    name_ids: set[str] = set()
    if neighbor_name:
        short_name = neighbor_name.split(".", 1)[0]
        for device_id, item in by_id.items():
            hostname = str(item.get("hostname") or "").strip().rstrip(".").lower()
            if hostname and (hostname == neighbor_name or hostname.split(".", 1)[0] == short_name):
                name_ids.add(str(device_id))

    # If both identity sources point somewhere, use their intersection when
    # possible. Conflicting or repeated identities stay ambiguous.
    if ip_ids and name_ids:
        selected_ids = ip_ids.intersection(name_ids) or ip_ids.union(name_ids)
    else:
        selected_ids = ip_ids or name_ids
    return [by_id[device_id] for device_id in sorted(selected_ids) if device_id in by_id]


_HYPERVISOR_MAC_OUIS = frozenset({
    "005056",  # VMware ESXi
    "000c29",  # VMware Workstation/ESXi
    "000569",  # VMware
    "00155d",  # Microsoft Hyper-V
    "525400",  # QEMU / KVM / Proxmox
    "001c42",  # Parallels
    "00163e",  # Xen
})
_FIT_AP_NAME_RE = re.compile(
    r"(?:^|[-_.\s])(?:ap\d+|ap|wlan|air[-_]|aruba[-_]?ap|wa\d+|eap\d+|uap)(?:$|[-_.\s\d])",
    re.IGNORECASE,
)
_HYPERVISOR_NEIGHBOR_RE = re.compile(
    r"(?:esxi|vmware|vswitch|hyper-?v|proxmox|kvm|xenserver|qemu)",
    re.IGNORECASE,
)


def _is_hypervisor_mac(mac: Any) -> bool:
    compact = re.sub(r"[^0-9a-f]", "", str(mac or "").lower())
    return len(compact) >= 6 and compact[:6] in _HYPERVISOR_MAC_OUIS


def _is_fit_ap_neighbor(neighbor: Mapping[str, Any]) -> bool:
    name = str(neighbor.get("neighbor_name") or "").strip()
    proto = str(neighbor.get("protocol") or "").strip()
    caps = str(neighbor.get("capabilities") or "").strip()
    desc = str(neighbor.get("system_description") or "").strip()
    if re.search(r"\bwlan\s+(?:access\s+point|ap)\b", f"{caps} {desc}", re.IGNORECASE):
        return True
    text = f"{name} {proto} {desc}"
    return bool((name or desc) and _FIT_AP_NAME_RE.search(text))


def _is_hypervisor_neighbor(neighbor: Mapping[str, Any]) -> bool:
    name = str(neighbor.get("neighbor_name") or "").strip()
    desc = str(neighbor.get("system_description") or "").strip()
    text = f"{name} {desc}".strip()
    return bool(text and _HYPERVISOR_NEIGHBOR_RE.search(text))


def _gateway_ping_command(device: Mapping[str, Any], target_ip: str, vrf: str = "default") -> str:
    platform = _normalise_platform(device)
    vrf_name = _normalise_vrf(vrf)
    is_custom_vrf = vrf_name.lower() not in {"", "default", "global"}
    if platform.startswith(("huawei", "h3c", "hp_comware")):
        if is_custom_vrf:
            return f"ping -vpn-instance {vrf_name} -c 2 -t 1000 {target_ip}"
        return f"ping -c 2 -t 1000 {target_ip}"
    if platform.startswith("juniper"):
        if is_custom_vrf:
            return f"ping routing-instance {vrf_name} count 2 wait 1 {target_ip}"
        return f"ping count 2 wait 1 {target_ip}"
    if is_custom_vrf:
        return f"ping vrf {vrf_name} {target_ip} repeat 2 timeout 1"
    return f"ping {target_ip} repeat 2 timeout 1"


def _trigger_gateway_wakeup_ping(
    device: dict[str, Any],
    target_ip: str,
    vrf: str,
) -> bool:
    """Issue a bounded 2-packet unicast ping from the gateway to refresh ARP/FDB."""
    cmd = _gateway_ping_command(device, target_ip, vrf)
    try:
        legacy._send_command(device, cmd, timeout=8)
        return True
    except Exception as exc:
        logger.debug("[IPLocatorV2] gateway wakeup ping skipped/failed (%s)", type(exc).__name__)
        return False


def _lookup_historical_last_seen(
    conn: Any,
    target_ip: str,
    *,
    tenant_id: str = "",
    site_id: str = "",
    authorized_device_ids: Iterable[str] | None = None,
) -> dict[str, Any] | None:
    """Return scoped last-seen evidence, never a confirmed current location."""
    if conn is None or not target_ip or not tenant_id:
        return None
    allowed = sorted({str(d) for d in authorized_device_ids if str(d)}) if authorized_device_ids is not None else None
    if allowed == []:
        return None
    # Apply authorization and tenant filters before LIMIT, including the
    # current owner of the historical source device.
    conditions = ["o.ip = ?", "o.source_observed_at IS NOT NULL",
                  "o.tenant_id = ?", "d.tenant_id = ?"]
    params = [target_ip, tenant_id, tenant_id]
    if site_id:
        conditions += ["LOWER(o.site_id) = LOWER(?)", "LOWER(d.site_id) = LOWER(?)"]
        params += [site_id, site_id]
    if allowed is not None:
        conditions.append("o.source_device_id IN (" + ",".join("?" for _ in allowed) + ")")
        params += allowed
    try:
        row = conn.execute(
            """SELECT o.source_device_id, o.source_device_name, o.mac, o.interface_name,
                      o.vlan, o.source_observed_at
                 FROM ipam_discovery_observations o
                 JOIN devices d ON d.id = o.source_device_id
                WHERE """ + " AND ".join(conditions) +
            " ORDER BY o.source_observed_at DESC LIMIT 1", tuple(params),
        ).fetchone()
        if row:
            item = dict(row)
            dev_id = str(item.get("source_device_id") or "")
            return {
                "status": "offline_historical_snapshot",
                "ip": target_ip, "mac": str(item.get("mac") or ""),
                "device_id": dev_id, "device": str(item.get("source_device_name") or dev_id),
                "port": str(item.get("interface_name") or ""),
                "vlan": str(item.get("vlan") or ""),
                "last_seen": str(item.get("source_observed_at") or ""),
                "source": "ipam_discovery_observations",
                "scope_status": "historical_unverified",
            }
    except Exception:
        # Do not fall back to an unscoped legacy table on a failed read.
        return None
    return None


def _lookup_locator_path_last_seen(
    conn: Any,
    target_ip: str,
    *,
    tenant_id: str = "",
    site_id: str = "",
    vrf: str = "default",
    authorized_device_ids: Iterable[str] | None = None,
) -> dict[str, Any] | None:
    """Return the latest scoped confirmed access-port path from locator_observations."""
    if conn is None or not target_ip or not tenant_id:
        return None
    allowed = sorted({str(d) for d in authorized_device_ids if str(d)}) if authorized_device_ids is not None else None
    if allowed == []:
        return None
    conditions = [
        "o.observation_kind = 'path'",
        "o.target_ip = ?",
        "o.collected_at IS NOT NULL",
        "o.tenant_id = ?",
        "d.tenant_id = ?",
    ]
    params: list[Any] = [target_ip, tenant_id, tenant_id]
    if vrf:
        conditions.append("LOWER(COALESCE(o.vrf_name, 'default')) = LOWER(?)")
        params.append(vrf)
    if site_id:
        conditions.append("LOWER(COALESCE(d.site_id, '')) = LOWER(?)")
        params.append(site_id)
    if allowed is not None:
        conditions.append("o.device_id IN (" + ",".join("?" for _ in allowed) + ")")
        params.extend(allowed)
    try:
        row = conn.execute(
            """SELECT o.device_id, d.hostname AS device_name, o.target_mac, o.vlan_id,
                      o.records_json, o.collected_at
                 FROM locator_observations o
                 JOIN devices d ON d.id = o.device_id
                WHERE """ + " AND ".join(conditions) +
            " ORDER BY o.collected_at DESC LIMIT 1",
            tuple(params),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        raw_rec = item.get("records_json")
        rec: dict[str, Any] = {}
        if isinstance(raw_rec, Mapping):
            rec = dict(raw_rec)
        elif isinstance(raw_rec, str) and raw_rec.strip():
            try:
                parsed = json.loads(raw_rec)
                if isinstance(parsed, Mapping):
                    rec = dict(parsed)
            except Exception:
                rec = {}
        dev_id = str(item.get("device_id") or "")
        observed = item.get("collected_at")
        last_seen_str = observed.isoformat() if hasattr(observed, "isoformat") else str(observed or "")
        return {
            "status": "offline_historical_snapshot",
            "ip": target_ip,
            "mac": str(rec.get("mac") or item.get("target_mac") or ""),
            "device_id": dev_id,
            "device": str(rec.get("device") or item.get("device_name") or dev_id),
            "port": str(rec.get("port") or ""),
            "vlan": str(rec.get("vlan") or (item.get("vlan_id") if item.get("vlan_id") is not None else "")),
            "last_seen": last_seen_str,
            "source": "locator_observations",
            "scope_status": "historical_unverified",
        }
    except Exception:
        return None


def _attach_historical_last_seen(
    result: dict[str, Any],
    target_ip: str,
    *,
    tenant_id: str,
    site_id: str,
    vrf: str,
    authorized_device_ids: Iterable[str] | None,
) -> None:
    """Attach scoped Last-Seen historical evidence when live location is unavailable."""
    if vrf.lower() not in {"default", "global"} or result.get("historical_last_seen"):
        return
    historical = None
    try:
        history_conn = get_db_connection()
        try:
            historical = _lookup_locator_path_last_seen(
                history_conn, target_ip, tenant_id=tenant_id, site_id=site_id,
                vrf=vrf, authorized_device_ids=authorized_device_ids,
            )
            if historical is None:
                historical = _lookup_historical_last_seen(
                    history_conn, target_ip, tenant_id=tenant_id, site_id=site_id,
                    authorized_device_ids=authorized_device_ids,
                )
        finally:
            history_conn.close()
    except Exception:
        logger.debug("[IPLocatorV2] historical lookup unavailable")
    if historical is not None:
        result["historical_last_seen"] = historical
        _log_trace_step(
            result,
            f"[历史兜底] 当前现网未查到 {target_ip} 的在线表项，最后观测位置: "
            f"{historical.get('device') or '-'} : {historical.get('port') or '-'} "
            f"(VLAN {historical.get('vlan') or '-'}, MAC {historical.get('mac') or '-'})",
        )


def _count_edge_port_active_macs(conn: Any, device_id: str, port: str) -> int:
    """Count distinct active MACs learned on an edge access port to detect dumb switches."""
    if conn is None or not device_id or not port:
        return 0
    norm_port = legacy.normalize_interface_name(port).lower()
    distinct_macs: set[str] = set()
    try:
        rows = conn.execute(
            "SELECT mac_address, interface_name FROM mac_table WHERE device_id = ?",
            (device_id,),
        ).fetchall()
        for raw in rows:
            item = dict(raw) if isinstance(raw, Mapping) or hasattr(raw, "keys") else {}
            if legacy.normalize_interface_name(str(item.get("interface_name") or "")).lower() == norm_port:
                m = re.sub(r"[^0-9a-f]", "", str(item.get("mac_address") or "").lower())
                if len(m) == 12:
                    distinct_macs.add(m)
    except Exception:
        pass
    try:
        rows = conn.execute(
            "SELECT mac_address, interface_name FROM ipam_current_fdb_observations WHERE source_device_id = ?",
            (device_id,),
        ).fetchall()
        for raw in rows:
            item = dict(raw) if isinstance(raw, Mapping) or hasattr(raw, "keys") else {}
            if legacy.normalize_interface_name(str(item.get("interface_name") or "")).lower() == norm_port:
                m = re.sub(r"[^0-9a-f]", "", str(item.get("mac_address") or "").lower())
                if len(m) == 12:
                    distinct_macs.add(m)
    except Exception:
        pass
    return len(distinct_macs)


def _terminal_evidence(
    conn: Any,
    device_id: str,
    port: str,
    vlan_id: Any = None,
) -> dict[str, Any]:
    try:
        identity = legacy._load_trace_port_identity(conn, device_id, port, vlan_id)
    except Exception as exc:
        logger.debug("[IPLocatorV2] terminal identity failed: %s", exc)
        return {"is_terminal": False, "reason": "interface_evidence_unavailable"}
    try:
        confirmed = bool(legacy._trace_identity_confirms_access_terminal(identity))
    except Exception:
        confirmed = False
    return {
        "is_terminal": confirmed,
        "is_physical": bool(identity.get("is_physical")),
        "is_access": bool(identity.get("is_access")),
        "is_trunk": bool(identity.get("is_trunk")),
        "is_aggregation": bool(identity.get("is_aggregation")),
        "access_evidence": list(identity.get("access_evidence") or []),
        "reason": "access_evidence" if confirmed else "missing_access_evidence",
    }


def _initial_result(
    target_ip: str,
    vrf: str,
    scope: dict[str, Any],
    limits: TraceLimits,
    *,
    run_id: str = "",
) -> dict[str, Any]:
    return {
        "run_id": str(run_id or uuid.uuid4()),
        "target_ip": target_ip,
        "vrf": vrf,
        "scope": dict(scope),
        "status": "running",
        "conclusion": "not_found",
        "found": False,
        "source": "cli",
        "created_at": _now_iso(),
        "started_at": _now_iso(),
        "completed_at": None,
        "l3_paths": [],
        "gateway_candidates": [],
        "arp_evidence": [],
        "l2_paths": [],
        "terminal_candidates": [],
        "queried_devices": {"route": [], "arp": [], "mac": [], "lldp": []},
        "coverage_gaps": [],
        "trace_steps": [],
        "dependency_manifest": {
            "version": 1,
            "contract_version": _trace_contract_version(),
            "topology": {"key": "topology:global", "scope": "global", "generation": 0},
            "observations": [],
            "topology_snapshots": [],
        },
        "freshness": {"route": None, "arp": None, "mac": None, "topology": None},
        "evidence_collected_at": None,
        "cache": {"route": "miss", "arp": "miss", "mac": "miss", "result": "miss"},
        "cache_provenance": [],
        "limits": {
            "max_l3_hops": limits.max_l3_hops,
            "max_l2_hops": limits.max_l2_hops,
            "max_devices": limits.max_devices,
            "max_candidates_per_hop": limits.max_candidates_per_hop,
        },
        "errors": [],
    }


def _trace_ip_uncached(
    target_ip: str,
    *,
    durable_run_id: str = "",
    run_owner_id: str = "",
    cancel_check: Any = None,
    tenant_id: str = "tenant-default",
    start_device_id: str = "",
    vrf: str = "default",
    site_id: str = "",
    network_domain_id: str = "",
    authorized_device_ids: Iterable[str] | None = None,
    force_refresh: bool = False,
    enable_ping: bool = False,
    limits: TraceLimits | None = None,
    route_fresh_seconds: int = 300,
    deadline_seconds: float = 180,
) -> dict[str, Any]:
    """Execute the four-stage CLI-only trace with bounded branching."""
    try:
        parsed_target_ip = ipaddress.ip_address(str(target_ip).strip())
        target_ip = str(parsed_target_ip)
    except ValueError:
        return {
            "run_id": str(durable_run_id or uuid.uuid4()),
            "target_ip": str(target_ip),
            "status": "failed",
            "conclusion": "invalid_ip",
            "found": False,
            "errors": ["目标 IP 地址无效"],
        }
    if parsed_target_ip.version != 4:
        return {
            "run_id": str(durable_run_id or uuid.uuid4()),
            "target_ip": target_ip,
            "status": "failed",
            "conclusion": "unsupported_address_family",
            "reason_code": "IPV6_NDP_UNSUPPORTED",
            "found": False,
            "errors": ["当前四阶段定位仅支持 IPv4；IPv6 需要 NDP 专项适配"],
        }
    limits = limits or TraceLimits()
    deadline = time.monotonic() + max(0.001, float(deadline_seconds or 180))
    deadline_exceeded = False
    cancelled = False
    storage_failed = False

    def operation_budget_available() -> bool:
        nonlocal deadline_exceeded, cancelled, storage_failed
        if storage_failed:
            return False
        if callable(cancel_check):
            try:
                cancelled = bool(cancel_check())
            except Exception:
                cancelled = True
            if cancelled:
                if "task_cancelled" not in result["coverage_gaps"]:
                    result["coverage_gaps"].append("task_cancelled")
                return False
        if time.monotonic() >= deadline:
            deadline_exceeded = True
            if "task_deadline_exceeded" not in result["coverage_gaps"]:
                result["coverage_gaps"].append("task_deadline_exceeded")
            return False
        return True

    vrf = _normalise_vrf(vrf)
    scope = {
        "tenant_id": str(tenant_id or "tenant-default"),
        "site_id": str(site_id or ""),
        "network_domain_id": str(network_domain_id or ""),
        "vrf": vrf,
        "start_device_id": str(start_device_id or ""),
        "authorization_scope_hash": _authorization_scope_hash(authorized_device_ids),
    }
    result = _initial_result(target_ip, vrf, scope, limits, run_id=durable_run_id)
    if network_domain_id:
        result["status"] = "needs_context"
        result["conclusion"] = "network_domain_scope_unavailable"
        result["coverage_gaps"].append("当前设备目录没有可核验的网络域绑定，拒绝跨域追踪")
        result["completed_at"] = _now_iso()
        return result
    try:
        from services.ip_locator_task_service import get_locator_dependency_generation

        topology_generation = get_locator_dependency_generation("topology:global")
    except Exception:
        topology_generation = None
    if not topology_generation:
        result["status"] = "partial"
        result["conclusion"] = "dependency_generation_unavailable"
        result["coverage_gaps"].append("dependency_generation_unavailable:topology:global")
        result["completed_at"] = _now_iso()
        return result
    result["dependency_manifest"]["topology"]["generation"] = int(topology_generation.get("generation") or 0)
    cache, scope_hash = _cache_for_scope(scope)
    result_key = _cache_key(
        cache,
        "result",
        scope_hash,
        target_ip,
        vrf,
        start_device_id or "auto",
    )
    if cache is not None and result_key and not force_refresh:
        cached_result = cache.get_json(result_key)
        if isinstance(cached_result, dict):
            collected_at = (
                cached_result.get("evidence_collected_at")
                or cached_result.get("completed_at")
                or cached_result.get("created_at")
            )
            try:
                fresh = cache.is_fresh("result", collected_at)
            except Exception:
                fresh = False
            if fresh and _manifest_is_current_for_code(cached_result.get("dependency_manifest")) and not _pending_fact_invalidation(scope_hash, target_ip):
                cached = _copy_cached_result_for_request(cached_result)
                cached["run_id"] = result["run_id"]
                _set_cache_source(
                    cached,
                    "result",
                    {"hostname": "whole-result"},
                    "redis",
                    vrf=vrf,
                    variant="whole_result",
                )
                cached["cache"]["result"] = "hit"
                cached["status"] = (
                    "completed"
                    if str(cached.get("conclusion") or "") == "managed_access_confirmed"
                    else str(cached.get("status") or "partial")
                )
                cached["cached_from_run_id"] = cached_result.get("run_id")
                return cached
            if fresh:
                cache.delete(result_key)
        _set_cache_source(
            result,
            "result",
            {"hostname": "whole-result"},
            "miss",
            vrf=vrf,
            variant="whole_result",
        )
    devices = _load_devices(
        tenant_id=tenant_id,
        start_device_id=start_device_id,
        site_id=site_id,
        authorized_device_ids=authorized_device_ids,
    )
    by_id = _device_map(devices)
    from core.config import settings
    from services.ip_locator_fact_access import TargetedFactReader

    live_facts = TargetedFactReader(
        tenant_id=tenant_id, vrf=vrf, allowed_ids=set(by_id),
        deadline=deadline, enabled=bool(getattr(settings, "IP_LOCATOR_TARGETED_SNMP_ENABLED", False)),
        cancel_check=cancel_check,
    )

    def read_live_fact(kind: str, device: dict[str, Any], *,
                       expected_space: str = "", **target_fields: Any):
        if not operation_budget_available():
            return None
        fact = live_facts.read(kind, device, **target_fields)
        if fact is None or not operation_budget_available():
            return None
        if expected_space and fact.record.get("address_space_id") != expected_space:
            return None
        # Positive exact-instance reads are not full collection generations.
        # Persist a separate, short-lived locator-only observation; never
        # overwrite the scheduled current tables or the CLI snapshot key.
        target = {"transport": fact.source, "platform": _normalise_platform(device)}
        persisted = _persist_observation(
            tenant_id=tenant_id, scope_hash=scope_hash,
            network_domain_id=network_domain_id, site_id=site_id, vrf=vrf,
            device_id=str(device["id"]), kind=kind,
            target_ip=target_ip if kind == "arp" else "",
            target_mac=str(fact.record.get("mac") or ""),
            vlan_id=fact.record.get("vlan"),
            bridge_domain="snmp-targeted",
            records=fact.record if kind == "arp" else [fact.record],
            coverage=fact.coverage, collected_at=fact.observed_at,
            fresh_seconds=30, retain_seconds=30,
            source=fact.source, result=result, device=device, target=target,
        )
        if not persisted:
            return None
        _set_cache_source(result, kind, device, fact.source, vrf=vrf)
        _log_trace_step(result, f"[{_device_label(device)}] SNMP 定向 {kind.upper()} 证据命中")
        return fact

    try:
        conn = get_db_connection()
    except Exception as exc:
        result["status"] = "failed"
        result["conclusion"] = "database_unavailable"
        result["errors"].append("无法读取拓扑与设备事实库")
        result["completed_at"] = _now_iso()
        logger.warning("[IPLocatorV2] database unavailable: %s", exc)
        return result

    # ── Batch 1 Fast-Path: In-memory Exact_IP_Map + Per_VRF_Radix_Tree ──
    radix_direct_gateways: list[dict[str, Any]] = []
    exact_scope_ids = (
        {str(item) for item in authorized_device_ids if str(item)}
        if authorized_device_ids is not None
        else (set(by_id.keys()) if by_id else None)
    )
    try:
        from services.ipam_radix_index_service import get_ipam_radix_index

        radix_index = get_ipam_radix_index(conn)
        # Step 1: O(1) self-IP interception (Loopback, P2P, SVI, Mgmt, including DOWN interfaces
        # and SNMP-only/non-SSH devices as long as authorized in scope)
        if not force_refresh and not start_device_id:
            exact_matches = radix_index.lookup_exact(
                target_ip,
                tenant_id=tenant_id or None,
                site_id=site_id or None,
                vrf=vrf,
                authorized_device_ids=exact_scope_ids,
            )
            if exact_matches:
                primary = exact_matches[0]
                peer = radix_index.find_p2p_peer(primary, authorized_device_ids=exact_scope_ids)
                local_location = {
                    "device_id": primary.device_id,
                    "device": primary.hostname,
                    "canonical_mgmt_ip": primary.canonical_mgmt_ip,
                    "port": primary.interface_name,
                    "ip": target_ip,
                    "subnet_cidr": primary.subnet_cidr,
                    "vrf": primary.vrf_name,
                    "ip_classification": primary.ip_role,
                    "admin_status": primary.admin_status,
                    "oper_status": primary.oper_status,
                    "is_down": primary.is_down,
                    "confidence": "device_interface",
                    "source": "exact_ip_map",
                }
                if peer is not None:
                    local_location["peer_relationship"] = {
                        "peer_device_id": peer.device_id,
                        "peer_hostname": peer.hostname,
                        "peer_mgmt_ip": peer.canonical_mgmt_ip,
                        "peer_interface": peer.interface_name,
                        "peer_ip": peer.ip,
                        "peer_oper_status": peer.oper_status,
                    }
                unique_match = len(exact_matches) == 1
                result["status"] = "completed" if unique_match else "partial"
                result["conclusion"] = "device_interface" if unique_match else "ambiguous_terminal_candidates"
                result["found"] = unique_match
                if unique_match:
                    result["location"] = local_location
                result["terminal_candidates"] = [
                    {
                        "device_id": m.device_id,
                        "device": m.hostname,
                        "canonical_mgmt_ip": m.canonical_mgmt_ip,
                        "port": m.interface_name,
                        "ip": target_ip,
                        "vrf": m.vrf_name,
                        "ip_classification": m.ip_role,
                        "oper_status": m.oper_status,
                        "is_down": m.is_down,
                        "confidence": "device_interface",
                    }
                    for m in exact_matches
                ]
                result["completed_at"] = _now_iso()
                conn.close()
                return add_legacy_compatibility(result)

        # Step 2: Per-VRF Connected-Subnet Radix Tree gateway anchor (UP interfaces only, Master > Backup)
        if devices and not start_device_id:
            _matched_cidr, gw_records = radix_index.lookup_connected_gateways(
                target_ip,
                tenant_id=tenant_id or None,
                site_id=site_id or None,
                vrf=vrf,
                authorized_device_ids=by_id.keys(),
            )
            seen_gw_ids: set[str] = set()
            for gw in gw_records:
                if gw.device_id in by_id and gw.device_id not in seen_gw_ids:
                    seen_gw_ids.add(gw.device_id)
                    radix_direct_gateways.append(by_id[gw.device_id])
    except Exception as exc:
        logger.debug("[IPLocatorV2] Radix index lookup skipped: %s", type(exc).__name__)

    if start_device_id:
        start_devices = [item for item in devices if str(item.get("id") or "") == str(start_device_id)]
    else:
        core_starts = [
            item for item in devices
            if str(item.get("role") or "").strip().lower() in CORE_ROLES
        ]
        # Prefer Radix-matched active UP connected gateways (sorted Master > Backup)
        # and rescue sites without an explicit role='core' seed device.
        if radix_direct_gateways:
            start_devices = list(radix_direct_gateways)
            radix_ids = {str(d.get("id") or "") for d in radix_direct_gateways}
            deferred_core_fallback = [d for d in core_starts if str(d.get("id") or "") not in radix_ids]
        else:
            start_devices = core_starts
            deferred_core_fallback = []
    if not devices or not start_devices:
        conn.close()
        result["status"] = "needs_context"
        result["conclusion"] = "core_start_not_configured"
        result["coverage_gaps"].append("当前租户/站点没有可访问的纳管核心设备，请指定起始设备")
        result["completed_at"] = _now_iso()
        return result
    if len(start_devices) > limits.max_candidates_per_hop:
        result["coverage_gaps"].append("core_candidate_budget_exceeded")
        start_devices = start_devices[: limits.max_candidates_per_hop]

    queried_device_ids: set[str] = set()
    l3_visited: set[tuple[str, str]] = set()
    frontier = [
        {
            "device": device,
            "vrf": vrf,
            "path": [],
            "visited": set(),
        }
        for device in start_devices
    ]
    direct_devices: list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]] ] = []
    route_fresh_seconds = max(1, int(route_fresh_seconds or 300))

    deferred_start_devices: list[dict[str, Any]] = list(deferred_core_fallback) if not start_device_id else []
    if not start_device_id and not site_id and not radix_direct_gateways:
        distinct_core_sites = {
            _device_site_key(d) for d in start_devices if _device_site_key(d)
        }
        if len(distinct_core_sites) > 1:
            inferred_sites = _infer_target_ip_sites(conn, target_ip, by_id)
            if inferred_sites:
                preferred_starts = [
                    d for d in start_devices if _device_site_key(d) in inferred_sites
                ]
                if preferred_starts and len(preferred_starts) < len(start_devices):
                    deferred_start_devices = [
                        d for d in start_devices if _device_site_key(d) not in inferred_sites
                    ]
                    frontier = [
                        {
                            "device": device,
                            "vrf": vrf,
                            "path": [],
                            "visited": set(),
                        }
                        for device in preferred_starts
                    ]

    try:
        while (frontier or (not direct_devices and deferred_start_devices)) and len(queried_device_ids) < limits.max_devices:
            if not frontier and not direct_devices and deferred_start_devices:
                frontier = [
                    {
                        "device": device,
                        "vrf": vrf,
                        "path": [],
                        "visited": set(),
                    }
                    for device in deferred_start_devices
                ]
                deferred_start_devices = []
            if not operation_budget_available():
                break
            branch = frontier.pop(0)
            device = branch["device"]
            device_id = str(device.get("id") or "")
            if not device_id or device_id in branch["visited"]:
                continue
            if len(branch["path"]) >= limits.max_l3_hops:
                result["coverage_gaps"].append("L3 路径超过最大跳数")
                continue
            branch["visited"] = set(branch["visited"]) | {device_id}
            branch_key = (device_id, str(branch["vrf"]))
            if branch_key in l3_visited:
                continue
            l3_visited.add(branch_key)
            queried_device_ids.add(device_id)
            label = _device_label(device)
            if label not in result["queried_devices"]["route"]:
                result["queried_devices"]["route"].append(label)

            route_key = _cache_key(cache, "route", scope_hash, device_id, branch["vrf"], target_ip)
            try:
                route_target = {"command": _route_command(device, target_ip, branch["vrf"]), "platform": _normalise_platform(device)}
            except UnsupportedLocatorPlatform:
                route_target = {"platform": str(device.get("platform") or "")}
            route_versions = _pipeline_versions("route", device, route_target)
            rows: list[dict[str, Any]] = []
            route_collected_at = ""
            route_task_id = ""
            if (
                cache is not None
                and route_key
                and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip)
            ):
                cached_route = cache.get_json(route_key)
                cached_route = _cached_observation_is_current(
                    cached_route,
                    expected_versions=route_versions,
                    result=result,
                    cache=cache,
                    kind="route",
                )
                if isinstance(cached_route, dict) and cache.is_fresh("route", cached_route.get("collected_at")):
                    if cached_route.get("negative"):
                        result["coverage_gaps"].append(f"{label} 无目标路由（负缓存）")
                        _set_cache_source(result, "route", device, "negative_redis", vrf=branch["vrf"])
                        continue
                    rows = list(cached_route.get("records") or [])
                    route_collected_at = str(cached_route.get("collected_at") or "")
                    _set_cache_source(result, "route", device, "redis", vrf=branch["vrf"])
            if not rows and not route_collected_at and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                observation = _find_fresh_observation(
                    tenant_id=tenant_id,
                    scope_hash=scope_hash,
                    network_domain_id=network_domain_id,
                    site_id=site_id,
                    vrf=branch["vrf"],
                    device_id=device_id,
                    kind="route",
                    target_ip=target_ip,
                    versions=route_versions,
                    result=result,
                )
                if observation:
                    records = observation.get("records") or {}
                    rows = list(records if isinstance(records, list) else records.get("routes") or [])
                    route_collected_at = str(observation.get("collected_at") or "")
                    if rows:
                        for route_row in rows:
                            if isinstance(route_row, dict):
                                route_row.setdefault("last_updated", route_collected_at)
                                route_row.setdefault("source", "postgres_observation")
                        redis_write_attempted = _redis_write_configured(cache, route_key)
                        redis_write_ack = None
                        if cache is not None and route_key:
                            redis_write_ack = cache.set_json(route_key, _fenced_observation_payload(
                                result,
                                {"records": rows, "collected_at": route_collected_at},
                                observation,
                            ), kind="route", collected_at=route_collected_at) is True
                        _set_cache_source(
                            result,
                            "route",
                            device,
                            "postgres",
                            vrf=branch["vrf"],
                            redis_write_attempted=redis_write_attempted,
                            redis_write_ack=redis_write_ack,
                        )
                    elif isinstance(records, dict) and records.get("not_found"):
                        result["coverage_gaps"].append(f"{label} 无目标路由（负缓存）")
                        _set_cache_source(result, "route", device, "negative_postgres", vrf=branch["vrf"])
                        continue
            # The legacy route cache carries no observation generation or
            # parser/action fingerprint and is not safe to reuse in V2.
            if not rows:
                try:
                    command = str(route_target.get("command") or "")
                    if not command:
                        raise UnsupportedLocatorPlatform("route action is unavailable")
                except UnsupportedLocatorPlatform as exc:
                    result["errors"].append(f"{label} 平台暂不支持 IP 定位路由查询")
                    result["coverage_gaps"].append(f"unsupported_platform:{device_id}")
                    logger.info("[IPLocator] route command is unsupported for %s (%s)", label, type(exc).__name__)
                    continue
                try:
                    cli_result = _run_cli_with_device_lease(
                        device,
                        "route",
                        lambda: legacy._send_command(device, command, force_refresh=True),
                        owner_id=f"{result['run_id']}:route",
                        task_context=_cli_task_context(
                            device=device,
                            scope=scope,
                            scope_hash=scope_hash,
                            target_ip=target_ip,
                            operation="route",
                            force_refresh=force_refresh,
                            durable_run_id=durable_run_id,
                            run_owner_id=run_owner_id,
                            target=route_target,
                            cancel_check=cancel_check,
                        ),
                        wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                    )
                    output, route_collected_at, route_task_id, _ = _cli_result_parts(cli_result)
                    rows = _parse_target_route_output(output, device, target_ip, branch["vrf"])
                    route_collected_at = route_collected_at or _now_iso()
                    for route_row in rows:
                        route_row["last_updated"] = route_collected_at
                        route_row["source"] = "ssh_cli"
                    if rows:
                        persisted = _persist_observation(
                            tenant_id=tenant_id,
                            scope_hash=scope_hash,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=branch["vrf"],
                            device_id=device_id,
                            kind="route",
                            target_ip=target_ip,
                            records=rows,
                            collected_at=route_collected_at,
                            query_task_id=route_task_id,
                            result=result,
                            device=device,
                            target=route_target,
                        )
                        if persisted:
                            redis_write_attempted = _redis_write_configured(cache, route_key)
                            redis_write_ack = None
                            if cache is not None and route_key:
                                redis_write_ack = cache.set_json(
                                    route_key,
                                    _fenced_observation_payload(
                                        result,
                                        {"records": rows, "collected_at": route_collected_at},
                                        persisted,
                                    ),
                                    kind="route",
                                    collected_at=route_collected_at,
                                ) is True
                            _set_cache_source(
                                result,
                                "route",
                                device,
                                "cli",
                                vrf=branch["vrf"],
                                redis_write_attempted=redis_write_attempted,
                                redis_write_ack=redis_write_ack,
                            )
                        else:
                            storage_failed = True
                            result["coverage_gaps"].append(f"observation_persist_failed:{device_id}:route")
                    else:
                        output_status = _route_output_status(output)
                        if output_status != "not_found":
                            result["errors"].append(f"{label} 路由输出无法确认目标路由状态")
                            result["coverage_gaps"].append(f"route_{output_status}:{device_id}")
                            continue
                        negative_at = route_collected_at or _now_iso()
                        persisted = _persist_observation(
                            tenant_id=tenant_id,
                            scope_hash=scope_hash,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=branch["vrf"],
                            device_id=device_id,
                            kind="route",
                            target_ip=target_ip,
                            records={"not_found": True},
                            fresh_seconds=15,
                            retain_seconds=15,
                            collected_at=negative_at,
                            query_task_id=route_task_id,
                            result=result,
                            device=device,
                            target=route_target,
                        )
                        if persisted:
                            redis_write_attempted = _redis_write_configured(cache, route_key)
                            redis_write_ack = None
                            if cache is not None and route_key:
                                redis_write_ack = cache.set_json(
                                    route_key,
                                    _fenced_observation_payload(
                                        result,
                                        {"negative": True, "records": [], "collected_at": negative_at},
                                        persisted,
                                    ),
                                    kind="negative",
                                    collected_at=negative_at,
                                    retain_seconds=15,
                                ) is True
                            _set_cache_source(
                                result,
                                "route",
                                device,
                                "negative_cli",
                                vrf=branch["vrf"],
                                redis_write_attempted=redis_write_attempted,
                                redis_write_ack=redis_write_ack,
                            )
                        else:
                            storage_failed = True
                            result["coverage_gaps"].append(f"observation_persist_failed:{device_id}:route")
                except Exception as exc:
                    reason = _brief_query_error(exc)
                    result["errors"].append(f"{label} 路由查询失败（{reason}）")
                    result["coverage_gaps"].append(f"route_failed:{device_id}")
                    _set_cache_source(result, "route", device, "query_failed", vrf=branch["vrf"])
                    logger.debug("[IPLocatorV2] route query failed for %s: %s", label, exc)
                    continue
            best = _best_routes(rows, target_ip)
            if not best:
                result["coverage_gaps"].append(f"{label} 无目标路由")
                continue
            if len(best) > limits.max_candidates_per_hop:
                result["coverage_gaps"].append(f"route_candidate_budget_exceeded:{device_id}")
            _include_evidence_timestamp(result, route_collected_at)
            for row in best[: limits.max_candidates_per_hop]:
                hop = {
                    "device_id": device_id,
                    "device": label,
                    "vrf": branch["vrf"],
                    "prefix": row.get("destination") or "",
                    "protocol": row.get("protocol") or "",
                    "next_hop": row.get("next_hop") or "",
                    "interface": row.get("interface") or "",
                    "source": row.get("source") or "cache",
                    "collected_at": row.get("last_updated") or route_collected_at,
                    "age_seconds": _route_age_seconds(row.get("last_updated")),
                }
                next_path = branch["path"] + [hop]
                result["l3_paths"].append(hop)
                if hop["age_seconds"] is not None:
                    age = hop["age_seconds"]
                    result["freshness"]["route"] = max(int(result["freshness"]["route"] or 0), age)
                protocol = str(row.get("protocol") or "").strip().lower()
                next_hop_normalized = str(row.get("next_hop") or "").strip().lower()
                if protocol in DISCARD_PROTOCOLS or next_hop_normalized in {"null0", "discard", "reject"}:
                    result["coverage_gaps"].append(f"route_discard:{device_id}:{row.get('destination') or ''}")
                    continue
                route_if_lower = str(row.get("interface") or "").strip().lower()
                route_dest = str(row.get("destination") or "").strip()
                is_loopback_host_route = (
                    route_dest == f"{target_ip}/32"
                    and (
                        route_if_lower.startswith(("loopback", "loop", "lo", "inloopback"))
                        or next_hop_normalized in {"127.0.0.1", "0.0.0.0", "local", "directly connected", "connected"}
                    )
                    and protocol in (LOCAL_DEVICE_PROTOCOLS | DIRECT_PROTOCOLS)
                )
                if protocol in LOCAL_DEVICE_PROTOCOLS or is_loopback_host_route:
                    local_location = {
                        "device_id": device_id,
                        "device": label,
                        "canonical_mgmt_ip": str(device.get("ip_address") or ""),
                        "port": row.get("interface") or "",
                        "ip": target_ip,
                        "ip_classification": "LOOPBACK" if route_if_lower.startswith(("loopback", "loop", "lo", "inloopback")) else "DEVICE_INTERFACE",
                        "confidence": "device_interface",
                    }
                    result["status"] = "completed"
                    result["conclusion"] = "device_interface"
                    result["found"] = True
                    result["location"] = local_location
                    result["terminal_candidates"].append(local_location)
                    result["completed_at"] = _now_iso()
                    return add_legacy_compatibility(result)
                if _is_direct(row):
                    direct_devices.append((device, row, next_path))
                    result["gateway_candidates"].append({
                        "device_id": device_id,
                        "device": label,
                        "interface": row.get("interface") or "",
                        "prefix": row.get("destination") or "",
                        "vrf": branch["vrf"],
                    })
                    continue
                next_hop = str(row.get("next_hop") or "").strip()
                next_hop_candidates = _find_next_hop_device_candidates(conn, next_hop, by_id)
                next_device = next_hop_candidates[0] if len(next_hop_candidates) == 1 else None
                next_hop_ip_ambiguous = len(next_hop_candidates) > 1
                if not next_device:
                    route_port = str(row.get("interface") or "").strip()
                    discovered_neighbors = (
                        _topology_neighbors(conn, device_id, route_port)
                        if route_port and not force_refresh else []
                    )
                    if not discovered_neighbors and route_port and operation_budget_available():
                        discovered_neighbors, _, _, neighbor_status = _load_lldp_snapshot(
                            device,
                            route_port,
                            cache=cache,
                            scope=scope,
                            scope_hash=scope_hash,
                            tenant_id=tenant_id,
                            target_ip=target_ip,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=branch["vrf"],
                            force_refresh=force_refresh,
                            durable_run_id=durable_run_id,
                            run_owner_id=run_owner_id,
                            cancel_check=cancel_check,
                            result=result,
                            wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                        )
                        if neighbor_status.get("status") in {"unsupported", "query_failed", "parse_incomplete"}:
                            result["coverage_gaps"].append(
                                f"next_hop_neighbor_{neighbor_status.get('status')}:{device_id}:{route_port}"
                            )
                    if len(discovered_neighbors) > limits.max_candidates_per_hop:
                        result["coverage_gaps"].append(f"next_hop_candidate_budget_exceeded:{device_id}")
                    resolved_neighbors = []
                    exact_next_hops = []
                    for neighbor in discovered_neighbors[: limits.max_candidates_per_hop]:
                        neighbor_candidates = _neighbor_device_candidates(conn, neighbor, by_id)
                        if len(neighbor_candidates) > 1:
                            gap_prefix = (
                                "next_hop_ambiguous"
                                if str(neighbor.get("neighbor_ip") or "").strip() == next_hop
                                else "neighbor_ambiguous"
                            )
                            result["coverage_gaps"].append(
                                f"{gap_prefix}:{neighbor.get('neighbor_ip') or neighbor.get('neighbor_name') or device_id}"
                            )
                            continue
                        candidate = neighbor_candidates[0] if neighbor_candidates else None
                        if candidate is None:
                            if neighbor.get("neighbor_id"):
                                result["coverage_gaps"].append(
                                    f"next_hop_out_of_scope:{neighbor.get('neighbor_id')}"
                                )
                            continue
                        resolved_neighbors.append(candidate)
                        if str(neighbor.get("neighbor_ip") or "").strip() == next_hop:
                            exact_next_hops.append(candidate)
                    unique_exact = {str(item.get("id") or ""): item for item in exact_next_hops}
                    unique_resolved = {str(item.get("id") or ""): item for item in resolved_neighbors}
                    if len(unique_exact) == 1:
                        next_device = next(iter(unique_exact.values()))
                    elif len(unique_exact) > 1 or (not unique_exact and len(unique_resolved) > 1):
                        result["coverage_gaps"].append(f"next_hop_ambiguous:{next_hop}")
                        continue
                    elif next_hop_ip_ambiguous and len(unique_resolved) != 1:
                        result["coverage_gaps"].append(f"next_hop_ambiguous:{next_hop}")
                        continue
                    elif len(unique_resolved) == 1 and len(discovered_neighbors) == 1:
                        # A single managed physical neighbor on the route's
                        # egress is stronger evidence than guessing a login
                        # target from an arbitrary next-hop IP.
                        next_device = next(iter(unique_resolved.values()))
                    else:
                        result["coverage_gaps"].append(f"next_hop_unmanaged:{next_hop}")
                        continue
                next_id = str(next_device.get("id") or "")
                if next_id in branch["visited"]:
                    result["coverage_gaps"].append(f"route_loop:{next_id}")
                    continue
                if next_id not in by_id:
                    result["coverage_gaps"].append(f"next_hop_out_of_scope:{next_id}")
                    continue
                frontier.append({
                    "device": by_id[next_id],
                    "vrf": branch["vrf"],
                    "path": next_path,
                    "visited": branch["visited"],
                })
        if frontier and len(queried_device_ids) >= limits.max_devices:
            result["coverage_gaps"].append("device_budget_exceeded")
        if not direct_devices and not cancelled and not deadline_exceeded:
            for fb_device, fb_route in _fallback_direct_gateways_from_arp(conn, target_ip, by_id, vrf):
                fb_id = str(fb_device.get("id") or "")
                fb_label = _device_label(fb_device)
                fb_hop = {
                    "device_id": fb_id,
                    "device": fb_label,
                    "vrf": vrf,
                    "prefix": fb_route.get("destination") or "",
                    "protocol": "direct",
                    "next_hop": "directly connected",
                    "interface": fb_route.get("interface") or "",
                    "source": "arp_fallback",
                    "collected_at": fb_route.get("last_updated") or "",
                    "age_seconds": None,
                }
                direct_devices.append((fb_device, fb_route, [fb_hop]))
                result["gateway_candidates"].append({
                    "device_id": fb_id,
                    "device": fb_label,
                    "interface": fb_route.get("interface") or "",
                    "prefix": fb_route.get("destination") or "",
                    "vrf": vrf,
                })
                result["coverage_gaps"].append(f"l3_route_fallback_to_arp:{fb_id}")
                _log_trace_step(
                    result,
                    f"[{fb_label}] 三层路由未命中直连网关，已从 ARP 表恢复直连网关 ({fb_route.get('interface') or 'ARP'})",
                )
    finally:
        conn.close()

    if cancelled:
        result["status"] = "cancelled"
        result["conclusion"] = "cancelled"
        result["completed_at"] = _now_iso()
        return result

    if not direct_devices:
        unsupported_platform = any(
            str(gap).startswith("unsupported_platform:") for gap in result["coverage_gaps"]
        )
        result["status"] = "partial" if result["l3_paths"] or deadline_exceeded or unsupported_platform else "failed"
        result["conclusion"] = (
            "deadline_exceeded" if deadline_exceeded
            else "unsupported" if unsupported_platform
            else ("no_direct_gateway" if result["l3_paths"] else "no_route")
        )
        if not result["coverage_gaps"]:
            result["coverage_gaps"].append("未找到 Direct 三层终结设备")
        _attach_historical_last_seen(
            result, target_ip, tenant_id=tenant_id, site_id=site_id,
            vrf=vrf, authorized_device_ids=authorized_device_ids,
        )
        result["completed_at"] = _now_iso()
        return result

    # ARP is queried only on Direct gateway candidates.  A candidate may be
    # queried once even when ECMP branches converge on the same device.
    unique_gateways: dict[str, tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]] = {}
    for item in direct_devices:
        unique_gateways.setdefault(str(item[0].get("id") or ""), item)
    arp_hits: list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]] = []
    local_candidates: list[dict[str, Any]] = []
    for device, route, l3_path in unique_gateways.values():
        if not operation_budget_available():
            break
        label = _device_label(device)
        result["queried_devices"]["arp"].append(label)
        try:
            arp_key = _cache_key(cache, "arp", scope_hash, device.get("id") or "", vrf, target_ip)
            arp_snapshot_key = _cache_key(cache, "arp_snapshot", scope_hash, device.get("id") or "", vrf)
            arp_target = {"vrf": vrf, "platform": _normalise_platform(device)}
            arp_versions = _pipeline_versions("arp", device, arp_target)
            arp_snapshot_target = {"snapshot": "full", **arp_target}
            arp_snapshot_versions = _pipeline_versions("arp", device, arp_snapshot_target)
            arp = None
            arp_status = "unknown"
            arp_collected_at = ""
            arp_task_id = ""
            arp_negative = False
            arp_source = ""
            snapshot_source = ""
            redis_write_attempted = False
            redis_write_ack = None
            if cache is not None and arp_key and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                cached_arp = cache.get_json(arp_key)
                cached_arp = _cached_observation_is_current(
                    cached_arp,
                    expected_versions=arp_versions,
                    result=result,
                    cache=cache,
                    kind="arp",
                )
                if isinstance(cached_arp, dict) and cache.is_fresh("arp", cached_arp.get("collected_at")):
                    arp_collected_at = str(cached_arp.get("collected_at") or "")
                    arp_negative = bool(cached_arp.get("negative"))
                    arp = cached_arp.get("record") or None
                    arp_status = "not_found" if arp_negative else ("found" if arp else "unknown")
                    arp_source = "negative_redis" if arp_negative else "redis"
                    _set_cache_source(
                        result,
                        "arp",
                        device,
                        "negative_redis" if arp_negative else "redis",
                        vrf=vrf,
                    )
            if arp is None and not arp_negative and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                observation = _find_fresh_observation(
                    tenant_id=tenant_id,
                    scope_hash=scope_hash,
                    network_domain_id=network_domain_id,
                    site_id=site_id,
                    vrf=vrf,
                    device_id=str(device.get("id") or ""),
                    kind="arp",
                    target_ip=target_ip,
                    versions=arp_versions,
                    result=result,
                )
                if observation:
                    records = observation.get("records") or {}
                    arp_collected_at = str(observation.get("collected_at") or "")
                    arp_negative = bool(records.get("not_found")) if isinstance(records, dict) else False
                    arp = None if arp_negative else (records if isinstance(records, dict) else None)
                    arp_status = "not_found" if arp_negative else ("found" if arp else "unknown")
                    arp_source = "negative_postgres" if arp_negative else "postgres"
                    redis_write_attempted = bool(arp and _redis_write_configured(cache, arp_key))
                    redis_write_ack = None
                    if arp and cache is not None and arp_key:
                        redis_write_ack = cache.set_json(
                            arp_key,
                            _fenced_observation_payload(
                                result,
                                {"record": arp, "collected_at": arp_collected_at},
                                observation,
                            ),
                            kind="arp",
                            collected_at=arp_collected_at,
                        ) is True
                    _set_cache_source(
                        result,
                        "arp",
                        device,
                        "negative_postgres" if arp_negative else "postgres",
                        vrf=vrf,
                        redis_write_attempted=redis_write_attempted,
                        redis_write_ack=redis_write_ack,
                    )
            full_snapshot = None
            full_snapshot_at = ""
            full_snapshot_task_id = ""
            if _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                if cache is not None and arp_snapshot_key:
                    cached_snapshot = cache.get_json(arp_snapshot_key)
                    cached_snapshot = _cached_observation_is_current(
                        cached_snapshot,
                        expected_versions=arp_snapshot_versions,
                        result=result,
                        cache=cache,
                        kind="arp",
                    )
                    if isinstance(cached_snapshot, dict):
                        candidate_at = str(cached_snapshot.get("collected_at") or "")
                        if candidate_at and cache.is_fresh(
                            "negative" if cached_snapshot.get("negative") else "arp",
                            candidate_at,
                        ):
                            full_snapshot = list(cached_snapshot.get("records") or [])
                            full_snapshot_at = candidate_at
                            snapshot_source = (
                                "snapshot_negative_redis"
                                if cached_snapshot.get("negative") else "snapshot_redis"
                            )
                            _set_cache_source(
                                result,
                                "arp",
                                device,
                                "snapshot_negative_redis" if cached_snapshot.get("negative") else "snapshot_redis",
                                vrf=vrf,
                                variant="full_snapshot",
                            )
                if full_snapshot is None:
                    snapshot_observation = _find_fresh_observation(
                        tenant_id=tenant_id,
                        scope_hash=scope_hash,
                        network_domain_id=network_domain_id,
                        site_id=site_id,
                        vrf=vrf,
                        device_id=str(device.get("id") or ""),
                        kind="arp",
                        versions=arp_snapshot_versions,
                        result=result,
                    )
                    if snapshot_observation and snapshot_observation.get("coverage") == "full":
                        snapshot_records = snapshot_observation.get("records") or []
                        if isinstance(snapshot_records, list):
                            full_snapshot = snapshot_records
                            full_snapshot_at = str(snapshot_observation.get("collected_at") or "")
                            full_snapshot_task_id = str(snapshot_observation.get("query_task_id") or "")
                            snapshot_negative = not full_snapshot
                            snapshot_source = "snapshot_postgres"
                            redis_write_attempted = bool(full_snapshot_at and _redis_write_configured(cache, arp_snapshot_key))
                            redis_write_ack = None
                            if cache is not None and arp_snapshot_key and full_snapshot_at:
                                redis_write_ack = cache.set_json(
                                    arp_snapshot_key,
                                    _fenced_observation_payload(result, {
                                        "negative": snapshot_negative,
                                        "records": full_snapshot,
                                        "collected_at": full_snapshot_at,
                                    }, snapshot_observation),
                                    kind="negative" if snapshot_negative else "arp",
                                    collected_at=full_snapshot_at,
                                    retain_seconds=15 if snapshot_negative else None,
                                ) is True
                            _set_cache_source(
                                result,
                                "arp",
                                device,
                                "snapshot_postgres",
                                vrf=vrf,
                                variant="full_snapshot",
                                redis_write_attempted=redis_write_attempted,
                                redis_write_ack=redis_write_ack,
                            )
            if full_snapshot is not None and _is_newer_evidence(full_snapshot_at, arp_collected_at):
                matches = [
                    dict(record)
                    for record in full_snapshot
                    if isinstance(record, dict) and str(record.get("ip") or "") == target_ip
                ]
                unique_matches = {
                    (
                        str(item.get("mac") or ""),
                        str(item.get("interface") or ""),
                        str(item.get("vlan") or ""),
                    ): item
                    for item in matches
                }
                full_snapshot_at = full_snapshot_at or _now_iso()
                full_snapshot_task_id = full_snapshot_task_id or ""
                arp_collected_at = full_snapshot_at
                arp_task_id = full_snapshot_task_id
                if len(unique_matches) > 1:
                    arp = None
                    arp_negative = False
                    arp_status = "ambiguous"
                elif unique_matches:
                    arp = next(iter(unique_matches.values()))
                    arp_negative = False
                    arp_status = "found"
                else:
                    arp = None
                    arp_negative = True
                    arp_status = "not_found"
                if arp_status in {"found", "not_found"}:
                    if snapshot_source == "snapshot_negative_redis":
                        arp_source = snapshot_source
                    elif snapshot_source == "snapshot_negative_cli":
                        arp_source = snapshot_source
                    elif snapshot_source.startswith("snapshot_"):
                        arp_source = snapshot_source if arp_status == "found" else f"snapshot_negative_{snapshot_source.removeprefix('snapshot_')}"
            if arp is None and not arp_negative and arp_status != "ambiguous":
                fact = read_live_fact("arp", device, target_ip=target_ip,
                                      interface=str(route.get("interface") or ""))
                if fact is not None:
                    arp = dict(fact.record)
                    arp_status = "found"
                    arp_collected_at = fact.observed_at
                    arp_source = fact.source
            if arp is None and not arp_negative and arp_status != "ambiguous" and operation_budget_available():
                cli_result = _run_cli_with_device_lease(
                    device,
                    "arp",
                    lambda: (
                        legacy._targeted_arp_query_status(
                            device,
                            target_ip,
                            vrf if vrf != "default" else None,
                            force_refresh=True,
                        )
                        if callable(getattr(legacy, "_targeted_arp_query_status", None))
                        else legacy._targeted_arp_query(
                            device,
                            target_ip,
                            vrf if vrf != "default" else None,
                            force_refresh=True,
                        )
                    ),
                    owner_id=f"{result['run_id']}:arp",
                    task_context=_cli_task_context(
                        device=device,
                        scope=scope,
                        scope_hash=scope_hash,
                        target_ip=target_ip,
                        operation="arp",
                        force_refresh=force_refresh,
                        durable_run_id=durable_run_id,
                        run_owner_id=run_owner_id,
                        target=arp_target,
                        cancel_check=cancel_check,
                    ),
                    wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                )
                arp_value, arp_collected_at, arp_task_id, arp_metadata = _cli_result_parts(cli_result)
                arp, arp_status = _arp_query_parts(arp_value, arp_metadata)
                if arp_status in {"found", "not_found"}:
                    arp_source = "cli" if arp_status == "found" else "negative_cli"
                arp_collected_at = arp_collected_at or _now_iso()
                if arp_status == "unsupported":
                    collect_snapshot = getattr(legacy, "_collect_arp_snapshot", None)
                    if callable(collect_snapshot) and operation_budget_available():
                        snapshot_result = _run_cli_with_device_lease(
                            device,
                            "arp",
                            lambda: collect_snapshot(
                                device,
                                vrf if vrf != "default" else None,
                            ),
                            owner_id=f"{result['run_id']}:arp-snapshot",
                            task_context=_cli_task_context(
                                device=device,
                                scope=scope,
                                scope_hash=scope_hash,
                                target_ip="",
                                operation="arp",
                                force_refresh=force_refresh,
                                durable_run_id=durable_run_id,
                                run_owner_id=run_owner_id,
                                target=arp_snapshot_target,
                                cancel_check=cancel_check,
                            ),
                            wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                        )
                        snapshot_value, snapshot_at, snapshot_task_id, snapshot_status = _cli_result_parts(snapshot_result)
                        snapshot_records = list(snapshot_value or [])
                        snapshot_status_name = str(snapshot_status.get("status") or "").strip().lower()
                        if _is_complete_full_snapshot(snapshot_status, snapshot_records):
                            snapshot_at = snapshot_at or _now_iso()
                            snapshot_negative = snapshot_status_name == "not_found"
                            snapshot_retain_seconds = _snapshot_retain_seconds(
                                cache, "arp", snapshot_negative
                            )
                            persisted_snapshot = _persist_observation(
                                tenant_id=tenant_id,
                                scope_hash=scope_hash,
                                network_domain_id=network_domain_id,
                                site_id=site_id,
                                vrf=vrf,
                                device_id=str(device.get("id") or ""),
                                kind="arp",
                                records=snapshot_records,
                                coverage="full",
                                fresh_seconds=15 if snapshot_negative else None,
                                retain_seconds=snapshot_retain_seconds,
                                collected_at=snapshot_at,
                                query_task_id=snapshot_task_id,
                                result=result,
                                device=device,
                                target=arp_snapshot_target,
                            )
                            if persisted_snapshot:
                                reconciliation = _reconcile_full_snapshot_absences(
                                    tenant_id=tenant_id,
                                    scope_hash=scope_hash,
                                    network_domain_id=network_domain_id,
                                    site_id=site_id,
                                    vrf=vrf,
                                    device_id=str(device.get("id") or ""),
                                    kind="arp",
                                    records=snapshot_records,
                                    status=snapshot_status,
                                    collected_at=snapshot_at,
                                    query_task_id=snapshot_task_id,
                                    retain_seconds=_configured_observation_retain_seconds(cache, "arp"),
                                    versions=persisted_snapshot,
                                )
                                if reconciliation and reconciliation.get("applied"):
                                    redis_write_attempted = _redis_write_configured(cache, arp_snapshot_key)
                                    redis_write_ack = None
                                    snapshot_source = (
                                        "snapshot_negative_cli" if snapshot_negative else "snapshot_cli"
                                    )
                                    if cache is not None and arp_snapshot_key:
                                        redis_write_ack = cache.set_json(
                                            arp_snapshot_key,
                                            _fenced_observation_payload(result, {
                                                "negative": snapshot_negative,
                                                "records": snapshot_records,
                                                "collected_at": snapshot_at,
                                            }, persisted_snapshot),
                                            kind="negative" if snapshot_negative else "arp",
                                            collected_at=snapshot_at,
                                            retain_seconds=15 if snapshot_negative else None,
                                        ) is True
                                    matches = [
                                        dict(record)
                                        for record in snapshot_records
                                        if isinstance(record, dict) and str(record.get("ip") or "") == target_ip
                                    ]
                                    unique_matches = {
                                        (
                                            str(item.get("mac") or ""),
                                            str(item.get("interface") or ""),
                                            str(item.get("vlan") or ""),
                                        ): item
                                        for item in matches
                                    }
                                    arp_collected_at = snapshot_at
                                    arp_task_id = snapshot_task_id
                                    if len(unique_matches) > 1:
                                        arp = None
                                        arp_negative = False
                                        arp_status = "ambiguous"
                                    elif unique_matches:
                                        arp = next(iter(unique_matches.values()))
                                        arp_negative = False
                                        arp_status = "found"
                                    else:
                                        arp = None
                                        arp_negative = True
                                        arp_status = "not_found"
                                    _set_cache_source(
                                        result,
                                        "arp",
                                        device,
                                        "snapshot_negative_cli" if arp_status == "not_found" else "snapshot_cli",
                                        vrf=vrf,
                                        variant="full_snapshot",
                                        redis_write_attempted=redis_write_attempted,
                                        redis_write_ack=redis_write_ack,
                                    )
                                else:
                                    storage_failed = True
                                    arp_status = "query_failed"
                                    reconciliation_reason = (
                                        (reconciliation or {}).get("reason") or "persistence_failed"
                                    )
                                    result["coverage_gaps"].append(
                                        f"observation_reconcile_failed:{device.get('id')}:arp_snapshot:{reconciliation_reason}"
                                    )
                                    result["errors"].append(f"{label} ARP 快照失效协调失败")
                            else:
                                storage_failed = True
                                arp_status = "query_failed"
                                result["coverage_gaps"].append(
                                    f"observation_persist_failed:{device.get('id')}:arp_snapshot"
                                )
                        else:
                            snapshot_status_name = _snapshot_failure_reason(snapshot_status, snapshot_records)
                            arp_status = snapshot_status_name
                            result["errors"].append(f"{label} ARP 全表快照{arp_status}")
                            result["coverage_gaps"].append(f"arp_snapshot_{arp_status}:{device.get('id')}")
                if arp:
                    persisted = _persist_observation(
                        tenant_id=tenant_id,
                        scope_hash=scope_hash,
                        network_domain_id=network_domain_id,
                        site_id=site_id,
                        vrf=vrf,
                        device_id=str(arp.get("source_device_id") or device.get("id") or ""),
                        kind="arp",
                        target_ip=target_ip,
                        target_mac=str(arp.get("mac") or ""),
                        vlan_id=arp.get("vlan"),
                        records=dict(arp),
                        collected_at=arp_collected_at,
                        query_task_id=arp_task_id,
                        result=result,
                        device=device,
                        target=arp_snapshot_target if full_snapshot is not None else arp_target,
                    )
                    if persisted:
                        redis_write_attempted = _redis_write_configured(cache, arp_key)
                        redis_write_ack = None
                        if cache is not None and arp_key:
                            redis_write_ack = cache.set_json(
                                arp_key,
                                _fenced_observation_payload(
                                    result,
                                    {"record": dict(arp), "collected_at": arp_collected_at},
                                    persisted,
                                ),
                                kind="arp",
                                collected_at=arp_collected_at,
                            ) is True
                        _set_cache_source(
                            result,
                            "arp",
                            device,
                            arp_source or "cli",
                            vrf=vrf,
                            redis_write_attempted=redis_write_attempted,
                            redis_write_ack=redis_write_ack,
                        )
                    else:
                        storage_failed = True
                        result["coverage_gaps"].append(f"observation_persist_failed:{device.get('id')}:arp")
                elif arp_status == "not_found":
                    arp_negative = True
                    persisted = _persist_observation(
                        tenant_id=tenant_id,
                        scope_hash=scope_hash,
                        network_domain_id=network_domain_id,
                        site_id=site_id,
                        vrf=vrf,
                        device_id=str(device.get("id") or ""),
                        kind="arp",
                        target_ip=target_ip,
                        records={"not_found": True},
                        fresh_seconds=15,
                        retain_seconds=15,
                        collected_at=arp_collected_at,
                        query_task_id=arp_task_id,
                        result=result,
                        device=device,
                        target=arp_target,
                    )
                    if persisted:
                        redis_write_attempted = _redis_write_configured(cache, arp_key)
                        redis_write_ack = None
                        if cache is not None and arp_key:
                            redis_write_ack = cache.set_json(
                                arp_key,
                                _fenced_observation_payload(
                                    result,
                                    {"negative": True, "collected_at": arp_collected_at},
                                    persisted,
                                ),
                                kind="negative",
                                collected_at=arp_collected_at,
                                retain_seconds=15,
                            ) is True
                        _set_cache_source(
                            result,
                            "arp",
                            device,
                            arp_source or "negative_cli",
                            vrf=vrf,
                            redis_write_attempted=redis_write_attempted,
                            redis_write_ack=redis_write_ack,
                        )
                    else:
                        storage_failed = True
                        result["coverage_gaps"].append(f"observation_persist_failed:{device.get('id')}:arp")
                else:
                    result["errors"].append(f"{label} ARP 查询{arp_status}")
                    result["coverage_gaps"].append(f"arp_{arp_status}:{device.get('id')}")
        except Exception as exc:
            arp_status = "query_failed"
            result["coverage_gaps"].append(f"arp_failed:{device.get('id')}")
            result["errors"].append(f"{label} ARP 查询失败")
            _set_cache_source(result, "arp", device, "query_failed", vrf=vrf)
            logger.debug("[IPLocatorV2] ARP query failed for %s: %s", label, exc)
            continue
        if not arp and arp_status == "not_found" and enable_ping and time.monotonic() < deadline:
            if _trigger_gateway_wakeup_ping(device, target_ip, vrf):
                try:
                    retry_raw = _run_cli_with_device_lease(
                        device,
                        "arp",
                        lambda dev=device, ip=target_ip, vrf_name=vrf: legacy._targeted_arp_query_status(
                            dev, ip, vrf=vrf_name,
                        ),
                        owner_id=owner_id,
                        task_context=_task_context(
                            durable_run_id=durable_run_id,
                            run_owner_id=run_owner_id,
                            tenant_id=tenant_id,
                            scope_hash=scope_hash,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf_name=vrf,
                            start_device_id=start_device_id,
                            target_ip=target_ip,
                            force_refresh=True,
                            target=arp_target,
                            cancel_check=cancel_check,
                        ),
                        wait_seconds=max(1, min(15, int(deadline - time.monotonic()))),
                    )
                    retry_val, retry_at, _retry_task, retry_meta = _cli_result_parts(retry_raw)
                    arp, arp_status = _arp_query_parts(retry_val, retry_meta)
                    if arp:
                        arp_collected_at = retry_at or _now_iso()
                        result.setdefault("warnings", []).append(f"gateway_ping_wakeup_succeeded:{device.get('id')}")
                except Exception:
                    pass
        if not arp and arp_status == "not_found":
            result["coverage_gaps"].append(f"arp_not_found:{device.get('id')}")
            continue
        if not arp and arp_status == "ambiguous":
            result["coverage_gaps"].append(f"arp_ambiguous:{device.get('id')}")
            result["errors"].append(f"{label} 存在多个冲突的 ARP 记录")
            continue
        if not arp:
            continue
        arp_item = dict(arp)
        arp_item.update({
            "device_id": str(arp_item.get("source_device_id") or device.get("id") or ""),
            "device": arp_item.get("source_device") or label,
            "collected_at": arp_collected_at or _now_iso(),
            "vrf": vrf,
            "route_prefix": route.get("destination") or "",
            "source": arp_source or "cli",
        })
        if arp_item.get("is_proxy") or _is_virtual_gateway_mac(arp_item.get("mac")):
            reason = "arp_proxy_or_virtual_gateway"
            result["coverage_gaps"].append(f"{reason}:{device.get('id')}")
            result["errors"].append(f"{label} 返回的是代理或虚拟网关 ARP，不能作为终端 MAC")
            result["arp_evidence"].append(arp_item)
            continue
        local_interface = (
            str(arp_item.get("interface") or "").strip()
            if arp_item.get("is_local")
            else _local_interface_for_mac(
                str(arp_item.get("device_id") or device.get("id") or ""),
                str(arp_item.get("mac") or ""),
            )
        )
        if local_interface:
            arp_item["is_local"] = True
            result["arp_evidence"].append(arp_item)
            _include_evidence_timestamp(result, arp_item["collected_at"])
            local_location = {
                "device_id": str(arp_item.get("device_id") or device.get("id") or ""),
                "device": arp_item.get("device") or label,
                "port": local_interface,
                "ip": target_ip,
                "mac": arp_item.get("mac") or "",
                "confidence": "device_interface",
            }
            local_candidates.append(local_location)
            continue
        result["arp_evidence"].append(arp_item)
        _include_evidence_timestamp(result, arp_item["collected_at"])
        arp_age = _route_age_seconds(arp_item["collected_at"])
        if arp_age is not None:
            result["freshness"]["arp"] = max(int(result["freshness"]["arp"] or 0), arp_age)
        _include_evidence_timestamp(result, arp_item["collected_at"])
        _log_trace_step(
            result,
            f"[{label}] ARP 命中: {target_ip} -> MAC {legacy._format_mac(str(arp_item.get('mac') or ''))}, "
            f"VLAN {arp_item.get('vlan') or '-'}, 接口 {arp_item.get('interface') or '-'}",
        )
        arp_hits.append((device, arp_item, l3_path))

    if cancelled:
        result["status"] = "cancelled"
        result["conclusion"] = "cancelled"
        result["completed_at"] = _now_iso()
        return result
    # Compare all observed ARP identities before choosing a terminal. A
    # local-interface hit or a successful downstream FDB must not erase a
    # competing IP/MAC mapping from another gateway.
    observed_macs = {
        legacy._normalize_mac(str(item.get("mac") or ""))
        for item in result["arp_evidence"]
        if not item.get("is_proxy") and not _is_virtual_gateway_mac(item.get("mac"))
    } - {""}
    if (len(observed_macs) > 1 or len(local_candidates) > 1
            or (local_candidates and arp_hits)):
        result["status"] = "partial"
        result["conclusion"] = "ambiguous_arp_source"
        result["coverage_gaps"].append("arp_ambiguous:competing_gateway_evidence")
        result["terminal_candidates"] = local_candidates
        result["completed_at"] = _now_iso()
        return result
    if local_candidates:
        incomplete = deadline_exceeded or any(
            str(gap).startswith(("arp_failed:", "arp_query_failed:", "arp_parse_incomplete:",
                                 "arp_ambiguous:", "arp_unsupported:", "observation_persist_failed:",
                                 "route_failed:", "task_deadline_exceeded"))
            for gap in result["coverage_gaps"]
        )
        result["status"] = "partial" if incomplete else "completed"
        result["conclusion"] = "path_has_unverified_branch" if incomplete else "device_interface"
        result["found"] = not incomplete
        result["location"] = local_candidates[0]
        result["terminal_candidates"] = local_candidates
        result["completed_at"] = _now_iso()
        return add_legacy_compatibility(result)
    if not arp_hits:
        _attach_historical_last_seen(
            result, target_ip, tenant_id=tenant_id, site_id=site_id,
            vrf=vrf, authorized_device_ids=authorized_device_ids,
        )
        result["status"] = "partial" if deadline_exceeded or result["coverage_gaps"] else "failed"
        has_unsupported_arp = any(str(gap).startswith("arp_unsupported:") for gap in result["coverage_gaps"])
        has_failed_arp = any(
            str(gap).startswith(("arp_query_failed:", "arp_parse_incomplete:", "arp_failed:"))
            for gap in result["coverage_gaps"]
        )
        has_special_arp = any(
            str(gap).startswith(("arp_proxy_or_virtual_gateway:", "arp_ambiguous:"))
            for gap in result["coverage_gaps"]
        )
        result["conclusion"] = (
            "deadline_exceeded" if deadline_exceeded
            else "unsupported" if has_unsupported_arp
            else "query_failed" if has_failed_arp
            else "ambiguous_arp_source" if has_special_arp
            else "arp_not_found"
        )
        result["completed_at"] = _now_iso()
        return result
    if deadline_exceeded:
        result["status"] = "partial"
        result["conclusion"] = "deadline_exceeded"
        result["completed_at"] = _now_iso()
        return result

    # MAC recursion starts at each ARP hit, then follows only known topology
    # neighbours.  All SQL reads are finished before a CLI call is made.
    final_candidates: list[dict[str, Any]] = []
    visited_l2: set[tuple[str, str, str]] = set()
    try:
        conn = get_db_connection()
    except Exception:
        conn = None
    try:
        for gateway, arp, l3_path in arp_hits:
            mac = legacy._normalize_mac(str(arp.get("mac") or ""))
            if not mac:
                continue
            queue: list[tuple[dict[str, Any], list[dict[str, Any]], set[str]]] = [(gateway, [], set())]
            while queue:
                if not operation_budget_available():
                    break
                current, path, visited = queue.pop(0)
                current_id = str(current.get("id") or "")
                if not current_id or current_id in visited or len(path) >= limits.max_l2_hops:
                    if len(path) >= limits.max_l2_hops:
                        result["coverage_gaps"].append("L2 路径超过最大跳数")
                    continue
                visited = set(visited) | {current_id}
                pair = (current_id, mac, str(arp.get("vlan") or ""))
                if pair in visited_l2:
                    continue
                if current_id not in queried_device_ids and len(queried_device_ids) >= limits.max_devices:
                    result["coverage_gaps"].append("device_budget_exceeded")
                    queue.insert(0, (current, path, visited))
                    break
                queried_device_ids.add(current_id)
                visited_l2.add(pair)
                label = _device_label(current)
                if label not in result["queried_devices"]["mac"]:
                    result["queried_devices"]["mac"].append(label)
                try:
                    vlan_hint = str(arp.get("vlan") or "")
                    mac_key = _cache_key(cache, "mac", scope_hash, current_id, vrf, mac, vlan_hint)
                    mac_snapshot_key = _cache_key(cache, "mac_snapshot", scope_hash, current_id, vrf)
                    mac_target = {"platform": _normalise_platform(current), "vlan": vlan_hint}
                    mac_versions = _pipeline_versions("mac", current, mac_target)
                    mac_snapshot_target = {
                        "snapshot": "full",
                        "platform": _normalise_platform(current),
                        "profile_id": str(current.get("platform_profile_id") or ""),
                    }
                    mac_snapshot_versions = _pipeline_versions("mac", current, mac_snapshot_target)
                    records = []
                    status = {}
                    mac_collected_at = ""
                    mac_task_id = ""
                    mac_negative = False
                    if cache is not None and mac_key and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                        cached_mac = cache.get_json(mac_key)
                        cached_mac = _cached_observation_is_current(
                            cached_mac,
                            expected_versions=mac_versions,
                            result=result,
                            cache=cache,
                            kind="mac",
                        )
                        if isinstance(cached_mac, dict):
                            cached_kind = "negative" if cached_mac.get("negative") else "mac"
                            if cache.is_fresh(cached_kind, cached_mac.get("collected_at")):
                                mac_negative = bool(cached_mac.get("negative"))
                                records = list(cached_mac.get("records") or [])
                                status = dict(cached_mac.get("status") or {})
                                mac_collected_at = str(cached_mac.get("collected_at") or "")
                                _set_cache_source(
                                    result,
                                    "mac",
                                    current,
                                    "negative_redis" if mac_negative else "redis",
                                    vrf=vrf,
                                )
                    if not records and not mac_negative and _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                        observation = _find_fresh_observation(
                            tenant_id=tenant_id,
                            scope_hash=scope_hash,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=vrf,
                            device_id=current_id,
                            kind="mac",
                            target_mac=mac,
                            vlan_id=vlan_hint,
                            versions=mac_versions,
                            result=result,
                        )
                        if observation:
                            stored_records = observation.get("records") or {}
                            mac_collected_at = str(observation.get("collected_at") or "")
                            mac_negative = bool(stored_records.get("not_found")) if isinstance(stored_records, dict) else False
                            records = list(stored_records) if isinstance(stored_records, list) else []
                            status = dict(stored_records.get("status") or {}) if isinstance(stored_records, dict) else {"status": "found"}
                            redis_write_attempted = bool((records or mac_negative) and _redis_write_configured(cache, mac_key))
                            redis_write_ack = None
                            if records and cache is not None and mac_key:
                                redis_write_ack = cache.set_json(
                                    mac_key,
                                    _fenced_observation_payload(
                                        result,
                                        {"records": records, "status": status, "collected_at": mac_collected_at},
                                        observation,
                                    ),
                                    kind="mac",
                                    collected_at=mac_collected_at,
                                ) is True
                            elif mac_negative and cache is not None and mac_key:
                                redis_write_ack = cache.set_json(
                                    mac_key,
                                    _fenced_observation_payload(
                                        result,
                                        {"negative": True, "records": [], "status": {"status": "not_found"}, "collected_at": mac_collected_at},
                                        observation,
                                    ),
                                    kind="negative",
                                    collected_at=mac_collected_at,
                                ) is True
                            _set_cache_source(
                                result,
                                "mac",
                                current,
                                "negative_postgres" if mac_negative else "postgres",
                                vrf=vrf,
                                redis_write_attempted=redis_write_attempted,
                                redis_write_ack=redis_write_ack,
                            )
                    full_snapshot_records = None
                    full_snapshot_at = ""
                    if _may_reuse_locator_facts(force_refresh, scope_hash, target_ip):
                        if cache is not None and mac_snapshot_key:
                            cached_snapshot = cache.get_json(mac_snapshot_key)
                            cached_snapshot = _cached_observation_is_current(
                                cached_snapshot,
                                expected_versions=mac_snapshot_versions,
                                result=result,
                                cache=cache,
                                kind="mac",
                            )
                            if isinstance(cached_snapshot, dict):
                                candidate_at = str(cached_snapshot.get("collected_at") or "")
                                if candidate_at and cache.is_fresh(
                                    "negative" if cached_snapshot.get("negative") else "mac",
                                    candidate_at,
                                ):
                                    full_snapshot_records = list(cached_snapshot.get("records") or [])
                                    full_snapshot_at = candidate_at
                                    _set_cache_source(
                                        result,
                                        "mac",
                                        current,
                                        "snapshot_negative_redis" if cached_snapshot.get("negative") else "snapshot_redis",
                                        vrf=vrf,
                                        variant="full_snapshot",
                                    )
                        if full_snapshot_records is None:
                            snapshot_observation = _find_fresh_observation(
                                tenant_id=tenant_id,
                                scope_hash=scope_hash,
                                network_domain_id=network_domain_id,
                                site_id=site_id,
                                vrf=vrf,
                                device_id=current_id,
                                kind="mac",
                                versions=mac_snapshot_versions,
                                result=result,
                            )
                            if snapshot_observation and snapshot_observation.get("coverage") == "full":
                                stored_snapshot = snapshot_observation.get("records") or []
                                if isinstance(stored_snapshot, list):
                                    full_snapshot_records = stored_snapshot
                                    full_snapshot_at = str(snapshot_observation.get("collected_at") or "")
                                    snapshot_negative = not full_snapshot_records
                                    redis_write_attempted = bool(full_snapshot_at and _redis_write_configured(cache, mac_snapshot_key))
                                    redis_write_ack = None
                                    if cache is not None and mac_snapshot_key and full_snapshot_at:
                                        redis_write_ack = cache.set_json(
                                            mac_snapshot_key,
                                                _fenced_observation_payload(result, {
                                                    "negative": snapshot_negative,
                                                    "records": full_snapshot_records,
                                                    "collected_at": full_snapshot_at,
                                                }, snapshot_observation),
                                            kind="negative" if snapshot_negative else "mac",
                                            collected_at=full_snapshot_at,
                                            retain_seconds=15 if snapshot_negative else None,
                                        ) is True
                                    _set_cache_source(
                                        result,
                                        "mac",
                                        current,
                                        "snapshot_postgres",
                                        vrf=vrf,
                                        variant="full_snapshot",
                                        redis_write_attempted=redis_write_attempted,
                                        redis_write_ack=redis_write_ack,
                                    )
                    if (
                        full_snapshot_records is not None
                        and _is_newer_evidence(full_snapshot_at, mac_collected_at)
                    ):
                        records = [
                            dict(record)
                            for record in full_snapshot_records
                            if isinstance(record, dict)
                            and legacy._normalize_mac(str(record.get("mac") or "")) == mac
                        ]
                        mac_collected_at = full_snapshot_at
                        mac_negative = not records
                        status = {
                            "status": "found" if records else "not_found",
                            "source": "full_snapshot",
                        }
                    if not records and not mac_negative and not (status and status.get("status") in {"unsupported", "query_failed", "disabled"}):
                        # A CLI ARP fact may not carry an address-space ID.
                        # Do not use cross-device SNMP context by VRF name alone.
                        expected_space = str(arp.get("address_space_id") or "")
                        source_id = str(arp.get("device_id") or "")
                        fact = (
                            read_live_fact("mac", current, mac=mac, vlan=vlan_hint,
                                           expected_space=expected_space)
                            if expected_space or source_id == current_id else None
                        )
                        if fact is not None:
                            records = [dict(fact.record)]
                            mac_collected_at = fact.observed_at
                            status = {"status": "found", "source": fact.source}
                    if not records and not mac_negative and not (status and status.get("status") in {"unsupported", "query_failed", "disabled"}) and operation_budget_available():
                        mac_result = _run_cli_with_device_lease(
                            current,
                            "mac",
                            lambda: _targeted_mac_query_for_trace(current, mac),
                            owner_id=f"{result['run_id']}:mac",
                            task_context=_cli_task_context(
                                device=current,
                                scope=scope,
                                scope_hash=scope_hash,
                                target_ip=target_ip,
                                operation="mac",
                                target_mac=mac,
                                vlan_id=vlan_hint,
                                force_refresh=force_refresh,
                                durable_run_id=durable_run_id,
                                run_owner_id=run_owner_id,
                                target=mac_target,
                                cancel_check=cancel_check,
                            ),
                            wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                        )
                        mac_result_value, mac_collected_at, mac_task_id, status = _cli_result_parts(mac_result)
                        records = list(mac_result_value or [])
                        mac_collected_at = mac_collected_at or _now_iso()
                        if isinstance(status, dict) and status.get("status") == "unsupported":
                            collect_snapshot = getattr(legacy, "_collect_mac_table_snapshot", None)
                            if callable(collect_snapshot) and operation_budget_available():
                                snapshot_result = _run_cli_with_device_lease(
                                    current,
                                    "mac",
                                    lambda: collect_snapshot(current),
                                    owner_id=f"{result['run_id']}:mac-snapshot",
                                    task_context=_cli_task_context(
                                        device=current,
                                        scope=scope,
                                        scope_hash=scope_hash,
                                        target_ip="",
                                        operation="mac",
                                        target_mac="",
                                        force_refresh=force_refresh,
                                        durable_run_id=durable_run_id,
                                        run_owner_id=run_owner_id,
                                        target=mac_snapshot_target,
                                        cancel_check=cancel_check,
                                    ),
                                    wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                                )
                                snapshot_value, snapshot_at, snapshot_task_id, snapshot_status = _cli_result_parts(snapshot_result)
                                full_records = list(snapshot_value or [])
                                snapshot_status_name = str(snapshot_status.get("status") or "").strip().lower()
                                if _is_complete_full_snapshot(snapshot_status, full_records):
                                    snapshot_at = snapshot_at or _now_iso()
                                    snapshot_negative = snapshot_status_name == "not_found"
                                    snapshot_retain_seconds = _snapshot_retain_seconds(
                                        cache, "mac", snapshot_negative
                                    )
                                    persisted_snapshot = _persist_observation(
                                        tenant_id=tenant_id,
                                        scope_hash=scope_hash,
                                        network_domain_id=network_domain_id,
                                        site_id=site_id,
                                        vrf=vrf,
                                        device_id=current_id,
                                        kind="mac",
                                        records=full_records,
                                        coverage="full",
                                        fresh_seconds=15 if snapshot_negative else None,
                                        retain_seconds=snapshot_retain_seconds,
                                        collected_at=snapshot_at,
                                        query_task_id=snapshot_task_id,
                                        result=result,
                                        device=current,
                                        target=mac_snapshot_target,
                                    )
                                    if persisted_snapshot:
                                        reconciliation = _reconcile_full_snapshot_absences(
                                            tenant_id=tenant_id,
                                            scope_hash=scope_hash,
                                            network_domain_id=network_domain_id,
                                            site_id=site_id,
                                            vrf=vrf,
                                            device_id=current_id,
                                            kind="mac",
                                            records=full_records,
                                            status=snapshot_status,
                                            collected_at=snapshot_at,
                                            query_task_id=snapshot_task_id,
                                            retain_seconds=_configured_observation_retain_seconds(cache, "mac"),
                                            versions=persisted_snapshot,
                                        )
                                        if reconciliation and reconciliation.get("applied"):
                                            redis_write_attempted = _redis_write_configured(cache, mac_snapshot_key)
                                            redis_write_ack = None
                                            if cache is not None and mac_snapshot_key:
                                                redis_write_ack = cache.set_json(
                                                    mac_snapshot_key,
                                                    _fenced_observation_payload(result, {
                                                        "negative": snapshot_negative,
                                                        "records": full_records,
                                                        "collected_at": snapshot_at,
                                                    }, persisted_snapshot),
                                                    kind="negative" if snapshot_negative else "mac",
                                                    collected_at=snapshot_at,
                                                    retain_seconds=15 if snapshot_negative else None,
                                                ) is True
                                            records = [
                                                dict(record)
                                                for record in full_records
                                                if isinstance(record, dict)
                                                and legacy._normalize_mac(str(record.get("mac") or "")) == mac
                                            ]
                                            mac_collected_at = snapshot_at
                                            mac_task_id = snapshot_task_id
                                            mac_negative = not records
                                            status = {
                                                "status": "found" if records else "not_found",
                                                "source": "full_snapshot",
                                            }
                                            _set_cache_source(
                                                result,
                                                "mac",
                                                current,
                                                "snapshot_negative_cli" if mac_negative else "snapshot_cli",
                                                vrf=vrf,
                                                variant="full_snapshot",
                                                redis_write_attempted=redis_write_attempted,
                                                redis_write_ack=redis_write_ack,
                                            )
                                        else:
                                            storage_failed = True
                                            records = []
                                            status = {"status": "query_failed", "error_code": "OBSERVATION_RECONCILE_FAILED"}
                                            reconciliation_reason = (
                                                (reconciliation or {}).get("reason") or "persistence_failed"
                                            )
                                            result["coverage_gaps"].append(
                                                f"observation_reconcile_failed:{current_id}:mac_snapshot:{reconciliation_reason}"
                                            )
                                            result["errors"].append(f"{label} MAC 快照失效协调失败")
                                    else:
                                        storage_failed = True
                                        records = []
                                        status = {"status": "query_failed", "error_code": "OBSERVATION_PERSIST_FAILED"}
                                        result["coverage_gaps"].append(
                                            f"observation_persist_failed:{current_id}:mac_snapshot"
                                        )
                                else:
                                    records = []
                                    snapshot_status_name = _snapshot_failure_reason(snapshot_status, full_records)
                                    status = {"status": snapshot_status_name}
                                    result["errors"].append(
                                        f"{label} MAC 全表快照{snapshot_status_name}"
                                    )
                                    result["coverage_gaps"].append(
                                        f"mac_snapshot_{snapshot_status_name}:{current_id}"
                                    )
                        if records:
                            persisted = _persist_observation(
                                tenant_id=tenant_id,
                                scope_hash=scope_hash,
                                network_domain_id=network_domain_id,
                                site_id=site_id,
                                vrf=vrf,
                                device_id=current_id,
                                kind="mac",
                                target_mac=mac,
                                vlan_id=vlan_hint,
                                records=records,
                                collected_at=mac_collected_at,
                                query_task_id=mac_task_id,
                                result=result,
                                device=current,
                                target=mac_snapshot_target if full_snapshot_records is not None else mac_target,
                            )
                            if persisted:
                                redis_write_attempted = _redis_write_configured(cache, mac_key)
                                redis_write_ack = None
                                if cache is not None and mac_key:
                                    redis_write_ack = cache.set_json(
                                        mac_key,
                                        _fenced_observation_payload(
                                            result,
                                            {"records": records, "status": status, "collected_at": mac_collected_at},
                                            persisted,
                                        ),
                                        kind="mac",
                                        collected_at=mac_collected_at,
                                    ) is True
                                _set_cache_source(
                                    result,
                                    "mac",
                                    current,
                                    "cli",
                                    vrf=vrf,
                                    redis_write_attempted=redis_write_attempted,
                                    redis_write_ack=redis_write_ack,
                                )
                            else:
                                storage_failed = True
                                result["coverage_gaps"].append(f"observation_persist_failed:{current_id}:mac")
                        elif isinstance(status, dict) and status.get("status") == "not_found":
                            mac_negative = True
                            persisted = _persist_observation(
                                tenant_id=tenant_id,
                                scope_hash=scope_hash,
                                network_domain_id=network_domain_id,
                                site_id=site_id,
                                vrf=vrf,
                                device_id=current_id,
                                kind="mac",
                                target_mac=mac,
                                vlan_id=vlan_hint,
                                records={"not_found": True, "status": status},
                                fresh_seconds=15,
                                retain_seconds=15,
                                collected_at=mac_collected_at,
                                query_task_id=mac_task_id,
                                result=result,
                                device=current,
                                target=mac_target,
                            )
                            if persisted:
                                redis_write_attempted = _redis_write_configured(cache, mac_key)
                                redis_write_ack = None
                                if cache is not None and mac_key:
                                    redis_write_ack = cache.set_json(
                                        mac_key,
                                        _fenced_observation_payload(
                                            result,
                                            {"negative": True, "records": [], "status": status, "collected_at": mac_collected_at},
                                            persisted,
                                        ),
                                        kind="negative",
                                        collected_at=mac_collected_at,
                                        retain_seconds=15,
                                    ) is True
                                _set_cache_source(
                                    result,
                                    "mac",
                                    current,
                                    "negative_cli",
                                    vrf=vrf,
                                    redis_write_attempted=redis_write_attempted,
                                    redis_write_ack=redis_write_ack,
                                )
                            else:
                                storage_failed = True
                                result["coverage_gaps"].append(f"observation_persist_failed:{current_id}:mac")
                    if records:
                        if len(records) > limits.max_candidates_per_hop:
                            result["coverage_gaps"].append(f"mac_candidate_budget_exceeded:{current_id}")
                        _include_evidence_timestamp(result, mac_collected_at)
                except Exception as exc:
                    records = []
                    status = {"status": "query_failed", "reason": str(exc)}
                    result["coverage_gaps"].append(f"mac_failed:{current_id}")
                    _set_cache_source(result, "mac", current, "query_failed", vrf=vrf)
                if records and vlan_hint:
                    vlan_records = [
                        record for record in records
                        if str(record.get("vlan") or "").strip() == vlan_hint
                    ]
                    unknown_vlan_records = [record for record in records if not str(record.get("vlan") or "").strip()]
                    if vlan_records:
                        records = vlan_records
                    elif unknown_vlan_records:
                        records = []
                        status = {"status": "vlan_unknown"}
                        result["coverage_gaps"].append(f"mac_vlan_evidence_missing:{current_id}")
                    else:
                        # VLAN Mapping / QinQ translation: preserve matched MAC
                        # records with explicit vlan_translated marker instead of
                        # discarding valid L2 forwarding evidence.
                        translated_vlans = sorted({
                            str(record.get("vlan") or "").strip()
                            for record in records
                            if str(record.get("vlan") or "").strip()
                        })
                        for record in records:
                            record["vlan_translated"] = True
                            record["expected_vlan"] = vlan_hint
                        result.setdefault("warnings", []).append(
                            f"mac_vlan_translated:{current_id}:{vlan_hint}->{','.join(translated_vlans)}"
                        )
                        # A VLAN change is a hint, not proof of QinQ/translation.
                        result["coverage_gaps"].append(f"mac_vlan_translation_unverified:{current_id}")
                if not records:
                    if isinstance(status, dict) and status.get("status") == "vlan_unknown":
                        result["errors"].append(f"{label} 的 MAC 记录缺少 VLAN，不能确认二层域")
                        continue
                    mac_status = str(status.get("status") or "").strip().lower() if isinstance(status, dict) else ""
                    gateway_id = str(arp.get("device_id") or arp.get("source_device_id") or "")
                    arp_egress_port = str(arp.get("interface") or "").strip()
                    arp_egress_norm = re.sub(
                        r"\s+", "", legacy.normalize_interface_name(arp_egress_port).lower()
                    )
                    arp_egress_is_physical = bool(
                        arp_egress_norm
                        and (
                            _LAG_NAME_RE.match(arp_egress_norm)
                            or _PHYSICAL_MEMBER_TOKEN_RE.fullmatch(
                                re.sub(r"\s+", "", arp_egress_port)
                            )
                        )
                    )
                    can_follow_arp_egress = (
                        mac_status in {"unsupported", "disabled"}
                        or (
                            mac_status == "not_found"
                            and current_id == gateway_id
                            and arp_egress_is_physical
                        )
                    )
                    if can_follow_arp_egress and current_id == gateway_id:
                        lookup_ports = []
                        candidate_ports = (
                            (arp_egress_port,)
                            if mac_status == "not_found"
                            else (
                                arp.get("interface"),
                                (l3_path[-1].get("interface") if l3_path else ""),
                            )
                        )
                        for candidate_port in candidate_ports:
                            selected_port = str(candidate_port or "").strip()
                            normalized_port = legacy.normalize_interface_name(selected_port).lower()
                            if selected_port and all(
                                legacy.normalize_interface_name(existing).lower() != normalized_port
                                for existing in lookup_ports
                            ):
                                lookup_ports.append(selected_port)
                        downstream = []
                        discovered_port = ""
                        for candidate_port in lookup_ports:
                            if mac_status == "not_found":
                                _log_trace_step(
                                    result,
                                    f"[{label}] 目标 MAC 未命中本机 MAC 表，沿 ARP 出接口 {candidate_port} 查询下联邻居",
                                )
                            downstream = (
                                _topology_neighbors(conn, current_id, candidate_port)
                                if conn is not None and not force_refresh else []
                            )
                            if not downstream:
                                downstream, _, _, neighbor_status = _load_lldp_snapshot(
                                    current,
                                    candidate_port,
                                    cache=cache,
                                    scope=scope,
                                    scope_hash=scope_hash,
                                    tenant_id=tenant_id,
                                    target_ip=target_ip,
                                    network_domain_id=network_domain_id,
                                    site_id=site_id,
                                    vrf=vrf,
                                    force_refresh=force_refresh,
                                    durable_run_id=durable_run_id,
                                    run_owner_id=run_owner_id,
                                    cancel_check=cancel_check,
                                    result=result,
                                    wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                                )
                                if neighbor_status.get("status") in {"unsupported", "query_failed", "parse_incomplete"}:
                                    result["coverage_gaps"].append(
                                        f"neighbor_{neighbor_status.get('status')}:{current_id}"
                                    )
                            if downstream:
                                discovered_port = candidate_port
                                break
                        if len(downstream) > limits.max_candidates_per_hop:
                            result["coverage_gaps"].append(
                                f"neighbor_candidate_budget_exceeded:{current_id}:{discovered_port}"
                            )
                        child_devices = []
                        for neighbor in downstream[: limits.max_candidates_per_hop]:
                            neighbor_candidates = (
                                _neighbor_device_candidates(conn, neighbor, by_id)
                                if conn is not None else []
                            )
                            if len(neighbor_candidates) > 1:
                                result["coverage_gaps"].append(
                                    f"neighbor_ambiguous:{neighbor.get('neighbor_ip') or neighbor.get('neighbor_name') or current_id}"
                                )
                            neighbor_device = neighbor_candidates[0] if len(neighbor_candidates) == 1 else None
                            if neighbor_device and str(neighbor_device.get("id") or "") not in visited:
                                child_devices.append(neighbor_device)
                            elif neighbor.get("neighbor_name") or neighbor.get("neighbor_id"):
                                result["coverage_gaps"].append(
                                    f"neighbor_unmanaged:{neighbor.get('neighbor_name') or neighbor.get('neighbor_id')}"
                                )
                        if child_devices and discovered_port:
                            bridge_hop = {
                                "device_id": current_id,
                                "device": label,
                                "port": discovered_port,
                                "mac": mac,
                                "vlan": vlan_hint,
                                "type": "l3_egress",
                                "source": "arp_interface_topology",
                                "is_uplink": True,
                                "neighbors": [
                                    {"device_id": str(item.get("id") or ""), "device": _device_label(item)}
                                    for item in child_devices
                                ],
                            }
                            result["l2_paths"].append({
                                "l3_path": l3_path,
                                "hops": path + [bridge_hop],
                            })
                            for child in child_devices:
                                queue.append((child, path + [bridge_hop], visited))
                            continue
                        result["coverage_gaps"].append(
                            f"l2_entry_unknown:{current_id}:{discovered_port or (lookup_ports[0] if lookup_ports else 'unknown')}"
                        )
                        reason = (
                            "目标 MAC 未命中，且 ARP 出接口无法映射到唯一的下游交换机"
                            if mac_status == "not_found"
                            else "无 MAC/FDB 查询能力，且 ARP 出接口无法映射到唯一的下游交换机"
                        )
                        result["errors"].append(f"{label} {reason}")
                        continue
                    if mac_status == "not_found" and path and operation_budget_available():
                        _log_trace_step(
                            result,
                            f"[{label}] 本机 MAC 表未命中，沿已确认拓扑检查未访问的 LLDP 下游交换机",
                        )
                        all_neighbors, _neighbor_at, _neighbor_task, all_neighbor_status = _load_lldp_snapshot(
                            current,
                            "",
                            cache=cache,
                            scope=scope,
                            scope_hash=scope_hash,
                            tenant_id=tenant_id,
                            target_ip=target_ip,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=vrf,
                            force_refresh=force_refresh,
                            durable_run_id=durable_run_id,
                            run_owner_id=run_owner_id,
                            cancel_check=cancel_check,
                            result=result,
                            wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                            all_ports=True,
                        )
                        all_neighbor_status_name = str(all_neighbor_status.get("status") or "").lower()
                        if all_neighbor_status_name in {"unsupported", "query_failed", "parse_incomplete"}:
                            result["coverage_gaps"].append(
                                f"neighbor_{all_neighbor_status_name}:{current_id}:full_snapshot"
                            )
                        else:
                            if len(all_neighbors) > limits.max_candidates_per_hop:
                                result["coverage_gaps"].append(
                                    f"neighbor_candidate_budget_exceeded:{current_id}:full_snapshot"
                                )
                            upstream_device_ids = set(visited)
                            upstream_device_ids.update(
                                str(step.get("device_id") or "")
                                for step in l3_path
                                if isinstance(step, Mapping) and step.get("device_id")
                            )
                            children: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
                            for neighbor in all_neighbors[: limits.max_candidates_per_hop]:
                                local_port = str(neighbor.get("local_interface") or "").strip()
                                if not local_port:
                                    result["coverage_gaps"].append(
                                        f"neighbor_local_port_missing:{current_id}"
                                    )
                                    continue
                                neighbor_candidates = (
                                    _neighbor_device_candidates(conn, neighbor, by_id)
                                    if conn is not None else []
                                )
                                if len(neighbor_candidates) > 1:
                                    result["coverage_gaps"].append(
                                        f"neighbor_ambiguous:{neighbor.get('neighbor_ip') or neighbor.get('neighbor_name') or current_id}"
                                    )
                                    continue
                                if not neighbor_candidates:
                                    if neighbor.get("neighbor_name") or neighbor.get("neighbor_ip"):
                                        result["coverage_gaps"].append(
                                            f"neighbor_unmanaged:{neighbor.get('neighbor_name') or neighbor.get('neighbor_ip')}"
                                        )
                                    continue
                                child = neighbor_candidates[0]
                                child_id = str(child.get("id") or "")
                                if child_id and child_id not in upstream_device_ids:
                                    children.setdefault(child_id, (child, neighbor))
                            if children:
                                for child, neighbor in children.values():
                                    local_port = str(neighbor.get("local_interface") or "").strip()
                                    child_id = str(child.get("id") or "")
                                    bridge_hop = {
                                        "device_id": current_id,
                                        "device": label,
                                        "port": local_port,
                                        "mac": mac,
                                        "vlan": vlan_hint,
                                        "type": "topology_search",
                                        "source": "lldp_topology_search",
                                        "is_uplink": True,
                                        "neighbors": [{
                                            "device_id": child_id,
                                            "device": _device_label(child),
                                        }],
                                    }
                                    result["l2_paths"].append({
                                        "l3_path": l3_path,
                                        "hops": path + [bridge_hop],
                                    })
                                    _log_trace_step(
                                        result,
                                        f"[{label}] LLDP 端口 {local_port} 的唯一受管邻居是 {_device_label(child)}，继续检查 MAC 表",
                                    )
                                    queue.append((child, path + [bridge_hop], visited))
                                continue
                        result["coverage_gaps"].append(f"l2_entry_unknown:{current_id}:lldp")
                        result["errors"].append(
                            f"{label} 的 MAC 表未命中，且 LLDP 未提供可继续追踪的唯一受管下游交换机"
                        )
                    if mac_status in {"unsupported", "disabled"}:
                        result["coverage_gaps"].append(f"mac_unsupported:{current_id}")
                        result["coverage_gaps"].append(f"l2_entry_unknown:{current_id}:unknown")
                        result["errors"].append(f"{label} 不支持目标 MAC/FDB 查询")
                        continue
                    # On H3C/Comware switches, MAC aging (300s) is shorter than ARP aging (1200s),
                    # and `display arp` already reports the exact physical egress port (e.g. GE1/0/2).
                    # If the ARP physical port has no downstream switch neighbor and CMDB confirms
                    # it is an Access port for this VLAN, treat it as a confirmed terminal port.
                    arp_port = str(arp.get("interface") or "").strip() if not path else ""
                    if arp_port and conn is not None and not force_refresh:
                        arp_topology = _topology_neighbors(conn, current_id, arp_port)
                        arp_identity = _terminal_evidence(conn, current_id, arp_port, vlan_hint)
                        if not arp_topology and arp_identity.get("is_terminal"):
                            arp_hop = {
                                "device_id": current_id,
                                "device": label,
                                "port": arp_port,
                                "mac": mac,
                                "vlan": vlan_hint,
                                "type": "arp_egress",
                                "source": "arp_physical_interface",
                                "collected_at": arp.get("collected_at") or _now_iso(),
                                "terminal_evidence": arp_identity,
                            }
                            result["l2_paths"].append({"l3_path": l3_path, "hops": path + [arp_hop]})
                            final_candidates.append({
                                "device_id": current_id,
                                "device": label,
                                "port": arp_port,
                                "vlan": vlan_hint,
                                "mac": mac,
                                "l3_path": l3_path,
                                "l2_path": path + [arp_hop],
                                "confidence": "low",
                            })
                            result["coverage_gaps"].append(f"mac_not_found:{current_id}")
                            if mac_status in {"query_failed", "parse_incomplete"}:
                                result["coverage_gaps"].append(f"mac_{mac_status}:{current_id}")
                            continue

                    result["coverage_gaps"].append(f"mac_not_found:{current_id}")
                    if mac_status in {"query_failed", "parse_incomplete"}:
                        result["coverage_gaps"].append(f"mac_{mac_status}:{current_id}")
                        readable_mac_err = (
                            "MAC 表未命中或设备未返回有效输出（可能已超过 5 分钟老化时间）"
                            if mac_status == "query_failed"
                            else "MAC 表输出不完整"
                        )
                        result["errors"].append(f"{label} {readable_mac_err}")
                    continue
                for record in records[: limits.max_candidates_per_hop]:
                    port = str(record.get("port") or record.get("interface") or "").strip()
                    if not port:
                        result["coverage_gaps"].append(f"mac_port_missing:{current_id}")
                        continue
                    hop = {
                        "device_id": current_id,
                        "device": label,
                        "port": port,
                        "mac": mac,
                        "vlan": str(record.get("vlan") or arp.get("vlan") or ""),
                        "type": record.get("type") or "dynamic",
                        "source": "snmp_targeted" if status.get("source") == "snmp_targeted" else "cli",
                        "collected_at": mac_collected_at or _now_iso(),
                    }
                    result["l2_paths"].append({"l3_path": l3_path, "hops": path + [hop]})
                    _log_trace_step(result, f"[{label}] MAC {legacy._format_mac(mac)} 命中端口 {port} (VLAN {hop['vlan'] or '-'})")
                    hop_age = _route_age_seconds(mac_collected_at)
                    if hop_age is not None:
                        result["freshness"]["mac"] = max(int(result["freshness"]["mac"] or 0), hop_age)
                    _include_evidence_timestamp(result, mac_collected_at)
                    topology: list[dict[str, Any]] = []
                    topology_collected_at = ""
                    topology_status: dict[str, Any] = {}
                    port_norm_lower = legacy.normalize_interface_name(port).lower()
                    is_lag_port = bool(_LAG_NAME_RE.match(re.sub(r"\s+", "", port_norm_lower)))
                    expanded_member_ports: set[str] | None = None
                    physical_member_names: list[str] | None = None
                    lag_members_resolved = not is_lag_port
                    if conn is not None and not force_refresh:
                        topology = _topology_neighbors(conn, current_id, port)
                    if not topology and is_lag_port:
                        expanded_member_ports, physical_member_names, lag_members_resolved = _expand_lag_member_ports_live(
                            conn, current, port, result=result, force_refresh=force_refresh,
                            live_query=lambda command: _leased_lag_member_query(
                                current, command, port=port, scope=scope, scope_hash=scope_hash,
                                target_ip=target_ip, force_refresh=force_refresh,
                                durable_run_id=durable_run_id, run_owner_id=run_owner_id,
                                cancel_check=cancel_check, result=result, deadline=deadline,
                            ),
                        )
                        if conn is not None and not force_refresh and lag_members_resolved and expanded_member_ports:
                            # Preserve all distinct neighbors across member interfaces.
                            by_neighbor = {}
                            for phys_p in sorted(expanded_member_ports):
                                if phys_p == port_norm_lower:
                                    continue
                                for neighbor in _topology_neighbors(conn, current_id, phys_p):
                                    key = (neighbor.get("neighbor_id"), neighbor.get("neighbor_port"))
                                    by_neighbor.setdefault(key, neighbor)
                            topology = list(by_neighbor.values())
                    elif not is_lag_port:
                        expanded_member_ports = {port_norm_lower} if port_norm_lower else set()
                        physical_member_names = [port] if port else []
                    terminal_identity = (
                        _terminal_evidence(conn, current_id, port, vlan_hint)
                        if conn is not None else {"is_terminal": False}
                    )
                    if topology:
                        topology_collected_at = min(
                            (str(item.get("last_seen") or "") for item in topology if item.get("last_seen")),
                            default="",
                        )
                        _set_cache_source(
                            result,
                            "topology",
                            current,
                            "postgres",
                            vrf=vrf,
                            variant="topology_links",
                        )
                        _include_evidence_timestamp(result, topology_collected_at)
                        topology_age = _route_age_seconds(topology_collected_at)
                        if topology_age is not None:
                            result["freshness"]["topology"] = max(
                                int(result["freshness"].get("topology") or 0), topology_age,
                            )
                    elif not terminal_identity.get("is_terminal") or force_refresh:
                        topology, topology_collected_at, _, topology_status = _load_lldp_snapshot(
                            current,
                            port,
                            cache=cache,
                            scope=scope,
                            scope_hash=scope_hash,
                            tenant_id=tenant_id,
                            target_ip=target_ip,
                            network_domain_id=network_domain_id,
                            site_id=site_id,
                            vrf=vrf,
                            force_refresh=force_refresh,
                            durable_run_id=durable_run_id,
                            run_owner_id=run_owner_id,
                            cancel_check=cancel_check,
                            result=result,
                            wait_seconds=max(1, min(30, int(deadline - time.monotonic()))),
                            expanded_member_ports=expanded_member_ports,
                            physical_member_names=physical_member_names,
                        )
                        if topology_status.get("status") in {"unsupported", "query_failed", "parse_incomplete"}:
                            status_name = str(topology_status.get("status") or "query_failed")
                            result["errors"].append(f"{label} 邻居查询{status_name}")
                            result["coverage_gaps"].append(f"neighbor_{status_name}:{current_id}")
                            # A failed/unsupported discovery is not evidence
                            # that an access port has no downstream switch.
                            continue
                    child_devices: list[dict[str, Any]] = []
                    fit_ap_neighbors: list[dict[str, Any]] = []
                    hypervisor_neighbors: list[dict[str, Any]] = []
                    unmanaged_neighbors_on_port: list[str] = []
                    if len(topology) > limits.max_candidates_per_hop:
                        result["coverage_gaps"].append(f"neighbor_candidate_budget_exceeded:{current_id}:{port}")
                    for neighbor in topology[: limits.max_candidates_per_hop]:
                        neighbor_candidates = (
                            _neighbor_device_candidates(conn, neighbor, by_id)
                            if conn is not None else []
                        )
                        if len(neighbor_candidates) > 1:
                            result["coverage_gaps"].append(
                                f"neighbor_ambiguous:{neighbor.get('neighbor_ip') or neighbor.get('neighbor_name') or current_id}"
                            )
                        neighbor_device = neighbor_candidates[0] if len(neighbor_candidates) == 1 else None
                        neighbor_id = str((neighbor_device or {}).get("id") or neighbor.get("neighbor_id") or "")
                        if neighbor_device:
                            if neighbor_id not in visited:
                                if not any(str(child.get("id") or "") == neighbor_id for child in child_devices):
                                    child_devices.append(neighbor_device)
                            else:
                                result["coverage_gaps"].append(f"topology_incomplete:{current_id}:{port}")
                                unmanaged_neighbors_on_port.append(neighbor_id)
                        elif neighbor.get("neighbor_name") or neighbor_id:
                            if _is_fit_ap_neighbor(neighbor):
                                fit_ap_neighbors.append(neighbor)
                            elif _is_hypervisor_neighbor(neighbor):
                                hypervisor_neighbors.append(neighbor)
                            else:
                                unmanaged_name = str(neighbor.get("neighbor_name") or neighbor_id)
                                unmanaged_neighbors_on_port.append(unmanaged_name)
                                result["coverage_gaps"].append(f"neighbor_unmanaged:{neighbor.get('neighbor_name')}")
                    if child_devices:
                        hop["is_uplink"] = True
                        hop["neighbors"] = [
                            {"device_id": str(item.get("id") or ""), "device": _device_label(item)}
                            for item in child_devices
                        ]
                        for child in child_devices:
                            _log_trace_step(
                                result,
                                f"[{label}] 采用端口 {port} 下联邻居 {_device_label(child)} ({child.get('ip_address') or '-'}) 继续下钻",
                            )
                            queue.append((child, path + [hop], visited))
                        continue

                    identity = terminal_identity
                    hop["terminal_evidence"] = identity
                    lldp_confirmed_empty = (
                        (not topology)
                        and f"neighbor_parse_incomplete:{current_id}" not in result["coverage_gaps"]
                        and (
                            (
                                topology_status.get("status") == "empty"
                                and topology_status.get("coverage") == "targeted"
                            )
                            or (
                                topology_status.get("status") in {"found", "not_found"}
                                and topology_status.get("source") != "per_port_lldp_verbose"
                            )
                        )
                    )
                    if (
                        lldp_confirmed_empty
                        and not unmanaged_neighbors_on_port
                        and not is_lag_port
                        and not identity.get("is_terminal")
                        and not identity.get("is_trunk")
                        and not identity.get("is_aggregation")
                    ):
                        interface_config_command = _h3c_interface_config_command(current, port)
                        if interface_config_command and _can_run_live_cli(current):
                            _log_trace_step(
                                result,
                                f"[{label}] 查询接口 {port} 当前配置，核对终端 VLAN 和端口模式",
                            )
                            try:
                                interface_config_command, config_identity = _query_h3c_interface_config(
                                    current,
                                    port,
                                    hop["vlan"],
                                    scope=scope,
                                    scope_hash=scope_hash,
                                    target_mac=mac,
                                    durable_run_id=durable_run_id,
                                    run_owner_id=run_owner_id,
                                    cancel_check=cancel_check,
                                    result=result,
                                    deadline=deadline,
                                )
                            except Exception as exc:
                                result["coverage_gaps"].append(
                                    f"terminal_port_config_failed:{current_id}:{port}"
                                )
                                _log_trace_step(
                                    result,
                                    f"[{label}] 接口 {port} 配置查询失败（{_brief_query_error(exc)}）",
                                )
                            else:
                                if config_identity.get("is_access"):
                                    identity.update({
                                        "is_terminal": True,
                                        "is_physical": True,
                                        "is_access": True,
                                        "is_trunk": False,
                                        "is_aggregation": False,
                                        "access_evidence": list(config_identity.get("access_evidence") or []),
                                        "port_mode": config_identity.get("mode"),
                                        "access_vlan": config_identity.get("access_vlan"),
                                        "reason": "live_interface_config",
                                    })
                                    _log_trace_step(
                                        result,
                                        f"[{label}] `{interface_config_command}` 确认接口 {port} 为 Access VLAN {config_identity['access_vlan']}",
                                    )
                                elif config_identity.get("is_trunk"):
                                    identity.update({
                                        "is_trunk": True,
                                        "port_mode": config_identity.get("mode"),
                                        "reason": "live_interface_config_trunk",
                                    })
                                    _log_trace_step(
                                        result,
                                        f"[{label}] `{interface_config_command}` 显示接口 {port} 为 {config_identity.get('mode')} 模式",
                                    )
                                elif config_identity.get("reason") == "vlan_mismatch":
                                    identity.update({
                                        "port_mode": config_identity.get("mode"),
                                        "access_vlan": config_identity.get("access_vlan"),
                                        "reason": "live_interface_vlan_mismatch",
                                    })
                                    result["coverage_gaps"].append(
                                        f"terminal_port_vlan_mismatch:{current_id}:{port}"
                                    )
                                    _log_trace_step(
                                        result,
                                        f"[{label}] 接口 {port} 配置 VLAN {config_identity.get('access_vlan')} 与 MAC 学习 VLAN {hop['vlan']} 不一致，未确认终端口",
                                    )
                                else:
                                    _log_trace_step(
                                        result,
                                        f"[{label}] `{interface_config_command}` 未返回可确认的 Access VLAN 证据",
                                    )
                            hop["terminal_evidence"] = identity
                    if (is_lag_port and lag_members_resolved and physical_member_names
                            and not unmanaged_neighbors_on_port and lldp_confirmed_empty):
                        candidate_payload: dict[str, Any] = {
                            "device_id": current_id,
                            "device": label,
                            "port": port,
                            "vlan": hop["vlan"],
                            "mac": mac,
                            "l3_path": l3_path,
                            "l2_path": path + [hop],
                            "member_ports": list(physical_member_names),
                            "confidence": "high",
                            "endpoint_classification": "SERVER_LAG_ENDPOINT",
                        }
                        hop["endpoint_classification"] = "SERVER_LAG_ENDPOINT"
                        final_candidates.append(candidate_payload)
                        _log_trace_step(
                            result,
                            f"[{label}] 聚合口 {port}（成员: {', '.join(physical_member_names)}）已确认无下联交换机，"
                            f"确认为服务器聚合直连口 (SERVER_LAG_ENDPOINT)",
                        )
                        continue
                    if fit_ap_neighbors and not unmanaged_neighbors_on_port:
                        ap_names = ", ".join(
                            str(n.get("neighbor_name") or n.get("neighbor_ip") or "Fit-AP")
                            for n in fit_ap_neighbors
                        )
                        candidate_payload = {
                            "device_id": current_id,
                            "device": label,
                            "port": port,
                            "vlan": hop["vlan"],
                            "mac": mac,
                            "l3_path": l3_path,
                            "l2_path": path + [hop],
                            "confidence": "high",
                            "endpoint_classification": "FIT_AP_UPLINK_PORT",
                        }
                        hop["endpoint_classification"] = "FIT_AP_UPLINK_PORT"
                        final_candidates.append(candidate_payload)
                        _log_trace_step(
                            result,
                            f"[{label}] 端口 {port} 下联无线瘦 AP ({ap_names})，确认为 AP 上联接入口 (FIT_AP_UPLINK_PORT)",
                        )
                        continue
                    if ((hypervisor_neighbors
                            or (identity.get("is_trunk") and _is_hypervisor_mac(mac) and lldp_confirmed_empty))
                            and not is_lag_port and not unmanaged_neighbors_on_port):
                        candidate_payload = {
                            "device_id": current_id,
                            "device": label,
                            "port": port,
                            "vlan": hop["vlan"],
                            "mac": mac,
                            "l3_path": l3_path,
                            "l2_path": path + [hop],
                            "confidence": "high",
                            "endpoint_classification": "HYPERVISOR_HOST_PORT",
                        }
                        hop["endpoint_classification"] = "HYPERVISOR_HOST_PORT"
                        final_candidates.append(candidate_payload)
                        _log_trace_step(
                            result,
                            f"[{label}] 端口 {port} 确认为虚拟化宿主机直连口 (HYPERVISOR_HOST_PORT)",
                        )
                        continue
                    if (identity.get("is_trunk") and not is_lag_port
                            and not unmanaged_neighbors_on_port and lldp_confirmed_empty):
                        candidate_payload = {
                            "device_id": current_id,
                            "device": label,
                            "port": port,
                            "vlan": hop["vlan"],
                            "mac": mac,
                            "l3_path": l3_path,
                            "l2_path": path + [hop],
                            "confidence": "high",
                            "endpoint_classification": "SERVER_TRUNK_ENDPOINT",
                        }
                        hop["endpoint_classification"] = "SERVER_TRUNK_ENDPOINT"
                        final_candidates.append(candidate_payload)
                        _log_trace_step(
                            result,
                            f"[{label}] 端口 {port} 已确认无下联交换机，确认为服务器 Trunk/Hybrid 直连口 (SERVER_TRUNK_ENDPOINT)",
                        )
                        continue
                    # Unverified trunk or LAG without confirmed empty LLDP stays LAST_VISIBLE_PORT.
                    if identity.get("is_trunk") or identity.get("is_aggregation") or is_lag_port:
                        hop["is_uplink"] = True
                        hop["endpoint_classification"] = "LAST_VISIBLE_PORT"
                        result["coverage_gaps"].append(f"topology_incomplete:{current_id}:{port}")
                        _log_trace_step(result, f"[{label}] 端口 {port} 为最后可见方向，未确认终端直连")
                        continue
                    if identity.get("is_terminal") and not unmanaged_neighbors_on_port:
                        candidate_payload: dict[str, Any] = {
                            "device_id": current_id,
                            "device": label,
                            "port": port,
                            "vlan": hop["vlan"],
                            "mac": mac,
                            "l3_path": l3_path,
                            "l2_path": path + [hop],
                            "confidence": "high",
                        }
                        candidate_payload["endpoint_classification"] = "WIRED_ACCESS_ENDPOINT"
                        active_mac_count = _count_edge_port_active_macs(conn, current_id, port)
                        if active_mac_count >= 3 and not _is_hypervisor_mac(mac):
                            candidate_payload["edge_port_warning"] = {
                                "code": "suspected_unmanaged_switch",
                                "active_mac_count": active_mac_count,
                                "message": f"该边缘端口下同时检测到 {active_mac_count} 个活跃 MAC，现场疑似私接非网管桌面小交换机/Hub",
                            }
                            candidate_payload["confidence"] = "low"
                            result["coverage_gaps"].append(f"topology_incomplete:{current_id}:{port}")
                        final_candidates.append(candidate_payload)
                        _log_trace_step(
                            result,
                            f"[{label}] 端口 {port} 确认为终端口 ({candidate_payload['endpoint_classification']})",
                        )
                    else:
                        result["coverage_gaps"].append(f"topology_incomplete:{current_id}:{port}")
                        _log_trace_step(
                            result,
                            f"[{label}] 端口 {port} 未能确认终端口角色（无下联交换机或聚合口成员未展开）",
                        )
                if len(queried_device_ids) >= limits.max_devices and queue:
                    result["coverage_gaps"].append("device_budget_exceeded")
                    break
            if queue and deadline_exceeded and "task_deadline_exceeded" not in result["coverage_gaps"]:
                result["coverage_gaps"].append("task_deadline_exceeded")
    finally:
        if conn is not None:
            conn.close()

    if cancelled:
        result["status"] = "cancelled"
        result["conclusion"] = "cancelled"
        result["completed_at"] = _now_iso()
        return result

    unique_candidates: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for candidate in final_candidates:
        candidate_key = (
            str(candidate.get("device_id") or ""),
            str(candidate.get("port") or ""),
            str(candidate.get("vlan") or ""),
            str(candidate.get("mac") or "").lower(),
        )
        unique_candidates.setdefault(candidate_key, candidate)
    final_candidates = list(unique_candidates.values())
    result["terminal_candidates"] = final_candidates
    fatal_gap_prefixes = (
        "route_failed:",
        "route_candidate_budget_exceeded:",
        "unsupported_platform:",
        "observation_persist_failed:",
        "next_hop_unmanaged:",
        "next_hop_ambiguous:",
        "next_hop_candidate_budget_exceeded:",
        "next_hop_neighbor_",
        "neighbor_ambiguous:",
        "neighbor_query_failed:",
        "neighbor_unsupported:",
        "neighbor_parse_incomplete:",
        "lag_member_state_unverified:",
        "route_loop:",
        "next_hop_out_of_scope:",
        "device_budget_exceeded",
        "task_deadline_exceeded",
        "L2 路径超过",
        "L3 路径超过",
        "core_candidate_budget_exceeded",
        "mac_candidate_budget_exceeded:",
        "neighbor_candidate_budget_exceeded:",
        "l2_entry_unknown:",
        "topology_incomplete:",
        "neighbor_unmanaged:",
        "mac_failed:",
        "mac_unsupported:",
        "mac_query_failed:",
        "mac_parse_incomplete:",
        "mac_not_found:",
        "mac_vlan_evidence_missing:",
        "mac_vlan_translation_unverified:",
        "mac_port_missing:",
        "arp_failed:",
        "arp_query_failed:",
        "arp_unsupported:",
        "arp_parse_incomplete:",
        "arp_proxy_or_virtual_gateway:",
        "arp_ambiguous:",
    )
    is_dual_homed_server_lag = (
        len(final_candidates) == 2
        and len({str(c.get("device_id") or "") for c in final_candidates}) == 2
        and len({str(c.get("mac") or "").lower() for c in final_candidates}) == 1
        and all(c.get("endpoint_classification") == "SERVER_LAG_ENDPOINT" for c in final_candidates)
    )
    candidate_sites = {
        _device_site_key(by_id.get(str(c.get("device_id") or "")))
        for c in final_candidates
        if _device_site_key(by_id.get(str(c.get("device_id") or "")))
    }
    confirmed_candidate_site = (
        next(iter(candidate_sites))
        if (len(final_candidates) == 1 or is_dual_homed_server_lag) and len(candidate_sites) == 1
        else ""
    )

    def _gap_is_unrelated_to_confirmed_endpoint(gap: str) -> bool:
        if len(final_candidates) != 1 and not is_dual_homed_server_lag:
            return False
        if gap.startswith("route_failed:"):
            failed_dev_id = gap.split(":", 1)[1].strip()
            # If the same gateway recovered via direct ARP fallback and confirmed
            # the attached port, its earlier route_failed gap is superseded.
            if f"l3_route_fallback_to_arp:{failed_dev_id}" in result["coverage_gaps"]:
                return True
            if not confirmed_candidate_site:
                return False
            failed_site = _device_site_key(by_id.get(failed_dev_id))
            return bool(failed_site and failed_site != confirmed_candidate_site)
        if gap.startswith("next_hop_unmanaged:"):
            # Once a direct gateway + L2 MAC trace has uniquely confirmed a
            # physical attachment, an unmanaged next-hop discovered on a
            # parallel non-direct L3 branch (e.g. default/remote route on
            # another router/firewall) does not invalidate the direct port.
            return bool(direct_devices)
        return False

    has_unverified_branch = any(
        any(str(gap).startswith(prefix) for prefix in fatal_gap_prefixes)
        and not _gap_is_unrelated_to_confirmed_endpoint(str(gap))
        for gap in result["coverage_gaps"]
    )
    if len(final_candidates) == 1 and not has_unverified_branch and not deadline_exceeded:
        result["found"] = True
        result["status"] = "completed"
        result["conclusion"] = "managed_access_confirmed"
        result["location"] = final_candidates[0]
        _persist_observation(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf=vrf,
            device_id=str(final_candidates[0].get("device_id") or ""),
            kind="path",
            target_ip=target_ip,
            target_mac=str(final_candidates[0].get("mac") or ""),
            vlan_id=final_candidates[0].get("vlan"),
            records=final_candidates[0],
            coverage="targeted",
            collected_at=str(result.get("evidence_collected_at") or _now_iso()),
            result=result,
        )
    elif is_dual_homed_server_lag and not has_unverified_branch and not deadline_exceeded:
        result["found"] = True
        result["status"] = "completed"
        result["conclusion"] = "dual_homed_access_confirmed"
        result["location"] = final_candidates[0]
        _persist_observation(
            tenant_id=tenant_id,
            scope_hash=scope_hash,
            network_domain_id=network_domain_id,
            site_id=site_id,
            vrf=vrf,
            device_id=str(final_candidates[0].get("device_id") or ""),
            kind="path",
            target_ip=target_ip,
            target_mac=str(final_candidates[0].get("mac") or ""),
            vlan_id=final_candidates[0].get("vlan"),
            records=final_candidates[0],
            coverage="targeted",
            collected_at=str(result.get("evidence_collected_at") or _now_iso()),
            result=result,
        )
        _log_trace_step(
            result,
            f"[双归确认] 两台独立交换机均在聚合口确认直连 ({final_candidates[0].get('device')}:{final_candidates[0].get('port')} "
            f"& {final_candidates[1].get('device')}:{final_candidates[1].get('port')})，判定为 M-LAG/DRNI 双归接入",
        )
    # A shared MAC alone cannot establish dual-homing: mobility, loops and
    # overlapping broadcast domains can produce the same observations.
    elif len(final_candidates) > 1:
        result["found"] = False
        result["status"] = "partial"
        result["conclusion"] = "ambiguous_terminal_candidates"
    elif len(final_candidates) == 1:
        # The physical endpoint is still a valid location when an unrelated
        # route candidate failed. Keep the path partial, but do not report the
        # located interface as a failed lookup.
        result["found"] = True
        result["status"] = "partial"
        result["conclusion"] = (
            "deadline_exceeded_with_candidate"
            if deadline_exceeded or "task_deadline_exceeded" in result["coverage_gaps"]
            else "path_has_unverified_branch"
        )
        result["location"] = final_candidates[0]
    else:
        result["status"] = "partial"
        result["conclusion"] = "topology_incomplete" if result["l2_paths"] else "mac_not_found"
        mac_errors = any(
            str(gap).startswith((
                "mac_failed:",
                "mac_unsupported:",
                "mac_query_failed:",
                "mac_parse_incomplete:",
                "mac_vlan_evidence_missing:",
                "l2_entry_unknown:",
            ))
            for gap in result["coverage_gaps"]
        )
        if any(str(gap).startswith("l2_entry_unknown:") for gap in result["coverage_gaps"]):
            result["conclusion"] = "l2_entry_unknown"
        elif arp_hits and not result["l2_paths"] and not mac_errors:
            result["conclusion"] = "arp_only"
            result["found"] = True
            result["location"] = {
                "device_id": arp_hits[0][1].get("device_id"),
                "device": arp_hits[0][1].get("device"),
                "port": arp_hits[0][1].get("interface") or "",
                "mac": arp_hits[0][1].get("mac") or "",
                "vlan": arp_hits[0][1].get("vlan") or "",
                "confidence": "arp_only",
            }
    # A failed current FDB lookup must not erase the last successfully
    # confirmed access location. The UI renders this in its dedicated
    # historical panel and keeps it separate from the current `location`.
    if not result.get("found") or not result.get("location") or result.get("conclusion") == "arp_only":
        _attach_historical_last_seen(
            result,
            target_ip,
            tenant_id=tenant_id,
            site_id=site_id,
            vrf=vrf,
            authorized_device_ids=authorized_device_ids,
        )
    result["completed_at"] = _now_iso()
    if (
        cache is not None
        and result_key
        and result.get("status") == "completed"
        and _manifest_is_current_for_code(result.get("dependency_manifest"))
        and not _pending_fact_invalidation(scope_hash, target_ip)
    ):
        redis_write_ack = cache.set_json(
            result_key,
            result,
            kind="result",
            collected_at=result.get("evidence_collected_at") or result.get("completed_at"),
        )
        _set_cache_source(
            result,
            "result",
            {"hostname": "whole-result"},
            "miss",
            vrf=vrf,
            variant="whole_result",
            redis_write_attempted=_redis_write_configured(cache, result_key),
            redis_write_ack=redis_write_ack,
        )
    return result


def _try_snmp_endpoint(target_ip: str, **kwargs: Any) -> dict[str, Any] | None:
    """Resolve a physical attachment from current ARP/FDB generations only."""
    from services.ip_locator_endpoint_evidence import find_current_endpoint_evidence

    try:
        address = ipaddress.ip_address(str(target_ip).strip())
    except ValueError:
        return None
    if address.version != 4 or kwargs.get("network_domain_id"):
        return None
    # "Real-time refresh" must bypass persisted current observations and use
    # the bounded CLI trace below. This read-only fast path never dispatches a
    # collector that also writes the legacy network_endpoints/history tables.
    if kwargs.get("force_refresh"):
        return None
    target_ip = str(address)
    cancel_check = kwargs.get("cancel_check")
    if callable(cancel_check) and cancel_check():
        return None
    devices = _load_devices(
        tenant_id=str(kwargs.get("tenant_id") or "tenant-default"),
        site_id=str(kwargs.get("site_id") or ""),
        authorized_device_ids=kwargs.get("authorized_device_ids"),
        allow_snmp_only=True,
    )
    allowed_ids = {str(device["id"]) for device in devices if device.get("id")}
    if not allowed_ids:
        return None
    context = {
        "tenant_id": str(kwargs.get("tenant_id") or "tenant-default"),
        "site_id": str(kwargs.get("site_id") or ""),
        "vrf": _normalise_vrf(kwargs.get("vrf") or "default"),
        "authorized_device_ids": allowed_ids,
        "start_device_id": str(kwargs.get("start_device_id") or ""),
        "network_domain_id": "",
    }
    evidence = find_current_endpoint_evidence(target_ip, **context)
    if evidence is None or (callable(cancel_check) and cancel_check()):
        return None
    scope = {**context, "authorization_scope_hash": _authorization_scope_hash(allowed_ids)}
    scope.pop("authorized_device_ids")
    result = _initial_result(
        target_ip, context["vrf"], scope, kwargs.get("limits") or TraceLimits(),
        run_id=str(kwargs.get("durable_run_id") or ""),
    )
    result.update({
        "found": True,
        "status": "completed",
        "conclusion": "endpoint_evidence_confirmed",
        "source": "ipam_current",
        "location": evidence["location"],
        "terminal_candidates": [evidence["location"]],
        "arp_evidence": evidence["arp_evidence"],
        "fdb_evidence": evidence["fdb_evidence"],
        "evidence_collected_at": evidence["evidence_collected_at"],
        "vrf_context_status": evidence["vrf_context_status"],
        "completed_at": _now_iso(),
        "evidence_source": "current_arp_fdb_observations",
        "queried_devices": {
            "route": [], "lldp": [],
            "arp": [], "mac": [],
        },
        "cache": {"result": "current_arp_fdb_evidence", "arp": "postgres", "mac": "postgres"},
    })
    if len(evidence["fdb_evidence"]) > 1:
        result["evidence_source"] = "current_cross_device_arp_fdb_topology"
        result["l2_paths"] = [{"l3_path": [], "hops": [
            {
                "device_id": hop["device_id"], "device": next(
                    (_device_label(device) for device in devices if str(device.get("id") or "") == hop["device_id"]),
                    hop["device_id"],
                ),
                "port": hop["interface"], "mac": hop["mac"], "vlan": hop["vlan"],
                "source": "postgres", "collected_at": hop["observed_at"],
                "is_uplink": bool(hop.get("transit")),
            }
            for hop in evidence["fdb_evidence"]
        ]}]
        result["cache"]["topology"] = "postgres"
    result["dependency_manifest"] = {
        "type": "current_endpoint",
        "version": 1,
        "contract_version": _trace_contract_version(),
        "target_ip": target_ip,
        "context": {**context, "authorized_device_ids": sorted(allowed_ids)},
        "evidence": {key: evidence[key] for key in (
            "location", "arp_evidence", "fdb_evidence",
            "evidence_collected_at", "vrf_context_status",
        )},
    }
    return result


def _json_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _registered_ipam_vip_result(target_ip: str, **kwargs: Any) -> dict[str, Any] | None:
    """Resolve an active IPAM VIP before interpreting virtual ARP as an endpoint."""
    try:
        address = str(ipaddress.ip_address(str(target_ip).strip()))
    except ValueError:
        return None
    if kwargs.get("network_domain_id"):
        return None

    tenant_id = str(kwargs.get("tenant_id") or "tenant-default").strip() or "tenant-default"
    site_id = str(kwargs.get("site_id") or "").strip()
    authorized_device_ids = kwargs.get("authorized_device_ids")
    allowed_ids = None
    if authorized_device_ids is not None:
        allowed_ids = sorted({str(value).strip() for value in authorized_device_ids if str(value).strip()})
        if not allowed_ids:
            return None

    where = [
        "(vip.address = ? OR host(vip.address_inet) = ?)",
        "LOWER(BTRIM(COALESCE(vip.status, 'active'))) = 'active'",
        "COALESCE(NULLIF(BTRIM(vip.tenant_id), ''), 'tenant-default') = ?",
    ]
    params: list[Any] = [address, address, tenant_id]
    if site_id:
        where.append("LOWER(COALESCE(prefix.site_id, '')) = LOWER(?)")
        params.append(site_id)
    address_space_id = str(kwargs.get("address_space_id") or "").strip()
    if address_space_id:
        where.append("vip.address_space_id = ?")
        params.append(address_space_id)
    if allowed_ids is not None:
        placeholders = ", ".join("?" for _ in allowed_ids)
        where.append(f"(vip.device_id IN ({placeholders}) OR vip.backup_device_id IN ({placeholders}))")
        params.extend(allowed_ids)
        params.extend(allowed_ids)

    conn = None
    try:
        conn = get_db_connection()
        rows = conn.execute(
            f"""SELECT vip.id, vip.address, vip.vip_type, vip.status, vip.device_id,
                       vip.backup_device_id, vip.interface_name, vip.address_space_id,
                       vip.prefix_id, vip.updated_at,
                       prefix.prefix AS prefix_cidr,
                       spaces.name AS address_space_name,
                       primary_device.hostname AS primary_device_name,
                       primary_device.ip_address AS primary_device_ip,
                       backup_device.hostname AS backup_device_name,
                       backup_device.ip_address AS backup_device_ip
                  FROM ipam_vips vip
                  LEFT JOIN prefixes prefix ON prefix.id = vip.prefix_id
                  LEFT JOIN ipam_address_spaces spaces ON spaces.id = vip.address_space_id
                  LEFT JOIN devices primary_device ON primary_device.id = vip.device_id
                  LEFT JOIN devices backup_device ON backup_device.id = vip.backup_device_id
                 WHERE {' AND '.join(where)}
                 ORDER BY spaces.name, prefix.prefix, vip.id""",
            tuple(params),
        ).fetchall()
        if not rows:
            return None

        vip_matches: list[dict[str, Any]] = []
        vip_record_versions: list[dict[str, str]] = []
        for raw_row in rows:
            row = dict(raw_row)
            vip_record_versions.append({
                "id": str(row.get("id") or ""),
                "address": str(row.get("address") or ""),
                "vip_type": str(row.get("vip_type") or ""),
                "status": str(row.get("status") or "active"),
                "device_id": str(row.get("device_id") or ""),
                "backup_device_id": str(row.get("backup_device_id") or ""),
                "interface_name": str(row.get("interface_name") or ""),
                "address_space_id": str(row.get("address_space_id") or ""),
                "prefix_id": str(row.get("prefix_id") or ""),
                "updated_at": _json_timestamp(row.get("updated_at")) or "",
            })
            controller_ids = {
                str(row.get("device_id") or "").strip(),
                str(row.get("backup_device_id") or "").strip(),
            } - {""}
            visible_controller_ids = controller_ids if allowed_ids is None else controller_ids.intersection(allowed_ids)

            def controller_payload(id_field: str, name_field: str, ip_field: str) -> dict[str, str] | None:
                device_id = str(row.get(id_field) or "").strip()
                if not device_id or device_id not in visible_controller_ids:
                    return None
                return {
                    "device_id": device_id,
                    "hostname": str(row.get(name_field) or row.get(ip_field) or device_id),
                }

            group: dict[str, Any] | None = None
            collection_states: list[dict[str, Any]] = []
            observations: list[dict[str, Any]] = []
            try:
                group_row = conn.execute(
                    """SELECT group_row.id, group_row.protocol, group_row.group_id,
                              group_row.display_name
                         FROM ipam_fhrp_group_vips relation
                         JOIN ipam_fhrp_groups group_row ON group_row.id = relation.group_id
                        WHERE relation.vip_id = ?
                          AND group_row.status = 'active'
                          AND group_row.security_tenant_id = ?
                        LIMIT 1""",
                    (str(row.get("id") or ""), tenant_id),
                ).fetchone()
                if group_row:
                    group = dict(group_row)
            except Exception as exc:
                logger.debug("[IPLocatorV2] optional FHRP group lookup unavailable: %s", type(exc).__name__)

            protocol = str((group or {}).get("protocol") or row.get("vip_type") or "").strip().lower()
            if protocol in {"vrrp", "hsrp"} and visible_controller_ids:
                device_placeholders = ", ".join("?" for _ in visible_controller_ids)
                try:
                    state_rows = conn.execute(
                        f"""SELECT state.device_id, COALESCE(NULLIF(device.hostname, ''), device.ip_address) AS hostname,
                                   state.latest_status, state.latest_attempt_generation,
                                   state.last_success_generation, state.last_error_code,
                                   state.last_attempt_at, state.last_success_at
                              FROM ipam_current_fhrp_collection_states state
                              JOIN devices device ON device.id = state.device_id
                             WHERE state.protocol = ?
                               AND state.device_id IN ({device_placeholders})
                             ORDER BY state.device_id""",
                        tuple([protocol, *sorted(visible_controller_ids)]),
                    ).fetchall()
                    collection_states = [
                        {
                            "device_id": str(state["device_id"]),
                            "hostname": str(state["hostname"] or state["device_id"]),
                            "latest_status": str(state["latest_status"] or "never"),
                            "last_error_code": str(state["last_error_code"] or ""),
                            "last_attempt_at": _json_timestamp(state["last_attempt_at"]),
                            "last_success_at": _json_timestamp(state["last_success_at"]),
                            "latest_attempt_generation": int(state["latest_attempt_generation"] or 0),
                            "last_success_generation": int(state["last_success_generation"] or 0),
                        }
                        for state in state_rows
                    ]
                except Exception as exc:
                    logger.debug("[IPLocatorV2] optional FHRP collection state unavailable: %s", type(exc).__name__)

                all_controllers_visible = (
                    allowed_ids is None or controller_ids.issubset(allowed_ids)
                )
                states_by_device = {state["device_id"]: state for state in collection_states}
                states_are_current = bool(controller_ids) and all(
                    device_id in states_by_device
                    and states_by_device[device_id]["latest_status"] == "complete"
                    and states_by_device[device_id]["latest_attempt_generation"]
                    == states_by_device[device_id]["last_success_generation"]
                    for device_id in controller_ids
                )
                if group and all_controllers_visible and states_are_current:
                    try:
                        observation_rows = conn.execute(
                            f"""SELECT observation.device_id,
                                       COALESCE(NULLIF(device.hostname, ''), device.ip_address) AS hostname,
                                       observation.protocol, observation.group_id,
                                       observation.interface_name, observation.state,
                                       observation.priority, observation.observed_at,
                                       observation.virtual_mac
                                  FROM ipam_current_fhrp_observations observation
                                  JOIN ipam_current_fhrp_collection_states collection_state
                                    ON collection_state.device_id = observation.device_id
                                   AND collection_state.protocol = observation.protocol
                                  JOIN ipam_fhrp_group_members member
                                    ON member.group_id = ?
                                   AND member.device_id = observation.device_id
                                   AND member.normalized_interface_name = observation.normalized_interface_name
                                  JOIN devices device ON device.id = observation.device_id
                                 WHERE observation.protocol = ?
                                   AND CAST(observation.group_id AS TEXT) = ?
                                   AND observation.virtual_ip_key = ?
                                   AND observation.address_family = ?
                                   AND observation.generation = collection_state.last_success_generation
                                   AND collection_state.latest_status = 'complete'
                                   AND collection_state.latest_attempt_generation = collection_state.last_success_generation
                                   AND member.status = 'active'
                                   AND observation.device_id IN ({device_placeholders})
                                 ORDER BY observation.observed_at DESC""",
                            tuple([
                                str(group["id"]), protocol, str(group["group_id"]), address,
                                int(ipaddress.ip_address(address).version), *sorted(visible_controller_ids),
                            ]),
                        ).fetchall()
                        observations = [
                            {
                                "device_id": str(observation["device_id"]),
                                "hostname": str(observation["hostname"] or observation["device_id"]),
                                "protocol": str(observation["protocol"]),
                                "group_id": int(observation["group_id"]),
                                "interface_name": str(observation["interface_name"] or ""),
                                "state": str(observation["state"] or ""),
                                "priority": observation["priority"],
                                "observed_at": _json_timestamp(observation["observed_at"]),
                                "virtual_mac": str(observation["virtual_mac"] or ""),
                            }
                            for observation in observation_rows
                        ]
                    except Exception as exc:
                        logger.debug("[IPLocatorV2] optional FHRP observation unavailable: %s", type(exc).__name__)

            master_observations = [
                observation for observation in observations
                if str(observation.get("state") or "").strip().lower() in {"master", "active"}
            ]
            masters_by_device = {observation["device_id"]: observation for observation in master_observations}
            current_master = next(iter(masters_by_device.values())) if len(masters_by_device) == 1 else None
            vip_matches.append({
                "id": str(row.get("id") or ""),
                "address": address,
                "vip_type": str(row.get("vip_type") or "VIP"),
                "status": str(row.get("status") or "active"),
                "interface_name": str(row.get("interface_name") or ""),
                "prefix_cidr": str(row.get("prefix_cidr") or ""),
                "address_space_id": str(row.get("address_space_id") or ""),
                "address_space_name": str(row.get("address_space_name") or ""),
                "updated_at": _json_timestamp(row.get("updated_at")),
                "primary": controller_payload("device_id", "primary_device_name", "primary_device_ip"),
                "backup": controller_payload("backup_device_id", "backup_device_name", "backup_device_ip"),
                "fhrp_group": {
                    "protocol": str(group.get("protocol") or ""),
                    "group_id": str(group.get("group_id") or ""),
                    "display_name": str(group.get("display_name") or ""),
                } if group else None,
                "collection_states": collection_states,
                "observations": observations,
                "current_master": current_master,
            })
    except Exception as exc:
        logger.warning("[IPLocatorV2] registered VIP lookup unavailable (%s)", type(exc).__name__)
        return None
    finally:
        if conn is not None:
            conn.close()

    vrf = _normalise_vrf(kwargs.get("vrf") or "default")
    scope = {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "network_domain_id": "",
        "vrf": vrf,
        "start_device_id": str(kwargs.get("start_device_id") or ""),
        "authorization_scope_hash": _authorization_scope_hash(allowed_ids),
    }
    result = _initial_result(
        address,
        vrf,
        scope,
        kwargs.get("limits") or TraceLimits(),
        run_id=str(kwargs.get("durable_run_id") or ""),
    )
    ambiguous = len(vip_matches) > 1
    result.update({
        "found": True,
        "status": "needs_context" if ambiguous else "completed",
        "conclusion": "registered_vip_ambiguous" if ambiguous else "registered_vip",
        "source": "ipam_vip_registry",
        "vip_info": {"ambiguous": True, "candidates": vip_matches} if ambiguous else vip_matches[0],
        "mac": None,
        "mac_display": None,
        "arp_source": None,
        "completed_at": _now_iso(),
        "cache": {**result.get("cache", {}), "result": "bypassed_for_registered_vip"},
        "dependency_manifest": {
            **result.get("dependency_manifest", {}),
            "type": "ipam_vip_registry",
            "version": 1,
            "contract_version": _trace_contract_version(),
            "target_ip": address,
            "context": {
                "tenant_id": tenant_id,
                "site_id": site_id,
                "address_space_id": address_space_id,
                "vrf": vrf,
                "authorized_device_ids": allowed_ids,
                "authorization_scope_hash": scope["authorization_scope_hash"],
            },
            "evidence": {
                "vip_count": len(vip_record_versions),
                "vip_records_digest": hashlib.sha256(
                    json.dumps(
                        sorted(vip_record_versions, key=lambda item: item["id"]),
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest(),
            },
        },
    })
    if ambiguous:
        result["coverage_gaps"].append("同一 IP 在多个地址空间登记为 VIP，需确认 VRF 或地址空间")
    return result


def _request_budget_status(cancel_check: Any, deadline: float, now: float) -> str:
    """Treat cancellation-check failure as cancellation; never extend a request."""
    if callable(cancel_check):
        try:
            if cancel_check():
                return "cancelled"
        except Exception:
            return "cancelled"
    return "deadline_exceeded" if now >= deadline else ""


def trace_ip(target_ip: str, **kwargs: Any) -> dict[str, Any]:
    """Prefer registered VIPs and SNMP evidence, then bounded CLI tracing."""
    # One wall-clock budget covers fast evidence, shared-result waits and
    # the remaining CLI trace. Blocking driver calls are still cooperative.
    task_deadline = max(1, int(kwargs.get("deadline_seconds") or 180))
    wait_until = time.monotonic() + task_deadline
    durable_run_id = str(kwargs.get("durable_run_id") or "")
    cancel_check = kwargs.get("cancel_check")
    try:
        target_ip = str(ipaddress.ip_address(str(target_ip).strip()))
    except ValueError:
        return _trace_ip_uncached(target_ip, **kwargs)

    def interruption():
        reason = _request_budget_status(cancel_check, wait_until, time.monotonic())
        if not reason:
            return None
        return {
            "run_id": durable_run_id or str(uuid.uuid4()),
            "target_ip": target_ip,
            "status": "cancelled" if reason == "cancelled" else "partial",
            "conclusion": reason, "found": False,
            "coverage_gaps": ["task_cancelled" if reason == "cancelled" else "task_deadline_exceeded"],
            "errors": [], "timestamp": _now_iso(),
        }

    def run_remaining_trace():
        stopped = interruption()
        if stopped is not None:
            return stopped
        # Preserve the fractional remaining budget, including short requests.
        remaining = wait_until - time.monotonic()
        if remaining < 0.001:
            return {
                "run_id": durable_run_id or str(uuid.uuid4()), "target_ip": target_ip,
                "status": "partial", "conclusion": "deadline_exceeded", "found": False,
                "coverage_gaps": ["task_deadline_exceeded"], "errors": [], "timestamp": _now_iso(),
            }
        result = _trace_ip_uncached(target_ip, **{**kwargs, "deadline_seconds": remaining})
        return interruption() or result

    stopped = interruption()
    if stopped is not None:
        return stopped
    # Materialize generators before they are used by both evidence and fallback.
    if kwargs.get("authorized_device_ids") is not None:
        kwargs["authorized_device_ids"] = tuple(kwargs["authorized_device_ids"])
    vip_result = _registered_ipam_vip_result(target_ip, **kwargs)
    stopped = interruption()
    if stopped is not None:
        return stopped
    if vip_result is not None:
        return vip_result
    try:
        endpoint_result = _try_snmp_endpoint(target_ip, **kwargs)
    except Exception as exc:
        logger.warning("[IPLocator] SNMP evidence lookup unavailable (%s); continuing bounded trace", type(exc).__name__)
        endpoint_result = None
    stopped = interruption()
    if stopped is not None:
        return stopped
    if endpoint_result is not None:
        return endpoint_result
    force_refresh = bool(kwargs.get("force_refresh", False))
    tenant_id = str(kwargs.get("tenant_id") or "tenant-default")
    site_id = str(kwargs.get("site_id") or "")
    network_domain_id = str(kwargs.get("network_domain_id") or "")
    vrf = _normalise_vrf(kwargs.get("vrf") or "default")
    start_device_id = str(kwargs.get("start_device_id") or "")
    authorized_device_ids = kwargs.get("authorized_device_ids")
    scope = {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "network_domain_id": network_domain_id,
        "vrf": vrf,
        "start_device_id": start_device_id,
        "authorization_scope_hash": _authorization_scope_hash(authorized_device_ids),
    }
    cache, scope_hash = _cache_for_scope(scope)
    result_key = _cache_key(cache, "result", scope_hash, target_ip, vrf, start_device_id or "auto")
    lock_key = _cache_key(cache, "lock", scope_hash, target_ip, vrf, start_device_id or "auto")
    if cache is None or not lock_key or force_refresh:
        return run_remaining_trace()

    def shared_result():
        cached = cache.get_json(result_key)
        if not (
            isinstance(cached, dict)
            and cache.is_fresh("result", cached.get("evidence_collected_at") or cached.get("completed_at") or cached.get("created_at"))
            and _manifest_is_current_for_code(cached.get("dependency_manifest"))
            and not _pending_fact_invalidation(scope_hash, target_ip)
        ):
            return None
        cached = _copy_cached_result_for_request(cached)
        if durable_run_id:
            cached["run_id"] = durable_run_id
        _set_cache_source(cached, "result", {"hostname": "whole-result"}, "redis",
                          vrf=vrf, variant="whole_result")
        cached["cache"] = {**dict(cached.get("cache") or {}), "result": "hit"}
        return interruption() or cached

    cached = shared_result()
    if cached is not None:
        return cached

    stopped = interruption()
    if stopped is not None:
        return stopped
    lock_ttl = max(30, task_deadline)
    token = cache.acquire_lock(lock_key, ttl=lock_ttl)
    if token is None and cache.ping() is not True:
        # Redis failure degrades to scoped PostgreSQL observations plus the
        # deployment-wide/device PostgreSQL leases. Never treat cache failure
        # as permission to open unbudgeted CLI sessions.
        return run_remaining_trace()
    if token is None:
        # Another worker owns the single-flight query. Wait for its result or
        # for its bounded lease to expire, then compete for the lock again.
        # Do not start a duplicate path merely because the first CLI hop is slow.
        while time.monotonic() < wait_until:
            stopped = interruption()
            if stopped is not None:
                return stopped
            cached = shared_result()
            if cached is not None:
                return cached
            stopped = interruption()
            if stopped is not None:
                return stopped
            token = cache.acquire_lock(lock_key, ttl=lock_ttl)
            if token is not None:
                break
            if cache.ping() is not True:
                return run_remaining_trace()
            time.sleep(min(0.2, max(0.0, wait_until - time.monotonic())))
        if token is None:
            stopped = interruption()
            if stopped is not None and stopped["status"] == "cancelled":
                return stopped
            return {
                "run_id": durable_run_id or str(uuid.uuid4()),
                "target_ip": target_ip,
                "status": "partial",
                "conclusion": "singleflight_timeout",
                "found": False,
                "cache": {"result": "waiting_on_shared_run"},
                "coverage_gaps": ["同一目标的共享定位任务仍在运行，请稍后查询"],
                "errors": [],
                "timestamp": _now_iso(),
            }
    try:
        # Close the race between observing a cache miss and acquiring a lock.
        # Do not enter the full trace (and its PG setup) if the prior owner
        # published an authoritative result in that interval.
        stopped = interruption()
        if stopped is not None:
            return stopped
        cached = shared_result()
        return cached if cached is not None else run_remaining_trace()
    finally:
        cache.release_lock(lock_key, token)


async def trace_ip_async(target_ip: str, **kwargs: Any) -> dict[str, Any]:
    """Offload the blocking CLI trace from FastAPI's event loop."""
    return await asyncio.to_thread(trace_ip, target_ip, **kwargs)


def add_legacy_compatibility(result: dict[str, Any]) -> dict[str, Any]:
    """Expose the fields used by the existing IP locator page.

    The response keeps its explicit evidence fields while exposing aliases
    consumed by the existing IP locator page.
    """
    enriched = dict(result)
    location = enriched.get("location")
    if isinstance(location, dict):
        conclusion = str(enriched.get("conclusion") or "")
        partial_known_location = (
            conclusion in {"path_has_unverified_branch", "deadline_exceeded_with_candidate"}
            and bool(enriched.get("found"))
        )
        uncertain_location = partial_known_location and location.get("confidence") == "low"
        location_type = (
            "SNMP_ENDPOINT"
            if conclusion == "endpoint_evidence_confirmed" and enriched.get("source") == "snmp"
            else "PATH_TRACED"
            if conclusion == "endpoint_evidence_confirmed"
            else "PATH_TRACED_PARTIAL"
            if partial_known_location
            else "PATH_TRACED"
            if conclusion == "managed_access_confirmed"
            else "DEVICE_INTERFACE"
            if conclusion == "device_interface"
            else "ARP_DIRECT"
            if conclusion == "arp_only"
            else "TRACE_INCOMPLETE"
        )
        if conclusion == "dual_homed_access_confirmed" and len(enriched.get("terminal_candidates") or []) >= 2:
            enriched["locations"] = [
                {
                    "switch_id": item.get("device_id") or "",
                    "switch_name": item.get("device") or "",
                    "port": item.get("port") or "",
                    "vlan": item.get("vlan") or "",
                    "type": "PATH_TRACED",
                    "is_uplink": False,
                    "note": "双归/M-LAG 服务器接入端口已确认",
                }
                for item in (enriched.get("terminal_candidates") or [])
            ]
        else:
            enriched["locations"] = [{
                "switch_id": location.get("device_id") or "",
                "switch_name": location.get("device") or "",
                "port": location.get("port") or "",
                "vlan": location.get("vlan") or "",
                "type": location_type,
                "is_uplink": uncertain_location or location_type in {"TRACE_INCOMPLETE", "ARP_DIRECT"},
                "note": (
                    "最后可见端口；终端直连尚未确认"
                    if uncertain_location
                    else "物理接入口已确认；部分路径证据仍待核验"
                    if partial_known_location
                    else "SNMP ARP/FDB 接入口证据"
                    if conclusion == "endpoint_evidence_confirmed" and enriched.get("source") == "snmp"
                    else "当前 ARP/FDB 代次已确认物理 Access 端口"
                    if conclusion == "endpoint_evidence_confirmed"
                    else "CLI 四阶段路径追踪结果"
                ),
            }]
        enriched["mac"] = location.get("mac") or enriched.get("mac")
        if enriched.get("mac"):
            enriched["mac_display"] = legacy._format_mac(str(enriched["mac"]))
    else:
        candidates = enriched.get("terminal_candidates") or []
        enriched["locations"] = [
            {
                "switch_id": item.get("device_id") or "",
                "switch_name": item.get("device") or "",
                "port": item.get("port") or "",
                "vlan": item.get("vlan") or "",
                "type": "TRACE_INCOMPLETE",
                "is_uplink": True,
                "note": "存在多个或尚未确认的接入候选",
            }
            for item in candidates
        ]
    arp_evidence = enriched.get("arp_evidence") or []
    if arp_evidence and isinstance(arp_evidence[0], dict):
        arp = arp_evidence[0]
        enriched.setdefault("mac", arp.get("mac"))
        if enriched.get("mac"):
            enriched.setdefault("mac_display", legacy._format_mac(str(enriched["mac"])))
        enriched["arp_source"] = {
            "device_id": arp.get("device_id") or "",
            "device": arp.get("device") or "",
            "interface": arp.get("interface") or "",
            "vlan": arp.get("vlan") or "",
        }
    enriched["trace_status"] = {
        "registered_vip": "virtual_gateway",
        "registered_vip_ambiguous": "scope_ambiguous",
        "endpoint_evidence_confirmed": "terminal",
        "managed_access_confirmed": "terminal",
        "dual_homed_access_confirmed": "terminal",
        "device_interface": "device_interface",
        "arp_only": "arp_only",
        "topology_incomplete": "incomplete",
        "ambiguous_terminal_candidates": "incomplete",
        "path_has_unverified_branch": "partial" if enriched.get("found") else "incomplete",
        "deadline_exceeded": "incomplete",
        "deadline_exceeded_with_candidate": "partial" if enriched.get("found") else "incomplete",
        "mac_not_found": "incomplete",
        "arp_not_found": "not_found",
        "no_route": "not_found",
        "no_direct_gateway": "incomplete",
        "network_domain_scope_unavailable": "incomplete",
    }.get(str(enriched.get("conclusion") or ""), str(enriched.get("status") or "unknown"))
    enriched.setdefault("timestamp", enriched.get("completed_at") or enriched.get("created_at") or _now_iso())
    searched = enriched.get("queried_devices") or {}
    enriched["searched_devices"] = {
        "arp": list(searched.get("arp") or []),
        "mac": list(searched.get("mac") or []),
        "lldp": list(searched.get("lldp") or []),
    }
    if not isinstance(enriched.get("mac_lookup"), dict):
        coverage = [str(item) for item in enriched.get("coverage_gaps") or []]
        mac_status = (
            "found" if enriched.get("conclusion") in {"managed_access_confirmed", "endpoint_evidence_confirmed", "dual_homed_access_confirmed"}
            else "query_failed" if any("mac_failed:" in item for item in coverage)
            else "unsupported" if any("unsupported" in item for item in coverage)
            else "not_found" if any("mac_not_found:" in item for item in coverage)
            else "not_attempted"
        )
        enriched["mac_lookup"] = {"status": mac_status}
    if enriched.get("coverage_gaps"):
        existing_errors = list(enriched.get("errors") or [])
        internal_gap_prefixes = (
            "route_failed:",
            "topology_incomplete:",
            "neighbor_unmanaged:",
            "neighbor_ambiguous:",
            "l2_entry_unknown:",
            "mac_not_found:",
            "mac_query_failed:",
            "mac_parse_incomplete:",
            "mac_failed:",
            "mac_unsupported:",
            "mac_vlan_evidence_missing:",
            "arp_failed:",
            "arp_query_failed:",
            "neighbor_query_failed:",
            "neighbor_parse_incomplete:",
            "neighbor_unsupported:",
            "next_hop_neighbor_",
            "observation_persist_failed:",
            "l3_route_fallback_to_arp:",
        )
        for gap in enriched["coverage_gaps"]:
            message = str(gap)
            # Keep machine correlation tags (containing device UUIDs) in
            # coverage_gaps without leaking raw UUIDs into user-facing errors.
            if message.startswith(internal_gap_prefixes):
                continue
            if message not in existing_errors:
                existing_errors.append(message)
        # Once a terminal access port is definitively confirmed, drop unrelated
        # non-path route-query noise (e.g. wireless controllers or parallel
        # unmanaged next-hops) from user errors while retaining them in
        # coverage_gaps for diagnostics.
        if enriched.get("conclusion") in {"managed_access_confirmed", "endpoint_evidence_confirmed", "dual_homed_access_confirmed"}:
            existing_errors = [
                msg for msg in existing_errors
                if "路由查询失败" not in str(msg)
                and not str(msg).startswith("next_hop_unmanaged:")
            ]
        elif enriched.get("conclusion") == "topology_incomplete":
            l2_hops = enriched.get("l2_paths") or []
            if l2_hops and isinstance(l2_hops[-1], dict):
                last_hop = l2_hops[-1]
                sw = str(last_hop.get("device") or last_hop.get("device_id") or "").strip()
                pt = str(last_hop.get("port") or "").strip()
                ev = last_hop.get("terminal_evidence") if isinstance(last_hop.get("terminal_evidence"), dict) else {}
                if sw and pt:
                    if ev.get("is_aggregation"):
                        hint = f"MAC 表命中 {sw} 聚合口 {pt}，但未发现下游交换机邻居且无法确认为终端直连口"
                    elif not ev.get("is_access") and not ev.get("is_trunk"):
                        hint = f"MAC 表命中 {sw}:{pt}，但该接口端口模式未采集或非 Access 边缘口，请同步接口信息后重试"
                    else:
                        hint = f"MAC 表命中 {sw}:{pt}，但下行链路/接入口角色尚未确认"
                    if hint not in existing_errors:
                        existing_errors.insert(0, hint)
        enriched["errors"] = existing_errors
    cache = dict(enriched.get("cache") or {})
    cache.setdefault("enabled", True)
    cache.setdefault("arp_cache_hit", cache.get("arp") == "hit")
    cache.setdefault("ttl_seconds", 300)
    cache.setdefault("force_refresh", False)
    enriched["cache"] = cache
    if not isinstance(enriched.get("context"), dict) and not isinstance(enriched.get("vip_info"), dict):
        target_ip = str(enriched.get("target_ip") or "").strip()
        context_builder = getattr(legacy, "_get_ip_locator_context", None)
        if target_ip and callable(context_builder):
            try:
                context = context_builder(
                    target_ip,
                    enriched,
                    allow_live_interface_status=False,
                )
                if isinstance(context, dict):
                    enriched["context"] = context
            except Exception as exc:
                # Context is supplemental: a missing projection must never
                # turn a verified L2/L3 location into a failed run.
                logger.debug(
                    "[IPLocatorV2] locator context projection unavailable (%s)",
                    type(exc).__name__,
                )
    return enriched
