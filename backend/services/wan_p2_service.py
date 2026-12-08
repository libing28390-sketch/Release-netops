"""Deterministic P2 correlation, baselines, capacity evidence and cockpit data."""

from __future__ import annotations

import json
import ipaddress
import math
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from database import _USE_PG, get_db_connection


RULE_VERSION = "wan-correlation-v1"

_PROBE_PURPOSES = {"availability", "quality", "application"}
_PURPOSE_PROTOCOLS = {
    "availability": {"ICMP_PING", "TCP_CONNECT"},
    "quality": {"ICMP_PING"},
    "application": {"HTTP_GET", "HTTPS_GET", "DNS_RESOLVE"},
}


def _canonical_probe_protocol(value: Any) -> str:
    normalized = str(value or "").strip().upper().replace("-", "_").replace(" ", "_")
    return {
        "ICMP": "ICMP_PING",
        "PING": "ICMP_PING",
        "TCP": "TCP_CONNECT",
        "HTTP": "HTTP_GET",
        "HTTPS": "HTTPS_GET",
        "DNS": "DNS_RESOLVE",
    }.get(normalized, normalized)


def _validate_probe_purpose(purpose: Any, probe_type: Any) -> tuple[str, str]:
    normalized_purpose = str(purpose or "availability").strip().lower()
    if normalized_purpose not in _PROBE_PURPOSES:
        raise ValueError("purpose must be availability, quality or application")
    protocol = _canonical_probe_protocol(probe_type)
    if protocol not in _PURPOSE_PROTOCOLS[normalized_purpose]:
        allowed = ", ".join(sorted(_PURPOSE_PROTOCOLS[normalized_purpose]))
        raise ValueError(f"purpose {normalized_purpose} is incompatible with target protocol {protocol or 'unknown'}; allowed protocols: {allowed}")
    return normalized_purpose, protocol


def _sample_table() -> str:
    return "wan_link_samples_1m_partitioned" if _USE_PG else "wan_link_samples_1m"


def _now() -> str:
    # Correlation recomputation can run more than once in the same second.
    # Retaining microseconds lets the recovery pass distinguish an event
    # refreshed by the current run from one left over from the prior run.
    return datetime.now(timezone.utc).isoformat()


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _actor_site_ids(actor: dict[str, Any]) -> tuple[str, ...] | None:
    if "site_ids" in actor:
        raw = actor.get("site_ids")
    elif "allowed_site_ids" in actor:
        raw = actor.get("allowed_site_ids")
    else:
        return None
    if raw is None:
        return ()
    return tuple(str(value).strip() for value in raw if str(value).strip())


