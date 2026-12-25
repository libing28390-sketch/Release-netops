"""Per-circuit probe execution and evidence-first SLA aggregation."""
from __future__ import annotations
import concurrent.futures, hashlib, ipaddress, json, logging, math, platform, subprocess, threading, uuid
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
DEFAULT_SLA_POLICY: dict[str, Any] = {"availability_target_pct": 99.9, "minimum_coverage_pct": 99.0, "availability_rule": "any_success"}
_PROBE_PURPOSES = {"availability", "quality", "application"}
_PURPOSE_PROTOCOLS = {"availability": {"ICMP_PING", "TCP_CONNECT"}, "quality": {"ICMP_PING"}, "application": {"HTTP_GET", "HTTPS_GET", "DNS_RESOLVE"}}
_PROTOCOL_ALIASES = {"ICMP": "ICMP_PING", "PING": "ICMP_PING", "TCP": "TCP_CONNECT", "HTTP": "HTTP_GET", "HTTPS": "HTTPS_GET", "DNS": "DNS_RESOLVE"}
_PATH_KEY_ALIASES = {
    "link_id": ("link_id", "circuit_id"),
    "target_id": ("target_id", "probe_target_id"),
    "executor_id": ("executor_id", "source_executor"),
    "configuration_version": ("configuration_version", "config_version"),
}
_EVIDENCE_CONTEXT_KEYS = (
    "link_id", "target_id", "executor_id", "configuration_version", "binding_configuration_version",
    "context_version", "endpoint_id", "endpoint_version", "measurement_binding_version",
    "probe_scope", "endpoint_side", "executor_type", "executor_registry_version",
)
_RUN_LOCK = threading.Lock()

def _now() -> datetime:
    return datetime.now(timezone.utc)

