from contextlib import contextmanager
import hashlib, json, os, re, uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from fastapi import APIRouter, Body, HTTPException, Query
from core.config import settings
from core.crypto import encrypt_credential
from core.rbac import require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from database.core import execute_values_batch
from services import alert_maintenance_service, alert_rule_service, notification_service
from services.alert_control_service import AlertState, check_no_data, compute_health, correlate_alerts, detect_storm, suppress_dependency_alerts, transition_state
from services.audit_service import _json_dumps as _audit_json_dumps, log_audit_event, utc_now_iso as _audit_utc_now_iso
from services.config_approval_service import approval_manifest_hash, consume_approval, verify_code
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate, enforce_device_site_scope

router = APIRouter()
_EMAIL_ADDRESS_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
_ORIG_LOG_AUDIT_EVENT = log_audit_event
_SMTP_COLS = (
    'id, tenant_id, name, display_name, enabled, host, port, security, username, password_ciphertext, '
    'from_address, from_name, reply_to, connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute, '
    'recipient_targets_json, created_by, created_at, updated_by, updated_at'
)
_AUDIT_INSERT_SQL = (
    'INSERT INTO audit_events (id, event_type, category, severity, status, actor_id, actor_username, actor_role, '
    'source_ip, target_type, target_id, target_name, device_id, job_id, execution_id, snapshot_id, summary, '
    'details_json, request_id, before_json, after_json, created_at) VALUES %s'
)
_ALERT_DEDUPE_METRIC_TYPES = {
    'cpu_high': 'cpu', 'mem_high': 'memory', 'if_util': 'interface_util', 'if_down': 'interface_down',
    'interconnect_down': 'interconnect_down', 'temp_high': 'temperature_high', 'snmp_unreachable': 'snmp_unreachable',
    'fan_failure': 'fan_failure', 'psu_failure': 'power_supply_failure', 'if_error_rate': 'interface_error_rate_high',
    'if_flap': 'interface_flap', 'lldp_neighbor_lost': 'lldp_neighbor_lost', 'bgp_neighbor_down': 'bgp_neighbor_down',
    'ospf_neighbor_down': 'ospf_neighbor_down', 'bfd_session_down': 'bfd_session_down', 'dev_offline': 'device_offline',
    'system_resource': 'system_resource',
}
_SNMP_METRIC_TYPES = {
    'cpu', 'memory', 'interface_util', 'interface_down', 'interconnect_down', 'temperature_high',
    'snmp_unreachable', 'fan_failure', 'power_supply_failure', 'interface_error_rate_high', 'interface_flap',
}
_COLLECTOR_SOURCE_BY_METRIC = {
    **{k: 'snmp' for k in (_SNMP_METRIC_TYPES | {'bgp_neighbor_down', 'bfd_session_down'})},
    'ospf_neighbor_down': 'snmp_cli_fallback', 'lldp_neighbor_lost': 'ssh_cli',
    'ping_unreachable': 'icmp_tcp', 'device_offline': 'icmp_tcp', 'system_resource': 'system',
}
_SITE_SCOPE_EXISTS_SQL = (
    "EXISTS (SELECT 1 FROM devices alert_site_d LEFT JOIN physical_assets alert_site_pa ON alert_site_pa.id = alert_site_d.asset_id "
    "WHERE alert_site_d.id = a.device_id AND (COALESCE(NULLIF(alert_site_pa.site_id, ''), NULLIF(alert_site_d.site_id, '')) = ? "
    "OR (COALESCE(NULLIF(alert_site_pa.site_id, ''), NULLIF(alert_site_d.site_id, '')) IS NULL AND alert_site_d.site IN (?, ?))))"
)
_STATUS_FILTERS = {
    'open': "a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') = 'open'",
    'unresolved': "a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'",
    'acknowledged': "a.resolved_at IS NULL AND a.workflow_status = 'acknowledged'",
    'investigating': "a.resolved_at IS NULL AND a.workflow_status = 'investigating'",
    'suppressed': "a.resolved_at IS NULL AND a.workflow_status = 'suppressed'",
    'resolved': 'a.resolved_at IS NOT NULL',
    'all_active': 'a.resolved_at IS NULL',
}

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _actor(user: dict | None, default: str = 'system') -> str:
    return str(user.get('username') or default) if isinstance(user, dict) else default
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
def _parse_iso_dt(value: Any) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
def _notification_tenant_id(user: dict | None = None) -> str:
    return tenant_id_for_write(user=user)

_alert_read_tenant = _notification_tenant_scope = tenant_scope_for_user
def _alert_resource_scope(conn, user: dict | None) -> RackScope:
    return allowed_resource_scope(conn, user, 'asset', 'view') if isinstance(user, dict) else RackScope()
def _alert_scope_device_filter(scope: RackScope, alias: str = 'd') -> tuple[str, tuple[Any, ...]]:
    predicate, params = device_scope_predicate(scope, device_alias=alias)
    clauses, values = ([predicate] if predicate else []), list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return ' AND '.join(clauses), tuple(values)
def _alert_tenant_predicate(user: dict | None, alias: str = 'a', *, conn=None, scope: RackScope | None = None) -> tuple[str, tuple[Any, ...]]:
    owned = conn is None and scope is None and isinstance(user, dict)
    scope_conn = get_db_connection() if owned else conn
    try:
        resolved = scope or (_alert_resource_scope(scope_conn, user) if scope_conn is not None else RackScope())
        dev_filter, dev_params = _alert_scope_device_filter(resolved, 'alert_scope_device')
        exists_sql = f"EXISTS (SELECT 1 FROM devices alert_scope_device WHERE alert_scope_device.id = {alias}.device_id" + (f' AND {dev_filter}' if dev_filter else '') + ')'
        if resolved.tenant_id is None and resolved.site_ids is None and resolved.device_group_ids is None:
            return f'({alias}.device_id IS NULL OR {exists_sql})', dev_params
        return exists_sql, dev_params
    finally:
        if owned and scope_conn is not None:
            scope_conn.close()
def _assert_alert_visible(conn, alert_id: str, user: dict | None) -> None:
    predicate, params = _alert_tenant_predicate(user, conn=conn)
    if not conn.execute(f'SELECT 1 FROM alert_events a WHERE a.id = ? AND {predicate}', (alert_id, *params)).fetchone():
        raise HTTPException(status_code=404, detail='Alert not found')
def _assert_alerts_visible_batch(conn, alert_ids: list[str], user: dict | None) -> None:
    if not alert_ids:
        return
    predicate, params = _alert_tenant_predicate(user, conn=conn)
    row = conn.execute(f'SELECT COUNT(DISTINCT a.id) AS c FROM alert_events a WHERE a.id = ANY(?) AND {predicate}', (alert_ids, *params)).fetchone()
    if int((row['c'] if row else 0) or 0) != len(alert_ids):
        raise HTTPException(status_code=404, detail='Alert not found')
def _batch_values(conn, sql_values_pct_s: str, rows: list[tuple[Any, ...]], *, template: str | None = None, page_size: int = 500) -> None:
    if not rows:
        return
    if hasattr(conn, 'execute_values_batch'):
        execute_values_batch(conn, sql_values_pct_s, rows, template=template, page_size=page_size)
        return
    q_template = (template or '(' + ', '.join('%s' for _ in rows[0]) + ')').replace('%s', '?')
    for offset in range(0, len(rows), page_size):
        batch = rows[offset:offset + page_size]
        conn.execute(sql_values_pct_s.replace('%s', ', '.join(q_template for _ in batch), 1), tuple(v for row in batch for v in row))
def _audit(event_type: str, summary: str, *, actor: str, role: str, target_type: str, target_id: str, target_name: str, severity: str = 'medium', device_id: Any = None, details: Any = None) -> None:
    kwargs: dict[str, Any] = dict(event_type=event_type, category='monitoring', severity=severity, status='success', summary=summary, actor_username=actor, actor_role=role, target_type=target_type, target_id=target_id, target_name=target_name)
    if device_id is not None:
        kwargs['device_id'] = device_id
    if details is not None:
        kwargs['details'] = details
    log_audit_event(**kwargs)
def _bulk_log_audit_events(conn, events: list[dict[str, Any]]) -> None:
    if not events: return
    if log_audit_event is not _ORIG_LOG_AUDIT_EVENT:
        for ev in events: log_audit_event(**ev, conn=conn)
        return
    now = _audit_utc_now_iso()
    _batch_values(conn, _AUDIT_INSERT_SQL, [
        (str(uuid.uuid4()), ev['event_type'], ev.get('category', 'monitoring'), ev.get('severity', 'medium'), ev.get('status', 'success'),
         str(ev['actor_id']) if ev.get('actor_id') is not None else None, ev.get('actor_username') or 'system', ev.get('actor_role') or 'system',
         ev.get('source_ip'), ev.get('target_type'), ev.get('target_id'), ev.get('target_name'), ev.get('device_id'), ev.get('job_id'),
         ev.get('execution_id'), ev.get('snapshot_id'), ev['summary'], _audit_json_dumps(ev.get('details')), ev.get('request_id'),
         _audit_json_dumps(ev.get('before')) if ev.get('before') is not None else None,
         _audit_json_dumps(ev.get('after')) if ev.get('after') is not None else None, now)
        for ev in events
    ])
def _site_scope_filter(conn, user: dict | None, site_id_value: str) -> tuple[str, tuple[Any, ...]]:
    if site_id_value.lower() == 'all':
        return '', ()
    site = enforce_device_site_scope(conn, user, site_id_value, 'view', 'asset')
    return _SITE_SCOPE_EXISTS_SQL, (site_id_value, str(site.get('site_name') or ''), str(site.get('site_code') or ''))
def _is_administrator(user: dict | None) -> bool:
    return str((user or {}).get('role') or '').strip().lower() == 'administrator'
