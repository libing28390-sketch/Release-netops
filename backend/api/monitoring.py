from concurrent.futures import Future
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional
import asyncio, heapq, json, logging, math, os, re, threading, time, uuid
from pydantic import BaseModel, Field, model_validator
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from api.users import validate_session_token
from core.rbac import enforce_resource_scope, require_role, resource_action_allowed
from core.tenant_policy import tenant_scope_for_user
from database import get_db_connection, fetch_interface_data, fetch_interface_data_for_devices
from services.audit_service import log_audit_event
from services.device_health_service import annotate_devices_with_health, summarize_monitoring_devices, load_devices_for_health
from services.collection_status_service import collection_status_summary, list_collection_status, overview_collection_rows
from services.collection_diagnostics_service import diagnose_device_collection
from services.snmp_hardware_status_service import current_hardware_component_statuses, summarize_hardware_component_statuses as _summarize_hardware_component_statuses
from services.snmp_counter_service import serialize_counter_value
from services.monitoring_incident_service import (
    append_incident_timeline, assign_incident, get_incident, get_incident_impact,
    list_incidents, recommend_incident_playbooks, update_incident_status,
)
from services.metric_provider import extract_instant_metric_value, provider_from_environment
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate
router = APIRouter()
logger = logging.getLogger(__name__)
_SERVER_PLATFORMS = {'linux', 'ubuntu', 'centos', 'debian', 'redhat'}
_OVERVIEW_CACHE_TTL_SECONDS = 30
_overview_cache_lock = threading.Lock()
_overview_cache: dict[tuple[str, str], dict[str, Any]] = {}
_overview_inflight: dict[tuple[str, str], threading.Event] = {}
_NETWORK_DEVICE_PREDICATE = (
    "LOWER(COALESCE(d.platform, '')) NOT LIKE '%linux%' AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%ubuntu%' "
    "AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%centos%' AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%debian%' "
    "AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%redhat%' AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%rocky%' "
    "AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%alma%' AND LOWER(COALESCE(d.platform, '')) NOT LIKE '%' || 'server' || '%' "
    "AND LOWER(COALESCE(d.device_category, '')) NOT LIKE '%' || 'server' || '%' "
    "AND LOWER(COALESCE(d.role, '')) NOT LIKE '%' || 'server' || '%' "
    "AND LOWER(COALESCE(pa.asset_type, '')) NOT LIKE '%' || 'server' || '%'"
)
_SITE_DISPLAY_EXPR = "COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '')"
_TREND_METRIC_KEYS = ('total_in_bps', 'total_out_bps', 'peak_bw_in_pct', 'peak_bw_out_pct', 'total_in_pkts', 'total_out_pkts', 'total_errors', 'total_drops', 'total_crc_errors')
def _serialize_api_counters(item: dict[str, Any], fields: tuple[str, ...]) -> None:
    invalid: list[str] = []
    for f in fields:
        if item.get(f) is not None:
            item[f] = serialize_counter_value(item[f])
            if item[f] is None:
                invalid.append(f)
    if invalid:
        if item.get('counter_quality') not in {'suspicious_uniform', 'stale', 'partial'}:
            item['counter_quality'] = 'invalid'
        item['counter_quality_reason'] = 'counter value is not exactly representable: ' + ', '.join(invalid)

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _is_server_device(device: dict[str, Any]) -> bool:
    return str(device.get('platform') or '').lower() in _SERVER_PLATFORMS or 'server' in str(device.get('device_category') or '').lower()
