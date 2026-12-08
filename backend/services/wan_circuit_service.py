"""Tenant-scoped WAN circuit configuration and SLA policy services.

``wan_links.id`` remains the root identity used by the existing collectors and
alert/group readers.  This module stores the A/Z circuit model around that
identity. Interface state drives circuit liveness; it does not substitute for
latency/loss SLA measurement.
"""

from __future__ import annotations

import ipaddress
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from database import get_db_connection
from services.audit_service import log_audit_event
from services.rack_scope_service import RackScope, device_scope_predicate
from services.wan_link_service import _apply_contract_utilization, _ensure_alert_rules, _measurement_scope, _num, _row_dict


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


_SLA_POLICY_DEFAULTS: dict[str, Any] = {
    "availability_target_pct": 99.9,
    "minimum_coverage_pct": 99.0,
    "minimum_rtt_samples": 100,
    "minimum_loss_packets": 1000,
    "availability_rule": "any_success",
    "timezone": "Asia/Shanghai",
    "latency_target_ms": None,
    "loss_target_pct": None,
    "maintenance_excluded": False,
}

WAN_SERVICE_TYPES = frozenset({
    "unknown", "dia", "broadband", "mpls_l3vpn", "mpls_l2vpn",
    "ethernet_private", "cloud_private", "dark_fiber", "other",
})
WAN_BUSINESS_PURPOSES = frozenset({
    "unknown", "internet_access", "branch_interconnect", "dc_interconnect",
    "cloud_interconnect", "other",
})
WAN_OVERLAY_TYPES = frozenset({"unknown", "none", "sdwan", "ipsec", "gre", "other"})
WAN_ACCESS_MEDIA = frozenset({
    "unknown", "fiber", "copper", "cellular", "microwave", "satellite", "other",
})
WAN_ENDPOINT_ROLES = frozenset({
    "unknown", "ce", "pe", "internet_edge", "isp_gateway", "wan_edge",
    "dc_edge", "cloud_gateway", "handoff",
})
WAN_MANAGEMENT_DOMAINS = frozenset({"unknown", "enterprise", "provider", "partner"})

_CIRCUIT_CLASSIFICATION_FIELDS = {
    "service_type": WAN_SERVICE_TYPES,
    "business_purpose": WAN_BUSINESS_PURPOSES,
    "overlay_type": WAN_OVERLAY_TYPES,
    "access_medium": WAN_ACCESS_MEDIA,
}
_ENDPOINT_CONTEXT_FIELDS = (
    "endpoint_role", "management_domain", "vrf_name", "peer_ip", "vlan_id",
)


def _normalize_enum(value: Any, allowed: frozenset[str], field: str) -> str:
    normalized = _text(value).lower() or "unknown"
    if normalized not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(sorted(allowed))}")
    return normalized


def _legacy_classification(link_type: str) -> dict[str, str]:
    """Map only unambiguous legacy labels; never infer service from device role."""
    token = " ".join(_text(link_type).lower().split())
    values = {field: "unknown" for field in _CIRCUIT_CLASSIFICATION_FIELDS}
    if token in {"internet", "internet access", "互联网出口"}:
        values["business_purpose"] = "internet_access"
    elif token in {"mpls l3vpn", "mpls l3 vpn", "mpls_l3vpn", "mpls l3 专线"}:
        values["service_type"] = "mpls_l3vpn"
    elif token in {"sd-wan", "sdwan"}:
        values["overlay_type"] = "sdwan"
    elif token in {"idc interconnect", "dc interconnect", "idc互联", "数据中心互联"}:
        values["business_purpose"] = "dc_interconnect"
    elif token in {"branch interconnect", "分支互联"}:
        values["business_purpose"] = "branch_interconnect"
    elif token in {"cloud interconnect", "cloud private line", "云专线", "云互联"}:
        values["business_purpose"] = "cloud_interconnect"
    return values


def _circuit_classification(payload: dict[str, Any], existing: dict[str, Any] | None, link_type: str) -> dict[str, str]:
    inferred = _legacy_classification(link_type)
    result: dict[str, str] = {}
    for field, allowed in _CIRCUIT_CLASSIFICATION_FIELDS.items():
        if field in payload:
            result[field] = _normalize_enum(payload.get(field), allowed, field)
            continue
        current = _text((existing or {}).get(field)).lower()
        if current in allowed and current != "unknown":
            result[field] = current
        else:
            result[field] = inferred[field]
    return result


def _endpoint_context(endpoint: dict[str, Any]) -> dict[str, Any]:
    role = _normalize_enum(endpoint.get("endpoint_role"), WAN_ENDPOINT_ROLES, "endpoint_role")
    domain = _normalize_enum(endpoint.get("management_domain"), WAN_MANAGEMENT_DOMAINS, "management_domain")
    raw_vrf = endpoint.get("vrf_name")
    vrf_name = _text(raw_vrf) or None
    if vrf_name is not None and len(vrf_name) > 128:
        raise ValueError("vrf_name must be at most 128 characters")
    raw_peer_ip = endpoint.get("peer_ip")
    peer_ip = _text(raw_peer_ip) or None
    if peer_ip is not None:
        try:
            peer_ip = ipaddress.ip_address(peer_ip).compressed
        except ValueError as exc:
            raise ValueError("peer_ip must be a single IPv4 or IPv6 address") from exc
    raw_vlan = endpoint.get("vlan_id")
    if isinstance(raw_vlan, bool):
        raise ValueError("vlan_id must be between 1 and 4094")
    if raw_vlan in (None, ""):
        vlan_id = None
    else:
        try:
            vlan_id = int(raw_vlan)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("vlan_id must be between 1 and 4094") from exc
        if str(raw_vlan).strip() not in {str(vlan_id), f"{vlan_id}.0"}:
            raise ValueError("vlan_id must be an integer between 1 and 4094")
        if vlan_id < 1 or vlan_id > 4094:
            raise ValueError("vlan_id must be between 1 and 4094")
    return {
        "endpoint_role": role,
        "management_domain": domain,
        "vrf_name": vrf_name,
        "peer_ip": peer_ip,
        "vlan_id": vlan_id,
    }


def _contract_bps(payload: dict[str, Any], direction: str) -> int:
    raw_bps = payload.get(f"contracted_{direction}_bps")
    if raw_bps in (None, ""):
        raw_mbps = payload.get(f"contracted_{direction}_mbps")
        number = _num(raw_mbps)
        if number is not None:
            raw_bps = number * 1_000_000
    number = _num(raw_bps)
    if number is None or number <= 0:
        raise ValueError(f"contracted {direction} bandwidth must be greater than zero")
    return int(round(number))


def _payload_value(payload: dict[str, Any], existing: dict[str, Any] | None, field: str, default: Any = None) -> Any:
    if field in payload:
        return payload[field]
    if existing is not None and field in existing:
        return existing[field]
    return default


def _site_for_device(conn, device: dict[str, Any]) -> dict[str, Any] | None:
    site_id = _text(device.get("site_id"))
    site_name = _text(device.get("site"))
    tenant_id = _text(device.get("tenant_id")) or "tenant-default"
    if site_id:
        site = _row_dict(conn.execute(
            "SELECT id, site_name, timezone, tenant_id FROM sites WHERE id = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?",
            (site_id, tenant_id),
        ).fetchone())
        if not site:
            raise ValueError("Device site does not exist in its tenant")
        return site
    if site_name:
        rows = conn.execute(
            "SELECT id, site_name, timezone, tenant_id FROM sites WHERE id = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?",
            (site_name, tenant_id),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT id, site_name, timezone, tenant_id FROM sites WHERE site_name = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ? ORDER BY id LIMIT 2",
                (site_name, tenant_id),
            ).fetchall()
        if len(rows) > 1:
            raise ValueError("Device legacy site name is ambiguous within its tenant")
        return _row_dict(rows[0]) if rows else None
    return None


def _validate_site(conn, site_id: str, tenant_id: str) -> dict[str, Any] | None:
    if not site_id:
        return None
    site = _row_dict(conn.execute("SELECT id, site_name, timezone, tenant_id FROM sites WHERE id = ?", (site_id,)).fetchone())
    if not site:
        raise ValueError("Selected site does not exist")
    site_tenant = _text(site.get("tenant_id")) or "tenant-default"
    if site_tenant != tenant_id:
        raise ValueError("Selected site belongs to another tenant")
    return site


def _device_in_allowed_scopes(
    conn,
    *,
    device_id: str,
    tenant_id: str,
    allowed_device_scopes: tuple[RackScope, ...] | None,
) -> bool:
    if allowed_device_scopes is None:
        return True
    if not allowed_device_scopes:
        return False
    for scope in allowed_device_scopes:
        if scope.tenant_id and scope.tenant_id != tenant_id:
            return False
        predicate, params = device_scope_predicate(scope, device_alias="d")
        if not predicate:
            continue
        clauses = ["d.id = ?", "COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ?", predicate]
        query_params = (device_id, tenant_id, *params)
        row = conn.execute(
            f"SELECT 1 FROM devices d WHERE {' AND '.join(clauses)} LIMIT 1",
            query_params,
        ).fetchone()
        if not row:
            return False
    return True


def _site_in_allowed_scopes(site_id: str, tenant_id: str, scopes: tuple[RackScope, ...] | None) -> bool:
    if scopes is None:
        return True
    if not scopes:
        return False
    for scope in scopes:
        if scope.tenant_id and scope.tenant_id != tenant_id:
            return False
        if scope.site_ids is not None and site_id not in scope.site_ids:
            return False
        if scope.site_ids is None and scope.device_group_ids is not None:
            # An unmanaged peer cannot be proven to belong to a device-group grant.
            return False
    return True


