import heapq
import json
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any
from database import fetch_interface_data_for_devices, get_db_connection
from database.core import execute_values_batch
from services.collection_status_service import COLLECTOR_STALE_SECONDS, _effective_status
from services.rack_scope_service import RackScope, device_scope_predicate
DEVICE_HEALTH_RETENTION_DAYS = 30
_SERVER_PLATFORMS = {'linux', 'ubuntu', 'centos', 'debian', 'redhat'}
DEVICE_HEALTH_SELECT = (
    "d.id, d.asset_id, d.sn, "
    "COALESCE(NULLIF(d.hostname, ''), NULLIF(pa.hostname, ''), '') AS hostname, "
    "pa.serial_number AS serial_number, d.ip_address, d.platform, d.status, d.compliance, d.role, "
    "COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site, "
    "d.cpu_usage, d.memory_usage, d.temp, d.fan_status, d.psu_status, d.device_category"
)
HEALTH_STATUS_RANK = {'critical': 0, 'warning': 1, 'unknown': 2, 'healthy': 3}
_COLLECTION_SUCCESS_STATUSES = {'success', 'no_neighbors'}
_EXPECTED_COLLECTORS = ('reachability', 'snmp_metrics', 'snmp_interfaces')

def _health_scope_sql(
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
    *,
    site_alias: str = 's',
    device_alias: str = 'd',
) -> tuple[list[str], list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    pred, p_vals = device_scope_predicate(
        RackScope(
            tenant_id=tenant_id,
            site_ids=tuple(site_ids) if site_ids is not None else None,
            device_group_ids=tuple(device_group_ids) if device_group_ids is not None else None,
        ),
        device_alias=device_alias,
    )
    if pred:
        clauses.append(pred)
        params.extend(str(v) for v in p_vals)
    if tenant_id:
        clauses.append(f'{site_alias}.tenant_id = ?')
        params.append(str(tenant_id))
    return clauses, params

def _table_has_column(conn, table: str, column: str) -> bool:
    try:
        row = conn.execute(
            'SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ? AND column_name = ? LIMIT 1',
            (table, column),
        ).fetchone()
        return bool(row)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False

def normalize_hardware_status(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    norm = str(value).strip().casefold()
    if norm in {'1', 'true', 'ok', 'normal', 'redundant', 'single', 'up', 'running', 'ready'}:
        return True
    if norm in {'0', 'false', 'fail', 'failed', 'warning', 'error', 'down', 'offline', 'alarm'}:
        return False
    return None

def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

def _parse_json_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []
    except Exception:
        return []

def _parse_json_strings(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, '')]
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return [str(item) for item in parsed if item not in (None, '')] if isinstance(parsed, list) else []
    except Exception:
        return []

def _age_seconds(value: Any, *, now_utc: datetime | None = None) -> int | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0, int(((now_utc or datetime.now(timezone.utc)) - parsed).total_seconds()))
    except (TypeError, ValueError):
        return None