def _load_visible_device(conn, device_id: str, user: Any, cols: str) -> dict[str, Any]:
    tc, tp = _monitoring_tenant_scope(user, device_alias='d', conn=conn)
    row = conn.execute(f"SELECT {cols} FROM devices d WHERE d.id = ?{tc}", (device_id, *tp)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Device not found')
    return dict(row)
def _require_found(item: Any, code: str, message: str):
    if item is None:
        raise HTTPException(status_code=404, detail={'code': code, 'message': message})
    return item
def _paginate(items: list[dict[str, Any]], page: int, page_size: int, **extra: Any) -> dict[str, Any]:
    total, off = len(items), (page - 1) * page_size
    return {**extra, 'items': items[off:off + page_size], 'total': total, 'page': page, 'page_size': page_size, 'pages': max(1, (total + page_size - 1) // page_size)}
def _site_out_of_scope(site_id: str, site_ids: tuple[str, ...] | None) -> bool:
    return bool(site_id and site_ids is not None and site_id not in site_ids)
def _empty_page(page: int, page_size: int, **extra: Any) -> dict[str, Any]:
    return {'items': [], 'total': 0, 'page': page, 'page_size': page_size, **extra}
def _require_monitoring_session(request: Request) -> dict:
    auth = request.headers.get('Authorization', '')
    session = validate_session_token(auth.replace('Bearer ', '') if auth.startswith('Bearer ') else '')
    if not session:
        raise HTTPException(status_code=401, detail='Not authenticated')
    return session
def _monitoring_scope(conn, user: Any) -> RackScope:
    return allowed_resource_scope(conn, user, 'asset', 'view') if isinstance(user, dict) else RackScope()
def _monitoring_scope_predicate(scope: RackScope, *, device_alias: str = 'd') -> tuple[str, tuple[Any, ...]]:
    pred, params = device_scope_predicate(scope, device_alias=device_alias)
    clauses, values = ([pred] if pred else []), list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({device_alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return ' AND '.join(clauses), tuple(values)
def _monitoring_tenant_scope(user: Any, *, device_alias: str | None = None, conn=None) -> tuple[str, tuple[Any, ...]]:
    owned = conn is None and isinstance(user, dict)
    sconn = get_db_connection() if owned else conn
    try:
        scope = _monitoring_scope(sconn, user) if sconn is not None else RackScope()
        pred, params = _monitoring_scope_predicate(scope, device_alias=device_alias or 'd')
        return (f' AND ({pred})' if pred else ''), params
    finally:
        if owned and sconn is not None:
            sconn.close()
def _is_virtual_interface_name(name: object) -> bool:
    lo = str(name or '').strip().casefold()
    return not lo or lo.startswith(('lo', 'loopback', 'inloopback', 'vl', 'vlan', 'tu', 'tunnel')) or 'tunnel' in lo or any(s in lo for s in ('null', 'nu0', 'unrouted', 'stack', 'cpu', 'async', 'voip', 'vo0'))

_monitoring_tenant_id = tenant_scope_for_user
def _has_scope_filter(scope: RackScope) -> bool:
    return scope.tenant_id is not None or scope.site_ids is not None or scope.device_group_ids is not None
def _assert_monitoring_device_visible(conn, device_id: str, user: Any) -> None:
    pred, sparams = _monitoring_scope_predicate(_monitoring_scope(conn, user), device_alias='d')
    if not conn.execute(f"SELECT 1 FROM devices d WHERE {' AND '.join(['d.id = ?', *([pred] if pred else [])])}", (device_id, *sparams)).fetchone():
        raise HTTPException(status_code=404, detail='Device not found')
def _assert_monitoring_incident_visible(conn, incident_id: str, user: Any) -> None:
    scope = _monitoring_scope(conn, user)
    if not _has_scope_filter(scope):
        return
    ppred, pparams = _monitoring_scope_predicate(scope, device_alias='primary_device')
    rpred, rparams = _monitoring_scope_predicate(scope, device_alias='related_device')
    row = conn.execute(
        f"SELECT i.id FROM monitoring_incidents i WHERE i.id = ? AND i.primary_device_id IS NOT NULL "
        f"AND EXISTS (SELECT 1 FROM devices primary_device WHERE primary_device.id = i.primary_device_id {'AND ' + ppred if ppred else ''}) "
        f"AND NOT EXISTS (SELECT 1 FROM monitoring_incident_alerts ia JOIN alert_events a ON a.id = ia.alert_id "
        f"WHERE ia.incident_id = i.id AND (a.device_id IS NULL OR NOT EXISTS (SELECT 1 FROM devices related_device WHERE related_device.id = a.device_id {'AND ' + rpred if rpred else ''})))",
        (incident_id, *pparams, *rparams),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Incident not found')
def _filter_monitoring_incident_impact(conn, impact: dict[str, Any], scope: RackScope) -> dict[str, Any]:
    if not _has_scope_filter(scope):
        return impact
    nodes = [i for i in impact.get('nodes') or [] if isinstance(i, dict)]
    cids = sorted({str(i.get('id') or '').strip() for i in nodes if i.get('id')})
    vis_ids, vis_sids = set(), set()
    if cids:
        ssql, sparams = _monitoring_scope_predicate(scope, device_alias='d')
        ph = ','.join('?' for _ in cids)
        where_parts = [f'd.id IN ({ph})', *([ssql] if ssql else [])]
        vrows = conn.execute(f"SELECT d.id, COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) AS site_id FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE {' AND '.join(where_parts)}", (*cids, *sparams)).fetchall()
        vis_ids, vis_sids = {str(r['id']) for r in vrows}, {str(r['site_id']) for r in vrows if r['site_id']}
    fnodes = [i for i in nodes if str(i.get('id') or '') in vis_ids]
    flinks = [i for i in impact.get('links') or [] if isinstance(i, dict) and str(i.get('source_device_id') or '') in vis_ids and str(i.get('target_device_id') or '') in vis_ids]
    impact['nodes'], impact['links'] = fnodes, flinks
    impact.setdefault('summary', {}).update({'topology_nodes': len(fnodes), 'related_links': len(flinks), 'topology_available': bool(flinks)})
    if isinstance(inf := impact.get('inference'), dict) and str(inf.get('candidate_device_id') or '') not in vis_ids:
        inf.update({'candidate_device_id': None, 'candidate_hostname': None, 'candidate_score': None})
    if isinstance(bi := impact.get('business_impact'), dict):
        srows = conn.execute(f"SELECT id, site_name FROM sites WHERE id IN ({','.join('?' for _ in vis_sids)})", tuple(sorted(vis_sids))).fetchall() if vis_sids else []
        vis_snames = {str(v) for r in srows for v in (r['id'], r['site_name']) if v}
        bi.update({'sites': [v for v in bi.get('sites') or [] if str(v) in vis_snames], 'contacts': [i for i in bi.get('contacts') or [] if isinstance(i, dict) and str(i.get('site_id') or '') in vis_sids], 'services': [], 'business_units': [], 'owners': []})
    return impact

class MonitoringIncidentStatusRequest(BaseModel):
    status: Literal['acknowledged', 'investigating'] = 'acknowledged'

class MonitoringIncidentAssignRequest(BaseModel):
    assignee: str = Field(min_length=1, max_length=120)

class MonitoringIncidentPlaybookExecuteRequest(BaseModel):
    scenario_id: str = Field(min_length=1, max_length=160)
    variables: dict[str, Any] = Field(default_factory=dict)

@router.get('/monitoring/collection-status')
def monitoring_collection_status(device_id: Optional[str] = Query(default=None), site_id: Optional[str] = Query(default=None), collector: Optional[str] = Query(default=None), user=require_role('Viewer'), anomaly_limit: int | None = None):
    if anomaly_limit is not None and not 1 <= anomaly_limit <= 100:
        raise HTTPException(status_code=422, detail='anomaly_limit must be between 1 and 100')
    with _db() as conn:
        scope = _monitoring_scope(conn, user)
        if device_id:
            _assert_monitoring_device_visible(conn, device_id, user)
    skw = dict(tenant_id=scope.tenant_id, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids)
    if anomaly_limit is not None:
        key = ('anomalies', scope.cache_key, device_id, site_id, collector, anomaly_limit)
        items = _shared_read(key, lambda: list_collection_status(
            device_id=device_id, site_id=site_id, collector=collector, anomaly_limit=anomaly_limit, **skw))
        return {'items': items}
    items = list_collection_status(device_id=device_id, site_id=site_id, collector=collector, **skw)
    # The legacy summary covers the whole visible site even when the list is filtered.
    summary_items = None if device_id or collector else items
    return {'items': items, 'summary': collection_status_summary(site_id=site_id, items=summary_items, **skw)}

@router.get('/monitoring/device/{device_id}/collection-status')
def monitoring_device_collection_status(device_id: str, user=require_role('Viewer')):
    with _db() as conn:
        _assert_monitoring_device_visible(conn, device_id, user)
        scope = _monitoring_scope(conn, user)
    return {'device_id': device_id, 'items': list_collection_status(device_id=device_id, tenant_id=scope.tenant_id, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids)}

@router.post('/monitoring/device/{device_id}/diagnostics')
async def monitoring_device_diagnostics(device_id: str, request: Request, incident_id: Optional[str] = Query(default=None), _user=require_role('Operator')):
    user = _user or _require_monitoring_session(request)
    with _db() as conn:
        if incident_id:
            _assert_monitoring_incident_visible(conn, incident_id, user)
        _assert_monitoring_device_visible(conn, device_id, user)
    result = await diagnose_device_collection(device_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Device not found')
    if incident_id:
        actor = str(_require_monitoring_session(request).get('username') or 'system').strip() or 'system'
        with _db() as conn:
            append_incident_timeline(conn, incident_id, 'diagnostics_completed', actor, f'Collection diagnostics completed for {result.get("hostname") or device_id}', {'device_id': device_id, 'status': result.get('status'), 'checks': result.get('checks') or {}})
            conn.commit()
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
    sts, ets = int(start_dt.timestamp()), int(end_dt.timestamp())
    return datetime.fromtimestamp(((sts + step_seconds - 1) // step_seconds) * step_seconds, tz=timezone.utc), datetime.fromtimestamp((ets // step_seconds) * step_seconds, tz=timezone.utc)
def _fill_missing_time_buckets(rows: list[dict], start_dt: datetime, end_dt: datetime, step_seconds: int) -> list[dict]:
    if step_seconds <= 0:
        return rows
    astart, aend = _align_bucket_range(start_dt, end_dt, step_seconds)
    if astart > aend:
        return []
    by_ts = {str(r.get('ts_minute')): r for r in rows if r.get('ts_minute')}
    filled, cursor = [], astart
    while cursor <= aend:
        key = cursor.replace(microsecond=0).isoformat()
        filled.append(by_ts.get(key) or {'ts_minute': key, **{k: None for k in _TREND_METRIC_KEYS}})
        cursor += timedelta(seconds=step_seconds)
    return filled
def _downsample_network_series(rows: list[dict], bucket_seconds: int) -> list[dict]:
    if bucket_seconds <= 60: return rows
    buckets: dict[int, list[dict]] = {}
    for row in rows:
        if not (raw_ts := row.get('ts_minute')): continue
        try:
            dt = datetime.fromisoformat(str(raw_ts).replace('Z', '+00:00'))
            dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        except (TypeError, ValueError): continue
        buckets.setdefault((int(dt.timestamp()) // bucket_seconds) * bucket_seconds, []).append(row)
    result = []
    for bkt, pts in sorted(buckets.items()):
        item: dict[str, object] = {'ts_minute': datetime.fromtimestamp(bkt, tz=timezone.utc).replace(microsecond=0).isoformat()}
        for keys, agg in ((('total_in_bps', 'total_out_bps'), lambda vs: sum(vs) / len(vs)), (('peak_bw_in_pct', 'peak_bw_out_pct'), max), (('total_in_pkts', 'total_out_pkts', 'total_errors', 'total_drops', 'total_crc_errors'), sum)):
            for k in keys:
                vs = [(int if agg is sum else float)(p[k]) for p in pts if p.get(k) is not None]
                item[k] = agg(vs) if vs else None
        result.append(item)
    return result

@router.get('/monitoring/search-devices')
def search_online_devices(q: str = Query(default='', min_length=0), limit: int = Query(default=20, ge=1, le=50), user=require_role('Viewer')):
    qv = (q or '').strip()
    if not qv:
        return {'items': [], 'query': qv}
    with _db() as conn:
        pat, (tc, tp) = f"%{qv}%", _monitoring_tenant_scope(user, device_alias='d')
        rows = conn.execute(
            f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.role, {_SITE_DISPLAY_EXPR} AS site, d.status, d.device_category FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE d.status = 'online'{tc} AND (LOWER(d.hostname) LIKE LOWER(?) OR LOWER(d.ip_address) LIKE LOWER(?)) ORDER BY d.hostname ASC LIMIT ?",
            (*tp, pat, pat, limit),
        ).fetchall()
        return {'items': [dict(r) for r in rows], 'query': qv}

_read_lock = threading.Lock()
_pending_reads: dict[tuple, Future] = {}


def _shared_read(key, read):
    """Coalesce only overlapping reads. Every caller has already resolved its own scope."""
    with _read_lock:
        future = _pending_reads.get(key)
        owner = future is None
        if owner:
            future = _pending_reads[key] = Future()
    if not owner:
        return future.result()
    try:
        result = read()
    except BaseException as exc:
        future.set_exception(exc)
        raise
    else:
        future.set_result(result)
        return result
    finally:
        with _read_lock:
            del _pending_reads[key]


def _network_device_search_clause(query: str) -> tuple[str, tuple[str, str]]:
    # Preserve LIKE semantics when the caller supplies wildcards or an escape.
    if any(c in query for c in ("%", "_", "\\")):
        pattern = f"%{query}%"
        return "(LOWER(COALESCE(d.hostname, '')) LIKE LOWER(?) OR LOWER(COALESCE(d.ip_address, '')) LIKE LOWER(?))", (pattern, pattern)
    return "(STRPOS(LOWER(d.hostname), LOWER(?)) > 0 OR STRPOS(LOWER(d.ip_address), LOWER(?)) > 0)", (query, query)


@router.get('/monitoring/network-devices')
def list_monitoring_network_devices(
    q: str = Query(default='', min_length=0, max_length=120), site_id: str = Query(default='all', min_length=0, max_length=120),
    status: Literal['all', 'online', 'offline'] = Query(default='all'), page: int = Query(default=1, ge=1, le=100000),
    page_size: int = Query(default=30, ge=10, le=100), user=require_role('Viewer'),
):
    qv, sfilt = (q or '').strip(), '' if (site_id or '').strip().lower() in {'', 'all'} else (site_id or '').strip()
    with _db() as conn:
        scope = _monitoring_scope(conn, user)
    key = ('devices', scope.cache_key, qv, sfilt, status, page, page_size)
    return _shared_read(key, lambda: _network_page(scope, qv, sfilt, status, page, page_size))


def _network_page(scope, qv, sfilt, status, page, page_size):
    sid_expr = "COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''), '')"
    sname_expr = f"COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, {sid_expr}, '')"
    with _db() as conn:
        pred, sp = _monitoring_scope_predicate(scope, device_alias='d')
        filters, args = [_NETWORK_DEVICE_PREDICATE], list(sp)
        if pred:
            filters.append(f"({pred})")
        if qv:
            condition, values = _network_device_search_clause(qv)
            filters.append(condition)
            args.extend(values)
        if sfilt:
            filters.append(f"{sid_expr} = ?")
            args.append(sfilt)
        # Apply scope, search and device classification just once. Status only
        # restricts the page, not the counts in the site and status pickers.
        state_filter = {"online": "WHERE online", "offline": "WHERE NOT online", "all": ""}[status]
        result = conn.execute(f"""
            WITH eligible AS MATERIALIZED (
                SELECT d.id, LOWER(COALESCE(d.hostname, '')) AS sort_name,
                       LOWER(COALESCE(d.status, '')) = 'online' AS online,
                       {sid_expr} AS site_id, {sname_expr} AS site
                FROM devices d
                LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                LEFT JOIN sites s ON s.id = d.site_id
                WHERE {' AND '.join(filters)}
            ), by_site AS (
                SELECT site_id AS id, site AS name, COUNT(*) AS device_count,
                       COUNT(*) FILTER (WHERE online) AS online_count
                FROM eligible GROUP BY site_id, site
            ), selected AS (
                SELECT id, site_id, site, sort_name FROM eligible {state_filter}
                ORDER BY sort_name, id LIMIT ? OFFSET ?
            )
            SELECT * FROM (
                SELECT device_count, online_count, id, name, NULL AS item,
                       LOWER(name) AS position_key, NULL AS position_id
                FROM by_site
                UNION ALL
                SELECT NULL, NULL, NULL, NULL, row_to_json(details), p.sort_name, p.id
                FROM selected p JOIN devices d ON d.id = p.id
                CROSS JOIN LATERAL (
                    SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.compliance,
                           d.role, d.device_category, d.model, d.version, d.sys_name, p.site_id, p.site
                ) details
            ) grouped ORDER BY position_key, position_id
        """, (*args, page_size, (page - 1) * page_size)).fetchall()
        items, sites = [], []
        online = offline = 0
        for row in result:
            if row["item"] is not None:
                item = row["item"]
                items.append(json.loads(item) if isinstance(item, str) else item)
                continue
            online += row["online_count"]
            offline += row["device_count"] - row["online_count"]
            if row["id"]:
                sites.append({key: row[key] for key in ("id", "name", "device_count")})
        total = {"online": online, "offline": offline, "all": online + offline}[status]
        return {'items': items, 'total': total, 'page': page, 'page_size': page_size, 'pages': (total + page_size - 1) // page_size if total else 0, 'query': qv, 'site_id': sfilt or 'all', 'status': status, 'site_options': sites, 'status_counts': {'online': online, 'offline': offline}}


@router.get('/monitoring/network-device-search')
def search_monitoring_network_devices(q: str = Query(..., min_length=1, max_length=120), limit: int = Query(default=100, ge=10, le=200), user=require_role('Viewer')):
    qv = (q or '').strip()
    if not qv:
        return {'items': [], 'query': qv, 'has_more': False}
    slim = max(10, min(200, int(limit)))
    with _db() as conn:
        scope = _monitoring_scope(conn, user)
    key = ('picker', scope.cache_key, qv, slim)
    return _shared_read(key, lambda: _network_picker(scope, qv, slim))


def _network_picker(scope, qv, slim):
    with _db() as conn:
        pred, sp = _monitoring_scope_predicate(scope, device_alias='d')
        sc = f" AND ({pred})" if pred else ''
        condition, values = _network_device_search_clause(qv)
        rows = conn.execute(f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.model, d.version FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id WHERE {_NETWORK_DEVICE_PREDICATE}{sc} AND {condition} ORDER BY CASE WHEN LOWER(COALESCE(d.status, '')) = 'online' THEN 0 ELSE 1 END, LOWER(COALESCE(d.hostname, '')), d.id LIMIT ?", (*sp, *values, slim + 1)).fetchall()
        return {'items': [dict(r) for r in rows[:slim]], 'query': qv, 'limit': slim, 'has_more': len(rows) > slim}

@router.get('/monitoring/overview')
def monitoring_overview(force_refresh: bool = Query(default=False), user=require_role('Viewer')):
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    if isinstance(user, dict):
        with _db() as sconn: mscope = _monitoring_scope(sconn, user)
    else:
        mscope = RackScope()
    ckey, waited = ('asset', mscope.cache_key), False
    while True:
        with _overview_cache_lock:
            cached = _overview_cache.get(ckey) or {}
            if isinstance(cached.get('expires_at'), datetime) and cached['expires_at'] > datetime.now(timezone.utc) and isinstance(cached.get('payload'), dict) and (not force_refresh or waited):
                return cached['payload']
            if (ev := _overview_inflight.get(ckey)) is None:
                ev = _overview_inflight[ckey] = threading.Event(); break
        ev.wait(); waited = True
    try:
        with _db() as conn:
            win_min = 60
            dscope, tparams = _monitoring_scope_predicate(mscope, device_alias='d')
            tclause = f" AND ({dscope})" if dscope else ''
            dev_cols = f"d.id, d.hostname, d.ip_address, d.platform, d.status, d.compliance, d.role, {_SITE_DISPLAY_EXPR} AS site, d.cpu_usage, d.memory_usage, d.temp, d.fan_status, d.psu_status, EXISTS (SELECT 1 FROM interfaces i WHERE i.device_id = d.id) AS has_interfaces"
            online_devs = [dict(r) for r in conn.execute(f"SELECT {dev_cols}, 'network_device' AS device_category FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE d.status = 'online'{tclause}", tparams).fetchall()]
            all_devs = online_devs + [dict(r) for r in conn.execute(f"SELECT {dev_cols}, d.device_category FROM devices d LEFT JOIN sites s ON s.id = d.site_id WHERE (d.status IS NULL OR d.status != 'online'){tclause} ORDER BY d.hostname ASC", tparams).fetchall()]
            total_devs = len(all_devs)
            if_by_dev = fetch_interface_data_for_devices(conn, [d['id'] for d in all_devs if d['has_interfaces']], chunk_size=1000)
            for d in all_devs: d['interface_data'] = if_by_dev.get(str(d['id']), [])
            up_cnt = down_cnt = high_util = seq = 0
            heap: list[Any] = []
            for d in online_devs:
                for i in (d['interface_data'] if isinstance(d.get('interface_data'), list) else _parse_json(d.get('interface_data'), [])):
                    st = str(i.get('status', '')).lower()
                    up_cnt += st == 'up'; down_cnt += st == 'down'
                    max_bw = max(_as_float(i.get('bw_in_pct')), _as_float(i.get('bw_out_pct')))
                    high_util += max_bw >= 85
                    in_b, out_b = _as_float(i.get('in_bps')), _as_float(i.get('out_bps'))
                    errs, drops = _as_int(i.get('in_errors')) + _as_int(i.get('out_errors')), _as_int(i.get('in_discards')) + _as_int(i.get('out_discards'))
                    util, tput, seq = round(max_bw, 1), in_b + out_b, seq + 1
                    (heapq.heappush if len(heap) < 24 else heapq.heappushpop)(heap, ((1 if st == 'down' else 0, 1 if errs + drops > 0 else 0, errs + drops, tput, float(util or 0), str(d['hostname'] or '')), seq, (d, i, util, _as_int(i.get('speed_mbps')), errs, drops, in_b, out_b, tput)))
            top_hot = [{'device_id': d['id'], 'hostname': d['hostname'], 'ip_address': d['ip_address'], 'platform': d['platform'], 'role': d['role'], 'site': d['site'], 'interface_name': i.get('name') or i.get('interface_name') or 'Unknown', 'status': i.get('status') or 'unknown', 'utilization_pct': u, 'speed_mbps': spd, 'errors': e, 'drops': dr, 'in_bps': round(ib, 1), 'out_bps': round(ob, 1), 'throughput_bps': round(tp, 1)} for _, _, (d, i, u, spd, e, dr, ib, ob, tp) in sorted(heap, key=lambda x: (x[0], x[1]), reverse=True)]
            rt = conn.execute(f"SELECT COALESCE(SUM(t.in_pkts_sum), 0) AS in_pkts_window, COALESCE(SUM(t.out_pkts_sum), 0) AS out_pkts_window, COALESCE(SUM(t.err_delta_sum), 0) AS errors_window, COALESCE(SUM(t.discard_delta_sum), 0) AS drops_window FROM interface_telemetry_1m t JOIN devices d ON d.id = t.device_id WHERE d.status = 'online' AND t.ts_minute >= ?{tclause}", ((now_utc - timedelta(minutes=win_min)).isoformat(), *tparams)).fetchone()
            sev_cnts = {'critical': 0, 'major': 0, 'warning': 0}
            for r in conn.execute(f"SELECT LOWER(COALESCE(a.severity, 'warning')) AS severity, COUNT(*) AS count FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'{tclause} GROUP BY LOWER(COALESCE(a.severity, 'warning'))", tparams).fetchall():
                sev = str(r['severity'] or 'warning').lower()
                sev_cnts[sev if sev in {'critical', 'major'} else 'warning'] += int(r['count'] or 0)
            alerts_24h = conn.execute("SELECT COUNT(*) AS c FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id WHERE a.created_at >= ?" + tclause, ((now_utc - timedelta(hours=24)).isoformat(), *tparams)).fetchone()['c']
            recent_alerts = conn.execute(f"SELECT a.id, a.severity, a.title, a.message, a.device_id, a.interface_name, a.created_at, d.hostname, d.ip_address, d.platform, d.role, {_SITE_DISPLAY_EXPR} AS site FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id LEFT JOIN sites s ON s.id = d.site_id WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'{tclause} ORDER BY a.created_at DESC LIMIT 8", tparams).fetchall()
            hsum, collector_counts = summarize_monitoring_devices(
                conn, all_devs, overview_collection_rows(conn, mscope), has_alerts=any(sev_cnts.values()),
            )
            skw = dict(tenant_id=mscope.tenant_id, site_ids=mscope.site_ids, device_group_ids=mscope.device_group_ids)
            csum = collection_status_summary(status_counts=collector_counts, **skw)
            cfails = sum(int((csum.get('by_status') or {}).get(k) or 0) for k in ('failed', 'stale', 'partial_failed', 'unknown'))
            rqueues, rworkers = {}, {}
            try:
                for r in conn.execute('SELECT collector, status, COUNT(*) AS count FROM collector_task_queue GROUP BY collector, status').fetchall():
                    rqueues.setdefault(str(r['collector'] or 'unknown'), {})[str(r['status'] or 'unknown')] = int(r['count'] or 0)
                for cnts in rqueues.values():
                    cnts['total'] = sum(v for k, v in cnts.items() if k != 'total'); cnts['pending'], cnts['running'] = int(cnts.get('pending') or 0), int(cnts.get('running') or 0)
                for r in conn.execute('SELECT collector, status, COUNT(*) AS count FROM collector_worker_slots GROUP BY collector, status').fetchall():
                    rworkers.setdefault(str(r['collector'] or 'unknown'), {})[str(r['status'] or 'unknown')] = int(r['count'] or 0)
            except Exception:
                try: conn.rollback()
                except Exception: logger.debug('Unable to rollback optional platform-health probe', exc_info=True)
                rqueues, rworkers = {}, {}
            try:
                from api.playbooks.manager import ws_manager
                ws_conns, ws_sess = sum(len(v) for v in ws_manager.connections.values()), len(ws_manager.connections)
            except Exception:
                ws_conns = ws_sess = None
            redis_cfg, inc_page = bool(os.environ.get('REDIS_URL') or os.environ.get('REDIS_HOST')), list_incidents(conn, status='active', page=1, page_size=100, **skw)
            inc_items = inc_page['items']
            payload = {
                'online_devices': hsum['online_devices'], 'offline_devices': hsum['offline_devices'], 'unknown_devices': hsum['unknown_availability_devices'], 'total_devices': total_devs,
                'interfaces_up': up_cnt, 'interfaces_down': down_cnt, 'high_util_interfaces': high_util,
                **{k: int(rt[k]) for k in ('in_pkts_window', 'out_pkts_window', 'errors_window', 'drops_window')},
                'stats_window_minutes': win_min, 'open_alerts': sum(sev_cnts.values()), 'open_alert_severity_counts': sev_cnts, 'alerts_24h': int(alerts_24h),
                'top_hot_interfaces': top_hot, 'recent_open_alerts': [dict(r) for r in recent_alerts], 'updated_at': now_utc.isoformat(),
                'device_health_summary': hsum, 'top_risky_devices': hsum['top_risky_devices'], 'collection_anomaly_devices': hsum['collection_anomaly_devices'],
                'data_confidence_avg': hsum['data_confidence_avg'], 'last_collection_at': hsum['last_collection_at'],
                'platform_health': {
                    'database': {'status': 'healthy', 'checked_at': now_utc.isoformat()},
                    'collectors': {'total': len(csum.get('by_collector') or {}), 'failed': cfails, 'status': 'degraded' if cfails else 'healthy'},
                    'queue': rqueues or (csum.get('queues') or {}), 'workers': rworkers,
                    'websocket': {'status': 'healthy' if ws_conns is not None else 'unknown', 'active_connections': ws_conns, 'active_sessions': ws_sess},
                    'redis': {'status': 'configured_unverified' if redis_cfg else 'not_configured', 'configured': redis_cfg, 'message': 'Redis endpoint is configured; external probe is required for latency/auth validation.' if redis_cfg else 'Redis health probe is not configured in this deployment.'},
                    'sweeps': csum.get('sweeps') or {}, 'updated_at': now_utc.isoformat(),
                },
                'active_incidents': int(inc_page['total']), 'critical_incidents': sum(1 for i in inc_items if str(i.get('severity') or '').lower() == 'critical'), 'top_incidents': inc_items[:5],
            }
            with _overview_cache_lock:
                _overview_cache[ckey] = {'payload': payload, 'expires_at': datetime.now(timezone.utc) + timedelta(seconds=_OVERVIEW_CACHE_TTL_SECONDS)}
            return payload
    finally:
        with _overview_cache_lock:
            if _overview_inflight.get(ckey) is ev: _overview_inflight.pop(ckey, None)
            ev.set()
def _device_lookup_id(device: dict, device_id: str) -> str:
    aid, did = device.get('asset_id'), device.get('id')
    return f"{aid}|{did}" if aid and did and str(aid) != str(did) else str(aid or did or device_id)

@router.get('/monitoring/device/{device_id}/realtime')
def monitoring_device_realtime(device_id: str, window_minutes: int = Query(default=15, ge=1, le=180), limit: int = Query(default=600, ge=50, le=2000), provider: Optional[str] = Query(default=None), user=require_role('Viewer')):
    with _db() as conn:
        device = {**_load_visible_device(conn, device_id, user, 'd.id, d.hostname, d.ip_address, d.platform, d.status, d.device_category, d.sys_name, d.asset_id'), 'cpu_usage': None, 'memory_usage': None, 'temp': None, 'fan_status': None, 'psu_status': None, 'uptime_seconds': None}
        device.update(current_hardware_component_statuses(conn, device_id))
        sel_be = ((provider.strip().lower() if isinstance(provider, str) and provider.strip() else None) or os.environ.get("MONITORING_METRIC_BACKEND", "native")).strip().lower()
        if sel_be in {"native", "victoriametrics", "shadow"}:
            try:
                lid, pinst = _device_lookup_id(device, device_id), provider_from_environment(mode="victoriametrics" if sel_be == "native" else sel_be)
                hwq = (("cpu_usage_percent", "cpu_usage"), ("memory_usage_percent", "memory_usage"), ("temperature_celsius", "temp"), ("device_uptime_seconds", "uptime_seconds"))
                for (_, df), mp in zip(hwq, pinst.batch_instant([(mk, lid, mk) for mk, _ in hwq]) if hasattr(pinst, "batch_instant") else [pinst.instant(query=mk, asset_id=lid, metric_key=mk) for mk, _ in hwq]):
                    if (mv := extract_instant_metric_value(mp.get("data"))) is not None: device[df] = mv
            except Exception as err:
                logger.debug("Failed to query real-time hardware metrics from provider for %s: %s", device_id, err)
        now_iso, cutoff = datetime.now(timezone.utc).replace(microsecond=0).isoformat(), (datetime.now(timezone.utc) - timedelta(minutes=window_minutes)).replace(microsecond=0).isoformat()
        dev_out = {k: device[k] for k in ('id', 'hostname', 'ip_address', 'platform', 'status', 'cpu_usage', 'memory_usage', 'temp', 'fan_status', 'psu_status', 'uptime_seconds')}
        if _is_server_device(device):
            srows = conn.execute("SELECT ts, cpu_load, cpu_util, mem_avail, swap_util, io_wait, io_latency, disk_util, inode_util, tcp_conns, tcp_retrans, tcp_estab, tcp_time_wait, tcp_close_wait, tcp_syn_recv, tcp_listen, process_health, service_sshd, service_crond, service_docker FROM device_telemetry_samples WHERE device_id = ? AND ts >= ? ORDER BY ts ASC LIMIT ?", (device_id, cutoff, limit)).fetchall()
            return {'device': dev_out, 'is_server': True, 'series': [dict(r) for r in srows], 'window_minutes': window_minutes, 'updated_at': now_iso}
        rows = [dict(r) for r in conn.execute("SELECT ts, interface_name, status, speed_mbps, in_bps, out_bps, bw_in_pct, bw_out_pct, in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards, fcs_errors, frame_too_long_errors, mac_rx_errors, symbol_errors, packet_counter_source, fcs_source FROM interface_telemetry_raw WHERE device_id = ? AND ts >= ? ORDER BY ts DESC LIMIT ?", (device_id, cutoff, limit)).fetchall() if not _is_virtual_interface_name(r['interface_name'])]
        snap_by_name, snap_at = {}, None
        try:
            if srow := conn.execute("SELECT values_json, sampled_at FROM snmp_interface_counter_samples WHERE device_id = ? ORDER BY updated_at DESC LIMIT 1", (device_id,)).fetchone():
                snap_at, snaps = srow['sampled_at'], json.loads(srow['values_json'] or '{}')
                if isinstance(snaps, dict):
                    snap_by_name = {nm: s for s in snaps.values() if isinstance(s, dict) and (nm := str(s.get('name') or '').strip())}
        except Exception as err:
            logger.debug("Unable to attach raw interface counters for %s: %s", device_id, err)
        direct_keys = ('in_octets', 'out_octets', 'counter_width', 'counter_source', 'counter_mode', 'counter_quality', 'counter_quality_reason')
        fb_keys = (('in_packets_total', 'in_pkts'), ('out_packets_total', 'out_pkts'), ('packet_counter_source', 'packet_counter_source'), ('fcs_errors', 'fcs_errors'), ('frame_too_long_errors', 'frame_too_long_errors'), ('mac_rx_errors', 'mac_rx_errors'), ('symbol_errors', 'symbol_errors'), ('fcs_source', 'fcs_source'))
        chk_fields = ('in_pkts', 'out_pkts', 'in_errors', 'out_errors', 'in_discards', 'out_discards', 'fcs_errors')
        for row in rows:
            if snap := snap_by_name.get(str(row.get('interface_name') or '').strip()):
                for k in direct_keys: row[k] = snap.get(k)
                for sk, rk in fb_keys: row[sk] = snap.get(sk, row.get(rk))
                row['counter_sampled_at'] = snap_at
            if not row.get('counter_quality'): row['counter_quality'] = 'raw' if all(row.get(f) is None for f in chk_fields) else 'available'
            if not row.get('counter_source') and row.get('counter_width') in (32, 64): row['counter_source'] = 'ifHCInOctets/ifHCOutOctets' if row.get('counter_width') == 64 else 'ifInOctets/ifOutOctets'
        latest_map: dict[Any, dict] = {}
        for r in rows: latest_map.setdefault(r['interface_name'], dict(r))
        latest_intfs = sorted((i for i in latest_map.values() if str(i.get('status') or '').lower() == 'up'), key=lambda x: (x.get('status') != 'up', str(x.get('interface_name', ''))))
        def _accum(target: dict, r: dict):
            for k in ('in_bps', 'out_bps'): target[k] += float(r.get(k) or 0)
            for k in ('in_pkts', 'out_pkts'): target[k] += int(r.get(k) or 0)
            target['errors'] += int(r.get('in_errors') or 0) + int(r.get('out_errors') or 0)
            target['drops'] += int(r.get('in_discards') or 0) + int(r.get('out_discards') or 0)
            target['crc_errors'] += int(r.get('fcs_errors') or 0)
        ts_agg: dict[Any, dict] = {}
        for r in rows:
            if str(r['status'] or '').lower() == 'up':
                _accum(ts_agg.setdefault(r['ts'], {'ts': r['ts'], 'in_bps': 0.0, 'out_bps': 0.0, 'in_pkts': 0, 'out_pkts': 0, 'errors': 0, 'drops': 0, 'crc_errors': 0}), r)
        series, summary = sorted(ts_agg.values(), key=lambda x: x['ts']), {'in_bps': 0.0, 'out_bps': 0.0, 'in_pkts': 0, 'out_pkts': 0, 'errors': 0, 'drops': 0, 'crc_errors': 0}
        for i in latest_intfs: _accum(summary, i)
        all_cfields = ('in_octets', 'out_octets', 'in_pkts', 'out_pkts', 'in_packets_total', 'out_packets_total', 'in_errors', 'out_errors', 'in_discards', 'out_discards', 'fcs_errors', 'frame_too_long_errors', 'mac_rx_errors', 'symbol_errors')
        sum_cfields = ('in_pkts', 'out_pkts', 'errors', 'drops', 'crc_errors')
        for i in latest_intfs: _serialize_api_counters(i, all_cfields)
        for i in series: _serialize_api_counters(i, sum_cfields)
        _serialize_api_counters(summary, sum_cfields)
        return {'device': {**dev_out, 'sys_name': device.get('sys_name')}, 'latest_interfaces': latest_intfs[:200], 'summary': summary, 'series': series, 'window_minutes': window_minutes, 'updated_at': now_iso}
def _query_interface_trend_rows(conn, *, raw: bool, device_id: str, start_iso: str, end_iso: str, interface_name: Optional[str]) -> list[dict]:
    iname = interface_name.strip() if interface_name and interface_name.strip() else None
    iwhere = ' AND interface_name = ?' if iname else ''
    params = (device_id, start_iso, end_iso, iname) if iname else (device_id, start_iso, end_iso)
    if raw:
        sql = f"SELECT ts AS ts_minute, SUM(COALESCE(in_bps, 0)) AS total_in_bps, SUM(COALESCE(out_bps, 0)) AS total_out_bps, MAX(COALESCE(bw_in_pct, 0)) AS peak_bw_in_pct, MAX(COALESCE(bw_out_pct, 0)) AS peak_bw_out_pct, SUM(COALESCE(in_pkts, 0)) AS total_in_pkts, SUM(COALESCE(out_pkts, 0)) AS total_out_pkts, SUM(COALESCE(in_errors, 0) + COALESCE(out_errors, 0)) AS total_errors, SUM(COALESCE(in_discards, 0) + COALESCE(out_discards, 0)) AS total_drops, SUM(COALESCE(fcs_errors, 0)) AS total_crc_errors FROM interface_telemetry_raw WHERE device_id = ? AND ts >= ? AND ts <= ?{iwhere} GROUP BY ts ORDER BY ts ASC"
    else:
        sql = f"SELECT ts_minute, SUM(COALESCE(avg_in_bps, 0)) AS total_in_bps, SUM(COALESCE(avg_out_bps, 0)) AS total_out_bps, MAX(COALESCE(max_bw_in_pct, 0)) AS peak_bw_in_pct, MAX(COALESCE(max_bw_out_pct, 0)) AS peak_bw_out_pct, SUM(COALESCE(in_pkts_sum, 0)) AS total_in_pkts, SUM(COALESCE(out_pkts_sum, 0)) AS total_out_pkts, SUM(COALESCE(err_delta_sum, 0)) AS total_errors, SUM(COALESCE(discard_delta_sum, 0)) AS total_drops, SUM(COALESCE(fcs_sum, 0)) AS total_crc_errors FROM interface_telemetry_1m WHERE device_id = ? AND ts_minute >= ? AND ts_minute <= ?{iwhere} GROUP BY ts_minute ORDER BY ts_minute ASC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]

@router.get('/monitoring/device/{device_id}/trend')
def monitoring_device_trend(
    device_id: str, range_hours: int = Query(default=24, ge=1, le=24 * 30), interface_name: Optional[str] = Query(default=None),
    resolution: str = Query(default='auto'), start_time: Optional[str] = Query(default=None),
    end_time: Optional[str] = Query(default=None), provider: Optional[str] = Query(default=None), user=require_role('Viewer'),
):
    with _db() as conn:
        device = _load_visible_device(conn, device_id, user, 'd.id, d.hostname, d.ip_address, d.platform, d.status, d.device_category, d.asset_id')
        def _parse_ts(raw: Optional[str]) -> Optional[datetime]:
            if not raw: return None
            try:
                dt = datetime.fromisoformat(raw.strip().replace('Z', '+00:00'))
                return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone(timezone.utc).replace(microsecond=0)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f'Invalid timestamp: {raw}') from exc
        end_dt = _parse_ts(end_time) or datetime.now(timezone.utc).replace(microsecond=0)
        start_dt = _parse_ts(start_time) or (end_dt - timedelta(hours=range_hours)).replace(microsecond=0)
        if start_dt >= end_dt: raise HTTPException(status_code=400, detail='start_time must be earlier than end_time')
        start_iso, end_iso, target_res, is_server = start_dt.isoformat(), end_dt.isoformat(), (resolution or 'auto').strip().lower(), _is_server_device(device)
        iname, sel_prov = (interface_name.strip() if interface_name and interface_name.strip() else None), (provider or '').strip().lower()
        if sel_prov and sel_prov != 'native':
            if sel_prov not in {'shadow', 'victoriametrics'}: raise HTTPException(status_code=422, detail='Unsupported monitoring metric provider')
            mkeys = ['cpu_usage_percent'] if is_server else ['interface_rx_bps', 'interface_tx_bps', 'interface_in_errors_rate', 'interface_out_errors_rate', 'interface_in_discards_rate', 'interface_out_discards_rate']
            pinst, lid, step = provider_from_environment(mode=sel_prov), _device_lookup_id(device, device_id), 300 if range_hours > 24 else 60
            pts, shadows, perrs = {}, [], []
            for mk, res in zip(mkeys, pinst.batch_range([(mk, start_dt, end_dt, step, lid, mk) for mk in mkeys]) if hasattr(pinst, "batch_range") else [pinst.range(query=mk, metric_key=mk, asset_id=lid, start=start_dt, end=end_dt, step_seconds=step) for mk in mkeys]):
                if str(res.get('status') or '').lower() == 'error': perrs.append(str(res.get('error') or f'{mk} query failed'))
                if res.get('shadow'): shadows.append(res['shadow'])
                for item in res.get('data') or []:
                    if not isinstance(item, dict): continue
                    if 'metric' in item:
                        for ts, val in item.get('values') or []:
                            pts.setdefault(tsk := datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(), {'ts_minute': tsk})[mk] = _as_float(val)
                    elif ts := item.get('timestamp') or item.get('ts_minute'):
                        pts.setdefault(str(ts), {'ts_minute': str(ts)})[mk] = _as_float(item.get('value'))
            series = []
            for pt in sorted(pts.values(), key=lambda x: x.get('ts_minute', '')):
                if not is_server:
                    pt['total_in_bps'], pt['total_out_bps'] = pt.get('interface_rx_bps'), pt.get('interface_tx_bps')
                    pt['total_errors'] = sum(float(pt.get(k) or 0) for k in ('interface_in_errors_rate', 'interface_out_errors_rate')) or None
                    pt['total_drops'] = sum(float(pt.get(k) or 0) for k in ('interface_in_discards_rate', 'interface_out_discards_rate')) or None
                series.append(pt)
            return {'device': {k: device.get(k) for k in ('id', 'hostname', 'ip_address', 'platform', 'status')}, 'provider': sel_prov, 'status': 'error' if perrs else 'success', 'error': '; '.join(dict.fromkeys(perrs)) or None, 'range_hours': range_hours, 'resolution': '5m' if range_hours > 24 else '1m', 'start_time': start_iso, 'end_time': end_iso, 'interface_name': iname, 'series': series, 'shadow': shadows or None}
        if is_server:
            use_raw = range_hours <= 24 and target_res != '5m'
            sql = (
                "SELECT ts AS ts_minute, cpu_load, cpu_util, mem_avail, swap_util, io_wait, io_latency, disk_util, inode_util, tcp_conns, tcp_retrans, tcp_estab, tcp_time_wait, tcp_close_wait, tcp_syn_recv, tcp_listen, process_health, service_sshd, service_crond, service_docker FROM device_telemetry_samples WHERE device_id = ? AND ts >= ? AND ts <= ? ORDER BY ts ASC"
                if use_raw else
                "SELECT ts_hour AS ts_minute, avg_cpu_load AS cpu_load, avg_cpu_util AS cpu_util, avg_mem_avail AS mem_avail, avg_swap_util AS swap_util, avg_io_wait AS io_wait, avg_io_latency AS io_latency, avg_disk_util AS disk_util, avg_inode_util AS inode_util, avg_tcp_conns AS tcp_conns, avg_tcp_retrans AS tcp_retrans, avg_tcp_estab AS tcp_estab, avg_tcp_time_wait AS tcp_time_wait, avg_tcp_close_wait AS tcp_close_wait, avg_tcp_syn_recv AS tcp_syn_recv, avg_tcp_listen AS tcp_listen, avg_process_health AS process_health, 0 AS service_sshd, 0 AS service_crond, 0 AS service_docker FROM device_telemetry_hourly WHERE device_id = ? AND ts_hour >= ? AND ts_hour <= ? ORDER BY ts_hour ASC"
            )
            return {'device': {k: device.get(k) for k in ('id', 'hostname', 'ip_address', 'platform', 'status')}, 'is_server': True, 'range_hours': range_hours, 'resolution': '1m' if use_raw else '5m', 'start_time': start_iso, 'end_time': end_iso, 'series': [dict(r) for r in conn.execute(sql, (device_id, start_iso, end_iso)).fetchall()]}
        dev_brief = {'id': device['id'], 'hostname': device['hostname'], 'status': device['status']}
        if target_res == '5m':
            rows, res_label = _fill_missing_time_buckets(_downsample_network_series(_query_interface_trend_rows(conn, raw=False, device_id=device_id, start_iso=start_iso, end_iso=end_iso, interface_name=iname), 300), start_dt, end_dt, 300), '5m'
        elif target_res == '1m' and range_hours > 24:
            rows, res_label = _fill_missing_time_buckets(_query_interface_trend_rows(conn, raw=False, device_id=device_id, start_iso=start_iso, end_iso=end_iso, interface_name=iname), start_dt, end_dt, 60), '1m'
        else:
            use_raw = target_res == '5s' or (target_res in ('auto', '1m') and range_hours <= 24)
            rows = _query_interface_trend_rows(conn, raw=use_raw, device_id=device_id, start_iso=start_iso, end_iso=end_iso, interface_name=iname)
            if not use_raw: rows = _fill_missing_time_buckets(rows, start_dt, end_dt, 60)
            res_label = '5s' if use_raw else '1m'
        return {'device': dev_brief, 'range_hours': range_hours, 'resolution': res_label, 'start_time': start_iso, 'end_time': end_iso, 'interface_name': iname, 'series': rows}

@router.get('/monitoring/alerts')
def monitoring_alerts(device_id: Optional[str] = Query(default=None), severity: Optional[str] = Query(default='all'), phase: Optional[str] = Query(default='all'), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100)):
    with _db() as conn:
        where, params = ["COALESCE(workflow_status, 'open') != 'suppressed'"], []
        if device_id:
            where.append('device_id = ?'); params.append(device_id)
        if (sev := (severity or 'all').lower()) != 'all':
            where.append('LOWER(severity) = ?'); params.append(sev)
        if (ph := (phase or 'all').lower()) in {'active', 'recovered'}:
            where.append('resolved_at IS NULL' if ph == 'active' else 'resolved_at IS NOT NULL')
        wsql = f"WHERE {' AND '.join(where)}"
        total = int(conn.execute(f'SELECT COUNT(*) AS c FROM alert_events {wsql}', tuple(params)).fetchone()['c'])
        rows = conn.execute(f"SELECT id, dedupe_key, source, severity, title, message, device_id, interface_name, created_at, resolved_at FROM alert_events {wsql} ORDER BY created_at DESC LIMIT ? OFFSET ?", (*params, page_size, (page - 1) * page_size)).fetchall()
        return {'items': [dict(r) for r in rows], 'total': total, 'page': page, 'page_size': page_size}

@router.get('/monitoring/health-devices')
def monitoring_health_devices(
    health_status: str = Query(default='all'), availability_status: str = Query(default='all'),
    collection_status: str = Query(default='all'), site: str = Query(default='all'),
    role: str = Query(default='all'), severity: str = Query(default='all'),
    problem_type: str = Query(default='all'), limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0), user=require_role("Viewer"),
):
    with _db() as conn:
        scope = _monitoring_scope(conn, user)
        evaluated = annotate_devices_with_health(conn, load_devices_for_health(conn, tenant_id=scope.tenant_id, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids))
    f = {k: (v or 'all').strip().lower() for k, v in (('health_status', health_status), ('availability_status', availability_status), ('collection_status', collection_status), ('site', site), ('role', role), ('severity', severity), ('problem_type', problem_type))}
    sev_col = {'critical': 'critical_open_alerts', 'major': 'major_open_alerts', 'warning': 'warning_open_alerts'}.get(f['severity'])
    def _match_prob(d: dict) -> bool:
        return f['problem_type'] == 'all' or f['problem_type'] in ' '.join((*(str(x) for x in d.get('health_reasons') or []), *(f"{x.get('collector', '')} {x.get('status', '')} {x.get('message', '')}" for x in d.get('collection_failures') or [] if isinstance(x, dict)), str(d.get('health_summary') or ''))).lower()
    items = sorted(
        (d for d in evaluated if all(f[k] == 'all' or str(d.get(k) or df).strip().lower() == f[k] for k, df in (('health_status', 'unknown'), ('availability_status', 'unknown'), ('collection_status', 'unknown'), ('site', ''), ('role', ''))) and (f['severity'] == 'all' or (sev_col and int(d.get(sev_col) or 0) > 0)) and _match_prob(d)),
        key=lambda d: ({'critical': 0, 'warning': 1, 'unknown': 2, 'healthy': 3}.get(str(d.get('health_status') or 'unknown'), 9), str(d.get('hostname') or '')),
    )
    out_keys = ('id', 'hostname', 'ip_address', 'platform', 'role', 'site', 'status', 'availability_status', 'collection_status', 'collection_last_success_at', 'data_confidence', 'health_status', 'health_score', 'health_score_available', 'health_summary', 'health_reasons', 'open_alert_count', 'critical_open_alerts', 'major_open_alerts', 'warning_open_alerts')
    return {'items': [{k: d.get(k) for k in out_keys} for d in items[offset:offset + limit]], 'total': len(items), 'limit': limit, 'offset': offset, 'filters': f}

@router.get('/monitoring/incidents')
def monitoring_incidents(status: str = Query(default='active'), severity: str = Query(default='all'), site: str = Query(default='all'), device_id: Optional[str] = Query(default=None), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), _user=require_role('Viewer')):
    with _db() as conn:
        sc = _monitoring_scope(conn, _user)
        return list_incidents(conn, status=status, severity=severity, site=site, device_id=device_id, page=page, page_size=page_size, tenant_id=sc.tenant_id, site_ids=sc.site_ids, device_group_ids=sc.device_group_ids)
def _read_visible_incident(incident_id: str, user: Any, reader):
    with _db() as conn:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        item = reader(conn)
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        return item

@router.get('/monitoring/incidents/{incident_id}')
def monitoring_incident_detail(incident_id: str, _user=require_role('Viewer')):
    return {'item': _read_visible_incident(incident_id, _user, lambda c: get_incident(c, incident_id))}

@router.get('/monitoring/incidents/{incident_id}/impact')
def monitoring_incident_impact(incident_id: str, _user=require_role('Viewer')):
    return _read_visible_incident(incident_id, _user, lambda c: _filter_monitoring_incident_impact(c, item, _monitoring_scope(c, _user)) if (item := get_incident_impact(c, incident_id)) is not None else None)

@router.get('/monitoring/incidents/{incident_id}/playbook-recommendations')
def monitoring_incident_playbook_recommendations(incident_id: str, user=require_role('Viewer')):
    def _load(c):
        if (item := recommend_incident_playbooks(c, incident_id)) is None:
            return None
        append_incident_timeline(c, incident_id, 'playbook_recommendations_viewed', str(user.get('username') or 'system').strip() or 'system', 'Platform-aware read-only Playbook recommendations viewed', {'count': len(item.get('items') or []), 'platform': (item.get('device') or {}).get('platform')})
        c.commit()
        return item
    return _read_visible_incident(incident_id, user, _load)

@router.post('/monitoring/incidents/{incident_id}/playbooks/execute')
async def execute_monitoring_incident_playbook(incident_id: str, payload: MonitoringIncidentPlaybookExecuteRequest, user=require_role('Operator')):
    with _db() as conn:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        if (rset := recommend_incident_playbooks(conn, incident_id)) is None: raise HTTPException(status_code=404, detail='Incident not found')
        rec = next((i for i in rset.get('items') or [] if i.get('scenario_id') == payload.scenario_id), None)
        if not rec or not rec.get('manual_execution_allowed'): raise HTTPException(status_code=400, detail='Only a recommended read-only Playbook can be started from an incident')
        if not (did := str(rec.get('device_id') or '').strip()): raise HTTPException(status_code=400, detail='Incident has no primary device')
        from api.playbooks.engine import _run_playbook
        from api.playbooks.scenarios import _all_scenarios, resolve_platform_phases
        if not (scenario := next((i for i in _all_scenarios() if i.get('id') == payload.scenario_id), None)): raise HTTPException(status_code=404, detail='Playbook scenario not found')
        pcat = scenario.get('platform_phases') or {}
        if not (drow := conn.execute('SELECT platform, vendor FROM devices WHERE id = ?', (did,)).fetchone()): raise HTTPException(status_code=404, detail='Incident device not found')
        try: phases, rplat = resolve_platform_phases(pcat, rset.get('device', {}).get('platform'), drow['vendor'])
        except KeyError as exc: raise HTTPException(status_code=400, detail=str(exc)) from exc
        if phases.get('execute'): raise HTTPException(status_code=400, detail='Configuration Playbooks cannot be executed from monitoring incidents')
        eid, now, sname, uname = str(uuid.uuid4()), datetime.now(timezone.utc).isoformat(), scenario.get('name') or payload.scenario_id, str(user.get('username') or 'system')
        conn.execute("INSERT INTO playbook_executions (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, 1, ?, ?, ?)", (eid, payload.scenario_id, sname, rplat, json.dumps([did]), json.dumps(payload.variables or {}, ensure_ascii=False), uname, json.dumps(pcat, ensure_ascii=False), now, now))
        append_incident_timeline(conn, incident_id, 'playbook_started', uname, f'Read-only Playbook {sname} started for incident device', {'execution_id': eid, 'scenario_id': payload.scenario_id, 'platform': rplat, 'device_id': did})
        conn.commit()
    asyncio.create_task(_run_playbook(eid, [did], pcat, payload.variables or {}, False, 1, rplat, 0))
    log_audit_event(event_type='MONITORING_PLAYBOOK_EXECUTION', category='monitoring', severity='medium', status='pending', summary=f'Started read-only Playbook {sname} from incident {incident_id}', actor_username=user.get('username'), actor_role=user.get('role'), target_type='monitoring_incident', target_id=incident_id, target_name=sname, execution_id=eid, details={'scenario_id': payload.scenario_id, 'platform': rplat, 'device_id': did, 'read_only': True})
    return {'execution_id': eid, 'status': 'pending', 'scenario_id': payload.scenario_id, 'platform': rplat, 'read_only': True}
def _mutate_incident(incident_id: str, user: dict, mutator, event_type: str, summary: str, details: dict, actor_username=None):
    with _db() as conn:
        _assert_monitoring_incident_visible(conn, incident_id, user)
        try:
            item = mutator(conn)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail='Incident not found')
        log_audit_event(event_type=event_type, category='monitoring', severity='medium', status='success', summary=summary, actor_username=actor_username if actor_username is not None else user.get('username'), actor_role=user.get('role'), target_type='monitoring_incident', target_id=incident_id, target_name=item.get('title'), device_id=item.get('primary_device_id'), details=details)
        return {'success': True, 'item': item}

@router.post('/monitoring/incidents/{incident_id}/acknowledge')
def acknowledge_monitoring_incident(incident_id: str, payload: MonitoringIncidentStatusRequest, user=require_role('Operator')):
    actor = str(user.get('username') or 'system').strip() or 'system'
    return _mutate_incident(incident_id, user, lambda c: update_incident_status(c, incident_id, payload.status, actor), 'MONITORING_INCIDENT_STATUS', f'Updated monitoring incident {incident_id} to {payload.status}', {'status': payload.status}, actor_username=actor)

@router.post('/monitoring/incidents/{incident_id}/assign')
def assign_monitoring_incident(incident_id: str, payload: MonitoringIncidentAssignRequest, user=require_role('Operator')):
    assignee = payload.assignee.strip()
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')
    return _mutate_incident(incident_id, user, lambda c: assign_incident(c, incident_id, assignee), 'MONITORING_INCIDENT_ASSIGN', f'Assigned monitoring incident {incident_id} to {assignee}', {'assignee': assignee})

@router.post('/monitoring/incidents/{incident_id}/resolve')
def resolve_monitoring_incident(incident_id: str, payload: Optional[MonitoringIncidentStatusRequest] = Body(default=None), user=require_role('Operator')):
    actor = str(user.get('username') or 'system').strip() or 'system'
    return _mutate_incident(incident_id, user, lambda c: update_incident_status(c, incident_id, 'resolved', actor), 'MONITORING_INCIDENT_RESOLVE', f'Resolved monitoring incident {incident_id}', {'status': 'resolved'}, actor_username=actor)
# Outbound & WAN Payloads

class OutboundTargetPayload(BaseModel):
    id: Optional[str] = None
    target_name: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=253)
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
WanServiceTypeValue = Literal['unknown', 'dia', 'broadband', 'mpls_l3vpn', 'mpls_l2vpn', 'ethernet_private', 'cloud_private', 'dark_fiber', 'other']
WanBusinessPurposeValue = Literal['unknown', 'internet_access', 'branch_interconnect', 'dc_interconnect', 'cloud_interconnect', 'other']
WanOverlayTypeValue = Literal['unknown', 'none', 'sdwan', 'ipsec', 'gre', 'other']
WanAccessMediumValue = Literal['unknown', 'fiber', 'copper', 'cellular', 'microwave', 'satellite', 'other']
WanEndpointRoleValue = Literal['unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge', 'dc_edge', 'cloud_gateway', 'handoff']
WanManagementDomainValue = Literal['unknown', 'enterprise', 'provider', 'partner']
WanLogicalServiceTypeValue = Literal['unknown', 'l3vpn', 'l2vpn', 'sdwan_overlay', 'ipsec_vpn', 'cloud_private', 'other']
WanLogicalServiceStatusValue = Literal['active', 'inactive', 'retired']
WanServiceEndpointRoleValue = WanEndpointRoleValue
WanServiceMembershipRoleValue = Literal['transport', 'access', 'primary', 'backup', 'other']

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

class WanServiceEndpointPayload(BaseModel):
    endpoint_key: str = Field(min_length=1, max_length=128)
    site_id: str = Field(min_length=1, max_length=128)
    endpoint_role: WanServiceEndpointRoleValue | None = None
    endpoint_type: Literal['managed', 'unmanaged'] | None = None
    device_id: str | None = Field(default=None, max_length=128)
    interface_id: str | None = Field(default=None, max_length=128)
    if_index: int | None = Field(default=None, ge=1)
    endpoint_name: str = Field(default='', max_length=160)

class WanServiceMemberPayload(BaseModel):
    circuit_id: str = Field(min_length=1, max_length=128)
    membership_role: WanServiceMembershipRoleValue | None = None
    sort_order: int | None = Field(default=None, ge=0)
def _check_unique_endpoint_keys(endpoints) -> None:
    keys = [e.endpoint_key.strip() for e in endpoints]
    if any(not k for k in keys) or len(set(keys)) != len(keys):
        raise ValueError('endpoint_key values must be non-empty and unique')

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
        _check_unique_endpoint_keys(self.endpoints)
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
            _check_unique_endpoint_keys(self.endpoints)
        return self

class ProbeDestinationPolicyPayload(BaseModel):
    network: str = Field(min_length=3, max_length=64)
    purpose: Literal['platform_egress', 'customer_reachability', 'wan_path']
    description: str = Field(default="", max_length=200)
    expires_at: Optional[str] = Field(default=None, max_length=40)
_manual_probe_lock = threading.Lock()
_manual_probe_last_at: dict[str, float] = {}
_MANUAL_PROBE_COOLDOWN_SECONDS = 5.0
_wan_collection_lock = threading.Lock()
def _wan_call(fn, *, resource: str, err_code: str, err_status: int = 400, conflict_code: str | None = None, unique_code: str | None = None, unique_msg: str | None = None, save_failed_code: str | None = None, save_failed_msg: str | None = None):
    try:
        return fn()
    except HTTPException:
        raise
    except ValueError as exc:
        _hide_wan_scope_denial(exc, resource=resource)
        if conflict_code and ('version' in str(exc).lower() or 'conflict' in str(exc).lower() or str(exc) == 'binding_version_conflict'):
            raise HTTPException(status_code=409, detail={'code': conflict_code, 'message': 'Probe binding changed since it was loaded' if str(exc) == 'binding_version_conflict' else str(exc)}) from exc
        raise HTTPException(status_code=err_status, detail={'code': err_code, 'message': str(exc)}) from exc
    except Exception as exc:
        if unique_code and 'UNIQUE' in str(exc).upper():
            raise HTTPException(status_code=409, detail={'code': unique_code, 'message': unique_msg or 'Resource already exists'}) from exc
        if save_failed_code:
            raise HTTPException(status_code=500, detail={'code': save_failed_code, 'message': save_failed_msg or 'Unable to save resource'}) from exc
        raise
def _get_scoped_circuit(user: dict, link_id: str, action: str = 'view', *, include_probe_evidence: bool = False) -> dict:
    from services.wan_circuit_service import get_wan_circuit
    return _enforce_wan_link_scope(user, get_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user), **({'include_probe_evidence': True} if include_probe_evidence else {})), action)
def _require_wan_option_device(user: dict, device_id: str, action: str) -> tuple[str, tuple[RackScope, ...], RackScope, dict, dict]:
    from services.wan_circuit_service import list_wan_link_options_scoped
    tid, dscopes, wscope = _wan_authorized_device_scope_context(user, action)
    opts = list_wan_link_options_scoped(tenant_id=tid, site_ids=wscope.site_ids, device_scopes=dscopes, device_id=device_id)
    dev = next((i for i in opts.get('devices', []) if str(i.get('id') or '') == device_id), None)
    if not dev:
        raise HTTPException(status_code=404, detail='Device not found')
    return tid, dscopes, wscope, opts, dev
def _manual_trigger_guard(lock_key: str, run_lock: threading.Lock, *, rate_code: str, rate_msg: str, busy_code: str, busy_msg: str, fail_code: str, fail_msg: str, log_msg: str, runner, handle_value_error: bool = False):
    now = time.monotonic()
    with _manual_probe_lock:
        if now - _manual_probe_last_at.get(lock_key, 0.0) < _MANUAL_PROBE_COOLDOWN_SECONDS:
            raise HTTPException(status_code=429, detail={'code': rate_code, 'message': rate_msg})
        _manual_probe_last_at[lock_key] = now
    if not run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail={'code': busy_code, 'message': busy_msg})
    try:
        return runner()
    except ValueError as exc:
        if handle_value_error:
            raise HTTPException(status_code=400, detail={'code': 'PROBE_INVALID', 'message': str(exc)}) from exc
        raise
    except Exception as exc:
        logger.exception(log_msg)
        raise HTTPException(status_code=500, detail={'code': fail_code, 'message': fail_msg}) from exc
    finally:
        run_lock.release()
def _save_wan_maintenance(payload: WanMaintenancePayload, request: Request, user: dict, action: str, window_id: str | None = None):
    from services.wan_p1_service import upsert_wan_maintenance_window
    item = _wan_call(
        lambda: upsert_wan_maintenance_window(payload.model_dump(exclude_none=True), _wan_scoped_actor(user, action), **({'window_id': window_id} if window_id else {})),
        resource='WAN maintenance window', err_code='INVALID_MAINTENANCE_WINDOW',
    )
    _outbound_audit(request, user, f'WAN_MAINTENANCE_{action.upper()}', f"{'Updated' if window_id else 'Created'} WAN maintenance window {window_id or item.get('name')}", target_type='wan_maintenance_window', target_id=window_id or item.get('id'))
    return {'success': True, 'item': item}
def _wan_service_post_save(item: dict[str, Any], user: dict, ctx: dict[str, Any], request: Request, *, event_type: str, summary: str, service_id: str, details: dict | None = None) -> dict[str, Any]:
    ctx.pop('_device_visibility_cache', None); ctx.pop('_circuit_visibility_cache', None)
    if not _wan_service_detail_visible(item, user=user, context=ctx):
        raise HTTPException(status_code=404, detail={'code': 'WAN_SERVICE_NOT_FOUND', 'message': 'WAN service not found in the authorized scope'})
    _outbound_audit(request, user, event_type, summary, target_type='wan_service', target_id=service_id, **({'details': details} if details is not None else {}))
    return {'success': True, 'item': item}
def _outbound_audit(request: Request, user: dict, event_type: str, summary: str, **kwargs) -> None:
    try:
        log_audit_event(event_type=event_type, category="monitoring", severity="medium", status="success", summary=summary, actor_id=user.get("id"), actor_username=user.get("username"), actor_role=user.get("role"), source_ip=request.client.host if request.client else None, **kwargs)
    except Exception:
        logger.warning("Failed to write outbound probe audit event", exc_info=True)
# Outbound health APIs

@router.get('/monitoring/outbound-status')
def get_monitoring_outbound_status(history_hours: int = Query(default=24, ge=1, le=168), user=require_role("Viewer")):
    from services.outbound_probe_service import get_outbound_status
    return get_outbound_status(history_hours=history_hours, tenant_id=_monitoring_tenant_id(user))

@router.get('/monitoring/outbound-targets')
def get_monitoring_outbound_targets(user=require_role("Viewer")):
    from services.outbound_probe_service import list_outbound_targets
    items = list_outbound_targets(tenant_id=_monitoring_tenant_id(user))
    return {"items": items, "total": len(items)}

@router.get('/monitoring/probe-destination-policies')
def get_probe_destination_policies(user=require_role("Administrator")):
    from services.probe_policy_service import list_policies
    return {"items": list_policies()}

@router.post('/monitoring/probe-destination-policies', status_code=201)
def create_probe_destination_policy(request: Request, payload: ProbeDestinationPolicyPayload = Body(...), user=require_role("Administrator")):
    from services.probe_policy_service import create_policy
    try:
        item = create_policy(payload.model_dump(), approved_by=str(user.get("username") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "INVALID_POLICY", "message": str(exc)}) from exc
    _outbound_audit(request, user, "PROBE_POLICY_CREATE", f"Approved private probe destination {item['network']}", target_type="probe_destination_policy", target_id=item["id"], target_name=item["network"], after={k: item.get(k) for k in ("network", "purpose", "expires_at")})
    return item

@router.delete('/monitoring/probe-destination-policies/{policy_id}')
def disable_probe_destination_policy(policy_id: str, request: Request, user=require_role("Administrator")):
    from services.probe_policy_service import disable_policy
    if not disable_policy(policy_id):
        raise HTTPException(status_code=404, detail={"code": "POLICY_NOT_FOUND", "message": "Policy not found"})
    _outbound_audit(request, user, "PROBE_POLICY_DISABLE", f"Disabled probe destination policy {policy_id}", target_type="probe_destination_policy", target_id=policy_id)
    return {"success": True, "id": policy_id}

@router.get('/monitoring/outbound-targets/{target_id}/history')
def get_monitoring_outbound_target_history(target_id: str, history_hours: int = Query(default=24, ge=1, le=168), start_time: str | None = Query(default=None), end_time: str | None = Query(default=None), user=require_role("Viewer")):
    from services.outbound_probe_service import get_outbound_target_history
    if start_time and end_time:
        try:
            sdt, edt = datetime.fromisoformat(start_time.replace("Z", "+00:00")), datetime.fromisoformat(end_time.replace("Z", "+00:00"))
            if edt < sdt:
                raise HTTPException(status_code=400, detail={"code": "INVALID_TIME_RANGE", "message": "End time must be after start time"})
            if (edt - sdt) > timedelta(days=7):
                raise HTTPException(status_code=400, detail={"code": "TIME_SPAN_EXCEEDED", "message": "Query span cannot exceed 7 days"})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "INVALID_TIME_FORMAT", "message": "Time must be in ISO 8601 format"}) from exc
    item = get_outbound_target_history(target_id=target_id, history_hours=history_hours, start_time=start_time, end_time=end_time, tenant_id=_monitoring_tenant_id(user))
    if item is None:
        raise HTTPException(status_code=404, detail={"code": "TARGET_NOT_FOUND", "message": "Target not found"})
    return item
def _save_outbound_target(request: Request, payload: OutboundTargetPayload, user: dict, target_id: str | None, event_type: str, err_msg: str, include_after: bool):
    from services.outbound_probe_service import upsert_outbound_target
    try:
        item = upsert_outbound_target(payload.model_dump(exclude_none=True), target_id=target_id, tenant_id=_monitoring_tenant_id(user))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "INVALID_TARGET", "message": str(exc)}) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(status_code=409, detail={"code": "TARGET_NAME_EXISTS", "message": "Target name must be unique"}) from exc
        raise HTTPException(status_code=500, detail=err_msg) from exc
    kw = {"after": {k: item.get(k) for k in ("target_name", "host", "port", "probe_type", "group_name", "enabled")}} if include_after else {}
    _outbound_audit(request, user, event_type, f"Updated outbound probe target {item.get('target_name')}", target_type="outbound_probe_target", target_id=target_id or item.get("id"), target_name=item.get("target_name"), **kw)
    return {"success": True, "item": item}

