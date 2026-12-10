from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
import asyncio
import heapq
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from pydantic import BaseModel, Field, model_validator

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from api.users import validate_session_token
from core.rbac import enforce_resource_scope, require_role, resource_action_allowed
from core.tenant_policy import tenant_scope_for_user
from database import get_db_connection, fetch_interface_data, fetch_interface_data_for_devices
from services.audit_service import log_audit_event
from services.device_health_service import annotate_devices_with_health, build_health_overview, load_devices_for_health
from services.collection_status_service import collection_status_summary, list_collection_status
from services.collection_diagnostics_service import diagnose_device_collection
from services.snmp_hardware_status_service import (
    current_hardware_component_statuses,
    summarize_hardware_component_statuses as _summarize_hardware_component_statuses,
)
from services.snmp_counter_service import serialize_counter_value
from services.monitoring_incident_service import (
    append_incident_timeline,
    assign_incident,
    get_incident,
    get_incident_impact,
    list_incidents,
    recommend_incident_playbooks,
    update_incident_status,
)
from services.metric_provider import extract_instant_metric_value, provider_from_environment
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate

router = APIRouter()
logger = logging.getLogger(__name__)


def _serialize_api_counters(item: dict[str, Any], fields: tuple[str, ...]) -> None:
    invalid_fields: list[str] = []
    for field in fields:
        value = item.get(field)
        if value is not None:
            serialized = serialize_counter_value(value)
            item[field] = serialized
            if serialized is None:
                invalid_fields.append(field)
    if invalid_fields:
        if item.get('counter_quality') not in {'suspicious_uniform', 'stale', 'partial'}:
            item['counter_quality'] = 'invalid'
        item['counter_quality_reason'] = 'counter value is not exactly representable: ' + ', '.join(invalid_fields)


def _require_monitoring_session(request: Request) -> dict:
    auth = request.headers.get('Authorization', '')
    token = auth.replace('Bearer ', '') if auth.startswith('Bearer ') else ''
    session = validate_session_token(token)
    if not session:
        raise HTTPException(status_code=401, detail='Not authenticated')
    return session


def _monitoring_scope(conn, user: Any) -> RackScope:
    """Resolve asset visibility for a device-backed monitoring operation."""
    if not isinstance(user, dict):
        # Keep direct legacy helper callers independent from FastAPI Depends.
        return RackScope()
    return allowed_resource_scope(conn, user, 'asset', 'view')


