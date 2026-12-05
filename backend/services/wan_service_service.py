"""Tenant-scoped logical WAN services, separate from physical circuit health."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from database import get_db_connection


_DEFAULT_TENANT_ID = "tenant-default"
_SERVICE_TYPES = {
    "unknown", "l3vpn", "l2vpn", "sdwan_overlay", "ipsec_vpn", "cloud_private", "other",
}
_SERVICE_STATUSES = {"active", "inactive", "retired"}
_ENDPOINT_ROLES = {
    "unknown", "ce", "pe", "internet_edge", "isp_gateway", "wan_edge", "dc_edge", "cloud_gateway", "handoff",
}
_MEMBERSHIP_ROLES = {"transport", "access", "primary", "backup", "other"}
_PATH_SCOPES = {"ce_pe", "ce_ce", "end_to_end"}
_PATH_STATUS_COUNTS = (
    "path_healthy_services", "path_degraded_services", "path_unhealthy_services", "path_unknown_services",
)


class WanServiceVersionConflictError(RuntimeError):
    """Raised when a service update is based on a stale configuration version."""

    def __init__(self, expected_version: int, actual_version: int):
        self.expected_version = expected_version
        self.actual_version = actual_version
        super().__init__(
            f"WAN service configuration version conflict: expected {expected_version}, current {actual_version}"
        )


class WanServiceScopeError(PermissionError):
    """Raised when a service mutation crosses the caller's tenant/site scope."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _row_dict(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _normalized_sites(site_ids: tuple[str, ...] | list[str] | None) -> tuple[str, ...] | None:
    if site_ids is None:
        return None
    return tuple(sorted({str(value).strip() for value in site_ids if str(value).strip()}))


def _scope_clauses(
    *,
    tenant_id: str,
    site_ids: tuple[str, ...] | list[str] | None,
    alias: str = "s",
) -> tuple[list[str], list[Any]]:
    """Build a complete-service visibility filter, never a partial projection."""
    clauses: list[str] = []
    params: list[Any] = []
    tenant = str(tenant_id or "").strip()
    if tenant:
        clauses.append(f"{alias}.tenant_id = ?")
        params.append(tenant)

    sites = _normalized_sites(site_ids)
    if sites is not None:
        if not sites:
            return ["FALSE"], []
        marks = ",".join("?" for _ in sites)
        clauses.extend(
            [
                f"(SELECT COUNT(*) FROM wan_service_endpoints e "
                f"WHERE e.tenant_id = {alias}.tenant_id AND e.service_id = {alias}.id) >= 2",
                f"NOT EXISTS (SELECT 1 FROM wan_service_endpoints e "
                f"WHERE e.tenant_id = {alias}.tenant_id AND e.service_id = {alias}.id "
                f"AND (e.site_id = '' OR e.site_id NOT IN ({marks})))",
                f"NOT EXISTS (SELECT 1 FROM wan_service_circuit_members m "
                f"JOIN wan_links l ON l.id = m.circuit_id AND l.tenant_id = m.tenant_id "
                f"WHERE m.tenant_id = {alias}.tenant_id AND m.service_id = {alias}.id "
                f"AND (COALESCE(l.site_id, '') = '' OR l.site_id NOT IN ({marks})))",
            ]
        )
        params.extend(sites)
        params.extend(sites)
    return clauses, params


_SERVICE_FROM = """
    FROM wan_services s
    LEFT JOIN LATERAL (
        SELECT COUNT(*)::INTEGER AS endpoint_count
          FROM wan_service_endpoints e
         WHERE e.tenant_id = s.tenant_id AND e.service_id = s.id
    ) endpoint_summary ON TRUE
    LEFT JOIN LATERAL (
        SELECT COUNT(*)::INTEGER AS member_count
          FROM wan_service_circuit_members m
         WHERE m.tenant_id = s.tenant_id AND m.service_id = s.id
    ) member_summary ON TRUE
    LEFT JOIN LATERAL (
        SELECT evidence.status, evidence.reason, evidence.observed_at,
               evidence.path_scope, evidence.source,
               evidence.freshness_window_sec
          FROM wan_service_path_evidence evidence
         WHERE evidence.tenant_id = s.tenant_id
           AND evidence.service_id = s.id
           AND evidence.configuration_version = s.configuration_version
           AND evidence.sample_quality = 'valid'
         ORDER BY evidence.observed_at DESC, evidence.created_at DESC, evidence.id DESC
         LIMIT 1
    ) service_path_evidence ON TRUE
"""