def upsert_probe_binding(payload: dict[str, Any], actor: dict[str, Any], binding_id: str | None = None) -> dict[str, Any]:
    link_id, target_id = str(payload.get("link_id") or "").strip(), str(payload.get("target_id") or "").strip()
    if not link_id or not target_id:
        raise ValueError("link_id and target_id are required")
    conn = get_db_connection()
    try:
        link_row = conn.execute("SELECT id, tenant_id, site_id FROM wan_links WHERE id = ?", (link_id,)).fetchone()
        link = dict(link_row) if link_row else None
        actor_tenant = str(actor.get("tenant_id") or "").strip()
        actor_site_ids = _actor_site_ids(actor)
        if actor_site_ids == ():
            raise ValueError("No authorized WAN resource sites")
        existing_row = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ? FOR UPDATE", (binding_id,)).fetchone() if binding_id else None
        if binding_id and not existing_row:
            raise ValueError("Probe binding does not exist")
        existing = dict(existing_row) if existing_row else {}
        if binding_id and str(existing.get("link_id") or "") != link_id:
            raise ValueError("Probe binding link_id cannot be changed")
        if binding_id:
            old_link = conn.execute("SELECT tenant_id, site_id FROM wan_links WHERE id = ?", (existing.get("link_id"),)).fetchone()
            old_target = conn.execute("SELECT tenant_id FROM outbound_probe_targets WHERE id = ?", (existing.get("target_id"),)).fetchone()
            if actor_tenant and (not old_link or str(old_link[0] or "tenant-default") != actor_tenant):
                raise ValueError("Existing probe binding belongs to another tenant")
            if actor_tenant and (not old_target or str(old_target[0] or "tenant-default") != actor_tenant):
                raise ValueError("Existing probe target belongs to another tenant")
            if actor_site_ids is not None and (not old_link or str(old_link[1] or "") not in actor_site_ids):
                raise ValueError("Existing probe binding is outside the allowed resource scope")
        if not link:
            raise ValueError("WAN link does not exist")
        if actor_tenant and str(link.get("tenant_id") or "tenant-default") != actor_tenant:
            raise ValueError("WAN link belongs to another tenant")
        if actor_site_ids is not None:
            if str(link.get("site_id") or "") not in actor_site_ids:
                raise ValueError("WAN link is outside the allowed resource scope")
        target = conn.execute("SELECT id, is_active, tenant_id, probe_type, host FROM outbound_probe_targets WHERE id = ?", (target_id,)).fetchone()
        if not target:
            raise ValueError("Probe target does not exist")
        if actor_tenant and str(target[2] or "tenant-default") != actor_tenant:
            raise ValueError("Probe target belongs to another tenant")
        if not bool(target[1]):
            raise ValueError("Probe target is disabled")
        purpose, protocol = _validate_probe_purpose(payload.get("purpose") or existing.get("purpose") or "availability", target[3])
        route_mode = str(payload.get("route_mode") or existing.get("route_mode") or "default").strip().lower()
        if route_mode not in {"default", "source_ip", "vrf"}:
            raise ValueError("route_mode must be default, source_ip or vrf")
        default_probe_scope = "application" if purpose == "application" else "access_segment"
        probe_scope = str(payload.get("probe_scope") or existing.get("probe_scope") or default_probe_scope).strip().lower()
        if probe_scope not in {"access_segment", "application"}:
            raise ValueError("probe_scope is unsupported until a service-path executor is configured")
        if (purpose == "application") != (probe_scope == "application"):
            raise ValueError("application probe purpose and probe_scope must be used together")
        endpoint_side = str(payload.get("endpoint_side") or existing.get("endpoint_side") or "A").strip().upper()
        if endpoint_side not in {"A", "Z"}:
            raise ValueError("endpoint_side must be A or Z")
        endpoint_row = conn.execute(
            """SELECT id, endpoint_type, tenant_id, site_id, device_id, interface_id, if_index,
                      binding_version, measurement_binding_version, measurement_scope, counter_orientation
                 FROM wan_link_endpoints WHERE link_id = ? AND side = ?""",
            (link_id, endpoint_side),
        ).fetchone()
        endpoint = dict(endpoint_row) if endpoint_row else None
        if not endpoint:
            raise ValueError("Selected endpoint does not exist")
        if str(endpoint.get("tenant_id") or "tenant-default") != str(link.get("tenant_id") or "tenant-default"):
            raise ValueError("Selected endpoint belongs to another tenant")
        if str(endpoint.get("endpoint_type") or "") != "managed":
            raise ValueError("Probe source endpoint must be a managed device interface")
        if not str(endpoint.get("device_id") or "").strip() or not str(endpoint.get("interface_id") or "").strip():
            raise ValueError("Probe source endpoint must identify a managed device interface")
        executor_type = str(payload.get("executor_type") or existing.get("executor_type") or "platform").strip().lower()
        if executor_type != "platform":
            raise ValueError("Selected probe executor is not implemented")
        executor_selector = str(payload.get("executor_id") or existing.get("executor_id") or "platform-server")
        executor_row = conn.execute(
            """SELECT id, node_name, node_type, enabled, last_seen_at,
                      capabilities_json, registry_version
                 FROM outbound_probe_nodes
                WHERE (id = ? OR node_name = ?) AND enabled IS TRUE
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END
                LIMIT 1""",
            (executor_selector, executor_selector, executor_selector),
        ).fetchone()
        executor = dict(executor_row) if executor_row else {}
        if not executor or str(executor.get("node_type") or "") != "platform-server":
            raise ValueError("Selected platform probe executor is unavailable")
        executor_seen_at = _parse(executor.get("last_seen_at"))
        executor_age = (datetime.now(timezone.utc) - executor_seen_at).total_seconds() if executor_seen_at else None
        if executor_age is None or not 0 <= executor_age <= 180:
            raise ValueError("Selected platform probe executor is offline or has a stale heartbeat")
        executor_capabilities = _json_object(executor.get("capabilities_json"))
        allowed_probe_types = {
            _canonical_probe_protocol(value)
            for value in executor_capabilities.get("probe_types", [])
            if value
        }
        if protocol not in allowed_probe_types:
            raise ValueError("Selected platform probe executor does not support this target protocol")
        allowed_route_modes = {str(value).strip().lower() for value in executor_capabilities.get("route_modes", []) if value}
        if route_mode != "vrf" and route_mode not in allowed_route_modes:
            raise ValueError("Selected platform probe executor does not support this route mode")
        executor_id = str(executor.get("id") or "")
        from services.wan_circuit_service import _validate_endpoint

        _validate_endpoint(
            conn,
            endpoint,
            side=endpoint_side,
            tenant_id=str(link.get("tenant_id") or "tenant-default"),
        )
        source_interface_value = payload.get("source_interface_id")
        source_interface_id = str(
            (existing.get("source_interface_id") or "") if source_interface_value is None else (source_interface_value or "")
        ).strip()
        if source_interface_id and source_interface_id != str(endpoint.get("interface_id") or ""):
            raise ValueError("source_interface_id must match the selected managed endpoint")
        vrf_value = payload.get("vrf_name")
        vrf_name = str((existing.get("vrf_name") or "") if vrf_value is None else (vrf_value or "")).strip()
        if route_mode == "vrf":
            from services.wan_vrf import validate_vrf_probe

            validate_vrf_probe(str(link.get("tenant_id") or "tenant-default"), vrf_name, protocol, str(target[4] or ""))
        else:
            vrf_name = ""
        source_ip_value = payload.get("source_ip")
        source_ip = str((existing.get("source_ip") or "") if source_ip_value is None else (source_ip_value or "")).strip()
        if route_mode == "source_ip":
            try:
                ipaddress.ip_address(source_ip)
            except ValueError as exc:
                raise ValueError("source_ip must be a valid IP address when route_mode is source_ip") from exc
            if protocol == "DNS_RESOLVE":
                try:
                    ipaddress.ip_address(str(target[4] or "").strip())
                except ValueError as exc:
                    raise ValueError("source-IP binding is unsupported for hostname DNS targets") from exc
        else:
            source_ip = ""
        item_id = binding_id or str(payload.get("id") or f"wan-binding-{uuid.uuid4().hex}")
        now = _now()
        before_row = existing_row or conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ?", (item_id,)).fetchone()
        if before_row and not existing:
            existing = dict(before_row)
        priority_value = payload.get("priority")
        priority = max(1, min(10000, int(existing.get("priority") or 100) if priority_value is None else int(priority_value)))
        enabled_value = payload.get("enabled")
        enabled = bool(existing.get("enabled", True) if enabled_value is None else enabled_value)
        values = {
            "link_id": link_id,
            "target_id": target_id,
            "purpose": purpose,
            "route_mode": route_mode,
            "source_ip": source_ip,
            "priority": priority,
            "enabled": enabled,
            "probe_scope": probe_scope,
            "endpoint_side": endpoint_side,
            "executor_type": executor_type,
            "executor_id": executor_id,
            "endpoint_id": str(endpoint.get("id") or ""),
            "endpoint_version": int(endpoint.get("binding_version") or 1),
            "measurement_binding_version": int(endpoint.get("measurement_binding_version") or 1),
            "source_interface_id": source_interface_id,
            "vrf_name": vrf_name,
        }
        configuration_fields = tuple(values)
        config_changed = before_row is None or any(existing.get(key) != values[key] for key in configuration_fields)
        current_version = int(existing.get("binding_configuration_version") or 1)
        expected_version = payload.get("expected_version")
        if binding_id and expected_version in (None, ""):
            raise ValueError("expected_version_required")
        if expected_version not in (None, "") and int(expected_version) != current_version:
            raise ValueError("binding_version_conflict")
        version = current_version + 1 if before_row and config_changed else current_version
        if not before_row:
            version = 1
        if config_changed:
            route_evidence = {
                "mode": route_mode,
                "purpose": purpose,
                "probe_scope": probe_scope,
                "endpoint_side": endpoint_side,
                "endpoint_id": endpoint["id"],
                "endpoint_version": int(endpoint.get("binding_version") or 1),
                "measurement_binding_version": int(endpoint.get("measurement_binding_version") or 1),
                "binding_configuration_version": version,
                "executor_type": executor_type,
                "executor_id": executor_id,
                "protocol": protocol,
                "source_ip_configured": bool(source_ip),
                "evidence_status": "source_ip_configured_unverified" if route_mode == "source_ip" else "insufficient_default_route",
            }
        else:
            route_evidence = _json_object(existing.get("route_evidence_json"))
        if before_row:
            conn.execute(
                """UPDATE wan_probe_bindings
                      SET link_id = ?, target_id = ?, purpose = ?, route_mode = ?, source_ip = ?,
                          priority = ?, enabled = ?, probe_scope = ?, endpoint_side = ?,
                          executor_type = ?, executor_id = ?, endpoint_id = ?, endpoint_version = ?,
                          measurement_binding_version = ?, source_interface_id = ?, vrf_name = ?,
                          binding_configuration_version = ?, evidence_updated_at = CASE WHEN ? THEN NULL ELSE evidence_updated_at END,
                          route_evidence_json = ?::jsonb,
                          updated_at = CASE WHEN ? THEN ? ELSE updated_at END,
                          updated_by = ?
                    WHERE id = ?""",
                (
                    *[values[key] for key in configuration_fields], version, config_changed,
                    json.dumps(route_evidence), config_changed, now,
                    str(actor.get("username") or actor.get("id") or ""), item_id,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO wan_probe_bindings (
                       id, link_id, target_id, purpose, route_mode, source_ip, priority, enabled,
                       created_by, created_at, updated_at, route_evidence_json, updated_by,
                       probe_scope, endpoint_side, executor_type, executor_id, endpoint_id,
                       endpoint_version, measurement_binding_version, source_interface_id,
                       vrf_name, binding_configuration_version
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item_id, values["link_id"], values["target_id"], values["purpose"],
                    values["route_mode"], values["source_ip"], values["priority"], values["enabled"],
                    str(actor.get("username") or actor.get("id") or ""), now, now,
                    json.dumps(route_evidence), str(actor.get("username") or actor.get("id") or ""),
                    values["probe_scope"], values["endpoint_side"], values["executor_type"],
                    values["executor_id"], values["endpoint_id"], values["endpoint_version"],
                    values["measurement_binding_version"], values["source_interface_id"],
                    values["vrf_name"],
                    version,
                ),
            )
        after_row = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ?", (item_id,)).fetchone()
        conn.execute("INSERT INTO wan_probe_binding_audit (id, binding_id, action, actor_id, actor_name, before_json, after_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (f"wan-binding-audit-{uuid.uuid4().hex}", item_id, "update" if before_row else "create", str(actor.get("id") or ""), str(actor.get("username") or ""), json.dumps(dict(before_row) if before_row else {}, default=str), json.dumps(dict(after_row) if after_row else {}, default=str), now))
        affected_links = {str(values["link_id"])}
        if before_row:
            affected_links.add(str(before_row["link_id"]))
        for affected_link_id in affected_links:
            conn.execute(
                """UPDATE wan_link_current_status
                      SET application_status = 'unknown', updated_at = ?
                    WHERE link_id = ?""",
                (now, affected_link_id),
            )
        conn.commit()
        return dict(after_row)
    finally:
        conn.close()


def list_probe_bindings(
    link_id: str = "",
    target_id: str = "",
    *,
    binding_id: str = "",
    tenant_id: str = "",
    site_ids: tuple[str, ...] | None = None,
    purpose: str = "",
) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        if site_ids is not None and len(site_ids) == 0:
            return []
        clauses, params = [], []
        if link_id:
            clauses.append("b.link_id = ?")
            params.append(link_id)
        if binding_id:
            clauses.append("b.id = ?")
            params.append(binding_id)
        if target_id:
            clauses.append("b.target_id = ?")
            params.append(target_id)
        if purpose:
            normalized_purpose = str(purpose).strip().lower()
            if normalized_purpose not in _PROBE_PURPOSES:
                raise ValueError("purpose must be availability, quality or application")
            clauses.append("b.purpose = ?")
            params.append(normalized_purpose)
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized:
                return []
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized) + ")")
            params.extend(normalized)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        result = []
        for row in conn.execute(f"""SELECT b.*, l.link_name, l.site_name, t.target_name, t.host, t.probe_type FROM wan_probe_bindings b JOIN wan_links l ON l.id = b.link_id JOIN outbound_probe_targets t ON t.id = b.target_id AND COALESCE(NULLIF(t.tenant_id, ''), 'tenant-default') = COALESCE(NULLIF(l.tenant_id, ''), 'tenant-default') {where} ORDER BY l.site_name, l.link_name, b.priority""", tuple(params)).fetchall():
            item = dict(row)
            item["route_evidence"] = _json_object(item.pop("route_evidence_json", None))
            result.append(item)
        return result
    finally:
        conn.close()


