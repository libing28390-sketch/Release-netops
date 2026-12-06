import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from fastapi import APIRouter, Body, HTTPException, Query, Depends
from core.rbac import require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from core.config import settings
from core.crypto import decrypt_credential, encrypt_credential
from services.config_approval_service import (
    approval_manifest_hash,
    consume_approval,
    verify_code,
)
from database import get_db_connection
from services import alert_maintenance_service
from services import alert_rule_service
from services.audit_service import log_audit_event
from services.alert_control_service import AlertState, check_no_data, compute_health, correlate_alerts, detect_storm, suppress_dependency_alerts, transition_state
from services import notification_service
from services.rack_scope_service import RackScope, allowed_resource_scope, device_scope_predicate, enforce_device_site_scope


router = APIRouter()
_EMAIL_ADDRESS_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _verify_alert_rule_approval(
    payload: dict,
    user: dict,
    approval_type: str = 'alert_rule',
    *,
    operation: str,
    rule_id: str = '',
):
    approval_token = (payload.get("approval_token") or "").strip()
    approval_code = (payload.get("approval_code") or "").strip()
    if not approval_token or not approval_code:
        raise HTTPException(status_code=400, detail='此规则变更必须提供有效审批凭证')
    try:
        manifest = alert_rule_service.build_alert_rule_approval_manifest(
            payload,
            tenant_id=_notification_tenant_id(user),
            requester_id=str(user.get('user_id') or user.get('id') or ''),
            expected_operation=operation,
            route_rule_id=rule_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    binding_hash = approval_manifest_hash(manifest)
    ok, err = verify_code(
        approval_token,
        approval_code,
        requester_id=str(user.get('user_id') or ''),
        requester_username=str(user.get('username') or ''),
        expected_approval_type=approval_type,
        expected_binding_hash=binding_hash,
    )
    if not ok:
        raise HTTPException(status_code=403, detail=err)
    if not consume_approval(
        approval_token,
        requester_id=str(user.get('user_id') or ''),
        expected_approval_type=approval_type,
        expected_binding_hash=binding_hash,
    ):
        raise HTTPException(status_code=403, detail='审批令牌与当前操作不匹配或已被使用')


def _normalize_workflow_status(row: dict) -> str:
    status = str(row.get('workflow_status') or '').strip().lower()
    if row.get('resolved_at'):
        return 'resolved'
    if status in {'acknowledged', 'investigating', 'suppressed'}:
        return status
    return 'open'


_ALERT_DEDUPE_METRIC_TYPES = {
    'cpu_high': 'cpu',
    'mem_high': 'memory',
    'if_util': 'interface_util',
    'if_down': 'interface_down',
    'interconnect_down': 'interconnect_down',
    'temp_high': 'temperature_high',
    'snmp_unreachable': 'snmp_unreachable',
    'fan_failure': 'fan_failure',
    'psu_failure': 'power_supply_failure',
    'if_error_rate': 'interface_error_rate_high',
    'if_flap': 'interface_flap',
    'lldp_neighbor_lost': 'lldp_neighbor_lost',
    'bgp_neighbor_down': 'bgp_neighbor_down',
    'ospf_neighbor_down': 'ospf_neighbor_down',
    'bfd_session_down': 'bfd_session_down',
    'dev_offline': 'device_offline',
    'system_resource': 'system_resource',
}


def _alert_metric_type(dedupe_key: str | None) -> str:
    prefix = str(dedupe_key or '').split(':', 1)[0].strip().lower()
    return _ALERT_DEDUPE_METRIC_TYPES.get(prefix, prefix or 'unknown')


def _alert_collector_source(metric_type: str) -> str:
    if metric_type in {
        'cpu', 'memory', 'interface_util', 'interface_down', 'interconnect_down',
        'temperature_high', 'snmp_unreachable', 'fan_failure',
        'power_supply_failure', 'interface_error_rate_high', 'interface_flap',
    }:
        return 'snmp'
    if metric_type in {'bgp_neighbor_down', 'bfd_session_down'}:
        return 'snmp'
    if metric_type == 'ospf_neighbor_down':
        return 'snmp_cli_fallback'
    if metric_type == 'lldp_neighbor_lost':
        return 'ssh_cli'
    if metric_type in {'ping_unreachable', 'device_offline'}:
        return 'icmp_tcp'
    if metric_type == 'system_resource':
        return 'system'
    return 'unknown'


def _row_to_alert(row) -> dict:
    item = dict(row)
    item['workflow_status'] = _normalize_workflow_status(item)
    item['metric_type'] = _alert_metric_type(item.get('dedupe_key'))
    item['collector_source'] = _alert_collector_source(item['metric_type'])
    created_at = item.get('created_at')
    resolved_at = item.get('resolved_at')
    duration_seconds = None
    try:
        start_dt = datetime.fromisoformat(created_at.replace('Z', '+00:00')) if created_at else None
        end_dt = datetime.fromisoformat(resolved_at.replace('Z', '+00:00')) if resolved_at else datetime.now(timezone.utc)
        if start_dt:
            duration_seconds = max(0, int((end_dt - start_dt).total_seconds()))
    except Exception:
        duration_seconds = None
    item['duration_seconds'] = duration_seconds
    item['is_open'] = resolved_at is None
    item['note'] = item.get('note') or ''
    return item


def _alert_read_tenant(user: dict | None) -> str | None:
    """Return the caller tenant filter (disabled in single-organization mode)."""
    return tenant_scope_for_user(user)


def _alert_resource_scope(conn, user: dict | None) -> RackScope:
    if not isinstance(user, dict):
        return RackScope()
    return allowed_resource_scope(conn, user, 'asset', 'view')


def _alert_scope_device_filter(scope: RackScope, alias: str = 'd') -> tuple[str, tuple[Any, ...]]:
    predicate, params = device_scope_predicate(scope, device_alias=alias)
    clauses = [predicate] if predicate else []
    values = list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return ' AND '.join(clauses), tuple(values)


def _alert_tenant_predicate(
    user: dict | None,
    alias: str = 'a',
    *,
    conn=None,
    scope: RackScope | None = None,
) -> tuple[str, tuple[Any, ...]]:
    """Return the device/site/group visibility predicate for alert rows."""
    owned_connection = conn is None and scope is None and isinstance(user, dict)
    scope_conn = get_db_connection() if owned_connection else conn
    try:
        resolved_scope = scope or (
            _alert_resource_scope(scope_conn, user) if scope_conn is not None else RackScope()
        )
        device_filter, device_params = _alert_scope_device_filter(resolved_scope, 'alert_scope_device')
        full_scope = (
            resolved_scope.tenant_id is None
            and resolved_scope.site_ids is None
            and resolved_scope.device_group_ids is None
        )
        exists_filter = f"alert_scope_device.id = {alias}.device_id"
        if device_filter:
            exists_filter += f' AND {device_filter}'
        if full_scope:
            # Preserve global/system alerts for callers that can see the whole
            # asset inventory. Restricted scopes require a visible device.
            return (
                f"({alias}.device_id IS NULL OR EXISTS (SELECT 1 FROM devices alert_scope_device "
                f"WHERE {exists_filter}))",
                device_params,
            )
        return (
            f"EXISTS (SELECT 1 FROM devices alert_scope_device WHERE {exists_filter})",
            device_params,
        )
    finally:
        if owned_connection and scope_conn is not None:
            scope_conn.close()


def _assert_alert_visible(conn, alert_id: str, user: dict | None) -> None:
    predicate, params = _alert_tenant_predicate(user, conn=conn)
    row = conn.execute(
        f"SELECT 1 FROM alert_events a WHERE a.id = ? AND {predicate}",
        (alert_id, *params),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Alert not found')


@router.get('/alerts/{alert_id}/activity')
def list_alert_activity(alert_id: str, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), user=require_role("Viewer")):
    """Return metadata-only state transitions for one alert."""
    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        rows = conn.execute(
            "SELECT id, alert_id, event_type, actor_id, from_state, to_state, note, metadata_json, created_at FROM alert_activity WHERE alert_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (alert_id, limit, offset),
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item['metadata'] = json.loads(item.pop('metadata_json') or '{}')
            except Exception:
                item['metadata'] = {}
            items.append(item)
        return {'items': items, 'alert_id': alert_id, 'limit': limit, 'offset': offset}
    except HTTPException:
        raise
    except Exception:
        # Keep the endpoint compatible with installations before m0105.
        return {'items': [], 'alert_id': alert_id, 'limit': limit, 'offset': offset}
    finally:
        conn.close()


def _list_alert_deliveries(conn, alert_id: str, limit: int = 100) -> dict:
    try:
        rows = conn.execute(
            """
            SELECT id, delivery_id, alert_id, tenant_id, channel, event_kind,
                   attempt_no, status, error_code, error_summary, provider_class,
                   recipient_count, started_at, finished_at, created_at
            FROM alert_delivery_attempts
            WHERE alert_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (alert_id, limit),
        ).fetchall()
    except HTTPException:
        raise
    except Exception:
        return {'items': [], 'summary': {}}
    items = [dict(row) for row in rows]
    latest: dict[str, dict] = {}
    for item in items:
        channel = str(item.get('channel') or 'unknown')
        latest.setdefault(channel, item)
    return {
        'items': items,
        'summary': {
            channel: {
                'status': item.get('status'),
                'event_kind': item.get('event_kind'),
                'attempt_no': item.get('attempt_no'),
                'error_code': item.get('error_code') or '',
                'recipient_count': item.get('recipient_count') or 0,
                'created_at': item.get('created_at'),
            }
            for channel, item in latest.items()
        },
    }


@router.get('/alerts/{alert_id}/deliveries')
def list_alert_deliveries(alert_id: str, limit: int = Query(default=100, ge=1, le=500), user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        row = conn.execute('SELECT id FROM alert_events WHERE id = ?', (alert_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')
        return {'alert_id': alert_id, **_list_alert_deliveries(conn, alert_id, limit)}
    finally:
        conn.close()


@router.get('/alerts/{alert_id}/correlations')
def list_alert_correlations(alert_id: str, limit: int = Query(default=100, ge=1, le=500), user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        rows = conn.execute(
            "SELECT id, alert_id, root_alert_id, correlation_type, confidence, evidence_json, created_at FROM alert_correlations WHERE alert_id = ? ORDER BY confidence DESC, created_at DESC LIMIT ?",
            (alert_id, limit),
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item['evidence'] = json.loads(item.pop('evidence_json') or '[]')
            except Exception:
                item['evidence'] = []
            items.append(item)
        return {'items': items, 'alert_id': alert_id}
    except HTTPException:
        raise
    except Exception:
        return {'items': [], 'alert_id': alert_id}
    finally:
        conn.close()


@router.get('/alerts/storms')
def list_alert_storms(limit: int = Query(default=50, ge=1, le=200), status: str = Query(default='open'), user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        tenant_id = _alert_read_tenant(user)
        if tenant_id is None:
            rows = conn.execute(
                "SELECT id, tenant_id, fingerprint, window_start, window_end, alert_count, site_count, type_count, status, metadata_json FROM alert_storms WHERE status = ? ORDER BY window_start DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, tenant_id, fingerprint, window_start, window_end, alert_count, site_count, type_count, status, metadata_json FROM alert_storms WHERE status = ? AND tenant_id = ? ORDER BY window_start DESC LIMIT ?",
                (status, tenant_id, limit),
            ).fetchall()
        return {'items': [dict(row) for row in rows]}
    except Exception:
        return {'items': []}
    finally:
        conn.close()


@router.post('/alerts/dry-run')
def alert_rule_dry_run(payload: dict = Body(...)):
    """Evaluate lifecycle policy without changing alert_events or notifications."""
    state = AlertState(state=str(payload.get('state') or 'OK'))
    transition = transition_state(
        state,
        breached=bool(payload.get('breached', False)),
        for_seconds=int(payload.get('for_seconds') or 0),
        recovery_threshold=int(payload.get('recovery_threshold') or 1),
        recovery_seconds=int(payload.get('recovery_seconds') or 0),
    )
    return {
        'state': transition.state,
        'emit': transition.emit,
        'event': transition.event,
        'reason': transition.reason,
        'counters': {'breach_count': state.breach_count, 'recovery_count': state.recovery_count},
        'side_effects': [],
    }


@router.post('/alerts/analyze-batch')
def analyze_alert_batch(payload: dict = Body(...)):
    """Return explainable correlation/suppression/storm results without writes."""
    alerts = payload.get('alerts') if isinstance(payload.get('alerts'), list) else []
    edges = payload.get('edges') if isinstance(payload.get('edges'), list) else []
    correlations = correlate_alerts(alerts)
    suppressed = suppress_dependency_alerts(alerts, edges)
    storm = detect_storm(alerts, count_threshold=int(payload.get('storm_threshold') or 20))
    return {'alerts': suppressed, 'correlations': correlations, 'storm': storm, 'external_calls': 0}


def _parse_optional_timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail='last_sample_at must be an ISO timestamp') from exc


@router.post('/alerts/health/evaluate')
def evaluate_alert_health(payload: dict = Body(...)):
    """Evaluate health/no-data evidence without creating an alert or probing out."""
    return {
        'health': compute_health(
            icmp=payload.get('icmp'),
            snmp=payload.get('snmp'),
            ssh=payload.get('ssh'),
        ),
        'no_data': check_no_data(
            _parse_optional_timestamp(payload.get('last_sample_at')),
            threshold_seconds=int(payload.get('no_data_seconds') or 300),
        ),
        'external_calls': 0,
    }


@router.get('/alerts/silences')
def list_alert_silences(status: str = Query(default='active'), limit: int = Query(default=100, ge=1, le=500), user=require_role("Viewer")):
    """List notification silences separately from scheduled maintenance."""
    conn = get_db_connection()
    try:
        now = _utc_now_iso()
        conn.execute("UPDATE alert_silences SET status = 'expired' WHERE status = 'active' AND ends_at < ?", (now,))
        params: list = []
        where_parts: list[str] = []
        if status != 'all':
            where_parts.append("status = ?")
            params.append(status)
        tenant_id = _alert_read_tenant(user)
        if tenant_id is not None:
            where_parts.append("tenant_id = ?")
            params.append(tenant_id)
        where = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        rows = conn.execute(
            f"SELECT id, tenant_id, scope_json, reason, starts_at, ends_at, created_by, status FROM alert_silences {where} ORDER BY starts_at DESC LIMIT ?",
            tuple([*params, limit]),
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item['scope'] = json.loads(item.pop('scope_json') or '{}')
            except (TypeError, ValueError):
                item['scope'] = {}
            items.append(item)
        conn.commit()
        return {'items': items}
    except Exception as exc:
        raise HTTPException(status_code=503, detail='Alert silence storage is not available') from exc
    finally:
        conn.close()


@router.post('/alerts/silences')
def create_alert_silence(payload: dict = Body(...), user=require_role("Operator")):
    """Create a temporary notification silence; raw alert state is preserved."""
    reason = str(payload.get('reason') or '').strip()
    if not reason:
        raise HTTPException(status_code=400, detail='reason is required')
    scope = payload.get('scope') if isinstance(payload.get('scope'), dict) else {}
    starts_at = str(payload.get('starts_at') or _utc_now_iso())
    ends_at = str(payload.get('ends_at') or '')
    if not ends_at:
        raise HTTPException(status_code=400, detail='ends_at is required')
    try:
        start_dt = datetime.fromisoformat(starts_at.replace('Z', '+00:00'))
        end_dt = datetime.fromisoformat(ends_at.replace('Z', '+00:00'))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        if start_dt >= end_dt:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(status_code=422, detail='ends_at must be later than starts_at') from exc
    silence_id = f"silence_{uuid.uuid4().hex[:16]}"
    now = _utc_now_iso()
    created_by = str(user.get('username') or 'system')[:128] if isinstance(user, dict) else 'system'
    tenant_id = tenant_id_for_write(user=user)
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO alert_silences (id, tenant_id, scope_json, reason, starts_at, ends_at, created_by, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (silence_id, tenant_id, json.dumps(scope, ensure_ascii=False), reason, starts_at, ends_at, created_by, now),
        )
        conn.commit()
        return {'id': silence_id, 'tenant_id': tenant_id, 'scope': scope, 'reason': reason, 'starts_at': starts_at, 'ends_at': ends_at, 'created_by': created_by, 'status': 'active', 'created_at': now}
    except Exception as exc:
        raise HTTPException(status_code=503, detail='Alert silence storage is not available') from exc
    finally:
        conn.close()


@router.post('/alerts/silences/{silence_id}/expire')
def expire_alert_silence(silence_id: str, payload: dict = Body(default={} ), user=require_role("Operator")):
    conn = get_db_connection()
    try:
        tenant_id = _alert_read_tenant(user)
        if tenant_id is None:
            result = conn.execute("UPDATE alert_silences SET status = 'expired' WHERE id = ? AND status = 'active'", (silence_id,))
        else:
            result = conn.execute("UPDATE alert_silences SET status = 'expired' WHERE id = ? AND tenant_id = ? AND status = 'active'", (silence_id, tenant_id))
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail='Active silence not found')
        conn.commit()
        return {'success': True, 'id': silence_id, 'status': 'expired', 'actor': payload.get('actor_username') or 'system'}
    finally:
        conn.close()


@router.get('/alerts/summary')
def get_alert_summary(site_id: str = 'all', user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        now = datetime.now(timezone.utc)
        since_24h = (now - timedelta(hours=24)).replace(microsecond=0).isoformat()
        resource_scope = _alert_resource_scope(conn, user)
        resource_predicate, resource_params = _alert_tenant_predicate(
            user, conn=conn, scope=resource_scope,
        )
        site_value = str(site_id or 'all').strip() or 'all'
        site_predicate = ''
        site_params: tuple[Any, ...] = ()
        if site_value.lower() != 'all':
            site = enforce_device_site_scope(conn, user, site_value, action='view', resource_type='asset')
            site_predicate = '''EXISTS (
                SELECT 1
                  FROM devices alert_summary_site_device
                  LEFT JOIN physical_assets alert_summary_site_asset
                    ON alert_summary_site_asset.id = alert_summary_site_device.asset_id
                 WHERE alert_summary_site_device.id = a.device_id
                   AND (
                     COALESCE(NULLIF(alert_summary_site_asset.site_id, ''),
                              NULLIF(alert_summary_site_device.site_id, '')) = ?
                     OR (
                       COALESCE(NULLIF(alert_summary_site_asset.site_id, ''),
                                NULLIF(alert_summary_site_device.site_id, '')) IS NULL
                       AND alert_summary_site_device.site IN (?, ?)
                     )
                   )
            )'''
            site_params = (
                site_value,
                str(site.get('site_name') or ''),
                str(site.get('site_code') or ''),
            )

        visibility_clauses = [resource_predicate]
        if site_predicate:
            visibility_clauses.append(site_predicate)
        visibility_sql = ' AND '.join(visibility_clauses)
        visibility_params = (*resource_params, *site_params)

        def scoped_where(condition: str) -> str:
            return f"WHERE {condition} AND {visibility_sql}"

        # Compute all counters in one caller-scoped scan. Dashboard polling must
        # not rescan alert history once for every summary card during a storm.
        counts = conn.execute(
            f'''
            SELECT
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed') AS open_count,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'critical') AS critical_open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'major') AS major_open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed' AND LOWER(a.severity) = 'warning') AS warning_open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'acknowledged') AS acknowledged_open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'suppressed') AS suppressed_open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.assignee IS NOT NULL AND a.assignee != '') AS assigned_open,
                COUNT(*) FILTER (WHERE a.created_at >= ?) AS alerts_24h,
                COUNT(*) FILTER (WHERE a.resolved_at IS NOT NULL AND a.resolved_at >= ?) AS resolved_24h
            FROM alert_events a
            {scoped_where('1 = 1')}
            ''',
            (since_24h, since_24h, *visibility_params),
        ).fetchone()
        mttr_rows = conn.execute(
            f'''
            SELECT a.created_at, a.resolved_at FROM alert_events a
            {scoped_where('a.resolved_at IS NOT NULL AND a.resolved_at >= ?')}
            ORDER BY resolved_at DESC
            LIMIT 200
            ''',
            tuple([since_24h, *visibility_params]),
        ).fetchall()
        mttr_minutes = []
        for row in mttr_rows:
            try:
                created_dt = datetime.fromisoformat(str(row['created_at']).replace('Z', '+00:00'))
                resolved_dt = datetime.fromisoformat(str(row['resolved_at']).replace('Z', '+00:00'))
                mttr_minutes.append(max(0, (resolved_dt - created_dt).total_seconds() / 60.0))
            except Exception:
                continue
        ack_rows = conn.execute(
            f'''
            SELECT a.created_at, a.ack_at FROM alert_events a
            {scoped_where('a.ack_at IS NOT NULL')}
            ORDER BY ack_at DESC
            LIMIT 200
            '''
            , tuple(visibility_params)
        ).fetchall()
        mtta_minutes = []
        for row in ack_rows:
            try:
                created_dt = datetime.fromisoformat(str(row['created_at']).replace('Z', '+00:00'))
                ack_dt = datetime.fromisoformat(str(row['ack_at']).replace('Z', '+00:00'))
                mtta_minutes.append(max(0, (ack_dt - created_dt).total_seconds() / 60.0))
            except Exception:
                continue
        return {
            **{key: int(counts[key]) for key in (
                'open_count', 'critical_open', 'major_open', 'warning_open',
                'acknowledged_open', 'suppressed_open', 'assigned_open',
                'alerts_24h', 'resolved_24h',
            )},
            'avg_mttr_minutes': round(sum(mttr_minutes) / len(mttr_minutes), 1) if mttr_minutes else None,
            'avg_mtta_minutes': round(sum(mtta_minutes) / len(mtta_minutes), 1) if mtta_minutes else None,
            'scope': {
                'site_id': site_value,
                'kind': 'site' if site_value.lower() != 'all' else 'all_authorized_sites',
            },
            'as_of': now.replace(microsecond=0).isoformat(),
        }
    finally:
        conn.close()


@router.get('/alerts')
def list_alerts(
    status: str = Query(default='open'),
    severity: str = Query(default='all'),
    notification_status: str = Query(default='all'),
    search: str = Query(default=''),
    site: str = Query(default='all'),
    site_id: str = 'all',
    assignee: str = Query(default='all'),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    created_from: str = Query(default='', description='Filter alerts created on or after this ISO timestamp'),
    created_to: str = Query(default='', description='Filter alerts created on or before this ISO timestamp'),
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        where = []
        params = []
        resource_scope = _alert_resource_scope(conn, user)
        tenant_predicate, tenant_params = _alert_tenant_predicate(
            user,
            conn=conn,
            scope=resource_scope,
        )
        if tenant_predicate:
            where.append(tenant_predicate)
            params.extend(tenant_params)

        status_value = (status or 'open').lower()
        if status_value == 'open':
            where.append('a.resolved_at IS NULL AND COALESCE(a.workflow_status, \'open\') = \'open\'')
        elif status_value == 'unresolved':
            where.append("a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') != 'suppressed'")
        elif status_value == 'acknowledged':
            where.append("a.resolved_at IS NULL AND a.workflow_status = 'acknowledged'")
        elif status_value == 'investigating':
            where.append("a.resolved_at IS NULL AND a.workflow_status = 'investigating'")
        elif status_value == 'suppressed':
            where.append("a.resolved_at IS NULL AND a.workflow_status = 'suppressed'")
        elif status_value == 'resolved':
            where.append('a.resolved_at IS NOT NULL')
        elif status_value == 'all_active':
            where.append('a.resolved_at IS NULL')

        severity_value = (severity or 'all').lower()
        if severity_value != 'all':
            where.append('LOWER(a.severity) = ?')
            params.append(severity_value)

        notification_status_value = (notification_status or 'all').strip().lower()
        if notification_status_value != 'all':
            if notification_status_value not in {'succeeded', 'retrying', 'failed', 'skipped', 'sending'}:
                raise HTTPException(status_code=400, detail='Unsupported notification_status')
            where.append(
                "EXISTS (SELECT 1 FROM alert_delivery_attempts da "
                "WHERE da.alert_id = a.id AND da.status = ?)"
            )
            params.append(notification_status_value)

        site_id_value = str(site_id or 'all').strip() or 'all'
        site_scope_predicate = ''
        site_scope_params: tuple[Any, ...] = ()
        if site_id_value.lower() != 'all':
            site_record = enforce_device_site_scope(conn, user, site_id_value, 'view', 'asset')
            site_scope_predicate = '''EXISTS (
                SELECT 1 FROM devices alert_list_site_device
                LEFT JOIN physical_assets alert_list_site_asset
                  ON alert_list_site_asset.id = alert_list_site_device.asset_id
                WHERE alert_list_site_device.id = a.device_id
                  AND (
                    COALESCE(NULLIF(alert_list_site_asset.site_id, ''),
                             NULLIF(alert_list_site_device.site_id, '')) = ?
                    OR (COALESCE(NULLIF(alert_list_site_asset.site_id, ''),
                                 NULLIF(alert_list_site_device.site_id, '')) IS NULL
                        AND alert_list_site_device.site IN (?, ?))
                  )
            )'''
            site_scope_params = (
                site_id_value,
                str(site_record.get('site_name') or ''),
                str(site_record.get('site_code') or ''),
            )
            where.append(site_scope_predicate)
            params.extend(site_scope_params)
        else:
            site_value = (site or 'all').strip()
            if site_value and site_value.lower() != 'all':
                where.append('COALESCE(d.site, \'\') = ?')
                params.append(site_value)

        assignee_value = (assignee or 'all').strip()
        if assignee_value and assignee_value.lower() != 'all':
            if assignee_value == '__unassigned__':
                where.append("(a.assignee IS NULL OR a.assignee = '')")
            else:
                where.append('a.assignee = ?')
                params.append(assignee_value)

        search_value = (search or '').strip()
        if search_value:
            q = f"%{search_value}%"
            where.append('''(
                a.title LIKE ? OR a.message LIKE ? OR a.dedupe_key LIKE ? OR
                a.interface_name LIKE ? OR COALESCE(d.hostname, '') LIKE ? OR COALESCE(d.ip_address, '') LIKE ?
            )''')
            params.extend([q, q, q, q, q, q])

        created_from_value = (created_from or '').strip()
        if created_from_value:
            where.append('a.created_at >= ?')
            params.append(created_from_value)

        created_to_value = (created_to or '').strip()
        if created_to_value:
            where.append('a.created_at <= ?')
            params.append(created_to_value)

        where_sql = f"WHERE {' AND '.join(where)}" if where else ''
        total = conn.execute(
            f'''
            SELECT COUNT(*) AS c
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            {where_sql}
            ''',
            tuple(params),
        ).fetchone()['c']

        offset = (page - 1) * page_size
        occurrence_predicate, occurrence_params = _alert_tenant_predicate(
            user,
            alias='a2',
            conn=conn,
            scope=resource_scope,
        )
        occurrence_scope_sql = f" AND {occurrence_predicate}" if occurrence_predicate else ""
        rows = conn.execute(
            f'''
            SELECT
                a.id, a.dedupe_key, a.source, a.severity, a.title, a.message,
                a.device_id, a.interface_name, a.created_at, a.resolved_at,
                a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at,
                COALESCE((
                    SELECT da.status FROM alert_delivery_attempts da
                    WHERE da.alert_id = a.id
                    ORDER BY da.created_at DESC
                    LIMIT 1
                ), 'none') AS notification_status,
                d.hostname, d.ip_address, d.site_id, d.site,
                (
                    SELECT COUNT(*) FROM alert_events a2
                    WHERE a2.dedupe_key = a.dedupe_key{occurrence_scope_sql}
                ) AS occurrence_count
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            {where_sql}
            ORDER BY
                CASE WHEN a.resolved_at IS NULL THEN 0 ELSE 1 END ASC,
                CASE LOWER(a.severity)
                    WHEN 'critical' THEN 0
                    WHEN 'major' THEN 1
                    WHEN 'high' THEN 2
                    WHEN 'medium' THEN 3
                    ELSE 4
                END ASC,
                COALESCE(a.updated_at, a.created_at) DESC
            LIMIT ? OFFSET ?
            ''',
            tuple([*occurrence_params, *params, page_size, offset]),
        ).fetchall()

        device_filter, device_filter_params = _alert_scope_device_filter(resource_scope, 'd')
        sites_where = f"WHERE {device_filter} AND site IS NOT NULL AND site != ''" if device_filter else "WHERE site IS NOT NULL AND site != ''"
        sites = conn.execute(
            f"SELECT DISTINCT site FROM devices d {sites_where} ORDER BY site ASC",
            device_filter_params,
        ).fetchall()
        assignees = conn.execute(
            "SELECT DISTINCT a.assignee FROM alert_events a "
            f"WHERE a.assignee IS NOT NULL AND a.assignee != '' AND {tenant_predicate} "
            "ORDER BY a.assignee ASC",
            tenant_params,
        ).fetchall()

        status_scope_clauses = [tenant_predicate] if tenant_predicate else []
        status_scope_params = list(tenant_params)
        if site_scope_predicate:
            status_scope_clauses.append(site_scope_predicate)
            status_scope_params.extend(site_scope_params)
        status_scope_sql = f"WHERE {' AND '.join(status_scope_clauses)}" if status_scope_clauses else ''
        status_row = conn.execute(
            f'''
            SELECT
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') = 'open') AS open,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'acknowledged') AS acknowledged,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'investigating') AS investigating,
                COUNT(*) FILTER (WHERE a.resolved_at IS NULL AND a.workflow_status = 'suppressed') AS suppressed,
                COUNT(*) FILTER (WHERE a.resolved_at IS NOT NULL) AS resolved
            FROM alert_events a
            {status_scope_sql}
            ''',
            tuple(status_scope_params),
        ).fetchone()
        status_counts = {key: int(status_row[key]) for key in (
            'open', 'acknowledged', 'investigating', 'suppressed', 'resolved',
        )}
        status_counts['unresolved'] = status_counts['open'] + status_counts['acknowledged'] + status_counts['investigating']
        status_counts['all_active'] = status_counts['open'] + status_counts['acknowledged'] + status_counts['investigating'] + status_counts['suppressed']
        status_counts['all'] = status_counts['all_active'] + status_counts['resolved']

        return {
            'items': [_row_to_alert(row) for row in rows],
            'total': int(total),
            'page': page,
            'page_size': page_size,
            'filters': {
                'sites': [row['site'] for row in sites],
                'assignees': [row['assignee'] for row in assignees],
            },
            'status_counts': status_counts,
        }
    finally:
        conn.close()


@router.get('/alerts/maintenance-windows')
def read_maintenance_windows(
    status: str = Query(default='all'),
    search: str = Query(default=''),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    return alert_maintenance_service.list_windows_paginated(
        status=status,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post('/alerts/maintenance-windows/preview')
def preview_maintenance_window(payload: dict = Body(...)):
    try:
        return alert_maintenance_service.preview_matches(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post('/alerts/maintenance-windows')
def create_maintenance_window(payload: dict = Body(...)):
    try:
        window = alert_maintenance_service.create_window(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    notify_user_ids = [str(item) for item in (window.get('notify_user_ids') or []) if str(item).strip()]
    user_rows = []
    if notify_user_ids:
        conn = get_db_connection()
        try:
            placeholders = ','.join('?' for _ in notify_user_ids)
            user_rows = conn.execute(
                f'''SELECT id, username, notification_channels, preferred_language FROM users WHERE id IN ({placeholders})''',
                tuple(notify_user_ids),
            ).fetchall()
        finally:
            conn.close()
    alert_maintenance_service.notify_contacts(window, [dict(row) for row in user_rows])
    log_audit_event(
        event_type='ALERT_MAINTENANCE_CREATE',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f"Created maintenance window {window['name']}",
        actor_username=window.get('created_by') or 'system',
        actor_role='Operator',
        target_type='alert_maintenance_window',
        target_id=window['id'],
        target_name=window['name'],
        details={
            'target_ip': window['target_ip'],
            'target_ips': window.get('target_ips') or [],
            'selection_mode': window.get('selection_mode') or 'resources',
            'match_conditions': window.get('match_conditions') or [],
            'starts_at': window['starts_at'],
            'ends_at': window['ends_at'],
            'title_pattern': window['title_pattern'],
            'message_pattern': window['message_pattern'],
            'last_match_count': window['last_match_count'],
        },
    )
    return window


@router.post('/alerts/maintenance-windows/{window_id}/cancel')
def cancel_maintenance_window(window_id: str, payload: dict = Body(default={})):
    actor_username = (payload.get('actor_username') or 'system').strip() or 'system'
    try:
        alert_maintenance_service.cancel_window(window_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    log_audit_event(
        event_type='ALERT_MAINTENANCE_CANCEL',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f'Cancelled maintenance window {window_id}',
        actor_username=actor_username,
        actor_role='Operator',
        target_type='alert_maintenance_window',
        target_id=window_id,
        target_name=window_id,
    )
    return {'success': True}


@router.delete('/alerts/maintenance-windows/{window_id}')
def delete_maintenance_window(window_id: str, actor_username: str = Query(default='system')):
    actor = actor_username.strip() or 'system'
    try:
        alert_maintenance_service.delete_window(window_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    log_audit_event(
        event_type='ALERT_MAINTENANCE_DELETE',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f'Deleted maintenance window {window_id}',
        actor_username=actor,
        actor_role='Operator',
        target_type='alert_maintenance_window',
        target_id=window_id,
        target_name=window_id,
    )
    return {'success': True}


@router.get('/alerts/rules')
def read_alert_rules(
    search: str = Query(default=''),
    enabled: str = Query(default='all'),
    metric_type: str = Query(default='all'),
    category: str = Query(default='all'),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user=require_role("Viewer"),
):
    return alert_rule_service.list_rules_paginated(
        search=search,
        enabled=enabled,
        metric_type=metric_type,
        category=category,
        page=page,
        page_size=page_size,
        tenant_id=_notification_tenant_scope(user),
    )


@router.get('/alerts/rules/catalog')
def read_alert_rule_collection_catalog(user=require_role("Viewer")):
    """Describe each rule's collector and its SNMP-template/OID ownership."""
    return {
        'items': alert_rule_service.list_alert_metric_collections(),
    }


@router.get('/alerts/rules/notification-groups')
def read_alert_rule_notification_groups(user=require_role("Viewer")):
    return {'items': alert_rule_service.list_notification_groups(_notification_tenant_scope(user))}


@router.get('/alerts/rules/scope-catalog')
def read_alert_rule_scope_catalog(
    search: str | None = Query(default=None, max_length=128),
    device_ids: str | None = Query(default=None, max_length=8192),
    user=require_role("Viewer"),
):
    search_query = search if isinstance(search, str) else ''
    selected_id_query = device_ids if isinstance(device_ids, str) else ''
    selected_ids = [value.strip() for value in selected_id_query.split(',') if value.strip()]
    try:
        conn = get_db_connection()
        try:
            scope = _alert_resource_scope(conn, user)
        finally:
            conn.close()
        return alert_rule_service.get_scope_catalog(
            scope.tenant_id,
            search=search_query,
            device_ids=selected_ids,
            site_ids=scope.site_ids,
            device_group_ids=scope.device_group_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _notification_tenant_id(user: dict | None = None) -> str:
    return tenant_id_for_write(user=user)


def _notification_tenant_scope(user: dict | None = None) -> str | None:
    return tenant_scope_for_user(user)


def _safe_smtp_config(row) -> dict:
    if not row:
        return {
            'configured': False,
            'enabled': False,
            'host': '',
            'port': 587,
            'security': 'starttls',
            'username': '',
            'from_address': '',
            'from_name': 'Nexora',
            'reply_to': '',
            'connect_timeout_seconds': 10,
            'send_timeout_seconds': 20,
            'rate_limit_per_minute': 60,
            'has_password': False,
            'updated_at': None,
        }
    item = dict(row)
    return {
        'configured': bool(str(item.get('host') or '').strip() and str(item.get('from_address') or '').strip()),
        'enabled': bool(item.get('enabled')),
        'host': str(item.get('host') or ''),
        'port': int(item.get('port') or 587),
        'security': str(item.get('security') or 'starttls'),
        'username': str(item.get('username') or ''),
        'from_address': str(item.get('from_address') or ''),
        'from_name': str(item.get('from_name') or 'Nexora'),
        'reply_to': str(item.get('reply_to') or ''),
        'connect_timeout_seconds': int(item.get('connect_timeout_seconds') or 10),
        'send_timeout_seconds': int(item.get('send_timeout_seconds') or 20),
        'rate_limit_per_minute': int(item.get('rate_limit_per_minute') or 60),
        'has_password': bool(str(item.get('password_ciphertext') or '').strip()),
        'updated_at': item.get('updated_at'),
    }


def _smtp_profile_targets(row) -> list[dict]:
    raw = row.get('recipient_targets_json') if row else []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or '[]')
        except (TypeError, ValueError):
            raw = []
    if not isinstance(raw, list):
        return []
    result = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = str(item.get('kind') or '').strip().lower()
        value_key = 'group_name' if kind == 'group' else 'user_id' if kind == 'user' else ''
        value = str(item.get(value_key) or '').strip()
        if value and value_key and (kind, value) not in seen:
            result.append({'kind': kind, value_key: value})
            seen.add((kind, value))
    return result


def _is_hidden_smtp_override(row) -> bool:
    item = dict(row or {})
    return (
        str(item.get('tenant_id') or '') != 'tenant-default'
        and str(item.get('name') or '').strip().lower() == 'primary'
        and not bool(item.get('enabled'))
        and not str(item.get('host') or '').strip()
        and not str(item.get('from_address') or '').strip()
        and not str(item.get('password_ciphertext') or '').strip()
        and not _smtp_profile_targets(item)
    )


def _safe_smtp_profile(row, *, inherited: bool = False) -> dict:
    item = dict(row or {})
    targets = _smtp_profile_targets(item)
    host = str(item.get('host') or '')
    from_address = str(item.get('from_address') or '')
    return {
        'id': str(item.get('id') or ''),
        'display_name': str(item.get('display_name') or item.get('name') or 'SMTP'),
        'enabled': bool(item.get('enabled')),
        'host': host,
        'port': int(item.get('port') or 587),
        'security': str(item.get('security') or 'starttls'),
        'username': str(item.get('username') or ''),
        'from_address': from_address,
        'from_name': str(item.get('from_name') or 'Nexora'),
        'reply_to': str(item.get('reply_to') or ''),
        'connect_timeout_seconds': int(item.get('connect_timeout_seconds') or 10),
        'send_timeout_seconds': int(item.get('send_timeout_seconds') or 20),
        'rate_limit_per_minute': int(item.get('rate_limit_per_minute') or 60),
        'has_password': bool(str(item.get('password_ciphertext') or '').strip()),
        'configured': bool(host.strip() and _EMAIL_ADDRESS_RE.fullmatch(from_address)),
        'updated_at': item.get('updated_at'),
        'recipient_targets': targets,
        'inherited': bool(inherited),
        'legacy_primary': str(item.get('name') or '').strip().lower() == 'primary',
    }


def _smtp_profile_rows(conn, tenant_id: str) -> tuple[list[dict], list[dict]]:
    local = [dict(row) for row in conn.execute(
        "SELECT * FROM notification_smtp_configs WHERE tenant_id = ? ORDER BY updated_at DESC, id",
        (tenant_id,),
    ).fetchall()]
    shared = []
    if tenant_id != 'tenant-default':
        shared = [dict(row) for row in conn.execute(
            "SELECT * FROM notification_smtp_configs WHERE tenant_id = 'tenant-default' ORDER BY updated_at DESC, id",
        ).fetchall()]
    return local, shared


def _validate_smtp_profile_payload(payload: dict, existing: dict | None = None) -> dict:
    current = existing or {}
    host = str(payload.get('host', current.get('host', '')) or '').strip()
    from_address = str(payload.get('from_address', current.get('from_address', '')) or '').strip()
    security = str(payload.get('security', current.get('security', 'starttls')) or 'starttls').strip().lower()
    if not host:
        raise HTTPException(status_code=400, detail='SMTP host is required')
    if security not in {'ssl', 'starttls', 'none'}:
        raise HTTPException(status_code=400, detail='security must be ssl, starttls, or none')
    if not _EMAIL_ADDRESS_RE.fullmatch(from_address):
        raise HTTPException(status_code=400, detail='from_address must be a valid email address')
    try:
        port = int(payload.get('port', current.get('port', 465 if security == 'ssl' else 587)) or (465 if security == 'ssl' else 587))
        connect_timeout = int(payload.get('connect_timeout_seconds', current.get('connect_timeout_seconds', 10)) or 10)
        send_timeout = int(payload.get('send_timeout_seconds', current.get('send_timeout_seconds', 20)) or 20)
        rate_limit = int(payload.get('rate_limit_per_minute', current.get('rate_limit_per_minute', 60)) or 60)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail='SMTP numeric fields are invalid') from exc
    if not 1 <= port <= 65535 or not 1 <= connect_timeout <= 120 or not 1 <= send_timeout <= 120 or not 1 <= rate_limit <= 10000:
        raise HTTPException(status_code=400, detail='SMTP numeric fields are out of range')
    reply_to = str(payload.get('reply_to', current.get('reply_to', '')) or '').strip()
    if reply_to and not _EMAIL_ADDRESS_RE.fullmatch(reply_to):
        raise HTTPException(status_code=400, detail='reply_to must be a valid email address')
    return {
        'enabled': bool(payload.get('enabled', current.get('enabled', False))),
        'host': host,
        'port': port,
        'security': security,
        'username': str(payload.get('username', current.get('username', '')) or '').strip(),
        'from_address': from_address,
        'from_name': str(payload.get('from_name', current.get('from_name', 'Nexora')) or 'Nexora').strip()[:120],
        'reply_to': reply_to,
        'connect_timeout_seconds': connect_timeout,
        'send_timeout_seconds': send_timeout,
        'rate_limit_per_minute': rate_limit,
    }


def _validated_recipient_targets(conn, tenant_id: str, value, *, allow_empty: bool = True) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=400, detail='recipient_targets must be an array')
    targets = []
    seen = set()
    tenant_clause = ' AND tenant_id = ?' if TENANT_ISOLATION_ENABLED else ''
    for item in value:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail='recipient_targets items must be objects')
        kind = str(item.get('kind') or '').strip().lower()
        if kind == 'group':
            group_name = str(item.get('group_name') or '').strip()
            if not group_name:
                raise HTTPException(status_code=400, detail='group_name is required')
            exists = conn.execute(
                f"SELECT 1 FROM users WHERE status = 'active' AND group_name = ?{tenant_clause} LIMIT 1",
                (group_name, tenant_id) if TENANT_ISOLATION_ENABLED else (group_name,),
            ).fetchone()
            if not exists:
                raise HTTPException(status_code=400, detail=f'Unknown active user group: {group_name}')
            key = ('group', group_name)
            target = {'kind': 'group', 'group_name': group_name}
        elif kind == 'user':
            user_id = str(item.get('user_id') or '').strip()
            if not user_id:
                raise HTTPException(status_code=400, detail='user_id is required')
            exists = conn.execute(
                f"SELECT 1 FROM users WHERE status = 'active' AND id = ?{tenant_clause} LIMIT 1",
                (user_id, tenant_id) if TENANT_ISOLATION_ENABLED else (user_id,),
            ).fetchone()
            if not exists:
                raise HTTPException(status_code=400, detail=f'Unknown active tenant user: {user_id}')
            key = ('user', user_id)
            target = {'kind': 'user', 'user_id': user_id}
        else:
            raise HTTPException(status_code=400, detail="recipient_targets kind must be 'group' or 'user'")
        if key not in seen:
            targets.append(target)
            seen.add(key)
    if not allow_empty and not targets:
        raise HTTPException(status_code=400, detail='recipient_targets must contain at least one target')
    return targets