@router.post('/monitoring/outbound-targets')
def upsert_monitoring_outbound_target(request: Request, payload: OutboundTargetPayload = Body(...), user=require_role("Operator")):
    return _save_outbound_target(request, payload, user, payload.id, "OUTBOUND_TARGET_UPSERT", "Unable to save outbound probe target", True)

@router.patch('/monitoring/outbound-targets/{target_id}')
def patch_monitoring_outbound_target(target_id: str, request: Request, payload: OutboundTargetPayload = Body(...), user=require_role("Operator")):
    return _save_outbound_target(request, payload, user, target_id, "OUTBOUND_TARGET_UPDATE", "Unable to update outbound probe target", False)

@router.delete('/monitoring/outbound-targets/{target_id}')
def delete_monitoring_outbound_target(target_id: str, request: Request, user=require_role("Operator")):
    from services.outbound_probe_service import delete_outbound_target
    if not delete_outbound_target(target_id, tenant_id=_monitoring_tenant_id(user)):
        raise HTTPException(status_code=404, detail={"code": "TARGET_NOT_FOUND", "message": "Target not found"})
    _outbound_audit(request, user, "OUTBOUND_TARGET_DELETE", f"Deleted outbound probe target {target_id}", target_type="outbound_probe_target", target_id=target_id)
    return {"success": True, "id": target_id}