def list_probe_capabilities(
    link_id: str,
    *,
    tenant_id: str = "",
    site_ids: tuple[str, ...] | None = None,
) -> dict[str, Any] | None:
    """Describe registered probe capabilities without claiming route proof."""
    conn = get_db_connection()
    try:
        link_row = conn.execute(
            "SELECT id, tenant_id, site_id FROM wan_links WHERE id = ?",
            (link_id,),
        ).fetchone()
        if not link_row:
            return None
        link = dict(link_row)
        link_tenant = str(link.get("tenant_id") or "tenant-default")
        if tenant_id and link_tenant != tenant_id:
            return None
        if site_ids is not None and str(link.get("site_id") or "") not in {str(value) for value in site_ids}:
            return None

        executor_row = conn.execute(
            """SELECT id, node_name, node_type, enabled, last_seen_at,
                      capabilities_json, registry_version
                 FROM outbound_probe_nodes
                WHERE node_name = 'platform-server'
                LIMIT 1"""
        ).fetchone()
        executor = dict(executor_row) if executor_row else {}
        capabilities = _json_object(executor.get("capabilities_json"))
        last_seen = _parse(executor.get("last_seen_at"))
        heartbeat_limit = timedelta(seconds=180)
        heartbeat_age = (datetime.now(timezone.utc) - last_seen).total_seconds() if last_seen else None
        online = bool(
            executor
            and executor.get("enabled")
            and heartbeat_age is not None
            and 0 <= heartbeat_age <= heartbeat_limit.total_seconds()
        )
        allowed_routes = {str(value).lower() for value in capabilities.get("route_modes", []) if value}
        from services.wan_vrf import allowed_vrfs

        vrfs = sorted(allowed_vrfs(link_tenant)) if online else []
        route_modes = []
        for mode, supported_reason in (
            ("default", ""),
            ("source_ip", "Source address binding does not verify the selected WAN path"),
            ("source_interface", "The platform executor has no source-interface adapter"),
            ("vrf", "VRF ICMP requires a Linux VRF assigned to this tenant and a literal target IP"),
        ):
            supported = bool(vrfs) if mode == "vrf" else mode in allowed_routes and mode in {"default", "source_ip"}
            route_modes.append({
                "mode": mode,
                "supported": supported,
                "reason": "" if supported else supported_reason or "The executor does not support this route mode",
            })
        endpoints = [dict(row) for row in conn.execute(
            """SELECT e.id, e.side, e.endpoint_type, e.tenant_id, e.device_id, e.interface_id,
                      e.if_index, e.site_id, e.endpoint_name, e.binding_version, e.measurement_binding_version,
                      d.id AS cmdb_device_id, d.tenant_id AS cmdb_device_tenant_id,
                      d.site_id AS cmdb_device_site_id_raw, d.site AS cmdb_device_site_name,
                      es.id AS cmdb_endpoint_site_id,
                      es.tenant_id AS cmdb_endpoint_site_tenant_id,
                      i.id AS cmdb_interface_id, i.device_id AS cmdb_interface_device_id,
                      i.if_index AS cmdb_if_index
                 FROM wan_link_endpoints e
                 LEFT JOIN devices d ON d.id = e.device_id
                 LEFT JOIN sites es ON es.id = e.site_id
                 LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id
                WHERE e.link_id = ? AND e.tenant_id = ?
                ORDER BY e.side""",
            (link_id, link_tenant),
        ).fetchall()]
        from services.wan_circuit_service import _site_for_device

        for endpoint_option in endpoints:
            expected_index = endpoint_option.get("if_index")
            cmdb_index = endpoint_option.get("cmdb_if_index")
            try:
                index_matches = int(expected_index) > 0 and int(expected_index) == int(cmdb_index)
            except (TypeError, ValueError):
                index_matches = False
            try:
                cmdb_device_site = _site_for_device(
                    conn,
                    {
                        "id": endpoint_option.get("cmdb_device_id"),
                        "tenant_id": endpoint_option.get("cmdb_device_tenant_id"),
                        "site_id": endpoint_option.get("cmdb_device_site_id_raw"),
                        "site": endpoint_option.get("cmdb_device_site_name"),
                    },
                ) if endpoint_option.get("cmdb_device_id") else None
                device_site_valid = bool(endpoint_option.get("cmdb_device_id"))
            except ValueError:
                cmdb_device_site = None
                device_site_valid = False
            endpoint_option["cmdb_device_site_id"] = str((cmdb_device_site or {}).get("id") or "")
            endpoint_option["binding_valid"] = bool(
                endpoint_option.get("endpoint_type") == "managed"
                and str(endpoint_option.get("device_id") or "")
                and str(endpoint_option.get("interface_id") or "")
                and str(endpoint_option.get("tenant_id") or "tenant-default") == link_tenant
                and str(endpoint_option.get("cmdb_device_id") or "") == str(endpoint_option.get("device_id") or "")
                and str(endpoint_option.get("cmdb_device_tenant_id") or "tenant-default") == link_tenant
                and device_site_valid
                and (not endpoint_option.get("site_id") or not endpoint_option.get("cmdb_device_site_id") or str(endpoint_option.get("site_id")) == endpoint_option.get("cmdb_device_site_id"))
                and (not endpoint_option.get("site_id") or str(endpoint_option.get("cmdb_endpoint_site_id") or "") == str(endpoint_option.get("site_id") or ""))
                and (not endpoint_option.get("site_id") or str(endpoint_option.get("cmdb_endpoint_site_tenant_id") or "tenant-default") == link_tenant)
                and (not endpoint_option.get("cmdb_device_site_id") or not endpoint_option.get("site_id") or str(endpoint_option.get("cmdb_device_site_id")) == str(endpoint_option.get("site_id")))
                and str(endpoint_option.get("cmdb_interface_id") or "") == str(endpoint_option.get("interface_id") or "")
                and str(endpoint_option.get("cmdb_interface_device_id") or "") == str(endpoint_option.get("device_id") or "")
                and index_matches
            )
        has_managed_endpoint = any(
            row.get("binding_valid")
            for row in endpoints
        )
        available_probe_types = {str(value).upper() for value in capabilities.get("probe_types", []) if value}
        access_segment_supported = bool(
            executor and has_managed_endpoint
            and {"ICMP_PING", "TCP_CONNECT"}.intersection(available_probe_types)
        )
        has_application_probe = bool({"HTTP_GET", "HTTPS_GET", "DNS_RESOLVE"}.intersection(available_probe_types))
        application_supported = bool(executor and has_managed_endpoint and has_application_probe)
        probe_scopes = [
            {
                "scope": "access_segment",
                "supported": access_segment_supported,
                "reason": "" if access_segment_supported else "A managed circuit endpoint and an ICMP/TCP executor are required",
            },
            {
                "scope": "end_to_end_service",
                "supported": False,
                "reason": "Logical WAN service path execution is not configured",
            },
            {
                "scope": "application",
                "supported": application_supported,
                "reason": "Application results remain separate from circuit availability SLA"
                if application_supported
                else "A managed circuit endpoint and an HTTP/DNS executor are required",
            },
        ]
        path_verification = bool(capabilities.get("path_verification"))
        path_reason = "" if path_verification else "No trusted route-observation adapter is registered"
        return {
            "link_id": link_id,
            "executors": [{
                "id": str(executor.get("id") or ""),
                "type": "platform",
                "label": str(executor.get("node_name") or "Platform probe service"),
                "online": online,
                "status": "available" if online else "offline",
                "registry_version": str(executor.get("registry_version") or ""),
                "supports_path_verification": path_verification,
                "path_verification_reason": path_reason,
                "route_modes": route_modes,
                "vrf_names": vrfs,
                "probe_scopes": probe_scopes,
                "reason": "" if online else "Platform probe executor is offline or has no fresh heartbeat",
                "probe_types": sorted(str(value) for value in capabilities.get("probe_types", []) if value),
            }],
            "probe_scopes": probe_scopes,
            "executor_types": [
                {"type": "platform", "supported": bool(executor), "reason": "" if executor else "Platform executor is not registered"},
                {"type": "device_native", "supported": False, "reason": "No device-native adapter is configured"},
                {"type": "agent", "supported": False, "reason": "No distributed agent adapter is configured"},
            ],
            "endpoints": endpoints,
        }
    finally:
        conn.close()