_SERVICE_SELECT = """
    SELECT s.*,
           COALESCE(endpoint_summary.endpoint_count, 0) AS endpoint_count,
           COALESCE(member_summary.member_count, 0) AS member_count,
           CASE
             WHEN service_path_evidence.status IS NULL THEN 'unknown'
             WHEN service_path_evidence.observed_at > CURRENT_TIMESTAMP + INTERVAL '30 seconds' THEN 'unknown'
             WHEN service_path_evidence.observed_at < CURRENT_TIMESTAMP
                    - service_path_evidence.freshness_window_sec * INTERVAL '1 second' THEN 'unknown'
             ELSE service_path_evidence.status
           END AS service_path_status,
           CASE
             WHEN service_path_evidence.status IS NULL THEN 'insufficient_data'
             WHEN service_path_evidence.observed_at > CURRENT_TIMESTAMP + INTERVAL '30 seconds' THEN 'future_evidence'
             WHEN service_path_evidence.observed_at < CURRENT_TIMESTAMP
                    - service_path_evidence.freshness_window_sec * INTERVAL '1 second' THEN 'stale_evidence'
             WHEN service_path_evidence.status = 'unknown' AND COALESCE(service_path_evidence.reason, '') = '' THEN 'insufficient_data'
             ELSE COALESCE(service_path_evidence.reason, '')
           END AS service_path_reason,
           service_path_evidence.observed_at AS service_path_last_observed_at,
           service_path_evidence.path_scope AS service_path_scope,
           service_path_evidence.source AS service_path_evidence_source,
           service_path_evidence.freshness_window_sec AS service_path_freshness_window_sec
"""


def _service_item(conn, service_id: str, tenant_id: str, site_ids=None) -> dict[str, Any] | None:
    clauses, params = _scope_clauses(tenant_id=tenant_id, site_ids=site_ids)
    clauses.append("s.id = ?")
    params.append(str(service_id))
    where = " AND ".join(clauses) if clauses else "TRUE"
    row = conn.execute(_SERVICE_SELECT + _SERVICE_FROM + f" WHERE {where}", tuple(params)).fetchone()
    item = _row_dict(row)
    if item is None:
        return None
    item["configuration_version"] = int(item.get("configuration_version") or 1)
    item["endpoint_count"] = int(item.get("endpoint_count") or 0)
    item["member_count"] = int(item.get("member_count") or 0)
    item["service_path_status"] = str(item.get("service_path_status") or "unknown")
    item["service_path_reason"] = str(item.get("service_path_reason") or "insufficient_data")
    return item


def _service_overview_from_rows(rows: list[dict[str, Any]]) -> dict[str, int]:
    summary = {
        "total_services": len(rows),
        "active_services": 0,
        "inactive_services": 0,
        "retired_services": 0,
        "path_healthy_services": 0,
        "path_degraded_services": 0,
        "path_unhealthy_services": 0,
        "path_unknown_services": 0,
    }
    for row in rows:
        lifecycle = str(row.get("status") or "active")
        if lifecycle in {"active", "inactive", "retired"}:
            summary[f"{lifecycle}_services"] += 1
        path_status = str(row.get("service_path_status") or "unknown")
        count_key = f"path_{path_status}_services"
        if count_key in _PATH_STATUS_COUNTS:
            summary[count_key] += 1
        else:
            summary["path_unknown_services"] += 1
    return summary