def _monitoring_scope_predicate(
    scope: RackScope,
    *,
    device_alias: str = 'd',
) -> tuple[str, tuple[Any, ...]]:
    predicate, params = device_scope_predicate(scope, device_alias=device_alias)
    clauses = [predicate] if predicate else []
    values = list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({device_alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return ' AND '.join(clauses), tuple(values)


def _monitoring_tenant_scope(
    user: Any,
    *,
    device_alias: str | None = None,
    conn=None,
) -> tuple[str, tuple[Any, ...]]:
    """Return the device visibility predicate used by legacy monitoring SQL."""
    owned_connection = conn is None and isinstance(user, dict)
    scope_conn = get_db_connection() if owned_connection else conn
    try:
        scope = _monitoring_scope(scope_conn, user) if scope_conn is not None else RackScope()
        predicate, params = _monitoring_scope_predicate(scope, device_alias=device_alias or 'd')
        return (f' AND ({predicate})' if predicate else ''), params
    finally:
        if owned_connection and scope_conn is not None:
            scope_conn.close()

_SERVER_PLATFORMS = {'linux', 'ubuntu', 'centos', 'debian', 'redhat'}


def _is_virtual_interface_name(name: object) -> bool:
    """Return whether an interface is a virtual/system interface.

    The SNMP collector already applies the same physical-interface policy, but
    the realtime API also has to protect the UI from historical rows written
    by older collectors (for example ``InLoopBack0`` and
    ``Register-Tunnel0``).  Filtering at read time removes those stale rows
    without deleting telemetry history.
    """
    lowered = str(name or '').strip().casefold()
    if not lowered:
        return True
    return (
        lowered.startswith(('lo', 'loopback', 'inloopback', 'vl', 'vlan', 'tu', 'tunnel'))
        or 'tunnel' in lowered
        or any(skip in lowered for skip in ('null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0'))
    )

_OVERVIEW_CACHE_TTL_SECONDS = 30
_overview_cache_lock = threading.Lock()
_overview_cache: dict[tuple[str, str], dict[str, Any]] = {}
_overview_inflight: dict[tuple[str, str], threading.Event] = {}


def _monitoring_tenant_id(user: Any) -> str | None:
    return tenant_scope_for_user(user)


def _assert_monitoring_device_visible(conn, device_id: str, user: Any) -> None:
    scope = _monitoring_scope(conn, user)
    scope_predicate, scope_params = _monitoring_scope_predicate(scope, device_alias='d')
    where_parts = ['d.id = ?']
    params: list[Any] = [device_id]
    if scope_predicate:
        where_parts.append(scope_predicate)
        params.extend(scope_params)
    row = conn.execute(
        f"SELECT 1 FROM devices d WHERE {' AND '.join(where_parts)}",
        tuple(params),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Device not found')


def _assert_monitoring_incident_visible(conn, incident_id: str, user: Any) -> None:
    scope = _monitoring_scope(conn, user)
    if scope.tenant_id is None and scope.site_ids is None and scope.device_group_ids is None:
        return
    primary_predicate, primary_params = _monitoring_scope_predicate(scope, device_alias='primary_device')
    related_predicate, related_params = _monitoring_scope_predicate(scope, device_alias='related_device')
    primary_filter = f' AND {primary_predicate}' if primary_predicate else ''
    related_filter = f' AND {related_predicate}' if related_predicate else ''
    row = conn.execute(
        f"""
        SELECT i.id
          FROM monitoring_incidents i
         WHERE i.id = ?
           AND i.primary_device_id IS NOT NULL
           AND EXISTS (
               SELECT 1 FROM devices primary_device
                WHERE primary_device.id = i.primary_device_id
                  {primary_filter}
           )
           AND NOT EXISTS (
               SELECT 1
                 FROM monitoring_incident_alerts ia
                 JOIN alert_events a ON a.id = ia.alert_id
                WHERE ia.incident_id = i.id
                  AND (a.device_id IS NULL OR NOT EXISTS (
                      SELECT 1 FROM devices related_device
                       WHERE related_device.id = a.device_id
                         {related_filter}
                  ))
           )
        """,
        (incident_id, *primary_params, *related_params),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Incident not found')


def _filter_monitoring_incident_impact(conn, impact: dict[str, Any], scope: RackScope) -> dict[str, Any]:
    """Remove topology neighbors and business details outside device scope."""
    if scope.tenant_id is None and scope.site_ids is None and scope.device_group_ids is None:
        return impact
    nodes = [item for item in impact.get('nodes') or [] if isinstance(item, dict)]
    candidate_ids = sorted({str(item.get('id') or '').strip() for item in nodes if item.get('id')})
    if candidate_ids:
        scope_sql, scope_params = _monitoring_scope_predicate(scope, device_alias='d')
        placeholders = ','.join('?' for _ in candidate_ids)
        where = [f'd.id IN ({placeholders})']
        params: list[Any] = list(candidate_ids)
        if scope_sql:
            where.append(scope_sql)
            params.extend(scope_params)
        visible_rows = conn.execute(
            f"SELECT d.id, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AS site_id "
            "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
            f"WHERE {' AND '.join(where)}",
            tuple(params),
        ).fetchall()
        visible_ids = {str(row['id']) for row in visible_rows}
        visible_site_ids = {str(row['site_id']) for row in visible_rows if row['site_id']}
    else:
        visible_ids = set()
        visible_site_ids = set()

    filtered_nodes = [item for item in nodes if str(item.get('id') or '') in visible_ids]
    filtered_links = [
        item for item in impact.get('links') or []
        if isinstance(item, dict)
        and str(item.get('source_device_id') or '') in visible_ids
        and str(item.get('target_device_id') or '') in visible_ids
    ]
    impact['nodes'] = filtered_nodes
    impact['links'] = filtered_links
    summary = impact.setdefault('summary', {})
    summary['topology_nodes'] = len(filtered_nodes)
    summary['related_links'] = len(filtered_links)
    summary['topology_available'] = bool(filtered_links)
    inference = impact.get('inference')
    if isinstance(inference, dict) and str(inference.get('candidate_device_id') or '') not in visible_ids:
        inference.update({'candidate_device_id': None, 'candidate_hostname': None, 'candidate_score': None})

    business_impact = impact.get('business_impact')
    if isinstance(business_impact, dict):
        if visible_site_ids:
            placeholders = ','.join('?' for _ in visible_site_ids)
            site_rows = conn.execute(
                f"SELECT id, site_name FROM sites WHERE id IN ({placeholders})",
                tuple(sorted(visible_site_ids)),
            ).fetchall()
            visible_site_names = {
                str(value)
                for row in site_rows
                for value in (row['id'], row['site_name'])
                if value
            }
        else:
            visible_site_names = set()
        business_impact['sites'] = [
            value for value in business_impact.get('sites') or []
            if str(value) in visible_site_names
        ]
        business_impact['contacts'] = [
            item for item in business_impact.get('contacts') or []
            if isinstance(item, dict) and str(item.get('site_id') or '') in visible_site_ids
        ]
        # The service returns these aggregates without their source site IDs;
        # they cannot be safely split across the remaining authorized sites.
        business_impact['services'] = []
        business_impact['business_units'] = []
        business_impact['owners'] = []
    return impact


class MonitoringIncidentStatusRequest(BaseModel):
    status: Literal['acknowledged', 'investigating'] = 'acknowledged'


class MonitoringIncidentAssignRequest(BaseModel):
    assignee: str = Field(min_length=1, max_length=120)


class MonitoringIncidentPlaybookExecuteRequest(BaseModel):
    scenario_id: str = Field(min_length=1, max_length=160)
    variables: dict[str, Any] = Field(default_factory=dict)


@router.get('/monitoring/collection-status')
def monitoring_collection_status(
    device_id: Optional[str] = Query(default=None),
    site_id: Optional[str] = Query(default=None),
    collector: Optional[str] = Query(default=None),
    user=require_role('Viewer'),
):
    """Return secret-free collector health for monitoring and topology UIs."""
    conn = get_db_connection()
    try:
        scope = _monitoring_scope(conn, user)
    finally:
        conn.close()
    if device_id:
        conn = get_db_connection()
        try:
            _assert_monitoring_device_visible(conn, device_id, user)
        finally:
            conn.close()
    items = list_collection_status(
        device_id=device_id,
        site_id=site_id,
        collector=collector,
        tenant_id=scope.tenant_id,
        site_ids=scope.site_ids,
        device_group_ids=scope.device_group_ids,
    )
    return {
        'items': items,
        'summary': collection_status_summary(
            site_id=site_id,
            tenant_id=scope.tenant_id,
            site_ids=scope.site_ids,
            device_group_ids=scope.device_group_ids,
        ),
    }


@router.get('/monitoring/device/{device_id}/collection-status')
def monitoring_device_collection_status(device_id: str, user=require_role('Viewer')):
    conn = get_db_connection()
    try:
        _assert_monitoring_device_visible(conn, device_id, user)
        scope = _monitoring_scope(conn, user)
    finally:
        conn.close()
    items = list_collection_status(
        device_id=device_id,
        tenant_id=scope.tenant_id,
        site_ids=scope.site_ids,
        device_group_ids=scope.device_group_ids,
    )
    return {
        'device_id': device_id,
        'items': items,
    }


@router.post('/monitoring/device/{device_id}/diagnostics')
async def monitoring_device_diagnostics(
    device_id: str,
    request: Request,
    incident_id: Optional[str] = Query(default=None),
    _user=require_role('Operator'),
):
    user = _user or _require_monitoring_session(request)
    conn = get_db_connection()
    try:
        if incident_id:
            _assert_monitoring_incident_visible(conn, incident_id, user)
        _assert_monitoring_device_visible(conn, device_id, user)
    finally:
        conn.close()
    result = await diagnose_device_collection(device_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Device not found')
    if incident_id:
        actor = str(_require_monitoring_session(request).get('username') or 'system').strip() or 'system'
        conn = get_db_connection()
        try:
            append_incident_timeline(
                conn,
                incident_id,
                'diagnostics_completed',
                actor,
                f'Collection diagnostics completed for {result.get("hostname") or device_id}',
                {'device_id': device_id, 'status': result.get('status'), 'checks': result.get('checks') or {}},
            )
            conn.commit()
        finally:
            conn.close()
    return result


def _parse_json(value, default):
    try:
        return json.loads(value) if value else default
    except Exception:
        return default


def _as_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _align_bucket_range(start_dt: datetime, end_dt: datetime, step_seconds: int) -> tuple[datetime, datetime]:
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    aligned_start_ts = ((start_ts + step_seconds - 1) // step_seconds) * step_seconds
    aligned_end_ts = (end_ts // step_seconds) * step_seconds
    return (
        datetime.fromtimestamp(aligned_start_ts, tz=timezone.utc),
        datetime.fromtimestamp(aligned_end_ts, tz=timezone.utc),
    )


def _fill_missing_time_buckets(rows: list[dict], start_dt: datetime, end_dt: datetime, step_seconds: int) -> list[dict]:
    if step_seconds <= 0:
        return rows
    aligned_start, aligned_end = _align_bucket_range(start_dt, end_dt, step_seconds)
    if aligned_start > aligned_end:
        return []

    metric_keys = [
        'total_in_bps',
        'total_out_bps',
        'peak_bw_in_pct',
        'peak_bw_out_pct',
        'total_in_pkts',
        'total_out_pkts',
        'total_errors',
        'total_drops',
        'total_crc_errors',
    ]
    rows_by_ts = {str(r.get('ts_minute')): r for r in rows if r.get('ts_minute')}

    filled: list[dict] = []
    cursor = aligned_start
    while cursor <= aligned_end:
        key = cursor.replace(microsecond=0).isoformat()
        existing = rows_by_ts.get(key)
        if existing is not None:
            filled.append(existing)
        else:
            point = {'ts_minute': key}
            for metric_key in metric_keys:
                point[metric_key] = None
            filled.append(point)
        cursor += timedelta(seconds=step_seconds)
    return filled


def _downsample_network_series(rows: list[dict], bucket_seconds: int) -> list[dict]:
    """Database-agnostic time bucketing for rows returned by PostgreSQL."""
    if bucket_seconds <= 60:
        return rows
    buckets: dict[int, list[dict]] = {}
    for row in rows:
        raw_ts = row.get('ts_minute')
        if not raw_ts:
            continue
        try:
            parsed = datetime.fromisoformat(str(raw_ts).replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        bucket = (int(parsed.timestamp()) // bucket_seconds) * bucket_seconds
        buckets.setdefault(bucket, []).append(row)

    average_keys = ('total_in_bps', 'total_out_bps')
    max_keys = ('peak_bw_in_pct', 'peak_bw_out_pct')
    sum_keys = ('total_in_pkts', 'total_out_pkts', 'total_errors', 'total_drops', 'total_crc_errors')
    result: list[dict] = []
    for bucket, points in sorted(buckets.items()):
        item: dict[str, object] = {
            'ts_minute': datetime.fromtimestamp(bucket, tz=timezone.utc).replace(microsecond=0).isoformat()
        }
        for key in average_keys:
            values = [float(point[key]) for point in points if point.get(key) is not None]
            item[key] = sum(values) / len(values) if values else None
        for key in max_keys:
            values = [float(point[key]) for point in points if point.get(key) is not None]
            item[key] = max(values) if values else None
        for key in sum_keys:
            values = [int(point[key]) for point in points if point.get(key) is not None]
            item[key] = sum(values) if values else None
        result.append(item)
    return result


@router.get('/monitoring/search-devices')
def search_online_devices(
    q: str = Query(default='', min_length=0),
    limit: int = Query(default=20, ge=1, le=50),
    user=require_role('Viewer'),
):
    qv = (q or '').strip()
    if not qv:
        return {'items': [], 'query': qv}

    conn = get_db_connection()
    try:
        pattern = f"%{qv}%"
        tenant_clause, tenant_params = _monitoring_tenant_scope(user, device_alias='d')
        rows = conn.execute(
            '''
            SELECT d.id, d.hostname, d.ip_address, d.platform, d.role,
                   COALESCE(NULLIF(s.site_name, ''),
                            CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END,
                            '') AS site,
                   d.status, d.device_category
            FROM devices d
            LEFT JOIN sites s ON s.id = d.site_id
            WHERE d.status = 'online'
            ''' + tenant_clause + '''
              AND (LOWER(d.hostname) LIKE LOWER(?) OR LOWER(d.ip_address) LIKE LOWER(?))
            ORDER BY d.hostname ASC
            LIMIT ?
            ''',
            (*tenant_params, pattern, pattern, limit),
        ).fetchall()
        return {'items': [dict(r) for r in rows], 'query': qv}
    finally:
        conn.close()


@router.get('/monitoring/network-devices')
def list_monitoring_network_devices(
    q: str = Query(default='', min_length=0, max_length=120),
    site_id: str = Query(default='all', min_length=0, max_length=120),
    status: Literal['all', 'online', 'offline'] = Query(default='all'),
    page: int = Query(default=1, ge=1, le=100000),
    page_size: int = Query(default=30, ge=10, le=100),
    user=require_role('Viewer'),
):
    """Return a bounded, server-filtered page for the network monitoring list.

    The monitoring screen only needs network devices.  Keeping the search,
    site/status filters, count, and pagination in SQL prevents the browser
    from receiving the whole inventory just to render the left-hand list.
    """
    qv = (q or '').strip()
    site_filter = (site_id or '').strip()
    if site_filter.lower() in {'', 'all'}:
        site_filter = ''

    network_predicate = """
        LOWER(COALESCE(d.platform, '')) NOT LIKE '%linux%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%ubuntu%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%centos%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%debian%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%redhat%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%rocky%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%alma%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(d.device_category, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(d.role, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(pa.asset_type, '')) NOT LIKE '%' || 'server' || '%'
    """
    site_id_expr = "COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''), '')"
    site_name_expr = "COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, {site_id_expr}, '')".format(site_id_expr=site_id_expr)
    where_parts = [network_predicate]
    where_params: list[Any] = []
    scope_clause, scope_params = _monitoring_tenant_scope(user, device_alias='d')
    if scope_clause:
        where_parts.append(scope_clause.removeprefix(' AND ').strip())
        where_params.extend(scope_params)
    if qv:
        pattern = f"%{qv}%"
        where_parts.append("(LOWER(COALESCE(d.hostname, '')) LIKE LOWER(?) OR LOWER(COALESCE(d.ip_address, '')) LIKE LOWER(?))")
        where_params.extend([pattern, pattern])
    if site_filter:
        where_parts.append(f"{site_id_expr} = ?")
        where_params.append(site_filter)
    base_where = ' AND '.join(where_parts)

    status_where = list(where_parts)
    status_params = list(where_params)
    if status == 'online':
        status_where.append("LOWER(COALESCE(d.status, '')) = 'online'")
    elif status == 'offline':
        status_where.append("LOWER(COALESCE(d.status, '')) <> 'online'")

    conn = get_db_connection()
    try:
        status_row = conn.execute(
            f"""
            SELECT
                SUM(CASE WHEN LOWER(COALESCE(d.status, '')) = 'online' THEN 1 ELSE 0 END) AS online_count,
                SUM(CASE WHEN LOWER(COALESCE(d.status, '')) <> 'online' THEN 1 ELSE 0 END) AS offline_count
            FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = d.site_id
            WHERE {base_where}
            """,
            tuple(where_params),
        ).fetchone()
        online_count = int((status_row['online_count'] if status_row else 0) or 0)
        offline_count = int((status_row['offline_count'] if status_row else 0) or 0)
        if status == 'online':
            total = online_count
        elif status == 'offline':
            total = offline_count
        else:
            total = online_count + offline_count

        site_rows = conn.execute(
            f"""
            SELECT {site_id_expr} AS id, {site_name_expr} AS name, COUNT(*) AS device_count
            FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = d.site_id
            WHERE {base_where}
            GROUP BY {site_id_expr}, {site_name_expr}
            HAVING {site_id_expr} <> ''
            ORDER BY LOWER({site_name_expr}) ASC
            """,
            tuple(where_params),
        ).fetchall()

        offset = (page - 1) * page_size
        rows = conn.execute(
            f"""
            SELECT d.id, d.hostname, d.ip_address, d.platform, d.status,
                   d.compliance, d.role, d.device_category, d.model, d.version,
                   d.sys_name,
                   {site_id_expr} AS site_id,
                   {site_name_expr} AS site
            FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id LEFT JOIN sites s ON s.id = d.site_id
            WHERE {' AND '.join(status_where)}
            ORDER BY LOWER(COALESCE(d.hostname, '')) ASC, d.id ASC
            LIMIT ? OFFSET ?
            """,
            tuple(status_params) + (page_size, offset),
        ).fetchall()
        return {
            'items': [dict(row) for row in rows],
            'total': total,
            'page': page,
            'page_size': page_size,
            'pages': (total + page_size - 1) // page_size if total else 0,
            'query': qv,
            'site_id': site_filter or 'all',
            'status': status,
            'site_options': [dict(row) for row in site_rows],
            'status_counts': {
                'online': int((status_row['online_count'] if status_row else 0) or 0),
                'offline': int((status_row['offline_count'] if status_row else 0) or 0),
            },
        }
    finally:
        conn.close()


@router.get('/monitoring/network-device-search')
def search_monitoring_network_devices(
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(default=100, ge=10, le=200),
    user=require_role('Viewer'),
):
    """Search managed network devices for a compact selector without page controls."""
    qv = (q or '').strip()
    if not qv:
        return {'items': [], 'query': qv, 'has_more': False}

    network_predicate = """
        LOWER(COALESCE(d.platform, '')) NOT LIKE '%linux%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%ubuntu%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%centos%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%debian%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%redhat%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%rocky%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%alma%'
        AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(d.device_category, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(d.role, '')) NOT LIKE '%' || 'server' || '%'
        AND LOWER(COALESCE(pa.asset_type, '')) NOT LIKE '%' || 'server' || '%'
    """
    where = [network_predicate]
    params: list[Any] = []
    scope_clause, scope_params = _monitoring_tenant_scope(user, device_alias='d')
    if scope_clause:
        where.append(scope_clause.removeprefix(' AND ').strip())
        params.extend(scope_params)

    pattern = f"%{qv}%"
    where.append("(LOWER(COALESCE(d.hostname, '')) LIKE LOWER(?) OR LOWER(COALESCE(d.ip_address, '')) LIKE LOWER(?))")
    params.extend([pattern, pattern])

    safe_limit = max(10, min(200, int(limit)))
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.model, d.version
            FROM devices d
            LEFT JOIN physical_assets pa ON pa.id = d.asset_id
            WHERE {' AND '.join(where)}
            ORDER BY CASE WHEN LOWER(COALESCE(d.status, '')) = 'online' THEN 0 ELSE 1 END,
                     LOWER(COALESCE(d.hostname, '')), d.id
            LIMIT ?
            """,
            tuple(params + [safe_limit + 1]),
        ).fetchall()
        has_more = len(rows) > safe_limit
        items = [dict(row) for row in rows[:safe_limit]]
        return {
            'items': items,
            'query': qv,
            'limit': safe_limit,
            'has_more': has_more,
        }
    finally:
        conn.close()


@router.get('/monitoring/overview')
def monitoring_overview(force_refresh: bool = Query(default=False), user=require_role('Viewer')):
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    scope_conn = get_db_connection() if isinstance(user, dict) else None
    try:
        monitoring_scope = _monitoring_scope(scope_conn, user) if scope_conn is not None else RackScope()
    finally:
        if scope_conn is not None:
            scope_conn.close()
    cache_key = ('asset', monitoring_scope.cache_key)
    waited_for_refresh = False
    while True:
        with _overview_cache_lock:
            cached = _overview_cache.get(cache_key) or {}
            cached_expires_at = cached.get('expires_at')
            cached_payload = cached.get('payload')
            cache_check_time = datetime.now(timezone.utc)
            cache_is_fresh = (
                isinstance(cached_expires_at, datetime)
                and cached_expires_at > cache_check_time
                and isinstance(cached_payload, dict)
            )
            if cache_is_fresh and (not force_refresh or waited_for_refresh):
                return cached_payload
            refresh_event = _overview_inflight.get(cache_key)
            if refresh_event is None:
                refresh_event = threading.Event()
                _overview_inflight[cache_key] = refresh_event
                owns_refresh = True
            else:
                owns_refresh = False
        if owns_refresh:
            break
        # Requests for the same authorization scope share one refresh.  A
        # forced refresh still bypasses an already-fresh cache, but can join a
        # refresh that began concurrently with it.
        refresh_event.wait()
        waited_for_refresh = True

    conn = None
    try:
        conn = get_db_connection()
        stats_window_minutes = 60
        stats_window_start = (now_utc - timedelta(minutes=stats_window_minutes)).isoformat()
        hot_interface_limit = 24
        device_scope, device_scope_params = _monitoring_scope_predicate(monitoring_scope, device_alias='d')
        tenant_clause = f" AND ({device_scope})" if device_scope else ''
        tenant_params = device_scope_params

        device_counts = conn.execute(
            """
            SELECT COUNT(*) AS total_devices,
                   SUM(CASE WHEN d.status = 'online' THEN 1 ELSE 0 END) AS online_devices,
                   SUM(CASE WHEN d.status = 'offline' THEN 1 ELSE 0 END) AS offline_devices,
                   SUM(CASE WHEN d.status IS NULL OR d.status NOT IN ('online', 'offline') THEN 1 ELSE 0 END) AS unknown_devices
              FROM devices d
             WHERE 1 = 1
            """ + tenant_clause,
            tenant_params,
        ).fetchone()
        total_online = int(device_counts['online_devices'] or 0)

        devices_rows = conn.execute(
            "SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.compliance, d.role, "
            "COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site, "
            "d.cpu_usage, d.memory_usage, d.temp, d.fan_status, d.psu_status, 'network_device' AS device_category "
            "FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE d.status = 'online'" + tenant_clause,
            tenant_params,
        ).fetchall()
        online_devices = [dict(row) for row in devices_rows]
        non_online_rows = conn.execute(
            '''
            SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.compliance, d.role,
                   COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site,
                   d.cpu_usage, d.memory_usage, d.temp, d.fan_status, d.psu_status, d.device_category
            FROM devices d
            LEFT JOIN sites s ON s.id = d.site_id
            WHERE (d.status IS NULL OR d.status != 'online')
            ''' + tenant_clause + '''
            ORDER BY d.hostname ASC
            ''',
            tenant_params,
        ).fetchall()
        non_online_devices = [dict(row) for row in non_online_rows]
        all_device_dicts = online_devices + non_online_devices
        interface_data_by_device = fetch_interface_data_for_devices(
            conn,
            [device['id'] for device in all_device_dicts],
        )
        for device in all_device_dicts:
            device['interface_data'] = interface_data_by_device.get(str(device['id']), [])
        devices = online_devices

        interfaces_up = 0
        interfaces_down = 0
        high_util = 0
        hot_interface_heap = []
        hot_interface_seq = 0
        for d in devices:
            interface_payload = d.get('interface_data')
            intfs = (
                interface_payload
                if isinstance(interface_payload, list)
                else _parse_json(interface_payload, [])
            )
            for i in intfs:
                status = str(i.get('status', '')).lower()
                if status == 'up':
                    interfaces_up += 1
                elif status == 'down':
                    interfaces_down += 1
                max_bw = max(_as_float(i.get('bw_in_pct')), _as_float(i.get('bw_out_pct')))
                if max_bw >= 85:
                    high_util += 1
                in_bps = _as_float(i.get('in_bps'))
                out_bps = _as_float(i.get('out_bps'))
                error_total = _as_int(i.get('in_errors')) + _as_int(i.get('out_errors'))
                drop_total = _as_int(i.get('in_discards')) + _as_int(i.get('out_discards'))
                throughput_bps = in_bps + out_bps
                payload = {
                    'device_id': d['id'],
                    'hostname': d['hostname'],
                    'ip_address': d['ip_address'],
                    'platform': d['platform'],
                    'role': d['role'],
                    'site': d['site'],
                    'interface_name': i.get('name') or i.get('interface_name') or 'Unknown',
                    'status': i.get('status') or 'unknown',
                    'utilization_pct': round(max_bw, 1),
                    'speed_mbps': _as_int(i.get('speed_mbps')),
                    'errors': error_total,
                    'drops': drop_total,
                    'in_bps': round(in_bps, 1),
                    'out_bps': round(out_bps, 1),
                    'throughput_bps': round(throughput_bps, 1),
                }
                ranking = (
                    1 if status == 'down' else 0,
                    1 if (error_total + drop_total) > 0 else 0,
                    error_total + drop_total,
                    throughput_bps,
                    float(payload['utilization_pct'] or 0),
                    str(payload['hostname'] or ''),
                )
                hot_interface_seq += 1
                heap_entry = (ranking, hot_interface_seq, payload)
                if len(hot_interface_heap) < hot_interface_limit:
                    heapq.heappush(hot_interface_heap, heap_entry)
                else:
                    heapq.heappushpop(hot_interface_heap, heap_entry)

        top_hot_interfaces = [item[2] for item in sorted(hot_interface_heap, key=lambda entry: (entry[0], entry[1]), reverse=True)]

        recent_totals = conn.execute(
            '''
            SELECT
                COALESCE(SUM(t.in_pkts_sum), 0) AS in_pkts_window,
                COALESCE(SUM(t.out_pkts_sum), 0) AS out_pkts_window,
                COALESCE(SUM(t.err_delta_sum), 0) AS errors_window,
                COALESCE(SUM(t.discard_delta_sum), 0) AS drops_window
            FROM interface_telemetry_1m t
            JOIN devices d ON d.id = t.device_id
            WHERE d.status = 'online' AND t.ts_minute >= ?
            ''' + tenant_clause + '''
            ''',
            (stats_window_start, *tenant_params),
        ).fetchone()

        last_24h = (now_utc - timedelta(hours=24)).isoformat()
        open_alerts = conn.execute(
            "SELECT COUNT(*) AS c FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'" + tenant_clause,
            tenant_params,
        ).fetchone()['c']
        open_alert_severity_rows = conn.execute(
            '''
            SELECT LOWER(COALESCE(a.severity, 'warning')) AS severity, COUNT(*) AS count
            FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id
            WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'
            ''' + tenant_clause + '''
            GROUP BY LOWER(COALESCE(a.severity, 'warning'))
            '''
        , tenant_params).fetchall()
        open_alert_severity_counts = {'critical': 0, 'major': 0, 'warning': 0}
        for row in open_alert_severity_rows:
            severity = str(row['severity'] or 'warning').lower()
            bucket = severity if severity in {'critical', 'major'} else 'warning'
            open_alert_severity_counts[bucket] += int(row['count'] or 0)
        alerts_24h = conn.execute(
            "SELECT COUNT(*) AS c FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id WHERE a.created_at >= ?" + tenant_clause,
            (last_24h, *tenant_params),
        ).fetchone()['c']
        recent_open_alerts = conn.execute(
            '''
            SELECT
                a.id,
                a.severity,
                a.title,
                a.message,
                a.device_id,
                a.interface_name,
                a.created_at,
                d.hostname,
                d.ip_address,
                d.platform,
                d.role,
                COALESCE(NULLIF(s.site_name, ''),
                         CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END,
                         '') AS site
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            LEFT JOIN sites s ON s.id = d.site_id
            WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'
            ''' + tenant_clause + '''
            ORDER BY a.created_at DESC
            LIMIT 8
            ''',
            tenant_params,
        ).fetchall()

        payload = {
            'online_devices': int(total_online),
            'offline_devices': int(device_counts['offline_devices'] or 0),
            'unknown_devices': int(device_counts['unknown_devices'] or 0),
            'total_devices': int(device_counts['total_devices'] or 0),
            'interfaces_up': interfaces_up,
            'interfaces_down': interfaces_down,
            'high_util_interfaces': high_util,
            'in_pkts_window': int(recent_totals['in_pkts_window']),
            'out_pkts_window': int(recent_totals['out_pkts_window']),
            'errors_window': int(recent_totals['errors_window']),
            'drops_window': int(recent_totals['drops_window']),
            'stats_window_minutes': stats_window_minutes,
            'open_alerts': int(open_alerts),
            'open_alert_severity_counts': open_alert_severity_counts,
            'alerts_24h': int(alerts_24h),
            'top_hot_interfaces': top_hot_interfaces,
            'recent_open_alerts': [dict(r) for r in recent_open_alerts],
            'updated_at': now_utc.isoformat(),
        }

        # Both online and non-online rows already carry their interface data
        # from the bounded batch read above.
        evaluated_devices = annotate_devices_with_health(conn, all_device_dicts)
        payload['device_health_summary'] = build_health_overview(evaluated_devices)
        payload['top_risky_devices'] = payload['device_health_summary']['top_risky_devices']
        # The health summary is the authoritative source for availability and
        # collection dimensions because it covers every device, not only the
        # online rows used for interface telemetry.
        payload['online_devices'] = payload['device_health_summary']['online_devices']
        payload['offline_devices'] = payload['device_health_summary']['offline_devices']
        payload['unknown_devices'] = payload['device_health_summary']['unknown_availability_devices']
        payload['collection_anomaly_devices'] = payload['device_health_summary']['collection_anomaly_devices']
        payload['data_confidence_avg'] = payload['device_health_summary']['data_confidence_avg']
        payload['last_collection_at'] = payload['device_health_summary']['last_collection_at']
        collection_summary = collection_status_summary(
            tenant_id=monitoring_scope.tenant_id,
            site_ids=monitoring_scope.site_ids,
            device_group_ids=monitoring_scope.device_group_ids,
        )
        by_status = collection_summary.get('by_status') or {}
        collector_count = len(collection_summary.get('by_collector') or {})
        collector_failures = sum(int(by_status.get(key) or 0) for key in ('failed', 'stale', 'partial_failed', 'unknown'))
        runtime_queues: dict[str, dict[str, int]] = {}
        runtime_workers: dict[str, dict[str, int]] = {}
        try:
            queue_rows = conn.execute(
                'SELECT collector, status, COUNT(*) AS count FROM collector_task_queue GROUP BY collector, status'
            ).fetchall()
            for row in queue_rows:
                collector = str(row['collector'] or 'unknown')
                runtime_queues.setdefault(collector, {})[str(row['status'] or 'unknown')] = int(row['count'] or 0)
            for collector, counts in runtime_queues.items():
                counts['total'] = sum(value for key, value in counts.items() if key != 'total')
                counts['pending'] = int(counts.get('pending') or 0)
                counts['running'] = int(counts.get('running') or 0)
            worker_rows = conn.execute(
                'SELECT collector, status, COUNT(*) AS count FROM collector_worker_slots GROUP BY collector, status'
            ).fetchall()
            for row in worker_rows:
                collector = str(row['collector'] or 'unknown')
                runtime_workers.setdefault(collector, {})[str(row['status'] or 'unknown')] = int(row['count'] or 0)
        except Exception:
            # Older deployments may not have the optional queue/worker tables.
            # The response reports unknown rather than claiming the platform is healthy.
            # PostgreSQL marks the current transaction as failed after a missing
            # relation/column error.  Reset it before continuing with the
            # incident projection query below; otherwise the next read raises
            # InFailedSqlTransaction and the whole monitoring overview fails.
            try:
                conn.rollback()
            except Exception:
                logger.debug('Unable to rollback optional platform-health probe', exc_info=True)
            runtime_queues = {}
            runtime_workers = {}
        try:
            from api.playbooks.manager import ws_manager
            websocket_connections = sum(len(items) for items in ws_manager.connections.values())
            websocket_sessions = len(ws_manager.connections)
        except Exception:
            websocket_connections = None
            websocket_sessions = None
        import os
        redis_configured = bool(os.environ.get('REDIS_URL') or os.environ.get('REDIS_HOST'))
        payload['platform_health'] = {
            'database': {'status': 'healthy', 'checked_at': now_utc.isoformat()},
            'collectors': {
                'total': collector_count,
                'failed': collector_failures,
                'status': 'degraded' if collector_failures else 'healthy',
            },
            'queue': runtime_queues or (collection_summary.get('queues') or {}),
            'workers': runtime_workers,
            'websocket': {
                'status': 'healthy' if websocket_connections is not None else 'unknown',
                'active_connections': websocket_connections,
                'active_sessions': websocket_sessions,
            },
            'redis': {
                'status': 'configured_unverified' if redis_configured else 'not_configured',
                'configured': redis_configured,
                'message': 'Redis health probe is not configured in this deployment.' if not redis_configured else 'Redis endpoint is configured; external probe is required for latency/auth validation.',
            },
            'sweeps': collection_summary.get('sweeps') or {},
            'updated_at': now_utc.isoformat(),
        }
        incident_page = list_incidents(
            conn,
            status='active',
            page=1,
            page_size=100,
            tenant_id=monitoring_scope.tenant_id,
            site_ids=monitoring_scope.site_ids,
            device_group_ids=monitoring_scope.device_group_ids,
        )
        incident_items = incident_page['items']
        payload['active_incidents'] = int(incident_page['total'])
        payload['critical_incidents'] = sum(1 for item in incident_items if str(item.get('severity') or '').lower() == 'critical')
        payload['top_incidents'] = incident_items[:5]

        with _overview_cache_lock:
            _overview_cache[cache_key] = {
                'payload': payload,
                'expires_at': datetime.now(timezone.utc) + timedelta(seconds=_OVERVIEW_CACHE_TTL_SECONDS),
            }
        return payload
    finally:
        try:
            if conn is not None:
                conn.close()
        finally:
            with _overview_cache_lock:
                if _overview_inflight.get(cache_key) is refresh_event:
                    _overview_inflight.pop(cache_key, None)
                refresh_event.set()


@router.get('/monitoring/device/{device_id}/realtime')
def monitoring_device_realtime(
    device_id: str,
    window_minutes: int = Query(default=15, ge=1, le=180),
    limit: int = Query(default=600, ge=50, le=2000),
    provider: Optional[str] = Query(default=None),
    user=require_role('Viewer'),
):
    conn = get_db_connection()
    try:
        tenant_clause, tenant_params = _monitoring_tenant_scope(user, device_alias='d', conn=conn)
        device = conn.execute(
            "SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.device_category, "
            "d.sys_name, d.asset_id FROM devices d WHERE d.id = ?" + tenant_clause,
            (device_id, *tenant_params),
        ).fetchone()
        if not device:
            raise HTTPException(status_code=404, detail='Device not found')
        device = dict(device)
        # Hardware columns on ``devices`` are legacy snapshots without a
        # verifiable LibreNMS rule source. Never present them as current
        # telemetry when the normalized hardware inventory has no sample.
        device.update({
            'cpu_usage': None,
            'memory_usage': None,
            'temp': None,
            'fan_status': None,
            'psu_status': None,
            'uptime_seconds': None,
        })
        device.update(current_hardware_component_statuses(conn, device_id))

        # Hardware inventory samples and standard sysUpTime are exported only
        # by the normalized VictoriaMetrics families. The native provider has
        # no provenance-backed equivalent, so native mode uses VictoriaMetrics
        # for these current hardware values while keeping legacy device columns
        # out of the response.
        provider_name = provider.strip().lower() if isinstance(provider, str) and provider.strip() else None
        selected_backend = (provider_name or os.environ.get("MONITORING_METRIC_BACKEND", "native")).strip().lower()
        if selected_backend in {"native", "victoriametrics", "shadow"}:
            try:
                target_asset_id = str(device.get('asset_id') or device.get('id') or device_id)
                lookup_id = (
                    f"{device['asset_id']}|{device['id']}"
                    if device.get('asset_id') and device.get('id') and str(device['asset_id']) != str(device['id'])
                    else target_asset_id
                )
                provider_inst = provider_from_environment(
                    mode="victoriametrics" if selected_backend == "native" else selected_backend
                )

                hw_queries = (
                    ("cpu_usage_percent", "cpu_usage"),
                    ("memory_usage_percent", "memory_usage"),
                    ("temperature_celsius", "temp"),
                    ("device_uptime_seconds", "uptime_seconds"),
                )
                if hasattr(provider_inst, "batch_instant"):
                    hw_payloads = provider_inst.batch_instant([
                        (metric_key, lookup_id, metric_key) for metric_key, _ in hw_queries
                    ])
                else:
                    hw_payloads = [
                        provider_inst.instant(query=metric_key, asset_id=lookup_id, metric_key=metric_key)
                        for metric_key, _ in hw_queries
                    ]
                for (_, device_field), metric_payload in zip(hw_queries, hw_payloads):
                    metric_val = extract_instant_metric_value(metric_payload.get("data"))
                    if metric_val is not None:
                        device[device_field] = metric_val
            except Exception as vm_err:
                logger.debug("Failed to query real-time hardware metrics from provider for %s: %s", device_id, vm_err)

        plat = str(device.get('platform') or '').lower()
        category = str(device.get('device_category') or '').lower()
        is_server = plat in _SERVER_PLATFORMS or 'server' in category

        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=window_minutes)).replace(microsecond=0).isoformat()
        if is_server:
            rows = conn.execute(
                '''
                SELECT ts, cpu_load, cpu_util, mem_avail, swap_util, io_wait, io_latency,
                       disk_util, inode_util, tcp_conns, tcp_retrans,
                       tcp_estab, tcp_time_wait, tcp_close_wait, tcp_syn_recv, tcp_listen,
                       process_health, service_sshd, service_crond, service_docker
                FROM device_telemetry_samples
                WHERE device_id = ? AND ts >= ?
                ORDER BY ts ASC
                LIMIT ?
                ''',
                (device_id, cutoff, limit),
            ).fetchall()
            series = [dict(r) for r in rows]
            return {
                'device': {
                    'id': device['id'],
                    'hostname': device['hostname'],
                    'ip_address': device['ip_address'],
                    'platform': device['platform'],
                    'status': device['status'],
                    'cpu_usage': device['cpu_usage'],
                    'memory_usage': device['memory_usage'],
                    'temp': device['temp'],
                    'fan_status': device['fan_status'],
                    'psu_status': device['psu_status'],
                    'uptime_seconds': device['uptime_seconds'],
                },
                'is_server': True,
                'series': series,
                'window_minutes': window_minutes,
                'updated_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            }
        rows = conn.execute(
            '''
            SELECT ts, interface_name, status, speed_mbps, in_bps, out_bps, bw_in_pct, bw_out_pct,
                 in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards,
                 fcs_errors, frame_too_long_errors, mac_rx_errors, symbol_errors,
                 packet_counter_source, fcs_source
            FROM interface_telemetry_raw
            WHERE device_id = ? AND ts >= ?
            ORDER BY ts DESC
            LIMIT ?
            ''',
            (device_id, cutoff, limit),
        ).fetchall()
        rows = [dict(r) for r in rows if not _is_virtual_interface_name(r['interface_name'])]
        # The realtime table stores derived rates, while the collector's
        # durable IF-MIB snapshot keeps the exact cumulative octet counters
        # returned by the device.  Attach those raw values so the UI can show
        # a value even when a rate has not yet been derived from two samples.
        counter_snapshot_by_name: dict[str, dict[str, Any]] = {}
        counter_sampled_at = None
        try:
            snapshot_row = conn.execute(
                "SELECT values_json, sampled_at FROM snmp_interface_counter_samples "
                "WHERE device_id = ? ORDER BY updated_at DESC LIMIT 1",
                (device_id,),
            ).fetchone()
            if snapshot_row:
                counter_sampled_at = snapshot_row['sampled_at']
                snapshots = json.loads(snapshot_row['values_json'] or '{}')
                if isinstance(snapshots, dict):
                    for snapshot in snapshots.values():
                        if not isinstance(snapshot, dict):
                            continue
                        name = str(snapshot.get('name') or '').strip()
                        if name:
                            counter_snapshot_by_name[name] = snapshot
        except Exception as snapshot_error:
            logger.debug("Unable to attach raw interface counters for %s: %s", device_id, snapshot_error)
        for row in rows:
            snapshot = counter_snapshot_by_name.get(str(row.get('interface_name') or '').strip())
            if snapshot:
                row['in_octets'] = snapshot.get('in_octets')
                row['out_octets'] = snapshot.get('out_octets')
                row['counter_width'] = snapshot.get('counter_width')
                row['counter_source'] = snapshot.get('counter_source')
                row['counter_mode'] = snapshot.get('counter_mode')
                row['counter_quality'] = snapshot.get('counter_quality')
                row['counter_quality_reason'] = snapshot.get('counter_quality_reason')
                row['in_packets_total'] = snapshot.get('in_packets_total', row.get('in_pkts'))
                row['out_packets_total'] = snapshot.get('out_packets_total', row.get('out_pkts'))
                row['packet_counter_source'] = snapshot.get('packet_counter_source', row.get('packet_counter_source'))
                row['fcs_errors'] = snapshot.get('fcs_errors', row.get('fcs_errors'))
                row['frame_too_long_errors'] = snapshot.get('frame_too_long_errors', row.get('frame_too_long_errors'))
                row['mac_rx_errors'] = snapshot.get('mac_rx_errors', row.get('mac_rx_errors'))
                row['symbol_errors'] = snapshot.get('symbol_errors', row.get('symbol_errors'))
                row['fcs_source'] = snapshot.get('fcs_source', row.get('fcs_source'))
                row['counter_sampled_at'] = counter_sampled_at
        counter_fields = (
            'in_pkts', 'out_pkts', 'in_errors', 'out_errors',
            'in_discards', 'out_discards', 'fcs_errors',
        )
        for row in rows:
            # Do not rewrite or suppress values returned by the collector.
            # Older rows may have NULLs from a previous collector version; mark
            # that storage state without turning it into a user-facing status.
            if not row.get('counter_quality'):
                row['counter_quality'] = 'raw' if all(row.get(field) is None for field in counter_fields) else 'available'
            if not row.get('counter_source') and row.get('counter_width') in (32, 64):
                row['counter_source'] = (
                    'ifHCInOctets/ifHCOutOctets' if row.get('counter_width') == 64
                    else 'ifInOctets/ifOutOctets'
                )

        latest_by_interface = {}
        for r in rows:
            name = r['interface_name']
            if name not in latest_by_interface:
                latest_by_interface[name] = dict(r)

        latest_interfaces = sorted(
            (item for item in latest_by_interface.values() if str(item.get('status') or '').lower() == 'up'),
            key=lambda x: (x.get('status') != 'up', str(x.get('interface_name', ''))),
        )

        # Build concise timeseries for charts (aggregate total in/out by timestamp)
        ts_agg = {}
        for r in rows:
            if str(r['status'] or '').lower() != 'up':
                continue
            ts = r['ts']
            bucket = ts_agg.setdefault(ts, {
                'ts': ts,
                'in_bps': 0.0,
                'out_bps': 0.0,
                'in_pkts': 0,
                'out_pkts': 0,
                'errors': 0,
                'drops': 0,
                'crc_errors': 0,
            })
            bucket['in_bps'] += float(r['in_bps'] or 0)
            bucket['out_bps'] += float(r['out_bps'] or 0)
            bucket['in_pkts'] += int(r['in_pkts'] or 0)
            bucket['out_pkts'] += int(r['out_pkts'] or 0)
            bucket['errors'] += int(r['in_errors'] or 0) + int(r['out_errors'] or 0)
            bucket['drops'] += int(r['in_discards'] or 0) + int(r['out_discards'] or 0)
            bucket['crc_errors'] += int(r['fcs_errors'] or 0)

        series = sorted(ts_agg.values(), key=lambda x: x['ts'])

        summary = {
            'in_bps': 0.0,
            'out_bps': 0.0,
            'in_pkts': 0,
            'out_pkts': 0,
            'errors': 0,
            'drops': 0,
            'crc_errors': 0,
        }
        for item in latest_interfaces:
            summary['in_bps'] += float(item.get('in_bps') or 0)
            summary['out_bps'] += float(item.get('out_bps') or 0)
            summary['in_pkts'] += int(item.get('in_pkts') or 0)
            summary['out_pkts'] += int(item.get('out_pkts') or 0)
            summary['errors'] += int(item.get('in_errors') or 0) + int(item.get('out_errors') or 0)
            summary['drops'] += int(item.get('in_discards') or 0) + int(item.get('out_discards') or 0)
            summary['crc_errors'] += int(item.get('fcs_errors') or 0)

        counter_fields = (
            'in_octets', 'out_octets', 'in_pkts', 'out_pkts',
            'in_packets_total', 'out_packets_total', 'in_errors', 'out_errors',
            'in_discards', 'out_discards', 'fcs_errors', 'frame_too_long_errors',
            'mac_rx_errors', 'symbol_errors',
        )
        for item in latest_interfaces:
            _serialize_api_counters(item, counter_fields)
        for item in series:
            _serialize_api_counters(
                item,
                ('in_pkts', 'out_pkts', 'errors', 'drops', 'crc_errors'),
            )
        _serialize_api_counters(
            summary,
            ('in_pkts', 'out_pkts', 'errors', 'drops', 'crc_errors'),
        )

        return {
            'device': {
                'id': device['id'],
                'hostname': device['hostname'],
                'sys_name': device.get('sys_name'),
                'ip_address': device['ip_address'],
                'platform': device['platform'],
                'status': device['status'],
                'cpu_usage': device['cpu_usage'],
                'memory_usage': device['memory_usage'],
                'temp': device['temp'],
                'fan_status': device['fan_status'],
                'psu_status': device['psu_status'],
                'uptime_seconds': device['uptime_seconds'],
            },
            'latest_interfaces': latest_interfaces[:200],
            'summary': summary,
            'series': series,
            'window_minutes': window_minutes,
            'updated_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
    finally:
        conn.close()


@router.get('/monitoring/device/{device_id}/trend')
def monitoring_device_trend(
    device_id: str,
    range_hours: int = Query(default=24, ge=1, le=24 * 30),
    interface_name: Optional[str] = Query(default=None),
    resolution: str = Query(default='auto'),
    start_time: Optional[str] = Query(default=None),
    end_time: Optional[str] = Query(default=None),
    provider: Optional[str] = Query(default=None),
    user=require_role('Viewer'),
):
    conn = get_db_connection()
    try:
        tenant_clause, tenant_params = _monitoring_tenant_scope(user, device_alias='d', conn=conn)
        device = conn.execute(
            "SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.device_category, d.asset_id FROM devices d WHERE d.id = ?" + tenant_clause,
            (device_id, *tenant_params),
        ).fetchone()
        if not device:
            raise HTTPException(status_code=404, detail='Device not found')
        device = dict(device)

        now_utc = datetime.now(timezone.utc)

        def parse_ts(raw: Optional[str]) -> Optional[datetime]:
            if not raw:
                return None
            try:
                v = raw.strip().replace('Z', '+00:00')
                dt = datetime.fromisoformat(v)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).replace(microsecond=0)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f'Invalid timestamp: {raw}') from exc

        start_dt = parse_ts(start_time)
        end_dt = parse_ts(end_time)
        if end_dt is None:
            end_dt = now_utc.replace(microsecond=0)
        if start_dt is None:
            start_dt = (end_dt - timedelta(hours=range_hours)).replace(microsecond=0)
        if start_dt >= end_dt:
            raise HTTPException(status_code=400, detail='start_time must be earlier than end_time')

        start_iso = start_dt.isoformat()
        end_iso = end_dt.isoformat()
        target_resolution = (resolution or 'auto').strip().lower()

        plat = str(device.get('platform') or '').lower()
        category = str(device.get('device_category') or '').lower()
        is_server = plat in _SERVER_PLATFORMS or 'server' in category

        # V1 providers are opt-in per request so the existing Native response
        # remains backward compatible.  VM/Shadow results are normalized into
        # the same ``series`` envelope consumed by NetworkMonitoring.
        selected_provider = (provider or '').strip().lower()
        if selected_provider and selected_provider != 'native':
            if selected_provider not in {'shadow', 'victoriametrics'}:
                raise HTTPException(status_code=422, detail='Unsupported monitoring metric provider')
            metric_keys = ['cpu_usage_percent'] if is_server else [
                'interface_rx_bps', 'interface_tx_bps',
                'interface_in_errors_rate', 'interface_out_errors_rate',
                'interface_in_discards_rate', 'interface_out_discards_rate',
            ]
            provider_instance = provider_from_environment(mode=selected_provider)
            points: dict[str, dict[str, Any]] = {}
            shadow_results: list[dict[str, Any]] = []
            provider_errors: list[str] = []
            target_asset_id = str(device.get('asset_id') or device.get('id') or device_id)
            lookup_id = (
                f"{device['asset_id']}|{device['id']}"
                if device.get('asset_id') and device.get('id') and str(device['asset_id']) != str(device['id'])
                else target_asset_id
            )
            step_seconds = 300 if range_hours > 24 else 60
            if hasattr(provider_instance, "batch_range"):
                range_results = provider_instance.batch_range([
                    (metric_key, start_dt, end_dt, step_seconds, lookup_id, metric_key)
                    for metric_key in metric_keys
                ])
            else:
                range_results = [
                    provider_instance.range(
                        query=metric_key,
                        metric_key=metric_key,
                        asset_id=lookup_id,
                        start=start_dt,
                        end=end_dt,
                        step_seconds=step_seconds,
                    )
                    for metric_key in metric_keys
                ]
            for metric_key, result in zip(metric_keys, range_results):
                if str(result.get('status') or '').lower() == 'error':
                    provider_errors.append(str(result.get('error') or f'{metric_key} query failed'))
                if result.get('shadow'):
                    shadow_results.append(result['shadow'])
                for item in result.get('data') or []:
                    if not isinstance(item, dict):
                        continue
                    if 'metric' in item:
                        values = item.get('values') or []
                        for timestamp, value in values:
                            ts_key = datetime.fromtimestamp(float(timestamp), tz=timezone.utc).isoformat()
                            point = points.setdefault(ts_key, {'ts_minute': ts_key})
                            point[metric_key] = _as_float(value)
                    else:
                        timestamp = item.get('timestamp') or item.get('ts_minute')
                        if not timestamp:
                            continue
                        point = points.setdefault(str(timestamp), {'ts_minute': str(timestamp)})
                        value = item.get('value')
                        point[metric_key] = _as_float(value)
            series = []
            for point in sorted(points.values(), key=lambda item: item.get('ts_minute', '')):
                if not is_server:
                    point['total_in_bps'] = point.get('interface_rx_bps')
                    point['total_out_bps'] = point.get('interface_tx_bps')
                    point['total_errors'] = sum(float(point.get(key) or 0) for key in ('interface_in_errors_rate', 'interface_out_errors_rate')) or None
                    point['total_drops'] = sum(float(point.get(key) or 0) for key in ('interface_in_discards_rate', 'interface_out_discards_rate')) or None
                series.append(point)
            return {
                'device': {'id': device['id'], 'hostname': device['hostname'], 'ip_address': device.get('ip_address'), 'platform': device.get('platform'), 'status': device['status']},
                'provider': selected_provider,
                'status': 'error' if provider_errors else 'success',
                'error': '; '.join(dict.fromkeys(provider_errors)) or None,
                'range_hours': range_hours,
                'resolution': '5m' if range_hours > 24 else '1m',
                'start_time': start_iso,
                'end_time': end_iso,
                'interface_name': interface_name.strip() if interface_name and interface_name.strip() else None,
                'series': series,
                'shadow': shadow_results or None,
            }

        if is_server:
            use_raw = range_hours <= 24 and target_resolution != '5m'
            if use_raw:
                rows = conn.execute(
                    '''
                    SELECT ts AS ts_minute, cpu_load, cpu_util, mem_avail, swap_util, io_wait, io_latency,
                           disk_util, inode_util, tcp_conns, tcp_retrans,
                           tcp_estab, tcp_time_wait, tcp_close_wait, tcp_syn_recv, tcp_listen,
                           process_health, service_sshd, service_crond, service_docker
                    FROM device_telemetry_samples
                    WHERE device_id = ? AND ts >= ? AND ts <= ?
                    ORDER BY ts ASC
                    ''',
                    (device_id, start_iso, end_iso),
                ).fetchall()
            else:
                rows = conn.execute(
                    '''
                    SELECT ts_hour AS ts_minute,
                           avg_cpu_load AS cpu_load,
                           avg_cpu_util AS cpu_util,
                           avg_mem_avail AS mem_avail,
                           avg_swap_util AS swap_util,
                           avg_io_wait AS io_wait,
                           avg_io_latency AS io_latency,
                           avg_disk_util AS disk_util,
                           avg_inode_util AS inode_util,
                           avg_tcp_conns AS tcp_conns,
                           avg_tcp_retrans AS tcp_retrans,
                           avg_tcp_estab AS tcp_estab,
                           avg_tcp_time_wait AS tcp_time_wait,
                           avg_tcp_close_wait AS tcp_close_wait,
                           avg_tcp_syn_recv AS tcp_syn_recv,
                           avg_tcp_listen AS tcp_listen,
                           avg_process_health AS process_health,
                           0 AS service_sshd, 0 AS service_crond, 0 AS service_docker
                    FROM device_telemetry_hourly
                    WHERE device_id = ? AND ts_hour >= ? AND ts_hour <= ?
                    ORDER BY ts_hour ASC
                    ''',
                    (device_id, start_iso, end_iso),
                ).fetchall()

            series = [dict(r) for r in rows]
            return {
                'device': {
                    'id': device['id'],
                    'hostname': device['hostname'],
                    'ip_address': device.get('ip_address'),
                    'platform': device.get('platform'),
                    'status': device['status'],
                },
                'is_server': True,
                'range_hours': range_hours,
                'resolution': '1m' if use_raw else '5m',
                'start_time': start_iso,
                'end_time': end_iso,
                'series': series,
            }

        # Explicit user-selected resolutions.
        if target_resolution == '5m':
            intf_where = 'AND interface_name = ?' if interface_name and interface_name.strip() else ''
            params = [device_id, start_iso, end_iso]
            if interface_name and interface_name.strip():
                params.append(interface_name.strip())
            rows = conn.execute(
                f'''
                SELECT ts_minute,
                       SUM(COALESCE(avg_in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(avg_out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(max_bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(max_bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts_sum, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts_sum, 0)) AS total_out_pkts,
                       SUM(COALESCE(err_delta_sum, 0)) AS total_errors,
                       SUM(COALESCE(discard_delta_sum, 0)) AS total_drops,
                       SUM(COALESCE(fcs_sum, 0)) AS total_crc_errors
                FROM interface_telemetry_1m
                WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ? {intf_where}
                GROUP BY ts_minute
                ORDER BY ts_minute ASC
                ''',
                tuple(params),
            ).fetchall()

            series_rows = _downsample_network_series([dict(r) for r in rows], 300)
            series_rows = _fill_missing_time_buckets(series_rows, start_dt, end_dt, 300)

            return {
                'device': {'id': device['id'], 'hostname': device['hostname'], 'status': device['status']},
                'range_hours': range_hours,
                'resolution': '5m',
                'start_time': start_iso,
                'end_time': end_iso,
                'interface_name': interface_name.strip() if interface_name and interface_name.strip() else None,
                'series': series_rows,
            }

        if target_resolution == '1m' and range_hours > 24:
            intf_where = 'AND interface_name = ?' if interface_name and interface_name.strip() else ''
            params = [device_id, start_iso, end_iso]
            if interface_name and interface_name.strip():
                params.append(interface_name.strip())
            rows = conn.execute(
                f'''
                SELECT ts_minute,
                       SUM(COALESCE(avg_in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(avg_out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(max_bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(max_bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts_sum, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts_sum, 0)) AS total_out_pkts,
                       SUM(COALESCE(err_delta_sum, 0)) AS total_errors,
                       SUM(COALESCE(discard_delta_sum, 0)) AS total_drops,
                       SUM(COALESCE(fcs_sum, 0)) AS total_crc_errors
                FROM interface_telemetry_1m
                WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ? {intf_where}
                GROUP BY ts_minute
                ORDER BY ts_minute ASC
                ''',
                tuple(params),
            ).fetchall()

            series_rows = _fill_missing_time_buckets([dict(r) for r in rows], start_dt, end_dt, 60)

            return {
                'device': {'id': device['id'], 'hostname': device['hostname'], 'status': device['status']},
                'range_hours': range_hours,
                'resolution': '1m',
                'start_time': start_iso,
                'end_time': end_iso,
                'interface_name': interface_name.strip() if interface_name and interface_name.strip() else None,
                'series': series_rows,
            }

        # Backward-compatible behavior for legacy callers.
        use_raw = target_resolution == '5s' or (target_resolution in ('auto', '1m') and range_hours <= 24)

        if interface_name and interface_name.strip() and use_raw:
            rows = conn.execute(
                '''
                SELECT ts AS ts_minute,
                       SUM(COALESCE(in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts, 0)) AS total_out_pkts,
                       SUM(COALESCE(in_errors, 0) + COALESCE(out_errors, 0)) AS total_errors,
                       SUM(COALESCE(in_discards, 0) + COALESCE(out_discards, 0)) AS total_drops,
                       SUM(COALESCE(fcs_errors, 0)) AS total_crc_errors
                FROM interface_telemetry_raw
                WHERE device_id = ? AND ts >= ? AND ts <= ? AND interface_name = ?
                GROUP BY ts
                ORDER BY ts ASC
                ''',
                (device_id, start_iso, end_iso, interface_name.strip()),
            ).fetchall()
        elif use_raw:
            rows = conn.execute(
                '''
                SELECT ts AS ts_minute,
                       SUM(COALESCE(in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts, 0)) AS total_out_pkts,
                       SUM(COALESCE(in_errors, 0) + COALESCE(out_errors, 0)) AS total_errors,
                       SUM(COALESCE(in_discards, 0) + COALESCE(out_discards, 0)) AS total_drops,
                       SUM(COALESCE(fcs_errors, 0)) AS total_crc_errors
                FROM interface_telemetry_raw
                WHERE device_id = ? AND ts >= ? AND ts <= ?
                GROUP BY ts
                ORDER BY ts ASC
                ''',
                (device_id, start_iso, end_iso),
            ).fetchall()
        elif interface_name and interface_name.strip():
            rows = conn.execute(
                '''
                SELECT ts_minute,
                       SUM(COALESCE(avg_in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(avg_out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(max_bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(max_bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts_sum, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts_sum, 0)) AS total_out_pkts,
                       SUM(COALESCE(err_delta_sum, 0)) AS total_errors,
                       SUM(COALESCE(discard_delta_sum, 0)) AS total_drops,
                       SUM(COALESCE(fcs_sum, 0)) AS total_crc_errors
                FROM interface_telemetry_1m
                WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ? AND interface_name = ?
                GROUP BY ts_minute
                ORDER BY ts_minute ASC
                ''',
                (device_id, start_iso, end_iso, interface_name.strip()),
            ).fetchall()
        else:
            rows = conn.execute(
                '''
                SELECT ts_minute,
                       SUM(COALESCE(avg_in_bps, 0)) AS total_in_bps,
                       SUM(COALESCE(avg_out_bps, 0)) AS total_out_bps,
                       MAX(COALESCE(max_bw_in_pct, 0)) AS peak_bw_in_pct,
                       MAX(COALESCE(max_bw_out_pct, 0)) AS peak_bw_out_pct,
                       SUM(COALESCE(in_pkts_sum, 0)) AS total_in_pkts,
                       SUM(COALESCE(out_pkts_sum, 0)) AS total_out_pkts,
                       SUM(COALESCE(err_delta_sum, 0)) AS total_errors,
                       SUM(COALESCE(discard_delta_sum, 0)) AS total_drops,
                       SUM(COALESCE(fcs_sum, 0)) AS total_crc_errors
                FROM interface_telemetry_1m
                WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ?
                GROUP BY ts_minute
                ORDER BY ts_minute ASC
                ''',
                (device_id, start_iso, end_iso),
            ).fetchall()

        series_rows = [dict(r) for r in rows]
        if not use_raw:
            series_rows = _fill_missing_time_buckets(series_rows, start_dt, end_dt, 60)

        return {
            'device': {'id': device['id'], 'hostname': device['hostname'], 'status': device['status']},
            'range_hours': range_hours,
            'resolution': '5s' if use_raw else '1m',
            'start_time': start_iso,
            'end_time': end_iso,
            'interface_name': interface_name.strip() if interface_name and interface_name.strip() else None,
            'series': series_rows,
        }
    finally:
        conn.close()


@router.get('/monitoring/alerts')
def monitoring_alerts(
    device_id: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default='all'),
    phase: Optional[str] = Query(default='all'),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    conn = get_db_connection()
    try:
        where = []
        params = []

        if device_id:
            where.append('device_id = ?')
            params.append(device_id)

        sev = (severity or 'all').lower()
        phase_filter = (phase or 'all').lower()
        where.append("COALESCE(workflow_status, 'open') != 'suppressed'")
        if sev != 'all':
            where.append('LOWER(severity) = ?')
            params.append(sev)
        if phase_filter == 'active':
            where.append('resolved_at IS NULL')
        elif phase_filter == 'recovered':
            where.append('resolved_at IS NOT NULL')

        where_sql = f"WHERE {' AND '.join(where)}" if where else ''

        total = conn.execute(
            f'SELECT COUNT(*) AS c FROM alert_events {where_sql}',
            tuple(params),
        ).fetchone()['c']

        offset = (page - 1) * page_size
        rows = conn.execute(
            f'''
            SELECT id, dedupe_key, source, severity, title, message, device_id, interface_name, created_at, resolved_at
            FROM alert_events
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            ''',
            tuple([*params, page_size, offset]),
        ).fetchall()

        return {
            'items': [dict(r) for r in rows],
            'total': int(total),
            'page': page,
            'page_size': page_size,
        }
    finally:
        conn.close()


@router.get('/monitoring/health-devices')
def monitoring_health_devices(
    health_status: str = Query(default='all'),
    availability_status: str = Query(default='all'),
    collection_status: str = Query(default='all'),
    site: str = Query(default='all'),
    role: str = Query(default='all'),
    severity: str = Query(default='all'),
    problem_type: str = Query(default='all'),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user=require_role("Viewer"),
):
    """Return the exact device set behind a monitoring-center metric.

    This endpoint is intentionally read-only and evaluates the same health
    model used by ``/monitoring/overview``.  The UI can therefore drill down
    without rebuilding a second, subtly different status calculation.
    """
    conn = get_db_connection()
    try:
        scope = _monitoring_scope(conn, user)
        evaluated = annotate_devices_with_health(
            conn,
            load_devices_for_health(
                conn,
                tenant_id=scope.tenant_id,
                site_ids=scope.site_ids,
                device_group_ids=scope.device_group_ids,
            ),
        )
        health_filter = (health_status or 'all').strip().lower()
        availability_filter = (availability_status or 'all').strip().lower()
        collection_filter = (collection_status or 'all').strip().lower()
        site_filter = (site or 'all').strip().lower()
        role_filter = (role or 'all').strip().lower()
        severity_filter = (severity or 'all').strip().lower()
        problem_filter = (problem_type or 'all').strip().lower()

        def matches_problem(device: dict) -> bool:
            if problem_filter == 'all':
                return True
            reasons = ' '.join(str(item) for item in (device.get('health_reasons') or [])).lower()
            collection_failures = ' '.join(
                f"{item.get('collector', '')} {item.get('status', '')} {item.get('message', '')}"
                for item in (device.get('collection_failures') or [])
                if isinstance(item, dict)
            ).lower()
            haystack = f"{reasons} {collection_failures} {device.get('health_summary') or ''}".lower()
            return problem_filter in haystack

        items = [
            device for device in evaluated
            if (health_filter == 'all' or str(device.get('health_status') or 'unknown').lower() == health_filter)
            and (availability_filter == 'all' or str(device.get('availability_status') or 'unknown').lower() == availability_filter)
            and (collection_filter == 'all' or str(device.get('collection_status') or 'unknown').lower() == collection_filter)
            and (site_filter == 'all' or str(device.get('site') or '').strip().lower() == site_filter)
            and (role_filter == 'all' or str(device.get('role') or '').strip().lower() == role_filter)
            and (
                severity_filter == 'all'
                or (severity_filter == 'critical' and int(device.get('critical_open_alerts') or 0) > 0)
                or (severity_filter == 'major' and int(device.get('major_open_alerts') or 0) > 0)
                or (severity_filter == 'warning' and int(device.get('warning_open_alerts') or 0) > 0)
            )
            and matches_problem(device)
        ]
        items.sort(key=lambda device: (
            {'critical': 0, 'warning': 1, 'unknown': 2, 'healthy': 3}.get(str(device.get('health_status') or 'unknown'), 9),
            str(device.get('hostname') or ''),
        ))
        safe_items = [
            {
                key: device.get(key)
                for key in (
                    'id', 'hostname', 'ip_address', 'platform', 'role', 'site', 'status',
                    'availability_status', 'collection_status', 'collection_last_success_at',
                    'data_confidence', 'health_status', 'health_score', 'health_score_available',
                    'health_summary', 'health_reasons', 'open_alert_count',
                    'critical_open_alerts', 'major_open_alerts', 'warning_open_alerts',
                )
            }
            for device in items[offset:offset + limit]
        ]
        return {
            'items': safe_items,
            'total': len(items),
            'limit': limit,
            'offset': offset,
            'filters': {
                'health_status': health_filter,
                'availability_status': availability_filter,
                'collection_status': collection_filter,
                'site': site_filter,
                'role': role_filter,
                'severity': severity_filter,
                'problem_type': problem_filter,
            },
        }
    finally:
        conn.close()


@router.get('/monitoring/incidents')
def monitoring_incidents(
    status: str = Query(default='active'),
    severity: str = Query(default='all'),
    site: str = Query(default='all'),
    device_id: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user=require_role('Viewer'),
):
    """Return the incident projection for NOC triage and drill-down."""
    conn = get_db_connection()
    try:
        scope = _monitoring_scope(conn, _user)
        return list_incidents(
            conn,
            status=status,
            severity=severity,
            site=site,
            device_id=device_id,
            page=page,
            page_size=page_size,
            tenant_id=scope.tenant_id,
            site_ids=scope.site_ids,
            device_group_ids=scope.device_group_ids,
        )
    finally:
        conn.close()


@router.get('/monitoring/incidents/{incident_id}')
def monitoring_incident_detail(incident_id: str, _user=require_role('Viewer')):
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, _user)
        item = get_incident(conn, incident_id)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        return {'item': item}
    finally:
        conn.close()


@router.get('/monitoring/incidents/{incident_id}/impact')
def monitoring_incident_impact(incident_id: str, _user=require_role('Viewer')):
    """Return the affected devices and known topology links for one incident."""
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, _user)
        scope = _monitoring_scope(conn, _user)
        item = get_incident_impact(conn, incident_id)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        return _filter_monitoring_incident_impact(conn, item, scope)
    finally:
        conn.close()


@router.get('/monitoring/incidents/{incident_id}/playbook-recommendations')
def monitoring_incident_playbook_recommendations(incident_id: str, user=require_role('Viewer')):
    """Return safe, platform-aware read-only Playbook recommendations."""
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        item = recommend_incident_playbooks(conn, incident_id)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        actor = str(user.get('username') or 'system').strip() or 'system'
        append_incident_timeline(
            conn,
            incident_id,
            'playbook_recommendations_viewed',
            actor,
            'Platform-aware read-only Playbook recommendations viewed',
            {'count': len(item.get('items') or []), 'platform': (item.get('device') or {}).get('platform')},
        )
        conn.commit()
        return item
    finally:
        conn.close()


@router.post('/monitoring/incidents/{incident_id}/playbooks/execute')
async def execute_monitoring_incident_playbook(
    incident_id: str,
    payload: MonitoringIncidentPlaybookExecuteRequest,
    user=require_role('Operator'),
):
    """Manually run one recommended read-only Playbook for the incident device.

    This endpoint intentionally refuses every scenario that contains an
    execute phase.  Configuration changes continue through the normal
    Playbook/change-order approval contract.
    """
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        recommendation_set = recommend_incident_playbooks(conn, incident_id)
        if recommendation_set is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        recommendation = next(
            (item for item in recommendation_set.get('items') or [] if item.get('scenario_id') == payload.scenario_id),
            None,
        )
        if not recommendation or not recommendation.get('manual_execution_allowed'):
            raise HTTPException(status_code=400, detail='Only a recommended read-only Playbook can be started from an incident')
        device_id = str(recommendation.get('device_id') or '').strip()
        if not device_id:
            raise HTTPException(status_code=400, detail='Incident has no primary device')

        from api.playbooks.engine import _run_playbook
        from api.playbooks.scenarios import _all_scenarios, resolve_platform_phases

        scenario = next((item for item in _all_scenarios() if item.get('id') == payload.scenario_id), None)
        if not scenario:
            raise HTTPException(status_code=404, detail='Playbook scenario not found')
        phases_catalog = scenario.get('platform_phases') or {}
        device_row = conn.execute('SELECT platform, vendor FROM devices WHERE id = ?', (device_id,)).fetchone()
        if not device_row:
            raise HTTPException(status_code=404, detail='Incident device not found')
        try:
            phases, resolved_platform = resolve_platform_phases(
                phases_catalog,
                recommendation_set.get('device', {}).get('platform'),
                device_row['vendor'],
            )
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if phases.get('execute'):
            raise HTTPException(status_code=400, detail='Configuration Playbooks cannot be executed from monitoring incidents')
        execution_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        scenario_name = scenario.get('name') or payload.scenario_id
        conn.execute(
            '''INSERT INTO playbook_executions
               (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, 1, ?, ?, ?)''',
            (
                execution_id,
                payload.scenario_id,
                scenario_name,
                resolved_platform,
                json.dumps([device_id]),
                json.dumps(payload.variables or {}, ensure_ascii=False),
                str(user.get('username') or 'system'),
                json.dumps(phases_catalog, ensure_ascii=False),
                now,
                now,
            ),
        )
        append_incident_timeline(
            conn,
            incident_id,
            'playbook_started',
            str(user.get('username') or 'system'),
            f'Read-only Playbook {scenario_name} started for incident device',
            {'execution_id': execution_id, 'scenario_id': payload.scenario_id, 'platform': resolved_platform, 'device_id': device_id},
        )
        conn.commit()
    finally:
        conn.close()

    asyncio.create_task(_run_playbook(execution_id, [device_id], phases_catalog, payload.variables or {}, False, 1, resolved_platform, 0))
    log_audit_event(
        event_type='MONITORING_PLAYBOOK_EXECUTION',
        category='monitoring',
        severity='medium',
        status='pending',
        summary=f'Started read-only Playbook {scenario_name} from incident {incident_id}',
        actor_username=user.get('username'),
        actor_role=user.get('role'),
        target_type='monitoring_incident',
        target_id=incident_id,
        target_name=scenario_name,
        execution_id=execution_id,
        details={'scenario_id': payload.scenario_id, 'platform': resolved_platform, 'device_id': device_id, 'read_only': True},
    )
    return {'execution_id': execution_id, 'status': 'pending', 'scenario_id': payload.scenario_id, 'platform': resolved_platform, 'read_only': True}


@router.post('/monitoring/incidents/{incident_id}/acknowledge')
def acknowledge_monitoring_incident(
    incident_id: str,
    payload: MonitoringIncidentStatusRequest,
    user=require_role('Operator'),
):
    actor = str(user.get('username') or 'system').strip() or 'system'
    next_status = payload.status
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        try:
            item = update_incident_status(conn, incident_id, next_status, actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        log_audit_event(
            event_type='MONITORING_INCIDENT_STATUS',
            category='monitoring',
            severity='medium',
            status='success',
            summary=f'Updated monitoring incident {incident_id} to {next_status}',
            actor_username=actor,
            actor_role=user.get('role'),
            target_type='monitoring_incident',
            target_id=incident_id,
            target_name=item.get('title'),
            device_id=item.get('primary_device_id'),
            details={'status': next_status},
        )
        return {'success': True, 'item': item}
    finally:
        conn.close()


@router.post('/monitoring/incidents/{incident_id}/assign')
def assign_monitoring_incident(
    incident_id: str,
    payload: MonitoringIncidentAssignRequest,
    user=require_role('Operator'),
):
    assignee = payload.assignee.strip()
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        item = assign_incident(conn, incident_id, assignee)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        log_audit_event(
            event_type='MONITORING_INCIDENT_ASSIGN',
            category='monitoring',
            severity='medium',
            status='success',
            summary=f'Assigned monitoring incident {incident_id} to {assignee}',
            actor_username=user.get('username'),
            actor_role=user.get('role'),
            target_type='monitoring_incident',
            target_id=incident_id,
            target_name=item.get('title'),
            device_id=item.get('primary_device_id'),
            details={'assignee': assignee},
        )
        return {'success': True, 'item': item}
    finally:
        conn.close()


@router.post('/monitoring/incidents/{incident_id}/resolve')
def resolve_monitoring_incident(
    incident_id: str,
    payload: Optional[MonitoringIncidentStatusRequest] = Body(default=None),
    user=require_role('Operator'),
):
    actor = str(user.get('username') or 'system').strip() or 'system'
    conn = get_db_connection()
    try:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        item = update_incident_status(conn, incident_id, 'resolved', actor)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        log_audit_event(
            event_type='MONITORING_INCIDENT_RESOLVE',
            category='monitoring',
            severity='medium',
            status='success',
            summary=f'Resolved monitoring incident {incident_id}',
            actor_username=actor,
            actor_role=user.get('role'),
            target_type='monitoring_incident',
            target_id=incident_id,
            target_name=item.get('title'),
            device_id=item.get('primary_device_id'),
            details={'status': 'resolved'},
        )
        return {'success': True, 'item': item}
    finally:
        conn.close()


# ── Internet outbound health APIs ──


class OutboundTargetPayload(BaseModel):
    id: Optional[str] = None
    target_name: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=253)
    # ICMP targets have no port; the service validates 1..65535 for other types.
    port: int = Field(default=443, ge=0, le=65535)
    probe_type: str = Field(default="TCP_CONNECT", max_length=32)
    group_name: str = Field(default="business", max_length=32)
    purpose: Optional[Literal['platform_egress', 'customer_reachability', 'wan_path']] = None
    customer_id: Optional[str] = Field(default=None, max_length=64)
    service_id: Optional[str] = Field(default=None, max_length=64)
    link_id: Optional[str] = Field(default=None, max_length=64)
    url: str = Field(default="", max_length=2048)
    expected_status_code: int = Field(default=200, ge=100, le=599)
    expected_keyword: str = Field(default="", max_length=128)
    timeout_ms: int = Field(default=2000, ge=100, le=10000)
    enabled: bool = True


WanServiceTypeValue = Literal[
    'unknown', 'dia', 'broadband', 'mpls_l3vpn', 'mpls_l2vpn',
    'ethernet_private', 'cloud_private', 'dark_fiber', 'other',
]
WanBusinessPurposeValue = Literal[
    'unknown', 'internet_access', 'branch_interconnect',
    'dc_interconnect', 'cloud_interconnect', 'other',
]
WanOverlayTypeValue = Literal['unknown', 'none', 'sdwan', 'ipsec', 'gre', 'other']
WanAccessMediumValue = Literal['unknown', 'fiber', 'copper', 'cellular', 'microwave', 'satellite', 'other']
WanEndpointRoleValue = Literal[
    'unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge',
    'dc_edge', 'cloud_gateway', 'handoff',
]
WanManagementDomainValue = Literal['unknown', 'enterprise', 'provider', 'partner']


class WanCircuitEndpointPayload(BaseModel):
    side: Literal['A', 'Z']
    endpoint_type: Literal['managed', 'unmanaged'] = 'managed'
    site_id: str = ''
    device_id: str | None = None
    interface_id: str | None = None
    site_name: str = ''
    endpoint_name: str = ''
    endpoint_role: WanEndpointRoleValue | None = None
    management_domain: WanManagementDomainValue | None = None
    vrf_name: str | None = Field(default=None, max_length=128)
    peer_ip: str | None = Field(default=None, max_length=45)
    vlan_id: int | None = Field(default=None, ge=1, le=4094)
    counter_orientation: Literal['normal', 'reversed'] = 'normal'
    measurement_scope: Literal['dedicated', 'shared_interface'] | None = None


class WanLinkPayload(BaseModel):
    id: Optional[str] = None
    link_name: str = Field(min_length=1, max_length=128)
    site_id: str = ""
    site_name: str = ""
    device_id: str = Field(min_length=1)
    interface_id: str = Field(min_length=1)
    interface_name: str = ""
    if_index: Optional[int] = Field(default=None, ge=1)
    provider: str = ""
    circuit_number: str = ""
    public_ip: str = ""
    link_type: str | None = Field(default=None, max_length=64)
    service_type: WanServiceTypeValue | None = None
    business_purpose: WanBusinessPurposeValue | None = None
    overlay_type: WanOverlayTypeValue | None = None
    access_medium: WanAccessMediumValue | None = None
    link_role: Literal['standalone', 'primary', 'backup', 'load_balanced'] = "standalone"
    direction_mode: Literal['normal', 'reversed'] = "normal"
    contracted_download_mbps: float = Field(gt=0, le=10_000_000)
    contracted_upload_mbps: float = Field(gt=0, le=10_000_000)
    collection_interval_sec: int = Field(default=60, ge=30, le=3600)
    timezone: str = "Asia/Shanghai"
    enabled: bool = True
    maintenance_window: str = ""
    notes: str = ""
    endpoints: list['WanCircuitEndpointPayload'] = Field(default_factory=list)
    expected_version: int | None = Field(default=None, ge=1)


class WanCircuitEndpointsPayload(BaseModel):
    expected_version: int = Field(ge=1)
    endpoints: list[WanCircuitEndpointPayload] = Field(min_length=2, max_length=2)


class WanSlaPolicyPayload(BaseModel):
    # 0 is the expected version before the first policy exists; subsequent
    # writes must send the version returned by the prior save.
    expected_version: int = Field(default=0, ge=0)
    availability_target_pct: float = Field(default=99.9, gt=0, le=100)
    latency_target_ms: float | None = Field(default=None, gt=0, le=60_000)
    loss_target_pct: float | None = Field(default=None, ge=0, le=100)
    measurement_window_days: int = Field(default=30, ge=1, le=366)
    minimum_coverage_pct: float = Field(default=99, gt=0, le=100)
    minimum_rtt_samples: int = Field(default=100, ge=1, le=10_000_000)
    minimum_loss_packets: int = Field(default=1000, ge=1, le=100_000_000)
    availability_rule: Literal['any_success', 'all_success'] = 'any_success'
    timezone: str = Field(default='Asia/Shanghai', min_length=1, max_length=64)
    maintenance_excluded: bool = False


class WanMaintenancePayload(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=160)
    site_id: str = ''
    link_id: str = ''
    device_id: str = ''
    link_group_id: str = ''
    starts_at: str
    ends_at: str
    timezone: str = 'Asia/Shanghai'
    recurrence: Literal['once', 'daily', 'weekly', 'monthly'] = 'once'
    reason: str = ''
    enabled: bool = True


class WanAlertWorkflowPayload(BaseModel):
    action: Literal['acknowledge', 'close']
    note: str = Field(default='', max_length=1000)


class WanReportPayload(BaseModel):
    report_type: Literal['daily', 'weekly', 'monthly']
    period_start: str
    period_end: str


class WanProbeBindingPayload(BaseModel):
    id: Optional[str] = None
    link_id: str = Field(min_length=1)
    target_id: str = Field(min_length=1)
    purpose: Literal['availability', 'quality', 'application'] | None = None
    route_mode: Literal['default', 'source_ip', 'source_interface', 'vrf'] | None = None
    source_ip: str | None = None
    priority: int | None = Field(default=None, ge=1, le=10000)
    enabled: bool | None = None
    probe_scope: Literal['access_segment', 'end_to_end_service', 'application'] | None = None
    endpoint_side: Literal['A', 'Z'] | None = None
    executor_type: Literal['platform', 'device_native', 'agent'] | None = None
    executor_id: str | None = None
    source_interface_id: str | None = None
    vrf_name: str | None = None
    expected_version: int | None = Field(default=None, ge=1)


class WanProbeBindingUpdatePayload(WanProbeBindingPayload):
    expected_version: int = Field(ge=1)


class WanCapacityReviewPayload(BaseModel):
    status: Literal['observing', 'review', 'handled', 'not_applicable']
    note: str = Field(default='', max_length=1000)


class WanLinkGroupMemberPayload(BaseModel):
    link_id: str = Field(min_length=1)
    role: Literal['primary', 'backup', 'load_balanced'] = 'primary'
    priority: int = Field(default=100, ge=1, le=10000)
    weight: int = Field(default=1, ge=1, le=1000)


class WanLinkGroupPayload(BaseModel):
    id: Optional[str] = None
    group_name: str = Field(min_length=1, max_length=128)
    mode: Literal['primary_backup', 'load_balanced'] = 'primary_backup'
    site_id: str = ''
    provider: str = ''
    enabled: bool = True
    members: list[WanLinkGroupMemberPayload] = Field(default_factory=list)


WanLogicalServiceTypeValue = Literal[
    'unknown', 'l3vpn', 'l2vpn', 'sdwan_overlay', 'ipsec_vpn', 'cloud_private', 'other',
]
WanLogicalServiceStatusValue = Literal['active', 'inactive', 'retired']
WanServiceEndpointRoleValue = Literal[
    'unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge',
    'dc_edge', 'cloud_gateway', 'handoff',
]
WanServiceMembershipRoleValue = Literal['transport', 'access', 'primary', 'backup', 'other']


class WanServiceEndpointPayload(BaseModel):
    endpoint_key: str = Field(min_length=1, max_length=128)
    site_id: str = Field(min_length=1, max_length=128)
    endpoint_role: WanServiceEndpointRoleValue | None = None
    # Omitted endpoint_type is resolved by the service from the supplied CMDB identity.
    endpoint_type: Literal['managed', 'unmanaged'] | None = None
    device_id: str | None = Field(default=None, max_length=128)
    interface_id: str | None = Field(default=None, max_length=128)
    if_index: int | None = Field(default=None, ge=1)
    endpoint_name: str = Field(default='', max_length=160)


class WanServiceMemberPayload(BaseModel):
    circuit_id: str = Field(min_length=1, max_length=128)
    membership_role: WanServiceMembershipRoleValue | None = None
    sort_order: int | None = Field(default=None, ge=0)


class WanServiceCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    service_code: str | None = Field(default=None, max_length=128)
    service_type: WanLogicalServiceTypeValue = 'unknown'
    description: str = Field(default='', max_length=2000)
    status: WanLogicalServiceStatusValue = 'active'
    endpoints: list[WanServiceEndpointPayload] = Field(min_length=2, max_length=100)
    members: list[WanServiceMemberPayload] = Field(default_factory=list)

    @model_validator(mode='after')
    def require_unique_endpoint_keys(self):
        keys = [endpoint.endpoint_key.strip() for endpoint in self.endpoints]
        if any(not key for key in keys) or len(set(keys)) != len(keys):
            raise ValueError('endpoint_key values must be non-empty and unique')
        return self


class WanServiceUpdatePayload(BaseModel):
    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    service_code: str | None = Field(default=None, max_length=128)
    service_type: WanLogicalServiceTypeValue | None = None
    description: str | None = Field(default=None, max_length=2000)
    status: WanLogicalServiceStatusValue | None = None
    endpoints: list[WanServiceEndpointPayload] | None = Field(default=None, min_length=2, max_length=100)
    members: list[WanServiceMemberPayload] | None = None

    @model_validator(mode='after')
    def require_unique_endpoint_keys_when_replacing_endpoints(self):
        if self.endpoints is not None:
            keys = [endpoint.endpoint_key.strip() for endpoint in self.endpoints]
            if any(not key for key in keys) or len(set(keys)) != len(keys):
                raise ValueError('endpoint_key values must be non-empty and unique')
        return self


_manual_probe_lock = threading.Lock()
_manual_probe_last_at: dict[str, float] = {}
_MANUAL_PROBE_COOLDOWN_SECONDS = 5.0
_wan_collection_lock = threading.Lock()


def _outbound_audit(request: Request, user: dict, event_type: str, summary: str, **kwargs) -> None:
    try:
        log_audit_event(
            event_type=event_type,
            category="monitoring",
            severity="medium",
            status="success",
            summary=summary,
            actor_id=user.get("id"),
            actor_username=user.get("username"),
            actor_role=user.get("role"),
            source_ip=request.client.host if request.client else None,
            **kwargs,
        )
    except Exception:
        logger.warning("Failed to write outbound probe audit event", exc_info=True)

@router.get('/monitoring/outbound-status')
def get_monitoring_outbound_status(
    history_hours: int = Query(default=24, ge=1, le=168),
    user=require_role("Viewer"),
):
    from services.outbound_probe_service import get_outbound_status
    return get_outbound_status(
        history_hours=history_hours,
        tenant_id=_monitoring_tenant_id(user),
    )


@router.get('/monitoring/outbound-targets')
def get_monitoring_outbound_targets(user=require_role("Viewer")):
    from services.outbound_probe_service import list_outbound_targets
    items = list_outbound_targets(tenant_id=_monitoring_tenant_id(user))
    return {"items": items, "total": len(items)}


class ProbeDestinationPolicyPayload(BaseModel):
    network: str = Field(min_length=3, max_length=64)
    purpose: Literal['platform_egress', 'customer_reachability', 'wan_path']
    description: str = Field(default="", max_length=200)
    expires_at: Optional[str] = Field(default=None, max_length=40)


@router.get('/monitoring/probe-destination-policies')
def get_probe_destination_policies(user=require_role("Administrator")):
    from services.probe_policy_service import list_policies
    return {"items": list_policies()}


@router.post('/monitoring/probe-destination-policies', status_code=201)
def create_probe_destination_policy(
    request: Request,
    payload: ProbeDestinationPolicyPayload = Body(...),
    user=require_role("Administrator"),
):
    from services.probe_policy_service import create_policy
    try:
        item = create_policy(payload.model_dump(), approved_by=str(user.get("username") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_POLICY", "message": str(exc)}) from exc
    _outbound_audit(request, user, "PROBE_POLICY_CREATE", f"Approved private probe destination {item['network']}",
                    target_type="probe_destination_policy", target_id=item["id"], target_name=item["network"],
                    after={key: item.get(key) for key in ("network", "purpose", "expires_at")})
    return item


@router.delete('/monitoring/probe-destination-policies/{policy_id}')
def disable_probe_destination_policy(policy_id: str, request: Request, user=require_role("Administrator")):
    from services.probe_policy_service import disable_policy
    if not disable_policy(policy_id):
        raise HTTPException(status_code=404, detail={"code": "POLICY_NOT_FOUND", "message": "Policy not found"})
    _outbound_audit(request, user, "PROBE_POLICY_DISABLE", f"Disabled probe destination policy {policy_id}",
                    target_type="probe_destination_policy", target_id=policy_id)
    return {"success": True, "id": policy_id}


@router.get('/monitoring/outbound-targets/{target_id}/history')
def get_monitoring_outbound_target_history(
    target_id: str,
    history_hours: int = Query(default=24, ge=1, le=168),
    start_time: str | None = Query(default=None),
    end_time: str | None = Query(default=None),
    user=require_role("Viewer"),
):
    from services.outbound_probe_service import get_outbound_target_history
    if start_time and end_time:
        try:
            from datetime import datetime, timedelta
            start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
            end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
            if end_dt < start_dt:
                raise HTTPException(status_code=400, detail={"code": "INVALID_TIME_RANGE", "message": "End time must be after start time"})
            if (end_dt - start_dt) > timedelta(days=7):
                raise HTTPException(status_code=400, detail={"code": "TIME_SPAN_EXCEEDED", "message": "Query span cannot exceed 7 days"})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_TIME_FORMAT", "message": "Time must be in ISO 8601 format"}) from exc

    item = get_outbound_target_history(
        target_id=target_id,
        history_hours=history_hours,
        start_time=start_time,
        end_time=end_time,
        tenant_id=_monitoring_tenant_id(user),
    )
    if item is None:
        raise HTTPException(status_code=404, detail={"code": "TARGET_NOT_FOUND", "message": "Target not found"})
    return item


@router.post('/monitoring/outbound-targets')
def upsert_monitoring_outbound_target(
    request: Request,
    payload: OutboundTargetPayload = Body(...),
    user=require_role("Operator"),
):
    from services.outbound_probe_service import upsert_outbound_target
    try:
        item = upsert_outbound_target(payload.model_dump(exclude_none=True), target_id=payload.id, tenant_id=_monitoring_tenant_id(user))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "INVALID_TARGET", "message": str(exc)}) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail={"code": "TARGET_NAME_EXISTS", "message": "Target name must be unique"}) from exc
        raise HTTPException(status_code=500, detail="Unable to save outbound probe target") from exc
    _outbound_audit(
        request,
        user,
        "OUTBOUND_TARGET_UPSERT",
        f"Updated outbound probe target {item.get('target_name')}",
        target_type="outbound_probe_target",
        target_id=item.get("id"),
        target_name=item.get("target_name"),
        after={key: item.get(key) for key in ("target_name", "host", "port", "probe_type", "group_name", "enabled")},
    )
    return {"success": True, "item": item}


@router.patch('/monitoring/outbound-targets/{target_id}')
def patch_monitoring_outbound_target(
    target_id: str,
    request: Request,
    payload: OutboundTargetPayload = Body(...),
    user=require_role("Operator"),
):
    from services.outbound_probe_service import upsert_outbound_target
    try:
        item = upsert_outbound_target(payload.model_dump(exclude_none=True), target_id=target_id, tenant_id=_monitoring_tenant_id(user))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "INVALID_TARGET", "message": str(exc)}) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail={"code": "TARGET_NAME_EXISTS", "message": "Target name must be unique"}) from exc
        raise HTTPException(status_code=500, detail="Unable to update outbound probe target") from exc
    _outbound_audit(
        request,
        user,
        "OUTBOUND_TARGET_UPDATE",
        f"Updated outbound probe target {item.get('target_name')}",
        target_type="outbound_probe_target",
        target_id=target_id,
        target_name=item.get("target_name"),
    )
    return {"success": True, "item": item}


@router.delete('/monitoring/outbound-targets/{target_id}')
def delete_monitoring_outbound_target(target_id: str, request: Request, user=require_role("Operator")):
    from services.outbound_probe_service import delete_outbound_target
    if not delete_outbound_target(target_id, tenant_id=_monitoring_tenant_id(user)):
        raise HTTPException(status_code=404, detail={"code": "TARGET_NOT_FOUND", "message": "Target not found"})
    _outbound_audit(
        request,
        user,
        "OUTBOUND_TARGET_DELETE",
        f"Deleted outbound probe target {target_id}",
        target_type="outbound_probe_target",
        target_id=target_id,
    )
    return {"success": True, "id": target_id}


@router.get('/monitoring/outbound-egress-events')
def get_monitoring_outbound_egress_events(
    limit: int = Query(default=50, ge=1, le=200),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM outbound_egress_ip_events ORDER BY observed_at DESC LIMIT %s",
            (limit,),
        ).fetchall()
        return {"items": [dict(row) for row in rows], "total": len(rows)}
    finally:
        conn.close()


@router.post('/monitoring/outbound-trigger')
def trigger_outbound_probe_manual(request: Request, user=require_role("Operator")):
    actor_key = str(user.get("id") or user.get("username") or (request.client.host if request.client else "unknown"))
    now = time.monotonic()
    with _manual_probe_lock:
        last_at = _manual_probe_last_at.get(actor_key, 0.0)
        if now - last_at < _MANUAL_PROBE_COOLDOWN_SECONDS:
            raise HTTPException(status_code=429, detail={"code": "PROBE_RATE_LIMITED", "message": "Please wait before triggering another probe"})
        _manual_probe_last_at[actor_key] = now
    if not _manual_probe_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail={"code": "PROBE_ALREADY_RUNNING", "message": "An outbound probe is already running"})
    try:
        from services.outbound_probe_service import run_outbound_probe_once
        result = run_outbound_probe_once(include_egress_ip=True)
        _outbound_audit(request, user, "OUTBOUND_PROBE_TRIGGER", "Manually triggered outbound probe", details={"run_id": result.get("run_id")})
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "PROBE_INVALID", "message": str(exc)}) from exc
    except Exception as exc:
        logger.exception("Manual outbound probe failed")
        raise HTTPException(status_code=500, detail={"code": "PROBE_FAILED", "message": "Outbound probe failed"}) from exc
    finally:
        _manual_probe_lock.release()


# ── P0 internet egress link APIs ──


def _wan_effective_scope(user: dict, action: str = 'view'):
    """Build a tenant/site filter once for a WAN list request."""
    if not resource_action_allowed(user, 'wan_link', action):
        enforce_resource_scope(user, 'wan_link', action)
    conn = get_db_connection()
    try:
        return allowed_resource_scope(conn, user, 'wan_link', action)
    finally:
        conn.close()


def _wan_authorized_device_scope_context(user: dict, action: str = 'view') -> tuple[str, tuple[RackScope, ...], RackScope]:
    """Intersect WAN permissions with the caller's asset/device visibility."""
    if not resource_action_allowed(user, 'wan_link', action):
        enforce_resource_scope(user, 'wan_link', action)
    conn = get_db_connection()
    try:
        wan_scope = allowed_resource_scope(conn, user, 'wan_link', action)
        asset_scope = _monitoring_scope(conn, user)
    finally:
        conn.close()
    tenants = {
        str(scope.tenant_id).strip()
        for scope in (wan_scope, asset_scope)
        if scope.tenant_id
    }
    if len(tenants) > 1:
        raise HTTPException(status_code=403, detail={
            'code': 'WAN_ASSET_SCOPE_MISMATCH',
            'message': 'WAN and device authorization scopes do not agree',
        })
    tenant_id = next(iter(tenants), _wan_tenant_filter(user) or '')
    return tenant_id, (wan_scope, asset_scope), wan_scope


def _wan_endpoint_visible_to_scope(
    endpoint: dict[str, Any],
    *,
    tenant_id: str,
    device_scopes: tuple[RackScope, ...],
    wan_scope: RackScope,
) -> bool:
    endpoint_type = str(endpoint.get('endpoint_type') or ('managed' if endpoint.get('device_id') else 'unmanaged')).lower()
    if endpoint_type == 'managed':
        device_id = str(endpoint.get('device_id') or '').strip()
        if not device_id:
            return False
        from services.wan_circuit_service import list_wan_link_options_scoped
        options = list_wan_link_options_scoped(
            tenant_id=tenant_id,
            site_ids=wan_scope.site_ids,
            device_scopes=device_scopes,
            mode='devices',
            device_id=device_id,
            page=1,
            page_size=1,
        )
        return any(str(item.get('id') or '') == device_id for item in options.get('devices', []))

    site_id = str(endpoint.get('site_id') or '').strip()
    if not site_id:
        return True
    for scope in device_scopes:
        if scope.tenant_id and scope.tenant_id != tenant_id:
            return False
        if scope.site_ids is not None and site_id not in scope.site_ids:
            return False
        if scope.site_ids is None and scope.device_group_ids is not None:
            return False
    return True


def _enforce_wan_link_scope(user: dict, item: dict | None, action: str = 'view') -> dict:
    """Hide cross-tenant/site links as not found while preserving action denial."""
    if not item:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    if not resource_action_allowed(user, 'wan_link', action):
        enforce_resource_scope(user, 'wan_link', action)
    scope = _wan_effective_scope(user, action)
    tenant_id = str(item.get('tenant_id') or 'tenant-default')
    site_id = str(item.get('site_id') or '')
    if scope.tenant_id and tenant_id != scope.tenant_id:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    if scope.site_ids is not None and site_id not in scope.site_ids:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    endpoints = item.get('endpoints')
    if not isinstance(endpoints, list) or not endpoints:
        legacy_device_id = str(item.get('device_id') or '').strip()
        endpoints = ([{
            'side': 'A',
            'endpoint_type': 'managed',
            'device_id': legacy_device_id,
            'site_id': site_id,
        }] if legacy_device_id else [])
    if endpoints:
        scoped_tenant, device_scopes, wan_scope = _wan_authorized_device_scope_context(user, action)
        if any(
            not _wan_endpoint_visible_to_scope(
                endpoint,
                tenant_id=scoped_tenant or tenant_id,
                device_scopes=device_scopes,
                wan_scope=wan_scope,
            )
            for endpoint in endpoints
        ):
            raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    if action == 'update' and item.get('archived_at'):
        raise HTTPException(status_code=409, detail={'code': 'WAN_CIRCUIT_ARCHIVED', 'message': 'Archived circuits cannot be edited'})
    return item


def _wan_actor_id(user: dict) -> str:
    return str(user.get('id') or user.get('user_id') or user.get('username') or '')


def _wan_circuit_payload(payload: WanLinkPayload) -> dict[str, Any]:
    # PATCH must distinguish omitted legacy/default fields from values the
    # caller explicitly supplied, or old clients can erase newer metadata.
    values = payload.model_dump(exclude_unset=True, exclude_none=True)
    for field in ('service_type', 'business_purpose', 'overlay_type', 'access_medium'):
        if field not in payload.model_fields_set:
            values.pop(field, None)
    if 'endpoints' not in payload.model_fields_set:
        # Older WAN clients only configure the measured A-side interface.
        # The service expands that legacy shape to A plus an unmanaged Z side.
        values.pop('endpoints', None)
    else:
        # Preserve omitted new endpoint fields during PATCH, while an explicit
        # null on nullable metadata fields (for example peer_ip) clears them.
        values['endpoints'] = [endpoint.model_dump(exclude_unset=True) for endpoint in payload.endpoints]
    if values.get('expected_version') is not None:
        values['expected_configuration_version'] = values['expected_version']
    return values


def _wan_tenant_filter(user: dict) -> str | None:
    return _monitoring_tenant_id(user)


def _wan_scope_kwargs(user: dict, action: str = 'view') -> dict[str, Any]:
    scope = _wan_effective_scope(user, action)
    return {
        'tenant_id': scope.tenant_id or _wan_tenant_filter(user) or '',
        'site_ids': scope.site_ids,
    }


def _wan_scoped_actor(user: dict, action: str = 'update') -> dict[str, Any]:
    scope = _wan_effective_scope(user, action)
    if scope.site_ids is not None and not scope.site_ids:
        raise HTTPException(status_code=404, detail={'code': 'WAN_RESOURCE_NOT_FOUND', 'message': 'WAN resource not found'})
    return {
        **user,
        'tenant_id': scope.tenant_id or _wan_tenant_filter(user) or '',
        'site_ids': scope.site_ids,
    }


def _wan_require_global_scope(user: dict, action: str = 'update') -> None:
    scope = _wan_effective_scope(user, action)
    if scope.tenant_id or scope.site_ids is not None:
        raise HTTPException(status_code=403, detail={
            'code': 'WAN_GLOBAL_SCOPE_REQUIRED',
            'message': 'This operation requires an unrestricted cross-tenant WAN resource scope',
        })


def _hide_wan_scope_denial(exc: ValueError, *, resource: str = 'WAN resource') -> None:
    message = str(exc).strip().lower()
    markers = (
        'another tenant',
        'actor tenant',
        'allowed resource scope',
        'authorized resource scope',
        'authorized wan resource sites',
        'outside the selected site',
        'outside the allowed site',
    )
    if any(marker in message for marker in markers):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_RESOURCE_NOT_FOUND',
            'message': f'{resource} not found',
        }) from exc


@router.get('/monitoring/wan-options')
def get_monitoring_wan_options(
    site_id: str = Query(default=''),
    device_id: str = Query(default=''),
    mode: Literal['legacy', 'sites', 'devices', 'interfaces'] = Query(default='legacy'),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    keyword: str = Query(default='', max_length=160),
    service_type: str = Query(default='unknown', max_length=64),
    recommended_only: bool = Query(default=False),
    user=require_role("Viewer"),
):
    from services.wan_circuit_service import list_wan_link_options_scoped
    tenant_id, device_scopes, wan_scope = _wan_authorized_device_scope_context(user, 'view')
    try:
        return list_wan_link_options_scoped(
            site_id=site_id,
            device_id=device_id,
            tenant_id=tenant_id,
            site_ids=wan_scope.site_ids,
            device_scopes=device_scopes,
            mode=mode,
            page=page,
            page_size=page_size,
            keyword=keyword,
            service_type=service_type,
            recommended_only=recommended_only,
        )
    except ValueError as exc:
        if 'scope' in str(exc).lower() or 'not found' in str(exc).lower():
            raise HTTPException(status_code=404, detail={'code': 'WAN_OPTIONS_NOT_FOUND', 'message': 'Monitoring options not found'}) from exc
        raise HTTPException(status_code=422, detail={'code': 'INVALID_WAN_OPTIONS', 'message': str(exc)}) from exc


@router.post('/monitoring/wan-options/devices/{device_id}/interfaces/refresh')
def refresh_monitoring_wan_device_interfaces(
    device_id: str,
    request: Request,
    action: Literal['create', 'update'] = Query(default='create'),
    user=require_role('Operator'),
):
    """Read and persist only the selected device's SNMP interface inventory."""
    from services.interface_collection_service import InterfaceInventorySyncError, refresh_snmp_interface_inventory
    from services.wan_circuit_service import list_wan_link_options_scoped

    tenant_id, device_scopes, wan_scope = _wan_authorized_device_scope_context(user, action)
    scoped_options = list_wan_link_options_scoped(
        tenant_id=tenant_id,
        site_ids=wan_scope.site_ids,
        device_scopes=device_scopes,
        device_id=device_id,
    )
    device = next((item for item in scoped_options.get('devices', []) if str(item.get('id') or '') == device_id), None)
    if not device:
        raise HTTPException(status_code=404, detail='Device not found')

    try:
        refresh_result = refresh_snmp_interface_inventory(device_id)
    except InterfaceInventorySyncError as exc:
        status_code = 409 if exc.code in {'snmp_not_configured', 'device_ip_missing', 'snmp_port_invalid'} else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail='Device not found') from exc

    refreshed_options = list_wan_link_options_scoped(
        tenant_id=tenant_id,
        site_ids=wan_scope.site_ids,
        device_scopes=device_scopes,
        device_id=device_id,
    )
    interfaces = refreshed_options.get('interfaces', [])
    if not interfaces:
        raise HTTPException(status_code=502, detail='SNMP 没有返回可用于专线监控的端口。')

    _outbound_audit(
        request,
        user,
        'WAN_DEVICE_INTERFACE_REFRESH',
        f"Refreshed WAN interface inventory for {device.get('hostname') or device_id}",
        target_type='device',
        target_id=device_id,
        target_name=device.get('hostname') or device.get('ip_address') or device_id,
        details={
            'interface_count': len(interfaces),
            'candidate_interface_count': len(interfaces),
            'walk_interface_count': refresh_result.get('interface_count'),
            'updated_count': refresh_result.get('updated_count'),
            'coverage_status': refresh_result.get('coverage_status'),
            'expected_interface_count': refresh_result.get('expected_interface_count'),
            'observed_interface_count': refresh_result.get('observed_interface_count'),
        },
    )
    return {
        'success': True,
        'device_id': device_id,
        'interfaces': interfaces,
        'total': len(interfaces),
        'refresh': refresh_result,
    }


@router.get('/monitoring/wan-links/summary')
def get_monitoring_wan_circuit_summary(
    keyword: str = Query(default=''),
    site_id: str = Query(default=''),
    service_type: WanServiceTypeValue | None = Query(default=None),
    business_purpose: WanBusinessPurposeValue | None = Query(default=None),
    user=require_role('Viewer'),
):
    from services.wan_circuit_service import list_wan_circuits
    tenant_id, device_scopes, scope = _wan_authorized_device_scope_context(user, 'view')
    if site_id and scope.site_ids is not None and site_id not in scope.site_ids:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    result = list_wan_circuits(
        tenant_id=tenant_id or None,
        site_ids=scope.site_ids,
        allowed_device_scopes=device_scopes,
        page=1,
        page_size=1,
        keyword=keyword,
        site_id=site_id,
        service_type=service_type,
        business_purpose=business_purpose,
    )
    return {'summary': result.get('summary', {}), 'generated_at': result.get('generated_at')}


@router.api_route('/monitoring/wan-grafana/api/v1/query', methods=['GET', 'POST'], include_in_schema=False)
async def query_scoped_wan_grafana(request: Request, user=require_role('Viewer')):
    """Serve allowlisted snapshots without passing client expressions to a global datasource."""
    from starlette.concurrency import run_in_threadpool
    from services.wan_circuit_service import WAN_OVERVIEW_DIMENSIONS, wan_overview_issues, wan_overview_rows

    using_form = request.method == 'POST'
    if using_form and request.headers.get('content-type', '').split(';', 1)[0] != 'application/x-www-form-urlencoded':
        raise HTTPException(status_code=415, detail='Expected a URL-encoded query form')
    params = await request.form() if using_form else request.query_params
    queries = params.getlist('query')
    expression = queries[0] if len(queries) == 1 else None
    metrics = {metric: (dimension, label) for dimension, (metric, label) in WAN_OVERVIEW_DIMENSIONS.items()}

    def read() -> dict:
        tenant_id, device_scopes, scope = _wan_authorized_device_scope_context(user, 'view')
        now = time.time()
        if expression in {'1+1', '1 + 1'}:
            return {'resultType': 'scalar', 'result': [now, '2']}
        if expression == 'vector(1)':
            return {'resultType': 'vector', 'result': [{'metric': {}, 'value': [now, '1']}]}
        issue_metric = 'nexora_wan_circuit_recent_alerts'
        if expression not in metrics and expression != issue_metric:
            raise HTTPException(status_code=422, detail='Only the predefined WAN overview metrics are available')
        if 'time' in params:
            try:
                requested = float(params['time'])
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail='Expected a Unix timestamp') from exc
            if not now - 300 <= requested <= now + 30:
                raise HTTPException(status_code=422, detail='WAN overview supports current snapshots only')
        conn = get_db_connection()
        try:
            if expression == issue_metric:
                rows = wan_overview_issues(conn, tenant_id=tenant_id or '', site_ids=scope.site_ids, device_scopes=device_scopes)
                return {'resultType': 'vector', 'result': [
                    {'metric': {'__name__': issue_metric, **{key: str(row[key]) for key in ('link_id', 'link_name', 'event_id', 'severity', 'status')},
                                'started_at': row['started_at'].isoformat()}, 'value': [now, str(row['active_count'])]}
                    for row in rows
                ]}
            dimension, label = metrics[expression]
            rows = wan_overview_rows(conn, dimension=dimension, tenant_id=tenant_id or '',
                                     site_ids=scope.site_ids, device_scopes=device_scopes)
        finally:
            conn.close()
        return {'resultType': 'vector', 'result': [
            {'metric': {'__name__': expression, label: row['label']}, 'value': [now, str(row['count'])]}
            for row in rows
        ]}

    data = await run_in_threadpool(read)
    return JSONResponse({'status': 'success', 'data': data}, headers={'Cache-Control': 'private, no-store'})


@router.get('/monitoring/wan-grafana/api/v1/query_range', include_in_schema=False)
def query_scoped_wan_grafana_probe_history(
    query: str = Query(max_length=512), start: float = Query(), end: float = Query(), user=require_role('Viewer'),
):
    from services.wan_circuit_service import get_wan_circuit, get_wan_probe_history

    match = re.fullmatch(
        r'nexora_wan_probe_(latency_ms|packet_loss_percent|rtt_jitter_ms)'
        r'\{link_id="([\w.-]{1,128})",source="(probe|nqa)",series_id="([\w.-]{1,128})"\}',
        query, re.ASCII,
    )
    if not match:
        raise HTTPException(status_code=422, detail='Expected an explicitly selected WAN probe series and metric')
    now = time.time()
    if not now - 366 * 86400 <= start < end <= now + 30 or not 0 < end - start <= 1440 * 60:
        raise HTTPException(status_code=422, detail='Probe quality requires a time window of at most 24 hours')
    field, link_id, source, series_id = match.groups()
    if '__unset__' in {link_id, series_id}:
        _wan_authorized_device_scope_context(user, 'view')
        return JSONResponse({'status': 'success', 'data': {'resultType': 'matrix', 'result': []}},
                            headers={'Cache-Control': 'private, no-store'})
    circuit = _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)))
    payload = get_wan_probe_history(
        link_id, tenant_id=circuit['tenant_id'], source=source, series_id=series_id,
        history_minutes=math.ceil((end - start) / 60), end_at=datetime.fromtimestamp(end, timezone.utc),
    )
    if payload is None:
        raise HTTPException(status_code=404, detail='Probe series not found')
    values = []
    for point in payload['points']:
        bucket = point['bucket_at'].timestamp()
        if bucket >= start:
            value = point.get(field)
            values.append([bucket, str(value) if value is not None else 'NaN'])
    metric = {'__name__': f'nexora_wan_probe_{field}', 'link_id': link_id, 'source': source, 'series_id': series_id}
    result = [{'metric': metric, 'values': values}] if any(value != 'NaN' for _, value in values) else []
    return JSONResponse({'status': 'success', 'data': {'resultType': 'matrix', 'result': result}},
                        headers={'Cache-Control': 'private, no-store'})


@router.get('/monitoring/wan-links')
def get_monitoring_wan_links(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    site_id: str = Query(default=''),
    provider: str = Query(default=''),
    health_status: str = Query(default=''),
    monitoring_mode: Literal['probe_only', 'single_endpoint', 'dual_endpoint'] | None = None,
    endpoint_coverage: Literal['full', 'partial', 'none'] | None = None,
    link_role: str = Query(default=''),
    group_id: str = Query(default=''),
    keyword: str = Query(default=''),
    service_type: WanServiceTypeValue | None = Query(default=None),
    business_purpose: WanBusinessPurposeValue | None = Query(default=None),
    user=require_role("Viewer"),
):
    from services.wan_circuit_service import list_wan_circuits
    try:
        tenant_id, device_scopes, scope = _wan_authorized_device_scope_context(user, 'view')
        if site_id and scope.site_ids is not None and site_id not in scope.site_ids:
            return {'items': [], 'total': 0, 'page': page, 'page_size': page_size, 'summary': {}}
        return list_wan_circuits(
            tenant_id=tenant_id or None,
            site_ids=scope.site_ids,
            allowed_device_scopes=device_scopes,
            page=page,
            page_size=page_size,
            site_id=site_id,
            provider=provider,
            health_status=health_status,
            monitoring_mode=monitoring_mode,
            endpoint_coverage=endpoint_coverage,
            link_role=link_role,
            group_id=group_id,
            keyword=keyword,
            service_type=service_type,
            business_purpose=business_purpose,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_FILTER', 'message': str(exc)}) from exc


@router.get('/monitoring/wan-links/{link_id}/history')
def get_monitoring_wan_link_history(
    link_id: str,
    history_minutes: int | None = Query(default=None, ge=5, le=43_200),
    history_hours: int | None = Query(default=None, ge=1, le=720),
    user=require_role("Viewer"),
):
    from services.wan_link_service import get_wan_link_history
    from services.wan_circuit_service import get_wan_circuit
    circuit = get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user))
    _enforce_wan_link_scope(user, circuit)
    duration_minutes = history_minutes if history_minutes is not None else (history_hours * 60 if history_hours is not None else 60)
    payload = get_wan_link_history(link_id, history_minutes=duration_minutes, tenant_id=circuit['tenant_id'])
    if payload is None:
        raise HTTPException(status_code=404, detail={"code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found"})
    return payload


@router.get('/monitoring/wan-links/{link_id}/probe-history')
def get_monitoring_wan_probe_history(
    link_id: str,
    source: Literal['probe', 'nqa'],
    series_id: str = Query(min_length=1, max_length=128),
    history_minutes: int = Query(default=60, ge=15, le=1440),
    user=require_role('Viewer'),
):
    from services.wan_circuit_service import get_wan_circuit, get_wan_probe_history

    circuit = get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user))
    _enforce_wan_link_scope(user, circuit)
    result = get_wan_probe_history(
        link_id, tenant_id=circuit['tenant_id'], source=source, series_id=series_id, history_minutes=history_minutes,
    )
    if result is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_PROBE_SERIES_NOT_FOUND', 'message': 'Probe series not found'})
    return result