def _smtp_row_for_profile(conn, tenant_id: str, profile_id: str) -> tuple[dict | None, bool]:
    local, shared = _smtp_profile_rows(conn, tenant_id)
    local_match = next((row for row in local if str(row.get('id') or '') == profile_id), None)
    if local_match:
        return local_match, False
    if local:
        return None, False
    shared_match = next((row for row in shared if str(row.get('id') or '') == profile_id), None)
    return shared_match, bool(shared_match)


def _save_smtp_profile(payload: dict, user: dict, *, profile_id: str | None = None) -> dict:
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        existing = None
        if profile_id:
            local_match = conn.execute(
                "SELECT * FROM notification_smtp_configs WHERE tenant_id = ? AND id = ? LIMIT 1",
                (tenant_id, profile_id),
            ).fetchone()
            if not local_match:
                inherited_match = conn.execute(
                    "SELECT id FROM notification_smtp_configs WHERE tenant_id = 'tenant-default' AND id = ? LIMIT 1",
                    (profile_id,),
                ).fetchone()
                if inherited_match:
                    raise HTTPException(status_code=403, detail='Inherited SMTP profiles are read-only')
                raise HTTPException(status_code=404, detail='SMTP profile not found')
            existing = dict(local_match)
        values = _validate_smtp_profile_payload(payload, existing)
        if payload.get('recipient_targets') is not None:
            targets = _validated_recipient_targets(
                conn,
                tenant_id,
                payload.get('recipient_targets'),
                allow_empty=bool(existing),
            )
        elif existing:
            targets = _smtp_profile_targets(existing)
        else:
            raise HTTPException(status_code=400, detail='recipient_targets must contain at least one target')
        name = str((existing or {}).get('name') or payload.get('name') or '').strip()
        if not name:
            name = f"smtp_{uuid.uuid4().hex[:16]}"
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', name):
            raise HTTPException(status_code=400, detail='name must contain only letters, numbers, dot, underscore, or hyphen')
        display_name = str(payload.get('display_name', (existing or {}).get('display_name') or name) or name).strip()[:120]
        if not display_name:
            raise HTTPException(status_code=400, detail='display_name is required')
        old_ciphertext = str((existing or {}).get('password_ciphertext') or '')
        password = str(payload.get('password') or '').strip()
        if password:
            try:
                password_ciphertext = encrypt_credential(password) or ''
            except Exception as exc:
                raise HTTPException(status_code=500, detail='SMTP password encryption is unavailable') from exc
        elif bool(payload.get('clear_password', False)):
            password_ciphertext = ''
        else:
            password_ciphertext = old_ciphertext
        now = _utc_now_iso()
        actor = str(user.get('username') or 'system')
        config_id = str((existing or {}).get('id') or f"smtp_{uuid.uuid4().hex[:16]}")
        conn.execute(
            """
            INSERT INTO notification_smtp_configs (
                id, tenant_id, name, display_name, enabled, host, port, security, username,
                password_ciphertext, from_address, from_name, reply_to,
                connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute,
                recipient_targets_json, created_by, created_at, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, name) DO UPDATE SET
                display_name = excluded.display_name, enabled = excluded.enabled,
                host = excluded.host, port = excluded.port, security = excluded.security,
                username = excluded.username, password_ciphertext = excluded.password_ciphertext,
                from_address = excluded.from_address, from_name = excluded.from_name,
                reply_to = excluded.reply_to, connect_timeout_seconds = excluded.connect_timeout_seconds,
                send_timeout_seconds = excluded.send_timeout_seconds,
                rate_limit_per_minute = excluded.rate_limit_per_minute,
                recipient_targets_json = excluded.recipient_targets_json,
                updated_by = excluded.updated_by, updated_at = excluded.updated_at
            """,
            (
                config_id, tenant_id, name, display_name, values['enabled'], values['host'], values['port'],
                values['security'], values['username'], password_ciphertext, values['from_address'],
                values['from_name'], values['reply_to'], values['connect_timeout_seconds'],
                values['send_timeout_seconds'], values['rate_limit_per_minute'],
                json.dumps(targets, ensure_ascii=False), actor, now, actor, now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM notification_smtp_configs WHERE tenant_id = ? AND name = ? LIMIT 1",
            (tenant_id, name),
        ).fetchone()
        return _safe_smtp_profile(row)
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.get('/alerts/notification-channels/email/profiles')
def list_alert_email_profiles(user=require_role('Viewer')):
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        local, shared = _smtp_profile_rows(conn, tenant_id)
        if local:
            return {'items': [_safe_smtp_profile(row) for row in local if not _is_hidden_smtp_override(row)]}
        return {'items': [_safe_smtp_profile(row, inherited=True) for row in shared]}
    finally:
        conn.close()


@router.get('/alerts/notification-channels/email/recipients')
def list_alert_email_recipients(user=require_role('Administrator')):
    tenant_id = _alert_read_tenant(user)
    conn = get_db_connection()
    try:
        tenant_clause = ' AND tenant_id = ?' if tenant_id is not None else ''
        rows = [dict(row) for row in conn.execute(
            """SELECT id, username, display_name, email, group_name
               FROM users WHERE status = 'active'""" + tenant_clause + """
               ORDER BY COALESCE(NULLIF(display_name, ''), username), username""",
            (tenant_id,) if tenant_id is not None else (),
        ).fetchall()]
        groups = {}
        for row in rows:
            name = str(row.get('group_name') or '').strip()
            if name:
                groups[name] = groups.get(name, 0) + 1
        return {
            'groups': [{'name': name, 'member_count': count} for name, count in sorted(groups.items())],
            'users': [
                {
                    'id': str(row.get('id') or ''),
                    'username': str(row.get('username') or ''),
                    'display_name': str(row.get('display_name') or ''),
                    'email': str(row.get('email') or ''),
                    'group_name': str(row.get('group_name') or ''),
                }
                for row in rows
            ],
        }
    finally:
        conn.close()


@router.post('/alerts/notification-channels/email/profiles')
def create_alert_email_profile(payload: dict = Body(...), user=require_role('Administrator')):
    profile = _save_smtp_profile(payload, user)
    log_audit_event(
        event_type='ALERT_EMAIL_PROFILE_CREATE', category='monitoring', severity='medium', status='success',
        summary=f"Created SMTP profile {profile['display_name']}", actor_username=user.get('username', 'system'),
        actor_role=user.get('role', 'Administrator'), target_type='notification_smtp_profile',
        target_id=profile['id'], target_name=profile['display_name'], details={'enabled': profile['enabled']},
    )
    return profile


@router.put('/alerts/notification-channels/email/profiles/{profile_id}')
def update_alert_email_profile(profile_id: str, payload: dict = Body(...), user=require_role('Administrator')):
    profile = _save_smtp_profile(payload, user, profile_id=profile_id)
    log_audit_event(
        event_type='ALERT_EMAIL_PROFILE_UPDATE', category='monitoring', severity='medium', status='success',
        summary=f"Updated SMTP profile {profile['display_name']}", actor_username=user.get('username', 'system'),
        actor_role=user.get('role', 'Administrator'), target_type='notification_smtp_profile',
        target_id=profile['id'], target_name=profile['display_name'], details={'enabled': profile['enabled']},
    )
    return profile


@router.patch('/alerts/notification-channels/email/profiles/{profile_id}/enabled')
def set_alert_email_profile_enabled(profile_id: str, payload: dict = Body(...), user=require_role('Administrator')):
    if not isinstance(payload.get('enabled'), bool):
        raise HTTPException(status_code=400, detail='enabled must be boolean')
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        row, inherited = _smtp_row_for_profile(conn, tenant_id, profile_id)
        if not row:
            raise HTTPException(status_code=404, detail='SMTP profile not found')
        if inherited:
            raise HTTPException(status_code=403, detail='Inherited SMTP profiles are read-only')
        now = _utc_now_iso()
        conn.execute(
            "UPDATE notification_smtp_configs SET enabled = ?, updated_by = ?, updated_at = ? WHERE tenant_id = ? AND id = ?",
            (payload['enabled'], str(user.get('username') or 'system'), now, tenant_id, profile_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM notification_smtp_configs WHERE tenant_id = ? AND id = ?", (tenant_id, profile_id)).fetchone()
        safe_profile = _safe_smtp_profile(updated)
        log_audit_event(
            event_type='ALERT_EMAIL_PROFILE_ENABLED', category='monitoring', severity='medium', status='success',
            summary=f"{'Enabled' if safe_profile['enabled'] else 'Disabled'} SMTP profile {safe_profile['display_name']}",
            actor_username=user.get('username', 'system'), actor_role=user.get('role', 'Administrator'),
            target_type='notification_smtp_profile', target_id=profile_id,
            target_name=safe_profile['display_name'], details={'enabled': safe_profile['enabled']},
        )
        return safe_profile
    finally:
        conn.close()


@router.delete('/alerts/notification-channels/email/profiles/{profile_id}')
def delete_alert_email_profile(profile_id: str, user=require_role('Administrator')):
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        row, inherited = _smtp_row_for_profile(conn, tenant_id, profile_id)
        if not row:
            raise HTTPException(status_code=404, detail='SMTP profile not found')
        if inherited:
            raise HTTPException(status_code=403, detail='Inherited SMTP profiles are read-only')
        deleted_display_name = str(row.get('display_name') or row.get('name') or 'SMTP')
        deleted_enabled = bool(row.get('enabled'))
        shared_exists = bool(conn.execute("SELECT 1 FROM notification_smtp_configs WHERE tenant_id = 'tenant-default' LIMIT 1").fetchone())
        conn.execute("DELETE FROM notification_smtp_configs WHERE tenant_id = ? AND id = ?", (tenant_id, profile_id))
        remaining = conn.execute("SELECT COUNT(*) AS count FROM notification_smtp_configs WHERE tenant_id = ?", (tenant_id,)).fetchone()
        if shared_exists and int(remaining['count'] or 0) == 0:
            now = _utc_now_iso()
            actor = str(user.get('username') or 'system')
            conn.execute(
                """
                INSERT INTO notification_smtp_configs (
                    id, tenant_id, name, display_name, enabled, host, port, security, username,
                    password_ciphertext, from_address, from_name, reply_to,
                    connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute,
                    recipient_targets_json, created_by, created_at, updated_by, updated_at
                ) VALUES (?, ?, 'primary', '默认邮件通道', FALSE, '', 587, 'starttls', '', '', '', 'Nexora', '', 10, 20, 60, '[]'::jsonb, ?, ?, ?, ?)
                ON CONFLICT (tenant_id, name) DO UPDATE SET
                    display_name = '默认邮件通道', enabled = FALSE, host = '', port = 587,
                    security = 'starttls', username = '', password_ciphertext = '', from_address = '',
                    from_name = 'Nexora', reply_to = '', connect_timeout_seconds = 10,
                    send_timeout_seconds = 20, rate_limit_per_minute = 60,
                    recipient_targets_json = '[]'::jsonb, updated_by = excluded.updated_by, updated_at = excluded.updated_at
                """,
                (f"smtp_{uuid.uuid4().hex[:16]}", tenant_id, actor, now, actor, now),
            )
        conn.commit()
        log_audit_event(
            event_type='ALERT_EMAIL_PROFILE_DELETE', category='monitoring', severity='medium', status='success',
            summary=f"Deleted SMTP profile {deleted_display_name}",
            actor_username=user.get('username', 'system'), actor_role=user.get('role', 'Administrator'),
            target_type='notification_smtp_profile', target_id=profile_id,
            target_name=deleted_display_name, details={'enabled': deleted_enabled},
        )
        return {'deleted': True, 'id': profile_id}
    finally:
        conn.close()


def _test_profile_recipient(payload: dict, user: dict, conn) -> str:
    explicit = payload.get('recipient')
    if explicit is not None:
        recipient = str(explicit or '').strip()
        if not _EMAIL_ADDRESS_RE.fullmatch(recipient):
            raise HTTPException(status_code=400, detail='recipient must be a valid email address')
        return recipient
    recipient = str(user.get('email') or '').strip()
    if not recipient and user.get('user_id'):
        tenant_id = _alert_read_tenant(user)
        tenant_clause = ' AND tenant_id = ?' if tenant_id is not None else ''
        params = (user['user_id'], tenant_id) if tenant_id is not None else (user['user_id'],)
        row = conn.execute(
            f"SELECT email FROM users WHERE id = ? AND status = 'active'{tenant_clause}",
            params,
        ).fetchone()
        recipient = str(row['email'] or '').strip() if row else ''
    if not _EMAIL_ADDRESS_RE.fullmatch(recipient):
        raise HTTPException(status_code=400, detail='Administrator email is not configured')
    return recipient


@router.post('/alerts/notification-channels/email/profiles/{profile_id}/test-connection')
def test_alert_email_profile_connection(profile_id: str, user=require_role('Administrator')):
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        row, inherited = _smtp_row_for_profile(conn, tenant_id, profile_id)
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail='SMTP profile not found')
    result = notification_service.test_smtp_connection(row)
    if not result.get('success'):
        raise HTTPException(status_code=502, detail=str(result.get('error_code') or 'smtp_provider_error'))
    return {'success': True, 'connected': bool(result.get('connected')), 'authenticated': bool(result.get('authenticated'))}


@router.post('/alerts/notification-channels/email/profiles/{profile_id}/test')
def test_alert_email_profile(profile_id: str, payload: dict = Body(default={}), user=require_role('Administrator')):
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        row, inherited = _smtp_row_for_profile(conn, tenant_id, profile_id)
        if not row:
            raise HTTPException(status_code=404, detail='SMTP profile not found')
        recipient = _test_profile_recipient(payload, user, conn)
    finally:
        conn.close()
    result = notification_service.send_email(
        row, [recipient], {
            'title': 'Nexora 邮件通道测试',
            'message': f'用户 {user.get("username") or "admin"} 发起了 SMTP 配置测试。',
            'first_occurrence': datetime.now(timezone.utc).isoformat(),
            'last_occurrence': datetime.now(timezone.utc).isoformat(),
        }, test_mode=True,
    )
    if not result.get('success'):
        raise HTTPException(status_code=502, detail=str(result.get('error_code') or 'smtp_provider_error'))
    return {'success': True, 'recipient_count': result.get('recipient_count', 1)}


@router.get('/alerts/notification-channels')
def read_alert_notification_channels(user=require_role('Viewer')):
    """Return channel availability without returning webhook/SMTP secrets."""
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        local_profiles, shared_profiles = _smtp_profile_rows(conn, tenant_id)
        effective_profiles = local_profiles if local_profiles else shared_profiles
        smtp_row = next(
            (row for row in effective_profiles if str(row.get('name') or '').strip().lower() == 'primary'),
            effective_profiles[0] if effective_profiles else None,
        )
        global_rows = conn.execute(
            "SELECT platform, enabled FROM global_notification_channels"
        ).fetchall()
        configured = {str(row['platform'] or '').strip().lower(): bool(row['enabled']) for row in global_rows}
        valid_profiles = [
            row for row in effective_profiles
            if str(row.get('host') or '').strip() and _EMAIL_ADDRESS_RE.fullmatch(str(row.get('from_address') or '').strip())
        ]
        enabled_profiles = [row for row in valid_profiles if bool(row.get('enabled'))]
        return {
            'channels': [
                {'id': 'workspace', 'label': '跟随个人设置', 'configured': True, 'enabled': True},
                {'id': 'feishu', 'label': '飞书', 'configured': configured.get('feishu', False), 'enabled': configured.get('feishu', False)},
                {'id': 'dingtalk', 'label': '钉钉', 'configured': configured.get('dingtalk', False), 'enabled': configured.get('dingtalk', False)},
                {'id': 'wechat', 'label': '企业微信', 'configured': configured.get('wechat', False), 'enabled': configured.get('wechat', False)},
                {'id': 'email', 'label': '邮件', 'configured': bool(valid_profiles), 'enabled': bool(enabled_profiles)},
                {'id': 'global_webhook', 'label': '全局 Webhook', 'configured': bool((settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip()), 'enabled': bool((settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip())},
            ],
            'smtp': _safe_smtp_config(smtp_row),
        }
    finally:
        conn.close()


@router.put('/alerts/notification-channels/email')
def update_alert_email_channel(payload: dict = Body(...), user=require_role('Administrator')):
    """Save tenant SMTP settings; the password is encrypted before persistence."""
    tenant_id = _notification_tenant_id(user)
    host = str(payload.get('host') or '').strip()
    from_address = str(payload.get('from_address') or '').strip()
    security = str(payload.get('security') or 'starttls').strip().lower()
    if not host:
        raise HTTPException(status_code=400, detail='SMTP host is required')
    if security not in {'ssl', 'starttls', 'none'}:
        raise HTTPException(status_code=400, detail='security must be ssl, starttls, or none')
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', from_address):
        raise HTTPException(status_code=400, detail='from_address must be a valid email address')
    try:
        port = int(payload.get('port') or (465 if security == 'ssl' else 587))
        connect_timeout = int(payload.get('connect_timeout_seconds') or 10)
        send_timeout = int(payload.get('send_timeout_seconds') or 20)
        rate_limit = int(payload.get('rate_limit_per_minute') or 60)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail='SMTP numeric fields are invalid') from exc
    if not 1 <= port <= 65535 or not 1 <= connect_timeout <= 120 or not 1 <= send_timeout <= 120 or not 1 <= rate_limit <= 10000:
        raise HTTPException(status_code=400, detail='SMTP numeric fields are out of range')

    conn = get_db_connection()
    try:
        existing = conn.execute(
            "SELECT id, password_ciphertext FROM notification_smtp_configs WHERE tenant_id = ? AND name = 'primary' LIMIT 1",
            (tenant_id,),
        ).fetchone()
        password = str(payload.get('password') or '').strip()
        if password:
            try:
                password_ciphertext = encrypt_credential(password) or ''
            except Exception as exc:
                raise HTTPException(status_code=500, detail='SMTP password encryption is unavailable') from exc
        elif bool(payload.get('clear_password', False)):
            password_ciphertext = ''
        else:
            password_ciphertext = str(existing['password_ciphertext'] or '') if existing else ''
        config_id = str(existing['id']) if existing else f"smtp_{uuid.uuid4().hex[:16]}"
        now = _utc_now_iso()
        conn.execute(
            """
            INSERT INTO notification_smtp_configs (
                id, tenant_id, name, enabled, host, port, security, username,
                password_ciphertext, from_address, from_name, reply_to,
                connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute,
                created_by, created_at, updated_by, updated_at
            ) VALUES (?, ?, 'primary', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, name) DO UPDATE SET
                enabled = excluded.enabled, host = excluded.host, port = excluded.port,
                security = excluded.security, username = excluded.username,
                password_ciphertext = excluded.password_ciphertext,
                from_address = excluded.from_address, from_name = excluded.from_name,
                reply_to = excluded.reply_to,
                connect_timeout_seconds = excluded.connect_timeout_seconds,
                send_timeout_seconds = excluded.send_timeout_seconds,
                rate_limit_per_minute = excluded.rate_limit_per_minute,
                updated_by = excluded.updated_by, updated_at = excluded.updated_at
            """,
            (
                config_id,
                tenant_id,
                bool(payload.get('enabled', False)),
                host,
                port,
                security,
                str(payload.get('username') or '').strip(),
                password_ciphertext,
                from_address,
                str(payload.get('from_name') or 'Nexora').strip()[:120],
                str(payload.get('reply_to') or '').strip(),
                connect_timeout,
                send_timeout,
                rate_limit,
                str(user.get('username') or 'system'),
                now,
                str(user.get('username') or 'system'),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM notification_smtp_configs WHERE tenant_id = ? AND name = 'primary' LIMIT 1",
            (tenant_id,),
        ).fetchone()
        return _safe_smtp_config(row)
    finally:
        conn.close()


@router.delete('/alerts/notification-channels/email')
def delete_alert_email_channel(user=require_role('Administrator')):
    """Clear tenant SMTP settings and credentials without exposing a shared default."""
    tenant_id = _notification_tenant_id(user)
    username = str(user.get('username') or 'system')
    now = _utc_now_iso()
    conn = get_db_connection()
    try:
        # Keep an empty tenant row as an override so deleting tenant settings
        # cannot silently re-enable a shared tenant-default SMTP configuration.
        conn.execute(
            """
            INSERT INTO notification_smtp_configs (
                id, tenant_id, name, display_name, enabled, host, port, security, username,
                password_ciphertext, from_address, from_name, reply_to,
                connect_timeout_seconds, send_timeout_seconds, rate_limit_per_minute,
                recipient_targets_json, created_by, created_at, updated_by, updated_at
            ) VALUES (?, ?, 'primary', '默认邮件通道', FALSE, '', 587, 'starttls', '', '', '', 'Nexora', '', 10, 20, 60, '[]'::jsonb, ?, ?, ?, ?)
            ON CONFLICT (tenant_id, name) DO UPDATE SET
                display_name = '默认邮件通道', enabled = FALSE, host = '', port = 587, security = 'starttls',
                username = '', password_ciphertext = '', from_address = '',
                from_name = 'Nexora', reply_to = '', connect_timeout_seconds = 10,
                send_timeout_seconds = 20, rate_limit_per_minute = 60,
                recipient_targets_json = '[]'::jsonb,
                updated_by = excluded.updated_by, updated_at = excluded.updated_at
            """,
            (f"smtp_{uuid.uuid4().hex[:16]}", tenant_id, username, now, username, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM notification_smtp_configs WHERE tenant_id = ? AND name = 'primary' LIMIT 1",
            (tenant_id,),
        ).fetchone()
        return _safe_smtp_config(row)
    finally:
        conn.close()


@router.post('/alerts/notification-channels/email/test-connection')
def test_alert_email_connection(user=require_role('Administrator')):
    """Check SMTP connection, TLS, and configured credentials without sending email."""
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        local_profiles, shared_profiles = _smtp_profile_rows(conn, tenant_id)
        effective_profiles = local_profiles if local_profiles else shared_profiles
        row = next(
            (profile for profile in effective_profiles if str(profile.get('name') or '').strip().lower() == 'primary'),
            None,
        )
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=400, detail='SMTP is not configured')
    result = notification_service.test_smtp_connection(dict(row))
    if not result.get('success'):
        raise HTTPException(status_code=502, detail=str(result.get('error_code') or 'smtp_provider_error'))
    return {
        'success': True,
        'connected': bool(result.get('connected')),
        'authenticated': bool(result.get('authenticated')),
    }


@router.post('/alerts/notification-channels/email/test')
def test_alert_email_channel(payload: dict = Body(default={}), user=require_role('Administrator')):
    """Send an explicit SMTP test; it is not an alert delivery or history event."""
    tenant_id = _notification_tenant_id(user)
    conn = get_db_connection()
    try:
        local_profiles, shared_profiles = _smtp_profile_rows(conn, tenant_id)
        effective_profiles = local_profiles if local_profiles else shared_profiles
        row = next(
            (profile for profile in effective_profiles if str(profile.get('name') or '').strip().lower() == 'primary'),
            None,
        )
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=400, detail='SMTP is not configured')
    recipient = str(payload.get('recipient') or user.get('email') or '').strip()
    if not recipient and user.get('user_id'):
        conn = get_db_connection()
        try:
            recipient_row = conn.execute('SELECT email FROM users WHERE id = ?', (user['user_id'],)).fetchone()
            recipient = str(recipient_row['email'] or '').strip() if recipient_row else ''
        finally:
            conn.close()
    result = notification_service.send_email(
        dict(row),
        [recipient],
        {
            'title': 'Nexora 邮件通道测试',
            'message': f'用户 {user.get("username") or "admin"} 发起了 SMTP 配置测试。',
            'first_occurrence': datetime.now(timezone.utc).isoformat(),
            'last_occurrence': datetime.now(timezone.utc).isoformat(),
        },
        test_mode=True,
    )
    if not result.get('success'):
        raise HTTPException(status_code=502, detail=str(result.get('error_code') or 'smtp_provider_error'))
    return {'success': True, 'recipient_count': result.get('recipient_count', 1)}


@router.post('/alerts/rules')
def create_alert_rule(payload: dict = Body(...), user=require_role("Operator")):
    actor_username = user.get("username", "unknown")
    _verify_alert_rule_approval(payload, user=user, approval_type='alert_rule', operation='CREATE')
    try:
        rule = alert_rule_service.create_rule(payload, tenant_id=_notification_tenant_id(user))
    except alert_rule_service.UnsupportedMetricTypeError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                'message': str(exc),
                'metric_type': exc.metric_type,
                'supported_metric_types': exc.supported_metric_types,
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    log_audit_event(
        event_type='ALERT_RULE_CREATE',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f"Created alert rule {rule['name']}",
        actor_username=actor_username,
        actor_role=user.get("role", "Operator"),
        target_type='alert_rule',
        target_id=rule['id'],
        target_name=rule['name'],
        details=rule,
    )
    return rule


@router.get('/alerts/rules/preview')
def read_alert_rules_preview(user=require_role("Viewer")):
    return alert_rule_service.get_rules_preview()


@router.get('/alerts/rules/history')
def read_alert_rules_history(limit: int = Query(default=20, ge=1, le=100), rule_id: str | None = Query(default=None), user=require_role("Viewer")):
    return {'items': alert_rule_service.list_rule_history(limit=limit, rule_id=rule_id, tenant_id=_notification_tenant_scope(user))}


@router.put('/alerts/rules/{rule_id}')
def update_alert_rules(rule_id: str, payload: dict = Body(...), user=require_role("Operator")):
    actor_username = user.get("username", "unknown")
    _verify_alert_rule_approval(payload, user=user, approval_type='alert_rule', operation='UPDATE', rule_id=rule_id)
    try:
        rule = alert_rule_service.update_rule(rule_id, payload, tenant_id=_notification_tenant_scope(user))
    except alert_rule_service.UnsupportedMetricTypeError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                'message': str(exc),
                'metric_type': exc.metric_type,
                'supported_metric_types': exc.supported_metric_types,
            },
        ) from exc
    except ValueError as exc:
        status_code = 404 if 'not found' in str(exc).lower() else 400
        raise HTTPException(status_code=status_code, detail=str(exc))
    log_audit_event(
        event_type='ALERT_RULE_UPDATE',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f"Updated alert rule {rule['name']}",
        actor_username=actor_username,
        actor_role=user.get("role", "Operator"),
        target_type='alert_rule',
        target_id=rule['id'],
        target_name=rule['name'],
        details=rule,
    )
    return rule


@router.delete('/alerts/rules/{rule_id}')
def delete_alert_rule(
    rule_id: str,
    approval_token: str | None = Query(default=None),
    approval_code: str | None = Query(default=None),
    payload: dict = Body(default={}),
    user=require_role("Administrator"),
):
    actor_username = user.get("username", "unknown")
    approval_payload = {
        **payload,
        "approval_token": approval_token,
        "approval_code": approval_code,
    }
    _verify_alert_rule_approval(
        approval_payload, user=user, approval_type='alert_rule_delete',
        operation='DELETE', rule_id=rule_id,
    )
    try:
        tenant_id = _notification_tenant_scope(user)
        existing = alert_rule_service.get_rule(rule_id, tenant_id=tenant_id)
        alert_rule_service.delete_rule(rule_id, tenant_id=tenant_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    log_audit_event(
        event_type='ALERT_RULE_DELETE',
        category='monitoring',
        severity='medium',
        status='success',
        summary=f"Deleted alert rule {existing['name'] if existing else rule_id}",
        actor_username=actor_username,
        actor_role=user.get("role", "Administrator"),
        target_type='alert_rule',
        target_id=rule_id,
        target_name=existing['name'] if existing else rule_id,
    )
    return {'success': True}


@router.post('/alerts/rules/batch-toggle')
def batch_toggle_alert_rules(payload: dict = Body(...), user=require_role("Operator")):
    rule_ids = payload.get('rule_ids') or []
    enabled = payload.get('enabled')
    actor_username = user.get("username", "unknown")
    if enabled is None:
        raise HTTPException(status_code=400, detail='enabled is required')
    if not rule_ids or not isinstance(rule_ids, list):
        raise HTTPException(status_code=400, detail='rule_ids is required')
    if len(rule_ids) > 200:
        raise HTTPException(status_code=400, detail='Too many rule IDs (max 200)')

    _verify_alert_rule_approval(payload, user=user, approval_type='alert_rule', operation='TOGGLE')

    conn = get_db_connection()
    try:
        tenant_id = _notification_tenant_id(user)
        if bool(enabled):
            normalized_rule_ids = [str(rid).strip() for rid in rule_ids if str(rid).strip()]
            if normalized_rule_ids:
                placeholders = ','.join('?' for _ in normalized_rule_ids)
                unsupported = conn.execute(
                    f"""
                    SELECT name FROM alert_rules
                    WHERE tenant_id = ? AND id IN ({placeholders}) AND metric_type LIKE 'srv_%'
                    ORDER BY name
                    """,
                    [tenant_id, *normalized_rule_ids],
                ).fetchall()
                if unsupported:
                    names = ', '.join(str(row['name'] or '') for row in unsupported)
                    raise HTTPException(
                        status_code=400,
                        detail=f'Rules without an alert executor cannot be enabled: {names}',
                    )
        now = _utc_now_iso()
        updated = 0
        for rid in rule_ids:
            rid = str(rid).strip()
            if not rid:
                continue
            row = conn.execute('SELECT id, name FROM alert_rules WHERE id = ? AND tenant_id = ?', (rid, tenant_id)).fetchone()
            if not row:
                continue
            conn.execute(
                'UPDATE alert_rules SET enabled = ?, updated_by = ?, updated_at = ? WHERE id = ? AND tenant_id = ?',
                (1 if enabled else 0, actor_username, now, rid, tenant_id),
            )
            updated += 1
            log_audit_event(
                event_type='ALERT_RULE_UPDATE',
                category='monitoring',
                severity='medium',
                status='success',
                summary=f"{'Enabled' if enabled else 'Disabled'} alert rule {row['name']}",
                actor_username=actor_username,
                actor_role=user.get("role", "Operator"),
                target_type='alert_rule',
                target_id=rid,
                target_name=row['name'],
                details={'enabled': bool(enabled), 'batch': True},
                conn=conn,
            )
        conn.commit()
        return {'success': True, 'updated_count': updated}
    finally:
        conn.close()


@router.post('/alerts/rules/batch-delete')
def batch_delete_alert_rules(payload: dict = Body(...), user=require_role("Administrator")):
    rule_ids = payload.get('rule_ids') or []
    actor_username = user.get("username", "unknown")
    if not rule_ids or not isinstance(rule_ids, list):
        raise HTTPException(status_code=400, detail='rule_ids is required')
    if len(rule_ids) > 200:
        raise HTTPException(status_code=400, detail='Too many rule IDs (max 200)')

    _verify_alert_rule_approval(payload, user=user, approval_type='alert_rule_delete', operation='DELETE')

    conn = get_db_connection()
    try:
        tenant_id = _notification_tenant_id(user)
        deleted = 0
        for rid in rule_ids:
            rid = str(rid).strip()
            if not rid:
                continue
            row = conn.execute('SELECT id, name FROM alert_rules WHERE id = ? AND tenant_id = ?', (rid, tenant_id)).fetchone()
            if not row:
                continue
            conn.execute('DELETE FROM alert_rules WHERE id = ? AND tenant_id = ?', (rid, tenant_id))
            deleted += 1
            log_audit_event(
                event_type='ALERT_RULE_DELETE',
                category='monitoring',
                severity='medium',
                status='success',
                summary=f"Batch deleted alert rule {row['name']}",
                actor_username=actor_username,
                actor_role=user.get("role", "Administrator"),
                target_type='alert_rule',
                target_id=rid,
                target_name=row['name'],
                details={'batch': True},
                conn=conn,
            )
        conn.commit()
        return {'success': True, 'deleted_count': deleted}
    finally:
        conn.close()


@router.post('/alerts/batch-ack')
def batch_acknowledge_alerts(payload: dict = Body(...), user=require_role("Operator")):
    alert_ids = payload.get('alert_ids') or []
    actor_username = str(user.get('username') or 'system') if isinstance(user, dict) else 'system'
    next_status = (payload.get('status') or 'acknowledged').strip().lower()
    if next_status not in {'acknowledged', 'investigating'}:
        raise HTTPException(status_code=400, detail='Unsupported status')
    if not alert_ids or not isinstance(alert_ids, list):
        raise HTTPException(status_code=400, detail='alert_ids is required')
    if len(alert_ids) > 200:
        raise HTTPException(status_code=400, detail='Too many alert IDs (max 200)')

    conn = get_db_connection()
    try:
        for aid in alert_ids:
            normalized_id = str(aid).strip()
            if normalized_id:
                _assert_alert_visible(conn, normalized_id, user)
        now = _utc_now_iso()
        updated = 0
        for aid in alert_ids:
            aid = str(aid).strip()
            if not aid:
                continue
            row = conn.execute('SELECT id, title, device_id, dedupe_key, resolved_at FROM alert_events WHERE id = ?', (aid,)).fetchone()
            if not row or row['resolved_at']:
                continue
            conn.execute(
                'UPDATE alert_events SET workflow_status = ?, ack_by = ?, ack_at = COALESCE(ack_at, ?), updated_at = ? WHERE id = ?',
                (next_status, actor_username, now, now, aid),
            )
            updated += 1
            log_audit_event(
                event_type='ALERT_ACK',
                category='monitoring',
                severity='medium',
                status='success',
                summary=f'Batch acknowledged alert {row["title"]}',
                actor_username=actor_username,
                actor_role='Operator',
                target_type='alert',
                target_id=aid,
                target_name=row['title'],
                device_id=row['device_id'],
                details={'workflow_status': next_status, 'dedupe_key': row['dedupe_key'], 'batch': True},
                conn=conn,
            )
        conn.commit()
        return {'success': True, 'updated_count': updated}
    finally:
        conn.close()


@router.post('/alerts/batch-assign')
def batch_assign_alerts(payload: dict = Body(...), user=require_role("Operator")):
    alert_ids = payload.get('alert_ids') or []
    assignee = (payload.get('assignee') or '').strip()
    actor_username = str(user.get('username') or 'system') if isinstance(user, dict) else 'system'
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')
    if not alert_ids or not isinstance(alert_ids, list):
        raise HTTPException(status_code=400, detail='alert_ids is required')
    if len(alert_ids) > 200:
        raise HTTPException(status_code=400, detail='Too many alert IDs (max 200)')

    conn = get_db_connection()
    try:
        tenant_id = _alert_read_tenant(user)
        if tenant_id is not None:
            target_user = conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND status = 'active' AND tenant_id = ? LIMIT 1",
                (assignee, tenant_id),
            ).fetchone()
            if not target_user:
                raise HTTPException(status_code=400, detail='Assignee is not an active user in this tenant')
        for aid in alert_ids:
            normalized_id = str(aid).strip()
            if normalized_id:
                _assert_alert_visible(conn, normalized_id, user)
        now = _utc_now_iso()
        updated = 0
        for aid in alert_ids:
            aid = str(aid).strip()
            if not aid:
                continue
            row = conn.execute('SELECT id, title, device_id, dedupe_key FROM alert_events WHERE id = ?', (aid,)).fetchone()
            if not row:
                continue
            conn.execute(
                'UPDATE alert_events SET assignee = ?, updated_at = ? WHERE id = ?',
                (assignee, now, aid),
            )
            updated += 1
            log_audit_event(
                event_type='ALERT_ASSIGN',
                category='monitoring',
                severity='medium',
                status='success',
                summary=f'Batch assigned alert {row["title"]} to {assignee}',
                actor_username=actor_username,
                actor_role='Operator',
                target_type='alert',
                target_id=aid,
                target_name=row['title'],
                device_id=row['device_id'],
                details={'assignee': assignee, 'dedupe_key': row['dedupe_key'], 'batch': True},
                conn=conn,
            )
        conn.commit()
        return {'success': True, 'updated_count': updated}
    finally:
        conn.close()


@router.get('/alerts/{alert_id}')
def get_alert_detail(alert_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        tenant_predicate, tenant_params = _alert_tenant_predicate(user, conn=conn)
        tenant_filter_sql = f" AND {tenant_predicate}" if tenant_predicate else ""
        row = conn.execute(
            f'''
            SELECT
                a.id, a.dedupe_key, a.source, a.severity, a.title, a.message,
                a.device_id, a.interface_name, a.created_at, a.resolved_at,
                a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at,
                d.hostname, d.ip_address, d.site_id, d.site
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            WHERE a.id = ?{tenant_filter_sql}
            ''',
            (alert_id, *tenant_params),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')

        item = _row_to_alert(row)
        timeline_rows = conn.execute(
            f'''
            SELECT id, dedupe_key, severity, title, message, created_at, resolved_at, workflow_status, assignee, ack_by, ack_at, note, updated_at
            FROM alert_events a
            WHERE dedupe_key = ?{tenant_filter_sql}
            ORDER BY created_at DESC
            LIMIT 30
            ''',
            (item['dedupe_key'], *tenant_params),
        ).fetchall()
        return {
            'item': item,
            'timeline': [_row_to_alert(tl) for tl in timeline_rows],
            'deliveries': _list_alert_deliveries(conn, alert_id),
        }
    finally:
        conn.close()


@router.post('/alerts/{alert_id}/ack')
def acknowledge_alert(alert_id: str, payload: dict = Body(default={}), user=require_role("Operator")):
    actor_username = str(user.get('username') or 'system') if isinstance(user, dict) else 'system'
    next_status = (payload.get('status') or 'acknowledged').strip().lower()
    if next_status not in {'acknowledged', 'investigating'}:
        raise HTTPException(status_code=400, detail='Unsupported status')

    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        row = conn.execute('SELECT * FROM alert_events WHERE id = ?', (alert_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')
        if row['resolved_at']:
            raise HTTPException(status_code=400, detail='Resolved alerts cannot be acknowledged')

        now = _utc_now_iso()
        conn.execute(
            'UPDATE alert_events SET workflow_status = ?, ack_by = ?, ack_at = COALESCE(ack_at, ?), updated_at = ? WHERE id = ?',
            (next_status, actor_username, now, now, alert_id),
        )
        conn.commit()
        log_audit_event(
            event_type='ALERT_ACK',
            category='monitoring',
            severity='medium',
            status='success',
            summary=f'Acknowledged alert {row["title"]}',
            actor_username=actor_username,
            actor_role='Operator',
            target_type='alert',
            target_id=alert_id,
            target_name=row['title'],
            device_id=row['device_id'],
            details={'workflow_status': next_status, 'dedupe_key': row['dedupe_key']},
        )
        return {'success': True}
    finally:
        conn.close()


@router.post('/alerts/{alert_id}/assign')
def assign_alert(alert_id: str, payload: dict = Body(default={}), user=require_role("Operator")):
    assignee = (payload.get('assignee') or '').strip()
    actor_username = str(user.get('username') or 'system') if isinstance(user, dict) else 'system'
    if not assignee:
        raise HTTPException(status_code=400, detail='assignee is required')

    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        tenant_id = _alert_read_tenant(user)
        if tenant_id is not None:
            target_user = conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND status = 'active' AND tenant_id = ? LIMIT 1",
                (assignee, tenant_id),
            ).fetchone()
            if not target_user:
                raise HTTPException(status_code=400, detail='Assignee is not an active user in this tenant')
        row = conn.execute('SELECT * FROM alert_events WHERE id = ?', (alert_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')

        now = _utc_now_iso()
        conn.execute(
            'UPDATE alert_events SET assignee = ?, updated_at = ? WHERE id = ?',
            (assignee, now, alert_id),
        )
        conn.commit()
        log_audit_event(
            event_type='ALERT_ASSIGN',
            category='monitoring',
            severity='medium',
            status='success',
            summary=f'Assigned alert {row["title"]} to {assignee}',
            actor_username=actor_username,
            actor_role='Operator',
            target_type='alert',
            target_id=alert_id,
            target_name=row['title'],
            device_id=row['device_id'],
            details={'assignee': assignee, 'dedupe_key': row['dedupe_key']},
        )
        return {'success': True}
    finally:
        conn.close()


@router.post('/alerts/{alert_id}/note')
def update_alert_note(alert_id: str, payload: dict = Body(default={}), user=require_role("Operator")):
    note = str(payload.get('note') or '').strip()
    actor_username = str(user.get('username') or 'system') if isinstance(user, dict) else 'system'

    conn = get_db_connection()
    try:
        _assert_alert_visible(conn, alert_id, user)
        row = conn.execute('SELECT * FROM alert_events WHERE id = ?', (alert_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Alert not found')

        now = _utc_now_iso()
        conn.execute(
            'UPDATE alert_events SET note = ?, updated_at = ? WHERE id = ?',
            (note, now, alert_id),
        )
        conn.commit()
        log_audit_event(
            event_type='ALERT_NOTE',
            category='monitoring',
            severity='low',
            status='success',
            summary=f'Updated note for alert {row["title"]}',
            actor_username=actor_username,
            actor_role='Operator',
            target_type='alert',
            target_id=alert_id,
            target_name=row['title'],
            device_id=row['device_id'],
            details={'note': note, 'dedupe_key': row['dedupe_key']},
        )
        return {'success': True}
    finally:
        conn.close()


@router.post('/alerts/webhook/grafana')
def receive_grafana_alert_webhook(payload: dict = Body(...)):
    """Persist Grafana lifecycle changes and their delivery intents atomically."""
    import hashlib

    from services.monitoring_notification_outbox_service import enqueue_alert_deliveries

    alerts = list(payload.get('alerts') or [])
    if not alerts and ('title' in payload or 'ruleName' in payload):
        alerts = [payload]

    # Keep each VALUES statement aligned with the outbox service's 500-row
    # bound. This avoids repeating the same prefetch and lifecycle statements
    # every 200 alerts while keeping parameter counts comfortably below the
    # PostgreSQL extended-query limit.
    batch_size = 500
    processed = []
    conn = get_db_connection()
    try:
        for batch_offset in range(0, len(alerts), batch_size):
            raw_batch = alerts[batch_offset:batch_offset + batch_size]
            records: list[dict[str, Any]] = []
            for raw_alert in raw_batch:
                status_raw = str(raw_alert.get('status') or payload.get('status') or 'firing').lower()
                labels = raw_alert.get('labels') or payload.get('commonLabels') or {}
                annotations = raw_alert.get('annotations') or payload.get('commonAnnotations') or {}
                title = (
                    annotations.get('summary')
                    or labels.get('alertname')
                    or payload.get('title')
                    or 'Grafana 监控告警'
                )
                raw_sev = str(labels.get('severity') or 'major').lower()
                if raw_sev in {'critical', 'crit', 'fatal', 'p1'}:
                    severity = 'critical'
                elif raw_sev in {'warning', 'warn', 'medium', 'p3'}:
                    severity = 'warning'
                else:
                    severity = 'major'

                obj = (
                    labels.get('hostname')
                    or labels.get('instance')
                    or labels.get('device')
                    or labels.get('device_id')
                    or '-'
                )
                raw_instance = str(labels.get('instance') or '')
                ip = (
                    labels.get('ip_address')
                    or labels.get('ip')
                    or (raw_instance.split(':')[0] if ':' in raw_instance else raw_instance)
                    or '-'
                )
                message = (
                    annotations.get('description')
                    or annotations.get('message')
                    or annotations.get('summary')
                    or f"Grafana 告警规则触发：{title}"
                )
                starts_at = str(raw_alert.get('startsAt') or raw_alert.get('starts_at') or _utc_now_iso())
                fingerprint = str(raw_alert.get('fingerprint') or '').strip()
                stable_identity = fingerprint or '|'.join((str(labels.get('alertname') or title), str(obj), str(ip)))
                identity_hash = hashlib.sha256(stable_identity.encode('utf-8')).hexdigest()[:32]
                records.append({
                    'is_resolved': status_raw in {'resolved', 'ok'},
                    'labels': labels,
                    'title': title,
                    'severity': severity,
                    'object_name': obj,
                    'ip_address': ip,
                    'message': message,
                    'starts_at': starts_at,
                    'now_utc': _utc_now_iso(),
                    'dedupe_key': f'grafana:{identity_hash}',
                    'supplied_device_id': str(labels.get('device_id') or '').strip(),
                    'supplied_hostname': str(labels.get('hostname') or labels.get('device') or '').strip(),
                    'ip_lookup': str(ip or '').strip(),
                })

            device_ids = sorted({record['supplied_device_id'] for record in records if record['supplied_device_id']})
            hostnames = sorted({record['supplied_hostname'] for record in records if record['supplied_hostname']})
            ips = sorted({record['ip_lookup'] for record in records if record['ip_lookup'] not in {'', '-'}})
            device_conditions = []
            device_params: list[str] = []
            for field, values in (('id', device_ids), ('hostname', hostnames), ('ip_address', ips)):
                if not values:
                    continue
                device_conditions.append(f"{field} IN ({', '.join('?' for _ in values)})")
                device_params.extend(values)
            devices_by_id: dict[str, dict[str, Any]] = {}
            devices_by_hostname: dict[str, dict[str, Any]] = {}
            devices_by_ip: dict[str, dict[str, Any]] = {}
            if device_conditions:
                device_rows = conn.execute(
                    "SELECT id, tenant_id, hostname, ip_address FROM devices WHERE "
                    + ' OR '.join(device_conditions),
                    tuple(device_params),
                ).fetchall()
                for row in device_rows:
                    device = dict(row)
                    devices_by_id.setdefault(str(device.get('id') or ''), device)
                    hostname = str(device.get('hostname') or '').strip()
                    ip_address = str(device.get('ip_address') or '').strip()
                    if hostname:
                        devices_by_hostname.setdefault(hostname, device)
                    if ip_address:
                        devices_by_ip.setdefault(ip_address, device)

            unique_dedupe_keys = list(dict.fromkeys(record['dedupe_key'] for record in records))
            dedupe_placeholders = ', '.join('?' for _ in unique_dedupe_keys)
            existing_rows = conn.execute(
                "SELECT id, dedupe_key, created_at, workflow_status FROM alert_events "
                f"WHERE dedupe_key IN ({dedupe_placeholders}) AND resolved_at IS NULL "
                "ORDER BY dedupe_key, created_at ASC, id ASC",
                tuple(unique_dedupe_keys),
            ).fetchall()
            existing_by_dedupe: dict[str, list[dict[str, Any]]] = {}
            for row in existing_rows:
                existing_by_dedupe.setdefault(str(row['dedupe_key']), []).append(dict(row))

            new_event_rows: dict[str, list[Any]] = {}
            active_update_rows: dict[str, tuple[Any, ...]] = {}
            resolved_update_rows: dict[str, tuple[Any, ...]] = {}
            activity_rows: list[tuple[Any, ...]] = []
            delivery_specs: list[tuple[str, str, dict[str, Any]]] = []
            feishu_enabled = bool(os.environ.get('FEISHU_WEBHOOK_URL', '').strip())

            for record in records:
                labels = record['labels']
                dedupe_key = record['dedupe_key']
                starts_at = record['starts_at']
                now_utc = record['now_utc']

                device_row = (
                    devices_by_id.get(record['supplied_device_id'])
                    if record['supplied_device_id'] else None
                )
                if not device_row and record['supplied_hostname']:
                    device_row = devices_by_hostname.get(record['supplied_hostname'])
                if not device_row and record['ip_lookup'] not in {'', '-'}:
                    device_row = devices_by_ip.get(record['ip_lookup'])
                resolved_device_id = str(device_row['id']) if device_row else None
                tenant_id = str((device_row['tenant_id'] if device_row else None) or 'tenant-default')

                active_rows = existing_by_dedupe.setdefault(dedupe_key, [])
                existing = active_rows[0] if active_rows else None
                lifecycle_event = None
                alert_id = None
                first_occurrence = starts_at
                if record['is_resolved']:
                    if existing:
                        alert_id = str(existing['id'])
                        first_occurrence = str(existing.get('created_at') or starts_at)
                        if alert_id in new_event_rows:
                            event_row = new_event_rows[alert_id]
                            event_row[8] = now_utc
                            event_row[9] = 'resolved'
                            event_row[11] = now_utc
                        else:
                            resolved_update_rows[alert_id] = (alert_id, now_utc, now_utc)
                        active_rows.pop(0)
                        lifecycle_event = 'resolved'
                elif existing:
                    alert_id = str(existing['id'])
                    first_occurrence = str(existing.get('created_at') or starts_at)
                    if alert_id in new_event_rows:
                        event_row = new_event_rows[alert_id]
                        event_row[2] = record['severity']
                        event_row[3] = record['title']
                        event_row[4] = record['message']
                        event_row[11] = now_utc
                    else:
                        active_update_rows[alert_id] = (
                            alert_id,
                            record['severity'],
                            record['title'],
                            record['message'],
                            now_utc,
                        )
                else:
                    alert_id = str(uuid.uuid4())
                    event_row = [
                        alert_id,
                        dedupe_key,
                        record['severity'],
                        record['title'],
                        record['message'],
                        resolved_device_id,
                        labels.get('ifName') or labels.get('interface') or '',
                        starts_at,
                        None,
                        'open',
                        '',
                        now_utc,
                    ]
                    new_event_rows[alert_id] = event_row
                    active_rows.append({'id': alert_id, 'created_at': starts_at, 'workflow_status': 'open'})
                    active_rows.sort(key=lambda row: (str(row.get('created_at') or ''), str(row.get('id') or '')))
                    lifecycle_event = 'active'

                if lifecycle_event:
                    activity_rows.append((
                        f"aact_{uuid.uuid4().hex[:16]}",
                        alert_id,
                        'OPENED' if lifecycle_event == 'active' else 'RESOLVED',
                        None if lifecycle_event == 'active' else 'open',
                        'open' if lifecycle_event == 'active' else 'resolved',
                        json.dumps({'source': 'grafana_alert', 'dedupe_key': dedupe_key}, ensure_ascii=False),
                        now_utc,
                    ))
                    alert_data = {
                        'alert_id': alert_id,
                        'tenant_id': tenant_id,
                        'title': record['title'],
                        'object_name': record['object_name'],
                        'ip_address': record['ip_address'],
                        'status': 'resolved' if lifecycle_event == 'resolved' else 'active',
                        'severity': record['severity'],
                        'message': record['message'],
                        'first_occurrence': first_occurrence,
                        'last_occurrence': now_utc,
                        'event_kind': lifecycle_event,
                        'destination_key': dedupe_key,
                        'lang': 'zh',
                    }
                    delivery_specs.append((
                        f'{alert_id}:workspace:{lifecycle_event}',
                        'workspace',
                        alert_data,
                    ))
                    queued_channels = ['workspace']
                    if feishu_enabled:
                        delivery_specs.append((
                            f'{alert_id}:grafana_feishu:{lifecycle_event}',
                            'grafana_feishu',
                            alert_data,
                        ))
                        queued_channels.append('grafana_feishu')
                else:
                    queued_channels = []

                processed.append({
                    'title': record['title'],
                    'dedupe_key': dedupe_key,
                    'status': 'resolved' if record['is_resolved'] else 'active',
                    'alert_id': alert_id,
                    'queued_channels': queued_channels,
                })

            def execute_values(statement: str, rows: list[tuple[Any, ...]], row_template: str) -> None:
                for offset in range(0, len(rows), batch_size):
                    batch = rows[offset:offset + batch_size]
                    values_sql = ', '.join(row_template for _ in batch)
                    parameters = tuple(value for row in batch for value in row)
                    conn.execute(statement.format(values_sql=values_sql), parameters)

            if new_event_rows:
                execute_values(
                    '''INSERT INTO alert_events (
                           id, dedupe_key, source, severity, title, message,
                           device_id, interface_name, created_at, resolved_at,
                           workflow_status, note, updated_at
                       ) VALUES {values_sql}''',
                    list(new_event_rows.values()),
                    "(?, ?, 'grafana_alert', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                )
            if active_update_rows:
                execute_values(
                    '''UPDATE alert_events AS existing
                          SET severity = incoming.severity,
                              title = incoming.title,
                              message = incoming.message,
                              updated_at = incoming.updated_at
                         FROM (VALUES {values_sql}) AS incoming(id, severity, title, message, updated_at)
                        WHERE existing.id = incoming.id''',
                    list(active_update_rows.values()),
                    '(?, ?, ?, ?, ?)',
                )
            if resolved_update_rows:
                execute_values(
                    '''UPDATE alert_events AS existing
                          SET resolved_at = incoming.resolved_at,
                              workflow_status = 'resolved',
                              updated_at = incoming.updated_at
                         FROM (VALUES {values_sql}) AS incoming(id, resolved_at, updated_at)
                        WHERE existing.id = incoming.id''',
                    list(resolved_update_rows.values()),
                    '(?, ?, ?)',
                )
            if activity_rows:
                execute_values(
                    '''INSERT INTO alert_activity
                           (id, alert_id, event_type, from_state, to_state, metadata_json, created_at)
                       VALUES {values_sql}''',
                    activity_rows,
                    '(?, ?, ?, ?, ?, ?::jsonb, ?)',
                )
            if delivery_specs:
                enqueue_alert_deliveries(delivery_specs, connection=conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        'status': 'ok',
        'received_count': len(alerts),
        'processed': processed,
    }
