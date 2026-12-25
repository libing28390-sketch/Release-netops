"""Tenant-scoped WAN circuit configuration and SLA policy services."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ipaddress
import json
from typing import Any
from urllib.parse import urlencode
import uuid

from database import get_db_connection
from services.audit_service import log_audit_event
from services.rack_scope_service import RackScope, device_scope_predicate
from services.wan_link_service import _apply_contract_utilization, _ensure_alert_rules, _measurement_scope, _num, _row_dict

_SLA_POLICY_DEFAULTS: dict[str, Any] = {
    "availability_target_pct": 99.9, "minimum_coverage_pct": 99.0, "minimum_rtt_samples": 100,
    "minimum_loss_packets": 1000, "availability_rule": "any_success", "timezone": "Asia/Shanghai",
    "latency_target_ms": None, "loss_target_pct": None, "maintenance_excluded": False,
}
WAN_SERVICE_TYPES = frozenset({"unknown", "dia", "broadband", "mpls_l3vpn", "mpls_l2vpn", "ethernet_private", "cloud_private", "dark_fiber", "other"})
WAN_BUSINESS_PURPOSES = frozenset({"unknown", "internet_access", "branch_interconnect", "dc_interconnect", "cloud_interconnect", "other"})
WAN_OVERLAY_TYPES = frozenset({"unknown", "none", "sdwan", "ipsec", "gre", "other"})
WAN_ACCESS_MEDIA = frozenset({"unknown", "fiber", "copper", "cellular", "microwave", "satellite", "other"})
WAN_ENDPOINT_ROLES = frozenset({"unknown", "ce", "pe", "internet_edge", "isp_gateway", "wan_edge", "dc_edge", "cloud_gateway", "handoff"})
WAN_MANAGEMENT_DOMAINS = frozenset({"unknown", "enterprise", "provider", "partner"})
_CIRCUIT_CLASSIFICATION_FIELDS = {
    "service_type": WAN_SERVICE_TYPES, "business_purpose": WAN_BUSINESS_PURPOSES,
    "overlay_type": WAN_OVERLAY_TYPES, "access_medium": WAN_ACCESS_MEDIA,
}
_ENDPOINT_CONTEXT_FIELDS = ("endpoint_role", "management_domain", "vrf_name", "peer_ip", "vlan_id")
_ENDPOINT_IDENTITY_FIELDS = ("endpoint_type", "site_id", "device_id", "interface_id", "if_index", "site_name", "endpoint_name", "counter_orientation", "measurement_scope", *_ENDPOINT_CONTEXT_FIELDS)
_ENDPOINT_MEASUREMENT_FIELDS = ("endpoint_type", "device_id", "interface_id", "if_index", "counter_orientation", "measurement_scope")
WAN_OVERVIEW_DIMENSIONS = {
    "inventory": ("nexora_wan_circuits_inventory", "state"), "health": ("nexora_wan_circuit_health", "status"),
    "coverage": ("nexora_wan_circuit_snmp_coverage", "coverage"), "provider": ("nexora_wan_circuits_by_provider", "provider"),
    "site": ("nexora_wan_circuits_by_site", "site"), "service_type": ("nexora_wan_circuits_by_service_type", "service_type"),
    "role": ("nexora_wan_circuits_by_role", "role"), "mode": ("nexora_wan_circuits_by_mode", "mode"),
}
_LEGACY_CLASS_MAP = {
    **{k: ("business_purpose", "internet_access") for k in ("internet", "internet access", "互联网出口")},
    **{k: ("service_type", "mpls_l3vpn") for k in ("mpls l3vpn", "mpls l3 vpn", "mpls_l3vpn", "mpls l3 专线")},
    **{k: ("overlay_type", "sdwan") for k in ("sd-wan", "sdwan")},
    **{k: ("business_purpose", "dc_interconnect") for k in ("idc interconnect", "dc interconnect", "idc互联", "数据中心互联")},
    **{k: ("business_purpose", "branch_interconnect") for k in ("branch interconnect", "分支互联")},
    **{k: ("business_purpose", "cloud_interconnect") for k in ("cloud interconnect", "cloud private line", "云专线", "云互联")},
}

_LINK_COLS = "id, link_name, site_id, site_name, device_id, interface_id, interface_name, if_index, provider, circuit_number, public_ip, link_type, link_role, direction_mode, contracted_download_bps, contracted_upload_bps, collection_interval_sec, timezone, enabled, maintenance_window, notes, created_at, updated_at, tenant_id, configuration_version, service_type, business_purpose, overlay_type, access_medium, archived_at"
_LINK_L_COLS = ", ".join(f"l.{c.strip()}" for c in _LINK_COLS.split(","))
_ENDPOINT_COLS = "id, link_id, side, endpoint_type, tenant_id, site_id, device_id, interface_id, if_index, site_name, endpoint_name, counter_orientation, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, binding_version, measurement_binding_version, created_at, updated_at"
_ENDPOINT_E_COLS = ", ".join(f"e.{c.strip()}" for c in _ENDPOINT_COLS.split(","))
_SAMPLE_S_COLS = "s.side, s.endpoint_id, s.sampled_at, s.admin_status, s.oper_status, s.collection_status, s.download_bps, s.upload_bps, s.download_util_pct, s.upload_util_pct, s.quality_flags"
_LATEST_ENDPOINT_SAMPLE = (
    f"SELECT {_SAMPLE_S_COLS} FROM wan_endpoint_samples s "
    "WHERE s.link_id = e.link_id AND s.endpoint_id = e.id AND s.side = e.side "
    "AND s.tenant_id = e.tenant_id AND s.measurement_binding_version = e.measurement_binding_version "
    "ORDER BY s.sampled_at DESC LIMIT 1"
)
_CIRCUIT_HEALTH_JOIN = f"""
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN BOOL_OR(fresh AND (admin IN ('down', 'administratively_down') OR oper = 'down')) THEN 'unavailable'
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

def _normalize_enum(value: Any, allowed: frozenset[str], field: str) -> str:
    norm = _text(value).lower() or "unknown"
    if norm not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(sorted(allowed))}")
    return norm

def _legacy_classification(link_type: str) -> dict[str, str]:
    vals = {f: "unknown" for f in _CIRCUIT_CLASSIFICATION_FIELDS}
    if hit := _LEGACY_CLASS_MAP.get(" ".join(_text(link_type).lower().split())):
        vals[hit[0]] = hit[1]
    return vals

def _circuit_classification(payload: dict[str, Any], existing: dict[str, Any] | None, link_type: str) -> dict[str, str]:
    inferred = _legacy_classification(link_type)
    out: dict[str, str] = {}
    for f, allowed in _CIRCUIT_CLASSIFICATION_FIELDS.items():
        if f in payload:
            out[f] = _normalize_enum(payload.get(f), allowed, f)
        else:
            cur = _text((existing or {}).get(f)).lower()
            out[f] = cur if cur in allowed and cur != "unknown" else inferred[f]
    return out

def _endpoint_context(endpoint: dict[str, Any]) -> dict[str, Any]:
    role = _normalize_enum(endpoint.get("endpoint_role"), WAN_ENDPOINT_ROLES, "endpoint_role")
    domain = _normalize_enum(endpoint.get("management_domain"), WAN_MANAGEMENT_DOMAINS, "management_domain")
    vrf_name = _text(endpoint.get("vrf_name")) or None
    if vrf_name is not None and len(vrf_name) > 128:
        raise ValueError("vrf_name must be at most 128 characters")
    peer_ip = _text(endpoint.get("peer_ip")) or None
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
        if not 1 <= vlan_id <= 4094:
            raise ValueError("vlan_id must be between 1 and 4094")
    return {"endpoint_role": role, "management_domain": domain, "vrf_name": vrf_name, "peer_ip": peer_ip, "vlan_id": vlan_id}

def _contract_bps(payload: dict[str, Any], direction: str) -> int:
    raw = payload.get(f"contracted_{direction}_bps")
    if raw in (None, "") and (mbps := _num(payload.get(f"contracted_{direction}_mbps"))) is not None:
        raw = mbps * 1_000_000
    num = _num(raw)
    if num is None or num <= 0:
        raise ValueError(f"contracted {direction} bandwidth must be greater than zero")
    return int(round(num))

def _payload_value(payload: dict[str, Any], existing: dict[str, Any] | None, field: str, default: Any = None) -> Any:
    return payload[field] if field in payload else (existing[field] if existing is not None and field in existing else default)

