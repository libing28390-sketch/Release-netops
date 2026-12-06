"""Tenant-scoped WAN circuit configuration and SLA policy services.

``wan_links.id`` remains the root identity used by the existing collectors and
alert/group readers.  This module stores the A/Z circuit model around that
identity. Interface state drives circuit liveness; it does not substitute for
latency/loss SLA measurement.
"""

from __future__ import annotations

import ipaddress
import json
import uuid
from datetime import datetime, timezone
from typing import Any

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
            "SELECT id, side, endpoint_type, tenant_id, site_id, device_id, interface_id, if_index, site_name, endpoint_name, counter_orientation, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, binding_version, measurement_binding_version, created_at, updated_at FROM wan_link_endpoints WHERE link_id = ? ORDER BY side",
            (link_id,),
        ).fetchall()
    ]
    endpoint_samples = conn.execute(
        """SELECT DISTINCT ON (e.side)
                  s.side, s.endpoint_id, s.sampled_at, s.admin_status, s.oper_status,
                  s.collection_status, s.download_bps, s.upload_bps,
                  s.download_util_pct, s.upload_util_pct, s.quality_flags
             FROM wan_link_endpoints e
             JOIN wan_endpoint_samples s
               ON s.link_id = e.link_id
              AND s.endpoint_id = e.id
              AND s.tenant_id = e.tenant_id
              AND s.measurement_binding_version = e.measurement_binding_version
            WHERE e.link_id = ?
            ORDER BY e.side, s.sampled_at DESC""",
        (link_id,),
    ).fetchall()
    samples_by_side = {str(row["side"]): dict(row) for row in endpoint_samples}
    for endpoint in item["endpoints"]:
        endpoint["current"] = samples_by_side.get(str(endpoint.get("side") or "").upper())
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
    """Derive the circuit status explanation from the latest A/Z IF-MIB samples."""
    status = _text(item.get("health_status") or "unknown").lower()
    collection_status = _text(item.get("collection_status") or "unknown").lower()
    sampled_at = item.get("sampled_at") or (item.get("current") or {}).get("sampled_at")
    endpoints = item.get("endpoints") if isinstance(item.get("endpoints"), list) else []
    endpoint_by_side = {
        _text(endpoint.get("side")).upper(): endpoint
        for endpoint in endpoints
        if isinstance(endpoint, dict)
    }

    def _endpoint_signal(side: str, field: str) -> str:
        endpoint = endpoint_by_side.get(side, {})
        sample = endpoint.get("current") if isinstance(endpoint.get("current"), dict) else {}
        current_field = ("current_" if side == "A" else "current_z_") + field
        value = _text(sample.get(field) or item.get(current_field) or item.get(field if side == "A" else f"z_{field}") or "unknown").lower()
        return value.replace(" ", "_").replace("-", "_")

    try:
        observed_at = datetime.fromisoformat(str(sampled_at).replace("Z", "+00:00"))
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        freshness_seconds = max(180, int(_num(item.get("collection_interval_sec")) or 60) * 3)
        sample_age = (_now() - observed_at).total_seconds()
        sample_is_fresh = 0 <= sample_age <= freshness_seconds
    except (TypeError, ValueError):
        sample_is_fresh = False

    if not sample_is_fresh:
        status = "unknown"
        item["health_status"] = status
        item["transport_status"] = "unknown"
        item["health_status_reason"] = "interface_status_stale"
    else:
        down_reason = ""
        for side in ("A", "Z"):
            if _endpoint_signal(side, "admin_status") in {"down", "administratively_down"}:
                down_reason = "interface_admin_down"
                break
            if _endpoint_signal(side, "oper_status") == "down":
                down_reason = "interface_oper_down"
                break
        if down_reason:
            item["health_status"] = "unavailable"
            item["transport_status"] = "down"
            item["health_status_reason"] = down_reason
        elif collection_status != "success":
            item["health_status"] = "unknown"
            item["transport_status"] = "unknown"
            item["health_status_reason"] = "endpoint_collection_incomplete"
        elif set(endpoint_by_side) != {"A", "Z"}:
            item["health_status"] = "unknown"
            item["transport_status"] = "unknown"
            item["health_status_reason"] = "endpoint_pair_incomplete"
        elif all(
            _endpoint_signal(side, "admin_status") in {"up", "1"}
            and _endpoint_signal(side, "oper_status") in {"up", "1"}
            for side in ("A", "Z")
        ):
            item["health_status"] = "healthy"
            item["transport_status"] = "up"
            item["health_status_reason"] = None
        else:
            item["health_status"] = "unknown"
            item["transport_status"] = "unknown"
            item["health_status_reason"] = "interface_state_unknown"
    status = _text(item.get("health_status") or "unknown").lower()
    current = item.get("current")
    if isinstance(current, dict):
        for field in ("health_status", "transport_status", "application_status"):
            if field in item:
                current[field] = item[field]
    return item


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
        clauses: list[str] = []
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
        elif site_id:
            clauses.append("l.site_id = ?")
            params.append(site_id)
        if provider:
            clauses.append("l.provider = ?")
            params.append(provider)
        if health_status:
            clauses.append(
                """CASE WHEN c.sampled_at >= CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                           AND c.sampled_at <= CURRENT_TIMESTAMP
                           AND c.collection_status = 'success'
                           AND c.admin_status IN ('up', '1') AND c.oper_status IN ('up', '1')
                           AND c.z_admin_status IN ('up', '1') AND c.z_oper_status IN ('up', '1')
                           THEN 'healthy'
                       WHEN c.sampled_at >= CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                           AND c.sampled_at <= CURRENT_TIMESTAMP
                           AND (c.admin_status IN ('down', 'administratively_down')
                                OR c.oper_status = 'down'
                                OR c.z_admin_status IN ('down', 'administratively_down')
                                OR c.z_oper_status = 'down')
                           THEN 'unavailable'
                       ELSE 'unknown' END = ?"""
            )
            params.append(health_status)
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
        total = int(conn.execute(f"SELECT COUNT(*) FROM wan_links l {where}", tuple(params)).fetchone()[0])
        rows = conn.execute(
            f"""SELECT l.*, c.health_status, c.oper_status, c.collection_status, c.active_alert_count, c.sampled_at,
                      c.download_bps, c.upload_bps,
                      c.admin_status, c.z_admin_status, c.z_oper_status,
                      c.transport_status, c.application_status
                   FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                  {where} ORDER BY l.site_name, l.link_name LIMIT ? OFFSET ?""",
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
            endpoints_by_link: dict[str, list[dict[str, Any]]] = {}
            for endpoint_row in endpoints:
                endpoint = dict(endpoint_row)
                endpoints_by_link.setdefault(str(endpoint["link_id"]), []).append(endpoint)
            for item in items:
                item["endpoints"] = endpoints_by_link.get(str(item["id"]), [])
                if item.get("transport_status") in (None, "unknown"):
                    item["health_status"] = "unknown"
                item.update(_apply_contract_utilization(item))
                _apply_health_status_reason(item)
        summary_row = conn.execute(f"""SELECT COUNT(*) AS total,
                       COALESCE(SUM(CASE WHEN c.collection_status = 'success'
                                              AND c.admin_status IN ('up', '1') AND c.oper_status IN ('up', '1')
                                              AND c.z_admin_status IN ('up', '1') AND c.z_oper_status IN ('up', '1')
                                              AND c.sampled_at >= CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                                              AND c.sampled_at <= CURRENT_TIMESTAMP
                                         THEN 1 ELSE 0 END), 0) AS healthy,
                       COALESCE(SUM(CASE WHEN c.sampled_at >= CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                                              AND c.sampled_at <= CURRENT_TIMESTAMP
                                              AND (c.admin_status IN ('down', 'administratively_down')
                                                   OR c.oper_status = 'down'
                                                   OR c.z_admin_status IN ('down', 'administratively_down')
                                                   OR c.z_oper_status = 'down')
                                         THEN 1 ELSE 0 END), 0) AS risky,
                       COALESCE(SUM(CASE WHEN c.sampled_at IS NULL
                                              OR c.sampled_at < CURRENT_TIMESTAMP - GREATEST(180, COALESCE(l.collection_interval_sec, 60) * 3) * INTERVAL '1 second'
                                              OR c.sampled_at > CURRENT_TIMESTAMP
                                              OR (
                                                  NOT (
                                                      c.admin_status IN ('down', 'administratively_down')
                                                      OR c.oper_status = 'down'
                                                      OR c.z_admin_status IN ('down', 'administratively_down')
                                                      OR c.z_oper_status = 'down'
                                                  )
                                                  AND (
                                                      COALESCE(c.collection_status, '') <> 'success'
                                                      OR COALESCE(c.admin_status, 'unknown') NOT IN ('up', '1')
                                                      OR COALESCE(c.oper_status, 'unknown') NOT IN ('up', '1')
                                                      OR COALESCE(c.z_admin_status, 'unknown') NOT IN ('up', '1')
                                                      OR COALESCE(c.z_oper_status, 'unknown') NOT IN ('up', '1')
                                                  )
                                              )
                                         THEN 1 ELSE 0 END), 0) AS unknown,
                       COALESCE(SUM(c.active_alert_count), 0) AS active_alerts
                  FROM wan_links l
                  LEFT JOIN wan_link_current_status c ON c.link_id = l.id
                  {where}""", tuple(params)).fetchone()
        return {"items": items, "total": total, "page": page, "page_size": page_size, "summary": dict(summary_row or {})}
    finally:
        conn.close()


def get_wan_circuit(link_id: str, *, tenant_id: str | None) -> dict | None:
    conn = get_db_connection()
    try:
        if tenant_id:
            row = conn.execute("SELECT id FROM wan_links WHERE id = ? AND tenant_id = ?", (link_id, tenant_id)).fetchone()
            if not row:
                return None
        return _detail(conn, link_id)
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
        if bool(link.get("enabled")):
            next_version = int(link.get("configuration_version") or 1) + 1
            conn.execute("UPDATE wan_links SET enabled = FALSE, configuration_version = ?, updated_at = ? WHERE id = ?", (next_version, now, link_id))
        else:
            next_version = int(link.get("configuration_version") or 1)
        log_audit_event(
            event_type="wan_circuit_archived", category="monitoring", severity="info", status="completed",
            summary="WAN circuit archived", actor_id=actor_id, target_type="wan_link", target_id=link_id,
            details={"tenant_id": effective_tenant, "configuration_version": next_version},
            before={"enabled": bool(link.get("enabled")), "configuration_version": link.get("configuration_version")},
            after={"enabled": False, "configuration_version": next_version}, conn=conn,
        )
        conn.commit()
        return _detail(conn, link_id) or {"id": link_id, "enabled": False, "configuration_version": next_version}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = [
    "save_wan_circuit", "list_wan_circuits", "list_wan_link_options_scoped", "get_wan_circuit", "get_wan_circuit_sla",
    "upsert_wan_circuit_sla_policy", "replace_wan_circuit_endpoints", "list_wan_circuit_endpoint_history", "archive_wan_circuit",
]