@router.get('/monitoring/wan-links/{link_id}/evidence')
def get_monitoring_wan_circuit_evidence(
    link_id: str,
    kind: Literal['device', 'interface', 'event'],
    side: Literal['A', 'Z'] | None = None,
    event_id: str | None = Query(default=None, max_length=128),
    user=require_role('Viewer'),
):
    from services.wan_circuit_service import get_wan_circuit, get_wan_circuit_evidence

    circuit = _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)))
    evidence = get_wan_circuit_evidence(circuit, kind=kind, side=side, event_id=event_id)
    if evidence is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_EVIDENCE_NOT_FOUND', 'message': 'Circuit evidence not found'})
    return evidence


@router.get('/monitoring/wan-links/{link_id}')
def get_monitoring_wan_link(link_id: str, user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit
    payload = _enforce_wan_link_scope(user, get_wan_circuit(
        link_id, tenant_id=_wan_tenant_filter(user), include_probe_evidence=True,
    ))
    return {'item': payload}


@router.get('/monitoring/wan-links/{link_id}/sla')
def get_monitoring_wan_circuit_sla(
    link_id: str,
    window: str = Query(default='24h', pattern=r'^(24h|7d|30d|90d)$'),
    user=require_role('Viewer'),
):
    from services.wan_circuit_service import get_wan_circuit
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)))
    from services.wan_line_probe_service import get_wan_line_sla
    payload = get_wan_line_sla(link_id, tenant_id=_wan_tenant_filter(user), window=window, persist_snapshot=False)
    if payload is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    slot_stats = payload.get('slot_stats') or {}
    return {
        **payload,
        'availability_pct': payload.get('observed_availability'),
        'coverage_pct': payload.get('coverage_percent'),
        'slots': {
            'up': slot_stats.get('up', 0),
            'down': slot_stats.get('down', 0),
            'unknown': slot_stats.get('unknown', 0),
            'maintenance': slot_stats.get('maintenance', 0),
        },
    }