@router.get('/monitoring/outbound-egress-events')
def get_monitoring_outbound_egress_events(limit: int = Query(default=50, ge=1, le=200), user=require_role("Viewer")):
    with _db() as conn:
        rows = conn.execute("SELECT * FROM outbound_egress_ip_events ORDER BY observed_at DESC LIMIT %s", (limit,)).fetchall()
        return {"items": [dict(r) for r in rows], "total": len(rows)}

@router.post('/monitoring/outbound-trigger')
def trigger_outbound_probe_manual(request: Request, user=require_role("Operator")):
    def _run():
        from services.outbound_probe_service import run_outbound_probe_once
        result = run_outbound_probe_once(include_egress_ip=True)
        _outbound_audit(request, user, "OUTBOUND_PROBE_TRIGGER", "Manually triggered outbound probe", details={"run_id": result.get("run_id")})
        return result
    return _manual_trigger_guard(
        str(user.get("id") or user.get("username") or (request.client.host if request.client else "unknown")), _manual_probe_lock,
        rate_code="PROBE_RATE_LIMITED", rate_msg="Please wait before triggering another probe",
        busy_code="PROBE_ALREADY_RUNNING", busy_msg="An outbound probe is already running",
        fail_code="PROBE_FAILED", fail_msg="Outbound probe failed", log_msg="Manual outbound probe failed",
        runner=_run, handle_value_error=True,
    )