def _verify_alert_rule_approval(payload: dict, user: dict, approval_type: str = 'alert_rule', *, operation: str, rule_id: str = ''):
    if _is_administrator(user): return
    token, code = (payload.get('approval_token') or '').strip(), (payload.get('approval_code') or '').strip()
    if not token or not code: raise HTTPException(status_code=400, detail='此规则变更必须提供有效审批凭证')
    try:
        manifest = alert_rule_service.build_alert_rule_approval_manifest(payload, tenant_id=_notification_tenant_id(user), requester_id=str(user.get('user_id') or user.get('id') or ''), expected_operation=operation, route_rule_id=rule_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    binding_hash, uid = approval_manifest_hash(manifest), str(user.get('user_id') or '')
    ok, err = verify_code(token, code, requester_id=uid, requester_username=str(user.get('username') or ''), expected_approval_type=approval_type, expected_binding_hash=binding_hash)
    if not ok: raise HTTPException(status_code=403, detail=err)
    if not consume_approval(token, requester_id=uid, expected_approval_type=approval_type, expected_binding_hash=binding_hash):
        raise HTTPException(status_code=403, detail='审批令牌与当前操作不匹配或已被使用')
def _normalize_workflow_status(row: dict) -> str:
    if row.get('resolved_at'): return 'resolved'
    return st if (st := str(row.get('workflow_status') or '').strip().lower()) in {'acknowledged', 'investigating', 'suppressed'} else 'open'
def _alert_metric_type(dedupe_key: str | None) -> str:
    prefix = str(dedupe_key or '').split(':', 1)[0].strip().lower()
    return _ALERT_DEDUPE_METRIC_TYPES.get(prefix, prefix or 'unknown')
def _alert_collector_source(metric_type: str) -> str:
    return _COLLECTOR_SOURCE_BY_METRIC.get(metric_type, 'unknown')
def _row_to_alert(row) -> dict:
    item = dict(row); item.pop('__total_count', None)
    item['workflow_status'], item['metric_type'] = _normalize_workflow_status(item), _alert_metric_type(item.get('dedupe_key'))
    item['collector_source'] = _alert_collector_source(item['metric_type'])
    created_at, resolved_at, dur = item.get('created_at'), item.get('resolved_at'), None
    try:
        s_dt, e_dt = (_parse_iso_dt(created_at) if created_at else None), (_parse_iso_dt(resolved_at) if resolved_at else datetime.now(timezone.utc))
        if s_dt and e_dt: dur = max(0, int((e_dt - s_dt).total_seconds()))
    except Exception: dur = None
    item.update({'duration_seconds': dur, 'is_open': resolved_at is None, 'note': item.get('note') or ''})
    return item
def _decode_json_rows(rows, src_key: str, dst_key: str, default: Any) -> list[dict]:
    items = []
    for row in rows:
        item = dict(row)
        try:
            item[dst_key] = json.loads(item.pop(src_key) or json.dumps(default))
        except Exception:
            item[dst_key] = default.copy() if hasattr(default, 'copy') else default
        items.append(item)
    return items

@router.get('/alerts/{alert_id}/activity')
def list_alert_activity(alert_id: str, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), user=require_role('Viewer')):
    with _db() as conn:
        try:
            _assert_alert_visible(conn, alert_id, user)
            rows = conn.execute(
                'SELECT id, alert_id, event_type, actor_id, from_state, to_state, note, metadata_json, created_at '
                'FROM alert_activity WHERE alert_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?', (alert_id, limit, offset),
            ).fetchall()
            return {'items': _decode_json_rows(rows, 'metadata_json', 'metadata', {}), 'alert_id': alert_id, 'limit': limit, 'offset': offset}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, detail='Alert activity is unavailable') from exc
def _list_alert_deliveries(conn, alert_id: str, limit: int = 100) -> dict:
    try:
        rows = conn.execute('SELECT id, delivery_id, alert_id, tenant_id, channel, event_kind, attempt_no, status, error_code, error_summary, provider_class, recipient_count, started_at, finished_at, created_at FROM alert_delivery_attempts WHERE alert_id = ? ORDER BY created_at DESC, id DESC LIMIT ?', (alert_id, limit)).fetchall()
    except HTTPException: raise
    except Exception as exc: raise HTTPException(503, detail='Delivery history is unavailable') from exc
    items, latest = [dict(r) for r in rows], {}
    for it in items: latest.setdefault(str(it.get('channel') or 'unknown'), it)
    return {'items': items, 'summary': {ch: {'status': it.get('status'), 'event_kind': it.get('event_kind'), 'attempt_no': it.get('attempt_no'), 'error_code': it.get('error_code') or '', 'recipient_count': it.get('recipient_count') or 0, 'created_at': it.get('created_at')} for ch, it in latest.items()}}

@router.get('/alerts/{alert_id}/deliveries')
def list_alert_deliveries(alert_id: str, limit: int = Query(default=100, ge=1, le=500), user=require_role('Viewer')):
    with _db() as conn:
        _assert_alert_visible(conn, alert_id, user)
        if not conn.execute('SELECT id FROM alert_events WHERE id = ?', (alert_id,)).fetchone():
            raise HTTPException(status_code=404, detail='Alert not found')
        return {'alert_id': alert_id, **_list_alert_deliveries(conn, alert_id, limit)}

@router.get('/alerts/{alert_id}/correlations')
def list_alert_correlations(alert_id: str, limit: int = Query(default=100, ge=1, le=500), user=require_role('Viewer')):
    with _db() as conn:
        try:
            _assert_alert_visible(conn, alert_id, user)
            visible_root, root_params = _alert_tenant_predicate(user, alias='root', conn=conn)
            rows = conn.execute(
                'SELECT id, alert_id, root_alert_id, correlation_type, confidence, evidence_json, created_at '
                'FROM alert_correlations WHERE alert_id = ? AND (root_alert_id IS NULL OR EXISTS '
                f'(SELECT 1 FROM alert_events root WHERE root.id = root_alert_id AND {visible_root})) '
                'ORDER BY confidence DESC, created_at DESC, id LIMIT ?', (alert_id, *root_params, limit),
            ).fetchall()
            return {'items': _decode_json_rows(rows, 'evidence_json', 'evidence', []), 'alert_id': alert_id}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, detail='Alert correlations are unavailable') from exc

@router.get('/alerts/storms')
def list_alert_storms(limit: int = Query(default=50, ge=1, le=200), status: str = Query(default='open'), user=require_role('Viewer')):
    with _db() as conn:
        try:
            tid = _alert_read_tenant(user)
            sql = 'SELECT id, tenant_id, fingerprint, window_start, window_end, alert_count, site_count, type_count, status, metadata_json FROM alert_storms WHERE status = ?' + (' AND tenant_id = ?' if tid is not None else '')
            params = (status, tid, limit) if tid is not None else (status, limit)
            return {'items': [dict(r) for r in conn.execute(f'{sql} ORDER BY window_start DESC LIMIT ?', params).fetchall()]}
        except Exception as exc:
            raise HTTPException(503, detail='Alert storms are unavailable') from exc

@router.post('/alerts/dry-run')
def alert_rule_dry_run(payload: dict = Body(...)):
    state = AlertState(state=str(payload.get('state') or 'OK'))
    tr = transition_state(state, breached=bool(payload.get('breached', False)), for_seconds=int(payload.get('for_seconds') or 0), recovery_threshold=int(payload.get('recovery_threshold') or 1), recovery_seconds=int(payload.get('recovery_seconds') or 0))
    return {'state': tr.state, 'emit': tr.emit, 'event': tr.event, 'reason': tr.reason, 'counters': {'breach_count': state.breach_count, 'recovery_count': state.recovery_count}, 'side_effects': []}

@router.post('/alerts/analyze-batch')
def analyze_alert_batch(payload: dict = Body(...)):
    alerts = payload.get('alerts') if isinstance(payload.get('alerts'), list) else []
    edges = payload.get('edges') if isinstance(payload.get('edges'), list) else []
    return {'alerts': suppress_dependency_alerts(alerts, edges), 'correlations': correlate_alerts(alerts), 'storm': detect_storm(alerts, count_threshold=int(payload.get('storm_threshold') or 20)), 'external_calls': 0}
def _parse_optional_timestamp(value):
    if not value:
        return None
    try:
        return _parse_iso_dt(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail='last_sample_at must be an ISO timestamp') from exc

@router.post('/alerts/health/evaluate')
def evaluate_alert_health(payload: dict = Body(...)):
    return {
        'health': compute_health(icmp=payload.get('icmp'), snmp=payload.get('snmp'), ssh=payload.get('ssh')),
        'no_data': check_no_data(_parse_optional_timestamp(payload.get('last_sample_at')), threshold_seconds=int(payload.get('no_data_seconds') or 300)),
        'external_calls': 0,
    }

@router.get('/alerts/silences')
def list_alert_silences(status: str = Query(default='active'), limit: int = Query(default=100, ge=1, le=500), user=require_role('Viewer')):
    with _db() as conn:
        try:
            conn.execute("UPDATE alert_silences SET status = 'expired' WHERE status = 'active' AND ends_at < ?", (_utc_now_iso(),))
            parts = ([('status = ?', status)] if status != 'all' else []) + ([('tenant_id = ?', tid)] if (tid := _alert_read_tenant(user)) is not None else [])
            where = f"WHERE {' AND '.join(p[0] for p in parts)}" if parts else ''
            rows = conn.execute(f'SELECT id, tenant_id, scope_json, reason, starts_at, ends_at, created_by, status FROM alert_silences {where} ORDER BY starts_at DESC LIMIT ?', tuple([*(p[1] for p in parts), limit])).fetchall()
            conn.commit()
            return {'items': _decode_json_rows(rows, 'scope_json', 'scope', {})}
        except Exception as exc:
            raise HTTPException(status_code=503, detail='Alert silence storage is not available') from exc

@router.post('/alerts/silences')
def create_alert_silence(payload: dict = Body(...), user=require_role('Operator')):
    reason, ends_at = str(payload.get('reason') or '').strip(), str(payload.get('ends_at') or '')
    if not reason: raise HTTPException(status_code=400, detail='reason is required')
    if not ends_at: raise HTTPException(status_code=400, detail='ends_at is required')
    scope, starts_at = (payload.get('scope') if isinstance(payload.get('scope'), dict) else {}), str(payload.get('starts_at') or _utc_now_iso())
    try:
        s_dt, e_dt = _parse_iso_dt(starts_at), _parse_iso_dt(ends_at)
        if not s_dt or not e_dt or s_dt >= e_dt: raise ValueError
    except ValueError as exc:
        raise HTTPException(status_code=422, detail='ends_at must be later than starts_at') from exc
    sid, now, created_by, tid = f"silence_{uuid.uuid4().hex[:16]}", _utc_now_iso(), _actor(user)[:128], tenant_id_for_write(user=user)
    with _db() as conn:
        try:
            conn.execute("INSERT INTO alert_silences (id, tenant_id, scope_json, reason, starts_at, ends_at, created_by, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)", (sid, tid, json.dumps(scope, ensure_ascii=False), reason, starts_at, ends_at, created_by, now))
            conn.commit()
            return {'id': sid, 'tenant_id': tid, 'scope': scope, 'reason': reason, 'starts_at': starts_at, 'ends_at': ends_at, 'created_by': created_by, 'status': 'active', 'created_at': now}
        except Exception as exc:
            raise HTTPException(status_code=503, detail='Alert silence storage is not available') from exc