@router.get('/monitoring/wan-links/{link_id}/endpoint-history')
def get_monitoring_wan_circuit_endpoint_history(link_id: str, user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit, list_wan_circuit_endpoint_history
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)))
    items = list_wan_circuit_endpoint_history(link_id, tenant_id=_wan_tenant_filter(user))
    if items is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    return {'items': items, 'total': len(items)}


@router.put('/monitoring/wan-links/{link_id}/endpoints')
def update_monitoring_wan_circuit_endpoints(
    link_id: str,
    payload: WanCircuitEndpointsPayload,
    request: Request,
    user=require_role('Operator'),
):
    from services.wan_circuit_service import get_wan_circuit, replace_wan_circuit_endpoints
    tenant_id, device_scopes, _wan_scope = _wan_authorized_device_scope_context(user, 'update')
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)), 'update')
    try:
        item = replace_wan_circuit_endpoints(
            link_id,
            [endpoint.model_dump(exclude_unset=True) for endpoint in payload.endpoints],
            expected_version=payload.expected_version,
            tenant_id=tenant_id,
            actor_id=_wan_actor_id(user),
            allowed_device_scopes=device_scopes,
        )
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN link')
        status = 409 if 'version' in str(exc).lower() or 'conflict' in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail={'code': 'WAN_CIRCUIT_UPDATE_CONFLICT' if status == 409 else 'INVALID_WAN_ENDPOINTS', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_CIRCUIT_ENDPOINTS_UPDATE', f'Updated endpoints for WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': item}


@router.put('/monitoring/wan-links/{link_id}/sla-policy')
def update_monitoring_wan_circuit_sla_policy(
    link_id: str,
    payload: WanSlaPolicyPayload,
    request: Request,
    user=require_role('Operator'),
):
    from services.wan_circuit_service import get_wan_circuit, upsert_wan_circuit_sla_policy
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)), 'update')
    try:
        policy_payload = payload.model_dump()
        policy_payload['expected_policy_version'] = policy_payload.pop('expected_version')
        result = upsert_wan_circuit_sla_policy(
            link_id,
            policy_payload,
            tenant_id=_wan_tenant_filter(user),
            actor_id=_wan_actor_id(user),
        )
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN SLA policy')
        status = 409 if 'version' in str(exc).lower() or 'conflict' in str(exc).lower() else 422
        raise HTTPException(status_code=status, detail={'code': 'WAN_CIRCUIT_POLICY_CONFLICT' if status == 409 else 'INVALID_WAN_SLA_POLICY', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_CIRCUIT_SLA_POLICY_UPDATE', f'Updated SLA policy for WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': result}


@router.post('/monitoring/wan-links/{link_id}/archive')
def archive_monitoring_wan_circuit(link_id: str, request: Request, user=require_role('Operator')):
    from services.wan_circuit_service import archive_wan_circuit, get_wan_circuit
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)), 'archive')
    result = archive_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user), actor_id=_wan_actor_id(user))
    if not result:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    _outbound_audit(request, user, 'WAN_CIRCUIT_ARCHIVE', f'Archived WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': result}