def build_collection_stats_from_rows(
    device_ids: list[str], rows: Iterable[Any], *, now_utc: datetime | None = None,
    status_counts: dict[tuple[str, str], int] | None = None,
) -> dict[str, dict[str, Any]]:
    now = now_utc or datetime.now(timezone.utc)
    result = {
        did: { 'collection_status': 'unknown',  'data_confidence': 0,  'health_metrics_available': False,  'collection_failures': [],  'collection_last_success_at': None,}
        for did in device_ids
    }
    if not device_ids and status_counts is None:
        return result
    grouped: dict[str, dict[str, tuple[Any, str | None]]] = {}
    for row in rows:
        item = row if hasattr(row, 'get') else dict(row)
        collector = str(item.get('collector') or '')
        assessed = None
        if status_counts is not None:
            # The summary expires exact 'success' values only. Reuse its
            # assessment for device health without changing the caller's row.
            raw = item.get('status')
            effective_status = _effective_status(item, now)[0] if raw == 'success' else str(raw or 'unknown')
            key = (collector, effective_status)
            status_counts[key] = status_counts.get(key, 0) + 1
            if raw == 'success':
                assessed = 'healthy' if effective_status == 'success' else effective_status
        if collector in _EXPECTED_COLLECTORS:
            did = str(item.get('device_id') or '')
            if did in result:
                grouped.setdefault(did, {})[collector] = (item, assessed)
    for did, expected_items in grouped.items():
        effective: dict[str, str] = {}
        failures: list[dict[str, str]] = []
        healthy_expected = 0
        health_metrics_available = False
        latest_success_at: str | None = None
        for collector in _EXPECTED_COLLECTORS:
            pair = expected_items.get(collector)
            if not pair:
                effective[collector] = 'unknown'
                continue
            item, assessed = pair
            raw_status = str(item.get('status') or 'unknown').lower()
            if assessed is not None:
                eff = assessed
            elif raw_status in _COLLECTION_SUCCESS_STATUSES:
                age = _age_seconds(item.get('last_success_at'), now_utc=now)
                threshold = COLLECTOR_STALE_SECONDS.get(collector)
                eff = 'stale' if threshold and (age is None or age > threshold) else 'healthy'
            elif raw_status in {'failed', 'not_configured', 'stale'}:
                eff = raw_status
            else:
                eff = 'unknown'
            effective[collector] = eff
            if eff == 'healthy':
                ls = item.get('last_success_at')
                if ls and (latest_success_at is None or str(ls) > latest_success_at):
                    latest_success_at = str(ls)
                healthy_expected += 1
                if collector in {'snmp_metrics', 'snmp_interfaces'}:
                    if collector == 'snmp_interfaces' or int(item.get('coverage_supported') or 0) > 0 or int(item.get('coverage_total') or 0) > 0:
                        health_metrics_available = True
            elif eff in {'failed', 'not_configured', 'stale'}:
                failures.append({  'collector': collector,  'status': eff,  'error_code': str(item.get('error_code') or ''),  'message': str(item.get('error_message') or ''), })
        statuses = effective.values()
        has_failure = any(v in {'failed', 'not_configured'} for v in statuses)
        has_stale = 'stale' in statuses
        has_healthy = 'healthy' in statuses
        if not any(v != 'unknown' for v in statuses):
            c_status = 'unknown'
        elif (has_failure or has_stale) and has_healthy:
            c_status = 'partial_failed'
        elif has_failure:
            c_status = 'failed'
        elif has_stale:
            c_status = 'stale'
        elif healthy_expected == len(_EXPECTED_COLLECTORS):
            c_status = 'healthy'
        else:
            c_status = 'partial'
        result[did] = {
            'collection_status': c_status,
            'data_confidence': round((healthy_expected / len(_EXPECTED_COLLECTORS)) * 100),
            'health_metrics_available': health_metrics_available,
            'collection_failures': failures,
            'collection_last_success_at': latest_success_at,
        }
    return result