# WAN scope helpers
def _ensure_wan_action(user: dict, action: str) -> None:
    if not resource_action_allowed(user, 'wan_link', action):
        enforce_resource_scope(user, 'wan_link', action)
def _wan_effective_scope(user: dict, action: str = 'view'):
    _ensure_wan_action(user, action)
    with _db() as conn:
        return allowed_resource_scope(conn, user, 'wan_link', action)
def _wan_authorized_device_scope_context(user: dict, action: str = 'view') -> tuple[str, tuple[RackScope, ...], RackScope]:
    _ensure_wan_action(user, action)
    with _db() as conn:
        wscope, ascope = allowed_resource_scope(conn, user, 'wan_link', action), _monitoring_scope(conn, user)
    tenants = {str(s.tenant_id).strip() for s in (wscope, ascope) if s.tenant_id}
    if len(tenants) > 1:
        raise HTTPException(status_code=403, detail={'code': 'WAN_ASSET_SCOPE_MISMATCH', 'message': 'WAN and device authorization scopes do not agree'})
    return next(iter(tenants), _wan_tenant_filter(user) or ''), (wscope, ascope), wscope
def _wan_endpoint_visible_to_scope(endpoint: dict[str, Any], *, tenant_id: str, device_scopes: tuple[RackScope, ...], wan_scope: RackScope) -> bool:
    etype = str(endpoint.get('endpoint_type') or ('managed' if endpoint.get('device_id') else 'unmanaged')).lower()
    if etype == 'managed':
        did = str(endpoint.get('device_id') or '').strip()
        if not did:
            return False
        from services.wan_circuit_service import list_wan_link_options_scoped
        opts = list_wan_link_options_scoped(tenant_id=tenant_id, site_ids=wan_scope.site_ids, device_scopes=device_scopes, mode='devices', device_id=did, page=1, page_size=1)
        return any(str(i.get('id') or '') == did for i in opts.get('devices', []))
    sid = str(endpoint.get('site_id') or '').strip()
    if not sid:
        return True
    return all(not ((s.tenant_id and s.tenant_id != tenant_id) or (s.site_ids is not None and sid not in s.site_ids) or (s.site_ids is None and s.device_group_ids is not None)) for s in device_scopes)
def _enforce_wan_link_scope(user: dict, item: dict | None, action: str = 'view') -> dict:
    nf = HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    if not item:
        raise nf
    if not resource_action_allowed(user, 'wan_link', action):
        enforce_resource_scope(user, 'wan_link', action)
    scope = _wan_effective_scope(user, action)
    tid, sid = str(item.get('tenant_id') or 'tenant-default'), str(item.get('site_id') or '')
    if (scope.tenant_id and tid != scope.tenant_id) or (scope.site_ids is not None and sid not in scope.site_ids):
        raise nf
    eps = item.get('endpoints')
    if not isinstance(eps, list) or not eps:
        ldid = str(item.get('device_id') or '').strip()
        eps = [{'side': 'A', 'endpoint_type': 'managed', 'device_id': ldid, 'site_id': sid}] if ldid else []
    if eps:
        st, dscopes, wscope = _wan_authorized_device_scope_context(user, action)
        if any(not _wan_endpoint_visible_to_scope(ep, tenant_id=st or tid, device_scopes=dscopes, wan_scope=wscope) for ep in eps):
            raise nf
    if action == 'update' and item.get('archived_at'):
        raise HTTPException(status_code=409, detail={'code': 'WAN_CIRCUIT_ARCHIVED', 'message': 'Archived circuits cannot be edited'})
    return item
def _wan_actor_id(user: dict) -> str:
    return str(user.get('id') or user.get('user_id') or user.get('username') or '')
def _wan_circuit_payload(payload: WanLinkPayload) -> dict[str, Any]:
    vals = payload.model_dump(exclude_unset=True, exclude_none=True)
    for f in ('service_type', 'business_purpose', 'overlay_type', 'access_medium'):
        if f not in payload.model_fields_set:
            vals.pop(f, None)
    if 'endpoints' not in payload.model_fields_set:
        vals.pop('endpoints', None)
    else:
        vals['endpoints'] = [e.model_dump(exclude_unset=True) for e in payload.endpoints]
    if vals.get('expected_version') is not None:
        vals['expected_configuration_version'] = vals['expected_version']
    return vals
def _wan_tenant_filter(user: dict) -> str | None:
    return _monitoring_tenant_id(user)
def _wan_scope_kwargs(user: dict, action: str = 'view') -> dict[str, Any]:
    s = _wan_effective_scope(user, action)
    return {'tenant_id': s.tenant_id or _wan_tenant_filter(user) or '', 'site_ids': s.site_ids}
def _wan_scoped_actor(user: dict, action: str = 'update') -> dict[str, Any]:
    s = _wan_effective_scope(user, action)
    if s.site_ids is not None and not s.site_ids:
        raise HTTPException(status_code=404, detail={'code': 'WAN_RESOURCE_NOT_FOUND', 'message': 'WAN resource not found'})
    return {**user, 'tenant_id': s.tenant_id or _wan_tenant_filter(user) or '', 'site_ids': s.site_ids}
def _wan_require_global_scope(user: dict, action: str = 'update') -> None:
    s = _wan_effective_scope(user, action)
    if s.tenant_id or s.site_ids is not None:
        raise HTTPException(status_code=403, detail={'code': 'WAN_GLOBAL_SCOPE_REQUIRED', 'message': 'This operation requires an unrestricted cross-tenant WAN resource scope'})
def _hide_wan_scope_denial(exc: ValueError, *, resource: str = 'WAN resource') -> None:
    msg = str(exc).strip().lower()
    if any(m in msg for m in ('another tenant', 'actor tenant', 'allowed resource scope', 'authorized resource scope', 'authorized wan resource sites', 'outside the selected site', 'outside the allowed site')):
        raise HTTPException(status_code=404, detail={'code': 'WAN_RESOURCE_NOT_FOUND', 'message': f'{resource} not found'}) from exc
# WAN options, links, Grafana, alerts, maintenance, reports, probes, correlations, capacity, groups

@router.get('/monitoring/wan-options')
def get_monitoring_wan_options(
    site_id: str = Query(default=''), device_id: str = Query(default=''),
    mode: Literal['legacy', 'sites', 'devices', 'interfaces'] = Query(default='legacy'),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=100),
    keyword: str = Query(default='', max_length=160), service_type: str = Query(default='unknown', max_length=64),
    recommended_only: bool = Query(default=False), user=require_role("Viewer"),
):
    from services.wan_circuit_service import list_wan_link_options_scoped
    tid, dscopes, wscope = _wan_authorized_device_scope_context(user, 'view')
    try:
        return list_wan_link_options_scoped(site_id=site_id, device_id=device_id, tenant_id=tid, site_ids=wscope.site_ids, device_scopes=dscopes, mode=mode, page=page, page_size=page_size, keyword=keyword, service_type=service_type, recommended_only=recommended_only)
    except ValueError as exc:
        if 'scope' in str(exc).lower() or 'not found' in str(exc).lower():
            raise HTTPException(status_code=404, detail={'code': 'WAN_OPTIONS_NOT_FOUND', 'message': 'Monitoring options not found'}) from exc
        raise HTTPException(status_code=422, detail={'code': 'INVALID_WAN_OPTIONS', 'message': str(exc)}) from exc

@router.post('/monitoring/wan-options/devices/{device_id}/interfaces/refresh')
def refresh_monitoring_wan_device_interfaces(device_id: str, request: Request, action: Literal['create', 'update'] = Query(default='create'), user=require_role('Operator')):
    from services.interface_collection_service import InterfaceInventorySyncError, refresh_snmp_interface_inventory
    from services.wan_circuit_service import list_wan_link_options_scoped
    tid, dscopes, wscope, _, dev = _require_wan_option_device(user, device_id, action)
    try:
        rres = refresh_snmp_interface_inventory(device_id)
    except InterfaceInventorySyncError as exc:
        raise HTTPException(status_code=409 if exc.code in {'snmp_not_configured', 'device_ip_missing', 'snmp_port_invalid'} else 502, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail='Device not found') from exc
    intfs = list_wan_link_options_scoped(tenant_id=tid, site_ids=wscope.site_ids, device_scopes=dscopes, device_id=device_id).get('interfaces', [])
    if not intfs:
        raise HTTPException(status_code=502, detail='SNMP 没有返回可用于专线监控的端口。')
    _outbound_audit(request, user, 'WAN_DEVICE_INTERFACE_REFRESH', f"Refreshed WAN interface inventory for {dev.get('hostname') or device_id}", target_type='device', target_id=device_id, target_name=dev.get('hostname') or dev.get('ip_address') or device_id, details={'interface_count': len(intfs), 'candidate_interface_count': len(intfs), 'walk_interface_count': rres.get('interface_count'), 'updated_count': rres.get('updated_count'), 'coverage_status': rres.get('coverage_status'), 'expected_interface_count': rres.get('expected_interface_count'), 'observed_interface_count': rres.get('observed_interface_count')})
    return {'success': True, 'device_id': device_id, 'interfaces': intfs, 'total': len(intfs), 'refresh': rres}