def _validate_endpoint(
    conn,
    endpoint: dict[str, Any],
    *,
    side: str,
    tenant_id: str,
    allowed_device_scopes: tuple[RackScope, ...] | None = None,
) -> dict[str, Any]:
    endpoint_type = _text(endpoint.get("endpoint_type") or "managed").lower()
    if endpoint_type not in {"managed", "unmanaged"}:
        raise ValueError("endpoint_type must be managed or unmanaged")
    # Missing measurement metadata is not evidence that a physical interface
    # is dedicated to this circuit.  Require an explicit choice before
    # publishing contract utilization or capacity conclusions.
    default_scope = "shared_interface"
    scope = _text(endpoint.get("measurement_scope") or default_scope).lower()
    if scope not in {"dedicated", "shared_interface"}:
        raise ValueError("measurement_scope must be dedicated or shared_interface")
    orientation = _text(endpoint.get("counter_orientation") or "normal").lower()
    if orientation not in {"normal", "reversed"}:
        raise ValueError("counter_orientation must be normal or reversed")
    site_id = _text(endpoint.get("site_id"))
    site = _validate_site(conn, site_id, tenant_id) if site_id else None
    device_id = _text(endpoint.get("device_id")) or None
    interface_id = _text(endpoint.get("interface_id")) or None
    if_index = endpoint.get("if_index")
    context = _endpoint_context(endpoint)
    device = None
    interface = None
    if side == "A" and endpoint_type != "managed":
        raise ValueError("A endpoint must be managed")
    if endpoint_type == "managed":
        if not device_id or not interface_id:
            raise ValueError(f"{side} managed endpoint requires device_id and interface_id")
        device = _row_dict(conn.execute("SELECT id, tenant_id, site_id, site, hostname FROM devices WHERE id = ?", (device_id,)).fetchone())
        if not device:
            raise ValueError(f"{side} endpoint device does not exist")
        device_tenant = _text(device.get("tenant_id")) or "tenant-default"
        if device_tenant != tenant_id:
            raise ValueError(f"{side} endpoint device belongs to another tenant")
        if not _device_in_allowed_scopes(
            conn,
            device_id=device_id,
            tenant_id=tenant_id,
            allowed_device_scopes=allowed_device_scopes,
        ):
            raise ValueError(f"{side} endpoint device is outside the allowed resource scope")
        interface = _row_dict(conn.execute("SELECT id, device_id, interface_name, if_index FROM interfaces WHERE id = ? AND device_id = ?", (interface_id, device_id)).fetchone())
        if not interface:
            raise ValueError(f"{side} endpoint interface does not belong to selected device")
        canonical_if_index = interface.get("if_index")
        if canonical_if_index is None:
            raise ValueError(f"{side} endpoint interface has no ifIndex")
        if if_index not in (None, "") and int(if_index) != int(canonical_if_index):
            raise ValueError(f"{side} endpoint ifIndex does not match CMDB")
        if_index = int(canonical_if_index)
        device_site = _site_for_device(conn, device)
        device_site_id = _text((device_site or {}).get("id"))
        if site_id and device_site_id and site_id != device_site_id:
            raise ValueError(f"{side} endpoint device does not belong to selected site")
        if site_id and not device_site_id and not _site_in_allowed_scopes(site_id, tenant_id, allowed_device_scopes):
            raise ValueError(f"{side} endpoint site is outside the allowed resource scope")
        if device_site_id:
            site_id = device_site_id
            site = device_site
        elif not site_id:
            site_id = _text((device_site or {}).get("id"))
            site = device_site
        if site and (_text(site.get("tenant_id")) or "tenant-default") != tenant_id:
            raise ValueError(f"{side} endpoint site belongs to another tenant")
    else:
        if device_id or interface_id or if_index not in (None, ""):
            raise ValueError(f"{side} unmanaged endpoint cannot contain a CMDB interface")
        if site_id and not _site_in_allowed_scopes(site_id, tenant_id, allowed_device_scopes):
            raise ValueError(f"{side} endpoint site is outside the allowed resource scope")
    return {
        "side": side,
        "endpoint_type": endpoint_type,
        "tenant_id": tenant_id,
        "site_id": site_id,
        "device_id": device_id,
        "interface_id": interface_id,
        "if_index": int(if_index) if if_index not in (None, "") else None,
        "site_name": _text(endpoint.get("site_name") or (site or {}).get("site_name")),
        "endpoint_name": _text(endpoint.get("endpoint_name") or (interface or {}).get("interface_name") or (device or {}).get("hostname")),
        "counter_orientation": orientation,
        "measurement_scope": scope,
        **context,
    }


_ENDPOINT_IDENTITY_FIELDS = (
    "endpoint_type", "site_id", "device_id", "interface_id", "if_index",
    "site_name", "endpoint_name", "counter_orientation", "measurement_scope",
    *_ENDPOINT_CONTEXT_FIELDS,
)
_ENDPOINT_MEASUREMENT_FIELDS = (
    "endpoint_type", "device_id", "interface_id", "if_index",
    "counter_orientation", "measurement_scope",
)