@router.post('/alerts/silences/{silence_id}/expire')
def expire_alert_silence(silence_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    with _db() as conn:
        tid = _alert_read_tenant(user)
        sql = "UPDATE alert_silences SET status = 'expired' WHERE id = ? AND status = 'active'" + (' AND tenant_id = ?' if tid is not None else '')
        if conn.execute(sql, (silence_id, tid) if tid is not None else (silence_id,)).rowcount == 0:
            raise HTTPException(status_code=404, detail='Active silence not found')
        conn.commit()
        return {'success': True, 'id': silence_id, 'status': 'expired', 'actor': _actor(user)}
def _avg_delta_minutes(rows: list[Any], end_key: str) -> float | None:
    vals = []
    for row in rows:
        try:
            s_dt, e_dt = _parse_iso_dt(row['created_at']), _parse_iso_dt(row[end_key])
            if s_dt and e_dt:
                vals.append(max(0.0, (e_dt - s_dt).total_seconds() / 60.0))
        except Exception:
            continue
    return round(sum(vals) / len(vals), 1) if vals else None

@router.get('/alerts/summary')
def get_alert_summary(site_id: str = 'all', user=require_role('Viewer')):
    with _db() as conn:
        now = datetime.now(timezone.utc)
        since_24h, site_val = (now - timedelta(hours=24)).replace(microsecond=0).isoformat(), str(site_id or 'all').strip() or 'all'
        res_pred, res_params = _alert_tenant_predicate(user, conn=conn, scope=_alert_resource_scope(conn, user))
        site_pred, site_params = _site_scope_filter(conn, user, site_val)
        vis_sql, vis_params = ' AND '.join([res_pred, *([site_pred] if site_pred else [])]), (*res_params, *site_params)
        counts = conn.execute(
            "SELECT COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed') AS open_count, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'critical') AS critical_open, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'major') AS major_open, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'warning') AS warning_open, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'acknowledged') AS acknowledged_open, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'suppressed') AS suppressed_open, "
            "COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.assignee IS NOT NULL AND a.assignee != '') AS assigned_open, "
            f"COUNT(*) FILTER (WHERE a.created_at >= ?) AS alerts_24h, COUNT(*) FILTER (WHERE a.resolved_at IS NOT NULL AND a.resolved_at >= ?) AS resolved_24h FROM alert_events a WHERE {vis_sql}",
            (since_24h, since_24h, *vis_params),
        ).fetchone()
        mttr_rows = conn.execute(f'SELECT a.created_at, a.resolved_at FROM alert_events a WHERE a.resolved_at IS NOT NULL AND a.resolved_at >= ? AND {vis_sql} ORDER BY a.resolved_at DESC LIMIT 200', (since_24h, *vis_params)).fetchall()
        ack_rows = conn.execute(f'SELECT a.created_at, a.ack_at FROM alert_events a WHERE a.ack_at IS NOT NULL AND {vis_sql} ORDER BY a.ack_at DESC LIMIT 200', vis_params).fetchall()
        return {**{k: int(counts[k]) for k in ('open_count', 'critical_open', 'major_open', 'warning_open', 'acknowledged_open', 'suppressed_open', 'assigned_open', 'alerts_24h', 'resolved_24h')}, 'avg_mttr_minutes': _avg_delta_minutes(mttr_rows, 'resolved_at'), 'avg_mtta_minutes': _avg_delta_minutes(ack_rows, 'ack_at'), 'scope': {'site_id': site_val, 'kind': 'site' if site_val.lower() != 'all' else 'all_authorized_sites'}, 'as_of': now.replace(microsecond=0).isoformat()}

@router.get('/alerts')
def list_alerts(
    status: str = Query(default='open'), severity: str = Query(default='all'), notification_status: str = Query(default='all'),
    search: str = Query(default=''), site: str = Query(default='all'), site_id: str = 'all', assignee: str = Query(default='all'),
    page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100),
    created_from: str = Query(default='', description='Filter alerts created on or after this ISO timestamp'),
    created_to: str = Query(default='', description='Filter alerts created on or before this ISO timestamp'),
    user=require_role('Viewer'), include_filters: bool = True,
):
    with _db() as conn:
        scope = _alert_resource_scope(conn, user)
        tenant_pred, tenant_params = _alert_tenant_predicate(user, conn=conn, scope=scope)
        dev_filter, dev_params = _alert_scope_device_filter(scope, 'd')
        # Same scope as _alert_tenant_predicate, using the existing device join.
        unrestricted = scope.tenant_id is None and scope.site_ids is None and scope.device_group_ids is None
        where = ['(a.device_id IS NULL OR d.id IS NOT NULL)' if unrestricted else 'd.id IS NOT NULL']
        if dev_filter:
            where.append(dev_filter)
        params = list(dev_params)
        status_key = (status or 'open').strip().lower()
        if status_key not in {*_STATUS_FILTERS, 'all'}:
            raise HTTPException(status_code=400, detail='Unsupported alert status')
        if (sev := (severity or 'all').lower()) != 'all': where.append('LOWER(a.severity) = ?'); params.append(sev)
        if (nv := (notification_status or 'all').strip().lower()) != 'all':
            if nv not in {'queued', 'succeeded', 'retrying', 'failed', 'skipped', 'sending'}: raise HTTPException(status_code=400, detail='Unsupported notification_status')
            where.append('(SELECT da.status FROM alert_delivery_attempts da WHERE da.alert_id = a.id ORDER BY da.created_at DESC, da.id DESC LIMIT 1) = ?'); params.append(nv)
        site_pred, site_params = _site_scope_filter(conn, user, str(site_id or 'all').strip() or 'all')
        if site_pred: where.append(site_pred); params.extend(site_params)
        elif (sv := (site or 'all').strip()) and sv.lower() != 'all': where.append("COALESCE(d.site, '') = ?"); params.append(sv)
        if (av := (assignee or 'all').strip()) and av.lower() != 'all':
            where.append("(a.assignee IS NULL OR a.assignee = '')" if av == '__unassigned__' else 'a.assignee = ?')
            if av != '__unassigned__': params.append(av)
        if sv_q := (search or '').strip():
            where.append("(a.title LIKE ? OR a.message LIKE ? OR a.dedupe_key LIKE ? OR a.interface_name LIKE ? OR COALESCE(d.hostname, '') LIKE ? OR COALESCE(d.ip_address, '') LIKE ?)"); params.extend([f'%{sv_q}%'] * 6)
        for val, op in ((created_from, '>='), (created_to, '<=')):
            if v := (val or '').strip(): where.append(f'a.created_at {op} ?'); params.append(v)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ''
        occ_pred, occ_params = _alert_tenant_predicate(user, alias='a2', conn=conn, scope=scope)
        # Materialize only sort keys and identity once. Hydrate wide messages after LIMIT.
        status_sql = {
            'all': 'TRUE', 'unresolved': "state NOT IN ('resolved','suppressed')",
            'all_active': "state <> 'resolved'",
        }.get(status_key, 'state = ?')
        if status_sql == 'state = ?':
            params.append(status_key)
        rows = conn.execute(f'''
            WITH matches AS MATERIALIZED (
                SELECT a.id, COALESCE(a.updated_at,a.created_at) AS last_update,
                    CASE WHEN a.resolved_at IS NOT NULL THEN 'resolved'
                         WHEN LOWER(BTRIM(a.workflow_status)) IN ('acknowledged','investigating','suppressed')
                         THEN LOWER(BTRIM(a.workflow_status)) ELSE 'open' END AS state,
                    CASE LOWER(a.severity) WHEN 'critical' THEN 0 WHEN 'major' THEN 1
                        WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END AS priority
                FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id {where_sql}
            ), page_ids AS (
                SELECT * FROM matches WHERE {status_sql}
                ORDER BY (state='resolved'), priority, last_update DESC, id LIMIT ? OFFSET ?
            ), counts AS (
                SELECT COUNT(*) FILTER (WHERE state='open') AS open,
                    COUNT(*) FILTER (WHERE state='acknowledged') AS acknowledged,
                    COUNT(*) FILTER (WHERE state='investigating') AS investigating,
                    COUNT(*) FILTER (WHERE state='suppressed') AS suppressed,
                    COUNT(*) FILTER (WHERE state='resolved') AS resolved FROM matches
            )
            SELECT counts.*, a.id, a.dedupe_key, a.source, a.severity, a.title, a.message, a.device_id,
                a.interface_name, a.created_at, a.resolved_at, a.workflow_status, a.assignee, a.ack_by,
                a.ack_at, a.note, a.updated_at, d.hostname, d.ip_address, d.site_id, d.site,
                COALESCE((SELECT da.status FROM alert_delivery_attempts da WHERE da.alert_id=a.id
                          ORDER BY da.created_at DESC, da.id DESC LIMIT 1), 'none') AS notification_status,
                (SELECT COUNT(*) FROM alert_events a2 WHERE a2.dedupe_key=a.dedupe_key AND {occ_pred}) AS occurrence_count
            FROM counts LEFT JOIN page_ids p ON TRUE LEFT JOIN alert_events a ON a.id=p.id
            LEFT JOIN devices d ON d.id=a.device_id
            ORDER BY (p.state='resolved'), p.priority, p.last_update DESC, p.id
        ''', (*params, page_size, (page - 1) * page_size, *occ_params)).fetchall()
        st_row = rows[0]
        sites, assignees = [], []
        if include_filters:
            sites = conn.execute(f"SELECT DISTINCT site FROM devices d WHERE {dev_filter + ' AND ' if dev_filter else ''}site IS NOT NULL AND site != '' ORDER BY site ASC", dev_params).fetchall()
            assignees = conn.execute(f"SELECT DISTINCT a.assignee FROM alert_events a WHERE a.assignee IS NOT NULL AND a.assignee != '' AND {tenant_pred} ORDER BY a.assignee ASC", tenant_params).fetchall()
        sc = {k: int((st_row[k] if st_row else 0) or 0) for k in ('open', 'acknowledged', 'investigating', 'suppressed', 'resolved')}
        sc['unresolved'] = sc['open'] + sc['acknowledged'] + sc['investigating']
        sc['all_active'] = sc['unresolved'] + sc['suppressed']; sc['all'] = sc['all_active'] + sc['resolved']
        items = []
        for row in rows:
            if row['id'] is not None:
                item = _row_to_alert(row)
                for key in sc:
                    item.pop(key, None)
                items.append(item)
        return {'items': items, 'total': sc[status_key], 'page': page, 'page_size': page_size, 'filters': {'sites': [r['site'] for r in sites], 'assignees': [r['assignee'] for r in assignees]}, 'status_counts': sc}
def _audit_alert(event_type: str, summary: str, actor: str, alert_id: str, row: Any, *, severity: str = 'medium', details: dict | None = None) -> None:
    _audit(event_type, summary, actor=actor, role='Operator', severity=severity, target_type='alert', target_id=alert_id, target_name=row['title'], device_id=row['device_id'], details=details)
def _audit_profile(event_type: str, summary: str, user: dict, profile_id: str, display_name: str, enabled: bool) -> None:
    _audit(event_type, summary, actor=user.get('username', 'system'), role=user.get('role', 'Administrator'), target_type='notification_smtp_profile', target_id=profile_id, target_name=display_name, details={'enabled': enabled})
def _call_maintenance(fn, err_status: int):
    try:
        return fn()
    except ValueError as exc:
        raise HTTPException(status_code=err_status, detail=str(exc))
def _batch_audit(conn, rows: list[Any], *, event_type: str, actor: str, role: str, target_type: str, summary_fn, details_fn, device_col: str | None = None) -> None:
    _bulk_log_audit_events(conn, [
        {'event_type': event_type, 'category': 'monitoring', 'severity': 'medium', 'status': 'success',
         'summary': summary_fn(r), 'actor_username': actor, 'actor_role': role, 'target_type': target_type,
         'target_id': str(r['id']), 'target_name': r['title' if device_col else 'name'],
         **({'device_id': r[device_col]} if device_col else {}), 'details': details_fn(r)}
        for r in rows
    ])