@router.get('/monitoring/wan-links/summary')
def get_monitoring_wan_circuit_summary(keyword: str = Query(default=''), site_id: str = Query(default=''), service_type: WanServiceTypeValue | None = Query(default=None), business_purpose: WanBusinessPurposeValue | None = Query(default=None), user=require_role('Viewer')):
    from services.wan_circuit_service import list_wan_circuits
    tid, dscopes, scope = _wan_authorized_device_scope_context(user, 'view')
    if _site_out_of_scope(site_id, scope.site_ids): raise HTTPException(status_code=404, detail={'code': 'WAN_LINK_NOT_FOUND', 'message': 'WAN link not found'})
    res = list_wan_circuits(tenant_id=tid or None, site_ids=scope.site_ids, allowed_device_scopes=dscopes, page=1, page_size=1, keyword=keyword, site_id=site_id, service_type=service_type, business_purpose=business_purpose)
    return {'summary': res.get('summary', {}), 'generated_at': res.get('generated_at')}

@router.api_route('/monitoring/wan-grafana/api/v1/query', methods=['GET', 'POST'], include_in_schema=False)
async def query_scoped_wan_grafana(request: Request, user=require_role('Viewer')):
    from starlette.concurrency import run_in_threadpool
    from services.wan_circuit_service import WAN_OVERVIEW_DIMENSIONS, wan_overview_issues, wan_overview_rows
    using_form = request.method == 'POST'
    if using_form and request.headers.get('content-type', '').split(';', 1)[0] != 'application/x-www-form-urlencoded':
        raise HTTPException(status_code=415, detail='Expected a URL-encoded query form')
    params = await request.form() if using_form else request.query_params
    queries = params.getlist('query')
    expr = queries[0] if len(queries) == 1 else None
    metrics = {m: (dim, lbl) for dim, (m, lbl) in WAN_OVERVIEW_DIMENSIONS.items()}
    def read() -> dict:
        tid, dscopes, scope = _wan_authorized_device_scope_context(user, 'view')
        now = time.time()
        if expr in {'1+1', '1 + 1'}: return {'resultType': 'scalar', 'result': [now, '2']}
        if expr == 'vector(1)': return {'resultType': 'vector', 'result': [{'metric': {}, 'value': [now, '1']}]}
        issue_m = 'nexora_wan_circuit_recent_alerts'
        if expr not in metrics and expr != issue_m: raise HTTPException(status_code=422, detail='Only the predefined WAN overview metrics are available')
        if 'time' in params:
            try: req_t = float(params['time'])
            except (TypeError, ValueError) as exc: raise HTTPException(status_code=422, detail='Expected a Unix timestamp') from exc
            if not now - 300 <= req_t <= now + 30: raise HTTPException(status_code=422, detail='WAN overview supports current snapshots only')
        with _db() as conn:
            if expr == issue_m:
                return {'resultType': 'vector', 'result': [{'metric': {'__name__': issue_m, **{k: str(r[k]) for k in ('link_id', 'link_name', 'event_id', 'severity', 'status')}, 'started_at': r['started_at'].isoformat()}, 'value': [now, str(r['active_count'])]} for r in wan_overview_issues(conn, tenant_id=tid or '', site_ids=scope.site_ids, device_scopes=dscopes)]}
            dim, lbl = metrics[expr]
            rows = wan_overview_rows(conn, dimension=dim, tenant_id=tid or '', site_ids=scope.site_ids, device_scopes=dscopes)
        return {'resultType': 'vector', 'result': [{'metric': {'__name__': expr, lbl: r['label']}, 'value': [now, str(r['count'])]} for r in rows]}
    return JSONResponse({'status': 'success', 'data': await run_in_threadpool(read)}, headers={'Cache-Control': 'private, no-store'})

@router.get('/monitoring/wan-grafana/api/v1/query_range', include_in_schema=False)
def query_scoped_wan_grafana_probe_history(query: str = Query(max_length=512), start: float = Query(), end: float = Query(), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit, get_wan_probe_history
    m = re.fullmatch(r'nexora_wan_probe_(latency_ms|packet_loss_percent|rtt_jitter_ms)\{link_id="([\w.-]{1,128})",source="(probe|nqa)",series_id="([\w.-]{1,128})"\}', query, re.ASCII)
    if not m:
        raise HTTPException(status_code=422, detail='Expected an explicitly selected WAN probe series and metric')
    now = time.time()
    if not now - 366 * 86400 <= start < end <= now + 30 or not 0 < end - start <= 1440 * 60:
        raise HTTPException(status_code=422, detail='Probe quality requires a time window of at most 24 hours')
    field, lid, src, sid = m.groups()
    if '__unset__' in {lid, sid}:
        _wan_authorized_device_scope_context(user, 'view')
        return JSONResponse({'status': 'success', 'data': {'resultType': 'matrix', 'result': []}}, headers={'Cache-Control': 'private, no-store'})
    circuit = _enforce_wan_link_scope(user, get_wan_circuit(lid, tenant_id=_wan_tenant_filter(user)))
    payload = get_wan_probe_history(lid, tenant_id=circuit['tenant_id'], source=src, series_id=sid, history_minutes=math.ceil((end - start) / 60), end_at=datetime.fromtimestamp(end, timezone.utc))
    if payload is None:
        raise HTTPException(status_code=404, detail='Probe series not found')
    vals = [[pt['bucket_at'].timestamp(), str(pt.get(field)) if pt.get(field) is not None else 'NaN'] for pt in payload['points'] if pt['bucket_at'].timestamp() >= start]
    res = [{'metric': {'__name__': f'nexora_wan_probe_{field}', 'link_id': lid, 'source': src, 'series_id': sid}, 'values': vals}] if any(v != 'NaN' for _, v in vals) else []
    return JSONResponse({'status': 'success', 'data': {'resultType': 'matrix', 'result': res}}, headers={'Cache-Control': 'private, no-store'})

@router.get('/monitoring/wan-links')
def get_monitoring_wan_links(
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
    site_id: str = Query(default=''), provider: str = Query(default=''), health_status: str = Query(default=''),
    monitoring_mode: Literal['probe_only', 'single_endpoint', 'dual_endpoint'] | None = None,
    endpoint_coverage: Literal['full', 'partial', 'none'] | None = None,
    link_role: str = Query(default=''), group_id: str = Query(default=''), keyword: str = Query(default=''),
    service_type: WanServiceTypeValue | None = Query(default=None), business_purpose: WanBusinessPurposeValue | None = Query(default=None),
    user=require_role("Viewer"),
):
    from services.wan_circuit_service import list_wan_circuits
    try:
        tid, dscopes, scope = _wan_authorized_device_scope_context(user, 'view')
        if _site_out_of_scope(site_id, scope.site_ids): return _empty_page(page, page_size, summary={})
        return list_wan_circuits(tenant_id=tid or None, site_ids=scope.site_ids, allowed_device_scopes=dscopes, page=page, page_size=page_size, site_id=site_id, provider=provider, health_status=health_status, monitoring_mode=monitoring_mode, endpoint_coverage=endpoint_coverage, link_role=link_role, group_id=group_id, keyword=keyword, service_type=service_type, business_purpose=business_purpose)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={'code': 'INVALID_WAN_FILTER', 'message': str(exc)}) from exc

@router.get('/monitoring/wan-links/{link_id}/history')
def get_monitoring_wan_link_history(link_id: str, history_minutes: int | None = Query(default=None, ge=5, le=43_200), history_hours: int | None = Query(default=None, ge=1, le=720), user=require_role("Viewer")):
    from services.wan_link_service import get_wan_link_history
    circuit = _get_scoped_circuit(user, link_id)
    dur = history_minutes if history_minutes is not None else (history_hours * 60 if history_hours is not None else 60)
    return _require_found(get_wan_link_history(link_id, history_minutes=dur, tenant_id=circuit['tenant_id']), "WAN_LINK_NOT_FOUND", "WAN link not found")

@router.get('/monitoring/wan-links/{link_id}/probe-history')
def get_monitoring_wan_probe_history(link_id: str, source: Literal['probe', 'nqa'], series_id: str = Query(min_length=1, max_length=128), history_minutes: int = Query(default=60, ge=15, le=1440), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_probe_history
    circuit = _get_scoped_circuit(user, link_id)
    return _require_found(get_wan_probe_history(link_id, tenant_id=circuit['tenant_id'], source=source, series_id=series_id, history_minutes=history_minutes), 'WAN_PROBE_SERIES_NOT_FOUND', 'Probe series not found')

@router.get('/monitoring/wan-links/{link_id}/evidence')
def get_monitoring_wan_circuit_evidence(link_id: str, kind: Literal['device', 'interface', 'event'], side: Literal['A', 'Z'] | None = None, event_id: str | None = Query(default=None, max_length=128), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit_evidence
    return _require_found(get_wan_circuit_evidence(_get_scoped_circuit(user, link_id), kind=kind, side=side, event_id=event_id), 'WAN_EVIDENCE_NOT_FOUND', 'Circuit evidence not found')

@router.get('/monitoring/wan-links/{link_id}')
def get_monitoring_wan_link(link_id: str, user=require_role('Viewer')):
    return {'item': _get_scoped_circuit(user, link_id, include_probe_evidence=True)}

@router.get('/monitoring/wan-links/{link_id}/sla')
def get_monitoring_wan_circuit_sla(link_id: str, window: str = Query(default='24h', pattern=r'^(24h|7d|30d|90d)$'), user=require_role('Viewer')):
    from services.wan_line_probe_service import get_wan_line_sla
    _get_scoped_circuit(user, link_id)
    payload = _require_found(get_wan_line_sla(link_id, tenant_id=_wan_tenant_filter(user), window=window, persist_snapshot=False), 'WAN_LINK_NOT_FOUND', 'WAN link not found')
    ss = payload.get('slot_stats') or {}
    return {**payload, 'availability_pct': payload.get('observed_availability'), 'coverage_pct': payload.get('coverage_percent'), 'slots': {k: ss.get(k, 0) for k in ('up', 'down', 'unknown', 'maintenance')}}

@router.get('/monitoring/wan-links/{link_id}/endpoint-history')
def get_monitoring_wan_circuit_endpoint_history(link_id: str, user=require_role('Viewer')):
    from services.wan_circuit_service import list_wan_circuit_endpoint_history
    _get_scoped_circuit(user, link_id)
    items = _require_found(list_wan_circuit_endpoint_history(link_id, tenant_id=_wan_tenant_filter(user)), 'WAN_LINK_NOT_FOUND', 'WAN link not found')
    return {'items': items, 'total': len(items)}

@router.put('/monitoring/wan-links/{link_id}/endpoints')
def update_monitoring_wan_circuit_endpoints(link_id: str, payload: WanCircuitEndpointsPayload, request: Request, user=require_role('Operator')):
    from services.wan_circuit_service import replace_wan_circuit_endpoints
    tid, dscopes, _ = _wan_authorized_device_scope_context(user, 'update')
    _get_scoped_circuit(user, link_id, 'update')
    item = _wan_call(lambda: replace_wan_circuit_endpoints(link_id, [e.model_dump(exclude_unset=True) for e in payload.endpoints], expected_version=payload.expected_version, tenant_id=tid, actor_id=_wan_actor_id(user), allowed_device_scopes=dscopes), resource='WAN link', err_status=422, err_code='INVALID_WAN_ENDPOINTS', conflict_code='WAN_CIRCUIT_UPDATE_CONFLICT')
    _outbound_audit(request, user, 'WAN_CIRCUIT_ENDPOINTS_UPDATE', f'Updated endpoints for WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': item}

@router.put('/monitoring/wan-links/{link_id}/sla-policy')
def update_monitoring_wan_circuit_sla_policy(link_id: str, payload: WanSlaPolicyPayload, request: Request, user=require_role('Operator')):
    from services.wan_circuit_service import upsert_wan_circuit_sla_policy
    _get_scoped_circuit(user, link_id, 'update')
    def _save():
        pp = payload.model_dump(); pp['expected_policy_version'] = pp.pop('expected_version')
        return upsert_wan_circuit_sla_policy(link_id, pp, tenant_id=_wan_tenant_filter(user), actor_id=_wan_actor_id(user))
    res = _wan_call(_save, resource='WAN SLA policy', err_status=422, err_code='INVALID_WAN_SLA_POLICY', conflict_code='WAN_CIRCUIT_POLICY_CONFLICT')
    _outbound_audit(request, user, 'WAN_CIRCUIT_SLA_POLICY_UPDATE', f'Updated SLA policy for WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': res}

@router.post('/monitoring/wan-links/{link_id}/archive')
def archive_monitoring_wan_circuit(link_id: str, request: Request, user=require_role('Operator')):
    from services.wan_circuit_service import archive_wan_circuit
    _get_scoped_circuit(user, link_id, 'archive')
    res = _require_found(archive_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user), actor_id=_wan_actor_id(user)), 'WAN_LINK_NOT_FOUND', 'WAN link not found')
    _outbound_audit(request, user, 'WAN_CIRCUIT_ARCHIVE', f'Archived WAN link {link_id}', target_type='wan_link', target_id=link_id)
    return {'success': True, 'item': res}

@router.post('/monitoring/wan-links/test-config')
def test_monitoring_wan_link_configuration(payload: WanLinkPayload, request: Request, user=require_role('Operator')):
    from services.wan_link_service import test_wan_link_configuration
    tid, _, _, opts, dev = _require_wan_option_device(user, payload.device_id, 'create')
    if not any(str(i.get('id') or '') == payload.interface_id for i in opts.get('interfaces', [])):
        raise HTTPException(status_code=404, detail='Interface not found')
    if payload.site_id and dev.get('site_id') and payload.site_id != dev.get('site_id'):
        raise HTTPException(status_code=422, detail={'code': 'WAN_ENDPOINT_SITE_MISMATCH', 'message': 'Selected device does not belong to the selected site'})
    enforce_resource_scope(user, 'wan_link', 'test', tenant_id=tid, site_id=payload.site_id or None)
    res = asyncio.run(test_wan_link_configuration(payload.model_dump(exclude_none=True)))
    _outbound_audit(request, user, 'WAN_LINK_TEST_CONFIG', 'Tested an unsaved WAN link configuration', target_type='wan_link_configuration', target_id=payload.interface_id, details={'status': res.get('status'), 'error_code': res.get('error_code')})
    return res

@router.post('/monitoring/wan-links')
def create_monitoring_wan_link(request: Request, payload: WanLinkPayload, user=require_role("Operator")):
    from services.wan_circuit_service import save_wan_circuit
    tid, dscopes, _ = _wan_authorized_device_scope_context(user, 'create')
    enforce_resource_scope(user, 'wan_link', 'create', tenant_id=tid, site_id=payload.site_id or None)
    item = _wan_call(lambda: save_wan_circuit(_wan_circuit_payload(payload), tenant_id=tid, actor_id=_wan_actor_id(user), allowed_device_scopes=dscopes), resource='WAN link', err_code='INVALID_WAN_LINK', unique_code='WAN_LINK_EXISTS', unique_msg='The device interface is already bound to a WAN link', save_failed_code='WAN_LINK_SAVE_FAILED', save_failed_msg='Unable to save WAN link')
    _outbound_audit(request, user, "WAN_LINK_CREATE", f"Created WAN link {item.get('link_name')}", target_type="wan_link", target_id=item.get("id"))
    return {"success": True, "item": item}

@router.patch('/monitoring/wan-links/{link_id}')
def update_monitoring_wan_link(link_id: str, request: Request, payload: WanLinkPayload, user=require_role("Operator")):
    from services.wan_circuit_service import save_wan_circuit
    tid, dscopes, _ = _wan_authorized_device_scope_context(user, 'update')
    curr = _get_scoped_circuit(user, link_id, 'update')
    enforce_resource_scope(user, 'wan_link', 'update', tenant_id=str(curr.get('tenant_id') or tid or 'tenant-default'), site_id=payload.site_id or None)
    item = _wan_call(lambda: save_wan_circuit(_wan_circuit_payload(payload), tenant_id=tid, actor_id=_wan_actor_id(user), link_id=link_id, allowed_device_scopes=dscopes), resource='WAN link', err_code='INVALID_WAN_LINK', conflict_code='WAN_CIRCUIT_UPDATE_CONFLICT', unique_code='WAN_LINK_EXISTS', unique_msg='The device interface is already bound to a WAN link', save_failed_code='WAN_LINK_SAVE_FAILED', save_failed_msg='Unable to update WAN link')
    _outbound_audit(request, user, "WAN_LINK_UPDATE", f"Updated WAN link {item.get('link_name')}", target_type="wan_link", target_id=link_id)
    return {"success": True, "item": item}