def _now_iso(value: datetime | None = None) -> str:
    return (value or _now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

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
    purpose = _text(value).lower() or "availability"
    return purpose if purpose in _PROBE_PURPOSES else "availability"

def _canonical_probe_protocol(value: Any) -> str:
    normalized = _text(value).upper().replace("-", "_").replace(" ", "_")
    return _PROTOCOL_ALIASES.get(normalized, normalized)

def _json_load(value: Any, kind: type, default_json: str) -> Any:
    if isinstance(value, kind):
        return kind(value)
    try:
        parsed = json.loads(value or default_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        return kind()
    return kind(parsed) if isinstance(parsed, kind) else kind()

def _json_object(value: Any) -> dict[str, Any]:
    return _json_load(value, dict, "{}")

def _json_list(value: Any) -> list[Any]:
    return _json_load(value, list, "[]")

def _json_dump(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)

def _digest(value: Any, *, prefix: str = "") -> str:
    payload = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)
    return f"{prefix}{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:32]}"

def _evidence_version(evidence: dict[str, Any]) -> str:
    return _text(evidence.get("version") or evidence.get("evidence_version")) or _digest(evidence, prefix="ev-")

def _source_ip_matches(expected: Any, actual: Any) -> bool:
    e_txt, a_txt = _text(expected), _text(actual)
    if not e_txt or not a_txt:
        return False
    try:
        return ipaddress.ip_address(e_txt).compressed == ipaddress.ip_address(a_txt).compressed
    except ValueError:
        return False

def _resolve_current_device_site(conn, device_id: str) -> tuple[bool, dict[str, Any] | None]:
    if not device_id:
        return False, None
    row = conn.execute("SELECT id, tenant_id, site_id, site, hostname FROM devices WHERE id = ?", (device_id,)).fetchone()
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
    current = (value if isinstance(value, datetime) else _parse_datetime(value) or _now()).astimezone(timezone.utc)
    return current.replace(second=(current.second // DEFAULT_CADENCE_SECONDS) * DEFAULT_CADENCE_SECONDS, microsecond=0)

def _probe_target_payload(row: dict[str, Any]) -> dict[str, Any]:
    tid = row.get("target_id") or row.get("id")
    return {
        "id": tid, "target_id": tid, "target_name": row.get("target_name") or "",
        "host": row.get("host") or "", "port": row.get("port") or 0,
        "probe_type": row.get("probe_type") or "TCP_CONNECT", "group_name": row.get("group_name") or "business",
        "url": row.get("url") or "", "expected_status_code": row.get("expected_status_code") or 200,
        "expected_keyword": row.get("expected_keyword") or "", "timeout_ms": row.get("timeout_ms") or 2000,
    }

def _path_evidence(
    binding: dict[str, Any], *, context_version: str, executor_id: str,
    route_mode: str = "default", source_ip: str = "", now: datetime | None = None,
) -> dict[str, Any]:
    current = now or _now()
    evidence = _json_object(binding.get("route_evidence_json") or binding.get("path_evidence"))
    ev_ver = _evidence_version(evidence)
    def _res(status: str, code: str, reason: str) -> dict[str, Any]:
        return {"status": status, "reason_code": code, "reason": reason, "evidence": evidence, "evidence_version": ev_ver}

    raw_status = _text(evidence.get("path_status") or evidence.get("status") or evidence.get("evidence_status")).lower()
    capability = evidence.get("capability_status") or evidence.get("path_capability")
    if capability is False or _text(capability).lower() in {"unsupported", "not_supported", "false"} or raw_status in {"unsupported", "not_supported", "capability_unsupported"}:
        return _res("unsupported", "path_capability_unsupported", "Configured executor cannot verify the requested route path")
    if raw_status in {"invalid", "mismatch", "expired"}:
        return _res("invalid", f"path_evidence_{raw_status}", "Stored path evidence does not match the active binding")
    if raw_status != "verified":
        code = "source_ip_only" if raw_status in {"source_ip_configured_unverified", "source_configured"} else "default_route_unverified" if raw_status in {"insufficient_default_route", "default_route_unverified"} else "path_evidence_unavailable"
        return _res("unverified", code, "Target response or source-IP configuration does not prove the circuit path")

    verified_at, expires_at = _parse_datetime(evidence.get("verified_at")), _parse_datetime(evidence.get("expires_at"))
    if verified_at is None or expires_at is None:
        return _res("invalid", "path_evidence_missing_expiry", "Verified path evidence must include verified_at and expires_at")
    if verified_at > current or expires_at <= current:
        return _res("invalid", "path_evidence_expired", "Path evidence is outside its effective time window")
    if verified_at < current - timedelta(seconds=DEFAULT_EVIDENCE_MAX_AGE_SECONDS):
        return _res("invalid", "path_evidence_stale", "Path evidence is older than the maximum accepted age")

    expected_values = {
        "link_id": _text(binding.get("link_id")), "target_id": _text(binding.get("target_id")),
        "executor_id": _text(executor_id), "configuration_version": int(binding.get("configuration_version") or 1),
        "context_version": context_version, "binding_configuration_version": int(binding.get("binding_configuration_version") or 1),
        "endpoint_id": _text(binding.get("endpoint_id")), "endpoint_version": int(binding.get("endpoint_version") or 1),
        "measurement_binding_version": int(binding.get("measurement_binding_version") or 1),
        "probe_scope": _text(binding.get("probe_scope") or "access_segment"), "endpoint_side": _text(binding.get("endpoint_side") or "A"),
        "executor_type": _text(binding.get("executor_type") or "platform"), "executor_registry_version": _text(binding.get("executor_registry_version")),
        "route_mode": _text(route_mode or binding.get("route_mode") or "default"),
        "source_interface_id": _text(binding.get("source_interface_id")), "vrf_name": _text(binding.get("vrf_name")),
    }
    for key, expected in expected_values.items():
        present = [evidence.get(n) for n in _PATH_KEY_ALIASES.get(key, (key,)) if n in evidence]
        if not present:
            return _res("invalid", f"path_evidence_{key}_missing", "Path evidence must identify the active execution context")
        if any(_text(p) for p in present) if expected == "" else any(str(p) != str(expected) for p in present):
            return _res("invalid", f"path_evidence_{key}_mismatch", "Path evidence identity does not match the active execution context")

    if _text(route_mode or binding.get("route_mode") or "default").lower() == "source_ip":
        cfg_ip = _text(source_ip or binding.get("source_ip"))
        if not cfg_ip:
            return _res("invalid", "source_ip_missing", "Source-IP route mode requires an active source address")
        src_vals = [evidence.get(n) for n in ("source_ip", "source_address", "bound_source_ip", "egress_source_ip") if evidence.get(n) not in (None, "")]
        if not src_vals:
            return _res("invalid", "path_evidence_source_ip_missing", "Source-IP path evidence must identify the bound source address")
        if any(not _source_ip_matches(cfg_ip, v) for v in src_vals):
            return _res("invalid", "path_evidence_source_ip_mismatch", "Path evidence source address does not match the active binding")

    if _text(evidence.get("evidence_source")) != "trusted_executor":
        return _res("unverified", "path_evidence_source_untrusted", "Path evidence was not emitted by a trusted executor")
    target_ip = _text(evidence.get("target_ip"))
    try:
        ipaddress.ip_address(target_ip)
    except ValueError:
        target_ip = ""
    if not target_ip or not all(_text(evidence.get(k)) for k in ("observation_id", "route_fingerprint", "egress_interface_id", "path_direction")):
        return _res("unverified", "path_proof_missing", "Verified label lacks a target-bound route observation and egress identity")
    expected_egress = _text(binding.get("endpoint_interface_id"))
    if expected_egress and _text(evidence.get("egress_interface_id")) != expected_egress:
        return _res("invalid", "path_evidence_egress_interface_mismatch", "Observed route egress does not match the selected circuit endpoint interface")
    if _text(evidence.get("path_direction")).lower() not in {"forward_only", "bidirectional"}:
        return _res("invalid", "path_direction_invalid", "Path evidence must state whether it proves forward or bidirectional forwarding")
    return _res("verified", "path_verified", "Fresh route/path evidence matches the active execution context")

def _load_executor(conn, requested_id: str = "") -> dict[str, Any]:
    empty = {"id": "", "status": "unavailable", "capabilities": {}, "registry_version": ""}
    try:
        selector = _text(requested_id) or "platform-server"
        row = conn.execute(
            """SELECT id, node_name, node_type, enabled, last_seen_at, capabilities_json, registry_version
                 FROM outbound_probe_nodes WHERE (id = ? OR node_name = ?)
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END LIMIT 1""",
            (selector, selector, selector),
        ).fetchone()
        if not row:
            return empty
        item = dict(row)
        last_seen = _parse_datetime(item.get("last_seen_at"))
        age = (datetime.now(timezone.utc) - last_seen).total_seconds() if last_seen else None
        item["capabilities"] = _json_object(item.get("capabilities_json"))
        item["registry_version"] = _text(item.get("registry_version")) or "1"
        item["status"] = "online" if bool(item.get("enabled")) and age is not None and 0 <= age <= 180 else "offline"
        return item
    except Exception:
        logger.info("Unable to resolve WAN probe executor status", exc_info=True)
        return empty

def _load_contexts(conn, *, link_id: str = "", tenant_id: str = "", scheduled_at: datetime | None = None, schedule_owner: str = "legacy") -> list[dict[str, Any]]:
    clauses, params = ["b.enabled IS TRUE", "l.enabled IS TRUE", "(t.enabled IS TRUE OR t.is_active IS TRUE)"], []
    if link_id:
        clauses.append("b.link_id = ?")
        params.append(link_id)
    if tenant_id:
        clauses.append("l.tenant_id = ?")
        params.append(tenant_id)
    if scheduled_at is not None:
        clauses.append("COALESCE((SELECT owner FROM wan_probe_schedule_owners WHERE link_id = l.id AND effective_at <= ? ORDER BY effective_at DESC LIMIT 1), 'legacy') = ?")
        params.extend((scheduled_at, schedule_owner))
    rows = conn.execute(
        f"""SELECT b.*, l.tenant_id AS link_tenant_id, l.configuration_version, l.enabled AS link_enabled, l.link_name,
                   t.target_name, t.host, t.port, t.probe_type, t.group_name, t.url,
                   t.expected_status_code, t.expected_keyword, t.timeout_ms,
                   t.tenant_id AS target_tenant_id, t.updated_at AS target_updated_at,
                   e.id AS current_endpoint_id, e.endpoint_type, e.tenant_id AS endpoint_tenant_id,
                   e.device_id AS endpoint_device_id, e.interface_id AS endpoint_interface_id, e.if_index AS endpoint_if_index,
                   ed.id AS endpoint_cmdb_device_id, ed.tenant_id AS endpoint_cmdb_device_tenant_id,
                   es.id AS endpoint_cmdb_site_id, es.tenant_id AS endpoint_cmdb_site_tenant_id,
                   ei.id AS endpoint_cmdb_interface_id, ei.device_id AS endpoint_cmdb_interface_device_id, ei.if_index AS endpoint_cmdb_if_index,
                   e.site_id AS endpoint_site_id, e.binding_version AS current_endpoint_version,
                   e.measurement_binding_version AS current_measurement_binding_version, p.policy_version, p.policy_json
              FROM wan_probe_bindings b
              JOIN wan_links l ON l.id = b.link_id
              JOIN outbound_probe_targets t ON t.id = b.target_id
              LEFT JOIN wan_link_endpoints e ON e.link_id = b.link_id AND e.side = b.endpoint_side AND e.tenant_id = l.tenant_id
              LEFT JOIN devices ed ON ed.id = e.device_id
              LEFT JOIN sites es ON es.id = e.site_id
              LEFT JOIN interfaces ei ON ei.id = e.interface_id AND ei.device_id = e.device_id
              LEFT JOIN wan_link_sla_policies p ON p.link_id = b.link_id
             WHERE {' AND '.join(clauses)} ORDER BY b.link_id, b.priority, b.id""",
        tuple(params),
    ).fetchall()
    contexts: list[dict[str, Any]] = []
    executor_cache: dict[str, dict[str, Any]] = {}
    site_cache: dict[str, tuple[bool, dict[str, Any] | None]] = {}
    for raw in rows:
        item = dict(raw)
        target_tenant = _text(item.get("target_tenant_id")) or "tenant-default"
        link_tenant = _text(item.get("link_tenant_id")) or "tenant-default"
        try:
            endpoint_index_matches = int(item.get("endpoint_if_index")) > 0 and int(item.get("endpoint_if_index")) == int(item.get("endpoint_cmdb_if_index"))
        except (TypeError, ValueError):
            endpoint_index_matches = False
        ep_dev_id = _text(item.get("endpoint_device_id"))
        if ep_dev_id not in site_cache:
            site_cache[ep_dev_id] = _resolve_current_device_site(conn, ep_dev_id)
        dev_site_ok, cmdb_dev_site = site_cache[ep_dev_id]
        cmdb_dev_site_id, cmdb_dev_site_tenant = _text((cmdb_dev_site or {}).get("id")), _text((cmdb_dev_site or {}).get("tenant_id"))
        ep_site_id, ep_if_id = _text(item.get("endpoint_site_id")), _text(item.get("endpoint_interface_id"))
        endpoint_binding_valid = bool(
            _text(item.get("endpoint_type")) == "managed" and (_text(item.get("endpoint_tenant_id")) or "tenant-default") == link_tenant
            and ep_dev_id and ep_if_id and _text(item.get("endpoint_cmdb_device_id")) == ep_dev_id
            and (_text(item.get("endpoint_cmdb_device_tenant_id")) or "tenant-default") == link_tenant and dev_site_ok
            and (not ep_site_id or (_text(item.get("endpoint_cmdb_site_id")) == ep_site_id and (_text(item.get("endpoint_cmdb_site_tenant_id")) or "tenant-default") == link_tenant))
            and (not cmdb_dev_site_id or not ep_site_id or cmdb_dev_site_id == ep_site_id)
            and _text(item.get("endpoint_cmdb_interface_id")) == ep_if_id
            and _text(item.get("endpoint_cmdb_interface_device_id")) == ep_dev_id and endpoint_index_matches
        )
        b_ep_id, b_ep_ver, b_mb_ver = _text(item.get("endpoint_id")), int(item.get("endpoint_version") or 1), int(item.get("measurement_binding_version") or 1)
        endpoint_snapshot_matches = bool(
            b_ep_id and b_ep_id == _text(item.get("current_endpoint_id"))
            and b_ep_ver == int(item.get("current_endpoint_version") or 1)
            and b_mb_ver == int(item.get("current_measurement_binding_version") or 1)
        )
        req_exec = _text(item.get("executor_id")) or "platform-server"
        executor = executor_cache.setdefault(req_exec, _load_executor(conn, req_exec))
        base = {
            "link_id": _text(item.get("link_id")), "binding_id": _text(item.get("id")), "target_id": _text(item.get("target_id")),
            "tenant_id": link_tenant, "target_tenant_id": target_tenant,
            "configuration_version": int(item.get("configuration_version") or 1), "policy_version": int(item.get("policy_version") or 0),
            "policy": _json_object(item.get("policy_json")), "route_mode": _text(item.get("route_mode") or "default").lower(),
            "source_ip": _text(item.get("source_ip")), "binding_configuration_version": int(item.get("binding_configuration_version") or 1),
            "route_evidence": _json_object(item.get("route_evidence_json")), "target_updated_at": _text(item.get("target_updated_at")),
            "purpose": _probe_purpose(item.get("purpose")), "probe_scope": _text(item.get("probe_scope") or "access_segment"),
            "endpoint_side": _text(item.get("endpoint_side") or "A").upper(), "executor_type": _text(item.get("executor_type") or "platform").lower(),
            "executor_id": _text(executor.get("id")), "executor_node_type": _text(executor.get("node_type")),
            "executor_registry_version": _text(executor.get("registry_version")), "executor_status": _text(executor.get("status") or "unavailable"),
            "executor_capabilities": dict(executor.get("capabilities") or {}), "source_interface_id": _text(item.get("source_interface_id")),
            "vrf_name": _text(item.get("vrf_name")), "endpoint_id": _text(item.get("current_endpoint_id")),
            "endpoint_type": _text(item.get("endpoint_type")), "binding_endpoint_id": b_ep_id, "binding_endpoint_version": b_ep_ver,
            "binding_measurement_binding_version": b_mb_ver, "endpoint_snapshot_matches": endpoint_snapshot_matches,
            "endpoint_tenant_id": _text(item.get("endpoint_tenant_id")), "endpoint_device_id": ep_dev_id, "endpoint_interface_id": ep_if_id,
            "endpoint_if_index": item.get("endpoint_if_index"), "endpoint_cmdb_device_id": _text(item.get("endpoint_cmdb_device_id")),
            "endpoint_cmdb_device_tenant_id": _text(item.get("endpoint_cmdb_device_tenant_id")),
            "endpoint_cmdb_device_site_id": cmdb_dev_site_id, "endpoint_cmdb_device_site_tenant_id": cmdb_dev_site_tenant,
            "endpoint_cmdb_site_id": _text(item.get("endpoint_cmdb_site_id")), "endpoint_cmdb_site_tenant_id": _text(item.get("endpoint_cmdb_site_tenant_id")),
            "endpoint_cmdb_interface_id": _text(item.get("endpoint_cmdb_interface_id")),
            "endpoint_cmdb_interface_device_id": _text(item.get("endpoint_cmdb_interface_device_id")),
            "endpoint_cmdb_if_index": item.get("endpoint_cmdb_if_index"), "endpoint_site_id": ep_site_id,
            "endpoint_binding_valid": endpoint_binding_valid, "endpoint_version": int(item.get("current_endpoint_version") or 1),
            "measurement_binding_version": int(item.get("current_measurement_binding_version") or 1),
        }
        context_version = _digest(
            {
                **{k: v for k, v in base.items() if k != "route_evidence"},
                "target": {k: item.get(k) for k in ("host", "port", "probe_type", "url", "expected_status_code", "expected_keyword", "timeout_ms")} | {"updated_at": base["target_updated_at"]},
                "endpoint": {
                    "id": base["endpoint_id"], "binding_id": b_ep_id, "type": base["endpoint_type"],
                    "device_id": ep_dev_id, "interface_id": ep_if_id, "if_index": base["endpoint_if_index"],
                    "binding_version": base["endpoint_version"], "binding_endpoint_version": b_ep_ver,
                    "measurement_binding_version": base["measurement_binding_version"], "binding_measurement_binding_version": b_mb_ver,
                    "cmdb_device_id": base["endpoint_cmdb_device_id"], "cmdb_device_tenant_id": base["endpoint_cmdb_device_tenant_id"],
                    "cmdb_interface_id": base["endpoint_cmdb_interface_id"], "cmdb_interface_device_id": base["endpoint_cmdb_interface_device_id"],
                    "cmdb_if_index": base["endpoint_cmdb_if_index"], "binding_valid": endpoint_binding_valid,
                },
                **{k: base[k] for k in ("probe_scope", "endpoint_side", "executor_type", "executor_id", "executor_node_type", "executor_registry_version", "source_interface_id", "vrf_name")},
            },
            prefix="ctxv-",
        )
        path = _path_evidence({**item, **base}, context_version=context_version, executor_id=base["executor_id"], route_mode=base["route_mode"], source_ip=base["source_ip"])
        override = (
            ("invalid", "endpoint_binding_missing", "Probe binding has no current endpoint in the circuit tenant") if not base["endpoint_id"] or base["endpoint_tenant_id"] != link_tenant else
            ("unsupported", "endpoint_unmanaged", "The selected circuit endpoint is not managed by this system") if base["endpoint_type"] != "managed" else
            ("invalid", "endpoint_binding_incomplete", "The selected endpoint does not identify a managed device interface") if not ep_dev_id or not ep_if_id else
            ("invalid", "endpoint_cmdb_binding_stale", "The selected endpoint no longer matches the current CMDB device and interface identity") if not endpoint_binding_valid else
            ("invalid", "endpoint_binding_snapshot_stale", "The bound endpoint identity or measurement version changed and requires revalidation") if not endpoint_snapshot_matches else
            ("unsupported", "executor_unavailable", "The registered probe executor is offline or has a stale heartbeat") if base["executor_status"] != "online" else
            ("unsupported", "executor_node_type_unsupported", "The selected executor is not a platform probe server") if base["executor_node_type"] != "platform-server" else
            ("unsupported", "executor_type_unsupported", "No adapter is registered for the selected executor type") if base["executor_type"] != "platform" else
            ("unsupported", "probe_scope_unsupported", "No executor is configured for this measurement scope") if base["probe_scope"] not in {"access_segment", "application"} else
            ("invalid", "source_interface_mismatch", "Source interface does not match the selected circuit endpoint") if base["source_interface_id"] and base["source_interface_id"] != ep_if_id else
            None
        )
        if override:
            path = {**path, "status": override[0], "reason_code": override[1], "reason": override[2]}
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
        exec_protos = {_canonical_probe_protocol(v) for v in base["executor_capabilities"].get("probe_types", []) if v}
        if target_protocol not in _PURPOSE_PROTOCOLS.get(base["purpose"], set()):
            path = {**path, "status": "invalid", "reason_code": "target_protocol_incompatible", "reason": "The current target protocol is incompatible with the configured probe purpose"}
        elif target_protocol not in exec_protos:
            path = {**path, "status": "unsupported", "reason_code": "target_protocol_unsupported", "reason": "The selected executor does not advertise support for the current target protocol"}
        elif base["route_mode"] == "source_ip" and target_protocol == "DNS_RESOLVE":
            try:
                ipaddress.ip_address(_text(item.get("host")))
            except ValueError:
                path = {**path, "status": "unsupported", "reason_code": "source_ip_dns_hostname_unsupported", "reason": "Source-IP binding is unsupported for hostname DNS targets"}
        if base["route_mode"] == "source_ip" and not base["source_ip"]:
            path = {**path, "status": "invalid", "reason_code": "source_ip_missing", "reason": "Source-IP route mode requires a configured source address"}

        context_id = _digest({k: base[k] for k in ("link_id", "target_id", "binding_id", "purpose")} | {"context_version": context_version}, prefix="wanctx-")
        context = {
            **base, "context_id": context_id, "context_version": context_version,
            "path_status": path["status"], "path_reason_code": path["reason_code"], "path_reason": path["reason"],
            "path_evidence": path["evidence"], "evidence_version": path["evidence_version"],
            "target": _probe_target_payload(item), "target_name": _text(item.get("target_name")),
            "target_host": _text(item.get("host")), "link_name": _text(item.get("link_name")),
            "tenant_mismatch": target_tenant != link_tenant,
        }
        if context["tenant_mismatch"]:
            context.update(path_status="invalid", path_reason_code="tenant_mismatch", path_reason="Probe target and circuit belong to different tenants")
        contexts.append(context)

    boundaries: dict[str, set[tuple[str, str]]] = {}
    for ctx in contexts:
        if _probe_purpose(ctx.get("purpose")) == "availability":
            boundaries.setdefault(str(ctx.get("link_id") or ""), set()).add((str(ctx.get("probe_scope") or ""), str(ctx.get("endpoint_side") or "")))
    mixed_links = {lid for lid, bset in boundaries.items() if len(bset) > 1}
    for ctx in contexts:
        if str(ctx.get("link_id") or "") in mixed_links and _probe_purpose(ctx.get("purpose")) == "availability":
            ctx.update(path_status="unsupported", path_reason_code="mixed_measurement_boundary", path_reason="Availability probes for one circuit must use one endpoint and measurement scope")
    return contexts

def _platform_path_observer(context: dict[str, Any]) -> dict[str, Any]:
    from core.subprocess_utils import run_console_command
    unavail = {"status": "unverified", "diagnostic_only": True, "reason_code": "path_observer_unavailable", "reason": "A Linux route lookup is unavailable for this probe context"}
    if platform.system() != "Linux":
        return unavail
    target = context["target"]
    try:
        vrf = _text(context.get("vrf_name"))
        if context.get("route_mode") == "vrf":
            validate_vrf_probe(_text(context.get("tenant_id")), vrf, _canonical_probe_protocol(target.get("probe_type")), target["host"])
            if not is_linux_vrf(vrf):
                return {**unavail, "reason_code": "vrf_unavailable"}
        elif vrf:
            return unavail
        dest = ipaddress.ip_address(outbound_probe_service._resolve_and_validate(target["host"], int(target.get("port") or 80))[0])
        cmd = ["ip", "-j", f"-{dest.version}", "route", "get", str(dest)] + (["vrf", vrf] if vrf else [])
        if context.get("route_mode") == "source_ip":
            src = ipaddress.ip_address(context["source_ip"])
            if src.version != dest.version:
                return {**unavail, "reason_code": "route_lookup_family_mismatch"}
            cmd.extend(["from", str(src)])
        proc = run_console_command(cmd, timeout=2.0)
        if proc.returncode:
            return {**unavail, "reason_code": "route_lookup_failed", "reason": "The kernel did not return a usable route"}
        routes = json.loads(proc.stdout)
        route = routes[0] if isinstance(routes, list) and routes and isinstance(routes[0], dict) else {}
        iface = _text(route.get("dev"))
        if not iface:
            return {**unavail, "reason_code": "route_lookup_device_missing"}
        lookup = {
            "target_ip": str(dest), "requested_source_ip": _text(context.get("source_ip")) if context.get("route_mode") == "source_ip" else "",
            "lookup_source_ip": _text(route.get("prefsrc") or route.get("from") or route.get("src")),
            "local_interface": iface, **({"vrf_name": vrf} if vrf else {}), "gateway": _text(route.get("gateway")),
        }
    except FileNotFoundError:
        return {**unavail, "reason_code": "route_lookup_tool_missing"}
    except (IndexError, KeyError, ValueError, PermissionError, subprocess.TimeoutExpired):
        return {**unavail, "reason_code": "route_lookup_failed"}
    return {
        "status": "unverified", "diagnostic_only": True, "reason_code": "local_route_lookup_only",
        "reason": "The local routing table selected an egress. This does not prove the configured circuit or return path.",
        "observed_at": _now_iso(), "local_route_lookup": {**lookup, "fingerprint": _digest(lookup, prefix="route-")},
    }

def _build_route_evidence(context: dict[str, Any], observation: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    current = now or _now()
    status = _text(observation.get("status") or "unverified").lower()
    obs_time = _parse_datetime(observation.get("observed_at"))
    caps = context.get("executor_capabilities")
    max_age = timedelta(seconds=max(60, DEFAULT_CADENCE_SECONDS * 2))
    if not isinstance(caps, dict) or not bool(caps.get("path_verification")):
        if status not in {"invalid", "unsupported"} and not (status == "unverified" and observation.get("diagnostic_only")):
            status = "unsupported"
            observation = {**observation, "reason_code": "path_observer_unavailable", "reason": "The registered executor does not advertise trusted route observation"}
    elif status == "verified":
        if obs_time is None:
            status, observation = "unverified", {**observation, "reason_code": "path_observation_time_missing", "reason": "The route observer did not provide an observation timestamp"}
        elif obs_time > current:
            status, observation = "invalid", {**observation, "reason_code": "path_observation_time_in_future", "reason": "The route observation timestamp is in the future"}
        elif current - obs_time > max_age:
            status, observation = "unverified", {**observation, "reason_code": "path_observation_stale", "reason": "The route observation is older than the accepted freshness window"}
    evidence = {
        "evidence_status": status, "evidence_source": "trusted_executor",
        "observed_at": _now_iso(obs_time) if obs_time else _text(observation.get("observed_at")),
        "verified_at": _now_iso(obs_time) if status == "verified" and obs_time else "",
        "expires_at": _now_iso(obs_time + max_age) if status == "verified" and obs_time else "",
        **{k: _text(observation.get(k)) for k in ("observation_id", "target_ip", "route_fingerprint", "egress_interface_id", "path_direction", "source_ip")},
        "route_mode": context.get("route_mode") or "default",
        "source_interface_id": _text(context.get("source_interface_id")), "vrf_name": _text(context.get("vrf_name")),
        **{k: context.get(k) for k in _EVIDENCE_CONTEXT_KEYS},
    }
    if status == "unverified" and observation.get("diagnostic_only"):
        evidence["evidence_source"] = "local_route_lookup"
        if observation.get("local_route_lookup"):
            evidence["local_route_lookup"] = observation["local_route_lookup"]
    checked = _path_evidence({**context, "route_evidence_json": evidence}, context_version=str(context.get("context_version") or ""), executor_id=str(context.get("executor_id") or ""), route_mode=str(context.get("route_mode") or "default"), source_ip=str(context.get("source_ip") or ""), now=current)
    evidence["evidence_status"] = checked["status"]
    obs_code, obs_reason = _text(observation.get("reason_code")), _text(observation.get("reason"))
    if checked["status"] in {"unsupported", "unverified", "invalid"} and obs_code and status != "verified":
        evidence["reason_code"], evidence["reason"] = obs_code, obs_reason or checked["reason"]
    else:
        evidence["reason_code"], evidence["reason"] = checked["reason_code"], checked["reason"]
    evidence["evidence_version"] = checked["evidence_version"]
    return evidence

def refresh_probe_binding_evidence(
    binding_id: str, *, tenant_id: str | None = None, site_ids: tuple[str, ...] | None = None,
    path_observer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    _require_postgres()
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT b.link_id, b.binding_configuration_version, l.tenant_id, l.site_id FROM wan_probe_bindings b JOIN wan_links l ON l.id = b.link_id WHERE b.id = ?", (binding_id,)).fetchone()
        if not row:
            return None
        binding = dict(row)
        eff_tenant = _text(binding.get("tenant_id")) or "tenant-default"
        if (tenant_id and eff_tenant != tenant_id) or (site_ids is not None and str(binding.get("site_id") or "") not in {str(v) for v in site_ids}):
            return None
        context = next((c for c in _load_contexts(conn, link_id=str(binding["link_id"]), tenant_id=eff_tenant) if str(c.get("binding_id")) == binding_id), None)
        if not context:
            evidence = {"evidence_status": "unverified", "reason_code": "probe_context_unavailable", "reason": "The binding is disabled or has no current supported probe context", "binding_id": binding_id}
        else:
            caps, p_status, p_code = context.get("executor_capabilities"), _text(context.get("path_status")), _text(context.get("path_reason_code"))
            if (p_status == "invalid" and not p_code.startswith("path_evidence_")) or (p_status == "unsupported" and p_code != "path_capability_unsupported"):
                obs = {"status": p_status, "reason_code": p_code or "probe_context_invalid", "reason": _text(context.get("path_reason")) or "The current probe context cannot verify this route"}
            elif context.get("executor_status") != "online" or (path_observer is not None and (not isinstance(caps, dict) or not caps.get("path_verification"))):
                obs = {"status": "unsupported", "reason_code": "path_observer_unavailable", "reason": "The registered executor does not advertise trusted route observation"}
            else:
                try:
                    obs = (path_observer or _platform_path_observer)(context)
                    if not isinstance(obs, dict):
                        raise TypeError("path observer must return a mapping")
                except Exception as exc:
                    logger.info("WAN route observation failed for binding %s (%s)", binding_id, type(exc).__name__)
                    obs = {"status": "unverified", "reason_code": "path_observation_failed", "reason": "The configured route observer did not return a usable observation"}
            evidence = _build_route_evidence(context, obs)
        now = _now_iso()
        before = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ? FOR UPDATE", (binding_id,)).fetchone()
        if not before:
            return None
        b_ver = int(binding.get("binding_configuration_version") or 1)
        updated = conn.execute("UPDATE wan_probe_bindings SET route_evidence_json = ?::jsonb, evidence_updated_at = ? WHERE id = ? AND binding_configuration_version = ?", (_json_dump(evidence), now, binding_id, b_ver))
        if getattr(updated, "rowcount", 1) == 0:
            conn.rollback()
            raise ValueError("binding_version_conflict")
        after = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ?", (binding_id,)).fetchone()
        conn.execute(
            "INSERT INTO wan_probe_binding_audit (id, binding_id, action, actor_id, actor_name, before_json, after_json, created_at) VALUES (?, ?, 'evidence_refresh', '', 'probe-scheduler', ?, ?, ?)",
            (f"wan-binding-audit-{uuid.uuid4().hex}", binding_id, json.dumps(dict(before), default=str), json.dumps(dict(after), default=str), now),
        )
        conn.commit()
        return {"binding_id": binding_id, "configuration_version": b_ver, "evidence_updated_at": now, "route_evidence": evidence}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _coerce_count(value: Any) -> int | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        if isinstance(value, str):
            norm = value.strip()
            parsed = int(norm) if norm.isdecimal() else None
        else:
            parsed = int(value)
            if value != parsed:
                return None
    except (TypeError, ValueError):
        return None
    return parsed if parsed is not None and parsed >= 0 else None

def _coerce_packet_loss(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return round(parsed, 2) if math.isfinite(parsed) and 0 <= parsed <= 100 else None

def _execute_context(context: dict[str, Any], *, probe_runner: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    started = _now_iso()
    def _res(status: str, err_type: str = "", err_msg: str = "", success: bool | None = None, result: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"execution_status": status, "success": success, "started_at": started, "finished_at": _now_iso(), "error_type": err_type, "error_message": err_msg, "result": result or {}}

    if context.get("tenant_mismatch"):
        return _res("skipped", "TENANT_SCOPE_MISMATCH", context["path_reason"])
    if context["path_status"] == "unsupported":
        return _res("unsupported", "PATH_UNSUPPORTED", context["path_reason"])
    if context.get("executor_status") in {"offline", "unavailable"}:
        return _res("skipped", "EXECUTOR_UNAVAILABLE", "The registered probe executor is offline or has a stale heartbeat")
    caps = context.get("executor_capabilities")
    if isinstance(caps, dict) and context.get("route_mode") != "vrf" and context.get("route_mode") not in {str(v).lower() for v in caps.get("route_modes", []) if v}:
        return _res("unsupported", "ROUTE_MODE_UNSUPPORTED", "The selected executor does not support this route mode")
    try:
        runner = probe_runner or outbound_probe_service._probe_target
        source_ip = (context.get("source_ip") if context.get("route_mode") == "source_ip" else None) or None
        if context.get("route_mode") == "vrf":
            result = runner(context["target"], vrf_name=context["vrf_name"], tenant_id=context["tenant_id"])
        elif source_ip:
            result = runner(context["target"], source_ip=source_ip)
        else:
            result = runner(context["target"])
        if not isinstance(result, dict):
            raise TypeError("probe runner must return a mapping")
        if result.get("success") is None and result.get("error_type"):
            st = "unsupported" if result.get("unsupported") or result["error_type"] == "SOURCE_BIND_UNSUPPORTED" else "internal_error"
            return _res(st, _text(result["error_type"]), _text(result.get("error_message")), result=result)
        if source_ip and not _source_ip_matches(source_ip, result.get("source_ip_used")):
            return _res("unsupported", "SOURCE_BINDING_UNCONFIRMED", "Probe result did not confirm the configured source address", result=result)
        if result.get("unsupported") or result.get("error_type") == "SOURCE_BIND_UNSUPPORTED":
            return _res("unsupported", _text(result.get("error_type") or "PATH_UNSUPPORTED"), _text(result.get("error_message") or "Probe path execution is unsupported"), result=result)
        if not isinstance(result.get("success"), bool):
            return _res("internal_error", "PROBE_RESULT_INCOMPLETE", "Probe executor did not return an explicit boolean success value", result=result)
        return _res("completed", _text(result.get("error_type")), _text(result.get("error_message")), success=result["success"], result=result)
    except Exception as exc:
        return _res("internal_error", "INTERNAL_PROBE_ERROR", type(exc).__name__)

def _sample_record(context: dict[str, Any], execution: dict[str, Any], scheduled_at: datetime) -> dict[str, Any]:
    result = execution.get("result") or {}
    sent_raw, recv_raw = result.get("sent_count", result.get("packets_sent")), result.get("received_count", result.get("packets_received"))
    counts_present = sent_raw not in (None, "") or recv_raw not in (None, "")
    sent, received = _coerce_count(sent_raw), _coerce_count(recv_raw)
    pkt_loss = _coerce_packet_loss(result.get("packet_loss_percent"))
    loss_src, loss_qual = _text(result.get("packet_loss_source") or "unknown"), _text(result.get("packet_loss_quality") or "unknown")
    if _canonical_probe_protocol(context["target"].get("probe_type")) != "ICMP_PING":
        sent, received, pkt_loss, loss_src, loss_qual = None, None, None, "unknown", "unknown"
    elif sent is not None and received is not None and sent > 0 and received <= sent:
        pkt_loss, loss_src, loss_qual = round((sent - received) / sent * 100, 2), "packet_counts", "measured"
    elif counts_present or loss_src == "packet_counts" or loss_qual == "measured":
        sent, received, pkt_loss, loss_src, loss_qual = None, None, None, "invalid_counts", "invalid"
    elif loss_qual == "invalid" or loss_src.startswith("invalid"):
        sent, received, pkt_loss, loss_src, loss_qual = None, None, None, (loss_src if loss_src.startswith("invalid") else "invalid_percentage"), "invalid"
    elif result.get("packet_loss_percent") not in (None, "") and pkt_loss is None:
        loss_src, loss_qual = "invalid_percentage", "invalid"
    elif pkt_loss is not None:
        loss_src, loss_qual = "summary_percentage", "unweighted_legacy"
    else:
        sent, received, pkt_loss, loss_src, loss_qual = None, None, None, "unknown", "unknown"

    success = execution.get("success") if execution.get("execution_status") == "completed" else None
    src_mismatch = context.get("route_mode") == "source_ip" and not _source_ip_matches(context.get("source_ip"), result.get("source_ip_used"))
    path_status = "invalid" if src_mismatch else context["path_status"]
    path_ev = _json_object(context.get("path_evidence"))
    resolved_ip = _text(result.get("resolved_ip"))
    tgt_mismatch = bool(path_status == "verified" and (not resolved_ip or _text(path_ev.get("target_ip")) != resolved_ip))
    if tgt_mismatch:
        path_status = "invalid"
    sla_eligible = bool(
        _probe_purpose(context.get("purpose")) == "availability" and path_status == "verified"
        and execution.get("execution_status") == "completed" and isinstance(success, bool)
        and not src_mismatch and _text(path_ev.get("path_direction")).lower() != "forward_only"
    )
    addr_family = "unknown"
    if resolved_ip:
        try:
            addr_family = "ipv6" if ipaddress.ip_address(resolved_ip).version == 6 else "ipv4"
        except ValueError:
            addr_family = "invalid"
    sched_iso = _now_iso(scheduled_at)
    return {
        "id": _digest({"context_id": context["context_id"], "scheduled_at": sched_iso}, prefix="wanprobe-"),
        "tenant_id": context["tenant_id"], "link_id": context["link_id"], "target_id": context["target_id"],
        "purpose": _probe_purpose(context.get("purpose")), "context_id": context["context_id"],
        "context_version": context["context_version"], "configuration_version": context["configuration_version"],
        "binding_configuration_version": context.get("binding_configuration_version", 1), "policy_version": context["policy_version"],
        "executor_id": context["executor_id"], "executor_type": context.get("executor_type", "platform"),
        "executor_registry_version": context.get("executor_registry_version", "1"), "endpoint_id": context.get("endpoint_id", ""),
        "endpoint_version": context.get("endpoint_version", 1), "measurement_binding_version": context.get("measurement_binding_version", 1),
        "endpoint_side": context.get("endpoint_side", "A"), "probe_scope": context.get("probe_scope", "access_segment"),
        "source_interface_id": context.get("source_interface_id", ""), "vrf_name": context.get("vrf_name", ""),
        "target_address_family": addr_family, "protocol": _text(context["target"].get("probe_type") or "TCP_CONNECT").upper(),
        "route_mode": context["route_mode"], "source_ip": context["source_ip"], "path_status": path_status,
        "evidence_version": context["evidence_version"], "path_evidence": path_ev,
        "target_name": context["target_name"], "target_host": context["target_host"],
        "scheduled_at": sched_iso, "started_at": execution.get("started_at"), "finished_at": execution.get("finished_at"),
        "execution_status": execution.get("execution_status") or "internal_error", "success": success, "sla_eligible": sla_eligible,
        "latency_ms": result.get("latency_ms"), "sent_count": sent, "received_count": received,
        "packet_loss_percent": pkt_loss, "rtt_jitter_ms": result.get("rtt_jitter_ms"),
        "error_type": _text("SOURCE_BINDING_UNCONFIRMED" if src_mismatch else "TARGET_ROUTE_MISMATCH" if tgt_mismatch else execution.get("error_type") or result.get("error_type")),
        "error_message": _text("Probe result did not confirm the configured source address" if src_mismatch else "Probe resolved target did not match the trusted route observation" if tgt_mismatch else execution.get("error_message") or result.get("error_message")),
        "resolved_ip": resolved_ip, "packet_loss_source": loss_src, "packet_loss_quality": loss_qual, "result_json": result,
    }

def _upsert_row(conn, table: str, values: dict[str, Any], conflict_cols: tuple[str, ...], jsonb_cols: set[str], skip_update: set[str], extra_updates: list[str] | None = None) -> None:
    cols = list(values)
    placeholders = ", ".join("?::jsonb" if c in jsonb_cols else "?" for c in cols)
    updates = [f"{c} = EXCLUDED.{c}" for c in cols if c not in skip_update] + (extra_updates or [])
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) ON CONFLICT ({', '.join(conflict_cols)}) DO UPDATE SET {', '.join(updates)}", tuple(values[c] for c in cols))

def _persist_sample(conn, sample: dict[str, Any]) -> None:
    vals = {**sample, "path_evidence": _json_dump(sample.get("path_evidence") or {}), "result_json": _json_dump(sample.get("result_json") or {})}
    _upsert_row(conn, "wan_line_probe_samples", vals, ("context_id", "scheduled_at"), {"path_evidence", "result_json"}, {"id", "tenant_id", "link_id", "context_id", "scheduled_at"})

def _slot_for_contexts(contexts: list[dict[str, Any]], samples: list[dict[str, Any]], *, slot_start: datetime) -> dict[str, Any]:
    contexts = [c for c in contexts if _probe_purpose(c.get("purpose")) == "availability"]
    samples = [s for s in samples if _probe_purpose(s.get("purpose")) == "availability"]
    if not contexts:
        raise ValueError("availability slot requires at least one availability probe context")
    first = contexts[0]
    policy = {**DEFAULT_SLA_POLICY, **(first.get("policy") or {})}
    rule = _text(policy.get("availability_rule") or "any_success").lower()
    rule = rule if rule in {"any_success", "all_success"} else "any_success"
    expected = len(contexts)
    verified = [s for s in samples if s.get("path_status") == "verified" and s.get("sla_eligible") is True]
    executable = [s for s in verified if s.get("execution_status") == "completed" and isinstance(s.get("success"), bool)]
    status, reason_code, reason = "unknown", "path_evidence_unavailable", "At least one configured context lacks fresh verifiable path evidence"
    if len(verified) == expected and len(executable) == expected:
        succ = [bool(s.get("success")) for s in executable]
        if (rule == "all_success" and all(succ)) or (rule == "any_success" and any(succ)):
            status, reason_code, reason = "up", "required_probe_success", "All required contexts produced valid evidence and the availability rule passed"
        elif not any(succ):
            status, reason_code, reason = "down", "required_probe_failure", "All required contexts produced valid evidence and failed"
        else:
            status, reason_code, reason = "unknown", "availability_rule_not_satisfied", "Context results do not satisfy the configured availability rule"
    elif len(verified) == expected:
        reason_code, reason = "probe_execution_incomplete", "Path evidence is valid but one or more contexts did not complete"
    elif any(s.get("path_status") == "verified" and s.get("sla_eligible") is not True for s in samples):
        reason_code, reason = "path_evidence_not_sla_eligible", "The observation does not prove the configured availability path"
    elif any(s.get("path_status") == "unsupported" for s in samples):
        reason_code, reason = "path_evidence_unsupported", "The configured executor cannot verify at least one circuit path"
    elif any(s.get("path_status") == "invalid" for s in samples):
        reason_code, reason = "path_evidence_invalid", "At least one path evidence record is stale or mismatched"
    if not first.get("policy_version"):
        status, reason_code, reason = "unknown", "policy_not_configured", "No versioned SLA policy is configured for this circuit"
    slot_iso = _now_iso(slot_start)
    return {
        "id": _digest({"link_id": first["link_id"], "slot_start": slot_iso, "configuration_version": first["configuration_version"], "policy_version": first["policy_version"]}, prefix="wanslot-"),
        "tenant_id": first["tenant_id"], "link_id": first["link_id"], "slot_start": slot_iso,
        "slot_end": _now_iso(slot_start + timedelta(seconds=DEFAULT_CADENCE_SECONDS)),
        "configuration_version": first["configuration_version"], "policy_version": first["policy_version"],
        "context_ids": [c["context_id"] for c in contexts], "context_versions": [c["context_version"] for c in contexts],
        "status": status, "reason_code": reason_code, "reason": reason,
        "evidence_refs": [{"sample_id": s["id"], "context_id": s["context_id"], "path_status": s["path_status"], "evidence_version": s.get("evidence_version") or ""} for s in samples],
        "sample_count": len(samples), "eligible_sample_count": len(executable),
        "sent_count": sum(int(s.get("sent_count") or 0) for s in samples),
        "received_count": sum(int(s.get("received_count") or 0) for s in samples),
        "coverage_percent": round(len(executable) / expected * 100, 2) if expected else 0.0,
        "algorithm_version": SLA_ALGORITHM_VERSION, "policy": policy,
        "sample_by_context": {str(s["context_id"]): s for s in samples},
    }

def _persist_slot(conn, slot: dict[str, Any]) -> None:
    now = _now_iso()
    vals = {
        "id": slot["id"], "tenant_id": slot["tenant_id"], "link_id": slot["link_id"], "slot_start": slot["slot_start"], "slot_end": slot["slot_end"],
        "configuration_version": slot["configuration_version"], "policy_version": slot["policy_version"],
        "context_ids": _json_dump(slot["context_ids"]), "context_versions": _json_dump(slot["context_versions"]),
        "status": slot["status"], "reason_code": slot["reason_code"], "reason": slot["reason"],
        "evidence_refs": _json_dump(slot["evidence_refs"]), "sample_count": slot["sample_count"],
        "eligible_sample_count": slot["eligible_sample_count"], "sent_count": slot["sent_count"],
        "received_count": slot["received_count"], "coverage_percent": slot["coverage_percent"],
        "created_at": now, "updated_at": now, "algorithm_version": slot["algorithm_version"],
    }
    _upsert_row(conn, "wan_line_quality_slots", vals, ("link_id", "slot_start", "configuration_version", "policy_version", "algorithm_version"), {"context_ids", "context_versions", "evidence_refs"}, {"link_id", "slot_start", "configuration_version", "policy_version", "algorithm_version", "created_at"})

def _live_probe_status(contexts: list[dict[str, Any]], samples: list[dict[str, Any]], *, purpose: str) -> tuple[str, str, bool]:
    selected = [c for c in contexts if _probe_purpose(c.get("purpose")) == purpose]
    if not selected:
        return "unknown", "probe_not_configured", False
    by_ctx = {str(s.get("context_id") or ""): s for s in samples}
    results: list[bool] = []
    for ctx in selected:
        sample = by_ctx.get(str(ctx.get("context_id") or ""))
        if not sample:
            return "unknown", "probe_sample_missing", False
        if sample.get("path_status") != "verified":
            return "unknown", f"path_evidence_{_text(sample.get('path_status') or 'unverified')}", False
        if purpose == "availability" and sample.get("sla_eligible") is not True:
            return "unknown", "path_evidence_not_sla_eligible", False
        if sample.get("execution_status") != "completed" or not isinstance(sample.get("success"), bool):
            return "unknown", "probe_execution_incomplete", False
        results.append(bool(sample["success"]))
    if not results:
        return "unknown", "probe_sample_missing", False
    if purpose == "application":
        return ("up", "application_probe_success", False) if all(results) else ("down", "application_probe_failure", False)
    rule = _text(_json_object(selected[0].get("policy")).get("availability_rule") or "any_success").lower()
    if rule == "all_success":
        return ("up", "availability_probe_success", False) if all(results) else ("down", "availability_probe_failure", False) if not any(results) else ("unknown", "availability_rule_not_satisfied", False)
    return ("up", "availability_probe_success", any(results) and not all(results)) if any(results) else ("down", "availability_probe_failure", False)

def _persist_application_probe_status(conn, *, link_id: str, application_status: str, evaluated_at: str) -> None:
    conn.execute(
        "INSERT INTO wan_link_current_status (link_id, application_status, updated_at) VALUES (?, ?, ?) ON CONFLICT(link_id) DO UPDATE SET application_status = excluded.application_status, updated_at = excluded.updated_at",
        (link_id, application_status, evaluated_at),
    )

def _reset_application_status_without_probe_contexts(conn, *, evaluated_at: str, link_id: str = "", tenant_id: str = "") -> None:
    conn.execute(
        """UPDATE wan_link_current_status AS cs SET application_status = 'unknown', updated_at = ?
            WHERE (? = '' OR cs.link_id = ?)
              AND EXISTS (SELECT 1 FROM wan_links l WHERE l.id = cs.link_id AND (? = '' OR l.tenant_id = ?))
              AND NOT EXISTS (
                  SELECT 1 FROM wan_probe_bindings b JOIN wan_links l ON l.id = b.link_id JOIN outbound_probe_targets t ON t.id = b.target_id
                   WHERE b.link_id = cs.link_id AND b.enabled IS TRUE AND b.purpose = 'application'
                     AND l.enabled IS TRUE AND (t.enabled IS TRUE OR t.is_active IS TRUE) AND (? = '' OR l.tenant_id = ?)
              )""",
        (evaluated_at, link_id, link_id, tenant_id, tenant_id, tenant_id, tenant_id),
    )

def _window_bounds(window: str, now: datetime | None = None) -> tuple[str, datetime, datetime]:
    current = _slot_start((now or _now()).astimezone(timezone.utc))
    key = _text(window or "24h").lower()
    if key in {"month", "current_month", "mtd"}:
        return key, current.replace(day=1, hour=0, minute=0, second=0, microsecond=0), current
    if key.endswith(("d", "h")):
        is_days = key.endswith("d")
        try:
            amt = max(1, min(366 if is_days else 24 * 366, int(key[:-1])))
        except ValueError:
            amt = 1 if is_days else 24
        return key, current - (timedelta(days=amt) if is_days else timedelta(hours=amt)), current
    return "24h", current - timedelta(hours=24), current

def _first_completed_slot(value: datetime) -> datetime:
    rounded = _slot_start(value)
    return rounded if rounded >= value else rounded + timedelta(seconds=DEFAULT_CADENCE_SECONDS)

def _effective_sla_start(conn, link: dict[str, Any], policy_row: dict[str, Any], start: datetime) -> datetime:
    candidates = [start]
    raw_times = [link.get("created_at"), policy_row.get("updated_at")]
    p_ver = int(policy_row.get("policy_version") or 0)
    if p_ver:
        h_row = conn.execute("SELECT created_at FROM wan_link_sla_policy_history WHERE link_id = ? AND policy_version = ? ORDER BY created_at ASC LIMIT 1", (link.get("id"), p_ver)).fetchone()
        if h_row:
            raw_times.append(h_row[0])
    for val in raw_times:
        parsed = _parse_datetime(val)
        if parsed is not None:
            candidates.append(parsed.astimezone(timezone.utc))
    return _first_completed_slot(max(candidates))

def _maintenance_intervals(conn, link: dict[str, Any], *, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    if end <= start:
        return []
    link_id, site_id, device_id = _text(link.get("id")), _text(link.get("site_id")), _text(link.get("device_id"))
    group_ids = {str(r[0]) for r in conn.execute("SELECT group_id FROM wan_link_group_members WHERE link_id = ?", (link_id,)).fetchall()}
    rows = conn.execute("SELECT link_id, site_id, device_id, link_group_id, starts_at, ends_at, recurrence, timezone FROM wan_maintenance_windows WHERE enabled = TRUE AND deleted_at IS NULL").fetchall()
    result: list[tuple[datetime, datetime]] = []
    for raw in rows:
        win = dict(raw)
        cfg = [(k, _text(win.get(col))) for k, col in (("link", "link_id"), ("site", "site_id"), ("device", "device_id"), ("group", "link_group_id")) if _text(win.get(col))]
        if cfg and not any((k == "link" and v == link_id) or (k == "site" and v == site_id) or (k == "device" and v == device_id) or (k == "group" and v in group_ids) for k, v in cfg):
            continue
        w_start, w_end = _parse_datetime(win.get("starts_at")), _parse_datetime(win.get("ends_at"))
        if w_start is None or w_end is None or w_end <= w_start:
            continue
        rec = _text(win.get("recurrence") or "once").lower()
        if rec == "once":
            intervals = [(w_start, w_end)]
        else:
            try:
                tz = ZoneInfo(_text(win.get("timezone") or "UTC"))
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                continue
            l_start, l_end, dur = w_start.astimezone(tz), end.astimezone(tz), w_end - w_start
            day = max(l_start.date(), (start.astimezone(tz) - timedelta(days=max(1, int(dur.total_seconds() // 86400) + 1))).date())
            intervals = []
            if rec in {"daily", "weekly"}:
                while day <= l_end.date():
                    delta_d = (day - l_start.date()).days
                    if delta_d >= 0 and (rec == "daily" or delta_d % 7 == 0):
                        occ = datetime.combine(day, l_start.timetz()).astimezone(timezone.utc)
                        intervals.append((occ, occ + dur))
                    day += timedelta(days=1)
            elif rec == "monthly":
                m, last_m = max(l_start.year * 12 + l_start.month - 1, day.year * 12 + day.month - 1), l_end.year * 12 + l_end.month - 1
                while m <= last_m:
                    yr, m0 = divmod(m, 12)
                    occ_l = l_start.replace(year=yr, month=m0 + 1, day=min(l_start.day, monthrange(yr, m0 + 1)[1]))
                    if occ_l >= l_start:
                        occ = occ_l.astimezone(timezone.utc)
                        intervals.append((occ, occ + dur))
                    m += 1
            else:
                continue
        for i_s, i_e in intervals:
            cs, ce = max(start, i_s.astimezone(timezone.utc)), min(end, i_e.astimezone(timezone.utc))
            if ce > cs:
                result.append((cs, ce))
    merged: list[tuple[datetime, datetime]] = []
    for i_s, i_e in sorted(result):
        if not merged or i_s > merged[-1][1]:
            merged.append((i_s, i_e))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], i_e))
    return merged

def _eligible_slot_seconds(slot_start: datetime, slot_end: datetime, excluded: list[tuple[datetime, datetime]]) -> int:
    slot_sec = max(0.0, (slot_end - slot_start).total_seconds())
    excl_sec = sum(max(0.0, (min(slot_end, ie) - max(slot_start, is_)).total_seconds()) for is_, ie in excluded)
    return max(0, int(round(slot_sec - excl_sec)))

def _calculate_sla(conn, link_id: str, *, tenant_id: str | None, window: str, now: datetime | None = None) -> dict[str, Any]:
    window_key, start, end = _window_bounds(window, now)
    link = conn.execute("SELECT id, tenant_id, configuration_version, created_at, site_id, device_id FROM wan_links WHERE id = ?", (link_id,)).fetchone()
    link_item = dict(link) if link else {}
    if not link_item or (tenant_id and _text(link_item.get("tenant_id")) != _text(tenant_id)):
        return None  # type: ignore[return-value]
    p_row = conn.execute("SELECT policy_version, policy_json, updated_at FROM wan_link_sla_policies WHERE link_id = ?", (link_id,)).fetchone()
    p_item = dict(p_row) if p_row else {}
    policy, p_ver = _json_object(p_item.get("policy_json")), int(p_item.get("policy_version") or 0)
    eff_start = _effective_sla_start(conn, link_item, p_item, start) if p_ver else end
    maint = _maintenance_intervals(conn, link_item, start=eff_start, end=end) if p_ver and bool(policy.get("maintenance_excluded", False)) and eff_start < end else []
    slots = [
        dict(r) for r in conn.execute(
            "SELECT slot_start, updated_at, status, evidence_refs, configuration_version, policy_version FROM wan_line_quality_slots WHERE link_id = ? AND slot_start >= ? AND slot_start < ? ORDER BY slot_start",
            (link_id, _now_iso(eff_start), _now_iso(end)),
        ).fetchall()
    ]
    slots_by_start: dict[str, dict[str, Any]] = {}
    for s in slots:
        sk = _now_iso(_parse_datetime(s.get("slot_start")) or eff_start)
        prev = slots_by_start.get(sk)
        if prev is None or (_parse_datetime(s.get("updated_at")) or eff_start) >= (_parse_datetime(prev.get("updated_at")) or eff_start):
            slots_by_start[sk] = s
    stats = {"up": 0, "down": 0, "unknown": 0, "up_seconds": 0, "down_seconds": 0, "unknown_seconds": 0}
    evidence_refs: list[Any] = []
    versions: set[tuple[int, int]] = set()
    elig_slots = obs_slots = miss_slots = excl_slots = 0
    cursor = eff_start
    step = timedelta(seconds=DEFAULT_CADENCE_SECONDS)
    while cursor + step <= end:
        s_end = cursor + step
        elig_sec = _eligible_slot_seconds(cursor, s_end, maint)
        if elig_sec <= 0:
            excl_slots += 1
        else:
            elig_slots += 1
            slot = slots_by_start.get(_now_iso(cursor))
            if slot is None:
                miss_slots += 1
                stats["unknown"] += 1
                stats["unknown_seconds"] += elig_sec
            else:
                obs_slots += 1
                st = _text(slot.get("status")) if _text(slot.get("status")) in {"up", "down", "unknown"} else "unknown"
                stats[st] += 1
                stats[f"{st}_seconds"] += elig_sec
                evidence_refs.extend(_json_list(slot.get("evidence_refs")))
                versions.add((int(slot.get("configuration_version") or 1), int(slot.get("policy_version") or 0)))
        cursor = s_end

    elig_sec_total = stats["up_seconds"] + stats["down_seconds"] + stats["unknown_seconds"]
    maint_excl_sec = max(0, max(0, int((end - eff_start).total_seconds())) - elig_sec_total)
    obs_denom = stats["up_seconds"] + stats["down_seconds"]
    observed = round(stats["up_seconds"] / obs_denom * 100, 6) if obs_denom else None
    lower = round(stats["up_seconds"] / elig_sec_total * 100, 6) if elig_sec_total else None
    upper = round((stats["up_seconds"] + stats["unknown_seconds"]) / elig_sec_total * 100, 6) if elig_sec_total else None
    coverage = round(obs_denom / elig_sec_total * 100, 6) if elig_sec_total else None
    target = float(policy.get("availability_target_pct", DEFAULT_SLA_POLICY["availability_target_pct"]) or 0)
    min_cov = float(policy.get("minimum_coverage_pct", DEFAULT_SLA_POLICY["minimum_coverage_pct"]) or 0)

    if not p_ver:
        status, reason_code, reason = "insufficient_data", "policy_not_configured", "No versioned SLA policy is configured for this circuit"
    elif elig_slots <= 0:
        status = "not_applicable"
        reason_code, reason = ("maintenance_excluded_period", "The requested period is fully excluded by maintenance policy") if maint_excl_sec > 0 else ("no_completed_slots", "No completed quality slots are available in the requested window")
    elif not obs_slots:
        status, reason_code, reason = "insufficient_data", "no_completed_slots", "The active link and SLA policy have no completed quality measurements in the requested window"
    elif upper is not None and upper < target:
        status, reason_code, reason = "breached", "availability_upper_below_target", "Even the optimistic availability bound is below the configured target"
    elif stats["unknown_seconds"] > 0:
        status, reason_code, reason = "insufficient_data", "coverage_or_unknown_slots", "Unknown slots or missing intervals prevent a trusted SLA conclusion"
    elif coverage is not None and coverage >= min_cov and lower is not None and lower >= target:
        status, reason_code, reason = "met", "availability_lower_meets_target", "Coverage and the conservative availability bound meet the configured target"
    else:
        status, reason_code, reason = "insufficient_data", "coverage_or_unknown_slots", "Unknown slots or insufficient coverage prevent a trusted SLA conclusion"
    if obs_slots and stats["up"] + stats["down"] == 0:
        status, reason_code, reason = "insufficient_data", "path_evidence_unavailable", "All completed slots are unknown because path evidence is unavailable or invalid"

    ver_rows = conn.execute(
        "SELECT scheduled_at FROM wan_line_probe_samples WHERE link_id = ? AND scheduled_at >= ? AND scheduled_at < ? AND purpose = 'availability' AND path_status = 'verified' AND sla_eligible IS TRUE",
        (link_id, _now_iso(eff_start), _now_iso(end)),
    ).fetchall()
    verified_cnt = sum(
        1 for r in ver_rows
        if (sa := _parse_datetime(r[0])) is not None
        and _eligible_slot_seconds(ss := sa.replace(second=(sa.second // DEFAULT_CADENCE_SECONDS) * DEFAULT_CADENCE_SECONDS, microsecond=0), ss + step, maint) > 0
    )
    cfg_vers, pol_vers = sorted({v[0] for v in versions}), sorted({v[1] for v in versions})
    ver_segs = [{"configuration_version": c, "policy_version": p} for c, p in sorted(versions)]
    cur_cfg = int(link_item.get("configuration_version") or 1)
    if len(versions) > 1 and status in {"met", "breached"}:
        status, reason_code, reason = "insufficient_data", "mixed_configuration_or_policy_versions", "The requested window contains multiple configuration or policy versions"
    if slots and ((cfg_vers and cur_cfg not in cfg_vers) or (pol_vers and p_ver and p_ver not in pol_vers)):
        status, reason_code, reason = "insufficient_data", "current_version_not_observed", "The requested window does not contain samples for the current configuration or policy version"
    return {
        "link_id": link_id, "tenant_id": _text(link_item.get("tenant_id")) or "tenant-default", "window": window_key,
        "window_start": _now_iso(start), "window_end": _now_iso(end), "status": status, "reason_code": reason_code, "reason": reason,
        "observed": observed, "lower": lower, "upper": upper, "observed_availability": observed, "lower_bound": lower, "upper_bound": upper,
        "availability": {"value": observed, "lower_bound": lower, "upper_bound": upper},
        "coverage": coverage, "coverage_percent": coverage, "slots": elig_slots,
        "slot_stats": {
            **stats, "eligible_seconds": elig_sec_total, "observed_seconds": obs_denom, "observed_slots": obs_slots,
            "expected_slots": elig_slots, "missing_slots": miss_slots, "fully_excluded_slots": excl_slots,
            "maintenance_excluded_seconds": maint_excl_sec, "maintenance_exclusion_count": len(maint),
            "effective_start": _now_iso(eff_start) if p_ver else None,
        },
        "policy_version": p_ver or None, "configuration_version": cur_cfg,
        "configuration_versions": cfg_vers, "policy_versions": pol_vers, "policy": policy or None,
        "evidence": {"source": "wan_line_probe_samples", "path_proven": bool(verified_cnt and stats["unknown_seconds"] == 0), "verified_sample_count": verified_cnt, "evidence_refs": evidence_refs[:500], "version_segments": ver_segs},
        "version_segments": ver_segs,
    }

def _persist_sla_snapshot(conn, result: dict[str, Any]) -> None:
    cfg_ver, pol_ver = int(result.get("configuration_version") or 1), int(result.get("policy_version") or 0)
    snap_id = _digest({"link_id": result["link_id"], "window": result["window"], "window_start": result["window_start"], "window_end": result["window_end"], "configuration_version": cfg_ver, "policy_version": pol_ver}, prefix="wansla-")
    stats, now = result.get("slot_stats") or {}, _now_iso()
    vals = {
        "id": snap_id, "tenant_id": result["tenant_id"], "link_id": result["link_id"], "window_key": result["window"],
        "window_start": result["window_start"], "window_end": result["window_end"], "configuration_version": cfg_ver,
        "policy_version": pol_ver, "algorithm_version": SLA_ALGORITHM_VERSION, "status": result["status"],
        "reason_code": result["reason_code"], "reason": result["reason"], "observed_availability": result.get("observed"),
        "lower_bound": result.get("lower"), "upper_bound": result.get("upper"), "coverage_percent": result.get("coverage"),
        "eligible_seconds": stats.get("eligible_seconds", 0), "up_seconds": stats.get("up_seconds", 0),
        "down_seconds": stats.get("down_seconds", 0), "unknown_seconds": stats.get("unknown_seconds", 0),
        "slot_count": result.get("slots", 0), "up_slot_count": stats.get("up", 0), "down_slot_count": stats.get("down", 0),
        "unknown_slot_count": stats.get("unknown", 0), "slot_stats": _json_dump(stats), "evidence": _json_dump(result.get("evidence") or {}),
        "revision": 1, "created_at": now, "updated_at": now,
    }
    _upsert_row(
        conn, "wan_line_sla_snapshots", vals,
        ("link_id", "window_key", "window_start", "window_end", "configuration_version", "policy_version", "algorithm_version"),
        {"slot_stats", "evidence"},
        {"id", "link_id", "window_key", "window_start", "window_end", "configuration_version", "policy_version", "algorithm_version", "revision", "created_at"},
        extra_updates=["revision = wan_line_sla_snapshots.revision + 1"],
    )

def run_wan_line_probe_once(*, scheduled_at: datetime | str | None = None, link_id: str = "", tenant_id: str = "", max_concurrency: int = DEFAULT_MAX_CONCURRENCY, probe_runner: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    _require_postgres()
    if not _RUN_LOCK.acquire(blocking=False):
        return {"status": "skipped", "reason_code": "overlap", "contexts": 0, "samples": 0}
    conn = None
    try:
        slot_start = _slot_start(scheduled_at)
        evaluated_at = _now_iso(slot_start)
        conn = get_db_connection()
        contexts = _load_contexts(conn, link_id=link_id, tenant_id=tenant_id, scheduled_at=slot_start)
        _reset_application_status_without_probe_contexts(conn, evaluated_at=evaluated_at, link_id=link_id, tenant_id=tenant_id)
        if not contexts:
            conn.commit()
            return {"status": "completed", "reason_code": "no_enabled_probe_contexts", "scheduled_at": evaluated_at, "contexts": 0, "samples": 0, "links": 0}
        workers = max(1, min(DEFAULT_MAX_CONCURRENCY, int(max_concurrency or DEFAULT_MAX_CONCURRENCY), len(contexts)))
        executions: dict[str, dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wan-line-probe") as pool:
            fmap = {pool.submit(_execute_context, ctx, probe_runner=probe_runner): ctx for ctx in contexts}
            for fut in concurrent.futures.as_completed(fmap):
                ctx = fmap[fut]
                try:
                    executions[ctx["context_id"]] = fut.result()
                except Exception as exc:
                    now_ts = _now_iso()
                    executions[ctx["context_id"]] = {"execution_status": "internal_error", "success": None, "started_at": now_ts, "finished_at": now_ts, "error_type": "INTERNAL_PROBE_ERROR", "error_message": type(exc).__name__, "result": {}}
        samples, by_link, ctx_by_link = [], {}, {}
        for ctx in contexts:
            sample = _sample_record(ctx, executions[ctx["context_id"]], slot_start)
            _persist_sample(conn, sample)
            samples.append(sample)
            ctx_by_link.setdefault(ctx["link_id"], []).append(ctx)
            by_link.setdefault(sample["link_id"], []).append(sample)
        results_by_link: dict[str, dict[str, Any]] = {}
        for lid, cur_ctxs in ctx_by_link.items():
            cur_samples = by_link.get(lid, [])
            avail_ctxs = [c for c in cur_ctxs if _probe_purpose(c.get("purpose")) == "availability"]
            app_status, _, _ = _live_probe_status(cur_ctxs, cur_samples, purpose="application")
            if avail_ctxs:
                avail_samples = [s for s in cur_samples if _probe_purpose(s.get("purpose")) == "availability"]
                _persist_slot(conn, _slot_for_contexts(avail_ctxs, avail_samples, slot_start=slot_start))
                if sla := _calculate_sla(conn, lid, tenant_id=avail_ctxs[0]["tenant_id"], window="24h"):
                    _persist_sla_snapshot(conn, sla)
                    results_by_link[lid] = sla
            _persist_application_probe_status(conn, link_id=lid, application_status=app_status, evaluated_at=evaluated_at)
        conn.commit()
        return {"status": "completed", "scheduled_at": evaluated_at, "contexts": len(contexts), "samples": len(samples), "links": len(ctx_by_link), "up": sum(1 for lid in by_link if results_by_link.get(lid, {}).get("status") == "met"), "sla": results_by_link}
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

def get_wan_line_sla(link_id: str, *, tenant_id: str | None = None, window: str = "24h", persist_snapshot: bool = True) -> dict[str, Any] | None:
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
    return get_wan_line_sla(*args, **kwargs)

def run_wan_circuit_probe_once(**kwargs: Any) -> dict[str, Any]:
    return run_wan_line_probe_once(**kwargs)

__all__ = ["SLA_ALGORITHM_VERSION", "calculate_wan_line_sla", "get_wan_line_sla", "run_wan_circuit_probe_once", "run_wan_line_probe_once"]