@router.get('/alerts/maintenance-windows')
def read_maintenance_windows(status: str = Query(default='all'), search: str = Query(default=''), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    return alert_maintenance_service.list_windows_paginated(
        status=status, search=search, page=page, page_size=page_size,
        visibility=_alert_tenant_predicate(user),
    )

@router.get('/alerts/maintenance-windows/{window_id}/suppressed-alerts')
def read_maintenance_window_suppressed_alerts(window_id: str, limit: int = Query(default=50, ge=1, le=200), user=require_role('Viewer')):
    return _call_maintenance(lambda: alert_maintenance_service.list_suppressed_alerts_for_window(window_id, limit=limit, visibility=_alert_tenant_predicate(user)), 404)

@router.post('/alerts/maintenance-windows/preview')
def preview_maintenance_window(payload: dict = Body(...), user=require_role('Operator')):
    return _call_maintenance(lambda: alert_maintenance_service.preview_matches(payload, visibility=_alert_tenant_predicate(user)), 400)

@router.post('/alerts/maintenance-windows')
def create_maintenance_window(payload: dict = Body(...), user=require_role('Operator')):
    window = _call_maintenance(lambda: alert_maintenance_service.create_window({**payload, 'created_by': _actor(user)}), 400)
    uids = [str(i) for i in (window.get('notify_user_ids') or []) if str(i).strip()]
    user_rows = []
    if uids:
        with _db() as conn:
            user_rows = conn.execute('SELECT id, username, notification_channels, preferred_language FROM users WHERE id = ANY(?)', (uids,)).fetchall()
    alert_maintenance_service.notify_contacts(window, [dict(r) for r in user_rows])
    _audit('ALERT_MAINTENANCE_CREATE', f"Created maintenance window {window['name']}", actor=window.get('created_by') or 'system', role='Operator',
           target_type='alert_maintenance_window', target_id=window['id'], target_name=window['name'],
           details={k: window.get(k) for k in ('target_ip', 'starts_at', 'ends_at', 'title_pattern', 'message_pattern', 'last_match_count')} | {
               'target_ips': window.get('target_ips') or [], 'selection_mode': window.get('selection_mode') or 'resources', 'match_conditions': window.get('match_conditions') or []})
    return window

@router.post('/alerts/maintenance-windows/{window_id}/cancel')
def cancel_maintenance_window(window_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    _call_maintenance(lambda: alert_maintenance_service.cancel_window(window_id), 404)
    _audit('ALERT_MAINTENANCE_CANCEL', f'Cancelled maintenance window {window_id}', actor=_actor(user), role='Operator', target_type='alert_maintenance_window', target_id=window_id, target_name=window_id)
    return {'success': True}

@router.delete('/alerts/maintenance-windows/{window_id}')
def delete_maintenance_window(window_id: str, actor_username: str = Query(default='system'), user=require_role('Operator')):
    _call_maintenance(lambda: alert_maintenance_service.delete_window(window_id), 404)
    _audit('ALERT_MAINTENANCE_DELETE', f'Deleted maintenance window {window_id}', actor=_actor(user), role='Operator', target_type='alert_maintenance_window', target_id=window_id, target_name=window_id)
    return {'success': True}

@router.get('/alerts/rules')
def read_alert_rules(search: str = Query(default=''), enabled: str = Query(default='all'), metric_type: str = Query(default='all'), category: str = Query(default='all'), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), user=require_role('Viewer')):
    return alert_rule_service.list_rules_paginated(search=search, enabled=enabled, metric_type=metric_type, category=category, page=page, page_size=page_size, tenant_id=_notification_tenant_scope(user))

@router.get('/alerts/rules/catalog')
def read_alert_rule_collection_catalog(user=require_role('Viewer')):
    return {'items': alert_rule_service.list_alert_metric_collections()}

@router.get('/alerts/rules/notification-groups')
def read_alert_rule_notification_groups(user=require_role('Viewer')):
    return {'items': alert_rule_service.list_notification_groups(_notification_tenant_scope(user))}

@router.get('/alerts/rules/scope-catalog')
def read_alert_rule_scope_catalog(search: str | None = Query(default=None, max_length=128), device_ids: str | None = Query(default=None, max_length=8192), user=require_role('Viewer')):
    selected_ids = [v.strip() for v in (device_ids if isinstance(device_ids, str) else '').split(',') if v.strip()]
    try:
        with _db() as conn:
            scope = _alert_resource_scope(conn, user)
        return alert_rule_service.get_scope_catalog(scope.tenant_id, search=search if isinstance(search, str) else '', device_ids=selected_ids, site_ids=scope.site_ids, device_group_ids=scope.device_group_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
def _smtp_profile_targets(row) -> list[dict]:
    raw = row.get('recipient_targets_json') if row else []
    if isinstance(raw, str):
        try: raw = json.loads(raw or '[]')
        except (TypeError, ValueError): raw = []
    if not isinstance(raw, list): return []
    result, seen = [], set()
    for it in raw:
        if not isinstance(it, dict): continue
        kn = 'group_name' if (kind := str(it.get('kind') or '').strip().lower()) == 'group' else 'user_id' if kind == 'user' else ''
        if kn and (val := str(it.get(kn) or '').strip()) and (kind, val) not in seen:
            result.append({'kind': kind, kn: val}); seen.add((kind, val))
    return result
def _safe_smtp_common(item: dict) -> dict:
    return {'enabled': bool(item.get('enabled')), 'host': str(item.get('host') or ''), 'port': int(item.get('port') or 587), 'security': str(item.get('security') or 'starttls'), 'username': str(item.get('username') or ''), 'from_address': str(item.get('from_address') or ''), 'from_name': str(item.get('from_name') or 'Nexora'), 'reply_to': str(item.get('reply_to') or ''), 'connect_timeout_seconds': int(item.get('connect_timeout_seconds') or 10), 'send_timeout_seconds': int(item.get('send_timeout_seconds') or 20), 'rate_limit_per_minute': int(item.get('rate_limit_per_minute') or 60), 'has_password': bool(str(item.get('password_ciphertext') or '').strip()), 'updated_at': item.get('updated_at')}
def _safe_smtp_config(row) -> dict:
    item = dict(row or {})
    return {'configured': bool(str(item.get('host') or '').strip() and str(item.get('from_address') or '').strip()), **_safe_smtp_common(item)}
def _is_hidden_smtp_override(row) -> bool:
    it = dict(row or {})
    return str(it.get('tenant_id') or '') != 'tenant-default' and str(it.get('name') or '').strip().lower() == 'primary' and not bool(it.get('enabled')) and not any(str(it.get(k) or '').strip() for k in ('host', 'from_address', 'password_ciphertext')) and not _smtp_profile_targets(it)
def _safe_smtp_profile(row, *, inherited: bool = False) -> dict:
    it, common = dict(row or {}), _safe_smtp_common(dict(row or {}))
    return {'id': str(it.get('id') or ''), 'display_name': str(it.get('display_name') or it.get('name') or 'SMTP'), **common, 'configured': bool(common['host'].strip() and _EMAIL_ADDRESS_RE.fullmatch(common['from_address'])), 'recipient_targets': _smtp_profile_targets(it), 'inherited': bool(inherited), 'legacy_primary': str(it.get('name') or '').strip().lower() == 'primary'}
def _smtp_profile_rows(conn, tenant_id: str) -> tuple[list[dict], list[dict]]:
    tenants = [tenant_id] if tenant_id == 'tenant-default' else [tenant_id, 'tenant-default']
    rows = [dict(r) for r in conn.execute(f'SELECT {_SMTP_COLS} FROM notification_smtp_configs WHERE tenant_id = ANY(?) ORDER BY updated_at DESC, id', (tenants,)).fetchall()]
    return [r for r in rows if r.get('tenant_id') == tenant_id], ([] if tenant_id == 'tenant-default' else [r for r in rows if r.get('tenant_id') == 'tenant-default'])
def _validate_smtp_profile_payload(payload: dict, existing: dict | None = None, *, validate_reply_to: bool = True) -> dict:
    cur = existing or {}
    host, from_addr, sec = str(payload.get('host', cur.get('host', '')) or '').strip(), str(payload.get('from_address', cur.get('from_address', '')) or '').strip(), str(payload.get('security', cur.get('security', 'starttls')) or 'starttls').strip().lower()
    if not host: raise HTTPException(status_code=400, detail='SMTP host is required')
    if sec not in {'ssl', 'starttls', 'none'}: raise HTTPException(status_code=400, detail='security must be ssl, starttls, or none')
    if not _EMAIL_ADDRESS_RE.fullmatch(from_addr): raise HTTPException(status_code=400, detail='from_address must be a valid email address')
    dp = 465 if sec == 'ssl' else 587
    try:
        port, ct, st, rl = (int(payload.get(k, cur.get(k, d)) or d) for k, d in (('port', dp), ('connect_timeout_seconds', 10), ('send_timeout_seconds', 20), ('rate_limit_per_minute', 60)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail='SMTP numeric fields are invalid') from exc
    if not (1 <= port <= 65535 and 1 <= ct <= 120 and 1 <= st <= 120 and 1 <= rl <= 10000): raise HTTPException(status_code=400, detail='SMTP numeric fields are out of range')
    reply_to = str(payload.get('reply_to', cur.get('reply_to', '')) or '').strip()
    if validate_reply_to and reply_to and not _EMAIL_ADDRESS_RE.fullmatch(reply_to): raise HTTPException(status_code=400, detail='reply_to must be a valid email address')
    return {'enabled': bool(payload.get('enabled', cur.get('enabled', False))), 'host': host, 'port': port, 'security': sec, 'username': str(payload.get('username', cur.get('username', '')) or '').strip(), 'from_address': from_addr, 'from_name': str(payload.get('from_name', cur.get('from_name', 'Nexora')) or 'Nexora').strip()[:120], 'reply_to': reply_to, 'connect_timeout_seconds': ct, 'send_timeout_seconds': st, 'rate_limit_per_minute': rl}
def _resolve_smtp_password_ciphertext(payload: dict, old_ciphertext: str) -> str:
    if pwd := str(payload.get('password') or '').strip():
        try: return encrypt_credential(pwd) or ''
        except Exception as exc: raise HTTPException(status_code=500, detail='SMTP password encryption is unavailable') from exc
    return '' if bool(payload.get('clear_password', False)) else old_ciphertext
def _validated_recipient_targets(conn, tenant_id: str, value, *, allow_empty: bool = True) -> list[dict]:
    if value is None: return []
    if not isinstance(value, list): raise HTTPException(status_code=400, detail='recipient_targets must be an array')
    parsed, seen = [], set()
    for it in value:
        if not isinstance(it, dict): raise HTTPException(status_code=400, detail='recipient_targets items must be objects')
        if (kind := str(it.get('kind') or '').strip().lower()) not in {'group', 'user'}: raise HTTPException(status_code=400, detail="recipient_targets kind must be 'group' or 'user'")
        kn = 'group_name' if kind == 'group' else 'user_id'
        if not (val := str(it.get(kn) or '').strip()): raise HTTPException(status_code=400, detail=f'{kn} is required')
        if (kind, val) not in seen: parsed.append((kind, val)); seen.add((kind, val))
    tc = ' AND tenant_id = ?' if TENANT_ISOLATION_ENABLED else ''
    groups, users = [v for k, v in parsed if k == 'group'], [v for k, v in parsed if k == 'user']
    valid_groups = {str(r['group_name']) for r in (conn.execute(f"SELECT DISTINCT group_name FROM users WHERE status = 'active' AND group_name = ANY(?){tc}", (groups, tenant_id) if TENANT_ISOLATION_ENABLED else (groups,)).fetchall() if groups else [])}
    valid_users = {str(r['id']) for r in (conn.execute(f"SELECT id FROM users WHERE status = 'active' AND id = ANY(?){tc}", (users, tenant_id) if TENANT_ISOLATION_ENABLED else (users,)).fetchall() if users else [])}
    targets = []
    for kind, val in parsed:
        if val not in (valid_groups if kind == 'group' else valid_users): raise HTTPException(status_code=400, detail=f"Unknown active {'user group' if kind == 'group' else 'tenant user'}: {val}")
        targets.append({'kind': kind, 'group_name' if kind == 'group' else 'user_id': val})
    if not allow_empty and not targets: raise HTTPException(status_code=400, detail='recipient_targets must contain at least one target')
    return targets
def _smtp_row_for_profile(conn, tenant_id: str, profile_id: str) -> tuple[dict | None, bool]:
    local, shared = _smtp_profile_rows(conn, tenant_id)
    local_match = next((r for r in local if str(r.get('id') or '') == profile_id), None)
    if local_match or local:
        return local_match, False
    shared_match = next((r for r in shared if str(r.get('id') or '') == profile_id), None)
    return shared_match, bool(shared_match)

_SMTP_UPD_COLS = ('display_name', 'enabled', 'host', 'port', 'security', 'username', 'password_ciphertext', 'from_address', 'from_name', 'reply_to', 'connect_timeout_seconds', 'send_timeout_seconds', 'rate_limit_per_minute', 'recipient_targets_json', 'updated_by', 'updated_at')
_SMTP_EMPTY_DEFAULTS = {'enabled': False, 'host': '', 'port': 587, 'security': 'starttls', 'username': '', 'from_address': '', 'from_name': 'Nexora', 'reply_to': '', 'connect_timeout_seconds': 10, 'send_timeout_seconds': 20, 'rate_limit_per_minute': 60}
def _upsert_smtp_row(conn, *, cid: str, tenant_id: str, name: str, display_name: str, values: dict, pwd_ct: str, targets_json: str, actor: str, now: str):
    return conn.execute(
        f"INSERT INTO notification_smtp_configs ({_SMTP_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?) "
        f"ON CONFLICT (tenant_id, name) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in _SMTP_UPD_COLS)} RETURNING {_SMTP_COLS}",
        (cid, tenant_id, name, display_name, values['enabled'], values['host'], values['port'], values['security'], values['username'], pwd_ct, values['from_address'], values['from_name'], values['reply_to'], values['connect_timeout_seconds'], values['send_timeout_seconds'], values['rate_limit_per_minute'], targets_json, actor, now, actor, now),
    ).fetchone()
def _upsert_empty_primary_smtp_override(conn, tenant_id: str, actor: str, now: str) -> None:
    _upsert_smtp_row(conn, cid=f"smtp_{uuid.uuid4().hex[:16]}", tenant_id=tenant_id, name='primary', display_name='默认邮件通道', values=_SMTP_EMPTY_DEFAULTS, pwd_ct='', targets_json='[]', actor=actor, now=now)
def _require_writable_smtp_profile(conn, tenant_id: str, profile_id: str) -> dict:
    row, inherited = _smtp_row_for_profile(conn, tenant_id, profile_id)
    if not row:
        raise HTTPException(status_code=404, detail='SMTP profile not found')
    if inherited:
        raise HTTPException(status_code=403, detail='Inherited SMTP profiles are read-only')
    return row
def _save_smtp_profile(payload: dict, user: dict, *, profile_id: str | None = None) -> dict:
    tenant_id = _notification_tenant_id(user)
    with _db() as conn:
        try:
            existing = None
            if profile_id:
                local_match = conn.execute(f'SELECT {_SMTP_COLS} FROM notification_smtp_configs WHERE tenant_id = ? AND id = ? LIMIT 1', (tenant_id, profile_id)).fetchone()
                if not local_match:
                    if conn.execute("SELECT id FROM notification_smtp_configs WHERE tenant_id = 'tenant-default' AND id = ? LIMIT 1", (profile_id,)).fetchone():
                        raise HTTPException(status_code=403, detail='Inherited SMTP profiles are read-only')
                    raise HTTPException(status_code=404, detail='SMTP profile not found')
                existing = dict(local_match)
            values = _validate_smtp_profile_payload(payload, existing)
            if payload.get('recipient_targets') is not None:
                targets = _validated_recipient_targets(conn, tenant_id, payload.get('recipient_targets'), allow_empty=bool(existing))
            elif existing:
                targets = _smtp_profile_targets(existing)
            else:
                raise HTTPException(status_code=400, detail='recipient_targets must contain at least one target')
            name = str((existing or {}).get('name') or payload.get('name') or '').strip() or f"smtp_{uuid.uuid4().hex[:16]}"
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', name):
                raise HTTPException(status_code=400, detail='name must contain only letters, numbers, dot, underscore, or hyphen')
            display_name = str(payload.get('display_name', (existing or {}).get('display_name') or name) or name).strip()[:120]
            if not display_name:
                raise HTTPException(status_code=400, detail='display_name is required')
            pwd_ct = _resolve_smtp_password_ciphertext(payload, str((existing or {}).get('password_ciphertext') or ''))
            row = _upsert_smtp_row(conn, cid=str((existing or {}).get('id') or f"smtp_{uuid.uuid4().hex[:16]}"), tenant_id=tenant_id, name=name, display_name=display_name, values=values, pwd_ct=pwd_ct, targets_json=json.dumps(targets, ensure_ascii=False), actor=_actor(user), now=_utc_now_iso())
            conn.commit()
            return _safe_smtp_profile(row)
        except Exception:
            conn.rollback()
            raise

@router.get('/alerts/notification-channels/email/profiles')
def list_alert_email_profiles(user=require_role('Viewer')):
    with _db() as conn:
        local, shared = _smtp_profile_rows(conn, _notification_tenant_id(user))
        return {'items': [_safe_smtp_profile(r) for r in local if not _is_hidden_smtp_override(r)] if local else [_safe_smtp_profile(r, inherited=True) for r in shared]}

@router.get('/alerts/notification-channels/email/recipients')
def list_alert_email_recipients(user=require_role('Administrator')):
    tid = _alert_read_tenant(user)
    with _db() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT id, username, display_name, email, group_name FROM users WHERE status = 'active'{' AND tenant_id = ?' if tid is not None else ''} ORDER BY COALESCE(NULLIF(display_name, ''), username), username",
            (tid,) if tid is not None else (),
        ).fetchall()]
        groups: dict[str, int] = {}
        for r in rows:
            if name := str(r.get('group_name') or '').strip():
                groups[name] = groups.get(name, 0) + 1
        return {'groups': [{'name': n, 'member_count': c} for n, c in sorted(groups.items())],
                'users': [{k: str(r.get(k) or '') for k in ('id', 'username', 'display_name', 'email', 'group_name')} for r in rows]}
def _smtp_audit_and_save(payload: dict, user: dict, *, profile_id: str | None = None, event_type: str, verb: str) -> dict:
    p = _save_smtp_profile(payload, user, profile_id=profile_id)
    _audit_profile(event_type, f"{verb} SMTP profile {p['display_name']}", user, p['id'], p['display_name'], p['enabled'])
    return p

@router.post('/alerts/notification-channels/email/profiles')
def create_alert_email_profile(payload: dict = Body(...), user=require_role('Administrator')):
    return _smtp_audit_and_save(payload, user, event_type='ALERT_EMAIL_PROFILE_CREATE', verb='Created')

@router.put('/alerts/notification-channels/email/profiles/{profile_id}')
def update_alert_email_profile(profile_id: str, payload: dict = Body(...), user=require_role('Administrator')):
    return _smtp_audit_and_save(payload, user, profile_id=profile_id, event_type='ALERT_EMAIL_PROFILE_UPDATE', verb='Updated')

@router.patch('/alerts/notification-channels/email/profiles/{profile_id}/enabled')
def set_alert_email_profile_enabled(profile_id: str, payload: dict = Body(...), user=require_role('Administrator')):
    if not isinstance(payload.get('enabled'), bool):
        raise HTTPException(status_code=400, detail='enabled must be boolean')
    tid = _notification_tenant_id(user)
    with _db() as conn:
        _require_writable_smtp_profile(conn, tid, profile_id)
        updated = conn.execute(f'UPDATE notification_smtp_configs SET enabled = ?, updated_by = ?, updated_at = ? WHERE tenant_id = ? AND id = ? RETURNING {_SMTP_COLS}', (payload['enabled'], _actor(user), _utc_now_iso(), tid, profile_id)).fetchone()
        conn.commit()
        sp = _safe_smtp_profile(updated)
        _audit_profile('ALERT_EMAIL_PROFILE_ENABLED', f"{'Enabled' if sp['enabled'] else 'Disabled'} SMTP profile {sp['display_name']}", user, profile_id, sp['display_name'], sp['enabled'])
        return sp

@router.delete('/alerts/notification-channels/email/profiles/{profile_id}')
def delete_alert_email_profile(profile_id: str, user=require_role('Administrator')):
    tid = _notification_tenant_id(user)
    with _db() as conn:
        row = _require_writable_smtp_profile(conn, tid, profile_id)
        d_name, d_en = str(row.get('display_name') or row.get('name') or 'SMTP'), bool(row.get('enabled'))
        shared_exists = (
            tid != 'tenant-default'
            and bool(conn.execute("SELECT 1 FROM notification_smtp_configs WHERE tenant_id = 'tenant-default' LIMIT 1").fetchone())
        )
        conn.execute('DELETE FROM notification_smtp_configs WHERE tenant_id = ? AND id = ?', (tid, profile_id))
        rem = conn.execute('SELECT COUNT(*) AS count FROM notification_smtp_configs WHERE tenant_id = ?', (tid,)).fetchone()
        if shared_exists and int(rem['count'] or 0) == 0:
            _upsert_empty_primary_smtp_override(conn, tid, _actor(user), _utc_now_iso())
        conn.commit()
        _audit_profile('ALERT_EMAIL_PROFILE_DELETE', f'Deleted SMTP profile {d_name}', user, profile_id, d_name, d_en)
        return {'deleted': True, 'id': profile_id}
def _lookup_user_email(conn, user: dict, *, tenant_scoped: bool) -> str:
    rec = str(user.get('email') or '').strip()
    if not rec and user.get('user_id'):
        tid = _alert_read_tenant(user) if tenant_scoped else None
        sql = "SELECT email FROM users WHERE id = ?" + (" AND status = 'active'" if tenant_scoped else '') + (' AND tenant_id = ?' if tid is not None else '')
        row = conn.execute(sql, (user['user_id'], tid) if tid is not None else (user['user_id'],)).fetchone()
        rec = str(row['email'] or '').strip() if row else ''
    return rec
def _test_profile_recipient(payload: dict, user: dict, conn) -> str:
    if payload.get('recipient') is not None:
        rec = str(payload.get('recipient') or '').strip()
        if not _EMAIL_ADDRESS_RE.fullmatch(rec):
            raise HTTPException(status_code=400, detail='recipient must be a valid email address')
        return rec
    rec = _lookup_user_email(conn, user, tenant_scoped=True)
    if not _EMAIL_ADDRESS_RE.fullmatch(rec):
        raise HTTPException(status_code=400, detail='Administrator email is not configured')
    return rec
def _run_smtp_test_connection(row: dict) -> dict:
    res = notification_service.test_smtp_connection(row)
    if not res.get('success'):
        raise HTTPException(status_code=502, detail=str(res.get('error_code') or 'smtp_provider_error'))
    return {'success': True, 'connected': bool(res.get('connected')), 'authenticated': bool(res.get('authenticated'))}
def _run_smtp_test_send(row: dict, recipient: str, user: dict) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    res = notification_service.send_email(row, [recipient], {'title': 'Nexora 邮件通道测试', 'message': f'用户 {user.get("username") or "admin"} 发起了 SMTP 配置测试。', 'first_occurrence': now_iso, 'last_occurrence': now_iso}, test_mode=True)
    if not res.get('success'):
        raise HTTPException(status_code=502, detail=str(res.get('error_code') or 'smtp_provider_error'))
    return {'success': True, 'recipient_count': res.get('recipient_count', 1)}
def _primary_smtp_row(conn, tenant_id: str) -> dict | None:
    local, shared = _smtp_profile_rows(conn, tenant_id)
    return next((p for p in (local if local else shared) if str(p.get('name') or '').strip().lower() == 'primary'), None)

@router.post('/alerts/notification-channels/email/profiles/{profile_id}/test-connection')
def test_alert_email_profile_connection(profile_id: str, user=require_role('Administrator')):
    with _db() as conn:
        row, _ = _smtp_row_for_profile(conn, _notification_tenant_id(user), profile_id)
    if not row:
        raise HTTPException(status_code=404, detail='SMTP profile not found')
    return _run_smtp_test_connection(row)

@router.post('/alerts/notification-channels/email/profiles/{profile_id}/test')
def test_alert_email_profile(profile_id: str, payload: dict = Body(default={}), user=require_role('Administrator')):
    with _db() as conn:
        row, _ = _smtp_row_for_profile(conn, _notification_tenant_id(user), profile_id)
        if not row:
            raise HTTPException(status_code=404, detail='SMTP profile not found')
        recipient = _test_profile_recipient(payload, user, conn)
    return _run_smtp_test_send(row, recipient, user)

@router.get('/alerts/notification-channels')
def read_alert_notification_channels(user=require_role('Viewer')):
    with _db() as conn:
        local, shared = _smtp_profile_rows(conn, _notification_tenant_id(user))
        eff = local if local else shared
        smtp_row = next((r for r in eff if str(r.get('name') or '').strip().lower() == 'primary'), eff[0] if eff else None)
        cfg = {str(r['platform'] or '').strip().lower(): bool(r['enabled']) for r in conn.execute('SELECT platform, enabled FROM global_notification_channels').fetchall()}
        valid = [r for r in eff if str(r.get('host') or '').strip() and _EMAIL_ADDRESS_RE.fullmatch(str(r.get('from_address') or '').strip())]
        wh = bool((settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip())
        return {'channels': [{'id': 'workspace', 'label': '跟随个人设置', 'configured': True, 'enabled': True}, *[{'id': k, 'label': lbl, 'configured': cfg.get(k, False), 'enabled': cfg.get(k, False)} for k, lbl in (('feishu', '飞书'), ('dingtalk', '钉钉'), ('wechat', '企业微信'))], {'id': 'email', 'label': '邮件', 'configured': bool(valid), 'enabled': any(bool(r.get('enabled')) for r in valid)}, {'id': 'global_webhook', 'label': '全局 Webhook', 'configured': wh, 'enabled': wh}], 'smtp': _safe_smtp_config(smtp_row)}

@router.put('/alerts/notification-channels/email')
def update_alert_email_channel(payload: dict = Body(...), user=require_role('Administrator')):
    tid, vals = _notification_tenant_id(user), _validate_smtp_profile_payload(payload, validate_reply_to=False)
    with _db() as conn:
        ex = conn.execute("SELECT id, password_ciphertext FROM notification_smtp_configs WHERE tenant_id = ? AND name = 'primary' LIMIT 1", (tid,)).fetchone()
        pwd_ct = _resolve_smtp_password_ciphertext(payload, str(ex['password_ciphertext'] or '') if ex else '')
        upd = ('enabled', 'host', 'port', 'security', 'username', 'password_ciphertext', 'from_address', 'from_name', 'reply_to', 'connect_timeout_seconds', 'send_timeout_seconds', 'rate_limit_per_minute', 'updated_by', 'updated_at')
        now, actor = _utc_now_iso(), _actor(user)
        row = conn.execute(
            "INSERT INTO notification_smtp_configs (id, tenant_id, name, enabled, host, port, security, username, password_ciphertext, from_address, from_name, reply_to, connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute, created_by, created_at, updated_by, updated_at) "
            f"VALUES (?, ?, 'primary', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (tenant_id, name) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in upd)} RETURNING {_SMTP_COLS}",
            (str(ex['id']) if ex else f"smtp_{uuid.uuid4().hex[:16]}", tid, vals['enabled'], vals['host'], vals['port'], vals['security'], vals['username'], pwd_ct, vals['from_address'], vals['from_name'], vals['reply_to'], vals['connect_timeout_seconds'], vals['send_timeout_seconds'], vals['rate_limit_per_minute'], actor, now, actor, now),
        ).fetchone()
        conn.commit()
        return _safe_smtp_config(row)

@router.delete('/alerts/notification-channels/email')
def delete_alert_email_channel(user=require_role('Administrator')):
    tid = _notification_tenant_id(user)
    with _db() as conn:
        _upsert_empty_primary_smtp_override(conn, tid, _actor(user), _utc_now_iso())
        conn.commit()
        return _safe_smtp_config(conn.execute(f"SELECT {_SMTP_COLS} FROM notification_smtp_configs WHERE tenant_id = ? AND name = 'primary' LIMIT 1", (tid,)).fetchone())

@router.post('/alerts/notification-channels/email/test-connection')
def test_alert_email_connection(user=require_role('Administrator')):
    with _db() as conn:
        row = _primary_smtp_row(conn, _notification_tenant_id(user))
    if not row:
        raise HTTPException(status_code=400, detail='SMTP is not configured')
    return _run_smtp_test_connection(dict(row))

@router.post('/alerts/notification-channels/email/test')
def test_alert_email_channel(payload: dict = Body(default={}), user=require_role('Administrator')):
    with _db() as conn:
        row = _primary_smtp_row(conn, _notification_tenant_id(user))
        if not row:
            raise HTTPException(status_code=400, detail='SMTP is not configured')
        rec = str(payload.get('recipient') or '').strip() or _lookup_user_email(conn, user, tenant_scoped=False)
        if not _EMAIL_ADDRESS_RE.fullmatch(rec):
            raise HTTPException(status_code=400, detail='recipient must be a valid email address' if payload.get('recipient') is not None else 'Administrator email is not configured')
    return _run_smtp_test_send(row, rec, user)
def _raise_unsupported_metric(exc: alert_rule_service.UnsupportedMetricTypeError) -> None:
    raise HTTPException(status_code=400, detail={'message': str(exc), 'metric_type': exc.metric_type, 'supported_metric_types': exc.supported_metric_types}) from exc
def _mutate_rule(fn, *, payload: dict, user: dict, operation: str, rule_id: str, event_type: str, summary_prefix: str, not_found_check: bool = False) -> dict:
    _verify_alert_rule_approval(payload, user=user, approval_type='alert_rule', operation=operation, rule_id=rule_id)
    try:
        rule = fn()
    except alert_rule_service.UnsupportedMetricTypeError as exc:
        _raise_unsupported_metric(exc)
    except ValueError as exc:
        raise HTTPException(status_code=404 if not_found_check and 'not found' in str(exc).lower() else 400, detail=str(exc))
    _audit(event_type, f"{summary_prefix} {rule['name']}", actor=user.get('username', 'unknown'), role=user.get('role', 'Operator'), target_type='alert_rule', target_id=rule['id'], target_name=rule['name'], details=rule)
    return rule

@router.post('/alerts/rules')
def create_alert_rule(payload: dict = Body(...), user=require_role('Operator')):
    return _mutate_rule(lambda: alert_rule_service.create_rule(payload, tenant_id=_notification_tenant_id(user)), payload=payload, user=user, operation='CREATE', rule_id='', event_type='ALERT_RULE_CREATE', summary_prefix='Created alert rule')

@router.get('/alerts/rules/preview')
def read_alert_rules_preview(user=require_role('Viewer')):
    return alert_rule_service.get_rules_preview()

@router.get('/alerts/rules/history')
def read_alert_rules_history(limit: int = Query(default=20, ge=1, le=100), rule_id: str | None = Query(default=None), user=require_role('Viewer')):
    return {'items': alert_rule_service.list_rule_history(limit=limit, rule_id=rule_id, tenant_id=_notification_tenant_scope(user))}

@router.put('/alerts/rules/{rule_id}')
def update_alert_rules(rule_id: str, payload: dict = Body(...), user=require_role('Operator')):
    return _mutate_rule(lambda: alert_rule_service.update_rule(rule_id, payload, tenant_id=_notification_tenant_scope(user)), payload=payload, user=user, operation='UPDATE', rule_id=rule_id, event_type='ALERT_RULE_UPDATE', summary_prefix='Updated alert rule', not_found_check=True)

@router.delete('/alerts/rules/{rule_id}')
def delete_alert_rule(rule_id: str, approval_token: str | None = Query(default=None), approval_code: str | None = Query(default=None), payload: dict = Body(default={}), user=require_role('Administrator')):
    _verify_alert_rule_approval({**payload, 'approval_token': approval_token, 'approval_code': approval_code}, user=user, approval_type='alert_rule_delete', operation='DELETE', rule_id=rule_id)
    try:
        tid = _notification_tenant_scope(user)
        existing = alert_rule_service.get_rule(rule_id, tenant_id=tid)
        alert_rule_service.delete_rule(rule_id, tenant_id=tid)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    name = existing['name'] if existing else rule_id
    _audit('ALERT_RULE_DELETE', f'Deleted alert rule {name}', actor=user.get('username', 'unknown'), role=user.get('role', 'Administrator'), target_type='alert_rule', target_id=rule_id, target_name=name)
    return {'success': True}
def _normalize_batch_ids(raw_ids: Any, field_name: str, limit: int = 200) -> list[str]:
    if not raw_ids or not isinstance(raw_ids, list):
        raise HTTPException(status_code=400, detail=f'{field_name} is required')
    if len(raw_ids) > limit:
        raise HTTPException(status_code=400, detail=f"Too many {'rule IDs' if field_name == 'rule_ids' else 'alert IDs'} (max {limit})")
    return list(dict.fromkeys(str(i).strip() for i in raw_ids if str(i).strip()))
def _assert_active_tenant_assignee(conn, assignee: str, user: dict | None) -> None:
    tid = _alert_read_tenant(user)
    sql = "SELECT 1 FROM users WHERE username = ? AND status = 'active'"
    if tid is not None:
        sql += ' AND tenant_id = ?'
    if not conn.execute(sql, (assignee, tid) if tid is not None else (assignee,)).fetchone():
        raise HTTPException(status_code=400, detail='Assignee is not an active user in this tenant')
def _batch_alert_action(ids: list[str], user: dict | None, *, sql: str, params_fn, event_type: str, summary_fn, details_fn, precheck=None) -> dict:
    actor = _actor(user)
    with _db() as conn:
        if precheck:
            precheck(conn)
        _assert_alerts_visible_batch(conn, ids, user)
        if not ids:
            return {'success': True, 'updated_count': 0}
        rows = conn.execute(sql, params_fn(actor, _utc_now_iso(), ids)).fetchall()
        _batch_audit(conn, rows, event_type=event_type, actor=actor, role='Operator', target_type='alert', summary_fn=summary_fn, details_fn=details_fn, device_col='device_id')
        conn.commit()
        return {'success': True, 'updated_count': len(rows)}
def _run_batch_rule_op(payload: dict, user: dict, *, approval_type: str, operation: str, role: str, count_key: str, sql: str, params_fn, event_type: str, summary_fn, details_fn, precheck=None) -> dict:
    ids = _normalize_batch_ids(payload.get('rule_ids'), 'rule_ids')
    _verify_alert_rule_approval(payload, user=user, approval_type=approval_type, operation=operation)
    actor, urole = user.get('username', 'unknown'), user.get('role', role)
    with _db() as conn:
        tid = _notification_tenant_id(user)
        if not ids: return {'success': True, count_key: 0}
        if precheck: precheck(conn, tid, ids)
        rows = conn.execute(sql, params_fn(actor, _utc_now_iso(), tid, ids)).fetchall()
        _batch_audit(conn, rows, event_type=event_type, actor=actor, role=urole, target_type='alert_rule', summary_fn=summary_fn, details_fn=details_fn)
        conn.commit()
        return {'success': True, count_key: len(rows)}

@router.post('/alerts/rules/batch-toggle')
def batch_toggle_alert_rules(payload: dict = Body(...), user=require_role('Operator')):
    if (enabled := payload.get('enabled')) is None: raise HTTPException(status_code=400, detail='enabled is required')
    def _precheck(conn, tid, ids):
        if bool(enabled) and (unsup := conn.execute("SELECT name FROM alert_rules WHERE tenant_id = ? AND id = ANY(?) AND metric_type LIKE 'srv_%' ORDER BY name", (tid, ids)).fetchall()):
            raise HTTPException(status_code=400, detail=f"Rules without an alert executor cannot be enabled: {', '.join(str(r['name'] or '') for r in unsup)}")
    return _run_batch_rule_op(
        payload, user, approval_type='alert_rule', operation='TOGGLE', role='Operator', count_key='updated_count',
        sql='UPDATE alert_rules SET enabled = ?, updated_by = ?, updated_at = ? WHERE tenant_id = ? AND id = ANY(?) RETURNING id, name',
        params_fn=lambda a, now, tid, ids: (1 if enabled else 0, a, now, tid, ids), event_type='ALERT_RULE_UPDATE',
        summary_fn=lambda r: f"{'Enabled' if enabled else 'Disabled'} alert rule {r['name']}", details_fn=lambda _r: {'enabled': bool(enabled), 'batch': True}, precheck=_precheck,
    )

@router.post('/alerts/rules/batch-delete')
def batch_delete_alert_rules(payload: dict = Body(...), user=require_role('Administrator')):
    return _run_batch_rule_op(
        payload, user, approval_type='alert_rule_delete', operation='DELETE', role='Administrator', count_key='deleted_count',
        sql='DELETE FROM alert_rules WHERE tenant_id = ? AND id = ANY(?) RETURNING id, name',
        params_fn=lambda _a, _now, tid, ids: (tid, ids), event_type='ALERT_RULE_DELETE',
        summary_fn=lambda r: f"Batch deleted alert rule {r['name']}", details_fn=lambda _r: {'batch': True},
    )

@router.post('/alerts/batch-resolve')
def batch_resolve_alerts(payload: dict = Body(...), user=require_role('Operator')):
    ids, note = _normalize_batch_ids(payload.get('alert_ids'), 'alert_ids'), str(payload.get('note') or '').strip()
    return _batch_alert_action(
        ids, user,
        sql="UPDATE alert_events SET workflow_status = 'resolved', resolved_at = ?, note = CASE WHEN ? != '' THEN ? ELSE note END, updated_at = ? WHERE id = ANY(?) AND resolved_at IS NULL RETURNING id, title, device_id, dedupe_key",
        params_fn=lambda _a, now, i: (now, note, note, now, i),
        event_type='ALERT_RESOLVE', summary_fn=lambda r: f'Batch resolved alert {r["title"]}',
        details_fn=lambda r: {'workflow_status': 'resolved', 'dedupe_key': r['dedupe_key'], 'note': note, 'batch': True},
    )

@router.post('/alerts/batch-ack')
def batch_acknowledge_alerts(payload: dict = Body(...), user=require_role('Operator')):
    next_st = (payload.get('status') or 'acknowledged').strip().lower()
    if next_st not in {'acknowledged', 'investigating'}:
        raise HTTPException(status_code=400, detail='Unsupported status')
    return _batch_alert_action(
        _normalize_batch_ids(payload.get('alert_ids'), 'alert_ids'), user,
        sql="UPDATE alert_events SET workflow_status = ?, ack_by = ?, ack_at = COALESCE(ack_at, ?), updated_at = ? WHERE id = ANY(?) AND resolved_at IS NULL AND LOWER(BTRIM(workflow_status)) <> 'suppressed' RETURNING id, title, device_id, dedupe_key",
        params_fn=lambda actor, now, i: (next_st, actor, now, now, i),
        event_type='ALERT_ACK', summary_fn=lambda r: f'Batch acknowledged alert {r["title"]}',
        details_fn=lambda r: {'workflow_status': next_st, 'dedupe_key': r['dedupe_key'], 'batch': True},
    )

@router.post('/alerts/batch-assign')
def batch_assign_alerts(payload: dict = Body(...), user=require_role('Operator')):
    assignee = (payload.get('assignee') or '').strip()
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')
    return _batch_alert_action(
        _normalize_batch_ids(payload.get('alert_ids'), 'alert_ids'), user,
        precheck=lambda c: _assert_active_tenant_assignee(c, assignee, user),
        sql='UPDATE alert_events SET assignee = ?, updated_at = ? WHERE id = ANY(?) RETURNING id, title, device_id, dedupe_key',
        params_fn=lambda _a, now, i: (assignee, now, i),
        event_type='ALERT_ASSIGN', summary_fn=lambda r: f'Batch assigned alert {r["title"]} to {assignee}',
        details_fn=lambda r: {'assignee': assignee, 'dedupe_key': r['dedupe_key'], 'batch': True},
    )

@router.get('/alerts/{alert_id}')
def get_alert_detail(alert_id: str, user=require_role('Viewer')):
    with _db() as conn:
        tp, tparams = _alert_tenant_predicate(user, conn=conn)
        tf = f' AND {tp}' if tp else ''
        row = conn.execute(
            f'SELECT a.id, a.dedupe_key, a.source, a.severity, a.title, a.message, a.device_id, a.interface_name, a.created_at, a.resolved_at, a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at, d.hostname, d.ip_address, d.site_id, d.site FROM alert_events a LEFT JOIN devices d ON d.id = a.device_id WHERE a.id = ?{tf}',
            (alert_id, *tparams),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')
        item = _row_to_alert(row)
        tl = conn.execute(f'SELECT id, dedupe_key, severity, title, message, created_at, resolved_at, workflow_status, assignee, ack_by, ack_at, note, updated_at FROM alert_events a WHERE dedupe_key = ?{tf} ORDER BY created_at DESC LIMIT 30', (item['dedupe_key'], *tparams)).fetchall()
        return {'item': item, 'timeline': [_row_to_alert(r) for r in tl], 'deliveries': _list_alert_deliveries(conn, alert_id)}
def _load_visible_alert(conn, alert_id: str, user: dict | None):
    predicate, params = _alert_tenant_predicate(user, conn=conn)
    row = conn.execute(
        f'SELECT a.id, a.title, a.device_id, a.dedupe_key, a.resolved_at, a.workflow_status '
        f'FROM alert_events a WHERE a.id = ? AND {predicate} FOR UPDATE OF a', (alert_id, *params),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Alert not found')
    return row

@router.post('/alerts/{alert_id}/resolve')
def resolve_alert(alert_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    actor, note = _actor(user), str(payload.get('note') or '').strip()
    with _db() as conn:
        row = _load_visible_alert(conn, alert_id, user)
        if row['resolved_at']:
            return {'success': True, 'already_resolved': True}
        now = _utc_now_iso()
        conn.execute("UPDATE alert_events SET workflow_status = 'resolved', resolved_at = ?, note = CASE WHEN ? != '' THEN ? ELSE note END, updated_at = ? WHERE id = ?", (now, note, note, now, alert_id))
        conn.execute("INSERT INTO alert_activity (id, alert_id, event_type, from_state, to_state, actor_id, created_at) VALUES (?, ?, 'RESOLVED', ?, 'resolved', ?, ?)",
                     (f'act-{uuid.uuid4().hex[:16]}', alert_id, _normalize_workflow_status(dict(row)), actor, now))
        conn.commit()
        _audit_alert('ALERT_RESOLVE', f'Manually resolved alert {row["title"]}', actor, alert_id, row, details={'workflow_status': 'resolved', 'dedupe_key': row['dedupe_key'], 'note': note})
        return {'success': True}

@router.post('/alerts/{alert_id}/ack')
def acknowledge_alert(alert_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    actor, next_st = _actor(user), (payload.get('status') or 'acknowledged').strip().lower()
    if next_st not in {'acknowledged', 'investigating'}:
        raise HTTPException(status_code=400, detail='Unsupported status')
    with _db() as conn:
        row = _load_visible_alert(conn, alert_id, user)
        if row['resolved_at'] or _normalize_workflow_status(dict(row)) == 'suppressed':
            raise HTTPException(status_code=400, detail='Resolved or suppressed alerts cannot be acknowledged')
        now = _utc_now_iso()
        conn.execute('UPDATE alert_events SET workflow_status = ?, ack_by = ?, ack_at = COALESCE(ack_at, ?), updated_at = ? WHERE id = ?', (next_st, actor, now, now, alert_id))
        conn.execute("INSERT INTO alert_activity (id,alert_id,event_type,from_state,to_state,actor_id,created_at) VALUES (?,?, 'ACKNOWLEDGED',?,?,?,?)",
                     (f'act-{uuid.uuid4().hex[:16]}', alert_id, _normalize_workflow_status(dict(row)), next_st, actor, now))
        conn.commit()
        _audit_alert('ALERT_ACK', f'Acknowledged alert {row["title"]}', actor, alert_id, row, details={'workflow_status': next_st, 'dedupe_key': row['dedupe_key']})
        return {'success': True}

@router.post('/alerts/{alert_id}/assign')
def assign_alert(alert_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    assignee = (payload.get('assignee') or '').strip()
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')
    actor = _actor(user)
    with _db() as conn:
        row = _load_visible_alert(conn, alert_id, user)
        _assert_active_tenant_assignee(conn, assignee, user)
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')
        conn.execute('UPDATE alert_events SET assignee = ?, updated_at = ? WHERE id = ?', (assignee, _utc_now_iso(), alert_id))
        conn.commit()
        _audit_alert('ALERT_ASSIGN', f'Assigned alert {row["title"]} to {assignee}', actor, alert_id, row, details={'assignee': assignee, 'dedupe_key': row['dedupe_key']})
        return {'success': True}

@router.post('/alerts/{alert_id}/note')
def update_alert_note(alert_id: str, payload: dict = Body(default={}), user=require_role('Operator')):
    note, actor = str(payload.get('note') or '').strip(), _actor(user)
    with _db() as conn:
        row = _load_visible_alert(conn, alert_id, user)
        conn.execute('UPDATE alert_events SET note = ?, updated_at = ? WHERE id = ?', (note, _utc_now_iso(), alert_id))
        conn.commit()
        _audit_alert('ALERT_NOTE', f'Updated note for alert {row["title"]}', actor, alert_id, row, severity='low', details={'note': note, 'dedupe_key': row['dedupe_key']})
        return {'success': True}

@router.post('/alerts/webhook/grafana')
def receive_grafana_alert_webhook(payload: dict = Body(...)):
    from services.monitoring_notification_outbox_service import enqueue_alert_deliveries
    alerts = list(payload.get('alerts') or []) or ([payload] if ('title' in payload or 'ruleName' in payload) else [])
    batch_size, processed, feishu_en = 500, [], bool(os.environ.get('FEISHU_WEBHOOK_URL', '').strip())
    with _db() as conn:
        try:
            for offset in range(0, len(alerts), batch_size):
                records = []
                for raw in alerts[offset:offset + batch_size]:
                    st_raw, labels, ann, now_utc = str(raw.get('status') or payload.get('status') or 'firing').lower(), raw.get('labels') or payload.get('commonLabels') or {}, raw.get('annotations') or payload.get('commonAnnotations') or {}, _utc_now_iso()
                    title = ann.get('summary') or labels.get('alertname') or payload.get('title') or 'Grafana 监控告警'
                    rsev, obj, ri = str(labels.get('severity') or 'major').lower(), labels.get('hostname') or labels.get('instance') or labels.get('device') or labels.get('device_id') or '-', str(labels.get('instance') or '')
                    ip = labels.get('ip_address') or labels.get('ip') or (ri.split(':')[0] if ':' in ri else ri) or '-'
                    ident = str(raw.get('fingerprint') or '').strip() or '|'.join((str(labels.get('alertname') or title), str(obj), str(ip)))
                    records.append({'is_resolved': st_raw in {'resolved', 'ok'}, 'labels': labels, 'title': title, 'severity': 'critical' if rsev in {'critical', 'crit', 'fatal', 'p1'} else 'warning' if rsev in {'warning', 'warn', 'medium', 'p3'} else 'major', 'object_name': obj, 'ip_address': ip, 'message': ann.get('description') or ann.get('message') or ann.get('summary') or f'Grafana 告警规则触发：{title}', 'starts_at': str(raw.get('startsAt') or raw.get('starts_at') or now_utc), 'now_utc': now_utc, 'dedupe_key': f"grafana:{hashlib.sha256(ident.encode('utf-8')).hexdigest()[:32]}", 'supplied_device_id': str(labels.get('device_id') or '').strip(), 'supplied_hostname': str(labels.get('hostname') or labels.get('device') or '').strip(), 'ip_lookup': str(ip or '').strip()})
                conds, dparams = [], []
                for col, vals in (('id', sorted({r['supplied_device_id'] for r in records if r['supplied_device_id']})), ('hostname', sorted({r['supplied_hostname'] for r in records if r['supplied_hostname']})), ('ip_address', sorted({r['ip_lookup'] for r in records if r['ip_lookup'] not in {'', '-'}}))):
                    if vals: conds.append(f'{col} = ANY(?)'); dparams.append(vals)
                dev_by_id, dev_by_host, dev_by_ip = {}, {}, {}
                if conds:
                    for row in conn.execute(f"SELECT id, tenant_id, hostname, ip_address FROM devices WHERE {' OR '.join(conds)}", tuple(dparams)).fetchall():
                        d = dict(row); dev_by_id.setdefault(str(d.get('id') or ''), d)
                        if h := str(d.get('hostname') or '').strip(): dev_by_host.setdefault(h, d)
                        if i := str(d.get('ip_address') or '').strip(): dev_by_ip.setdefault(i, d)
                ex_by_dk: dict[str, list[dict[str, Any]]] = {}
                for row in conn.execute('SELECT id, dedupe_key, created_at, workflow_status FROM alert_events WHERE dedupe_key IN (SELECT UNNEST(?::text[])) AND resolved_at IS NULL ORDER BY dedupe_key, created_at ASC, id ASC', (list(dict.fromkeys(r['dedupe_key'] for r in records)),)).fetchall():
                    ex_by_dk.setdefault(str(row['dedupe_key']), []).append(dict(row))
                new_rows, act_upds, res_upds, act_rows, deliv_specs = {}, {}, {}, [], []
                for rec in records:
                    dk, starts_at, now_utc = rec['dedupe_key'], rec['starts_at'], rec['now_utc']
                    dev = (dev_by_id.get(rec['supplied_device_id']) if rec['supplied_device_id'] else None) or (dev_by_host.get(rec['supplied_hostname']) if rec['supplied_hostname'] else None) or (dev_by_ip.get(rec['ip_lookup']) if rec['ip_lookup'] not in {'', '-'} else None)
                    tid, active_rows = str((dev['tenant_id'] if dev else None) or 'tenant-default'), ex_by_dk.setdefault(dk, [])
                    ex, ev_kind, aid, first_occ = (active_rows[0] if active_rows else None), None, None, starts_at
                    if rec['is_resolved']:
                        if ex:
                            aid, first_occ = str(ex['id']), str(ex.get('created_at') or starts_at)
                            if aid in new_rows: new_rows[aid][8:10], new_rows[aid][11] = [now_utc, 'resolved'], now_utc
                            else: res_upds[aid] = (aid, now_utc, now_utc)
                            active_rows.pop(0); ev_kind = 'resolved'
                    elif ex:
                        aid, first_occ = str(ex['id']), str(ex.get('created_at') or starts_at)
                        if aid in new_rows: new_rows[aid][2:5], new_rows[aid][11] = [rec['severity'], rec['title'], rec['message']], now_utc
                        else: act_upds[aid] = (aid, rec['severity'], rec['title'], rec['message'], now_utc)
                    else:
                        aid = str(uuid.uuid4())
                        new_rows[aid] = [aid, dk, rec['severity'], rec['title'], rec['message'], str(dev['id']) if dev else None, rec['labels'].get('ifName') or rec['labels'].get('interface') or '', starts_at, None, 'open', '', now_utc]
                        active_rows.append({'id': aid, 'created_at': starts_at, 'workflow_status': 'open'}); active_rows.sort(key=lambda r: (str(r.get('created_at') or ''), str(r.get('id') or ''))); ev_kind = 'active'
                    q_chs = []
                    if ev_kind:
                        act_rows.append((f"aact_{uuid.uuid4().hex[:16]}", aid, 'OPENED' if ev_kind == 'active' else 'RESOLVED', None if ev_kind == 'active' else 'open', 'open' if ev_kind == 'active' else 'resolved', json.dumps({'source': 'grafana_alert', 'dedupe_key': dk}, ensure_ascii=False), now_utc))
                        ad = {'alert_id': aid, 'tenant_id': tid, 'title': rec['title'], 'object_name': rec['object_name'], 'ip_address': rec['ip_address'], 'status': 'resolved' if ev_kind == 'resolved' else 'active', 'severity': rec['severity'], 'message': rec['message'], 'first_occurrence': first_occ, 'last_occurrence': now_utc, 'event_kind': ev_kind, 'destination_key': dk, 'lang': 'zh'}
                        deliv_specs.append((f'{aid}:workspace:{ev_kind}', 'workspace', ad)); q_chs.append('workspace')
                        if feishu_en: deliv_specs.append((f'{aid}:grafana_feishu:{ev_kind}', 'grafana_feishu', ad)); q_chs.append('grafana_feishu')
                    processed.append({'title': rec['title'], 'dedupe_key': dk, 'status': 'resolved' if rec['is_resolved'] else 'active', 'alert_id': aid, 'queued_channels': q_chs})
                for sql, rows, tmpl in (
                    ('INSERT INTO alert_events (id, dedupe_key, source, severity, title, message, device_id, interface_name, created_at, resolved_at, workflow_status, note, updated_at) VALUES %s', [tuple(r) for r in new_rows.values()], "(%s, %s, 'grafana_alert', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"),
                    ('UPDATE alert_events AS existing SET severity = incoming.severity, title = incoming.title, message = incoming.message, updated_at = incoming.updated_at FROM (VALUES %s) AS incoming(id, severity, title, message, updated_at) WHERE existing.id = incoming.id', list(act_upds.values()), '(%s, %s, %s, %s, %s)'),
                    ("UPDATE alert_events AS existing SET resolved_at = incoming.resolved_at, workflow_status = 'resolved', updated_at = incoming.updated_at FROM (VALUES %s) AS incoming(id, resolved_at, updated_at) WHERE existing.id = incoming.id", list(res_upds.values()), '(%s, %s, %s)'),
                    ('INSERT INTO alert_activity (id, alert_id, event_type, from_state, to_state, metadata_json, created_at) VALUES %s', act_rows, '(%s, %s, %s, %s, %s, %s::jsonb, %s)'),
                ):
                    if rows: _batch_values(conn, sql, rows, template=tmpl, page_size=batch_size)
                if deliv_specs: enqueue_alert_deliveries(deliv_specs, connection=conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return {'status': 'ok', 'received_count': len(alerts), 'processed': processed}