def _site_for_device(conn, device: dict[str, Any]) -> dict[str, Any] | None:
    site_id, site_name, tenant_id = _text(device.get("site_id")), _text(device.get("site")), _text(device.get("tenant_id")) or "tenant-default"
    if site_id:
        site = _row_dict(conn.execute("SELECT id, site_name, timezone, tenant_id FROM sites WHERE id = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?", (site_id, tenant_id)).fetchone())
        if not site:
            raise ValueError("Device site does not exist in its tenant")
        return site
    if site_name:
        rows = conn.execute("SELECT id, site_name, timezone, tenant_id FROM sites WHERE id = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?", (site_name, tenant_id)).fetchall()
        if not rows:
            rows = conn.execute("SELECT id, site_name, timezone, tenant_id FROM sites WHERE site_name = ? AND COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ? ORDER BY id LIMIT 2", (site_name, tenant_id)).fetchall()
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
    if (_text(site.get("tenant_id")) or "tenant-default") != tenant_id:
        raise ValueError("Selected site belongs to another tenant")
    return site

def _device_in_allowed_scopes(conn, *, device_id: str, tenant_id: str, allowed_device_scopes: tuple[RackScope, ...] | None) -> bool:
    if allowed_device_scopes is None:
        return True
    if not allowed_device_scopes:
        return False
    for scope in allowed_device_scopes:
        if scope.tenant_id and scope.tenant_id != tenant_id:
            return False
        pred, params = device_scope_predicate(scope, device_alias="d")
        if pred and not conn.execute(f"SELECT 1 FROM devices d WHERE d.id = ? AND COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default') = ? AND {pred} LIMIT 1", (device_id, tenant_id, *params)).fetchone():
            return False
    return True

def _site_in_allowed_scopes(site_id: str, tenant_id: str, scopes: tuple[RackScope, ...] | None) -> bool:
    if scopes is None:
        return True
    if not scopes:
        return False
    for scope in scopes:
        if (scope.tenant_id and scope.tenant_id != tenant_id) or (scope.site_ids is not None and site_id not in scope.site_ids) or (scope.site_ids is None and scope.device_group_ids is not None):
            return False
    return True

def _validate_endpoint(conn, endpoint: dict[str, Any], *, side: str, tenant_id: str, allowed_device_scopes: tuple[RackScope, ...] | None = None) -> dict[str, Any]:
    ep_type = _text(endpoint.get("endpoint_type") or "managed").lower()
    if ep_type not in {"managed", "unmanaged"}:
        raise ValueError("endpoint_type must be managed or unmanaged")
    scope = _text(endpoint.get("measurement_scope") or "shared_interface").lower()
    if scope not in {"dedicated", "shared_interface"}:
        raise ValueError("measurement_scope must be dedicated or shared_interface")
    orientation = _text(endpoint.get("counter_orientation") or "normal").lower()
    if orientation not in {"normal", "reversed"}:
        raise ValueError("counter_orientation must be normal or reversed")
    site_id = _text(endpoint.get("site_id"))
    site = _validate_site(conn, site_id, tenant_id) if site_id else None
    dev_id, if_id, if_index = _text(endpoint.get("device_id")) or None, _text(endpoint.get("interface_id")) or None, endpoint.get("if_index")
    ctx = _endpoint_context(endpoint)
    device = interface = None
    if side == "A" and ep_type != "managed":
        raise ValueError("A endpoint must be managed")
    if ep_type == "managed":
        if not dev_id or not if_id:
            raise ValueError(f"{side} managed endpoint requires device_id and interface_id")
        device = _row_dict(conn.execute("SELECT id, tenant_id, site_id, site, hostname FROM devices WHERE id = ?", (dev_id,)).fetchone())
        if not device:
            raise ValueError(f"{side} endpoint device does not exist")
        if (_text(device.get("tenant_id")) or "tenant-default") != tenant_id:
            raise ValueError(f"{side} endpoint device belongs to another tenant")
        if not _device_in_allowed_scopes(conn, device_id=dev_id, tenant_id=tenant_id, allowed_device_scopes=allowed_device_scopes):
            raise ValueError(f"{side} endpoint device is outside the allowed resource scope")
        interface = _row_dict(conn.execute("SELECT id, device_id, interface_name, if_index FROM interfaces WHERE id = ? AND device_id = ?", (if_id, dev_id)).fetchone())
        if not interface:
            raise ValueError(f"{side} endpoint interface does not belong to selected device")
        canon_idx = interface.get("if_index")
        if canon_idx is None:
            raise ValueError(f"{side} endpoint interface has no ifIndex")
        if if_index not in (None, "") and int(if_index) != int(canon_idx):
            raise ValueError(f"{side} endpoint ifIndex does not match CMDB")
        if_index = int(canon_idx)
        dev_site = _site_for_device(conn, device)
        dev_site_id = _text((dev_site or {}).get("id"))
        if site_id and dev_site_id and site_id != dev_site_id:
            raise ValueError(f"{side} endpoint device does not belong to selected site")
        if site_id and not dev_site_id and not _site_in_allowed_scopes(site_id, tenant_id, allowed_device_scopes):
            raise ValueError(f"{side} endpoint site is outside the allowed resource scope")
        if dev_site_id or not site_id:
            site_id, site = dev_site_id, dev_site
        if site and (_text(site.get("tenant_id")) or "tenant-default") != tenant_id:
            raise ValueError(f"{side} endpoint site belongs to another tenant")
    else:
        if dev_id or if_id or if_index not in (None, ""):
            raise ValueError(f"{side} unmanaged endpoint cannot contain a CMDB interface")
        if site_id and not _site_in_allowed_scopes(site_id, tenant_id, allowed_device_scopes):
            raise ValueError(f"{side} endpoint site is outside the allowed resource scope")
    return {
        "side": side, "endpoint_type": ep_type, "tenant_id": tenant_id, "site_id": site_id,
        "device_id": dev_id, "interface_id": if_id, "if_index": int(if_index) if if_index not in (None, "") else None,
        "site_name": _text(endpoint.get("site_name") or (site or {}).get("site_name")),
        "endpoint_name": _text(endpoint.get("endpoint_name") or (interface or {}).get("interface_name") or (device or {}).get("hostname")),
        "counter_orientation": orientation, "measurement_scope": scope, **ctx,
    }