@router.post('/monitoring/wan-links/test-config')
def test_monitoring_wan_link_configuration(payload: WanLinkPayload, request: Request, user=require_role('Operator')):
    """Read-only pre-save test for a selected device/interface binding."""
    from services.wan_link_service import test_wan_link_configuration
    from services.wan_circuit_service import list_wan_link_options_scoped

    tenant_id, device_scopes, wan_scope = _wan_authorized_device_scope_context(user, 'create')
    scoped_options = list_wan_link_options_scoped(
        tenant_id=tenant_id,
        site_ids=wan_scope.site_ids,
        device_scopes=device_scopes,
        device_id=payload.device_id,
    )
    device = next(
        (item for item in scoped_options.get('devices', []) if str(item.get('id') or '') == payload.device_id),
        None,
    )
    if not device:
        raise HTTPException(status_code=404, detail='Device not found')
    if not any(str(item.get('id') or '') == payload.interface_id for item in scoped_options.get('interfaces', [])):
        raise HTTPException(status_code=404, detail='Interface not found')
    if payload.site_id and device.get('site_id') and payload.site_id != device.get('site_id'):
        raise HTTPException(status_code=422, detail={'code': 'WAN_ENDPOINT_SITE_MISMATCH', 'message': 'Selected device does not belong to the selected site'})
    enforce_resource_scope(
        user,
        'wan_link',
        'test',
        tenant_id=tenant_id,
        site_id=payload.site_id or None,
    )
    result = asyncio.run(test_wan_link_configuration(payload.model_dump(exclude_none=True)))
    _outbound_audit(request, user, 'WAN_LINK_TEST_CONFIG', 'Tested an unsaved WAN link configuration', target_type='wan_link_configuration', target_id=payload.interface_id, details={'status': result.get('status'), 'error_code': result.get('error_code')})
    return result