def _latest_target_results(conn, target_ids: list[str], cutoff: str) -> list[dict[str, Any]]:
    if not target_ids:
        return []
    placeholders = ",".join("?" for _ in target_ids)
    rows = conn.execute(f"SELECT r.* FROM outbound_probe_results r JOIN (SELECT target_id, MAX(sampled_at) AS latest FROM outbound_probe_results WHERE target_id IN ({placeholders}) AND sampled_at >= ? GROUP BY target_id) x ON x.target_id = r.target_id AND x.latest = r.sampled_at", tuple(target_ids + [cutoff])).fetchall()
    return [dict(row) for row in rows]


def delete_probe_binding(binding_id: str, actor: dict[str, Any]) -> bool:
    conn = get_db_connection()
    try:
        before = conn.execute("SELECT * FROM wan_probe_bindings WHERE id = ?", (binding_id,)).fetchone()
        if not before:
            return False
        actor_tenant = str(actor.get("tenant_id") or "").strip()
        if actor_tenant:
            link_tenant = conn.execute("SELECT tenant_id FROM wan_links WHERE id = ?", (before["link_id"],)).fetchone()
            if not link_tenant or str(link_tenant[0] or "tenant-default") != actor_tenant:
                raise ValueError("Probe binding belongs to another tenant")
        actor_site_ids = _actor_site_ids(actor)
        if actor_site_ids == ():
            raise ValueError("No authorized WAN resource sites")
        if actor_site_ids is not None:
            link_site = conn.execute("SELECT site_id FROM wan_links WHERE id = ?", (before["link_id"],)).fetchone()
            if not link_site or str(link_site[0] or "") not in actor_site_ids:
                raise ValueError("Probe binding is outside the allowed resource scope")
        now = _now()
        conn.execute("DELETE FROM wan_probe_bindings WHERE id = ?", (binding_id,))
        conn.execute("INSERT INTO wan_probe_binding_audit (id, binding_id, action, actor_id, actor_name, before_json, after_json, created_at) VALUES (?, ?, 'delete', ?, ?, ?, '{}', ?)", (f"wan-binding-audit-{uuid.uuid4().hex}", binding_id, str(actor.get("id") or ""), str(actor.get("username") or ""), json.dumps(dict(before), default=str), now))
        conn.execute(
            """UPDATE wan_link_current_status
                  SET application_status = 'unknown', updated_at = ?
                WHERE link_id = ?""",
            (now, str(before["link_id"])),
        )
        conn.commit()
        return True
    finally:
        conn.close()