def list_wan_services(
    *,
    page: int = 1,
    page_size: int = 20,
    tenant_id: str = "",
    site_ids: tuple[str, ...] | list[str] | None = None,
    keyword: str = "",
    service_type: str = "",
    status: str = "",
) -> dict[str, Any]:
    """List complete logical services visible in the supplied tenant/site scope."""
    page = max(1, int(page))
    page_size = max(1, min(100, int(page_size)))
    conn = get_db_connection()
    try:
        clauses, params = _scope_clauses(tenant_id=tenant_id, site_ids=site_ids)
        if keyword:
            token = f"%{str(keyword).strip()}%"
            clauses.append("(s.name ILIKE ? OR s.service_code ILIKE ? OR s.description ILIKE ?)")
            params.extend((token, token, token))
        if service_type:
            if service_type not in _SERVICE_TYPES:
                raise ValueError("service_type is not supported")
            clauses.append("s.service_type = ?")
            params.append(service_type)
        if status:
            if status not in _SERVICE_STATUSES:
                raise ValueError("status must be active, inactive or retired")
            clauses.append("s.status = ?")
            params.append(status)
        where = " AND ".join(clauses) if clauses else "TRUE"
        count = int(
            conn.execute(
                f"SELECT COUNT(*) FROM wan_services s WHERE {where}", tuple(params)
            ).fetchone()[0]
        )
        rows = conn.execute(
            _SERVICE_SELECT
            + _SERVICE_FROM
            + f" WHERE {where} ORDER BY s.name, s.id LIMIT ? OFFSET ?",
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()
        items = [_row_dict(row) or {} for row in rows]
        summary_rows = conn.execute(
            _SERVICE_SELECT + _SERVICE_FROM + f" WHERE {where}", tuple(params)
        ).fetchall()
        summary = _service_overview_from_rows([_row_dict(row) or {} for row in summary_rows])
        return {
            "items": items,
            "total": count,
            "summary": summary,
            "page": page,
            "page_size": page_size,
            "pages": max(1, (count + page_size - 1) // page_size),
        }
    finally:
        conn.close()


def get_wan_service(
    service_id: str,
    *,
    tenant_id: str = "",
    site_ids: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any] | None:
    """Return service configuration only when its entire topology is in scope."""
    conn = get_db_connection()
    try:
        item = _service_item(conn, service_id, tenant_id, site_ids)
        if item is None:
            return None
        item["endpoints"] = [
            _row_dict(row) or {}
            for row in conn.execute(
                """SELECT e.id, e.endpoint_key, e.endpoint_role, e.endpoint_type, e.site_id,
                          COALESCE(NULLIF(s.site_name, ''), e.site_id) AS site_name,
                          e.endpoint_name, e.device_id, e.interface_id, e.if_index,
                          e.created_at, e.updated_at
                     FROM wan_service_endpoints e
                     LEFT JOIN sites s ON s.id = e.site_id AND s.tenant_id = e.tenant_id
                    WHERE e.tenant_id = ? AND e.service_id = ?
                    ORDER BY e.endpoint_key""",
                (item["tenant_id"], item["id"]),
            ).fetchall()
        ]
        item["members"] = [
            _row_dict(row) or {}
            for row in conn.execute(
                """SELECT m.circuit_id, m.membership_role, m.sort_order, m.added_at,
                          m.added_by, l.link_name, l.site_id, l.site_name, l.provider
                     FROM wan_service_circuit_members m
                     JOIN wan_links l ON l.id = m.circuit_id AND l.tenant_id = m.tenant_id
                    WHERE m.tenant_id = ? AND m.service_id = ?
                    ORDER BY m.sort_order, m.circuit_id""",
                (item["tenant_id"], item["id"]),
            ).fetchall()
        ]
        return item
    finally:
        conn.close()


def get_wan_service_overview(
    *, tenant_id: str = "", site_ids: tuple[str, ...] | list[str] | None = None
) -> dict[str, int]:
    """Count services by lifecycle and independent service-path status."""
    conn = get_db_connection()
    try:
        clauses, params = _scope_clauses(tenant_id=tenant_id, site_ids=site_ids)
        where = " AND ".join(clauses) if clauses else "TRUE"
        rows = conn.execute(
            _SERVICE_SELECT + _SERVICE_FROM + f" WHERE {where}", tuple(params)
        ).fetchall()
        return _service_overview_from_rows([_row_dict(row) or {} for row in rows])
    finally:
        conn.close()


def get_wan_service_sla(
    service_id: str,
    *,
    tenant_id: str = "",
    site_ids: tuple[str, ...] | list[str] | None = None,
    hours: int = 24,
    path_scope: str = "",
) -> dict[str, Any] | None:
    """Return SLA as unavailable and expose service-path evidence separately.

    Path samples are operational observations, not policy-based SLA compliance.
    """
    if path_scope and path_scope not in _PATH_SCOPES:
        raise ValueError("path_scope must be ce_pe, ce_ce or end_to_end")
    duration_hours = max(1, min(24 * 365, int(hours)))
    conn = get_db_connection()
    try:
        item = _service_item(conn, service_id, tenant_id, site_ids)
        if item is None:
            return None
        cutoff = _iso(_now() - timedelta(hours=duration_hours))
        clauses = [
            "tenant_id = ?",
            "service_id = ?",
            "configuration_version = ?",
            "sample_quality = 'valid'",
            "observed_at >= ?",
        ]
        params: list[Any] = [item["tenant_id"], item["id"], item["configuration_version"], cutoff]
        if path_scope:
            clauses.append("path_scope = ?")
            params.append(path_scope)
        where = " AND ".join(clauses)
        count = int(
            conn.execute(
                f"SELECT COUNT(*) FROM wan_service_path_evidence WHERE {where}", tuple(params)
            ).fetchone()[0]
        )
        rows = conn.execute(
            f"""SELECT id, path_scope, status AS path_status, reason AS path_reason,
                       source, observed_at,
                       freshness_window_sec, latency_ms, packet_loss_percent, evidence_json
                  FROM wan_service_path_evidence
                 WHERE {where}
                 ORDER BY observed_at DESC, created_at DESC, id DESC
                 LIMIT 100""",
            tuple(params),
        ).fetchall()
        samples = [_row_dict(row) or {} for row in rows]
        for sample in samples:
            sample["is_stale"] = _evidence_is_stale(sample)
            sample["is_future_dated"] = _evidence_is_future_dated(sample)
            sample["effective_path_status"] = "unknown" if sample["is_stale"] or sample["is_future_dated"] else str(sample.get("path_status") or "unknown")
            sample["effective_path_reason"] = (
                "future_evidence" if sample["is_future_dated"]
                else "stale_evidence" if sample["is_stale"]
                else str(sample.get("path_reason") or "insufficient_data")
            )
        latest = samples[0] if samples else None
        path_status = str((latest or {}).get("path_status") or "unknown")
        path_reason = str((latest or {}).get("path_reason") or "insufficient_data")
        if latest:
            path_status = str(latest["effective_path_status"])
            path_reason = str(latest["effective_path_reason"])
        return {
            "service_id": item["id"],
            "configuration_version": item["configuration_version"],
            "sla_status": "insufficient_data",
            "sla_reason": "policy_and_coverage_unavailable",
            "latest_path_status": path_status,
            "latest_path_reason": path_reason,
            "path_scope": (latest or {}).get("path_scope") or (path_scope or None),
            "last_observed_at": (latest or {}).get("observed_at"),
            "evidence_count": count,
            "window_hours": duration_hours,
            "samples": samples,
        }
    finally:
        conn.close()


def _evidence_is_stale(evidence: dict[str, Any]) -> bool:
    observed_at = evidence.get("observed_at")
    if observed_at is None:
        return True
    if isinstance(observed_at, datetime):
        observed = observed_at
    else:
        try:
            observed = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return True
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    try:
        freshness = max(1, int(evidence.get("freshness_window_sec") or 300))
    except (TypeError, ValueError, OverflowError):
        freshness = 300
    return observed < _now() - timedelta(seconds=freshness)


def _evidence_is_future_dated(evidence: dict[str, Any]) -> bool:
    observed_at = evidence.get("observed_at")
    if observed_at is None:
        return False
    if isinstance(observed_at, datetime):
        observed = observed_at
    else:
        try:
            observed = datetime.fromisoformat(str(observed_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return True
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    return observed > _now() + timedelta(seconds=30)


def _validate_site(conn, site_id: str, tenant_id: str) -> dict[str, Any]:
    site = _row_dict(
        conn.execute(
            """SELECT id, site_code, site_name, COALESCE(NULLIF(tenant_id, ''), ?) AS tenant_id
                 FROM sites WHERE id = ?""",
            (_DEFAULT_TENANT_ID, site_id),
        ).fetchone()
    )
    if not site:
        raise ValueError(f"Site {site_id!r} does not exist")
    if str(site.get("tenant_id") or _DEFAULT_TENANT_ID) != tenant_id:
        raise ValueError(f"Site {site_id!r} does not belong to tenant {tenant_id!r}")
    return site


def _site_is_allowed(site_id: str, site_ids) -> bool:
    sites = _normalized_sites(site_ids)
    return sites is None or site_id in sites


def _normalize_endpoint(conn, value: Any, tenant_id: str, site_ids) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("Each endpoint must be an object")
    endpoint_key = str(value.get("endpoint_key") or "").strip()
    if not endpoint_key or len(endpoint_key) > 128:
        raise ValueError("endpoint_key is required and must be at most 128 characters")
    site_id = str(value.get("site_id") or "").strip()
    if not site_id:
        raise ValueError(f"Endpoint {endpoint_key!r} requires site_id")
    site = _validate_site(conn, site_id, tenant_id)
    if not _site_is_allowed(site_id, site_ids):
        raise WanServiceScopeError(f"Endpoint {endpoint_key!r} is outside the authorized site scope")

    device_id = str(value.get("device_id") or "").strip()
    interface_id = str(value.get("interface_id") or "").strip()
    supplied_if_index = value.get("if_index")
    has_identity = bool(device_id or interface_id or supplied_if_index not in (None, ""))
    endpoint_type = str(value.get("endpoint_type") or ("managed" if has_identity else "unmanaged")).strip().lower()
    if endpoint_type not in {"managed", "unmanaged"}:
        raise ValueError("endpoint_type must be managed or unmanaged")
    canonical_if_index: int | None = None
    if has_identity or endpoint_type == "managed":
        if not device_id or not interface_id:
            raise ValueError(f"Managed endpoint {endpoint_key!r} requires device_id and interface_id")
        device = _row_dict(
            conn.execute(
                """SELECT id, tenant_id, site_id, site
                     FROM devices WHERE id = ?""",
                (device_id,),
            ).fetchone()
        )
        if not device:
            raise ValueError(f"Endpoint {endpoint_key!r} device does not exist")
        if str(device.get("tenant_id") or _DEFAULT_TENANT_ID) != tenant_id:
            raise ValueError(f"Endpoint {endpoint_key!r} device belongs to another tenant")
        device_site_id = str(device.get("site_id") or "").strip()
        device_site_name = str(device.get("site") or "").strip()
        possible_site_values = {
            str(site.get("id") or "").strip(),
            str(site.get("site_code") or "").strip(),
            str(site.get("site_name") or "").strip(),
        }
        if (device_site_id and device_site_id not in possible_site_values) or (
            device_site_name and device_site_name not in possible_site_values
        ):
            raise ValueError(f"Endpoint {endpoint_key!r} device is not assigned to site {site_id!r}")
        interface = _row_dict(
            conn.execute(
                """SELECT id, device_id, if_index, interface_name
                     FROM interfaces WHERE id = ? AND device_id = ?""",
                (interface_id, device_id),
            ).fetchone()
        )
        if not interface:
            raise ValueError(f"Endpoint {endpoint_key!r} interface does not belong to the selected device")
        try:
            canonical_if_index = int(interface.get("if_index"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Endpoint {endpoint_key!r} interface has no valid ifIndex") from exc
        if canonical_if_index <= 0:
            raise ValueError(f"Endpoint {endpoint_key!r} interface has no valid ifIndex")
        if supplied_if_index not in (None, ""):
            try:
                requested_if_index = int(supplied_if_index)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Endpoint {endpoint_key!r} if_index must be a positive integer") from exc
            if requested_if_index != canonical_if_index:
                raise ValueError(f"Endpoint {endpoint_key!r} if_index does not match the selected interface")
        if endpoint_type == "unmanaged":
            endpoint_type = "managed"
    role = str(value.get("endpoint_role") or "unknown").strip().lower()
    if role not in _ENDPOINT_ROLES:
        raise ValueError("endpoint_role is not supported")
    return {
        "endpoint_key": endpoint_key,
        "endpoint_role": role,
        "endpoint_type": endpoint_type,
        "site_id": site_id,
        "endpoint_name": str(value.get("endpoint_name") or "").strip(),
        "device_id": device_id or None,
        "interface_id": interface_id or None,
        "if_index": canonical_if_index,
    }


def _normalize_endpoints(conn, values: Any, tenant_id: str, site_ids) -> list[dict[str, Any]]:
    if not isinstance(values, list):
        raise ValueError("endpoints must be a list containing at least two endpoints")
    endpoints = [_normalize_endpoint(conn, value, tenant_id, site_ids) for value in values]
    if not 2 <= len(endpoints) <= 100:
        raise ValueError("A WAN service requires between 2 and 100 endpoints")
    endpoint_keys = [item["endpoint_key"] for item in endpoints]
    if len(set(endpoint_keys)) != len(endpoint_keys):
        raise ValueError("endpoint_key values must be unique within a service")
    return sorted(endpoints, key=lambda item: item["endpoint_key"])


def _normalize_members(conn, values: Any, tenant_id: str, site_ids) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("members must be a list")
    members: list[dict[str, Any]] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, str):
            value = {"circuit_id": value}
        if not isinstance(value, dict):
            raise ValueError("Each service member must be an object or circuit ID")
        circuit_id = str(value.get("circuit_id") or value.get("link_id") or "").strip()
        if not circuit_id:
            raise ValueError("Each service member requires circuit_id")
        if circuit_id in seen:
            raise ValueError(f"Circuit {circuit_id!r} appears more than once")
        seen.add(circuit_id)
        link = _row_dict(
            conn.execute(
                """SELECT id, tenant_id, site_id, link_name, site_name, provider
                     FROM wan_links WHERE id = ?""",
                (circuit_id,),
            ).fetchone()
        )
        if not link:
            raise ValueError(f"WAN circuit {circuit_id!r} does not exist")
        if str(link.get("tenant_id") or _DEFAULT_TENANT_ID) != tenant_id:
            raise ValueError(f"WAN circuit {circuit_id!r} belongs to another tenant")
        circuit_site_id = str(link.get("site_id") or "").strip()
        if not _site_is_allowed(circuit_site_id, site_ids):
            raise WanServiceScopeError(f"WAN circuit {circuit_id!r} is outside the authorized site scope")
        role = str(value.get("membership_role") or "transport").strip().lower()
        if role not in _MEMBERSHIP_ROLES:
            raise ValueError("membership_role is not supported")
        try:
            sort_order = int(value.get("sort_order") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("sort_order must be a non-negative integer") from exc
        if sort_order < 0:
            raise ValueError("sort_order must be a non-negative integer")
        members.append({"circuit_id": circuit_id, "membership_role": role, "sort_order": sort_order})
    return sorted(members, key=lambda item: (item["sort_order"], item["circuit_id"]))


def _load_endpoints(conn, tenant_id: str, service_id: str) -> list[dict[str, Any]]:
    return [
        _row_dict(row) or {}
        for row in conn.execute(
            """SELECT endpoint_key, endpoint_role, endpoint_type, site_id, endpoint_name,
                      device_id, interface_id, if_index
                 FROM wan_service_endpoints
                WHERE tenant_id = ? AND service_id = ?
                ORDER BY endpoint_key""",
            (tenant_id, service_id),
        ).fetchall()
    ]


def _load_members(conn, tenant_id: str, service_id: str) -> list[dict[str, Any]]:
    return [
        _row_dict(row) or {}
        for row in conn.execute(
            """SELECT circuit_id, membership_role, sort_order
                 FROM wan_service_circuit_members
                WHERE tenant_id = ? AND service_id = ?
                ORDER BY sort_order, circuit_id""",
            (tenant_id, service_id),
        ).fetchall()
    ]


def _snapshot(service_values: dict[str, Any], endpoints: list[dict[str, Any]], members: list[dict[str, Any]]) -> str:
    return json.dumps(
        {"service": service_values, "endpoints": endpoints, "members": members},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def upsert_wan_service(
    payload: dict[str, Any],
    service_id: str | None = None,
    *,
    tenant_id: str = "",
    site_ids: tuple[str, ...] | list[str] | None = None,
    actor_id: str = "",
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Create/update a logical service with version checking and scope validation."""
    if not isinstance(payload, dict):
        raise ValueError("service payload must be an object")
    effective_tenant = str(tenant_id or payload.get("tenant_id") or _DEFAULT_TENANT_ID).strip()
    if not effective_tenant:
        raise ValueError("tenant_id is required")
    target_id = str(service_id or payload.get("id") or f"wan-service-{uuid.uuid4().hex}").strip()
    expected = expected_version if expected_version is not None else payload.get("expected_version")
    if expected not in (None, ""):
        try:
            expected = int(expected)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("expected_version must be a non-negative integer") from exc
        if expected < 0:
            raise ValueError("expected_version must be a non-negative integer")
    else:
        expected = None

    conn = get_db_connection()
    now = _iso()
    try:
        # Lock the row before comparing versions so concurrent saves cannot
        # silently overwrite one another.
        existing_row = conn.execute(
            "SELECT * FROM wan_services WHERE id = ? AND tenant_id = ? FOR UPDATE",
            (target_id, effective_tenant),
        ).fetchone()
        existing = _row_dict(existing_row)
        if existing:
            visible = _service_item(conn, target_id, effective_tenant, site_ids)
            if visible is None:
                raise WanServiceScopeError("WAN service is outside the authorized site scope")
            current_version = int(existing.get("configuration_version") or 1)
            if expected is not None and expected != current_version:
                raise WanServiceVersionConflictError(expected, current_version)
            next_version = current_version + 1
        else:
            # Do not reveal whether another tenant owns a colliding service ID.
            id_owner = conn.execute(
                "SELECT tenant_id FROM wan_services WHERE id = ?",
                (target_id,),
            ).fetchone()
            if id_owner is not None:
                raise WanServiceScopeError("WAN service not found")
            if expected not in (None, 0):
                raise WanServiceVersionConflictError(expected, 0)
            next_version = 1

        name = str(payload.get("name") or (existing or {}).get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        service_code = str(payload.get("service_code") or (existing or {}).get("service_code") or target_id).strip()
        service_type = str(payload.get("service_type") or (existing or {}).get("service_type") or "unknown").strip().lower()
        if service_type not in _SERVICE_TYPES:
            raise ValueError("service_type is not supported")
        status = str(payload.get("status") or (existing or {}).get("status") or "active").strip().lower()
        if status not in _SERVICE_STATUSES:
            raise ValueError("status must be active, inactive or retired")
        description = str(payload.get("description") if "description" in payload else (existing or {}).get("description") or "")
        actor = str(actor_id or payload.get("actor_id") or "").strip()
        created_at = str((existing or {}).get("created_at") or now)
        created_by = str((existing or {}).get("created_by") or actor)

        if "endpoints" in payload:
            endpoints = _normalize_endpoints(conn, payload.get("endpoints"), effective_tenant, site_ids)
        elif existing:
            endpoints = _load_endpoints(conn, effective_tenant, target_id)
            if not 2 <= len(endpoints) <= 100:
                raise ValueError("A WAN service requires between 2 and 100 endpoints")
            # Revalidate preserved endpoint identities against current CMDB.
            endpoints = _normalize_endpoints(conn, endpoints, effective_tenant, site_ids)
        else:
            raise ValueError("at least two service endpoints are required")

        if "members" in payload:
            members = _normalize_members(conn, payload.get("members"), effective_tenant, site_ids)
        elif existing:
            members = _normalize_members(conn, _load_members(conn, effective_tenant, target_id), effective_tenant, site_ids)
        else:
            members = []

        service_values = {
            "tenant_id": effective_tenant,
            "service_code": service_code,
            "name": name,
            "service_type": service_type,
            "description": description,
            "status": status,
            "configuration_version": next_version,
            "created_at": created_at,
            "updated_at": now,
            "created_by": created_by,
            "updated_by": actor,
        }
        if existing:
            conn.execute(
                """UPDATE wan_services
                      SET service_code = ?, name = ?, service_type = ?, description = ?, status = ?,
                          configuration_version = ?, updated_at = ?, updated_by = ?
                    WHERE tenant_id = ? AND id = ?""",
                (
                    service_code, name, service_type, description, status, next_version,
                    now, actor, effective_tenant, target_id,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO wan_services (
                       id, tenant_id, service_code, name, service_type, description, status,
                       configuration_version, created_at, updated_at, created_by, updated_by
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    target_id, effective_tenant, service_code, name, service_type, description,
                    status, next_version, created_at, now, created_by, actor,
                ),
            )

        conn.execute(
            "DELETE FROM wan_service_endpoints WHERE tenant_id = ? AND service_id = ?",
            (effective_tenant, target_id),
        )
        for endpoint in endpoints:
            conn.execute(
                """INSERT INTO wan_service_endpoints (
                       id, tenant_id, service_id, endpoint_key, endpoint_role, endpoint_type, site_id,
                       endpoint_name, device_id, interface_id, if_index, created_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    f"wan-service-endpoint-{uuid.uuid4().hex}", effective_tenant, target_id,
                    endpoint["endpoint_key"], endpoint["endpoint_role"], endpoint["endpoint_type"],
                    endpoint["site_id"], endpoint["endpoint_name"], endpoint["device_id"],
                    endpoint["interface_id"], endpoint["if_index"], now, now,
                ),
            )
        conn.execute(
            "DELETE FROM wan_service_circuit_members WHERE tenant_id = ? AND service_id = ?",
            (effective_tenant, target_id),
        )
        for member in members:
            conn.execute(
                """INSERT INTO wan_service_circuit_members (
                       tenant_id, service_id, circuit_id, membership_role, sort_order, added_at, added_by
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    effective_tenant, target_id, member["circuit_id"], member["membership_role"],
                    member["sort_order"], now, actor,
                ),
            )

        snapshot = _snapshot(service_values, endpoints, members)
        conn.execute(
            """INSERT INTO wan_service_configuration_history (
                   id, tenant_id, service_id, configuration_version, changed_by, changed_at, snapshot
               ) VALUES (?, ?, ?, ?, ?, ?, ?::jsonb)""",
            (f"wan-service-history-{uuid.uuid4().hex}", effective_tenant, target_id, next_version, actor, now, snapshot),
        )
        conn.commit()
        result = get_wan_service(target_id, tenant_id=effective_tenant, site_ids=site_ids)
        if result is None:
            raise RuntimeError("Saved WAN service is not visible in the authorized site scope")
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = [
    "WanServiceScopeError",
    "WanServiceVersionConflictError",
    "get_wan_service",
    "get_wan_service_overview",
    "get_wan_service_sla",
    "list_wan_services",
    "upsert_wan_service",
]