@router.post('/monitoring/wan-links')
def create_monitoring_wan_link(
    request: Request,
    payload: WanLinkPayload,
    user=require_role("Operator"),
):
    from services.wan_circuit_service import save_wan_circuit
    tenant_id, device_scopes, _wan_scope = _wan_authorized_device_scope_context(user, 'create')
    enforce_resource_scope(
        user,
        'wan_link',
        'create',
        tenant_id=tenant_id,
        site_id=payload.site_id or None,
    )
    try:
        item = save_wan_circuit(
            _wan_circuit_payload(payload),
            tenant_id=tenant_id,
            actor_id=_wan_actor_id(user),
            allowed_device_scopes=device_scopes,
        )
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN link')
        raise HTTPException(status_code=400, detail={"code": "INVALID_WAN_LINK", "message": str(exc)}) from exc
    except Exception as exc:
        if 'UNIQUE' in str(exc).upper():
            raise HTTPException(status_code=409, detail={"code": "WAN_LINK_EXISTS", "message": "The device interface is already bound to a WAN link"}) from exc
        raise HTTPException(status_code=500, detail={"code": "WAN_LINK_SAVE_FAILED", "message": "Unable to save WAN link"}) from exc
    _outbound_audit(request, user, "WAN_LINK_CREATE", f"Created WAN link {item.get('link_name')}", target_type="wan_link", target_id=item.get("id"))
    return {"success": True, "item": item}