def _open_or_update_correlation(conn, *, group: str, code: str, title: str, summary: str, severity: str, confidence: float, scope: dict[str, Any], evidence: list[dict[str, Any]]) -> None:
    now = _now()
    row = conn.execute("SELECT * FROM wan_correlation_events WHERE correlation_group = ? AND root_cause_code = ? AND status IN ('open', 'acknowledged')", (group, code)).fetchone()
    event_id = str(row["id"]) if row else f"wan-correlation-{uuid.uuid4().hex}"
    if row:
        conn.execute("UPDATE wan_correlation_events SET severity = ?, confidence = ?, summary = ?, scope_json = ?, last_seen_at = ?, updated_at = ? WHERE id = ?", (severity, confidence, summary, json.dumps(scope, default=str), now, now, event_id))
    else:
        conn.execute("INSERT INTO wan_correlation_events (id, correlation_group, root_cause_code, severity, status, confidence, title, summary, scope_json, rule_version, starts_at, last_seen_at, created_at, updated_at) VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)", (event_id, group, code, severity, confidence, title, summary, json.dumps(scope, default=str), RULE_VERSION, now, now, now, now))
    for item in evidence:
        conn.execute("INSERT INTO wan_correlation_evidence (id, event_id, source_type, source_id, observed_at, metric, metric_value, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (f"wan-evidence-{uuid.uuid4().hex}", event_id, item.get("source_type", "unknown"), str(item.get("source_id") or ""), item.get("observed_at") or now, str(item.get("metric") or ""), item.get("metric_value"), json.dumps(item.get("details") or {}, default=str), now))


def recompute_wan_correlations() -> dict[str, Any]:
    conn = get_db_connection()
    try:
        run_started = _now()
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        links = [dict(row) for row in conn.execute("SELECT * FROM wan_links WHERE enabled = TRUE").fetchall()]
        created = 0
        for link in links:
            current = dict(conn.execute("SELECT * FROM wan_link_current_status WHERE link_id = ?", (link["id"],)).fetchone() or {})
            latest_sample = dict(conn.execute(f"SELECT * FROM {_sample_table()} WHERE link_id = ? ORDER BY sampled_at DESC LIMIT 1", (link["id"],)).fetchone() or {})
            bindings = [dict(row) for row in conn.execute("SELECT * FROM wan_probe_bindings WHERE link_id = ? AND enabled = TRUE AND purpose = 'availability'", (link["id"],)).fetchall()]
            target_results = _latest_target_results(conn, [str(item["target_id"]) for item in bindings], cutoff)
            failed = [item for item in target_results if item.get("success") is False]
            successful = [item for item in target_results if bool(item.get("success"))]
            scope = {"link_id": link["id"], "site_id": link.get("site_id"), "target_ids": [item["target_id"] for item in bindings]}
            scope["route_evidence"] = [_json_object(item.get("route_evidence_json")) for item in bindings]
            if current.get("collection_status") in {"timeout", "auth_failed", "device_unreachable", "failed", "interface_not_found", "not_configured"} or current.get("health_status") == "unavailable":
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="egress_device_fault", title="出口设备采集异常", summary="出口设备或 SNMP 采集失败，链路数据不可作为正常流量证据。", severity="critical", confidence=0.95, scope=scope, evidence=[{"source_type": "wan_current_status", "source_id": link["id"], "metric": "collection_status", "metric_value": None, "details": current}])
                created += 1
            elif current.get("oper_status") == "down":
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="egress_interface_fault", title="出口接口 Down", summary="采集成功且出口接口为 Down；探测失败作为同时间窗的增强证据保留。", severity="critical", confidence=0.9, scope={**scope, "failed_target_ids": [item.get("target_id") for item in failed]}, evidence=[{"source_type": "wan_current_status", "source_id": link["id"], "metric": "oper_status", "details": current}, *[{"source_type": "probe_result", "source_id": item.get("id"), "metric": "success", "details": item} for item in failed]])
                created += 1
            elif any(str(item.get("probe_type") or "").upper() in {"DNS", "DNS_RESOLVE"} and str(item.get("error_type") or "").lower() in {"dns", "dns_error", "resolution_failed", "dns_failed", "dns_error"} for item in failed):
                dns_failed = [item for item in failed if str(item.get("probe_type") or "").upper() in {"DNS", "DNS_RESOLVE"}]
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="dns_anomaly", title="DNS 探测异常", summary="DNS 目标解析失败，但该结论仅适用于 DNS 探测证据。", severity="major", confidence=0.84, scope={**scope, "failed_target_ids": [item["target_id"] for item in dns_failed]}, evidence=[{"source_type": "probe_result", "source_id": item.get("id"), "metric": "dns", "details": item} for item in dns_failed])
                created += 1
            elif failed and successful:
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="single_target_anomaly", title="单目标探测异常", summary="仅部分探测目标失败，暂不归因于出口链路。", severity="warning", confidence=0.88, scope={**scope, "failed_target_ids": [item["target_id"] for item in failed]}, evidence=[{"source_type": "probe_result", "source_id": item.get("id"), "metric": "success", "details": item} for item in failed])
                created += 1
            elif bindings and {item["target_id"] for item in failed} == {item["target_id"] for item in bindings}:
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="egress_probe_failure", title="出口探测整体失败", summary="所有已绑定目标在同一窗口失败，结合链路状态继续判断设备、接口或路径故障。", severity="major", confidence=0.75, scope=scope, evidence=[{"source_type": "probe_result", "source_id": item.get("id"), "metric": "success", "details": item} for item in failed])
                created += 1
            util = max(float(current.get("download_util_pct") or 0), float(current.get("upload_util_pct") or 0))
            discard = sum(float(latest_sample.get(key) or 0) for key in ("in_discard_delta", "out_discard_delta"))
            high_latency = [item for item in successful if item.get("latency_ms") is not None and float(item.get("latency_ms") or 0) > 200]
            latency_consistent = len(high_latency) >= max(1, math.ceil(len(successful) / 2)) if successful else False
            if util >= 85 and (discard > 0 or latency_consistent):
                _open_or_update_correlation(conn, group=f"link:{link['id']}", code="egress_congestion", title="出口链路拥塞候选", summary="高利用率同时伴随丢弃或多个探测目标时延异常，标记为拥塞候选。", severity="major", confidence=0.8, scope={**scope, "utilization_pct": util, "discard_delta": discard, "high_latency_target_ids": [item.get("target_id") for item in high_latency]}, evidence=[{"source_type": "wan_current_status", "source_id": link["id"], "metric": "utilization_pct", "metric_value": util, "details": {**current, "latest_sample": latest_sample}}, *[{"source_type": "probe_result", "source_id": item.get("id"), "metric": "latency_ms", "metric_value": item.get("latency_ms"), "details": item} for item in high_latency]])
                created += 1
            current_dt = _parse(current.get("sampled_at")) or datetime.now(timezone.utc)
            baseline = conn.execute("SELECT * FROM wan_baselines WHERE link_id = ? AND weekday = ? AND hour = ? AND direction = 'download' AND window_days = 30", (link["id"], current_dt.weekday(), current_dt.hour)).fetchone()
            if baseline and current.get("download_bps") is not None:
                current_bps = float(current.get("download_bps") or 0)
                baseline_p95 = float(baseline["p95_bps"] or 0)
                baseline_median = float(baseline["median_bps"] or 0)
                if baseline_p95 > 0 and current_bps > baseline_p95 * 1.3:
                    _open_or_update_correlation(conn, group=f"link:{link['id']}", code="traffic_spike", title="流量突增", summary="当前流量超过同星期/小时历史 P95，需结合业务变更判断。", severity="warning", confidence=0.72, scope={**scope, "current_bps": current_bps, "baseline_p95_bps": baseline_p95}, evidence=[{"source_type": "wan_current_status", "source_id": link["id"], "metric": "download_bps", "metric_value": current_bps, "details": {"baseline_p95_bps": baseline_p95}}])
                    created += 1
                elif baseline_median > 0 and current_bps < baseline_median * 0.3:
                    _open_or_update_correlation(conn, group=f"link:{link['id']}", code="traffic_drop", title="流量突降候选", summary="当前流量显著低于同星期/小时历史中位数，已排除明显采集失败后再处理。", severity="warning", confidence=0.68, scope={**scope, "current_bps": current_bps, "baseline_median_bps": baseline_median}, evidence=[{"source_type": "wan_current_status", "source_id": link["id"], "metric": "download_bps", "metric_value": current_bps, "details": {"baseline_median_bps": baseline_median}}])
                    created += 1
        groups = [dict(row) for row in conn.execute("SELECT * FROM wan_link_groups WHERE enabled = TRUE").fetchall()]
        for group in groups:
            members = [dict(row) for row in conn.execute("SELECT m.*, c.health_status, c.oper_status, c.sampled_at FROM wan_link_group_members m JOIN wan_link_current_status c ON c.link_id = m.link_id WHERE m.group_id = ?", (group["id"],)).fetchall()]
            primary = [item for item in members if item.get("role") == "primary"]
            backups = [item for item in members if item.get("role") == "backup"]
            if primary and backups and all(item.get("health_status") in {"unavailable", "critical", "unknown"} for item in primary) and any(item.get("health_status") == "healthy" for item in backups):
                _open_or_update_correlation(conn, group=f"group:{group['id']}", code="primary_backup_failover", title="主备链路切换候选", summary="主链路不可用且备用链路健康，结合流量和探测证据确认切换。", severity="major", confidence=0.78, scope={"group_id": group["id"], "primary_ids": [item["link_id"] for item in primary], "backup_ids": [item["link_id"] for item in backups]}, evidence=[{"source_type": "wan_current_status", "source_id": item["link_id"], "metric": "health_status", "details": item} for item in members])
                created += 1
        now = _now()
        # Every enabled link and link group is evaluated in this run.  An active
        # event not refreshed during the run therefore has a current recovery
        # fact and can be closed immediately; the older cutoff remains useful
        # for events created by a failed/interrupted previous run.
        conn.execute("UPDATE wan_correlation_events SET status = 'resolved', resolved_at = ?, updated_at = ? WHERE status IN ('open', 'acknowledged') AND last_seen_at < ?", (now, now, run_started))
        conn.commit()
        return {"links": len(links), "evaluated": created, "rule_version": RULE_VERSION}
    finally:
        conn.close()