def _endpoint_identity(endpoint: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(endpoint.get(key) if endpoint.get(key) not in (None, "") else None for key in _ENDPOINT_IDENTITY_FIELDS)


def _endpoint_measurement_identity(endpoint: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(endpoint.get(key) if endpoint.get(key) not in (None, "") else None for key in _ENDPOINT_MEASUREMENT_FIELDS)


def _write_endpoint_history(
    conn,
    *,
    link_id: str,
    tenant_id: str,
    endpoint: dict[str, Any],
    endpoint_id: str,
    version: int,
    measurement_binding_version: int,
    actor_id: str,
    valid_from: str,
) -> None:
    snapshot = {
        "id": endpoint_id,
        "link_id": link_id,
        "tenant_id": tenant_id,
        "side": endpoint["side"],
        "endpoint_version": version,
        "measurement_binding_version": measurement_binding_version,
        **{key: endpoint.get(key) for key in _ENDPOINT_IDENTITY_FIELDS},
    }
    conn.execute(
        """INSERT INTO wan_link_endpoint_history (
               id, link_id, tenant_id, side, endpoint_version, measurement_binding_version, endpoint_type,
               site_id, device_id, interface_id, if_index, site_name, endpoint_name,
               counter_orientation, measurement_scope, endpoint_role,
               management_domain, vrf_name, peer_ip, vlan_id, valid_from, valid_to,
               changed_by, snapshot
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?::jsonb)
           ON CONFLICT (link_id, side, endpoint_version) DO NOTHING""",
        (
            f"wan-endpoint-history-{uuid.uuid4().hex}", link_id, tenant_id,
            endpoint["side"], version, measurement_binding_version, endpoint["endpoint_type"], endpoint["site_id"],
            endpoint["device_id"], endpoint["interface_id"], endpoint["if_index"],
            endpoint["site_name"], endpoint["endpoint_name"],
            endpoint["counter_orientation"], endpoint["measurement_scope"],
            endpoint["endpoint_role"], endpoint["management_domain"], endpoint["vrf_name"],
            endpoint["peer_ip"], endpoint["vlan_id"], valid_from, _text(actor_id),
            json.dumps(snapshot, ensure_ascii=False),
        ),
    )


def _persist_endpoint_versions(
    conn,
    *,
    link_id: str,
    tenant_id: str,
    endpoints: list[dict[str, Any]],
    actor_id: str,
    now: str,
) -> None:
    """Keep a current endpoint projection and append history only on change."""
    current_rows = {
        _text(row["side"]): dict(row)
        for row in conn.execute(
            "SELECT * FROM wan_link_endpoints WHERE link_id = ? FOR UPDATE",
            (link_id,),
        ).fetchall()
    }
    for endpoint in endpoints:
        side = endpoint["side"]
        current = current_rows.get(side)
        changed = current is None or _endpoint_identity(current) != _endpoint_identity(endpoint)
        if not changed:
            continue
        measurement_changed = current is None or _endpoint_measurement_identity(current) != _endpoint_measurement_identity(endpoint)

        if current:
            previous_version = int(current.get("binding_version") or 1)
            version = previous_version + 1
            measurement_version = int(current.get("measurement_binding_version") or previous_version) + (1 if measurement_changed else 0)
            conn.execute(
                """UPDATE wan_link_endpoint_history
                      SET valid_to = ?
                    WHERE link_id = ? AND side = ? AND endpoint_version = ? AND valid_to IS NULL""",
                (now, link_id, side, previous_version),
            )
            endpoint_id = _text(current.get("id")) or str(uuid.uuid4())
            conn.execute(
                """UPDATE wan_link_endpoints
                      SET endpoint_type = ?, tenant_id = ?, site_id = ?, device_id = ?,
                          interface_id = ?, if_index = ?, site_name = ?, endpoint_name = ?,
                          counter_orientation = ?, measurement_scope = ?, endpoint_role = ?,
                          management_domain = ?, vrf_name = ?, peer_ip = ?, vlan_id = ?,
                          binding_version = ?, measurement_binding_version = ?, updated_at = ?
                    WHERE link_id = ? AND side = ?""",
                (
                    endpoint["endpoint_type"], tenant_id, endpoint["site_id"], endpoint["device_id"],
                    endpoint["interface_id"], endpoint["if_index"], endpoint["site_name"],
                    endpoint["endpoint_name"], endpoint["counter_orientation"],
                    endpoint["measurement_scope"], endpoint["endpoint_role"],
                    endpoint["management_domain"], endpoint["vrf_name"], endpoint["peer_ip"],
                    endpoint["vlan_id"], version, measurement_version, now, link_id, side,
                ),
            )
        else:
            version = 1
            measurement_version = 1
            endpoint_id = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO wan_link_endpoints (
                       id, link_id, side, endpoint_type, tenant_id, site_id, device_id,
                       interface_id, if_index, site_name, endpoint_name,
                       counter_orientation, measurement_scope, endpoint_role, management_domain,
                       vrf_name, peer_ip, vlan_id, created_at, updated_at, binding_version,
                       measurement_binding_version
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    endpoint_id, link_id, side, endpoint["endpoint_type"], tenant_id,
                    endpoint["site_id"], endpoint["device_id"], endpoint["interface_id"],
                    endpoint["if_index"], endpoint["site_name"], endpoint["endpoint_name"],
                    endpoint["counter_orientation"], endpoint["measurement_scope"],
                    endpoint["endpoint_role"], endpoint["management_domain"], endpoint["vrf_name"],
                    endpoint["peer_ip"], endpoint["vlan_id"], now, now, version, measurement_version,
                ),
            )
        _write_endpoint_history(
            conn,
            link_id=link_id,
            tenant_id=tenant_id,
            endpoint=endpoint,
            endpoint_id=endpoint_id,
            version=version,
            measurement_binding_version=measurement_version,
            actor_id=actor_id,
            valid_from=now,
        )


def list_wan_circuit_endpoint_history(link_id: str, *, tenant_id: str | None) -> list[dict[str, Any]] | None:
    conn = get_db_connection()
    try:
        link = _row_dict(conn.execute("SELECT tenant_id FROM wan_links WHERE id = ?", (link_id,)).fetchone())
        if not link or (tenant_id and _text(link.get("tenant_id")) != tenant_id):
            return None
        rows = conn.execute(
            """SELECT side, endpoint_version, measurement_binding_version, endpoint_type, site_id, device_id,
                      interface_id, if_index, site_name, endpoint_name,
                      counter_orientation, measurement_scope, endpoint_role,
                      management_domain, vrf_name, peer_ip, vlan_id,
                      valid_from, valid_to, changed_by, snapshot
                 FROM wan_link_endpoint_history
                WHERE link_id = ? AND tenant_id = ?
                ORDER BY side, endpoint_version DESC""",
            (link_id, _text(link.get("tenant_id"))),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["snapshot"] = _json_object(item.get("snapshot"))
            for field in _ENDPOINT_CONTEXT_FIELDS:
                item["snapshot"].setdefault(
                    field,
                    item.get(field) if field in {"vrf_name", "peer_ip", "vlan_id"} else "unknown",
                )
            result.append(item)
        return result
    finally:
        conn.close()


_LATEST_ENDPOINT_SAMPLE = """
    SELECT s.side, s.endpoint_id, s.sampled_at, s.admin_status, s.oper_status,
           s.collection_status, s.download_bps, s.upload_bps,
           s.download_util_pct, s.upload_util_pct, s.quality_flags
      FROM wan_endpoint_samples s
     WHERE s.link_id = e.link_id AND s.endpoint_id = e.id AND s.side = e.side
       AND s.tenant_id = e.tenant_id AND s.measurement_binding_version = e.measurement_binding_version
     ORDER BY s.sampled_at DESC LIMIT 1
"""

# Evaluate the same fresh, current-binding evidence used by the detail response.
_CIRCUIT_HEALTH_JOIN = f"""
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN BOOL_OR(fresh AND (
                admin IN ('down', 'administratively_down') OR oper = 'down'
            )) THEN 'unavailable'
            WHEN COUNT(*) = 2 AND (
                COUNT(*) FILTER (WHERE fresh AND admin IN ('up', '1') AND oper IN ('up', '1')) = 2
                OR BOOL_OR(fresh AND measurement_scope = 'dedicated' AND (download_bps > 0 OR upload_bps > 0))
            ) THEN 'healthy'
            ELSE 'unknown'
        END AS effective_health,
        LEAST(COUNT(*), 2) AS managed_count,
        LEAST(COUNT(*) FILTER (WHERE fresh), 2) AS fresh_count
        FROM (
            SELECT e.measurement_scope, s.download_bps, s.upload_bps,
                   REPLACE(REPLACE(LOWER(TRIM(s.admin_status)), ' ', '_'), '-', '_') AS admin,
                   LOWER(TRIM(s.oper_status)) AS oper,
                   s.collection_status = 'success'
                       AND s.sampled_at BETWEEN CURRENT_TIMESTAMP
                           - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                           AND CURRENT_TIMESTAMP AS fresh
              FROM wan_link_endpoints e
              LEFT JOIN LATERAL ({_LATEST_ENDPOINT_SAMPLE}) s ON TRUE
             WHERE e.link_id = l.id AND e.tenant_id = l.tenant_id AND e.endpoint_type = 'managed'
        ) endpoint_evidence
    ) health
"""


def _current_endpoint_samples(conn, link_ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        f"""SELECT s.* FROM wan_link_endpoints e
             JOIN LATERAL ({_LATEST_ENDPOINT_SAMPLE}) s ON TRUE
            WHERE e.link_id IN ({','.join('?' for _ in link_ids)})""",
        tuple(link_ids),
    ).fetchall()
    return {str(row["endpoint_id"]): dict(row) for row in rows}


def _circuit_grafana_url(item: dict[str, Any]) -> str | None:
    params: dict[str, str | int] = {"var-circuit_tenant": item.get("tenant_id") or "tenant-default"}
    for endpoint in item["endpoints"]:
        side = endpoint["side"].lower()
        if endpoint["endpoint_type"] == "managed" and endpoint.get("asset_id") and endpoint.get("if_index"):
            params[f"var-{side}_asset"] = endpoint["asset_id"]
            params[f"var-{side}_ifindex"] = endpoint["if_index"]
            interface_id = _text(endpoint.get("interface_id"))
            if re.fullmatch(r"[A-Za-z0-9_.-]+", interface_id):
                params[f"var-{side}_interface"] = interface_id.replace(".", "[.]")
    if "var-a_asset" not in params and "var-z_asset" not in params:
        return None
    return "/grafana/d/nexora-wan-circuits/nexora-wan-circuits?" + urlencode(params)


def _detail(conn, link_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """SELECT l.*, c.sampled_at AS current_sampled_at, c.download_bps AS current_download_bps,
                      c.upload_bps AS current_upload_bps, c.download_util_pct AS current_download_util_pct,
                      c.upload_util_pct AS current_upload_util_pct, c.admin_status AS current_admin_status,
                      c.oper_status AS current_oper_status, c.collection_status AS current_collection_status,
                      c.health_status AS current_health_status, c.active_alert_count AS current_active_alert_count,
                      c.last_success_at AS current_last_success_at,
                      c.z_admin_status AS current_z_admin_status, c.z_oper_status AS current_z_oper_status,
                      c.transport_status AS current_transport_status,
                      c.application_status AS current_application_status
                 FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                WHERE l.id = ?""",
        (link_id,),
    ).fetchone()
    item = _row_dict(row)
    if not item:
        return None
    current = {
        key.removeprefix("current_"): value
        for key, value in item.items()
        if key.startswith("current_") and value is not None
    }
    for key in list(item):
        if key.startswith("current_"):
            item.pop(key, None)
    if current:
        current["contracted_download_bps"] = item.get("contracted_download_bps")
        current["contracted_upload_bps"] = item.get("contracted_upload_bps")
    item["endpoints"] = [
        dict(row)
        for row in conn.execute(
            """SELECT e.*, CASE WHEN i.id IS NOT NULL THEN COALESCE(NULLIF(d.asset_id, ''), d.id) END AS asset_id,
                      i.interface_name
                 FROM wan_link_endpoints e
                 LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id
                 LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = d.id AND i.if_index = e.if_index
                WHERE e.link_id = ? ORDER BY e.side""",
            (link_id,),
        ).fetchall()
    ]
    endpoint_samples = _current_endpoint_samples(conn, [link_id])
    for endpoint in item["endpoints"]:
        endpoint["current"] = endpoint_samples.get(str(endpoint["id"]))
    item["grafana_url"] = _circuit_grafana_url(item)
    if current:
        current["endpoints"] = item["endpoints"]
        item["current"] = _apply_contract_utilization(current)
        for key in (
            "sampled_at", "download_bps", "upload_bps", "download_util_pct", "upload_util_pct",
            "admin_status", "oper_status", "z_admin_status", "z_oper_status",
            "transport_status", "application_status", "collection_status", "health_status",
            "active_alert_count", "last_success_at",
        ):
            if key in item["current"]:
                item[key] = item["current"][key]
    else:
        item["current"] = None
    item = _apply_contract_utilization(item)
    return _apply_health_status_reason(item)


def _apply_health_status_reason(item: dict[str, Any]) -> dict[str, Any]:
    from services.wan_link_service import _compare_endpoint_traffic, _derive_interface_link_state

    now = datetime.now(timezone.utc)
    freshness_seconds = _freshness_seconds(item)
    endpoints = item.get("endpoints") or []
    samples = []
    fresh_samples = []
    for endpoint in endpoints:
        sample = endpoint.get("current")
        if endpoint.get("endpoint_type") != "managed" or not isinstance(sample, dict):
            continue
        sample["fresh"] = _sample_is_fresh(sample.get("sampled_at"), now, freshness_seconds)
        samples.append(sample)
        if sample["fresh"]:
            fresh_samples.append({**sample, "side": endpoint["side"]})
    health, transport, reason = _derive_interface_link_state(endpoints, fresh_samples)
    if samples and not fresh_samples:
        reason = "interface_status_stale"
    item.update(
        health_status=health, transport_status=transport, health_status_reason=reason or None,
        traffic_comparison=_compare_endpoint_traffic(fresh_samples),
    )
    current = item.get("current")
    if isinstance(current, dict):
        current.update(health_status=health, transport_status=transport, health_status_reason=reason or None)
    return item


def _freshness_seconds(item: dict[str, Any]) -> int:
    return max(180, int(_num(item.get("collection_interval_sec")) or 60) * 3)


def _sample_is_fresh(value: Any, now: datetime, freshness_seconds: int) -> bool:
    try:
        sampled_at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if sampled_at.tzinfo is None:
        sampled_at = sampled_at.replace(tzinfo=timezone.utc)
    return 0 <= (now - sampled_at).total_seconds() <= freshness_seconds


def save_wan_circuit(
    payload: dict,
    *,
    tenant_id: str,
    actor_id: str,
    link_id: str | None = None,
    allowed_device_scopes: tuple[RackScope, ...] | None = None,
) -> dict:
    """Create or update a circuit, atomically persisting A/Z and contract history."""
    conn = get_db_connection()
    now = _now()
    try:
        requested_tenant = _text(tenant_id)
        existing = None
        if link_id or payload.get("id"):
            link_id = _text(link_id or payload.get("id"))
            existing = _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
            if not existing:
                raise ValueError("WAN circuit not found")
            if existing.get("archived_at"):
                raise ValueError("Archived circuits cannot be edited")
        existing_endpoints: dict[str, dict[str, Any]] = {}
        if existing:
            existing_endpoints = {
                _text(row["side"]).upper(): dict(row)
                for row in conn.execute(
                    "SELECT * FROM wan_link_endpoints WHERE link_id = ? FOR UPDATE",
                    (link_id,),
                ).fetchall()
            }
        if "endpoints" in payload:
            raw_endpoints = payload["endpoints"]
        elif existing and existing_endpoints:
            # Legacy clients omit the A/Z array. Preserve the current Z side and
            # every structured field, then apply only explicit legacy A edits.
            raw_endpoints = [dict(existing_endpoints[side]) for side in ("A", "Z") if side in existing_endpoints]
            a_side = next((item for item in raw_endpoints if _text(item.get("side")).upper() == "A"), None)
            if a_side is not None:
                for source, target in (
                    ("site_id", "site_id"), ("site_name", "site_name"),
                    ("device_id", "device_id"), ("interface_id", "interface_id"),
                    ("if_index", "if_index"), ("interface_name", "endpoint_name"),
                    ("measurement_scope", "measurement_scope"),
                ):
                    if source in payload:
                        a_side[target] = payload[source]
                if "direction_mode" in payload:
                    a_side["counter_orientation"] = payload["direction_mode"]
        else:
            # New legacy clients still receive a compatible default A/Z pair.
            source = existing or {}
            raw_endpoints = [{
                "side": "A", "endpoint_type": "managed",
                "site_id": payload.get("site_id", source.get("site_id")),
                "device_id": payload.get("device_id", source.get("device_id")),
                "interface_id": payload.get("interface_id", source.get("interface_id")),
                "if_index": payload.get("if_index", source.get("if_index")),
                "site_name": payload.get("site_name", source.get("site_name")),
                "endpoint_name": payload.get("interface_name", source.get("interface_name")),
                "counter_orientation": payload.get("direction_mode", source.get("direction_mode", "normal")),
                "measurement_scope": "shared_interface",
            }, {
                "side": "Z", "endpoint_type": "unmanaged",
                "site_id": payload.get("site_id", source.get("site_id")),
                "site_name": payload.get("site_name", source.get("site_name")),
            }]
        if not isinstance(raw_endpoints, list):
            raise ValueError("endpoints must be a list")
        if len(raw_endpoints) != 2 or any(not isinstance(item, dict) for item in raw_endpoints):
            raise ValueError("endpoints must contain exactly one A and one Z endpoint")
        endpoint_sides = [_text(item.get("side")).upper() for item in raw_endpoints]
        if sorted(endpoint_sides) != ["A", "Z"]:
            raise ValueError("endpoints must contain exactly one A and one Z endpoint")
        by_side = {_text(item.get("side")).upper(): dict(item) for item in raw_endpoints}
        # Nested endpoint PATCHes preserve omitted context; explicit null still
        # clears nullable VRF/peer/VLAN values and normalizes enums to unknown.
        for side, endpoint in by_side.items():
            current = existing_endpoints.get(side)
            if not current:
                continue
            for key, value in current.items():
                if key not in endpoint:
                    endpoint[key] = value

        # An empty tenant is only an administrator convenience: derive it from
        # the trusted A-side device before checking any selected asset.
        a_device_id = _text(by_side["A"].get("device_id"))
        a_device = _row_dict(conn.execute("SELECT id, tenant_id FROM devices WHERE id = ?", (a_device_id,)).fetchone()) if a_device_id else None
        trusted_a_tenant = _text((a_device or {}).get("tenant_id")) or "tenant-default"
        effective_tenant = requested_tenant or trusted_a_tenant
        if existing and _text(existing.get("tenant_id")) != effective_tenant:
            raise ValueError("WAN circuit belongs to another tenant")
        endpoints = [
            _validate_endpoint(
                conn,
                by_side[side],
                side=side,
                tenant_id=effective_tenant,
                allowed_device_scopes=allowed_device_scopes,
            )
            for side in ("A", "Z")
        ]
        a_endpoint = endpoints[0]
        previous_a_endpoint = _row_dict(conn.execute(
            "SELECT * FROM wan_link_endpoints WHERE link_id = ? AND side = 'A' FOR UPDATE",
            (link_id or _text(payload.get("id")),),
        ).fetchone()) if existing else None
        measurement_changed = previous_a_endpoint is None or any(
            previous_a_endpoint.get(key) != a_endpoint.get(key)
            for key in _ENDPOINT_MEASUREMENT_FIELDS
        )
        if _text(a_endpoint.get("tenant_id")) != effective_tenant:
            raise ValueError("A endpoint tenant does not match circuit tenant")
        if existing:
            expected = payload.get("expected_version", payload.get("expected_configuration_version", payload.get("configuration_version")))
            if expected not in (None, "") and int(expected) != int(existing.get("configuration_version") or 1):
                raise ValueError("configuration_version_conflict")
        version = int(existing.get("configuration_version") or 0) + 1 if existing else 1
        requested_site_id = _text(payload.get("site_id"))
        endpoint_site_id = _text(a_endpoint.get("site_id"))
        if requested_site_id and endpoint_site_id and requested_site_id != endpoint_site_id:
            raise ValueError("WAN circuit site_id must match the actual A endpoint site")
        if requested_site_id and not endpoint_site_id and not _site_in_allowed_scopes(
            requested_site_id,
            effective_tenant,
            allowed_device_scopes,
        ):
            raise ValueError("WAN circuit site is outside the allowed resource scope")
        site_id = requested_site_id or endpoint_site_id
        site = _validate_site(conn, site_id, effective_tenant) if site_id else None
        contract_payload = dict(existing or {})
        contract_payload.update(payload)
        for direction in ("download", "upload"):
            if f"contracted_{direction}_bps" not in payload and f"contracted_{direction}_mbps" in payload:
                contract_payload.pop(f"contracted_{direction}_bps", None)
        down_bps = _contract_bps(contract_payload, "download")
        up_bps = _contract_bps(contract_payload, "upload")
        link_id = link_id or _text(payload.get("id")) or f"wan-link-{uuid.uuid4().hex}"
        if "site_name" in payload:
            site_name = _text(payload.get("site_name") or (site or {}).get("site_name") or a_endpoint.get("site_name"))
        elif existing:
            site_name = _text(existing.get("site_name"))
        else:
            site_name = _text((site or {}).get("site_name") or a_endpoint.get("site_name"))
        if _text(payload.get("link_type")):
            link_type = _text(payload.get("link_type"))
        elif existing:
            link_type = _text(existing.get("link_type"))
        else:
            link_type = "Internet"
        classification = _circuit_classification(payload, existing, link_type)
        values = {
            "id": link_id, "link_name": _text(_payload_value(payload, existing, "link_name", "")), "site_id": site_id,
            "site_name": site_name, "device_id": a_endpoint["device_id"], "interface_id": a_endpoint["interface_id"],
            "interface_name": a_endpoint["endpoint_name"], "if_index": a_endpoint["if_index"],
            "provider": _text(_payload_value(payload, existing, "provider", "")),
            "circuit_number": _text(_payload_value(payload, existing, "circuit_number", "")),
            "public_ip": _text(_payload_value(payload, existing, "public_ip", "")), "link_type": link_type,
            **classification,
            "link_role": _text(_payload_value(payload, existing, "link_role", "standalone") or "standalone"),
            "direction_mode": _text(_payload_value(payload, existing, "direction_mode", a_endpoint["counter_orientation"]) or a_endpoint["counter_orientation"] or "normal"),
            "contracted_download_bps": down_bps, "contracted_upload_bps": up_bps,
            "collection_interval_sec": int(_payload_value(payload, existing, "collection_interval_sec", 60) or 60),
            "timezone": _text(_payload_value(payload, existing, "timezone") or (site or {}).get("timezone") or "Asia/Shanghai"),
            "enabled": bool(_payload_value(payload, existing, "enabled", True)),
            "maintenance_window": _text(_payload_value(payload, existing, "maintenance_window", "")),
            "notes": _text(_payload_value(payload, existing, "notes", "")), "tenant_id": effective_tenant,
            "configuration_version": version, "created_at": _text(existing.get("created_at")) if existing else now, "updated_at": now,
        }
        if not values["link_name"]:
            raise ValueError("link_name is required")
        if values["link_role"] not in {"standalone", "primary", "backup", "load_balanced"}:
            raise ValueError("link_role must be standalone, primary, backup or load_balanced")
        if values["direction_mode"] not in {"normal", "reversed"}:
            raise ValueError("direction_mode must be normal or reversed")
        if existing and expected in (None, ""):
            classification_changed = any(
                _text(existing.get(field) or "unknown") != values[field]
                for field in _CIRCUIT_CLASSIFICATION_FIELDS
            )
            endpoints_changed = any(
                _endpoint_identity(existing_endpoints.get(side) or {}) != _endpoint_identity(endpoint)
                for side, endpoint in zip(("A", "Z"), endpoints)
            )
            if classification_changed or endpoints_changed or any(
                existing.get(field) != values[field]
                for field in ("link_role", "direction_mode")
            ):
                raise ValueError("configuration_version_required")
            allowed_legacy_changes = {
                "link_name", "provider", "circuit_number", "contracted_download_bps",
                "contracted_upload_bps", "notes", "link_type",
            }
            unsupported_changes = [
                field for field, value in values.items()
                if field in existing
                and existing.get(field) != value
                and field not in allowed_legacy_changes
                and field not in {"configuration_version", "updated_at", "created_at"}
            ]
            if unsupported_changes:
                raise ValueError("configuration_version_required")
        columns = list(values)
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{column} = excluded.{column}" for column in columns if column not in {"id", "created_at"})
        conn.execute(f"INSERT INTO wan_links ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}", tuple(values[column] for column in columns))
        _persist_endpoint_versions(
            conn, link_id=link_id, tenant_id=effective_tenant, endpoints=endpoints,
            actor_id=actor_id, now=now,
        )
        contract_changed = not existing or any(existing.get(key) != values[key] for key in ("contracted_download_bps", "contracted_upload_bps", "provider", "circuit_number"))
        if contract_changed:
            snapshot = {key: values[key] for key in ("contracted_download_bps", "contracted_upload_bps", "provider", "circuit_number")}
            conn.execute(
                """INSERT INTO wan_link_contract_history (id, link_id, tenant_id, configuration_version, contracted_download_bps, contracted_upload_bps, provider, circuit_number, effective_at, changed_by, snapshot)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb)""",
                (str(uuid.uuid4()), link_id, effective_tenant, version, down_bps, up_bps, values["provider"], values["circuit_number"], now, _text(actor_id), json.dumps(snapshot)),
            )
        _ensure_alert_rules(conn, values, now)
        if measurement_changed:
            # Rates and A-port status from the old measurement cannot be
            # reused; the next sample establishes a new baseline.
            conn.execute(
                """UPDATE wan_link_current_status
                      SET download_bps = NULL, upload_bps = NULL,
                          download_util_pct = NULL, upload_util_pct = NULL,
                          admin_status = 'unknown', oper_status = 'unknown',
                          health_status = 'unknown', transport_status = 'unknown',
                          application_status = 'unknown', updated_at = ?
                    WHERE link_id = ?""",
                (now, link_id),
            )
        elif _measurement_scope({"endpoints": endpoints}) == "shared_interface":
            conn.execute(
                "UPDATE wan_link_current_status SET download_util_pct = NULL, upload_util_pct = NULL, health_status = 'unknown', updated_at = ? WHERE link_id = ?",
                (now, link_id),
            )
        else:
            conn.execute(
                "UPDATE wan_link_current_status SET download_util_pct = CASE WHEN download_bps IS NULL THEN NULL ELSE download_bps * 100.0 / NULLIF(?, 0) END, upload_util_pct = CASE WHEN upload_bps IS NULL THEN NULL ELSE upload_bps * 100.0 / NULLIF(?, 0) END, updated_at = ? WHERE link_id = ?",
                (down_bps, up_bps, now, link_id),
            )
        classification_before = {
            field: _text((existing or {}).get(field)) or "unknown"
            for field in _CIRCUIT_CLASSIFICATION_FIELDS
        }
        classification_after = {field: values[field] for field in _CIRCUIT_CLASSIFICATION_FIELDS}
        log_audit_event(
            event_type="wan_circuit_saved",
            category="monitoring",
            severity="info",
            status="completed",
            summary="WAN circuit configuration saved",
            actor_id=actor_id,
            target_type="wan_link",
            target_id=link_id,
            details={
                "tenant_id": effective_tenant,
                "configuration_version": version,
                "classification": classification_after,
            },
            before={
                "configuration_version": int(existing.get("configuration_version") or 0) if existing else None,
                "classification": classification_before if existing else None,
            },
            after={"configuration_version": version, "classification": classification_after},
            conn=conn,
        )
        conn.commit()
        return _detail(conn, link_id) or values
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _endpoint_scope_exclusion(scopes: tuple[RackScope, ...] | None) -> tuple[str, tuple[Any, ...]]:
    if scopes is None:
        return "", ()
    if not scopes:
        return "1 = 0", ()
    if all(scope.tenant_id is None and scope.site_ids is None and scope.device_group_ids is None for scope in scopes):
        return "", ()

    device_clauses = ["scoped_device.id = e.device_id"]
    device_params: list[Any] = []
    tenant_mismatches: list[str] = []
    mismatch_params: list[Any] = []
    for scope in scopes:
        if scope.tenant_id:
            device_clauses.append("COALESCE(NULLIF(scoped_device.tenant_id, ''), 'tenant-default') = ?")
            device_params.append(scope.tenant_id)
            tenant_mismatches.append("COALESCE(NULLIF(e.tenant_id, ''), 'tenant-default') <> ?")
            mismatch_params.append(scope.tenant_id)
        predicate, params = device_scope_predicate(scope, device_alias="scoped_device")
        if predicate:
            device_clauses.append(predicate)
            device_params.extend(params)
    device_access = " AND ".join(device_clauses)

    unmanaged_site_conditions: list[str] = []
    unmanaged_site_params: list[Any] = []
    for scope in scopes:
        if scope.site_ids is None and scope.device_group_ids is None:
            continue
        if scope.site_ids:
            site_ids = tuple(_text(value) for value in scope.site_ids if _text(value))
            if site_ids:
                unmanaged_site_conditions.append("e.site_id IN (" + ",".join("?" for _ in site_ids) + ")")
                unmanaged_site_params.extend(site_ids)
            else:
                unmanaged_site_conditions.append("1 = 0")
        else:
            # A device-group grant cannot prove visibility of an unmanaged peer.
            unmanaged_site_conditions.append("1 = 0")
    unmanaged_site_access = " AND ".join(unmanaged_site_conditions) if unmanaged_site_conditions else "1 = 1"

    denied: list[str] = []
    params: list[Any] = []
    if tenant_mismatches:
        denied.append("(" + " OR ".join(tenant_mismatches) + ")")
        params.extend(mismatch_params)
    denied.append(
        "(COALESCE(e.endpoint_type, CASE WHEN e.device_id IS NULL THEN 'unmanaged' ELSE 'managed' END) = 'managed' "
        "AND NOT EXISTS (SELECT 1 FROM devices scoped_device WHERE " + device_access + "))"
    )
    params.extend(device_params)
    if unmanaged_site_conditions:
        denied.append(
            "(COALESCE(e.endpoint_type, CASE WHEN e.device_id IS NULL THEN 'unmanaged' ELSE 'managed' END) = 'unmanaged' "
            "AND e.site_id IS NOT NULL AND NOT (" + unmanaged_site_access + "))"
        )
        params.extend(unmanaged_site_params)
    return (
        "NOT EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.link_id = l.id AND ("
        + " OR ".join(denied)
        + "))",
        tuple(params),
    )


WAN_OVERVIEW_DIMENSIONS = {
    "inventory": ("nexora_wan_circuits_inventory", "state"),
    "health": ("nexora_wan_circuit_health", "status"),
    "coverage": ("nexora_wan_circuit_snmp_coverage", "coverage"),
    "provider": ("nexora_wan_circuits_by_provider", "provider"),
    "site": ("nexora_wan_circuits_by_site", "site"),
    "service_type": ("nexora_wan_circuits_by_service_type", "service_type"),
    "role": ("nexora_wan_circuits_by_role", "role"),
    "mode": ("nexora_wan_circuits_by_mode", "mode"),
}


def _wan_overview_scope(tenant_id: str, site_ids: tuple[str, ...] | None,
                        device_scopes: tuple[RackScope, ...] | None) -> tuple[list[str], list[Any]]:
    clauses = ["l.archived_at IS NULL"]
    params: list[Any] = []
    if tenant_id:
        clauses.append("l.tenant_id = ?")
        params.append(tenant_id)
    if site_ids is not None:
        if site_ids:
            clauses.append("l.site_id IN (" + ",".join("?" for _ in site_ids) + ")")
            params.extend(site_ids)
        else:
            clauses.append("1 = 0")
    endpoint_scope, scope_params = _endpoint_scope_exclusion(device_scopes)
    if endpoint_scope:
        clauses.append(endpoint_scope)
        params.extend(scope_params)
    if device_scopes and any(scope.device_group_ids is not None or scope.site_ids is not None for scope in device_scopes):
        clauses.append("EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.link_id = l.id AND e.tenant_id = l.tenant_id)")
    return clauses, params


def wan_overview_rows(conn, *, dimension: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None,
                      device_scopes: tuple[RackScope, ...] | None = None) -> list:
    """Group current canonical WAN health once, with authorization before aggregation."""
    clauses, params = _wan_overview_scope(tenant_id, site_ids, device_scopes)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return conn.execute(
        f"""WITH grouped AS (
                 SELECT groups.dimension, groups.label, COUNT(*) AS count
                   FROM wan_links l {_CIRCUIT_HEALTH_JOIN}
                   CROSS JOIN LATERAL (VALUES
                       ('inventory', 'all', TRUE), ('inventory', 'enabled', l.enabled),
                       ('health', health.effective_health, l.enabled),
                       ('coverage', CASE WHEN health.fresh_count = 0 THEN 'none'
                           WHEN health.fresh_count = health.managed_count THEN 'full' ELSE 'partial' END, l.enabled),
                       ('mode', CASE health.managed_count WHEN 2 THEN 'dual_endpoint'
                           WHEN 1 THEN 'single_endpoint' ELSE 'probe_only' END, l.enabled),
                       ('provider', COALESCE(NULLIF(TRIM(l.provider), ''), 'unknown'), l.enabled),
                       ('site', COALESCE(NULLIF(l.site_id, ''), 'unknown'), l.enabled),
                       ('service_type', COALESCE(NULLIF(l.service_type, ''), 'unknown'), l.enabled),
                       ('role', COALESCE(NULLIF(l.link_role, ''), 'unknown'), l.enabled)
                   ) AS groups(dimension, label, included)
                   {where} {'AND' if where else 'WHERE'} groups.included AND (? = '' OR groups.dimension = ?)
                   GROUP BY groups.dimension, groups.label
             ) SELECT dimension, label, count FROM (
                 SELECT grouped.*, ROW_NUMBER() OVER (PARTITION BY dimension ORDER BY count DESC, label) AS rank
                   FROM grouped
             ) ranked WHERE rank <= 25 ORDER BY dimension, rank""",
        (*params, dimension, dimension),
    ).fetchall()


def wan_overview_issues(conn, *, tenant_id: str, site_ids: tuple[str, ...] | None,
                        device_scopes: tuple[RackScope, ...]) -> list:
    clauses, params = _wan_overview_scope(tenant_id, site_ids, device_scopes)
    where = " AND ".join(["l.enabled IS TRUE", *clauses])
    return conn.execute(
        f"""SELECT l.id AS link_id, l.link_name, issue.event_id, issue.severity, issue.status,
                   issue.started_at, issue.active_count
              FROM wan_links l
              JOIN LATERAL (
                  SELECT e.id AS event_id, e.severity, e.status, e.started_at,
                         COUNT(*) FILTER (WHERE e.status IN ('firing', 'acknowledged')) OVER () AS active_count
                    FROM wan_alert_events e WHERE e.link_id = l.id
                     AND (e.status IN ('firing', 'acknowledged') OR e.started_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours')
                   ORDER BY (e.status IN ('firing', 'acknowledged')) DESC, e.started_at DESC, e.id LIMIT 1
              ) issue ON TRUE
              WHERE {where} ORDER BY issue.active_count DESC, issue.started_at DESC, l.id LIMIT 25""",
        tuple(params),
    ).fetchall()


def list_wan_circuits(
    *,
    tenant_id: str | None,
    page: int,
    page_size: int,
    keyword: str = "",
    site_id: str = "",
    site_ids: tuple[str, ...] | None = None,
    provider: str = "",
    health_status: str = "",
    monitoring_mode: str | None = None,
    endpoint_coverage: str | None = None,
    link_role: str = "",
    group_id: str = "",
    service_type: str = "",
    business_purpose: str = "",
    allowed_device_scopes: tuple[RackScope, ...] | None = None,
) -> dict:
    conn = get_db_connection()
    try:
        page = max(1, int(page))
        page_size = max(1, min(100, int(page_size)))
        if site_ids is not None and len(site_ids) == 0:
            return {"items": [], "total": 0, "page": page, "page_size": page_size, "summary": {"total": 0, "healthy": 0, "risky": 0, "unknown": 0, "active_alerts": 0}}
        clauses = ["l.archived_at IS NULL"]
        params: list[Any] = []
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            normalized_sites = tuple(_text(value) for value in site_ids if _text(value))
            if not normalized_sites:
                return {"items": [], "total": 0, "page": page, "page_size": page_size, "summary": {"total": 0, "healthy": 0, "risky": 0, "unknown": 0, "active_alerts": 0}}
            clauses.append("l.site_id IN (" + ",".join("?" for _ in normalized_sites) + ")")
            params.extend(normalized_sites)
        if site_id:
            clauses.append("l.site_id = ?")
            params.append(site_id)
        if provider:
            clauses.append("l.provider = ?")
            params.append(provider)
        if health_status:
            clauses.append("health.effective_health = ?")
            params.append(health_status)
        if monitoring_mode:
            managed_counts = {"probe_only": 0, "single_endpoint": 1, "dual_endpoint": 2}
            if monitoring_mode not in managed_counts:
                raise ValueError("invalid monitoring_mode")
            clauses.append("health.managed_count = ?")
            params.append(managed_counts[monitoring_mode])
        if endpoint_coverage:
            coverage_clauses = {
                "full": "health.managed_count > 0 AND health.fresh_count = health.managed_count",
                "partial": "health.fresh_count > 0 AND health.fresh_count < health.managed_count",
                "none": "health.fresh_count = 0",
            }
            if endpoint_coverage not in coverage_clauses:
                raise ValueError("invalid endpoint_coverage")
            clauses.append(coverage_clauses[endpoint_coverage])
        if link_role:
            if link_role not in {"standalone", "primary", "backup", "load_balanced"}:
                raise ValueError("link_role must be standalone, primary, backup or load_balanced")
            clauses.append("l.link_role = ?")
            params.append(link_role)
        if group_id:
            clauses.append("EXISTS (SELECT 1 FROM wan_link_group_members gm WHERE gm.link_id = l.id AND gm.group_id = ?)")
            params.append(group_id)
        if service_type:
            normalized_service_type = _normalize_enum(service_type, WAN_SERVICE_TYPES, "service_type")
            clauses.append("l.service_type = ?")
            params.append(normalized_service_type)
        if business_purpose:
            normalized_purpose = _normalize_enum(business_purpose, WAN_BUSINESS_PURPOSES, "business_purpose")
            clauses.append("l.business_purpose = ?")
            params.append(normalized_purpose)
        if keyword:
            token = f"%{keyword}%"
            clauses.append("(l.link_name LIKE ? OR l.provider LIKE ? OR l.circuit_number LIKE ? OR l.site_name LIKE ?)")
            params.extend([token] * 4)
        endpoint_scope_sql, endpoint_scope_params = _endpoint_scope_exclusion(allowed_device_scopes)
        if endpoint_scope_sql:
            clauses.append(endpoint_scope_sql)
            params.extend(endpoint_scope_params)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        health_join = _CIRCUIT_HEALTH_JOIN if health_status or monitoring_mode or endpoint_coverage else ""
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_links l {health_join} {where}", tuple(params)).fetchone()[0])
        rows = conn.execute(
            f"""SELECT l.*, c.health_status, c.oper_status, c.collection_status, c.active_alert_count, c.sampled_at,
                      c.download_bps, c.upload_bps,
                      c.admin_status, c.z_admin_status, c.z_oper_status,
                      c.transport_status, c.application_status
                   FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                  {health_join} {where} ORDER BY l.site_name, l.link_name LIMIT ? OFFSET ?""",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
        items = [dict(row) for row in rows]
        if items:
            ids = [str(item["id"]) for item in items]
            endpoints = conn.execute(
                """SELECT link_id, id, side, endpoint_type, tenant_id, site_id, device_id,
                          interface_id, if_index, site_name, endpoint_name,
                          counter_orientation, measurement_scope, endpoint_role,
                          management_domain, vrf_name, peer_ip, vlan_id,
                          binding_version, measurement_binding_version, created_at, updated_at
                     FROM wan_link_endpoints
                    WHERE link_id IN (""" + ",".join("?" for _ in ids) + ") ORDER BY link_id, side",
                tuple(ids),
            ).fetchall()
            samples_by_endpoint = _current_endpoint_samples(conn, ids)
            endpoints_by_link: dict[str, list[dict[str, Any]]] = {}
            for endpoint_row in endpoints:
                endpoint = dict(endpoint_row)
                endpoint["current"] = samples_by_endpoint.get(str(endpoint["id"]))
                endpoints_by_link.setdefault(str(endpoint["link_id"]), []).append(endpoint)
            for item in items:
                item["endpoints"] = endpoints_by_link.get(str(item["id"]), [])
                _apply_health_status_reason(_apply_contract_utilization(item))
        summary_row = conn.execute(
            f"""SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE health.effective_health = 'healthy') AS healthy,
                       COUNT(*) FILTER (WHERE health.effective_health = 'unavailable') AS risky,
                       COUNT(*) FILTER (WHERE health.effective_health = 'unknown') AS unknown,
                       COALESCE(SUM(c.active_alert_count), 0) AS active_alerts
                  FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                  {_CIRCUIT_HEALTH_JOIN} {where}""",
            tuple(params),
        ).fetchone()
        return {"items": items, "total": total, "page": page, "page_size": page_size, "summary": dict(summary_row or {})}
    finally:
        conn.close()


def get_wan_circuit(link_id: str, *, tenant_id: str | None, include_probe_evidence: bool = False) -> dict | None:
    from services.wan_nqa_service import link_results

    conn = get_db_connection()
    try:
        if tenant_id:
            row = conn.execute("SELECT id FROM wan_links WHERE id = ? AND tenant_id = ?", (link_id, tenant_id)).fetchone()
            if not row:
                return None
        item = _detail(conn, link_id)
        if item:
            effective_tenant = str(item.get("tenant_id") or "tenant-default")
            item["nqa_results"] = link_results(conn, effective_tenant, link_id)
            slot = conn.execute(
                """SELECT s.status, s.coverage_percent FROM wan_line_quality_slots s
                     JOIN wan_link_sla_policies p ON p.link_id = s.link_id AND p.tenant_id = s.tenant_id
                    WHERE s.tenant_id = ? AND s.link_id = ? AND s.configuration_version = ?
                      AND s.policy_version = p.policy_version
                      AND s.slot_start BETWEEN CURRENT_TIMESTAMP - INTERVAL '3 minutes' AND CURRENT_TIMESTAMP
                    ORDER BY s.slot_start DESC, s.updated_at DESC LIMIT 1""",
                (effective_tenant, link_id, int(item.get("configuration_version") or 1)),
            ).fetchone()
            item["probe_health"] = {
                "connectivity": slot["status"] if slot else "unknown",
                "coverage_percent": float(slot["coverage_percent"]) if slot and slot["coverage_percent"] is not None else None,
            }
            if include_probe_evidence:
                item["probe_samples"] = _recent_probe_evidence(conn, effective_tenant, link_id, item)
        return item
    finally:
        conn.close()


def _recent_probe_evidence(conn, tenant_id: str, link_id: str, item: dict) -> list[dict]:
    from services.wan_line_probe_service import _load_contexts, _parse_datetime

    contexts = {row["context_id"]: row for row in _load_contexts(conn, link_id=link_id, tenant_id=tenant_id)}
    if not contexts:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    context_params = ", ".join("?" for _ in contexts)
    rows = conn.execute(
        f"""SELECT * FROM (
                SELECT DISTINCT ON (s.context_id) s.context_id, s.protocol, s.executor_type,
                       s.executor_id, s.target_host, s.source_ip, s.vrf_name,
                       s.execution_status, s.success, s.scheduled_at, s.finished_at,
                       s.latency_ms, s.sent_count, s.received_count, s.packet_loss_percent,
                       s.rtt_jitter_ms, s.error_type, s.path_status, s.evidence_version,
                       s.path_evidence ->> 'expires_at' AS path_expires_at,
                       s.path_evidence ->> 'path_direction' AS path_direction
                  FROM wan_line_probe_samples s
                 WHERE s.tenant_id = ? AND s.link_id = ? AND s.scheduled_at >= ?
                   AND s.context_id IN ({context_params})
                 ORDER BY s.context_id, s.scheduled_at DESC
            ) recent ORDER BY scheduled_at DESC LIMIT 40""",
        (tenant_id, link_id, cutoff, *contexts),
    ).fetchall()
    now = datetime.now(timezone.utc)
    results = []
    for row in rows:
        sample = dict(row)
        context = contexts[sample["context_id"]]
        # A slot timestamp identifies the schedule, while the process end time
        # identifies when this execution actually produced its evidence.
        sample["stale"] = not _sample_is_fresh(sample["finished_at"], now, _freshness_seconds(item))
        if sample["path_status"] == "verified":
            expires = _parse_datetime(sample["path_expires_at"])
            if context["path_status"] != "verified" or sample["evidence_version"] != context["evidence_version"]:
                sample["path_status"] = "invalid"
            elif not expires or expires <= now or sample["stale"]:
                sample["path_status"] = "expired"
        results.append(sample)
    return results


def get_wan_probe_history(link_id: str, *, tenant_id: str, source: str, series_id: str, history_minutes: int,
                          end_at: datetime | None = None) -> dict | None:
    from services.wan_line_probe_service import _load_contexts

    end = end_at or datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    start = end - timedelta(minutes=history_minutes)
    step_minutes = 1 if history_minutes <= 120 else 5 if history_minutes <= 360 else 10
    step = timedelta(minutes=step_minutes)
    conn = get_db_connection()
    try:
        if source == "nqa":
            binding = conn.execute(
                """SELECT b.sample_generation FROM wan_nqa_bindings b
                   JOIN wan_link_endpoints e ON e.id = b.endpoint_id AND e.tenant_id = b.tenant_id
                         AND e.link_id = b.link_id AND e.device_id = b.device_id
                         AND e.measurement_binding_version = b.endpoint_version
                   WHERE b.id = ? AND b.tenant_id = ? AND b.link_id = ?""",
                (series_id, tenant_id, link_id),
            ).fetchone()
            if not binding:
                return None
            rows = conn.execute(
                """SELECT sampled_at AS timestamp, rtt_ms AS latency_ms, packet_loss_percent,
                          NULL AS rtt_jitter_ms, outcome AS status
                     FROM wan_nqa_samples WHERE binding_id = ? AND generation = ?
                      AND sampled_at >= ? AND sampled_at < ? ORDER BY sampled_at""",
                (series_id, binding["sample_generation"], start, end),
            ).fetchall()
        else:
            contexts = _load_contexts(conn, link_id=link_id, tenant_id=tenant_id)
            if not any(context["context_id"] == series_id for context in contexts):
                return None
            rows = conn.execute(
                """SELECT scheduled_at AS timestamp, latency_ms, packet_loss_percent,
                          rtt_jitter_ms, execution_status AS status
                     FROM wan_line_probe_samples WHERE tenant_id = ? AND link_id = ? AND context_id = ?
                      AND scheduled_at >= ? AND scheduled_at < ? ORDER BY scheduled_at""",
                (tenant_id, link_id, series_id, start, end),
            ).fetchall()
    finally:
        conn.close()

    latest_by_bucket = {(row["timestamp"] - start) // step: dict(row) for row in rows}
    return {"points": [
        {"bucket_at": start + timedelta(minutes=offset), **latest_by_bucket.get(offset // step_minutes, {})}
        for offset in range(0, history_minutes, step_minutes)
    ]}


def get_wan_circuit_evidence(circuit: dict, *, kind: str, side: str | None, event_id: str | None) -> dict | None:
    conn = get_db_connection()
    try:
        if kind == "event":
            event = conn.execute(
                """SELECT e.id, e.title, e.message, e.metric, e.severity, e.status, e.metric_value,
                          e.threshold_value, e.started_at, e.last_seen_at, e.recovered_at
                     FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id
                    WHERE e.id = ? AND e.link_id = ? AND l.tenant_id = ?""",
                (event_id, circuit["id"], circuit["tenant_id"]),
            ).fetchone()
            if not event:
                return None
            audit = conn.execute(
                """SELECT action, actor_name, created_at FROM wan_alert_event_audit
                    WHERE event_id = ? ORDER BY created_at DESC LIMIT 20""", (event_id,),
            ).fetchall()
            maintenance = conn.execute(
                """SELECT name, starts_at, ends_at FROM wan_maintenance_windows
                    WHERE link_id = ? AND enabled IS TRUE AND deleted_at IS NULL
                      AND COALESCE(recurrence, 'once') = 'once'
                      AND starts_at <= ? AND ends_at >= ? ORDER BY starts_at DESC LIMIT 20""",
                (circuit["id"], event["recovered_at"] or event["last_seen_at"], event["started_at"]),
            ).fetchall()
            return {"record": dict(event), "audit": [dict(row) for row in audit], "maintenance": [dict(row) for row in maintenance]}

        endpoint = next((e for e in circuit.get("endpoints", []) if e["side"] == side and e["endpoint_type"] == "managed"), None)
        if not endpoint:
            return None
        params = (endpoint["id"], circuit["id"], circuit["tenant_id"], endpoint["device_id"], endpoint["binding_version"])
        binding = "e.id = ? AND e.link_id = ? AND e.tenant_id = ? AND e.device_id = ? AND e.binding_version = ?"
        if kind == "device":
            record = conn.execute(
                f"""SELECT d.id, d.hostname, d.vendor, d.model, d.platform, d.role, e.site_name, d.snmp_collection_enabled
                      FROM wan_link_endpoints e JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id
                     WHERE {binding}""", params,
            ).fetchone()
            return {"record": dict(record)} if record else None

        record = conn.execute(
            f"""SELECT i.id, i.interface_name, i.description, i.if_index, i.speed, i.interface_role,
                       e.measurement_scope, e.counter_orientation, e.vrf_name
                  FROM wan_link_endpoints e JOIN interfaces i ON i.id = e.interface_id
                       AND i.device_id = e.device_id AND i.if_index = e.if_index
                 WHERE {binding} AND e.interface_id = ? AND e.measurement_binding_version = ?""",
            (*params, endpoint["interface_id"], endpoint["measurement_binding_version"]),
        ).fetchone()
        if not record:
            return None
        samples = conn.execute(
            """SELECT sampled_at, collection_status, admin_status, oper_status, download_bps, upload_bps,
                      in_errors, out_errors, in_discards, out_discards
                 FROM wan_endpoint_samples WHERE tenant_id = ? AND link_id = ? AND endpoint_id = ?
                  AND measurement_binding_version = ? AND sampled_at <= CURRENT_TIMESTAMP
                 ORDER BY sampled_at DESC LIMIT 20""",
            (circuit["tenant_id"], circuit["id"], endpoint["id"], endpoint["measurement_binding_version"]),
        ).fetchall()
        return {"record": dict(record), "samples": [dict(row) for row in samples]}
    finally:
        conn.close()


def list_wan_link_options_scoped(
    *,
    tenant_id: str = "",
    site_id: str = "",
    site_ids: tuple[str, ...] | None = None,
    device_id: str = "",
    mode: str = "legacy",
    page: int = 1,
    page_size: int = 50,
    keyword: str = "",
    service_type: str = "unknown",
    recommended_only: bool = False,
    device_scopes: tuple[RackScope, ...] | None = None,
) -> dict[str, Any]:
    """Return CMDB options after applying the same tenant/resource scope as circuits."""
    from services.wan_link_service import list_wan_link_options

    return list_wan_link_options(
        tenant_id=tenant_id,
        site_id=site_id,
        site_ids=site_ids,
        device_id=device_id,
        mode=mode,
        page=page,
        page_size=page_size,
        keyword=keyword,
        service_type=service_type,
        recommended_only=recommended_only,
        device_scopes=device_scopes,
    )


def upsert_wan_circuit_sla_policy(link_id: str, payload: dict, *, tenant_id: str, actor_id: str) -> dict:
    conn = get_db_connection()
    now = _now()
    try:
        link = _row_dict(conn.execute("SELECT id, tenant_id FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        link_tenant = _text(link.get("tenant_id")) or "tenant-default"
        effective_tenant = _text(tenant_id) or link_tenant
        if effective_tenant != link_tenant:
            raise ValueError("WAN circuit belongs to another tenant")
        current = _row_dict(conn.execute("SELECT * FROM wan_link_sla_policies WHERE link_id = ? FOR UPDATE", (link_id,)).fetchone())
        expected = payload.get("expected_version", payload.get("expected_policy_version", payload.get("policy_version")))
        if current and expected in (None, ""):
            raise ValueError("policy_version_required")
        current_version = int(current.get("policy_version") or 0) if current else 0
        if expected not in (None, "") and int(expected) != current_version:
            raise ValueError("policy_version_conflict")
        policy = dict(_SLA_POLICY_DEFAULTS)
        if current:
            policy.update(_json_object(current.get("policy_json")))
        policy.update({key: value for key, value in payload.items() if key not in {"policy_version", "expected_policy_version", "expected_version"}})
        try:
            policy["availability_target_pct"] = float(policy["availability_target_pct"])
            policy["minimum_coverage_pct"] = float(policy["minimum_coverage_pct"])
            policy["minimum_rtt_samples"] = int(policy["minimum_rtt_samples"])
            policy["minimum_loss_packets"] = int(policy["minimum_loss_packets"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid SLA policy numeric value") from exc
        if not 0 <= policy["availability_target_pct"] <= 100 or not 0 <= policy["minimum_coverage_pct"] <= 100:
            raise ValueError("SLA policy percentages must be between 0 and 100")
        if policy["minimum_rtt_samples"] < 0 or policy["minimum_loss_packets"] < 0:
            raise ValueError("SLA policy minimum samples must be non-negative")
        if policy.get("availability_rule") not in {"any_success", "all_success"}:
            raise ValueError("availability_rule must be any_success or all_success")
        for optional_key in ("latency_target_ms", "loss_target_pct"):
            if policy.get(optional_key) not in (None, ""):
                try:
                    policy[optional_key] = float(policy[optional_key])
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"invalid SLA policy {optional_key}") from exc
        policy["maintenance_excluded"] = bool(policy.get("maintenance_excluded", False))
        version = current_version + 1
        policy_json = json.dumps(policy, ensure_ascii=False)
        conn.execute(
            """INSERT INTO wan_link_sla_policies (link_id, tenant_id, policy_version, policy_json, updated_by, updated_at)
               VALUES (?, ?, ?, ?::jsonb, ?, ?)
               ON CONFLICT(link_id) DO UPDATE SET tenant_id = excluded.tenant_id, policy_version = excluded.policy_version, policy_json = excluded.policy_json, updated_by = excluded.updated_by, updated_at = excluded.updated_at""",
            (link_id, effective_tenant, version, policy_json, _text(actor_id), now),
        )
        conn.execute(
            "INSERT INTO wan_link_sla_policy_history (id, link_id, tenant_id, policy_version, policy_json, changed_by, created_at) VALUES (?, ?, ?, ?, ?::jsonb, ?, ?)",
            (str(uuid.uuid4()), link_id, effective_tenant, version, policy_json, _text(actor_id), now),
        )
        conn.commit()
        return {"link_id": link_id, "tenant_id": effective_tenant, "policy_version": version, "policy": policy, "updated_by": _text(actor_id), "updated_at": now}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_wan_circuit_sla(link_id: str, *, tenant_id: str | None, window: str = "24h") -> dict | None:
    conn = get_db_connection()
    try:
        link = _row_dict(conn.execute(
            "SELECT id, tenant_id, service_type, business_purpose FROM wan_links WHERE id = ?",
            (link_id,),
        ).fetchone())
        if not link or (tenant_id and _text(link.get("tenant_id")) != tenant_id):
            return None
        endpoints = [dict(row) for row in conn.execute(
            "SELECT side, endpoint_type, measurement_scope, endpoint_role, management_domain, "
            "vrf_name, peer_ip, vlan_id, site_id, device_id, interface_id "
            "FROM wan_link_endpoints WHERE link_id = ? ORDER BY side",
            (link_id,),
        ).fetchall()]
        shared = any(row.get("side") == "A" and row.get("measurement_scope") == "shared_interface" for row in endpoints)
        reason = "shared_interface_not_path_evidence" if shared else "path_evidence_unavailable"
        policy_row = _row_dict(conn.execute("SELECT policy_version, policy_json, updated_by, updated_at FROM wan_link_sla_policies WHERE link_id = ?", (link_id,)).fetchone())
        policy = _json_object(policy_row.get("policy_json")) if policy_row else None
        return {
            "link_id": link_id, "tenant_id": _text(link.get("tenant_id")), "window": _text(window) or "24h",
            "service_type": _text(link.get("service_type")) or "unknown",
            "business_purpose": _text(link.get("business_purpose")) or "unknown",
            "endpoints": endpoints,
            "status": "insufficient_data", "reason_code": reason,
            "availability_pct": None, "latency_ms": None, "packet_loss_pct": None, "jitter_ms": None,
            "availability": {"value": None, "lower_bound": None, "upper_bound": None},
            "coverage_pct": None, "slots": 0, "window_start": None, "window_end": None,
            "reason": reason, "evidence": {"source": None, "sample_count": 0, "path_proven": False},
            "policy_version": int(policy_row["policy_version"]) if policy_row else None, "policy": policy,
        }
    finally:
        conn.close()


def replace_wan_circuit_endpoints(
    link_id: str,
    endpoints: list[dict],
    *,
    expected_version: int,
    tenant_id: str,
    actor_id: str,
    allowed_device_scopes: tuple[RackScope, ...] | None = None,
) -> dict:
    """Replace both A/Z endpoints with an optimistic configuration update."""
    conn = get_db_connection()
    now = _now()
    try:
        link = _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        effective_tenant = _text(tenant_id) or _text(link.get("tenant_id"))
        if effective_tenant != _text(link.get("tenant_id")):
            raise ValueError("WAN circuit belongs to another tenant")
        if int(expected_version) != int(link.get("configuration_version") or 1):
            raise ValueError("configuration_version_conflict")
        if not isinstance(endpoints, list) or len(endpoints) != 2 or any(not isinstance(item, dict) for item in endpoints):
            raise ValueError("endpoints must contain exactly one A and one Z endpoint")
        endpoint_sides = [_text(item.get("side")).upper() for item in endpoints]
        if sorted(endpoint_sides) != ["A", "Z"]:
            raise ValueError("endpoints must contain exactly one A and one Z endpoint")
        by_side = {_text(item.get("side")).upper(): dict(item) for item in endpoints}
        current_by_side = {
            _text(row["side"]).upper(): dict(row)
            for row in conn.execute(
                "SELECT * FROM wan_link_endpoints WHERE link_id = ? FOR UPDATE",
                (link_id,),
            ).fetchall()
        }
        for side, endpoint in by_side.items():
            current = current_by_side.get(side)
            if current:
                for field in _ENDPOINT_CONTEXT_FIELDS:
                    if field not in endpoint:
                        endpoint[field] = current.get(field)
        validated = [
            _validate_endpoint(
                conn,
                by_side[side],
                side=side,
                tenant_id=effective_tenant,
                allowed_device_scopes=allowed_device_scopes,
            )
            for side in ("A", "Z")
        ]
        a_endpoint = validated[0]
        previous_a_endpoint = current_by_side.get("A")
        measurement_changed = previous_a_endpoint is None or any(
            previous_a_endpoint.get(key) != a_endpoint.get(key)
            for key in _ENDPOINT_MEASUREMENT_FIELDS
        )
        next_version = int(link.get("configuration_version") or 1) + 1
        conn.execute(
            """UPDATE wan_links
                  SET device_id = ?, interface_id = ?, interface_name = ?, if_index = ?,
                      site_id = ?, site_name = ?, direction_mode = ?,
                      configuration_version = ?, updated_at = ?
                WHERE id = ?""",
            (a_endpoint["device_id"], a_endpoint["interface_id"], a_endpoint["endpoint_name"], a_endpoint["if_index"], a_endpoint["site_id"], a_endpoint["site_name"], a_endpoint["counter_orientation"], next_version, now, link_id),
        )
        _persist_endpoint_versions(
            conn, link_id=link_id, tenant_id=effective_tenant, endpoints=validated,
            actor_id=actor_id, now=now,
        )
        if measurement_changed:
            conn.execute(
                """UPDATE wan_link_current_status
                      SET download_bps = NULL, upload_bps = NULL,
                          download_util_pct = NULL, upload_util_pct = NULL,
                          admin_status = 'unknown', oper_status = 'unknown',
                          health_status = 'unknown', transport_status = 'unknown',
                          application_status = 'unknown', updated_at = ?
                    WHERE link_id = ?""",
                (now, link_id),
            )
        log_audit_event(
            event_type="wan_circuit_endpoints_replaced", category="monitoring", severity="info", status="completed",
            summary="WAN circuit endpoints replaced", actor_id=actor_id, target_type="wan_link", target_id=link_id,
            details={
                "tenant_id": effective_tenant,
                "configuration_version": next_version,
                "sides": ["A", "Z"],
                "measurement_changed": measurement_changed,
            },
            before={
                "configuration_version": link.get("configuration_version"),
                "endpoints": [
                    {
                        "side": side,
                        **{
                            field: current_by_side[side].get(field)
                            for field in _ENDPOINT_IDENTITY_FIELDS
                        },
                    }
                    for side in ("A", "Z")
                    if side in current_by_side
                ],
            },
            after={"configuration_version": next_version, "endpoints": validated},
            conn=conn,
        )
        conn.commit()
        return _detail(conn, link_id) or {"id": link_id, "configuration_version": next_version}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def archive_wan_circuit(link_id: str, *, tenant_id: str, actor_id: str) -> dict:
    """Disable a circuit while retaining its samples, history and audit trail."""
    conn = get_db_connection()
    now = _now()
    try:
        link = _row_dict(conn.execute("SELECT * FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        effective_tenant = _text(tenant_id) or _text(link.get("tenant_id"))
        if effective_tenant != _text(link.get("tenant_id")):
            raise ValueError("WAN circuit belongs to another tenant")
        if link.get("archived_at"):
            conn.commit()
            return link
        next_version = int(link.get("configuration_version") or 1) + 1
        conn.execute(
            "UPDATE wan_links SET enabled = FALSE, archived_at = ?, configuration_version = ?, updated_at = ? WHERE id = ?",
            (now, next_version, now, link_id),
        )
        log_audit_event(
            event_type="wan_circuit_archived", category="monitoring", severity="info", status="completed",
            summary="WAN circuit archived", actor_id=actor_id, target_type="wan_link", target_id=link_id,
            details={"tenant_id": effective_tenant, "configuration_version": next_version},
            before={"enabled": bool(link.get("enabled")), "configuration_version": link.get("configuration_version")},
            after={"enabled": False, "archived_at": now, "configuration_version": next_version}, conn=conn,
        )
        conn.commit()
        return _detail(conn, link_id) or {"id": link_id, "enabled": False, "archived_at": now, "configuration_version": next_version}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = [
    "save_wan_circuit", "list_wan_circuits", "list_wan_link_options_scoped", "get_wan_circuit", "get_wan_circuit_sla",
    "upsert_wan_circuit_sla_policy", "replace_wan_circuit_endpoints", "list_wan_circuit_endpoint_history", "archive_wan_circuit",
]