@router.patch('/monitoring/wan-links/{link_id}')
def update_monitoring_wan_link(
    link_id: str,
    request: Request,
    payload: WanLinkPayload,
    user=require_role("Operator"),
):
    from services.wan_circuit_service import get_wan_circuit, save_wan_circuit
    tenant_id, device_scopes, _wan_scope = _wan_authorized_device_scope_context(user, 'update')
    current = _enforce_wan_link_scope(
        user,
        get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)),
        'update',
    )
    enforce_resource_scope(
        user,
        'wan_link',
        'update',
        tenant_id=str(current.get('tenant_id') or tenant_id or 'tenant-default'),
        site_id=payload.site_id or None,
    )
    try:
        item = save_wan_circuit(
            _wan_circuit_payload(payload),
            tenant_id=tenant_id,
            actor_id=_wan_actor_id(user),
            link_id=link_id,
            allowed_device_scopes=device_scopes,
        )
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN link')
        status = 409 if 'version' in str(exc).lower() or 'conflict' in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail={"code": "WAN_CIRCUIT_UPDATE_CONFLICT" if status == 409 else "INVALID_WAN_LINK", "message": str(exc)}) from exc
    except Exception as exc:
        if 'UNIQUE' in str(exc).upper():
            raise HTTPException(status_code=409, detail={"code": "WAN_LINK_EXISTS", "message": "The device interface is already bound to a WAN link"}) from exc
        raise HTTPException(status_code=500, detail={"code": "WAN_LINK_SAVE_FAILED", "message": "Unable to update WAN link"}) from exc
    _outbound_audit(request, user, "WAN_LINK_UPDATE", f"Updated WAN link {item.get('link_name')}", target_type="wan_link", target_id=link_id)
    return {"success": True, "item": item}


@router.delete('/monitoring/wan-links/{link_id}')
def delete_monitoring_wan_link(link_id: str, request: Request, user=require_role("Operator")):
    from services.wan_circuit_service import archive_wan_circuit, get_wan_circuit
    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)), 'archive')
    if not archive_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user), actor_id=_wan_actor_id(user)):
        raise HTTPException(status_code=404, detail={"code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found"})
    _outbound_audit(request, user, "WAN_LINK_ARCHIVE", f"Archived WAN link {link_id}", target_type="wan_link", target_id=link_id)
    return {"success": True, "id": link_id}


@router.post('/monitoring/wan-trigger')
def trigger_monitoring_wan_collection(request: Request, user=require_role("Operator")):
    global _manual_probe_last_at
    actor_key = str(user.get('id') or user.get('username') or 'unknown')
    now = time.monotonic()
    with _manual_probe_lock:
        if now - _manual_probe_last_at.get(f'wan:{actor_key}', 0.0) < _MANUAL_PROBE_COOLDOWN_SECONDS:
            raise HTTPException(status_code=429, detail={'code': 'WAN_RATE_LIMITED', 'message': 'Please wait before triggering another WAN collection'})
        _manual_probe_last_at[f'wan:{actor_key}'] = now
    if not _wan_collection_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail={'code': 'WAN_COLLECTION_ALREADY_RUNNING', 'message': 'A WAN collection is already running'})
    try:
        _wan_require_global_scope(user, 'test')
        from services.wan_link_service import run_wan_collection_once
        result = run_wan_collection_once()
        _outbound_audit(request, user, "WAN_COLLECTION_TRIGGER", "Manually triggered WAN link collection", target_type="wan_link_collection")
        return result
    except Exception as exc:
        logger.exception("Manual WAN collection failed")
        raise HTTPException(status_code=500, detail={'code': 'WAN_COLLECTION_FAILED', 'message': 'WAN collection failed'}) from exc
    finally:
        _wan_collection_lock.release()


@router.post('/monitoring/wan-links/{link_id}/test')
def test_monitoring_wan_link(link_id: str, request: Request, user=require_role('Operator')):
    from services.wan_link_service import test_wan_link_collection
    from services.wan_circuit_service import get_wan_circuit
    _enforce_wan_link_scope(
        user,
        get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)),
        'test',
    )
    result = asyncio.run(test_wan_link_collection(link_id))
    if result is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    _outbound_audit(request, user, 'WAN_LINK_TEST', f'Tested WAN link {link_id}', target_type='wan_link', target_id=link_id, details={'status': result.get('status'), 'error_code': result.get('error_code')})
    return result


@router.get('/monitoring/wan-alert-events')
def get_monitoring_wan_alert_events(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: str = Query(default=''),
    severity: str = Query(default=''),
    site_id: str = Query(default=''),
    provider: str = Query(default=''),
    link_id: str = Query(default=''),
    keyword: str = Query(default=''),
    start_at: str = Query(default=''),
    end_at: str = Query(default=''),
    user=require_role('Viewer'),
):
    from services.wan_link_service import list_wan_alert_events
    try:
        scope = _wan_scope_kwargs(user, 'view')
        if site_id and scope['site_ids'] is not None and site_id not in scope['site_ids']:
            return {'items': [], 'total': 0, 'page': page, 'page_size': page_size, 'pages': 1}
        return list_wan_alert_events(
            page=page,
            page_size=page_size,
            status=status,
            severity=severity,
            site_id=site_id,
            provider=provider,
            link_id=link_id,
            keyword=keyword,
            start_at=start_at,
            end_at=end_at,
            **scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={'code': 'INVALID_ALERT_FILTER', 'message': str(exc)}) from exc


@router.patch('/monitoring/wan-alert-events/{event_id}')
def update_monitoring_wan_alert(event_id: str, payload: WanAlertWorkflowPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import update_wan_alert_workflow
    try:
        actor = _wan_scoped_actor(user, 'update')
        item = update_wan_alert_workflow(event_id, payload.action, {**actor, 'note': payload.note})
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN alert')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_ALERT_ACTION', 'message': str(exc)}) from exc
    if item is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_ALERT_NOT_FOUND', 'message': 'WAN alert event not found'})
    _outbound_audit(request, user, f'WAN_ALERT_{payload.action.upper()}', f'{payload.action.title()} WAN alert {event_id}', target_type='wan_alert_event', target_id=event_id)
    return {'success': True, 'item': item}


@router.get('/monitoring/wan-maintenance-windows')
def get_monitoring_wan_maintenance_windows(user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_maintenance_windows
    return {'items': list_wan_maintenance_windows(**_wan_scope_kwargs(user, 'view'))}


@router.post('/monitoring/wan-maintenance-windows')
def create_monitoring_wan_maintenance_window(payload: WanMaintenancePayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import upsert_wan_maintenance_window
    try:
        actor = _wan_scoped_actor(user, 'create')
        item = upsert_wan_maintenance_window(payload.model_dump(exclude_none=True), actor)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN maintenance window')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_MAINTENANCE_WINDOW', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_MAINTENANCE_CREATE', f'Created WAN maintenance window {item.get("name")}', target_type='wan_maintenance_window', target_id=item.get('id'))
    return {'success': True, 'item': item}


@router.delete('/monitoring/wan-maintenance-windows/{window_id}')
def delete_monitoring_wan_maintenance_window(window_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import delete_wan_maintenance_window
    scope = _wan_scope_kwargs(user, 'archive')
    try:
        deleted = delete_wan_maintenance_window(window_id, **scope)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN maintenance window')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_MAINTENANCE_WINDOW', 'message': str(exc)}) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail={'code': 'WAN_MAINTENANCE_NOT_FOUND', 'message': 'WAN maintenance window not found'})
    _outbound_audit(request, user, 'WAN_MAINTENANCE_DELETE', f'Deleted WAN maintenance window {window_id}', target_type='wan_maintenance_window', target_id=window_id)
    return {'success': True, 'id': window_id}


@router.patch('/monitoring/wan-maintenance-windows/{window_id}')
def update_monitoring_wan_maintenance_window(window_id: str, payload: WanMaintenancePayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import upsert_wan_maintenance_window
    try:
        actor = _wan_scoped_actor(user, 'update')
        item = upsert_wan_maintenance_window(payload.model_dump(exclude_none=True), actor, window_id=window_id)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN maintenance window')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_MAINTENANCE_WINDOW', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_MAINTENANCE_UPDATE', f'Updated WAN maintenance window {window_id}', target_type='wan_maintenance_window', target_id=window_id)
    return {'success': True, 'item': item}


@router.post('/monitoring/wan-reports')
def create_monitoring_wan_report(payload: WanReportPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import generate_wan_report
    try:
        actor = _wan_scoped_actor(user, 'create')
        result = generate_wan_report(payload.report_type, payload.period_start, payload.period_end, actor)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN report')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_REPORT', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_REPORT_GENERATE', f'Generated {payload.report_type} WAN report', target_type='wan_report', target_id=result.get('report_id'))
    return {'success': True, 'item': result}


@router.get('/monitoring/wan-reports')
def get_monitoring_wan_reports(report_type: str = Query(default=''), limit: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_reports
    return {'items': list_wan_reports(report_type=report_type, limit=limit, **_wan_scope_kwargs(user, 'view'))}


@router.get('/monitoring/wan-reports/{report_id}')
def get_monitoring_wan_report(report_id: str, user=require_role('Viewer')):
    from services.wan_p1_service import get_wan_report
    item = get_wan_report(report_id, **_wan_scope_kwargs(user, 'view'))
    if item is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_REPORT_NOT_FOUND', 'message': 'WAN report not found'})
    return {'item': item}


@router.post('/monitoring/wan-reports/{report_id}/export')
def export_monitoring_wan_report(report_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import mark_wan_report_exported
    actor = _wan_scoped_actor(user, 'update')
    scope = _wan_scope_kwargs(user, 'update')
    item = mark_wan_report_exported(report_id, actor, **scope)
    if item is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_REPORT_NOT_FOUND', 'message': 'Completed WAN report not found'})
    _outbound_audit(request, user, 'WAN_REPORT_EXPORT', f'Exported WAN report {report_id}', target_type='wan_report', target_id=report_id)
    return {'success': True, 'item': item}


@router.get('/monitoring/wan-probe-bindings')
def get_monitoring_wan_probe_bindings(link_id: str = Query(default=''), target_id: str = Query(default=''), purpose: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit
    from services.wan_p2_service import list_probe_bindings

    link_filter = link_id if isinstance(link_id, str) else ''
    target_filter = target_id if isinstance(target_id, str) else ''
    purpose_filter = purpose if isinstance(purpose, str) else ''
    scope = _wan_scope_kwargs(user, 'view')
    if link_filter:
        _enforce_wan_link_scope(
            user,
            get_wan_circuit(link_filter, tenant_id=_wan_tenant_filter(user)),
            'view',
        )
    items = list_probe_bindings(link_id=link_filter, target_id=target_filter, purpose=purpose_filter, **scope)
    if link_filter or not items:
        return {'items': items}

    visible_items = []
    visibility_by_link: dict[str, bool] = {}
    for item in items:
        item_link_id = str(item.get('link_id') or '')
        if item_link_id not in visibility_by_link:
            try:
                circuit = get_wan_circuit(item_link_id, tenant_id=_wan_tenant_filter(user))
                _enforce_wan_link_scope(user, circuit, 'view')
                visibility_by_link[item_link_id] = True
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                visibility_by_link[item_link_id] = False
        if visibility_by_link[item_link_id]:
            visible_items.append(item)
    return {'items': visible_items}


@router.get('/monitoring/wan-probe-capabilities')
def get_monitoring_wan_probe_capabilities(link_id: str = Query(min_length=1), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit
    from services.wan_p2_service import list_probe_capabilities

    _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user)), 'view')
    result = list_probe_capabilities(link_id, **_wan_scope_kwargs(user, 'view'))
    if result is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    return result


@router.post('/monitoring/wan-probe-bindings')
def create_monitoring_wan_probe_binding(payload: WanProbeBindingPayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import upsert_probe_binding
    try:
        actor = _wan_scoped_actor(user, 'create')
        from services.wan_circuit_service import get_wan_circuit
        _enforce_wan_link_scope(user, get_wan_circuit(payload.link_id, tenant_id=_wan_tenant_filter(user)), 'create')
        item = upsert_probe_binding(payload.model_dump(exclude_none=True), actor)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN probe binding')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_BINDING', 'message': str(exc)}) from exc
    except Exception as exc:
        if 'UNIQUE' in str(exc).upper():
            raise HTTPException(status_code=409, detail={'code': 'WAN_BINDING_EXISTS', 'message': 'This probe target is already bound to the link'}) from exc
        raise HTTPException(status_code=500, detail={'code': 'WAN_BINDING_SAVE_FAILED', 'message': 'Unable to save probe binding'}) from exc
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_CREATE', f'Created WAN probe binding {item.get("id")}', target_type='wan_probe_binding', target_id=item.get('id'))
    return {'success': True, 'item': item}


@router.patch('/monitoring/wan-probe-bindings/{binding_id}')
def update_monitoring_wan_probe_binding(binding_id: str, payload: WanProbeBindingUpdatePayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import list_probe_bindings, upsert_probe_binding
    from services.wan_circuit_service import get_wan_circuit
    try:
        actor = _wan_scoped_actor(user, 'update')
        scope = _wan_scope_kwargs(user, 'update')
        existing = list_probe_bindings(binding_id=binding_id, **scope)
        if not existing:
            raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
        current_link_id = str(existing[0].get('link_id') or '')
        _enforce_wan_link_scope(
            user,
            get_wan_circuit(current_link_id, tenant_id=_wan_tenant_filter(user)),
            'update',
        )
        if payload.link_id != current_link_id:
            raise HTTPException(status_code=400, detail={'code': 'WAN_BINDING_LINK_IMMUTABLE', 'message': 'Probe bindings cannot be moved to another circuit'})
        _enforce_wan_link_scope(user, get_wan_circuit(payload.link_id, tenant_id=_wan_tenant_filter(user)), 'update')
        item = upsert_probe_binding(payload.model_dump(exclude_none=True), actor, binding_id=binding_id)
    except HTTPException:
        raise
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN probe binding')
        if str(exc) == 'binding_version_conflict':
            raise HTTPException(status_code=409, detail={'code': 'WAN_BINDING_VERSION_CONFLICT', 'message': 'Probe binding changed since it was loaded'}) from exc
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_BINDING', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_UPDATE', f'Updated WAN probe binding {binding_id}', target_type='wan_probe_binding', target_id=binding_id)
    return {'success': True, 'item': item}


@router.delete('/monitoring/wan-probe-bindings/{binding_id}')
def delete_monitoring_wan_probe_binding(binding_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import delete_probe_binding, list_probe_bindings
    from services.wan_circuit_service import get_wan_circuit
    actor = _wan_scoped_actor(user, 'archive')
    scope = _wan_scope_kwargs(user, 'archive')
    existing = list_probe_bindings(binding_id=binding_id, **scope)
    if not existing:
        raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _enforce_wan_link_scope(
        user,
        get_wan_circuit(str(existing[0].get('link_id') or ''), tenant_id=_wan_tenant_filter(user)),
        'archive',
    )
    try:
        deleted = delete_probe_binding(binding_id, actor)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN probe binding')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_BINDING', 'message': str(exc)}) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_DELETE', f'Deleted WAN probe binding {binding_id}', target_type='wan_probe_binding', target_id=binding_id)
    return {'success': True, 'id': binding_id}


@router.post('/monitoring/wan-probe-bindings/{binding_id}/refresh-evidence')
def refresh_monitoring_wan_probe_evidence(binding_id: str, request: Request, user=require_role('Operator')):
    from services.wan_circuit_service import get_wan_circuit
    from services.wan_line_probe_service import refresh_probe_binding_evidence
    from services.wan_p2_service import list_probe_bindings

    scope = _wan_scope_kwargs(user, 'test')
    visible = list_probe_bindings(binding_id=binding_id, tenant_id=scope['tenant_id'], site_ids=scope['site_ids'])
    binding = next((item for item in visible if str(item.get('id') or '') == binding_id), None)
    if not binding:
        raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _enforce_wan_link_scope(
        user,
        get_wan_circuit(str(binding.get('link_id') or ''), tenant_id=_wan_tenant_filter(user)),
        'test',
    )
    try:
        result = refresh_probe_binding_evidence(binding_id, **scope)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN probe binding')
        raise HTTPException(status_code=409, detail={'code': 'WAN_BINDING_VERSION_CONFLICT', 'message': str(exc)}) from exc
    if result is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _outbound_audit(
        request,
        user,
        'WAN_PROBE_EVIDENCE_REFRESH',
        f'Refreshed route evidence for WAN probe binding {binding_id}',
        target_type='wan_probe_binding',
        target_id=binding_id,
        details={'evidence_status': (result.get('route_evidence') or {}).get('evidence_status')},
    )
    return {'success': True, 'item': result}


@router.get('/monitoring/wan-correlations')
def get_monitoring_wan_correlations(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), status: str = Query(default=''), code: str = Query(default=''), severity: str = Query(default=''), site_id: str = Query(default=''), provider: str = Query(default=''), keyword: str = Query(default=''), start_at: str = Query(default=''), end_at: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_p2_service import list_wan_correlation_events
    scope = _wan_scope_kwargs(user, 'view')
    if site_id and scope['site_ids'] is not None and site_id not in scope['site_ids']:
        return {'items': [], 'total': 0, 'page': page, 'page_size': page_size, 'pages': 1}
    return list_wan_correlation_events(page=page, page_size=page_size, status=status, code=code, severity=severity, site_id=site_id, provider=provider, keyword=keyword, start_at=start_at, end_at=end_at, **scope)


@router.get('/monitoring/wan-correlations/{event_id}')
def get_monitoring_wan_correlation(event_id: str, user=require_role('Viewer')):
    from services.wan_p2_service import get_wan_correlation_event
    item = get_wan_correlation_event(event_id, **_wan_scope_kwargs(user, 'view'))
    if item is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_CORRELATION_NOT_FOUND', 'message': 'WAN correlation event not found'})
    return {'item': item}


@router.get('/monitoring/wan-capacity-recommendations')
def get_monitoring_wan_capacity_recommendations(link_id: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_p2_service import list_wan_capacity_recommendations
    return {'items': list_wan_capacity_recommendations(link_id, **_wan_scope_kwargs(user, 'view'))}


@router.patch('/monitoring/wan-capacity-recommendations/{recommendation_id}')
def review_monitoring_wan_capacity(recommendation_id: str, payload: WanCapacityReviewPayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import update_wan_capacity_recommendation
    try:
        actor = _wan_scoped_actor(user, 'update')
        item = update_wan_capacity_recommendation(recommendation_id, payload.status, actor, payload.note)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN capacity recommendation')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_CAPACITY_STATUS', 'message': str(exc)}) from exc
    if item is None:
        raise HTTPException(status_code=404, detail={'code': 'WAN_CAPACITY_NOT_FOUND', 'message': 'WAN capacity recommendation not found'})
    _outbound_audit(request, user, 'WAN_CAPACITY_REVIEW', f'Reviewed WAN capacity recommendation {recommendation_id}', target_type='wan_capacity_recommendation', target_id=recommendation_id, details={'status': payload.status})
    return {'success': True, 'item': item}


@router.get('/monitoring/wan-cockpit')
def get_monitoring_wan_cockpit(user=require_role('Viewer')):
    from services.wan_p2_service import get_wan_cockpit
    return get_wan_cockpit(**_wan_scope_kwargs(user, 'view'))


@router.post('/monitoring/wan-correlation-recompute')
def recompute_monitoring_wan_correlations(request: Request, user=require_role('Operator')):
    from services.wan_p2_service import recompute_wan_correlations
    _wan_require_global_scope(user, 'update')
    result = recompute_wan_correlations()
    _outbound_audit(request, user, 'WAN_CORRELATION_RECOMPUTE', 'Recomputed WAN correlation events', target_type='wan_correlation')
    return result


@router.post('/monitoring/wan-capacity-recompute')
def recompute_monitoring_wan_capacity(request: Request, user=require_role('Operator')):
    from services.wan_p2_service import build_capacity_recommendations
    _wan_require_global_scope(user, 'update')
    result = build_capacity_recommendations()
    _outbound_audit(request, user, 'WAN_CAPACITY_RECOMPUTE', 'Recomputed WAN capacity recommendations', target_type='wan_capacity')
    return result


@router.get('/monitoring/wan-link-groups')
def get_monitoring_wan_link_groups(user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_link_groups
    return {'items': list_wan_link_groups(**_wan_scope_kwargs(user, 'view'))}


@router.post('/monitoring/wan-link-groups')
def create_monitoring_wan_link_group(payload: WanLinkGroupPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import upsert_wan_link_group
    try:
        data = payload.model_dump(exclude_none=True)
        data['members'] = [item.model_dump() for item in payload.members]
        item = upsert_wan_link_group(data, _wan_scoped_actor(user, 'create'))
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN link group')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_GROUP', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_GROUP_CREATE', f'Created WAN link group {item.get("group_name")}', target_type='wan_link_group', target_id=item.get('id'))
    return {'success': True, 'item': item}


@router.patch('/monitoring/wan-link-groups/{group_id}')
def update_monitoring_wan_link_group(group_id: str, payload: WanLinkGroupPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import upsert_wan_link_group
    try:
        data = payload.model_dump(exclude_none=True)
        data['members'] = [item.model_dump() for item in payload.members]
        item = upsert_wan_link_group(data, _wan_scoped_actor(user, 'update'), group_id=group_id)
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource='WAN link group')
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_GROUP', 'message': str(exc)}) from exc
    _outbound_audit(request, user, 'WAN_GROUP_UPDATE', f'Updated WAN link group {group_id}', target_type='wan_link_group', target_id=group_id)
    return {'success': True, 'item': item}


def _wan_service_site_intersection(
    left: tuple[str, ...] | None,
    right: tuple[str, ...] | None,
) -> tuple[str, ...] | None:
    if left is None:
        return right
    if right is None:
        return left
    return tuple(sorted(set(left) & set(right)))


def _wan_service_authorization_context(user: dict, action: str = 'view') -> dict[str, Any]:
    """Resolve WAN and asset scopes, intersecting read access for mutations."""
    tenant_id, device_scopes, wan_scope = _wan_authorized_device_scope_context(user, action)
    site_ids = wan_scope.site_ids
    if action != 'view':
        view_tenant, view_device_scopes, view_wan_scope = _wan_authorized_device_scope_context(user, 'view')
        tenants = {str(value).strip() for value in (tenant_id, view_tenant) if value}
        if len(tenants) > 1:
            raise HTTPException(status_code=403, detail={
                'code': 'WAN_SERVICE_SCOPE_MISMATCH',
                'message': 'WAN service and read authorization scopes do not agree',
            })
        tenant_id = next(iter(tenants), _wan_tenant_filter(user) or '')
        site_ids = _wan_service_site_intersection(wan_scope.site_ids, view_wan_scope.site_ids)
        device_scopes = tuple(dict.fromkeys((*device_scopes, *view_device_scopes)))
        wan_scope = RackScope(
            tenant_id=tenant_id or None,
            site_ids=site_ids,
            device_group_ids=wan_scope.device_group_ids,
        )
    return {
        'tenant_id': str(tenant_id or _wan_tenant_filter(user) or ''),
        'site_ids': site_ids,
        'device_scopes': tuple(device_scopes),
        'wan_scope': wan_scope,
    }


def _wan_service_kwargs(context: dict[str, Any], *, tenant_id: str | None = None) -> dict[str, Any]:
    return {
        'tenant_id': str(tenant_id if tenant_id is not None else context['tenant_id']),
        'site_ids': context['site_ids'],
    }


def _wan_service_endpoint_visible(
    endpoint: dict[str, Any],
    *,
    service_tenant: str,
    context: dict[str, Any],
) -> bool:
    site_id = str(endpoint.get('site_id') or '').strip()
    if not site_id:
        return False
    allowed_sites = context['site_ids']
    if allowed_sites is not None and site_id not in allowed_sites:
        return False

    device_id = str(endpoint.get('device_id') or '').strip()
    interface_id = str(endpoint.get('interface_id') or '').strip()
    has_cmdb_identity = bool(device_id or interface_id or endpoint.get('if_index') not in (None, ''))
    endpoint_type = str(endpoint.get('endpoint_type') or '').strip().lower()
    # The service normalizer treats any supplied CMDB identity as managed,
    # even when a caller explicitly sent endpoint_type="unmanaged".
    if has_cmdb_identity or endpoint_type == 'managed':
        if not device_id or not interface_id:
            return False
        cache = context.setdefault('_device_visibility_cache', {})
        cache_key = (service_tenant, device_id, site_id)
        if cache_key in cache:
            return bool(cache[cache_key])
        from services.wan_circuit_service import list_wan_link_options_scoped

        options = list_wan_link_options_scoped(
            tenant_id=service_tenant,
            site_ids=context['site_ids'],
            device_scopes=context['device_scopes'],
            mode='devices',
            device_id=device_id,
            page=1,
            page_size=1,
        )
        visible = any(
            str(item.get('id') or '') == device_id
            and str(item.get('site_id') or '').strip() == site_id
            for item in options.get('devices', [])
        )
        cache[cache_key] = visible
        return visible

    cache = context.setdefault('_device_visibility_cache', {})
    cache_key = (service_tenant, '', site_id)
    if cache_key in cache:
        return bool(cache[cache_key])
    visible = _wan_endpoint_visible_to_scope(
        {**endpoint, 'endpoint_type': 'unmanaged'},
        tenant_id=service_tenant,
        device_scopes=context['device_scopes'],
        wan_scope=context['wan_scope'],
    )
    cache[cache_key] = visible
    return visible


def _wan_service_circuit_visible(
    circuit_id: str,
    *,
    service_tenant: str,
    user: dict,
    context: dict[str, Any],
) -> bool:
    cache = context.setdefault('_circuit_visibility_cache', {})
    cache_key = (service_tenant, circuit_id)
    if cache_key in cache:
        return bool(cache[cache_key])
    from services.wan_circuit_service import get_wan_circuit

    circuit = get_wan_circuit(circuit_id, tenant_id=service_tenant or None)
    if not circuit:
        cache[cache_key] = False
        return False
    try:
        _enforce_wan_link_scope(user, circuit, 'view')
    except HTTPException as exc:
        if exc.status_code == 404:
            cache[cache_key] = False
            return False
        raise

    circuit_tenant = str(circuit.get('tenant_id') or 'tenant-default')
    if circuit_tenant != service_tenant:
        cache[cache_key] = False
        return False
    circuit_site = str(circuit.get('site_id') or '').strip()
    if not circuit_site or (context['site_ids'] is not None and circuit_site not in context['site_ids']):
        cache[cache_key] = False
        return False

    endpoints = circuit.get('endpoints')
    if not isinstance(endpoints, list) or not endpoints:
        legacy_device_id = str(circuit.get('device_id') or '').strip()
        if not legacy_device_id:
            cache[cache_key] = False
            return False
        endpoints = [{
            'endpoint_type': 'managed',
            'site_id': circuit_site,
            'device_id': legacy_device_id,
            'interface_id': str(circuit.get('interface_id') or '').strip(),
            'if_index': circuit.get('if_index'),
        }]
    visible = all(
        _wan_service_endpoint_visible(
            endpoint,
            service_tenant=service_tenant,
            context=context,
        )
        for endpoint in endpoints
    )
    cache[cache_key] = visible
    return visible


def _wan_service_detail_visible(item: dict[str, Any], *, user: dict, context: dict[str, Any]) -> bool:
    service_tenant = str(item.get('tenant_id') or 'tenant-default')
    if context['tenant_id'] and service_tenant != context['tenant_id']:
        return False
    endpoints = item.get('endpoints')
    members = item.get('members')
    if not isinstance(endpoints, list) or not 2 <= len(endpoints) <= 100:
        return False
    keys = [str(endpoint.get('endpoint_key') or '').strip() for endpoint in endpoints]
    if any(not key for key in keys) or len(set(keys)) != len(keys):
        return False
    if not isinstance(members, list):
        return False
    if not all(
        _wan_service_endpoint_visible(
            endpoint,
            service_tenant=service_tenant,
            context=context,
        )
        for endpoint in endpoints
    ):
        return False
    return all(
        bool(str(member.get('circuit_id') or '').strip())
        and _wan_service_circuit_visible(
            str(member.get('circuit_id') or '').strip(),
            service_tenant=service_tenant,
            user=user,
            context=context,
        )
        for member in members
    )


def _wan_service_payload_resources_visible(
    payload: dict[str, Any],
    *,
    service_tenant: str,
    user: dict,
    context: dict[str, Any],
) -> bool:
    endpoints = payload.get('endpoints')
    members = payload.get('members')
    if not isinstance(endpoints, list) or not 2 <= len(endpoints) <= 100:
        return False
    keys = [str(endpoint.get('endpoint_key') or '').strip() for endpoint in endpoints]
    if any(not key for key in keys) or len(set(keys)) != len(keys):
        return False
    if not all(
        _wan_service_endpoint_visible(
            endpoint,
            service_tenant=service_tenant,
            context=context,
        )
        for endpoint in endpoints
    ):
        return False
    if not isinstance(members, list):
        return False
    return all(
        bool(str(member.get('circuit_id') or '').strip())
        and _wan_service_circuit_visible(
            str(member.get('circuit_id') or '').strip(),
            service_tenant=service_tenant,
            user=user,
            context=context,
        )
        for member in members
    )


def _wan_service_get_visible_detail(service_id: str, *, user: dict, context: dict[str, Any]) -> dict[str, Any]:
    from services.wan_service_service import get_wan_service

    item = get_wan_service(service_id, **_wan_service_kwargs(context))
    if not item or not _wan_service_detail_visible(item, user=user, context=context):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_NOT_FOUND',
            'message': 'WAN service not found',
        })
    return item


def _wan_service_all_list_items(list_function, *, context: dict[str, Any], **filters) -> list[dict[str, Any]]:
    page_size = 100
    first = list_function(page=1, page_size=page_size, **filters, **_wan_service_kwargs(context))
    items = list(first.get('items') or [])
    try:
        pages = max(1, int(first.get('pages') or 1))
    except (TypeError, ValueError, OverflowError):
        pages = 1
    for page in range(2, pages + 1):
        result = list_function(page=page, page_size=page_size, **filters, **_wan_service_kwargs(context))
        items.extend(result.get('items') or [])
    return items


def _wan_service_authorized_list(list_function, detail_function, *, user: dict, context: dict[str, Any], **filters) -> list[dict[str, Any]]:
    visible: list[dict[str, Any]] = []
    for summary in _wan_service_all_list_items(list_function, context=context, **filters):
        service_id = str(summary.get('id') or '').strip()
        if not service_id:
            continue
        detail_tenant = str(summary.get('tenant_id') or context['tenant_id'])
        detail = detail_function(
            service_id,
            tenant_id=detail_tenant,
            site_ids=context['site_ids'],
        )
        if detail and _wan_service_detail_visible(detail, user=user, context=context):
            visible.append(summary)
    return visible


def _wan_service_overview_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        'total_services': len(items),
        'active_services': 0,
        'inactive_services': 0,
        'retired_services': 0,
        'path_healthy_services': 0,
        'path_degraded_services': 0,
        'path_unhealthy_services': 0,
        'path_unknown_services': 0,
    }
    for item in items:
        lifecycle = str(item.get('status') or 'active')
        if lifecycle in {'active', 'inactive', 'retired'}:
            counts[f'{lifecycle}_services'] += 1
        service_status = str(item.get('service_path_status') or 'unknown')
        status_key = f'path_{service_status}_services'
        if status_key in {'path_healthy_services', 'path_degraded_services', 'path_unhealthy_services', 'path_unknown_services'}:
            counts[status_key] += 1
        else:
            counts['path_unknown_services'] += 1
    return counts