@router.delete('/monitoring/wan-links/{link_id}')
def delete_monitoring_wan_link(link_id: str, request: Request, user=require_role("Operator")):
    from services.wan_circuit_service import archive_wan_circuit
    _get_scoped_circuit(user, link_id, 'archive')
    if not archive_wan_circuit(link_id, tenant_id=_wan_tenant_filter(user), actor_id=_wan_actor_id(user)):
        raise HTTPException(status_code=404, detail={"code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found"})
    _outbound_audit(request, user, "WAN_LINK_ARCHIVE", f"Archived WAN link {link_id}", target_type="wan_link", target_id=link_id)
    return {"success": True, "id": link_id}

@router.post('/monitoring/wan-trigger')
def trigger_monitoring_wan_collection(request: Request, user=require_role("Operator")):
    def _run():
        _wan_require_global_scope(user, 'test')
        from services.wan_link_service import run_wan_collection_once
        res = run_wan_collection_once()
        _outbound_audit(request, user, "WAN_COLLECTION_TRIGGER", "Manually triggered WAN link collection", target_type="wan_link_collection")
        return res
    return _manual_trigger_guard(
        f"wan:{user.get('id') or user.get('username') or 'unknown'}", _wan_collection_lock,
        rate_code='WAN_RATE_LIMITED', rate_msg='Please wait before triggering another WAN collection',
        busy_code='WAN_COLLECTION_ALREADY_RUNNING', busy_msg='A WAN collection is already running',
        fail_code='WAN_COLLECTION_FAILED', fail_msg='WAN collection failed', log_msg='Manual WAN collection failed',
        runner=_run,
    )

@router.post('/monitoring/wan-links/{link_id}/test')
def test_monitoring_wan_link(link_id: str, request: Request, user=require_role('Operator')):
    from services.wan_link_service import test_wan_link_collection
    _get_scoped_circuit(user, link_id, 'test')
    res = _require_found(asyncio.run(test_wan_link_collection(link_id)), 'WAN_LINK_NOT_FOUND', 'WAN link not found')
    _outbound_audit(request, user, 'WAN_LINK_TEST', f'Tested WAN link {link_id}', target_type='wan_link', target_id=link_id, details={'status': res.get('status'), 'error_code': res.get('error_code')})
    return res

@router.get('/monitoring/wan-alert-events')
def get_monitoring_wan_alert_events(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), status: str = Query(default=''), severity: str = Query(default=''), site_id: str = Query(default=''), provider: str = Query(default=''), link_id: str = Query(default=''), keyword: str = Query(default=''), start_at: str = Query(default=''), end_at: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_link_service import list_wan_alert_events
    scope = _wan_scope_kwargs(user, 'view')
    if _site_out_of_scope(site_id, scope['site_ids']): return _empty_page(page, page_size, pages=1)
    try:
        return list_wan_alert_events(page=page, page_size=page_size, status=status, severity=severity, site_id=site_id, provider=provider, link_id=link_id, keyword=keyword, start_at=start_at, end_at=end_at, **scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={'code': 'INVALID_ALERT_FILTER', 'message': str(exc)}) from exc