def _endpoint_identity(endpoint: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(endpoint.get(k) if endpoint.get(k) not in (None, "") else None for k in _ENDPOINT_IDENTITY_FIELDS)

def _endpoint_measurement_identity(endpoint: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(endpoint.get(k) if endpoint.get(k) not in (None, "") else None for k in _ENDPOINT_MEASUREMENT_FIELDS)

def _persist_endpoint_versions(conn, *, link_id: str, tenant_id: str, endpoints: list[dict[str, Any]], actor_id: str, now: str) -> None:
    cur_rows = {_text(r["side"]): dict(r) for r in conn.execute(f"SELECT {_ENDPOINT_COLS} FROM wan_link_endpoints WHERE link_id = ? FOR UPDATE", (link_id,)).fetchall()}
    for ep in endpoints:
        side = ep["side"]
        cur = cur_rows.get(side)
        if cur is not None and _endpoint_identity(cur) == _endpoint_identity(ep):
            continue
        meas_changed = cur is None or _endpoint_measurement_identity(cur) != _endpoint_measurement_identity(ep)
        ep_vals = tuple(ep[k] for k in _ENDPOINT_IDENTITY_FIELDS)
        if cur:
            prev_ver = int(cur.get("binding_version") or 1)
            ver = prev_ver + 1
            m_ver = int(cur.get("measurement_binding_version") or prev_ver) + (1 if meas_changed else 0)
            conn.execute("UPDATE wan_link_endpoint_history SET valid_to = ? WHERE link_id = ? AND side = ? AND endpoint_version = ? AND valid_to IS NULL", (now, link_id, side, prev_ver))
            ep_id = _text(cur.get("id")) or str(uuid.uuid4())
            conn.execute("UPDATE wan_link_endpoints SET endpoint_type = ?, tenant_id = ?, site_id = ?, device_id = ?, interface_id = ?, if_index = ?, site_name = ?, endpoint_name = ?, counter_orientation = ?, measurement_scope = ?, endpoint_role = ?, management_domain = ?, vrf_name = ?, peer_ip = ?, vlan_id = ?, binding_version = ?, measurement_binding_version = ?, updated_at = ? WHERE link_id = ? AND side = ?", (ep["endpoint_type"], tenant_id, *ep_vals[1:], ver, m_ver, now, link_id, side))
        else:
            ver, m_ver, ep_id = 1, 1, str(uuid.uuid4())
            conn.execute("INSERT INTO wan_link_endpoints (id, link_id, side, endpoint_type, tenant_id, site_id, device_id, interface_id, if_index, site_name, endpoint_name, counter_orientation, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, created_at, updated_at, binding_version, measurement_binding_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (ep_id, link_id, side, ep["endpoint_type"], tenant_id, *ep_vals[1:], now, now, ver, m_ver))
        snap = {"id": ep_id, "link_id": link_id, "tenant_id": tenant_id, "side": side, "endpoint_version": ver, "measurement_binding_version": m_ver, **{k: ep.get(k) for k in _ENDPOINT_IDENTITY_FIELDS}}
        conn.execute(
            "INSERT INTO wan_link_endpoint_history (id, link_id, tenant_id, side, endpoint_version, measurement_binding_version, endpoint_type, site_id, device_id, interface_id, if_index, site_name, endpoint_name, counter_orientation, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, valid_from, valid_to, changed_by, snapshot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?::jsonb) ON CONFLICT (link_id, side, endpoint_version) DO NOTHING",
            (f"wan-endpoint-history-{uuid.uuid4().hex}", link_id, tenant_id, side, ver, m_ver, *ep_vals, now, _text(actor_id), json.dumps(snap, ensure_ascii=False)),
        )

def list_wan_circuit_endpoint_history(link_id: str, *, tenant_id: str | None) -> list[dict[str, Any]] | None:
    conn = get_db_connection()
    try:
        link = _row_dict(conn.execute("SELECT tenant_id FROM wan_links WHERE id = ?", (link_id,)).fetchone())
        if not link or (tenant_id and _text(link.get("tenant_id")) != tenant_id):
            return None
        rows = conn.execute("SELECT side, endpoint_version, measurement_binding_version, endpoint_type, site_id, device_id, interface_id, if_index, site_name, endpoint_name, counter_orientation, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, valid_from, valid_to, changed_by, snapshot FROM wan_link_endpoint_history WHERE link_id = ? AND tenant_id = ? ORDER BY side, endpoint_version DESC", (link_id, _text(link.get("tenant_id")))).fetchall()
        res = []
        for r in rows:
            item = dict(r)
            item["snapshot"] = _json_object(item.get("snapshot"))
            for f in _ENDPOINT_CONTEXT_FIELDS:
                item["snapshot"].setdefault(f, item.get(f) if f in {"vrf_name", "peer_ip", "vlan_id"} else "unknown")
            res.append(item)
        return res
    finally:
        conn.close()

def _current_endpoint_samples(conn, link_ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = conn.execute(f"SELECT {_SAMPLE_S_COLS} FROM wan_link_endpoints e JOIN LATERAL ({_LATEST_ENDPOINT_SAMPLE}) s ON TRUE WHERE e.link_id IN ({','.join('?' for _ in link_ids)})", tuple(link_ids)).fetchall()
    return {str(r["endpoint_id"]): dict(r) for r in rows}

def _freshness_seconds(item: dict[str, Any]) -> int:
    return max(180, int(_num(item.get("collection_interval_sec")) or 60) * 3)

def _sample_is_fresh(value: Any, now: datetime, freshness_seconds: int) -> bool:
    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return 0 <= (now - (at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at)).total_seconds() <= freshness_seconds

def _apply_health_status_reason(item: dict[str, Any]) -> dict[str, Any]:
    from services.wan_link_service import _compare_endpoint_traffic, _derive_interface_link_state
    now, fresh_sec = datetime.now(timezone.utc), _freshness_seconds(item)
    endpoints, samples, fresh = item.get("endpoints") or [], [], []
    for ep in endpoints:
        s = ep.get("current")
        if ep.get("endpoint_type") == "managed" and isinstance(s, dict):
            s["fresh"] = _sample_is_fresh(s.get("sampled_at"), now, fresh_sec)
            samples.append(s)
            if s["fresh"]:
                fresh.append({**s, "side": ep["side"]})
    health, transport, reason = _derive_interface_link_state(endpoints, fresh)
    if samples and not fresh:
        reason = "interface_status_stale"
    item.update(health_status=health, transport_status=transport, health_status_reason=reason or None, traffic_comparison=_compare_endpoint_traffic(fresh))
    if isinstance(item.get("current"), dict):
        item["current"].update(health_status=health, transport_status=transport, health_status_reason=reason or None)
    return item

def _detail(conn, link_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_LINK_L_COLS}, c.sampled_at AS current_sampled_at, c.download_bps AS current_download_bps, c.upload_bps AS current_upload_bps, c.download_util_pct AS current_download_util_pct, c.upload_util_pct AS current_upload_util_pct, c.admin_status AS current_admin_status, c.oper_status AS current_oper_status, c.collection_status AS current_collection_status, c.health_status AS current_health_status, c.active_alert_count AS current_active_alert_count, c.last_success_at AS current_last_success_at, c.z_admin_status AS current_z_admin_status, c.z_oper_status AS current_z_oper_status, c.transport_status AS current_transport_status, c.application_status AS current_application_status FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id WHERE l.id = ?",
        (link_id,),
    ).fetchone()
    item = _row_dict(row)
    if not item:
        return None
    current = {k.removeprefix("current_"): item.pop(k) for k in list(item) if k.startswith("current_")}
    current = {k: v for k, v in current.items() if v is not None}
    item["endpoints"] = [dict(r) for r in conn.execute(f"SELECT {_ENDPOINT_E_COLS}, d.hostname AS device_name, d.ip_address AS device_ip, CASE WHEN i.id IS NOT NULL THEN COALESCE(NULLIF(d.asset_id, ''), d.id) END AS asset_id, i.interface_name FROM wan_link_endpoints e LEFT JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id LEFT JOIN interfaces i ON i.id = e.interface_id AND i.device_id = d.id AND i.if_index = e.if_index WHERE e.link_id = ? ORDER BY e.side", (link_id,)).fetchall()]
    ep_samples = _current_endpoint_samples(conn, [link_id])
    for ep in item["endpoints"]:
        ep["current"] = ep_samples.get(str(ep["id"]))
    item["grafana_url"] = None if item.get("archived_at") else "/grafana/d/nexora-wan-circuits/nexora-wan-circuits?" + urlencode({"var-circuit": item["id"]})
    if current:
        current.update(contracted_download_bps=item.get("contracted_download_bps"), contracted_upload_bps=item.get("contracted_upload_bps"), endpoints=item["endpoints"])
        item["current"] = _apply_contract_utilization(current)
        for k in ("sampled_at", "download_bps", "upload_bps", "download_util_pct", "upload_util_pct", "admin_status", "oper_status", "z_admin_status", "z_oper_status", "transport_status", "application_status", "collection_status", "health_status", "active_alert_count", "last_success_at"):
            if k in item["current"]:
                item[k] = item["current"][k]
    else:
        item["current"] = None
    return _apply_health_status_reason(_apply_contract_utilization(item))

def _locked_endpoints(conn, link_id: str) -> dict[str, dict[str, Any]]:
    return {_text(r["side"]).upper(): dict(r) for r in conn.execute(f"SELECT {_ENDPOINT_COLS} FROM wan_link_endpoints WHERE link_id = ? FOR UPDATE", (link_id,)).fetchall()}

def _endpoints_by_side(endpoints: list[dict]) -> dict[str, dict]:
    if not isinstance(endpoints, list) or len(endpoints) != 2 or any(not isinstance(i, dict) for i in endpoints):
        raise ValueError("endpoints must contain exactly one A and one Z endpoint")
    by_side = {_text(i.get("side")).upper(): dict(i) for i in endpoints}
    if by_side.keys() != {"A", "Z"}:
        raise ValueError("endpoints must contain exactly one A and one Z endpoint")
    return by_side

def _validate_pair(conn, by_side: dict[str, dict], tenant_id: str, scopes: tuple[RackScope, ...] | None) -> list[dict[str, Any]]:
    return [_validate_endpoint(conn, by_side[s], side=s, tenant_id=tenant_id, allowed_device_scopes=scopes) for s in ("A", "Z")]

def _reset_measurement_status(conn, link_id: str, now: str) -> None:
    conn.execute("UPDATE wan_link_current_status SET download_bps = NULL, upload_bps = NULL, download_util_pct = NULL, upload_util_pct = NULL, admin_status = 'unknown', oper_status = 'unknown', health_status = 'unknown', transport_status = 'unknown', application_status = 'unknown', updated_at = ? WHERE link_id = ?", (now, link_id))

def save_wan_circuit(payload: dict, *, tenant_id: str, actor_id: str, link_id: str | None = None, allowed_device_scopes: tuple[RackScope, ...] | None = None) -> dict:
    conn, now = get_db_connection(), _now()
    try:
        req_tenant, existing = _text(tenant_id), None
        if link_id or payload.get("id"):
            link_id = _text(link_id or payload.get("id"))
            existing = _row_dict(conn.execute(f"SELECT {_LINK_COLS} FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
            if not existing:
                raise ValueError("WAN circuit not found")
            if existing.get("archived_at"):
                raise ValueError("Archived circuits cannot be edited")
        existing_eps = _locked_endpoints(conn, link_id) if existing else {}
        if "endpoints" in payload:
            raw_eps = payload["endpoints"]
        elif existing and existing_eps:
            raw_eps = [dict(existing_eps[s]) for s in ("A", "Z") if s in existing_eps]
            if (a_side := next((i for i in raw_eps if _text(i.get("side")).upper() == "A"), None)) is not None:
                for src, dst in (("site_id", "site_id"), ("site_name", "site_name"), ("device_id", "device_id"), ("interface_id", "interface_id"), ("if_index", "if_index"), ("interface_name", "endpoint_name"), ("measurement_scope", "measurement_scope"), ("direction_mode", "counter_orientation")):
                    if src in payload:
                        a_side[dst] = payload[src]
        else:
            src = existing or {}
            raw_eps = [
                {"side": "A", "endpoint_type": "managed", "site_id": payload.get("site_id", src.get("site_id")), "device_id": payload.get("device_id", src.get("device_id")), "interface_id": payload.get("interface_id", src.get("interface_id")), "if_index": payload.get("if_index", src.get("if_index")), "site_name": payload.get("site_name", src.get("site_name")), "endpoint_name": payload.get("interface_name", src.get("interface_name")), "counter_orientation": payload.get("direction_mode", src.get("direction_mode", "normal")), "measurement_scope": "shared_interface"},
                {"side": "Z", "endpoint_type": "unmanaged", "site_id": payload.get("site_id", src.get("site_id")), "site_name": payload.get("site_name", src.get("site_name"))},
            ]
        if not isinstance(raw_eps, list):
            raise ValueError("endpoints must be a list")
        by_side = _endpoints_by_side(raw_eps)
        for side, ep in by_side.items():
            for k, v in (existing_eps.get(side) or {}).items():
                ep.setdefault(k, v)
        a_dev_id = _text(by_side["A"].get("device_id"))
        a_dev = _row_dict(conn.execute("SELECT id, tenant_id FROM devices WHERE id = ?", (a_dev_id,)).fetchone()) if a_dev_id else None
        eff_tenant = req_tenant or (_text((a_dev or {}).get("tenant_id")) or "tenant-default")
        if existing and _text(existing.get("tenant_id")) != eff_tenant:
            raise ValueError("WAN circuit belongs to another tenant")
        endpoints = _validate_pair(conn, by_side, eff_tenant, allowed_device_scopes)
        a_ep = endpoints[0]
        prev_a = existing_eps.get("A") if existing else None
        meas_changed = prev_a is None or any(prev_a.get(k) != a_ep.get(k) for k in _ENDPOINT_MEASUREMENT_FIELDS)
        if _text(a_ep.get("tenant_id")) != eff_tenant:
            raise ValueError("A endpoint tenant does not match circuit tenant")
        expected = payload.get("expected_version", payload.get("expected_configuration_version", payload.get("configuration_version"))) if existing else None
        if existing and expected not in (None, "") and int(expected) != int(existing.get("configuration_version") or 1):
            raise ValueError("configuration_version_conflict")
        version = int(existing.get("configuration_version") or 0) + 1 if existing else 1
        req_site_id, ep_site_id = _text(payload.get("site_id")), _text(a_ep.get("site_id"))
        if req_site_id and ep_site_id and req_site_id != ep_site_id:
            raise ValueError("WAN circuit site_id must match the actual A endpoint site")
        if req_site_id and not ep_site_id and not _site_in_allowed_scopes(req_site_id, eff_tenant, allowed_device_scopes):
            raise ValueError("WAN circuit site is outside the allowed resource scope")
        site_id = req_site_id or ep_site_id
        site = _validate_site(conn, site_id, eff_tenant) if site_id else None
        c_payload = {**(existing or {}), **payload}
        for d in ("download", "upload"):
            if f"contracted_{d}_bps" not in payload and f"contracted_{d}_mbps" in payload:
                c_payload.pop(f"contracted_{d}_bps", None)
        down_bps, up_bps = _contract_bps(c_payload, "download"), _contract_bps(c_payload, "upload")
        link_id = link_id or _text(payload.get("id")) or f"wan-link-{uuid.uuid4().hex}"
        site_name = _text(payload.get("site_name") or (site or {}).get("site_name") or a_ep.get("site_name")) if "site_name" in payload else (_text(existing.get("site_name")) if existing else _text((site or {}).get("site_name") or a_ep.get("site_name")))
        link_type = _text(payload.get("link_type")) or (_text(existing.get("link_type")) if existing else "Internet")
        cls = _circuit_classification(payload, existing, link_type)
        values = {
            "id": link_id, "link_name": _text(_payload_value(payload, existing, "link_name", "")), "site_id": site_id, "site_name": site_name,
            "device_id": a_ep["device_id"], "interface_id": a_ep["interface_id"], "interface_name": a_ep["endpoint_name"], "if_index": a_ep["if_index"],
            "provider": _text(_payload_value(payload, existing, "provider", "")), "circuit_number": _text(_payload_value(payload, existing, "circuit_number", "")),
            "public_ip": _text(_payload_value(payload, existing, "public_ip", "")), "link_type": link_type, **cls,
            "link_role": _text(_payload_value(payload, existing, "link_role", "standalone") or "standalone"),
            "direction_mode": _text(_payload_value(payload, existing, "direction_mode", a_ep["counter_orientation"]) or a_ep["counter_orientation"] or "normal"),
            "contracted_download_bps": down_bps, "contracted_upload_bps": up_bps,
            "collection_interval_sec": int(_payload_value(payload, existing, "collection_interval_sec", 60) or 60),
            "timezone": _text(_payload_value(payload, existing, "timezone") or (site or {}).get("timezone") or "Asia/Shanghai"),
            "enabled": bool(_payload_value(payload, existing, "enabled", True)),
            "maintenance_window": _text(_payload_value(payload, existing, "maintenance_window", "")),
            "notes": _text(_payload_value(payload, existing, "notes", "")), "tenant_id": eff_tenant,
            "configuration_version": version, "created_at": _text(existing.get("created_at")) if existing else now, "updated_at": now,
        }
        if not values["link_name"]:
            raise ValueError("link_name is required")
        if values["link_role"] not in {"standalone", "primary", "backup", "load_balanced"}:
            raise ValueError("link_role must be standalone, primary, backup or load_balanced")
        if values["direction_mode"] not in {"normal", "reversed"}:
            raise ValueError("direction_mode must be normal or reversed")
        if existing and expected in (None, ""):
            allowed_legacy = {"link_name", "provider", "circuit_number", "contracted_download_bps", "contracted_upload_bps", "notes", "link_type", "configuration_version", "updated_at", "created_at"}
            if (any(_text(existing.get(f) or "unknown") != values[f] for f in _CIRCUIT_CLASSIFICATION_FIELDS)
                    or any(_endpoint_identity(existing_eps.get(s) or {}) != _endpoint_identity(ep) for s, ep in zip(("A", "Z"), endpoints))
                    or any(existing.get(f) != values[f] for f in ("link_role", "direction_mode"))
                    or any(f in existing and existing.get(f) != v and f not in allowed_legacy for f, v in values.items())):
                raise ValueError("configuration_version_required")
        cols = list(values)
        conn.execute(f"INSERT INTO wan_links ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)}) ON CONFLICT(id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols if c not in {'id', 'created_at'})}", tuple(values[c] for c in cols))
        _persist_endpoint_versions(conn, link_id=link_id, tenant_id=eff_tenant, endpoints=endpoints, actor_id=actor_id, now=now)
        if not existing or any(existing.get(k) != values[k] for k in ("contracted_download_bps", "contracted_upload_bps", "provider", "circuit_number")):
            snap = {k: values[k] for k in ("contracted_download_bps", "contracted_upload_bps", "provider", "circuit_number")}
            conn.execute("INSERT INTO wan_link_contract_history (id, link_id, tenant_id, configuration_version, contracted_download_bps, contracted_upload_bps, provider, circuit_number, effective_at, changed_by, snapshot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb)", (str(uuid.uuid4()), link_id, eff_tenant, version, down_bps, up_bps, values["provider"], values["circuit_number"], now, _text(actor_id), json.dumps(snap)))
        _ensure_alert_rules(conn, values, now)
        if meas_changed:
            _reset_measurement_status(conn, link_id, now)
        elif _measurement_scope({"endpoints": endpoints}) == "shared_interface":
            conn.execute("UPDATE wan_link_current_status SET download_util_pct = NULL, upload_util_pct = NULL, health_status = 'unknown', updated_at = ? WHERE link_id = ?", (now, link_id))
        else:
            conn.execute("UPDATE wan_link_current_status SET download_util_pct = CASE WHEN download_bps IS NULL THEN NULL ELSE download_bps * 100.0 / NULLIF(?, 0) END, upload_util_pct = CASE WHEN upload_bps IS NULL THEN NULL ELSE upload_bps * 100.0 / NULLIF(?, 0) END, updated_at = ? WHERE link_id = ?", (down_bps, up_bps, now, link_id))
        cls_before = {f: _text((existing or {}).get(f)) or "unknown" for f in _CIRCUIT_CLASSIFICATION_FIELDS}
        cls_after = {f: values[f] for f in _CIRCUIT_CLASSIFICATION_FIELDS}
        log_audit_event(event_type="wan_circuit_saved", category="monitoring", severity="info", status="completed", summary="WAN circuit configuration saved", actor_id=actor_id, target_type="wan_link", target_id=link_id, details={"tenant_id": eff_tenant, "configuration_version": version, "classification": cls_after}, before={"configuration_version": int(existing.get("configuration_version") or 0) if existing else None, "classification": cls_before if existing else None}, after={"configuration_version": version, "classification": cls_after}, conn=conn)
        conn.commit()
        return _detail(conn, link_id) or values
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _endpoint_scope_exclusion(scopes: tuple[RackScope, ...] | None) -> tuple[str, tuple[Any, ...]]:
    if scopes is None or (scopes and all(s.tenant_id is None and s.site_ids is None and s.device_group_ids is None for s in scopes)):
        return "", ()
    if not scopes:
        return "1 = 0", ()
    dev_cl, dev_p, t_mis, t_p, unm_cl, unm_p = ["scoped_device.id = e.device_id"], [], [], [], [], []
    for s in scopes:
        if s.tenant_id:
            dev_cl.append("COALESCE(NULLIF(scoped_device.tenant_id, ''), 'tenant-default') = ?")
            dev_p.append(s.tenant_id)
            t_mis.append("COALESCE(NULLIF(e.tenant_id, ''), 'tenant-default') <> ?")
            t_p.append(s.tenant_id)
        pred, prms = device_scope_predicate(s, device_alias="scoped_device")
        if pred:
            dev_cl.append(pred)
            dev_p.extend(prms)
        if s.site_ids is not None or s.device_group_ids is not None:
            sids = tuple(_text(v) for v in (s.site_ids or ()) if _text(v))
            if sids:
                unm_cl.append("e.site_id IN (" + ",".join("?" for _ in sids) + ")")
                unm_p.extend(sids)
            else:
                unm_cl.append("1 = 0")
    denied, params = [], []
    if t_mis:
        denied.append("(" + " OR ".join(t_mis) + ")")
        params.extend(t_p)
    ep_expr = "COALESCE(e.endpoint_type, CASE WHEN e.device_id IS NULL THEN 'unmanaged' ELSE 'managed' END)"
    denied.append(f"({ep_expr} = 'managed' AND NOT EXISTS (SELECT 1 FROM devices scoped_device WHERE {' AND '.join(dev_cl)}))")
    params.extend(dev_p)
    if unm_cl:
        denied.append(f"({ep_expr} = 'unmanaged' AND e.site_id IS NOT NULL AND NOT ({' AND '.join(unm_cl)}))")
        params.extend(unm_p)
    return f"NOT EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.link_id = l.id AND ({' OR '.join(denied)}))", tuple(params)

def _wan_overview_scope(tenant_id: str, site_ids: tuple[str, ...] | None, device_scopes: tuple[RackScope, ...] | None) -> tuple[list[str], list[Any]]:
    clauses, params = ["l.archived_at IS NULL"], []
    if tenant_id:
        clauses.append("l.tenant_id = ?")
        params.append(tenant_id)
    if site_ids is not None:
        if site_ids:
            clauses.append("l.site_id IN (" + ",".join("?" for _ in site_ids) + ")")
            params.extend(site_ids)
        else:
            clauses.append("1 = 0")
    ep_sql, ep_p = _endpoint_scope_exclusion(device_scopes)
    if ep_sql:
        clauses.append(ep_sql)
        params.extend(ep_p)
    if device_scopes and any(s.device_group_ids is not None or s.site_ids is not None for s in device_scopes):
        clauses.append("EXISTS (SELECT 1 FROM wan_link_endpoints e WHERE e.link_id = l.id AND e.tenant_id = l.tenant_id)")
    return clauses, params

def wan_overview_rows(conn, *, dimension: str = "", tenant_id: str = "", site_ids: tuple[str, ...] | None = None, device_scopes: tuple[RackScope, ...] | None = None) -> list:
    clauses, params = _wan_overview_scope(tenant_id, site_ids, device_scopes)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return conn.execute(
        f"""WITH grouped AS (
                 SELECT groups.dimension, groups.label, COUNT(*) AS count
                   FROM wan_links l {_CIRCUIT_HEALTH_JOIN}
                   CROSS JOIN LATERAL (VALUES
                       ('inventory', 'all', TRUE), ('inventory', 'enabled', l.enabled),
                       ('health', health.effective_health, l.enabled),
                       ('coverage', CASE WHEN health.fresh_count = 0 THEN 'none' WHEN health.fresh_count = health.managed_count THEN 'full' ELSE 'partial' END, l.enabled),
                       ('mode', CASE health.managed_count WHEN 2 THEN 'dual_endpoint' WHEN 1 THEN 'single_endpoint' ELSE 'probe_only' END, l.enabled),
                       ('provider', COALESCE(NULLIF(TRIM(l.provider), ''), 'unknown'), l.enabled),
                       ('site', COALESCE(NULLIF(l.site_id, ''), 'unknown'), l.enabled),
                       ('service_type', COALESCE(NULLIF(l.service_type, ''), 'unknown'), l.enabled),
                       ('role', COALESCE(NULLIF(l.link_role, ''), 'unknown'), l.enabled)
                   ) AS groups(dimension, label, included)
                   {where} {'AND' if where else 'WHERE'} groups.included AND (? = '' OR groups.dimension = ?)
                   GROUP BY groups.dimension, groups.label
             ) SELECT dimension, label, count FROM (
                 SELECT grouped.dimension, grouped.label, grouped.count, ROW_NUMBER() OVER (PARTITION BY dimension ORDER BY count DESC, label) AS rank FROM grouped
             ) ranked WHERE rank <= 25 ORDER BY dimension, rank""",
        (*params, dimension, dimension),
    ).fetchall()

def wan_overview_issues(conn, *, tenant_id: str, site_ids: tuple[str, ...] | None, device_scopes: tuple[RackScope, ...]) -> list:
    clauses, params = _wan_overview_scope(tenant_id, site_ids, device_scopes)
    return conn.execute(
        f"""SELECT l.id AS link_id, l.link_name, issue.event_id, issue.severity, issue.status, issue.started_at, issue.active_count
              FROM wan_links l JOIN LATERAL (
                  SELECT e.id AS event_id, e.severity, e.status, e.started_at,
                         COUNT(*) FILTER (WHERE e.status IN ('firing', 'acknowledged')) OVER () AS active_count
                    FROM wan_alert_events e WHERE e.link_id = l.id
                     AND (e.status IN ('firing', 'acknowledged') OR e.started_at >= CURRENT_TIMESTAMP - INTERVAL '24 hours')
                   ORDER BY (e.status IN ('firing', 'acknowledged')) DESC, e.started_at DESC, e.id LIMIT 1
              ) issue ON TRUE WHERE {' AND '.join(['l.enabled IS TRUE', *clauses])} ORDER BY issue.active_count DESC, issue.started_at DESC, l.id LIMIT 25""",
        tuple(params),
    ).fetchall()

def list_wan_circuits(*, tenant_id: str | None, page: int, page_size: int, keyword: str = "", site_id: str = "", site_ids: tuple[str, ...] | None = None, provider: str = "", health_status: str = "", monitoring_mode: str | None = None, endpoint_coverage: str | None = None, link_role: str = "", group_id: str = "", service_type: str = "", business_purpose: str = "", allowed_device_scopes: tuple[RackScope, ...] | None = None) -> dict:
    conn = get_db_connection()
    try:
        page, page_size = max(1, int(page)), max(1, min(100, int(page_size)))
        empty = {"items": [], "total": 0, "page": page, "page_size": page_size, "summary": {"total": 0, "healthy": 0, "risky": 0, "unknown": 0, "active_alerts": 0}}
        clauses, params = ["l.archived_at IS NULL"], []
        if tenant_id:
            clauses.append("l.tenant_id = ?")
            params.append(tenant_id)
        if site_ids is not None:
            norm_sites = tuple(_text(v) for v in site_ids if _text(v))
            if not norm_sites:
                return empty
            clauses.append("l.site_id IN (" + ",".join("?" for _ in norm_sites) + ")")
            params.extend(norm_sites)
        for col, val in (("l.site_id", site_id), ("l.provider", provider), ("health.effective_health", health_status)):
            if val:
                clauses.append(f"{col} = ?")
                params.append(val)
        if monitoring_mode:
            modes = {"probe_only": 0, "single_endpoint": 1, "dual_endpoint": 2}
            if monitoring_mode not in modes:
                raise ValueError("invalid monitoring_mode")
            clauses.append("health.managed_count = ?")
            params.append(modes[monitoring_mode])
        if endpoint_coverage:
            cov_sql = {"full": "health.managed_count > 0 AND health.fresh_count = health.managed_count", "partial": "health.fresh_count > 0 AND health.fresh_count < health.managed_count", "none": "health.fresh_count = 0"}
            if endpoint_coverage not in cov_sql:
                raise ValueError("invalid endpoint_coverage")
            clauses.append(cov_sql[endpoint_coverage])
        if link_role:
            if link_role not in {"standalone", "primary", "backup", "load_balanced"}:
                raise ValueError("link_role must be standalone, primary, backup or load_balanced")
            clauses.append("l.link_role = ?")
            params.append(link_role)
        if group_id:
            clauses.append("EXISTS (SELECT 1 FROM wan_link_group_members gm WHERE gm.link_id = l.id AND gm.group_id = ?)")
            params.append(group_id)
        if service_type:
            clauses.append("l.service_type = ?")
            params.append(_normalize_enum(service_type, WAN_SERVICE_TYPES, "service_type"))
        if business_purpose:
            clauses.append("l.business_purpose = ?")
            params.append(_normalize_enum(business_purpose, WAN_BUSINESS_PURPOSES, "business_purpose"))
        if keyword:
            clauses.append("(l.link_name LIKE ? OR l.provider LIKE ? OR l.circuit_number LIKE ? OR l.site_name LIKE ?)")
            params.extend([f"%{keyword}%"] * 4)
        ep_sql, ep_p = _endpoint_scope_exclusion(allowed_device_scopes)
        if ep_sql:
            clauses.append(ep_sql)
            params.extend(ep_p)
        where = "WHERE " + " AND ".join(clauses)
        h_join = _CIRCUIT_HEALTH_JOIN if health_status or monitoring_mode or endpoint_coverage else ""
        items = [dict(r) for r in conn.execute(f"SELECT {_LINK_L_COLS}, c.health_status, c.oper_status, c.collection_status, c.active_alert_count, c.sampled_at, c.download_bps, c.upload_bps, c.admin_status, c.z_admin_status, c.z_oper_status, c.transport_status, c.application_status FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id {h_join} {where} ORDER BY l.site_name, l.link_name LIMIT ? OFFSET ?", (*params, page_size, (page - 1) * page_size)).fetchall()]
        if items:
            ids = [str(i["id"]) for i in items]
            eps = conn.execute(f"SELECT {_ENDPOINT_COLS} FROM wan_link_endpoints WHERE link_id IN ({','.join('?' for _ in ids)}) ORDER BY link_id, side", tuple(ids)).fetchall()
            samples_by_ep = _current_endpoint_samples(conn, ids)
            eps_by_link: dict[str, list[dict[str, Any]]] = {}
            for er in eps:
                ep = {**dict(er), "current": samples_by_ep.get(str(er["id"]))}
                eps_by_link.setdefault(str(ep["link_id"]), []).append(ep)
            for item in items:
                item["endpoints"] = eps_by_link.get(str(item["id"]), [])
                _apply_health_status_reason(_apply_contract_utilization(item))
        summary = dict(conn.execute(f"SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE health.effective_health = 'healthy') AS healthy, COUNT(*) FILTER (WHERE health.effective_health = 'unavailable') AS risky, COUNT(*) FILTER (WHERE health.effective_health = 'unknown') AS unknown, COALESCE(SUM(c.active_alert_count), 0) AS active_alerts FROM wan_links l LEFT JOIN wan_link_current_status c ON c.link_id = l.id {_CIRCUIT_HEALTH_JOIN} {where}", tuple(params)).fetchone())
        return {"items": items, "total": int(summary["total"]), "page": page, "page_size": page_size, "summary": summary}
    finally:
        conn.close()

def get_wan_circuit(link_id: str, *, tenant_id: str | None, include_probe_evidence: bool = False) -> dict | None:
    from services.wan_nqa_service import link_results
    conn = get_db_connection()
    try:
        if tenant_id and not conn.execute("SELECT id FROM wan_links WHERE id = ? AND tenant_id = ?", (link_id, tenant_id)).fetchone():
            return None
        item = _detail(conn, link_id)
        if item:
            eff_t = str(item.get("tenant_id") or "tenant-default")
            item["nqa_results"] = link_results(conn, eff_t, link_id)
            slot = conn.execute("SELECT s.status, s.coverage_percent FROM wan_line_quality_slots s JOIN wan_link_sla_policies p ON p.link_id = s.link_id AND p.tenant_id = s.tenant_id WHERE s.tenant_id = ? AND s.link_id = ? AND s.configuration_version = ? AND s.policy_version = p.policy_version AND s.slot_start BETWEEN CURRENT_TIMESTAMP - INTERVAL '3 minutes' AND CURRENT_TIMESTAMP ORDER BY s.slot_start DESC, s.updated_at DESC LIMIT 1", (eff_t, link_id, int(item.get("configuration_version") or 1))).fetchone()
            item["probe_health"] = {"connectivity": slot["status"] if slot else "unknown", "coverage_percent": float(slot["coverage_percent"]) if slot and slot["coverage_percent"] is not None else None}
            if include_probe_evidence:
                item["probe_samples"] = _recent_probe_evidence(conn, eff_t, link_id, item)
        return item
    finally:
        conn.close()

def _recent_probe_evidence(conn, tenant_id: str, link_id: str, item: dict) -> list[dict]:
    from services.wan_line_probe_service import _load_contexts, _parse_datetime
    contexts = {r["context_id"]: r for r in _load_contexts(conn, link_id=link_id, tenant_id=tenant_id)}
    if not contexts:
        return []
    cols = "context_id, protocol, executor_type, executor_id, target_host, source_ip, vrf_name, execution_status, success, scheduled_at, finished_at, latency_ms, sent_count, received_count, packet_loss_percent, rtt_jitter_ms, error_type, path_status, evidence_version, path_expires_at, path_direction"
    rows = conn.execute(
        f"SELECT {cols} FROM (SELECT DISTINCT ON (s.context_id) s.context_id, s.protocol, s.executor_type, s.executor_id, s.target_host, s.source_ip, s.vrf_name, s.execution_status, s.success, s.scheduled_at, s.finished_at, s.latency_ms, s.sent_count, s.received_count, s.packet_loss_percent, s.rtt_jitter_ms, s.error_type, s.path_status, s.evidence_version, s.path_evidence ->> 'expires_at' AS path_expires_at, s.path_evidence ->> 'path_direction' AS path_direction FROM wan_line_probe_samples s WHERE s.tenant_id = ? AND s.link_id = ? AND s.scheduled_at >= ? AND s.context_id IN ({', '.join('?' for _ in contexts)}) ORDER BY s.context_id, s.scheduled_at DESC) recent ORDER BY scheduled_at DESC LIMIT 40",
        (tenant_id, link_id, datetime.now(timezone.utc) - timedelta(hours=24), *contexts),
    ).fetchall()
    now, res = datetime.now(timezone.utc), []
    for r in rows:
        s = dict(r)
        ctx = contexts[s["context_id"]]
        s["stale"] = not _sample_is_fresh(s["finished_at"], now, _freshness_seconds(item))
        if s["path_status"] == "verified":
            exp = _parse_datetime(s["path_expires_at"])
            if ctx["path_status"] != "verified" or s["evidence_version"] != ctx["evidence_version"]:
                s["path_status"] = "invalid"
            elif not exp or exp <= now or s["stale"]:
                s["path_status"] = "expired"
        res.append(s)
    return res

def get_wan_probe_history(link_id: str, *, tenant_id: str, source: str, series_id: str, history_minutes: int, end_at: datetime | None = None) -> dict | None:
    from services.wan_line_probe_service import _load_contexts
    end = end_at or datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    start = end - timedelta(minutes=history_minutes)
    step_m = 1 if history_minutes <= 120 else (5 if history_minutes <= 360 else 10)
    step = timedelta(minutes=step_m)
    conn = get_db_connection()
    try:
        if source == "nqa":
            b = conn.execute("SELECT b.sample_generation FROM wan_nqa_bindings b JOIN wan_link_endpoints e ON e.id = b.endpoint_id AND e.tenant_id = b.tenant_id AND e.link_id = b.link_id AND e.device_id = b.device_id AND e.measurement_binding_version = b.endpoint_version WHERE b.id = ? AND b.tenant_id = ? AND b.link_id = ?", (series_id, tenant_id, link_id)).fetchone()
            if not b:
                return None
            rows = conn.execute("SELECT sampled_at AS timestamp, rtt_ms AS latency_ms, packet_loss_percent, NULL AS rtt_jitter_ms, outcome AS status FROM wan_nqa_samples WHERE binding_id = ? AND generation = ? AND sampled_at >= ? AND sampled_at < ? ORDER BY sampled_at", (series_id, b["sample_generation"], start, end)).fetchall()
        else:
            if not any(c["context_id"] == series_id for c in _load_contexts(conn, link_id=link_id, tenant_id=tenant_id)):
                return None
            rows = conn.execute("SELECT scheduled_at AS timestamp, latency_ms, packet_loss_percent, rtt_jitter_ms, execution_status AS status FROM wan_line_probe_samples WHERE tenant_id = ? AND link_id = ? AND context_id = ? AND scheduled_at >= ? AND scheduled_at < ? ORDER BY scheduled_at", (tenant_id, link_id, series_id, start, end)).fetchall()
    finally:
        conn.close()
    buckets = {(r["timestamp"] - start) // step: dict(r) for r in rows}
    return {"points": [{"bucket_at": start + timedelta(minutes=off), **buckets.get(off // step_m, {})} for off in range(0, history_minutes, step_m)]}

def get_wan_circuit_evidence(circuit: dict, *, kind: str, side: str | None, event_id: str | None) -> dict | None:
    conn = get_db_connection()
    try:
        if kind == "event":
            ev = conn.execute("SELECT e.id, e.title, e.message, e.metric, e.severity, e.status, e.metric_value, e.threshold_value, e.started_at, e.last_seen_at, e.recovered_at FROM wan_alert_events e JOIN wan_links l ON l.id = e.link_id WHERE e.id = ? AND e.link_id = ? AND l.tenant_id = ?", (event_id, circuit["id"], circuit["tenant_id"])).fetchone()
            if not ev:
                return None
            audit = conn.execute("SELECT action, actor_name, created_at FROM wan_alert_event_audit WHERE event_id = ? ORDER BY created_at DESC LIMIT 20", (event_id,)).fetchall()
            maint = conn.execute("SELECT name, starts_at, ends_at FROM wan_maintenance_windows WHERE link_id = ? AND enabled IS TRUE AND deleted_at IS NULL AND COALESCE(recurrence, 'once') = 'once' AND starts_at <= ? AND ends_at >= ? ORDER BY starts_at DESC LIMIT 20", (circuit["id"], ev["recovered_at"] or ev["last_seen_at"], ev["started_at"])).fetchall()
            return {"record": dict(ev), "audit": [dict(r) for r in audit], "maintenance": [dict(r) for r in maint]}
        ep = next((e for e in circuit.get("endpoints", []) if e["side"] == side and e["endpoint_type"] == "managed"), None)
        if not ep:
            return None
        params = (ep["id"], circuit["id"], circuit["tenant_id"], ep["device_id"], ep["binding_version"])
        bind = "e.id = ? AND e.link_id = ? AND e.tenant_id = ? AND e.device_id = ? AND e.binding_version = ?"
        if kind == "device":
            rec = conn.execute(f"SELECT d.id, d.hostname, d.vendor, d.model, d.platform, d.role, e.site_name, d.snmp_collection_enabled FROM wan_link_endpoints e JOIN devices d ON d.id = e.device_id AND d.tenant_id = e.tenant_id WHERE {bind}", params).fetchone()
            return {"record": dict(rec)} if rec else None
        rec = conn.execute(f"SELECT i.id, i.interface_name, i.description, i.if_index, i.speed, i.interface_role, e.measurement_scope, e.counter_orientation, e.vrf_name FROM wan_link_endpoints e JOIN interfaces i ON i.id = e.interface_id AND i.device_id = e.device_id AND i.if_index = e.if_index WHERE {bind} AND e.interface_id = ? AND e.measurement_binding_version = ?", (*params, ep["interface_id"], ep["measurement_binding_version"])).fetchone()
        if not rec:
            return None
        samples = conn.execute("SELECT sampled_at, collection_status, admin_status, oper_status, download_bps, upload_bps, in_errors, out_errors, in_discards, out_discards FROM wan_endpoint_samples WHERE tenant_id = ? AND link_id = ? AND endpoint_id = ? AND measurement_binding_version = ? AND sampled_at <= CURRENT_TIMESTAMP ORDER BY sampled_at DESC LIMIT 20", (circuit["tenant_id"], circuit["id"], ep["id"], ep["measurement_binding_version"])).fetchall()
        return {"record": dict(rec), "samples": [dict(r) for r in samples]}
    finally:
        conn.close()

def list_wan_link_options_scoped(**kwargs: Any) -> dict[str, Any]:
    from services.wan_link_service import list_wan_link_options
    return list_wan_link_options(**kwargs)

def upsert_wan_circuit_sla_policy(link_id: str, payload: dict, *, tenant_id: str, actor_id: str) -> dict:
    conn, now = get_db_connection(), _now()
    try:
        link = _row_dict(conn.execute("SELECT id, tenant_id FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        link_t = _text(link.get("tenant_id")) or "tenant-default"
        eff_t = _text(tenant_id) or link_t
        if eff_t != link_t:
            raise ValueError("WAN circuit belongs to another tenant")
        cur = _row_dict(conn.execute("SELECT link_id, tenant_id, policy_version, policy_json, updated_by, updated_at FROM wan_link_sla_policies WHERE link_id = ? FOR UPDATE", (link_id,)).fetchone())
        exp = payload.get("expected_version", payload.get("expected_policy_version", payload.get("policy_version")))
        if cur and exp in (None, ""):
            raise ValueError("policy_version_required")
        cur_v = int(cur.get("policy_version") or 0) if cur else 0
        if exp not in (None, "") and int(exp) != cur_v:
            raise ValueError("policy_version_conflict")
        policy = {**_SLA_POLICY_DEFAULTS, **(_json_object(cur.get("policy_json")) if cur else {}), **{k: v for k, v in payload.items() if k not in {"policy_version", "expected_policy_version", "expected_version"}}}
        try:
            policy["availability_target_pct"], policy["minimum_coverage_pct"] = float(policy["availability_target_pct"]), float(policy["minimum_coverage_pct"])
            policy["minimum_rtt_samples"], policy["minimum_loss_packets"] = int(policy["minimum_rtt_samples"]), int(policy["minimum_loss_packets"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid SLA policy numeric value") from exc
        if not 0 <= policy["availability_target_pct"] <= 100 or not 0 <= policy["minimum_coverage_pct"] <= 100:
            raise ValueError("SLA policy percentages must be between 0 and 100")
        if policy["minimum_rtt_samples"] < 0 or policy["minimum_loss_packets"] < 0:
            raise ValueError("SLA policy minimum samples must be non-negative")
        if policy.get("availability_rule") not in {"any_success", "all_success"}:
            raise ValueError("availability_rule must be any_success or all_success")
        for opt in ("latency_target_ms", "loss_target_pct"):
            if policy.get(opt) not in (None, ""):
                try:
                    policy[opt] = float(policy[opt])
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"invalid SLA policy {opt}") from exc
        policy["maintenance_excluded"] = bool(policy.get("maintenance_excluded", False))
        ver, p_json = cur_v + 1, json.dumps(policy, ensure_ascii=False)
        conn.execute("INSERT INTO wan_link_sla_policies (link_id, tenant_id, policy_version, policy_json, updated_by, updated_at) VALUES (?, ?, ?, ?::jsonb, ?, ?) ON CONFLICT(link_id) DO UPDATE SET tenant_id = excluded.tenant_id, policy_version = excluded.policy_version, policy_json = excluded.policy_json, updated_by = excluded.updated_by, updated_at = excluded.updated_at", (link_id, eff_t, ver, p_json, _text(actor_id), now))
        conn.execute("INSERT INTO wan_link_sla_policy_history (id, link_id, tenant_id, policy_version, policy_json, changed_by, created_at) VALUES (?, ?, ?, ?, ?::jsonb, ?, ?)", (str(uuid.uuid4()), link_id, eff_t, ver, p_json, _text(actor_id), now))
        conn.commit()
        return {"link_id": link_id, "tenant_id": eff_t, "policy_version": ver, "policy": policy, "updated_by": _text(actor_id), "updated_at": now}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def get_wan_circuit_sla(link_id: str, *, tenant_id: str | None, window: str = "24h") -> dict | None:
    conn = get_db_connection()
    try:
        link = _row_dict(conn.execute("SELECT id, tenant_id, service_type, business_purpose FROM wan_links WHERE id = ?", (link_id,)).fetchone())
        if not link or (tenant_id and _text(link.get("tenant_id")) != tenant_id):
            return None
        eps = [dict(r) for r in conn.execute("SELECT side, endpoint_type, measurement_scope, endpoint_role, management_domain, vrf_name, peer_ip, vlan_id, site_id, device_id, interface_id FROM wan_link_endpoints WHERE link_id = ? ORDER BY side", (link_id,)).fetchall()]
        reason = "shared_interface_not_path_evidence" if any(r.get("side") == "A" and r.get("measurement_scope") == "shared_interface" for r in eps) else "path_evidence_unavailable"
        p_row = _row_dict(conn.execute("SELECT policy_version, policy_json, updated_by, updated_at FROM wan_link_sla_policies WHERE link_id = ?", (link_id,)).fetchone())
        return {
            "link_id": link_id, "tenant_id": _text(link.get("tenant_id")), "window": _text(window) or "24h",
            "service_type": _text(link.get("service_type")) or "unknown", "business_purpose": _text(link.get("business_purpose")) or "unknown",
            "endpoints": eps, "status": "insufficient_data", "reason_code": reason, "availability_pct": None,
            "latency_ms": None, "packet_loss_pct": None, "jitter_ms": None,
            "availability": {"value": None, "lower_bound": None, "upper_bound": None}, "coverage_pct": None,
            "slots": 0, "window_start": None, "window_end": None, "reason": reason,
            "evidence": {"source": None, "sample_count": 0, "path_proven": False},
            "policy_version": int(p_row["policy_version"]) if p_row else None, "policy": _json_object(p_row.get("policy_json")) if p_row else None,
        }
    finally:
        conn.close()

def replace_wan_circuit_endpoints(link_id: str, endpoints: list[dict], *, expected_version: int, tenant_id: str, actor_id: str, allowed_device_scopes: tuple[RackScope, ...] | None = None) -> dict:
    conn, now = get_db_connection(), _now()
    try:
        link = _row_dict(conn.execute(f"SELECT {_LINK_COLS} FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        eff_t = _text(tenant_id) or _text(link.get("tenant_id"))
        if eff_t != _text(link.get("tenant_id")):
            raise ValueError("WAN circuit belongs to another tenant")
        if int(expected_version) != int(link.get("configuration_version") or 1):
            raise ValueError("configuration_version_conflict")
        by_side, cur_by_side = _endpoints_by_side(endpoints), _locked_endpoints(conn, link_id)
        for s, ep in by_side.items():
            if cur := cur_by_side.get(s):
                for f in _ENDPOINT_CONTEXT_FIELDS:
                    ep.setdefault(f, cur.get(f))
        validated = _validate_pair(conn, by_side, eff_t, allowed_device_scopes)
        a_ep, prev_a = validated[0], cur_by_side.get("A")
        meas_changed = prev_a is None or any(prev_a.get(k) != a_ep.get(k) for k in _ENDPOINT_MEASUREMENT_FIELDS)
        next_v = int(link.get("configuration_version") or 1) + 1
        conn.execute("UPDATE wan_links SET device_id = ?, interface_id = ?, interface_name = ?, if_index = ?, site_id = ?, site_name = ?, direction_mode = ?, configuration_version = ?, updated_at = ? WHERE id = ?", (a_ep["device_id"], a_ep["interface_id"], a_ep["endpoint_name"], a_ep["if_index"], a_ep["site_id"], a_ep["site_name"], a_ep["counter_orientation"], next_v, now, link_id))
        _persist_endpoint_versions(conn, link_id=link_id, tenant_id=eff_t, endpoints=validated, actor_id=actor_id, now=now)
        if meas_changed:
            _reset_measurement_status(conn, link_id, now)
        log_audit_event(event_type="wan_circuit_endpoints_replaced", category="monitoring", severity="info", status="completed", summary="WAN circuit endpoints replaced", actor_id=actor_id, target_type="wan_link", target_id=link_id, details={"tenant_id": eff_t, "configuration_version": next_v, "sides": ["A", "Z"], "measurement_changed": meas_changed}, before={"configuration_version": link.get("configuration_version"), "endpoints": [{"side": s, **{f: cur_by_side[s].get(f) for f in _ENDPOINT_IDENTITY_FIELDS}} for s in ("A", "Z") if s in cur_by_side]}, after={"configuration_version": next_v, "endpoints": validated}, conn=conn)
        conn.commit()
        return _detail(conn, link_id) or {"id": link_id, "configuration_version": next_v}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def archive_wan_circuit(link_id: str, *, tenant_id: str, actor_id: str) -> dict:
    conn, now = get_db_connection(), _now()
    try:
        link = _row_dict(conn.execute(f"SELECT {_LINK_COLS} FROM wan_links WHERE id = ? FOR UPDATE", (link_id,)).fetchone())
        if not link:
            raise ValueError("WAN circuit not found")
        eff_t = _text(tenant_id) or _text(link.get("tenant_id"))
        if eff_t != _text(link.get("tenant_id")):
            raise ValueError("WAN circuit belongs to another tenant")
        if link.get("archived_at"):
            conn.commit()
            return link
        next_v = int(link.get("configuration_version") or 1) + 1
        conn.execute("UPDATE wan_links SET enabled = FALSE, archived_at = ?, configuration_version = ?, updated_at = ? WHERE id = ?", (now, next_v, now, link_id))
        log_audit_event(event_type="wan_circuit_archived", category="monitoring", severity="info", status="completed", summary="WAN circuit archived", actor_id=actor_id, target_type="wan_link", target_id=link_id, details={"tenant_id": eff_t, "configuration_version": next_v}, before={"enabled": bool(link.get("enabled")), "configuration_version": link.get("configuration_version")}, after={"enabled": False, "archived_at": now, "configuration_version": next_v}, conn=conn)
        conn.commit()
        return _detail(conn, link_id) or {"id": link_id, "enabled": False, "archived_at": now, "configuration_version": next_v}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

__all__ = [
    "save_wan_circuit", "list_wan_circuits", "list_wan_link_options_scoped", "get_wan_circuit", "get_wan_circuit_sla",
    "upsert_wan_circuit_sla_policy", "replace_wan_circuit_endpoints", "list_wan_circuit_endpoint_history", "archive_wan_circuit",
]