def _wan_service_raise_error(exc: Exception) -> None:
    from services.wan_service_service import WanServiceScopeError, WanServiceVersionConflictError

    if isinstance(exc, WanServiceScopeError):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_NOT_FOUND',
            'message': 'WAN service not found in the authorized scope',
        }) from exc
    if isinstance(exc, WanServiceVersionConflictError):
        raise HTTPException(status_code=409, detail={
            'code': 'WAN_SERVICE_VERSION_CONFLICT',
            'message': 'WAN service changed since it was loaded',
        }) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail={
            'code': 'INVALID_WAN_SERVICE',
            'message': str(exc),
        }) from exc
    if 'unique' in str(exc).lower() or 'duplicate key' in str(exc).lower():
        raise HTTPException(status_code=409, detail={
            'code': 'WAN_SERVICE_EXISTS',
            'message': 'A service with this code already exists in the tenant',
        }) from exc
    raise exc


@router.get('/monitoring/wan-services/overview')
def get_monitoring_wan_service_overview(user=require_role('Viewer')):
    from services.wan_service_service import get_wan_service, list_wan_services

    context = _wan_service_authorization_context(user, 'view')
    items = _wan_service_authorized_list(
        list_wan_services,
        get_wan_service,
        user=user,
        context=context,
    )
    return _wan_service_overview_counts(items)


@router.get('/monitoring/wan-services')
def get_monitoring_wan_services(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str = Query(default='', max_length=160),
    service_type: WanLogicalServiceTypeValue | Literal[''] | None = Query(default=None),
    status: WanLogicalServiceStatusValue | Literal[''] | None = Query(default=None),
    user=require_role('Viewer'),
):
    from services.wan_service_service import get_wan_service, list_wan_services

    context = _wan_service_authorization_context(user, 'view')
    filters = {
        'keyword': keyword,
        'service_type': service_type or '',
        'status': status or '',
    }
    items = _wan_service_authorized_list(
        list_wan_services,
        get_wan_service,
        user=user,
        context=context,
        **filters,
    )
    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size)
    offset = (page - 1) * page_size
    return {
        'items': items[offset:offset + page_size],
        'total': total,
        'summary': _wan_service_overview_counts(items),
        'page': page,
        'page_size': page_size,
        'pages': pages,
    }


@router.get('/monitoring/wan-services/{service_id}/sla')
def get_monitoring_wan_service_sla(
    service_id: str,
    hours: int = Query(default=24, ge=1, le=8760),
    path_scope: Literal['', 'ce_pe', 'ce_ce', 'end_to_end'] = Query(default=''),
    user=require_role('Viewer'),
):
    from services.wan_service_service import get_wan_service_sla

    context = _wan_service_authorization_context(user, 'view')
    item = _wan_service_get_visible_detail(service_id, user=user, context=context)
    kwargs = _wan_service_kwargs(context, tenant_id=str(item.get('tenant_id') or context['tenant_id']))
    try:
        result = get_wan_service_sla(service_id, hours=hours, path_scope=path_scope, **kwargs)
    except ValueError as exc:
        _wan_service_raise_error(exc)
    if result is None:
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_NOT_FOUND',
            'message': 'WAN service not found',
        })
    latest_path_status = result.get('latest_path_status', result.get('status', 'unknown'))
    latest_path_reason = result.get('latest_path_reason', result.get('reason', 'insufficient_data'))
    samples = []
    for sample in result.get('samples') or []:
        if not isinstance(sample, dict):
            continue
        path_sample = dict(sample)
        sample_status = path_sample.pop('effective_status', path_sample.pop('status', 'unknown'))
        sample_reason = path_sample.pop('effective_reason', path_sample.pop('reason', 'insufficient_data'))
        path_sample.pop('status', None)
        path_sample.pop('reason', None)
        path_sample['path_status'] = sample_status or 'unknown'
        path_sample['path_reason'] = sample_reason or 'insufficient_data'
        samples.append(path_sample)
    safe_fields = (
        'service_id', 'configuration_version', 'path_scope', 'last_observed_at',
        'evidence_count', 'window_hours',
    )
    return {
        **{key: result[key] for key in safe_fields if key in result},
        'sla_status': 'insufficient_data',
        'sla_reason': 'policy_and_coverage_unavailable',
        'latest_path_status': latest_path_status or 'unknown',
        'latest_path_reason': latest_path_reason or 'insufficient_data',
        'samples': samples,
    }


@router.get('/monitoring/wan-services/{service_id}/correlations')
def get_monitoring_wan_service_correlations(
    service_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_role('Viewer'),
):
    from services.wan_circuit_service import get_wan_circuit
    from services.wan_p2_service import list_wan_correlation_events

    context = _wan_service_authorization_context(user, 'view')
    item = _wan_service_get_visible_detail(service_id, user=user, context=context)
    service_tenant = str(item.get('tenant_id') or context['tenant_id'])
    events_by_id: dict[str, dict[str, Any]] = {}
    for member in item.get('members') or []:
        circuit_id = str(member.get('circuit_id') or '').strip()
        circuit = get_wan_circuit(circuit_id, tenant_id=service_tenant or None) if circuit_id else None
        if not circuit or not _wan_service_circuit_visible(
            circuit_id,
            service_tenant=service_tenant,
            user=user,
            context=context,
        ):
            continue
        site_id = str(circuit.get('site_id') or '').strip()
        page_number = 1
        while True:
            result = list_wan_correlation_events(
                page=page_number,
                page_size=100,
                site_id=site_id,
                tenant_id=service_tenant,
                site_ids=context['site_ids'],
            )
            for event in result.get('items') or []:
                if str(event.get('correlation_group') or '') != f'link:{circuit_id}':
                    continue
                event_id = str(event.get('id') or '')
                if not event_id:
                    continue
                events_by_id[event_id] = {
                    **event,
                    'resource_type': 'wan_link',
                    'resource_id': circuit_id,
                    'service_id': service_id,
                    'association_type': 'service_member',
                    'association_label': '成员线路关联事件',
                    'service_health_evidence': False,
                }
            if page_number >= int(result.get('pages') or 1):
                break
            page_number += 1

    events = sorted(
        events_by_id.values(),
        key=lambda event: (str(event.get('starts_at') or ''), str(event.get('id') or '')),
        reverse=True,
    )
    total = len(events)
    pages = max(1, (total + page_size - 1) // page_size)
    offset = (page - 1) * page_size
    return {
        'service_id': service_id,
        'resource_type': 'wan_service',
        'resource_id': service_id,
        'association_type': 'service_member',
        'association_label': '成员线路关联事件',
        'service_health_evidence': False,
        'items': events[offset:offset + page_size],
        'total': total,
        'page': page,
        'page_size': page_size,
        'pages': pages,
    }


@router.get('/monitoring/wan-services/{service_id}')
def get_monitoring_wan_service(service_id: str, user=require_role('Viewer')):
    context = _wan_service_authorization_context(user, 'view')
    return {'item': _wan_service_get_visible_detail(service_id, user=user, context=context)}


@router.post('/monitoring/wan-services')
def create_monitoring_wan_service(payload: WanServiceCreatePayload, request: Request, user=require_role('Operator')):
    from services.wan_service_service import upsert_wan_service

    context = _wan_service_authorization_context(user, 'create')
    tenant_id = str(context['tenant_id'] or _wan_tenant_filter(user) or 'tenant-default')
    data = payload.model_dump(exclude_none=True)
    if not _wan_service_payload_resources_visible(
        data,
        service_tenant=tenant_id,
        user=user,
        context=context,
    ):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_SCOPE_DENIED',
            'message': 'A service endpoint or member circuit is outside the authorized scope',
        })
    try:
        item = upsert_wan_service(
            data,
            tenant_id=tenant_id,
            site_ids=context['site_ids'],
            actor_id=_wan_actor_id(user),
        )
    except Exception as exc:
        _wan_service_raise_error(exc)
    context.pop('_device_visibility_cache', None)
    context.pop('_circuit_visibility_cache', None)
    if not _wan_service_detail_visible(item, user=user, context=context):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_NOT_FOUND',
            'message': 'WAN service not found in the authorized scope',
        })
    _outbound_audit(
        request,
        user,
        'WAN_SERVICE_CREATE',
        f'Created WAN logical service {item.get("id")}',
        target_type='wan_service',
        target_id=item.get('id'),
    )
    return {'success': True, 'item': item}


@router.patch('/monitoring/wan-services/{service_id}')
def update_monitoring_wan_service(
    service_id: str,
    payload: WanServiceUpdatePayload,
    request: Request,
    user=require_role('Operator'),
):
    from services.wan_service_service import upsert_wan_service

    context = _wan_service_authorization_context(user, 'update')
    current = _wan_service_get_visible_detail(service_id, user=user, context=context)
    effective_tenant = str(current.get('tenant_id') or context['tenant_id'] or 'tenant-default')
    data = payload.model_dump(exclude_unset=True, exclude_none=True, exclude={'expected_version'})
    if not data:
        raise HTTPException(status_code=422, detail={
            'code': 'INVALID_WAN_SERVICE',
            'message': 'At least one service field must be updated',
        })
    candidate = {
        'endpoints': data.get('endpoints', current.get('endpoints')),
        'members': data.get('members', current.get('members')),
    }
    # Normalize nested Pydantic models into service input dictionaries.
    candidate = {
        key: [value.model_dump(exclude_none=True) if hasattr(value, 'model_dump') else value for value in values]
        for key, values in candidate.items()
    }
    data.update(candidate)
    if not _wan_service_payload_resources_visible(
        data,
        service_tenant=effective_tenant,
        user=user,
        context=context,
    ):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_SCOPE_DENIED',
            'message': 'A service endpoint or member circuit is outside the authorized scope',
        })
    try:
        item = upsert_wan_service(
            data,
            service_id=service_id,
            tenant_id=effective_tenant,
            site_ids=context['site_ids'],
            actor_id=_wan_actor_id(user),
            expected_version=payload.expected_version,
        )
    except Exception as exc:
        _wan_service_raise_error(exc)
    context.pop('_device_visibility_cache', None)
    context.pop('_circuit_visibility_cache', None)
    if not _wan_service_detail_visible(item, user=user, context=context):
        raise HTTPException(status_code=404, detail={
            'code': 'WAN_SERVICE_NOT_FOUND',
            'message': 'WAN service not found in the authorized scope',
        })
    _outbound_audit(
        request,
        user,
        'WAN_SERVICE_UPDATE',
        f'Updated WAN logical service {service_id}',
        target_type='wan_service',
        target_id=service_id,
        details={'configuration_version': item.get('configuration_version')},
    )
    return {'success': True, 'item': item}