def _build_collection_stats(conn, device_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not device_ids:
        return {}
    try:
        rows = conn.execute(
            'SELECT device_id, collector, status, last_success_at, coverage_total, coverage_supported, error_code, error_message '
            'FROM device_collection_status WHERE device_id = ANY(?)',
            (device_ids,),
        ).fetchall()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return build_collection_stats_from_rows(device_ids, [])
    return build_collection_stats_from_rows(device_ids, rows)

def _build_open_alert_stats(conn, device_ids: list[str]) -> dict[str, dict[str, int]]:
    if not device_ids:
        return {}
    rows = conn.execute(
        '''
        SELECT device_id,
               COUNT(*) AS open_alert_count,
               COUNT(*) FILTER (WHERE LOWER(COALESCE(severity, '')) = 'critical') AS critical_open_alerts,
               COUNT(*) FILTER (WHERE LOWER(COALESCE(severity, '')) = 'major') AS major_open_alerts,
               COUNT(*) FILTER (WHERE LOWER(COALESCE(severity, '')) NOT IN ('critical', 'major')) AS warning_open_alerts
        FROM alert_events
        WHERE resolved_at IS NULL AND COALESCE(workflow_status, 'open') != 'suppressed' AND device_id = ANY(?)
        GROUP BY device_id
        ''',
        (device_ids,),
    ).fetchall()
    return {
        str(r['device_id']): {
            'open_alert_count': int(r['open_alert_count'] or 0),
            'critical_open_alerts': int(r['critical_open_alerts'] or 0),
            'major_open_alerts': int(r['major_open_alerts'] or 0),
            'warning_open_alerts': int(r['warning_open_alerts'] or 0),
        }
        for r in rows if r['device_id']
    }

def evaluate_device_health( device: dict[str, Any],  alert_stats: dict[str, int] | None = None,  collection_data: dict[str, Any] | None = None,) -> dict[str, Any]:
    alert_stats = alert_stats or {}
    collection_data = collection_data or {}
    platform = str(device.get('platform') or '').lower()
    category = str(device.get('device_category') or '').lower()
    is_server = platform in _SERVER_PLATFORMS or 'server' in category
    status = str(device.get('status') or 'unknown').lower()
    availability_status = status if status in {'online', 'offline'} else 'unknown'
    collection_status = str(collection_data.get('collection_status') or 'unknown')
    data_confidence = max(0, min(100, int(collection_data.get('data_confidence') or 0)))
    health_metrics_available = bool(collection_data.get('health_metrics_available'))
    compliance = str(device.get('compliance') or 'unknown').lower()
    fan_raw, psu_raw = device.get('fan_status'), device.get('psu_status')
    fan_status = str(fan_raw).lower() if fan_raw is not None else ''
    psu_status = str(psu_raw).lower() if psu_raw is not None else ''
    reasons: list[tuple[str, str, int]] = []
    score = 100
    forced_status: str | None = None
    def penalize(message: str, severity: str, points: int) -> None:
        nonlocal score, forced_status
        score = max(0, score - points)
        reasons.append((severity, message, points))
        if severity == 'critical':
            forced_status = 'critical'
        elif severity == 'warning' and forced_status != 'critical':
            forced_status = 'warning'
    if health_metrics_available:
        cpu_usage = _as_float(device.get('cpu_usage'), 0.0)
        memory_usage = _as_float(device.get('memory_usage'), 0.0)
        temp = _as_float(device.get('temp'), 0.0)
        if not is_server:
            if fan_raw is False or fan_status in {'false', '0', 'fail', 'failed', 'error', 'down'}:
                penalize('Fan status indicates a hardware failure', 'critical', 35)
            if psu_raw is False or psu_status in {'false', '0', 'fail', 'failed', 'error', 'down'}:
                penalize('Power supply status indicates a failure', 'critical', 35)
            elif psu_status == 'single':
                penalize('Power supply lost redundancy', 'warning', 12)
        if cpu_usage >= 90:
            penalize(f'CPU usage is {cpu_usage:.0f}%', 'critical', 25)
        elif cpu_usage >= 80:
            penalize(f'CPU usage is elevated at {cpu_usage:.0f}%', 'warning', 14)
        if memory_usage >= 90:
            penalize(f'Memory usage is {memory_usage:.0f}%', 'critical', 25)
        elif memory_usage >= 80:
            penalize(f'Memory usage is elevated at {memory_usage:.0f}%', 'warning', 14)
        if not is_server:
            if temp >= 75:
                penalize(f'Temperature is high at {temp:.0f}C', 'critical', 20)
            elif temp >= 60:
                penalize(f'Temperature is elevated at {temp:.0f}C', 'warning', 10)
    summary_map = device.get('_interface_summary')
    if isinstance(summary_map, dict):
        has_interfaces = (not is_server) and int(summary_map.get('count') or 0) > 0
        down_interfaces = 0 if is_server else int(summary_map.get('down') or 0)
        flapping_interfaces = 0 if is_server else int(summary_map.get('flapping') or 0)
        high_util_interfaces = 0 if is_server else int(summary_map.get('high_util') or 0)
        error_interfaces = 0 if is_server else int(summary_map.get('error') or 0)
    else:
        interfaces = _parse_json_list(device.get('interface_data')) if not is_server else []
        has_interfaces = bool(interfaces)
        down_interfaces = flapping_interfaces = high_util_interfaces = error_interfaces = 0
        for intf in interfaces:
            if str(intf.get('status') or '').lower() == 'down':
                down_interfaces += 1
            if bool(intf.get('flapping')):
                flapping_interfaces += 1
            if max(_as_float(intf.get('bw_in_pct')), _as_float(intf.get('bw_out_pct'))) >= 85:
                high_util_interfaces += 1
            if intf.get('counter_quality') != 'suspicious_uniform' and (
                _as_float(intf.get('in_errors')) + _as_float(intf.get('out_errors'))
                + _as_float(intf.get('in_discards')) + _as_float(intf.get('out_discards'))
            ) > 0:
                error_interfaces += 1
    if flapping_interfaces > 0:
        penalize(f'{flapping_interfaces} interface(s) are flapping', 'warning', min(18, 6 + flapping_interfaces * 3))
    if high_util_interfaces > 0:
        penalize(f'{high_util_interfaces} interface(s) exceed 85% utilization', 'warning', min(15, 4 + high_util_interfaces * 2))
    if error_interfaces > 0:
        penalize(f'{error_interfaces} interface(s) report errors or discards', 'warning', min(16, 4 + error_interfaces * 2))
    critical_open = int(alert_stats.get('critical_open_alerts') or 0)
    major_open = int(alert_stats.get('major_open_alerts') or 0)
    warning_open = int(alert_stats.get('warning_open_alerts') or 0)
    open_alert_count = int(alert_stats.get('open_alert_count') or 0)
    if critical_open > 0:
        penalize(f'{critical_open} critical alert(s) are still open', 'critical', min(36, 18 + critical_open * 6))
    if major_open > 0:
        penalize(f'{major_open} major alert(s) are still open', 'warning', min(22, 8 + major_open * 4))
    if warning_open > 0:
        penalize(f'{warning_open} minor alert(s) remain active', 'warning', min(10, 3 + warning_open))
    if compliance == 'non-compliant' and (health_metrics_available or has_interfaces):
        penalize('设备合规检查未通过', 'warning', 12)
    health_evaluable = health_metrics_available or has_interfaces or open_alert_count > 0
    if not health_evaluable:
        health_status, health_score = 'unknown', None
        ordered_reasons = ([f'Collector status is {collection_status}'] if collection_status in {'failed', 'stale', 'partial_failed'} else []) + [
            'No recent telemetry is available for health evaluation'
        ]
        ordered_findings = [{'severity': 'info', 'message': msg} for msg in ordered_reasons]
        summary = ordered_reasons[0]
    else:
        health_status = 'critical' if (forced_status == 'critical' or score < 50) else 'warning' if (forced_status == 'warning' or score < 85) else 'healthy'
        ranked = sorted(reasons, key=lambda item: (0 if item[0] == 'critical' else 1, -item[2], item[1]))
        ordered_reasons = [msg for _sev, msg, _pts in ranked]
        ordered_findings = [{'severity': sev, 'message': msg} for sev, msg, _pts in ranked]
        summary = ordered_reasons[0] if ordered_reasons else 'No active health issues detected'
        health_score = max(0, min(100, int(round(score))))
    if not data_confidence and health_evaluable:
        data_confidence = 50 if open_alert_count > 0 else 25
    return {
        'availability_status': availability_status,
        'collection_status': collection_status,
        'collection_last_success_at': collection_data.get('collection_last_success_at'),
        'collection_failures': collection_data.get('collection_failures') or [],
        'data_confidence': data_confidence,
        'health_metrics_available': health_metrics_available,
        'health_score_available': health_evaluable,
        'health_status': health_status,
        'health_score': health_score,
        'health_summary': summary,
        'health_reasons': ordered_reasons,
        'health_findings': ordered_findings,
        'open_alert_count': open_alert_count,
        'critical_open_alerts': critical_open,
        'major_open_alerts': major_open,
        'warning_open_alerts': warning_open,
        'interface_down_count': down_interfaces,
        'interface_flap_count': flapping_interfaces,
        'high_util_interface_count': high_util_interfaces,
        'interface_error_count': error_interfaces,
    }

def annotate_devices_with_health(
    conn,
    devices: list[dict[str, Any]],
    *,
    alert_stats_map: dict[str, dict[str, int]] | None = None,
    collection_stats_map: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for dev in devices:
        item = dict(dev)
        for key in ('fan_status', 'psu_status'):
            if key in item:
                item[key] = normalize_hardware_status(item.get(key))
        normalized.append(item)
    device_ids = [str(d.get('id') or '') for d in normalized if d.get('id')]
    alerts = alert_stats_map if alert_stats_map is not None else _build_open_alert_stats(conn, device_ids)
    collections = collection_stats_map if collection_stats_map is not None else _build_collection_stats(conn, device_ids)
    return [ {**d, **evaluate_device_health(d, alerts.get(str(d.get('id') or ''), {}), collections.get(str(d.get('id') or ''), {}))}  for d in normalized]

def summarize_monitoring_devices(conn, devices, rows, *, has_alerts: bool):
    """Annotate the overview's private rows in place, retaining per-device evidence."""
    ids = [d['id'] for d in devices]
    counts = {}
    collections = build_collection_stats_from_rows(ids, rows, status_counts=counts)
    alerts = _build_open_alert_stats(conn, ids) if has_alerts else {}
    # Identical sensor inputs without alerts or interfaces have identical scores.
    # Limit reuse to this snapshot and keep failure messages and timestamps separate.
    scores = {}
    for d in devices:
        d['fan_status'] = normalize_hardware_status(d['fan_status'])
        d['psu_status'] = normalize_hardware_status(d['psu_status'])
        collection = collections.pop(d['id'])
        alert = alerts.get(d['id'])
        if d['interface_data'] or alert:
            d.update(evaluate_device_health(d, alert, collection))
            continue
        key = (d['status'], d['platform'], d['device_category'], d['compliance'],
               d['cpu_usage'], d['memory_usage'], d['temp'], d['fan_status'], d['psu_status'],
               collection['collection_status'], collection['data_confidence'], collection['health_metrics_available'])
        score = scores.get(key)
        if score is None:
            score = evaluate_device_health(d, None, collection)
            if len(scores) < 512:
                scores[key] = score
        d.update(score)
        d['collection_last_success_at'] = collection['collection_last_success_at']
        d['collection_failures'] = collection['collection_failures']
    return build_health_overview(devices), counts


def build_health_overview(devices: list[dict[str, Any]], top_n: int = 8) -> dict[str, Any]:
    counts = {'healthy': 0, 'warning': 0, 'critical': 0, 'unknown': 0}
    scores: list[float] = []
    confidence_values: list[int] = []
    availability_counts = {'online': 0, 'offline': 0, 'unknown': 0}
    collection_counts: dict[str, int] = {}
    health_evaluable_count = 0
    latest_ts: str | None = None
    for dev in devices:
        hs = str(dev.get('health_status') or 'unknown')
        counts[hs] = counts.get(hs, 0) + 1
        sc = dev.get('health_score')
        if dev.get('health_score_available', sc is not None) and sc is not None:
            scores.append(float(sc))
            health_evaluable_count += 1
        av = str(dev.get('availability_status') or 'unknown')
        availability_counts[av] = availability_counts.get(av, 0) + 1
        cs = str(dev.get('collection_status') or 'unknown')
        collection_counts[cs] = collection_counts.get(cs, 0) + 1
        ls = dev.get('collection_last_success_at')
        if ls and (latest_ts is None or str(ls) > latest_ts):
            latest_ts = str(ls)
        confidence_values.append(max(0, min(100, int(dev.get('data_confidence') or 0))))
    def impact_priority(dev: dict[str, Any]) -> tuple[int, int]:
        role = str(dev.get('role') or '').lower()
        rw = 5 if any(t in role for t in ('core', 'aggregation', 'firewall', 'router', 'load_balancer', '出口')) else 3 if any(t in role for t in ('distribution', 'gateway', 'border')) else 1
        aw = int(dev.get('critical_open_alerts') or 0) * 5 + int(dev.get('major_open_alerts') or 0) * 3 + int(dev.get('warning_open_alerts') or 0)
        return rw * 20 + aw * 10 + int(dev.get('open_alert_count') or 0), rw
    risky = heapq.nsmallest(
        top_n if top_n >= 0 else max(0, len(devices) + top_n), devices,
        key=lambda d: (
            HEALTH_STATUS_RANK.get(str(d.get('health_status') or 'unknown'), 99),
            -impact_priority(d)[0],
            int(d.get('health_score')) if d.get('health_score') is not None else 101,
            str(d.get('hostname') or ''),
        ),
    )
    top_risky = []
    for d in risky:
        prio, rw = impact_priority(d)
        top_risky.append({
            **{k: d.get(k) for k in (
                'id', 'hostname', 'ip_address', 'platform', 'role', 'site', 'status',
                'availability_status', 'collection_status', 'collection_last_success_at',
                'data_confidence', 'health_score_available', 'health_status', 'health_score',
                'health_summary', 'open_alert_count', 'critical_open_alerts',
                'major_open_alerts', 'warning_open_alerts',
            )},
            'collection_failures': d.get('collection_failures') or [],
            'impact_priority': prio,
            'impact_role_weight': rw,
            'health_reasons': d.get('health_reasons') or [],
        })
    return {
        'total_devices': len(devices),
        'average_score': round(sum(scores) / len(scores), 1) if scores else None,
        **counts,
        'top_risky_devices': top_risky,
        'health_evaluable_count': health_evaluable_count,
        'health_score_available': bool(scores),
        'availability': availability_counts,
        'online_devices': availability_counts.get('online', 0),
        'offline_devices': availability_counts.get('offline', 0),
        'unknown_availability_devices': availability_counts.get('unknown', 0),
        'collection': collection_counts,
        'collection_anomaly_devices': sum(collection_counts.get(k, 0) for k in ('failed', 'stale', 'partial_failed')),
        'last_collection_at': latest_ts,
        'data_confidence_avg': round(sum(confidence_values) / len(confidence_values), 1) if confidence_values else None,
    }

def load_devices_for_health(
    conn,
    device_id: str | None = None,
    *,
    rack_id: str | None = None,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
) -> list[dict[str, Any]]:
    conditions, params = _health_scope_sql(tenant_id, site_ids, device_group_ids)
    if device_id:
        conditions.append('d.id = ?')
        params.append(device_id)
    elif rack_id:
        conditions.append('rd.rack_id = ?')
        params.append(rack_id)
    rack_join = 'JOIN rack_devices rd ON rd.asset_id = d.asset_id ' if rack_id else ''
    joins = (
        f"FROM devices d {rack_join}"
        "LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
        "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))"
    )
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ''
    res = [dict(r) for r in conn.execute(f'SELECT {DEVICE_HEALTH_SELECT} {joins} {where} ORDER BY d.hostname ASC', tuple(params)).fetchall()]
    intf_map = fetch_interface_data_for_devices(conn, [str(i['id']) for i in res if i.get('id')])
    for item in res:
        item['interface_data'] = intf_map.get(str(item.get('id') or ''), [])
    return res

def record_device_health_snapshot(
    *,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        devices = annotate_devices_with_health( conn,  load_devices_for_health(conn, tenant_id=tenant_id, site_ids=site_ids, device_group_ids=device_group_ids),)
        ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        if devices:
            execute_values_batch(
                conn,
                '''
                INSERT INTO device_health_samples (
                    ts, device_id, hostname, status, health_status, health_score,
                    open_alert_count, critical_open_alerts, major_open_alerts, warning_open_alerts,
                    interface_down_count, interface_flap_count, high_util_interface_count,
                    interface_error_count, health_summary, health_reasons_json,
                    health_score_available, availability_status, collection_status, data_confidence
                ) VALUES %s
                ON CONFLICT (ts, device_id) DO UPDATE SET
                  hostname=excluded.hostname, status=excluded.status, health_status=excluded.health_status,
                  health_score=excluded.health_score, open_alert_count=excluded.open_alert_count,
                  critical_open_alerts=excluded.critical_open_alerts, major_open_alerts=excluded.major_open_alerts,
                  warning_open_alerts=excluded.warning_open_alerts, interface_down_count=excluded.interface_down_count,
                  interface_flap_count=excluded.interface_flap_count, high_util_interface_count=excluded.high_util_interface_count,
                  interface_error_count=excluded.interface_error_count, health_summary=excluded.health_summary,
                  health_reasons_json=excluded.health_reasons_json, health_score_available=excluded.health_score_available,
                  availability_status=excluded.availability_status, collection_status=excluded.collection_status,
                  data_confidence=excluded.data_confidence
                ''',
                [(
                    ts, str(d.get('id') or ''), d.get('hostname'), d.get('status'), d.get('health_status'),
                    int(d.get('health_score') or 0), int(d.get('open_alert_count') or 0),
                    int(d.get('critical_open_alerts') or 0), int(d.get('major_open_alerts') or 0),
                    int(d.get('warning_open_alerts') or 0), int(d.get('interface_down_count') or 0),
                    int(d.get('interface_flap_count') or 0), int(d.get('high_util_interface_count') or 0),
                    int(d.get('interface_error_count') or 0), d.get('health_summary') or '',
                    json.dumps(d.get('health_reasons') or [], ensure_ascii=False),
                    1 if d.get('health_score_available') else 0, d.get('availability_status') or 'unknown',
                    d.get('collection_status') or 'unknown', int(d.get('data_confidence') or 0),
                ) for d in devices],
            )
        cutoff = (datetime.now(timezone.utc) - timedelta(days=DEVICE_HEALTH_RETENTION_DAYS)).replace(microsecond=0).isoformat()
        conn.execute('DELETE FROM device_health_samples WHERE ts < ?', (cutoff,))
        conn.commit()
        return {'ts': ts, 'sample_count': len(devices)}
    finally:
        conn.close()

def fetch_device_health_history(
    conn,
    range_hours: int = 24,
    *,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=max(1, range_hours))).replace(microsecond=0).isoformat()
    h_clauses, h_params = _health_scope_sql(tenant_id, site_ids, device_group_ids, device_alias='hd')
    a_clauses, a_params = _health_scope_sql(tenant_id, site_ids, device_group_ids, device_alias='ad')
    h_where = ' AND ' + ' AND '.join(h_clauses) if h_clauses else ''
    a_where = ' AND ' + ' AND '.join(a_clauses) if a_clauses else ''
    agg_cols = (
        "ROUND(AVG(CASE WHEN {p}health_score_available = 1 THEN {p}health_score END), 1) AS average_score, "
        "COUNT(*) AS total_devices, "
        "COUNT(*) FILTER (WHERE {p}health_status = 'healthy') AS healthy, "
        "COUNT(*) FILTER (WHERE {p}health_status = 'warning') AS warning, "
        "COUNT(*) FILTER (WHERE {p}health_status = 'critical') AS critical, "
        "COUNT(*) FILTER (WHERE {p}health_status = 'unknown') AS unknown, "
        "COUNT(*) FILTER (WHERE {p}availability_status = 'online') AS online_devices, "
        "COUNT(*) FILTER (WHERE {p}collection_status = 'healthy') AS collection_healthy_devices, "
        "COUNT(*) FILTER (WHERE {p}collection_status IN ('failed', 'partial_failed', 'stale', 'unconfigured')) AS collection_anomaly_devices, "
        "COALESCE(SUM({p}open_alert_count), 0) AS open_alerts, "
        "COALESCE(SUM({p}critical_open_alerts), 0) AS critical_open_alerts"
    )
    if _table_has_column(conn, 'device_health_samples', 'device_id'):
        rows = conn.execute(
            f"SELECT hs.ts, {agg_cols.format(p='hs.')} "
            "FROM device_health_samples hs JOIN devices hd ON hd.id = hs.device_id "
            "LEFT JOIN physical_assets hpa ON hpa.id = hd.asset_id "
            "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(hpa.site_id, ''), NULLIF(hd.site_id, '')) "
            f"WHERE hs.ts >= ?{h_where} GROUP BY hs.ts ORDER BY hs.ts ASC",
            tuple([cutoff, *h_params]),
        ).fetchall()
    elif h_clauses:
        rows = []
    else:
        rows = conn.execute( f"SELECT ts, {agg_cols.format(p='')} FROM device_health_samples WHERE ts >= ? GROUP BY ts ORDER BY ts ASC",  (cutoff,),).fetchall()
    if _table_has_column(conn, 'alert_events', 'device_id'):
        alert_rows = conn.execute(
            "SELECT ae.created_at, ae.resolved_at FROM alert_events ae JOIN devices ad ON ad.id = ae.device_id "
            "LEFT JOIN physical_assets apa ON apa.id = ad.asset_id "
            "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(apa.site_id, ''), NULLIF(ad.site_id, '')) "
            f"WHERE (ae.created_at >= ? OR ae.resolved_at >= ?){a_where}",
            tuple([cutoff, cutoff, *a_params]),
        ).fetchall()
    elif a_clauses:
        alert_rows = []
    else:
        alert_rows = conn.execute('SELECT created_at, resolved_at FROM alert_events WHERE created_at >= ? OR resolved_at >= ?', (cutoff, cutoff)).fetchall()
    new_alerts = recovered_alerts = 0
    mttr_seconds: list[float] = []
    cutoff_dt = datetime.fromisoformat(cutoff.replace('Z', '+00:00'))
    for row in alert_rows:
        try:
            c_dt = datetime.fromisoformat(str(row['created_at']).replace('Z', '+00:00'))
        except (TypeError, ValueError):
            continue
        if c_dt.tzinfo is None:
            c_dt = c_dt.replace(tzinfo=timezone.utc)
        if c_dt >= cutoff_dt:
            new_alerts += 1
        if not row['resolved_at']:
            continue
        try:
            r_dt = datetime.fromisoformat(str(row['resolved_at']).replace('Z', '+00:00'))
        except (TypeError, ValueError):
            continue
        if r_dt.tzinfo is None:
            r_dt = r_dt.replace(tzinfo=timezone.utc)
        if r_dt >= cutoff_dt:
            recovered_alerts += 1
            if r_dt >= c_dt:
                mttr_seconds.append((r_dt - c_dt).total_seconds())
    return {
        'range_hours': range_hours,
        'sample_count': len(rows),
        'new_alerts': new_alerts,
        'recovered_alerts': recovered_alerts,
        'avg_mttr_minutes': round(sum(mttr_seconds) / len(mttr_seconds) / 60, 1) if mttr_seconds else None,
        'series': [
            {
                **dict(r),
                'online_rate': round((int(r['online_devices'] or 0) / int(r['total_devices'] or 1)) * 100, 1),
                'collection_success_rate': round((int(r['collection_healthy_devices'] or 0) / int(r['total_devices'] or 1)) * 100, 1),
            }
            for r in rows
        ],
    }

def fetch_device_health_trend(
    conn,
    device_id: str,
    range_hours: int = 24,
    *,
    tenant_id: str | None = None,
    site_ids: tuple[str, ...] | list[str] | None = None,
    device_group_ids: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    s_clauses, s_params = _health_scope_sql(tenant_id, site_ids, device_group_ids)
    s_where = ' AND ' + ' AND '.join(s_clauses) if s_clauses else ''
    device_row = conn.execute(
        "SELECT d.id, d.asset_id, d.sn, COALESCE(NULLIF(d.hostname, ''), NULLIF(pa.hostname, ''), '') AS hostname, "
        "pa.serial_number AS serial_number, d.ip_address, d.platform, d.role, "
        "COALESCE(NULLIF(s.site_name, ''), CASE WHEN SUBSTR(COALESCE(d.site, ''), 1, 5) = 'site-' THEN '' ELSE COALESCE(d.site, '') END, '') AS site "
        "FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id "
        "LEFT JOIN sites s ON s.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) "
        f'WHERE d.id = ?{s_where}',
        tuple([device_id, *s_params]),
    ).fetchone()
    if not device_row:
        return {'device': None, 'range_hours': range_hours, 'sample_count': 0, 'series': []}
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=max(1, range_hours))).replace(microsecond=0).isoformat()
    rows = conn.execute(
        'SELECT ts, status, availability_status, collection_status, data_confidence, health_score_available, '
        'health_status, health_score, open_alert_count, critical_open_alerts, major_open_alerts, warning_open_alerts, '
        'interface_down_count, interface_flap_count, high_util_interface_count, interface_error_count, '
        'health_summary, health_reasons_json FROM device_health_samples WHERE device_id = ? AND ts >= ? ORDER BY ts ASC',
        (device_id, cutoff),
    ).fetchall()
    series = []
    for row in rows:
        pt = dict(row)
        pt['health_reasons'] = _parse_json_strings(pt.pop('health_reasons_json', None))
        series.append(pt)
    return {'device': dict(device_row), 'range_hours': range_hours, 'sample_count': len(rows), 'series': series}