def calculate_wan_baselines(window_days: int = 30) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, min(window_days, 90)))).isoformat()
        rows = [dict(row) for row in conn.execute("SELECT link_id, bucket_start AS sampled_at, avg_download_bps AS download_bps, avg_upload_bps AS upload_bps, avg_download_util_pct AS download_util_pct, avg_upload_util_pct AS upload_util_pct FROM wan_link_samples_1h WHERE bucket_start >= ? AND coverage_pct >= 80", (cutoff,)).fetchall()]
        if not rows:
            rows = [dict(row) for row in conn.execute(f"SELECT link_id, sampled_at, download_bps, upload_bps, download_util_pct, upload_util_pct FROM {_sample_table()} WHERE sampled_at >= ? AND collection_status = 'success'", (cutoff,)).fetchall()]
        grouped: dict[tuple[str, str, int, int], list[float]] = {}
        util_grouped: dict[tuple[str, str, int, int], list[float]] = {}
        for row in rows:
            dt = _parse(row.get("sampled_at"))
            if not dt:
                continue
            for direction in ("download", "upload"):
                value = row.get(f"{direction}_bps")
                if value is not None:
                    grouped.setdefault((str(row["link_id"]), direction, dt.weekday(), dt.hour), []).append(float(value))
                util_value = row.get(f"{direction}_util_pct")
                if util_value is not None:
                    util_grouped.setdefault((str(row["link_id"]), direction, dt.weekday(), dt.hour), []).append(float(util_value))
        now = _now()
        for (link_id, direction, weekday, hour), values in grouped.items():
            median = statistics.median(values)
            p95 = sorted(values)[min(len(values) - 1, math.ceil(len(values) * 0.95) - 1)]
            stddev = statistics.pstdev(values) if len(values) > 1 else 0
            util_values = util_grouped.get((link_id, direction, weekday, hour), [])
            median_util = statistics.median(util_values) if util_values else None
            p95_util = sorted(util_values)[min(len(util_values) - 1, math.ceil(len(util_values) * 0.95) - 1)] if util_values else None
            conn.execute("""INSERT INTO wan_baselines (id, link_id, direction, weekday, hour, sample_count, median_bps, p95_bps, stddev_bps, median_util_pct, p95_util_pct, window_days, status, calculated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?) ON CONFLICT(link_id, direction, weekday, hour, window_days) DO UPDATE SET sample_count=excluded.sample_count, median_bps=excluded.median_bps, p95_bps=excluded.p95_bps, stddev_bps=excluded.stddev_bps, median_util_pct=excluded.median_util_pct, p95_util_pct=excluded.p95_util_pct, status='ready', calculated_at=excluded.calculated_at""", (f"wan-baseline-{uuid.uuid4().hex}", link_id, direction, weekday, hour, len(values), round(median), round(p95), round(stddev, 2), round(median_util, 3) if median_util is not None else None, round(p95_util, 3) if p95_util is not None else None, window_days, now))
        conn.commit()
        return {"window_days": window_days, "groups": len(grouped), "samples": len(rows)}
    finally:
        conn.close()