@router.patch('/monitoring/wan-alert-events/{event_id}')
def update_monitoring_wan_alert(event_id: str, payload: WanAlertWorkflowPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import update_wan_alert_workflow
    item = _require_found(_wan_call(lambda: update_wan_alert_workflow(event_id, payload.action, {**_wan_scoped_actor(user, 'update'), 'note': payload.note}), resource='WAN alert', err_code='INVALID_ALERT_ACTION'), 'WAN_ALERT_NOT_FOUND', 'WAN alert event not found')
    _outbound_audit(request, user, f'WAN_ALERT_{payload.action.upper()}', f'{payload.action.title()} WAN alert {event_id}', target_type='wan_alert_event', target_id=event_id)
    return {'success': True, 'item': item}

@router.get('/monitoring/wan-maintenance-windows')
def get_monitoring_wan_maintenance_windows(user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_maintenance_windows
    return {'items': list_wan_maintenance_windows(**_wan_scope_kwargs(user, 'view'))}

@router.post('/monitoring/wan-maintenance-windows')
def create_monitoring_wan_maintenance_window(payload: WanMaintenancePayload, request: Request, user=require_role('Operator')):
    return _save_wan_maintenance(payload, request, user, 'create')

@router.delete('/monitoring/wan-maintenance-windows/{window_id}')
def delete_monitoring_wan_maintenance_window(window_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import delete_wan_maintenance_window
    if not _wan_call(lambda: delete_wan_maintenance_window(window_id, **_wan_scope_kwargs(user, 'archive')), resource='WAN maintenance window', err_code='INVALID_MAINTENANCE_WINDOW'):
        raise HTTPException(status_code=404, detail={'code': 'WAN_MAINTENANCE_NOT_FOUND', 'message': 'WAN maintenance window not found'})
    _outbound_audit(request, user, 'WAN_MAINTENANCE_DELETE', f'Deleted WAN maintenance window {window_id}', target_type='wan_maintenance_window', target_id=window_id)
    return {'success': True, 'id': window_id}

@router.patch('/monitoring/wan-maintenance-windows/{window_id}')
def update_monitoring_wan_maintenance_window(window_id: str, payload: WanMaintenancePayload, request: Request, user=require_role('Operator')):
    return _save_wan_maintenance(payload, request, user, 'update', window_id=window_id)

@router.post('/monitoring/wan-reports')
def create_monitoring_wan_report(payload: WanReportPayload, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import generate_wan_report
    res = _wan_call(lambda: generate_wan_report(payload.report_type, payload.period_start, payload.period_end, _wan_scoped_actor(user, 'create')), resource='WAN report', err_code='INVALID_WAN_REPORT')
    _outbound_audit(request, user, 'WAN_REPORT_GENERATE', f'Generated {payload.report_type} WAN report', target_type='wan_report', target_id=res.get('report_id'))
    return {'success': True, 'item': res}

@router.get('/monitoring/wan-reports')
def get_monitoring_wan_reports(report_type: str = Query(default=''), limit: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_reports
    return {'items': list_wan_reports(report_type=report_type, limit=limit, **_wan_scope_kwargs(user, 'view'))}

@router.get('/monitoring/wan-reports/{report_id}')
def get_monitoring_wan_report(report_id: str, user=require_role('Viewer')):
    from services.wan_p1_service import get_wan_report
    return {'item': _require_found(get_wan_report(report_id, **_wan_scope_kwargs(user, 'view')), 'WAN_REPORT_NOT_FOUND', 'WAN report not found')}

@router.post('/monitoring/wan-reports/{report_id}/export')
def export_monitoring_wan_report(report_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p1_service import mark_wan_report_exported
    item = _require_found(mark_wan_report_exported(report_id, _wan_scoped_actor(user, 'update'), **_wan_scope_kwargs(user, 'update')), 'WAN_REPORT_NOT_FOUND', 'Completed WAN report not found')
    _outbound_audit(request, user, 'WAN_REPORT_EXPORT', f'Exported WAN report {report_id}', target_type='wan_report', target_id=report_id)
    return {'success': True, 'item': item}

@router.get('/monitoring/wan-probe-bindings')
def get_monitoring_wan_probe_bindings(link_id: str = Query(default=''), target_id: str = Query(default=''), purpose: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_p2_service import list_probe_bindings
    lf, tf, pf = (link_id if isinstance(link_id, str) else ''), (target_id if isinstance(target_id, str) else ''), (purpose if isinstance(purpose, str) else '')
    scope = _wan_scope_kwargs(user, 'view')
    if lf: _get_scoped_circuit(user, lf, 'view')
    items = list_probe_bindings(link_id=lf, target_id=tf, purpose=pf, **scope)
    if lf or not items: return {'items': items}
    vis_items, vis_by_link = [], {}
    for item in items:
        ilid = str(item.get('link_id') or '')
        if ilid not in vis_by_link:
            try: _get_scoped_circuit(user, ilid, 'view'); vis_by_link[ilid] = True
            except HTTPException as exc:
                if exc.status_code != 404: raise
                vis_by_link[ilid] = False
        if vis_by_link[ilid]: vis_items.append(item)
    return {'items': vis_items}

@router.get('/monitoring/wan-probe-capabilities')
def get_monitoring_wan_probe_capabilities(link_id: str = Query(min_length=1), user=require_role('Viewer')):
    from services.wan_p2_service import list_probe_capabilities
    _get_scoped_circuit(user, link_id, 'view')
    return _require_found(list_probe_capabilities(link_id, **_wan_scope_kwargs(user, 'view')), 'WAN_LINK_NOT_FOUND', 'WAN link not found')

@router.post('/monitoring/wan-probe-bindings')
def create_monitoring_wan_probe_binding(payload: WanProbeBindingPayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import upsert_probe_binding
    def _save():
        actor = _wan_scoped_actor(user, 'create')
        _get_scoped_circuit(user, payload.link_id, 'create')
        return upsert_probe_binding(payload.model_dump(exclude_none=True), actor)
    item = _wan_call(_save, resource='WAN probe binding', err_code='INVALID_WAN_BINDING', unique_code='WAN_BINDING_EXISTS', unique_msg='This probe target is already bound to the link', save_failed_code='WAN_BINDING_SAVE_FAILED', save_failed_msg='Unable to save probe binding')
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_CREATE', f'Created WAN probe binding {item.get("id")}', target_type='wan_probe_binding', target_id=item.get('id'))
    return {'success': True, 'item': item}
def _require_probe_binding(user: dict, binding_id: str, action: str) -> tuple[dict, dict, dict]:
    from services.wan_p2_service import list_probe_bindings
    actor, scope = _wan_scoped_actor(user, action), _wan_scope_kwargs(user, action)
    binding = next((i for i in list_probe_bindings(binding_id=binding_id, **scope) if str(i.get('id') or '') == binding_id), None)
    if not binding: raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _get_scoped_circuit(user, str(binding.get('link_id') or ''), action)
    return actor, scope, binding

@router.patch('/monitoring/wan-probe-bindings/{binding_id}')
def update_monitoring_wan_probe_binding(binding_id: str, payload: WanProbeBindingUpdatePayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import upsert_probe_binding
    def _save():
        actor, _, binding = _require_probe_binding(user, binding_id, 'update')
        if payload.link_id != str(binding.get('link_id') or ''):
            raise HTTPException(status_code=400, detail={'code': 'WAN_BINDING_LINK_IMMUTABLE', 'message': 'Probe bindings cannot be moved to another circuit'})
        _get_scoped_circuit(user, payload.link_id, 'update')
        return upsert_probe_binding(payload.model_dump(exclude_none=True), actor, binding_id=binding_id)
    item = _wan_call(_save, resource='WAN probe binding', err_code='INVALID_WAN_BINDING', conflict_code='WAN_BINDING_VERSION_CONFLICT')
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_UPDATE', f'Updated WAN probe binding {binding_id}', target_type='wan_probe_binding', target_id=binding_id)
    return {'success': True, 'item': item}

@router.delete('/monitoring/wan-probe-bindings/{binding_id}')
def delete_monitoring_wan_probe_binding(binding_id: str, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import delete_probe_binding
    actor, _, _ = _require_probe_binding(user, binding_id, 'archive')
    if not _wan_call(lambda: delete_probe_binding(binding_id, actor), resource='WAN probe binding', err_code='INVALID_WAN_BINDING'):
        raise HTTPException(status_code=404, detail={'code': 'WAN_BINDING_NOT_FOUND', 'message': 'WAN probe binding not found'})
    _outbound_audit(request, user, 'WAN_PROBE_BINDING_DELETE', f'Deleted WAN probe binding {binding_id}', target_type='wan_probe_binding', target_id=binding_id)
    return {'success': True, 'id': binding_id}

@router.post('/monitoring/wan-probe-bindings/{binding_id}/refresh-evidence')
def refresh_monitoring_wan_probe_evidence(binding_id: str, request: Request, user=require_role('Operator')):
    from services.wan_line_probe_service import refresh_probe_binding_evidence
    _, scope, _ = _require_probe_binding(user, binding_id, 'test')
    res = _require_found(_wan_call(lambda: refresh_probe_binding_evidence(binding_id, **scope), resource='WAN probe binding', err_status=409, err_code='WAN_BINDING_VERSION_CONFLICT'), 'WAN_BINDING_NOT_FOUND', 'WAN probe binding not found')
    _outbound_audit(request, user, 'WAN_PROBE_EVIDENCE_REFRESH', f'Refreshed route evidence for WAN probe binding {binding_id}', target_type='wan_probe_binding', target_id=binding_id, details={'evidence_status': (res.get('route_evidence') or {}).get('evidence_status')})
    return {'success': True, 'item': res}

@router.get('/monitoring/wan-correlations')
def get_monitoring_wan_correlations(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), status: str = Query(default=''), code: str = Query(default=''), severity: str = Query(default=''), site_id: str = Query(default=''), provider: str = Query(default=''), keyword: str = Query(default=''), start_at: str = Query(default=''), end_at: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_p2_service import list_wan_correlation_events
    scope = _wan_scope_kwargs(user, 'view')
    if _site_out_of_scope(site_id, scope['site_ids']): return _empty_page(page, page_size, pages=1)
    return list_wan_correlation_events(page=page, page_size=page_size, status=status, code=code, severity=severity, site_id=site_id, provider=provider, keyword=keyword, start_at=start_at, end_at=end_at, **scope)

@router.get('/monitoring/wan-correlations/{event_id}')
def get_monitoring_wan_correlation(event_id: str, user=require_role('Viewer')):
    from services.wan_p2_service import get_wan_correlation_event
    return {'item': _require_found(get_wan_correlation_event(event_id, **_wan_scope_kwargs(user, 'view')), 'WAN_CORRELATION_NOT_FOUND', 'WAN correlation event not found')}

@router.get('/monitoring/wan-capacity-recommendations')
def get_monitoring_wan_capacity_recommendations(link_id: str = Query(default=''), user=require_role('Viewer')):
    from services.wan_p2_service import list_wan_capacity_recommendations
    return {'items': list_wan_capacity_recommendations(link_id, **_wan_scope_kwargs(user, 'view'))}

@router.patch('/monitoring/wan-capacity-recommendations/{recommendation_id}')
def review_monitoring_wan_capacity(recommendation_id: str, payload: WanCapacityReviewPayload, request: Request, user=require_role('Operator')):
    from services.wan_p2_service import update_wan_capacity_recommendation
    item = _require_found(_wan_call(lambda: update_wan_capacity_recommendation(recommendation_id, payload.status, _wan_scoped_actor(user, 'update'), payload.note), resource='WAN capacity recommendation', err_code='INVALID_WAN_CAPACITY_STATUS'), 'WAN_CAPACITY_NOT_FOUND', 'WAN capacity recommendation not found')
    _outbound_audit(request, user, 'WAN_CAPACITY_REVIEW', f'Reviewed WAN capacity recommendation {recommendation_id}', target_type='wan_capacity_recommendation', target_id=recommendation_id, details={'status': payload.status})
    return {'success': True, 'item': item}

@router.get('/monitoring/wan-cockpit')
def get_monitoring_wan_cockpit(user=require_role('Viewer')):
    from services.wan_p2_service import get_wan_cockpit
    return get_wan_cockpit(**_wan_scope_kwargs(user, 'view'))
def _global_wan_recompute(request: Request, user: dict, runner, event_type: str, summary: str, target_type: str):
    _wan_require_global_scope(user, 'update')
    res = runner()
    _outbound_audit(request, user, event_type, summary, target_type=target_type)
    return res

@router.post('/monitoring/wan-correlation-recompute')
def recompute_monitoring_wan_correlations(request: Request, user=require_role('Operator')):
    from services.wan_p2_service import recompute_wan_correlations
    return _global_wan_recompute(request, user, recompute_wan_correlations, 'WAN_CORRELATION_RECOMPUTE', 'Recomputed WAN correlation events', 'wan_correlation')

@router.post('/monitoring/wan-capacity-recompute')
def recompute_monitoring_wan_capacity(request: Request, user=require_role('Operator')):
    from services.wan_p2_service import build_capacity_recommendations
    return _global_wan_recompute(request, user, build_capacity_recommendations, 'WAN_CAPACITY_RECOMPUTE', 'Recomputed WAN capacity recommendations', 'wan_capacity')

@router.get('/monitoring/wan-link-groups')
def get_monitoring_wan_link_groups(user=require_role('Viewer')):
    from services.wan_p1_service import list_wan_link_groups
    return {'items': list_wan_link_groups(**_wan_scope_kwargs(user, 'view'))}
def _save_wan_link_group(payload: WanLinkGroupPayload, request: Request, user: dict, action: str, group_id: str | None = None):
    from services.wan_p1_service import upsert_wan_link_group
    item = _wan_call(lambda: upsert_wan_link_group({**payload.model_dump(exclude_none=True), 'members': [i.model_dump() for i in payload.members]}, _wan_scoped_actor(user, action), **({'group_id': group_id} if group_id else {})), resource='WAN link group', err_code='INVALID_WAN_GROUP')
    _outbound_audit(request, user, f'WAN_GROUP_{action.upper()}', f"{'Updated' if group_id else 'Created'} WAN link group {group_id or item.get('group_name')}", target_type='wan_link_group', target_id=group_id or item.get('id'))
    return {'success': True, 'item': item}

@router.post('/monitoring/wan-link-groups')
def create_monitoring_wan_link_group(payload: WanLinkGroupPayload, request: Request, user=require_role('Operator')):
    return _save_wan_link_group(payload, request, user, 'create')

@router.patch('/monitoring/wan-link-groups/{group_id}')
def update_monitoring_wan_link_group(group_id: str, payload: WanLinkGroupPayload, request: Request, user=require_role('Operator')):
    return _save_wan_link_group(payload, request, user, 'update', group_id=group_id)
# WAN Logical Services
def _wan_service_site_intersection(left: tuple[str, ...] | None, right: tuple[str, ...] | None) -> tuple[str, ...] | None:
    return right if left is None else (left if right is None else tuple(sorted(set(left) & set(right))))
def _wan_service_authorization_context(user: dict, action: str = 'view') -> dict[str, Any]:
    tid, dscopes, wscope = _wan_authorized_device_scope_context(user, action)
    sids = wscope.site_ids
    if action != 'view':
        vtid, vdscopes, vwscope = _wan_authorized_device_scope_context(user, 'view')
        tenants = {str(v).strip() for v in (tid, vtid) if v}
        if len(tenants) > 1: raise HTTPException(status_code=403, detail={'code': 'WAN_SERVICE_SCOPE_MISMATCH', 'message': 'WAN service and read authorization scopes do not agree'})
        tid, sids, dscopes = next(iter(tenants), _wan_tenant_filter(user) or ''), _wan_service_site_intersection(wscope.site_ids, vwscope.site_ids), tuple(dict.fromkeys((*dscopes, *vdscopes)))
        wscope = RackScope(tenant_id=tid or None, site_ids=sids, device_group_ids=wscope.device_group_ids)
    return {'tenant_id': str(tid or _wan_tenant_filter(user) or ''), 'site_ids': sids, 'device_scopes': tuple(dscopes), 'wan_scope': wscope}
def _wan_service_kwargs(context: dict[str, Any], *, tenant_id: str | None = None) -> dict[str, Any]:
    return {'tenant_id': str(tenant_id if tenant_id is not None else context['tenant_id']), 'site_ids': context['site_ids']}
def _wan_service_endpoint_visible(endpoint: dict[str, Any], *, service_tenant: str, context: dict[str, Any]) -> bool:
    sid = str(endpoint.get('site_id') or '').strip()
    if not sid or (context['site_ids'] is not None and sid not in context['site_ids']): return False
    did, iid = str(endpoint.get('device_id') or '').strip(), str(endpoint.get('interface_id') or '').strip()
    is_managed = bool(did or iid or endpoint.get('if_index') not in (None, '')) or str(endpoint.get('endpoint_type') or '').strip().lower() == 'managed'
    cache = context.setdefault('_device_visibility_cache', {})
    if is_managed:
        if not did or not iid: return False
        if (ck := (service_tenant, did, sid)) not in cache:
            from services.wan_circuit_service import list_wan_link_options_scoped
            opts = list_wan_link_options_scoped(tenant_id=service_tenant, site_ids=context['site_ids'], device_scopes=context['device_scopes'], mode='devices', device_id=did, page=1, page_size=1)
            cache[ck] = any(str(i.get('id') or '') == did and str(i.get('site_id') or '').strip() == sid for i in opts.get('devices', []))
        return bool(cache[ck])
    if (ck := (service_tenant, '', sid)) not in cache:
        cache[ck] = _wan_endpoint_visible_to_scope({**endpoint, 'endpoint_type': 'unmanaged'}, tenant_id=service_tenant, device_scopes=context['device_scopes'], wan_scope=context['wan_scope'])
    return bool(cache[ck])
def _wan_service_circuit_visible(circuit_id: str, *, service_tenant: str, user: dict, context: dict[str, Any]) -> bool:
    cache, ck = context.setdefault('_circuit_visibility_cache', {}), (service_tenant, circuit_id)
    if ck in cache: return bool(cache[ck])
    from services.wan_circuit_service import get_wan_circuit
    circuit = get_wan_circuit(circuit_id, tenant_id=service_tenant or None)
    if not circuit: cache[ck] = False; return False
    try: _enforce_wan_link_scope(user, circuit, 'view')
    except HTTPException as exc:
        if exc.status_code == 404: cache[ck] = False; return False
        raise
    csite = str(circuit.get('site_id') or '').strip()
    if str(circuit.get('tenant_id') or 'tenant-default') != service_tenant or not csite or (context['site_ids'] is not None and csite not in context['site_ids']):
        cache[ck] = False; return False
    eps = circuit.get('endpoints')
    if not isinstance(eps, list) or not eps:
        if not (ldid := str(circuit.get('device_id') or '').strip()): cache[ck] = False; return False
        eps = [{'endpoint_type': 'managed', 'site_id': csite, 'device_id': ldid, 'interface_id': str(circuit.get('interface_id') or '').strip(), 'if_index': circuit.get('if_index')}]
    cache[ck] = all(_wan_service_endpoint_visible(ep, service_tenant=service_tenant, context=context) for ep in eps)
    return bool(cache[ck])
def _wan_service_payload_resources_visible(payload: dict[str, Any], *, service_tenant: str, user: dict, context: dict[str, Any]) -> bool:
    eps, mems = payload.get('endpoints'), payload.get('members')
    if not isinstance(eps, list) or not 2 <= len(eps) <= 100 or not isinstance(mems, list): return False
    keys = [str(e.get('endpoint_key') or '').strip() for e in eps]
    return all(keys) and len(set(keys)) == len(keys) and all(_wan_service_endpoint_visible(ep, service_tenant=service_tenant, context=context) for ep in eps) and all((cid := str(m.get('circuit_id') or '').strip()) and _wan_service_circuit_visible(cid, service_tenant=service_tenant, user=user, context=context) for m in mems)
def _wan_service_detail_visible(item: dict[str, Any], *, user: dict, context: dict[str, Any]) -> bool:
    st = str(item.get('tenant_id') or 'tenant-default')
    return (not context['tenant_id'] or st == context['tenant_id']) and _wan_service_payload_resources_visible(item, service_tenant=st, user=user, context=context)
def _wan_service_get_visible_detail(service_id: str, *, user: dict, context: dict[str, Any]) -> dict[str, Any]:
    from services.wan_service_service import get_wan_service
    item = get_wan_service(service_id, **_wan_service_kwargs(context))
    if not item or not _wan_service_detail_visible(item, user=user, context=context):
        raise HTTPException(status_code=404, detail={'code': 'WAN_SERVICE_NOT_FOUND', 'message': 'WAN service not found'})
    return item
def _wan_service_all_list_items(list_function, *, context: dict[str, Any], **filters) -> list[dict[str, Any]]:
    first = list_function(page=1, page_size=100, **filters, **_wan_service_kwargs(context))
    items = list(first.get('items') or [])
    try: pages = max(1, int(first.get('pages') or 1))
    except (TypeError, ValueError, OverflowError): pages = 1
    for p in range(2, pages + 1): items.extend(list_function(page=p, page_size=100, **filters, **_wan_service_kwargs(context)).get('items') or [])
    return items
def _wan_service_authorized_list(list_function, detail_function, *, user: dict, context: dict[str, Any], **filters) -> list[dict[str, Any]]:
    return [s for s in _wan_service_all_list_items(list_function, context=context, **filters) if (sid := str(s.get('id') or '').strip()) and (detail := detail_function(sid, tenant_id=str(s.get('tenant_id') or context['tenant_id']), site_ids=context['site_ids'])) and _wan_service_detail_visible(detail, user=user, context=context)]
def _wan_service_overview_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    cnts = {'total_services': len(items), 'active_services': 0, 'inactive_services': 0, 'retired_services': 0, 'path_healthy_services': 0, 'path_degraded_services': 0, 'path_unhealthy_services': 0, 'path_unknown_services': 0}
    for i in items:
        if (lc := str(i.get('status') or 'active')) in {'active', 'inactive', 'retired'}: cnts[f'{lc}_services'] += 1
        pk = f"path_{str(i.get('service_path_status') or 'unknown')}_services"
        cnts[pk if pk in cnts else 'path_unknown_services'] += 1
    return cnts
def _wan_service_raise_error(exc: Exception) -> None:
    from services.wan_service_service import WanServiceScopeError, WanServiceVersionConflictError
    if isinstance(exc, WanServiceScopeError): raise HTTPException(status_code=404, detail={'code': 'WAN_SERVICE_NOT_FOUND', 'message': 'WAN service not found in the authorized scope'}) from exc
    if isinstance(exc, WanServiceVersionConflictError): raise HTTPException(status_code=409, detail={'code': 'WAN_SERVICE_VERSION_CONFLICT', 'message': 'WAN service changed since it was loaded'}) from exc
    if isinstance(exc, ValueError): raise HTTPException(status_code=422, detail={'code': 'INVALID_WAN_SERVICE', 'message': str(exc)}) from exc
    if 'unique' in str(exc).lower() or 'duplicate key' in str(exc).lower(): raise HTTPException(status_code=409, detail={'code': 'WAN_SERVICE_EXISTS', 'message': 'A service with this code already exists in the tenant'}) from exc
    raise exc

@router.get('/monitoring/wan-services/overview')
def get_monitoring_wan_service_overview(user=require_role('Viewer')):
    from services.wan_service_service import get_wan_service, list_wan_services
    return _wan_service_overview_counts(_wan_service_authorized_list(list_wan_services, get_wan_service, user=user, context=_wan_service_authorization_context(user, 'view')))

@router.get('/monitoring/wan-services')
def get_monitoring_wan_services(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), keyword: str = Query(default='', max_length=160), service_type: WanLogicalServiceTypeValue | Literal[''] | None = Query(default=None), status: WanLogicalServiceStatusValue | Literal[''] | None = Query(default=None), user=require_role('Viewer')):
    from services.wan_service_service import get_wan_service, list_wan_services
    items = _wan_service_authorized_list(list_wan_services, get_wan_service, user=user, context=_wan_service_authorization_context(user, 'view'), keyword=keyword, service_type=service_type or '', status=status or '')
    return _paginate(items, page, page_size, summary=_wan_service_overview_counts(items))

@router.get('/monitoring/wan-services/{service_id}/sla')
def get_monitoring_wan_service_sla(service_id: str, hours: int = Query(default=24, ge=1, le=8760), path_scope: Literal['', 'ce_pe', 'ce_ce', 'end_to_end'] = Query(default=''), user=require_role('Viewer')):
    from services.wan_service_service import get_wan_service_sla
    ctx = _wan_service_authorization_context(user, 'view')
    item = _wan_service_get_visible_detail(service_id, user=user, context=ctx)
    try: res = get_wan_service_sla(service_id, hours=hours, path_scope=path_scope, **_wan_service_kwargs(ctx, tenant_id=str(item.get('tenant_id') or ctx['tenant_id'])))
    except ValueError as exc: _wan_service_raise_error(exc)
    res = _require_found(res, 'WAN_SERVICE_NOT_FOUND', 'WAN service not found')
    samples = []
    for s in res.get('samples') or []:
        if not isinstance(s, dict): continue
        ps = dict(s)
        st, rsn = ps.pop('effective_status', ps.pop('status', 'unknown')), ps.pop('effective_reason', ps.pop('reason', 'insufficient_data'))
        ps.pop('status', None); ps.pop('reason', None)
        ps['path_status'], ps['path_reason'] = st or 'unknown', rsn or 'insufficient_data'
        samples.append(ps)
    return {**{k: res[k] for k in ('service_id', 'configuration_version', 'path_scope', 'last_observed_at', 'evidence_count', 'window_hours') if k in res}, 'sla_status': 'insufficient_data', 'sla_reason': 'policy_and_coverage_unavailable', 'latest_path_status': res.get('latest_path_status', res.get('status', 'unknown')) or 'unknown', 'latest_path_reason': res.get('latest_path_reason', res.get('reason', 'insufficient_data')) or 'insufficient_data', 'samples': samples}

@router.get('/monitoring/wan-services/{service_id}/correlations')
def get_monitoring_wan_service_correlations(service_id: str, page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    from services.wan_circuit_service import get_wan_circuit
    from services.wan_p2_service import list_wan_correlation_events
    ctx = _wan_service_authorization_context(user, 'view')
    item = _wan_service_get_visible_detail(service_id, user=user, context=ctx)
    st, ev_by_id = str(item.get('tenant_id') or ctx['tenant_id']), {}
    assoc = {'service_id': service_id, 'association_type': 'service_member', 'association_label': '成员线路关联事件', 'service_health_evidence': False}
    for mem in item.get('members') or []:
        cid = str(mem.get('circuit_id') or '').strip()
        circuit = get_wan_circuit(cid, tenant_id=st or None) if cid else None
        if not circuit or not _wan_service_circuit_visible(cid, service_tenant=st, user=user, context=ctx): continue
        for ev in _wan_service_all_list_items(list_wan_correlation_events, context={**ctx, 'tenant_id': st}, site_id=str(circuit.get('site_id') or '').strip()):
            if str(ev.get('correlation_group') or '') == f'link:{cid}' and (eid := str(ev.get('id') or '')):
                ev_by_id[eid] = {**ev, 'resource_type': 'wan_link', 'resource_id': cid, **assoc}
    return _paginate(sorted(ev_by_id.values(), key=lambda e: (str(e.get('starts_at') or ''), str(e.get('id') or '')), reverse=True), page, page_size, resource_type='wan_service', resource_id=service_id, **assoc)

@router.get('/monitoring/wan-services/{service_id}')
def get_monitoring_wan_service(service_id: str, user=require_role('Viewer')):
    return {'item': _wan_service_get_visible_detail(service_id, user=user, context=_wan_service_authorization_context(user, 'view'))}

@router.post('/monitoring/wan-services')
def create_monitoring_wan_service(payload: WanServiceCreatePayload, request: Request, user=require_role('Operator')):
    from services.wan_service_service import upsert_wan_service
    ctx = _wan_service_authorization_context(user, 'create')
    tid, data = str(ctx['tenant_id'] or _wan_tenant_filter(user) or 'tenant-default'), payload.model_dump(exclude_none=True)
    if not _wan_service_payload_resources_visible(data, service_tenant=tid, user=user, context=ctx):
        raise HTTPException(status_code=404, detail={'code': 'WAN_SERVICE_SCOPE_DENIED', 'message': 'A service endpoint or member circuit is outside the authorized scope'})
    try: item = upsert_wan_service(data, tenant_id=tid, site_ids=ctx['site_ids'], actor_id=_wan_actor_id(user))
    except Exception as exc: _wan_service_raise_error(exc)
    return _wan_service_post_save(item, user, ctx, request, event_type='WAN_SERVICE_CREATE', summary=f'Created WAN logical service {item.get("id")}', service_id=item.get('id'))

@router.patch('/monitoring/wan-services/{service_id}')
def update_monitoring_wan_service(service_id: str, payload: WanServiceUpdatePayload, request: Request, user=require_role('Operator')):
    from services.wan_service_service import upsert_wan_service
    ctx = _wan_service_authorization_context(user, 'update')
    curr = _wan_service_get_visible_detail(service_id, user=user, context=ctx)
    etid, data = str(curr.get('tenant_id') or ctx['tenant_id'] or 'tenant-default'), payload.model_dump(exclude_unset=True, exclude_none=True, exclude={'expected_version'})
    if not data: raise HTTPException(status_code=422, detail={'code': 'INVALID_WAN_SERVICE', 'message': 'At least one service field must be updated'})
    for k in ('endpoints', 'members'): data[k] = [v.model_dump(exclude_none=True) if hasattr(v, 'model_dump') else v for v in data.get(k, curr.get(k))]
    if not _wan_service_payload_resources_visible(data, service_tenant=etid, user=user, context=ctx):
        raise HTTPException(status_code=404, detail={'code': 'WAN_SERVICE_SCOPE_DENIED', 'message': 'A service endpoint or member circuit is outside the authorized scope'})
    try: item = upsert_wan_service(data, service_id=service_id, tenant_id=etid, site_ids=ctx['site_ids'], actor_id=_wan_actor_id(user), expected_version=payload.expected_version)
    except Exception as exc: _wan_service_raise_error(exc)
    return _wan_service_post_save(item, user, ctx, request, event_type='WAN_SERVICE_UPDATE', summary=f'Updated WAN logical service {service_id}', service_id=service_id, details={'configuration_version': item.get('configuration_version')})