def build_capacity_recommendations() -> dict[str, Any]:
    conn = get_db_connection()
    try:
        end = datetime.now(timezone.utc)
        links = [dict(row) for row in conn.execute("SELECT * FROM wan_links WHERE enabled = TRUE").fetchall()]
        created = 0
        for window_days in (7, 30, 90):
            start = end - timedelta(days=window_days)
            for link in links:
                rows = [dict(row) for row in conn.execute("SELECT * FROM wan_link_samples_1h WHERE link_id = ? AND bucket_start >= ? AND bucket_start < ? AND coverage_pct >= 80", (link["id"], start.isoformat(), end.isoformat())).fetchall()]
                p95_values = [max(float(row.get("p95_download_util_pct") or 0), float(row.get("p95_upload_util_pct") or 0)) for row in rows]
                high70 = sum(1 for value in p95_values if value >= 70)
                high85 = sum(1 for value in p95_values if value >= 85)
                high95 = sum(1 for value in p95_values if value >= 95)
                coverage = min((float(row.get("coverage_pct") or 0) for row in rows), default=0)
                if len(rows) < max(24, window_days * 24 * 0.25) or coverage < 80:
                    status, recommendation, confidence = "observing", "样本不足或采集成功率不足，继续观察", 0.2
                elif high95 >= max(3, window_days // 10) and high85 >= max(6, window_days // 2):
                    status, recommendation, confidence = "review", "建议评估扩容或流量分流", min(0.95, 0.55 + high95 / 100)
                elif high85 >= max(6, window_days // 3):
                    status, recommendation, confidence = "review", "建议评估带宽使用优化", 0.65
                elif high70:
                    status, recommendation, confidence = "observing", "已达到关注阈值，建议持续观察", 0.55
                else:
                    status, recommendation, confidence = "observing", "当前证据不足以提出扩容建议", 0.6
                evidence = {"window_days": window_days, "rollup_hours": len(rows), "p95_utilization_pct": round(max(p95_values), 3) if p95_values else None, "high70_hours": high70, "high85_hours": high85, "high95_hours": high95, "coverage_min_pct": coverage, "error_total": sum(int(row.get("in_error_total") or 0) + int(row.get("out_error_total") or 0) for row in rows), "discard_total": sum(int(row.get("in_discard_total") or 0) + int(row.get("out_discard_total") or 0) for row in rows)}
                now = _now()
                conn.execute("DELETE FROM wan_capacity_recommendations WHERE link_id = ? AND period_start = ? AND period_end = ?", (link["id"], start.isoformat(), end.isoformat()))
                conn.execute("INSERT INTO wan_capacity_recommendations (id, link_id, status, recommendation, confidence, evidence_json, period_start, period_end, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (f"wan-capacity-{uuid.uuid4().hex}", link["id"], status, recommendation, confidence, json.dumps(evidence, ensure_ascii=False), start.isoformat(), end.isoformat(), now, now))
                created += 1
        conn.commit()
        return {"links": len(links), "windows": 3, "recommendations": created}
    finally:
        conn.close()


def list_wan_correlation_events(*, page: int = 1, page_size: int = 20, status: str = "", code: str = "", severity: str = "", site_id: str = "", provider: str = "", keyword: str = "", start_at: str = "", end_at: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        clauses, params = [], []
        if status:
            clauses.append("e.status = ?")
            params.append(status)
        if code:
            clauses.append("e.root_cause_code = ?")
            params.append(code)
        if severity:
            clauses.append("e.severity = ?")
            params.append(severity)
        if site_id:
            clauses.append("l.site_id = ?")
            params.append(site_id)
        if provider:
            clauses.append("l.provider = ?")
            params.append(provider)
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized:
                return {"items": [], "total": 0, "page": max(1, int(page)), "page_size": max(1, min(100, int(page_size))), "pages": 1}
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized) + ")")
            params.extend(normalized)
        if start_at:
            clauses.append("e.starts_at >= ?")
            params.append(start_at)
        if end_at:
            clauses.append("e.starts_at < ?")
            params.append(end_at)
        if keyword:
            clauses.append("(LOWER(e.title) LIKE LOWER(?) OR LOWER(e.summary) LIKE LOWER(?) OR LOWER(e.root_cause_code) LIKE LOWER(?) OR LOWER(COALESCE(l.link_name, '')) LIKE LOWER(?))")
            token = f"%{keyword}%"
            params.extend([token, token, token, token])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        join = "LEFT JOIN wan_links l ON l.id = CASE WHEN e.correlation_group LIKE 'link:%' THEN SUBSTR(e.correlation_group, 6) ELSE '' END"
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_correlation_events e {join} {where}", tuple(params)).fetchone()[0])
        rows = conn.execute(f"SELECT e.*, l.link_name, l.site_name, l.site_id, l.provider FROM wan_correlation_events e {join} {where} ORDER BY e.starts_at DESC LIMIT ? OFFSET ?", tuple(params + [page_size, (page - 1) * page_size])).fetchall()
        return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size, "pages": max(1, (total + page_size - 1) // page_size)}
    finally:
        conn.close()


def get_wan_correlation_event(event_id: str, *, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        if site_ids is not None and not tuple(str(value).strip() for value in site_ids if str(value).strip()):
            return None
        clauses = ["e.id = ?"]
        params: list[Any] = [event_id]
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized = tuple(str(value).strip() for value in site_ids if str(value).strip())
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized) + ")")
            params.extend(normalized)
        row = conn.execute(
            "SELECT e.* FROM wan_correlation_events e LEFT JOIN wan_links l ON l.id = CASE WHEN e.correlation_group LIKE 'link:%' THEN SUBSTR(e.correlation_group, 6) ELSE '' END WHERE " + " AND ".join(clauses),
            tuple(params),
        ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["scope"] = _json_object(item.pop("scope_json", "{}"))
        evidence = []
        for evidence_row in conn.execute("SELECT * FROM wan_correlation_evidence WHERE event_id = ? ORDER BY observed_at ASC", (event_id,)).fetchall():
            evidence_item = dict(evidence_row)
            evidence_item["details"] = _json_object(evidence_item.pop("details_json", "{}"))
            evidence.append(evidence_item)
        item["evidence"] = evidence
        return item
    finally:
        conn.close()


def list_wan_capacity_recommendations(link_id: str = "", *, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        if site_ids is not None and len(site_ids) == 0:
            return []
        clauses, params = [], []
        if link_id:
            clauses.append("r.link_id = ?")
            params.append(link_id)
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized = tuple(str(value).strip() for value in site_ids if str(value).strip())
            if not normalized:
                return []
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized) + ")")
            params.extend(normalized)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        rows = conn.execute(f"SELECT r.* FROM wan_capacity_recommendations r JOIN wan_links l ON l.id = r.link_id {where} ORDER BY r.period_end DESC", tuple(params)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            except (TypeError, ValueError):
                item["evidence"] = {}
            result.append(item)
        return result
    finally:
        conn.close()


def update_wan_capacity_recommendation(recommendation_id: str, status: str, actor: dict[str, Any], note: str = "") -> dict[str, Any] | None:
    if status not in {"observing", "review", "handled", "not_applicable"}:
        raise ValueError("Unsupported capacity recommendation status")
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM wan_capacity_recommendations WHERE id = ?", (recommendation_id,)).fetchone()
        if not row:
            return None
        actor_tenant = str(actor.get("tenant_id") or "").strip()
        actor_site_ids = _actor_site_ids(actor)
        if actor_site_ids == ():
            raise ValueError("No authorized WAN resource sites")
        link_scope = conn.execute("SELECT tenant_id, site_id FROM wan_links WHERE id = ?", (row["link_id"],)).fetchone()
        if not link_scope:
            return None
        if actor_tenant and str(link_scope[0] or "tenant-default") != actor_tenant:
            raise ValueError("Capacity recommendation belongs to another tenant")
        if actor_site_ids is not None and str(link_scope[1] or "") not in actor_site_ids:
            raise ValueError("Capacity recommendation is outside the allowed resource scope")
        evidence = _json_object(dict(row).get("evidence_json"))
        if note:
            evidence["review_note"] = note
        now = _now()
        conn.execute("UPDATE wan_capacity_recommendations SET status = ?, evidence_json = ?, reviewed_by = ?, reviewed_at = ?, updated_at = ? WHERE id = ?", (status, json.dumps(evidence, ensure_ascii=False), str(actor.get("username") or actor.get("id") or ""), now, now, recommendation_id))
        conn.commit()
        updated = conn.execute("SELECT * FROM wan_capacity_recommendations WHERE id = ?", (recommendation_id,)).fetchone()
        item = dict(updated) if updated else None
        if item:
            item["evidence"] = _json_object(item.pop("evidence_json", "{}"))
        return item
    finally:
        conn.close()


def get_wan_cockpit(*, tenant_id: str = "", site_ids: tuple[str, ...] | None = None) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        if site_ids is not None and len(site_ids) == 0:
            return {"summary": {"total": 0, "healthy": 0, "risky": 0, "active_alerts": 0}, "correlations": [], "recommendations": [], "active_events": [], "latest_capacity": []}
        normalized = tuple(str(value).strip() for value in (site_ids or ()) if str(value).strip())
        scope_clauses, scope_params = [], []
        if tenant_id:
            scope_clauses.append("l.tenant_id = ?")
            scope_params.append(tenant_id)
        if site_ids is not None:
            if not normalized:
                return {"summary": {"total": 0, "healthy": 0, "risky": 0, "active_alerts": 0}, "correlations": [], "recommendations": [], "active_events": [], "latest_capacity": []}
            scope_clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized) + ")")
            scope_params.extend(normalized)
        scope_where = " AND ".join(scope_clauses)
        summary = conn.execute("SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN c.health_status = 'healthy' THEN 1 ELSE 0 END), 0) AS healthy, COALESCE(SUM(CASE WHEN c.health_status IN ('critical', 'unavailable') THEN 1 ELSE 0 END), 0) AS risky, COALESCE(SUM(c.active_alert_count), 0) AS active_alerts FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id" + (" WHERE " + scope_where if scope_where else ""), tuple(scope_params)).fetchone()
        correlations = conn.execute("SELECT e.root_cause_code, COUNT(*) AS count FROM wan_correlation_events e LEFT JOIN wan_links l ON l.id = CASE WHEN e.correlation_group LIKE 'link:%' THEN SUBSTR(e.correlation_group, 6) ELSE '' END WHERE e.status IN ('open', 'acknowledged')" + (" AND " + scope_where if scope_where else "") + " GROUP BY e.root_cause_code ORDER BY count DESC", tuple(scope_params)).fetchall()
        recommendations = conn.execute("SELECT r.status, COUNT(*) AS count FROM wan_capacity_recommendations r JOIN wan_links l ON l.id = r.link_id" + (" WHERE " + scope_where if scope_where else "") + " GROUP BY r.status", tuple(scope_params)).fetchall()
        active = [dict(row) for row in conn.execute("SELECT e.id, e.correlation_group, e.root_cause_code, e.severity, e.status, e.confidence, e.title, e.summary, e.starts_at, e.last_seen_at, e.scope_json FROM wan_correlation_events e LEFT JOIN wan_links l ON l.id = CASE WHEN e.correlation_group LIKE 'link:%' THEN SUBSTR(e.correlation_group, 6) ELSE '' END WHERE e.status IN ('open', 'acknowledged')" + (" AND " + scope_where if scope_where else "") + " ORDER BY e.starts_at DESC LIMIT 20", tuple(scope_params)).fetchall()]
        for item in active:
            try:
                item["scope"] = json.loads(item.pop("scope_json") or "{}")
            except (TypeError, ValueError):
                item["scope"] = {}
        latest_capacity = [dict(row) for row in conn.execute("SELECT r.* FROM wan_capacity_recommendations r JOIN (SELECT r2.link_id, MAX(r2.period_end) AS latest FROM wan_capacity_recommendations r2 JOIN wan_links l2 ON l2.id = r2.link_id" + (" WHERE " + scope_where.replace("l.", "l2.") if scope_where else "") + " GROUP BY r2.link_id) x ON x.link_id = r.link_id AND x.latest = r.period_end JOIN wan_links l ON l.id = r.link_id ORDER BY r.updated_at DESC LIMIT 30", tuple(scope_params)).fetchall()]
        for item in latest_capacity:
            try:
                item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            except (TypeError, ValueError):
                item["evidence"] = {}
        return {"summary": dict(summary or {}), "correlations": [dict(row) for row in correlations], "active_events": active, "recommendations": [dict(row) for row in recommendations], "latest_capacity": latest_capacity}
    finally:
        conn.close()
