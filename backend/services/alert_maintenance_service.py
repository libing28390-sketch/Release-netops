import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services import notification_service
from services import alert_rule_service
from core.config import settings
VALID_SELECTION_MODES = {'conditions', 'resources'}
VALID_CONDITION_LOGICS = {'all', 'any', 'none'}
VALID_CONDITION_FIELDS = {'alert_description', 'alert_ip', 'alert_level'}
VALID_CONDITION_OPERATORS = {'contains', 'equals', 'not_contains', 'not_equals', 'regex'}
_DEDUPE_METRIC_TYPES = {
    'cpu_high': 'cpu', 'mem_high': 'memory', 'if_util': 'interface_util',
    'if_down': 'interface_down', 'interconnect_down': 'interconnect_down',
    'temp_high': 'temperature_high', 'snmp_unreachable': 'snmp_unreachable',
    'fan_failure': 'fan_failure', 'psu_failure': 'power_supply_failure',
    'if_error_rate': 'interface_error_rate_high', 'if_flap': 'interface_flap',
    'lldp_neighbor_lost': 'lldp_neighbor_lost', 'bgp_neighbor_down': 'bgp_neighbor_down',
    'ospf_neighbor_down': 'ospf_neighbor_down', 'bfd_session_down': 'bfd_session_down',
    'dev_offline': 'ping_unreachable',
}

def _metric_type_from_dedupe_key(dedupe_key: str) -> str:
    prefix = str(dedupe_key or '').split(':', 1)[0].strip().lower()
    return _DEDUPE_METRIC_TYPES.get(prefix, prefix or 'snmp_unreachable')

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _safe_json_loads(value: Any, fallback: Any) -> Any:
    if value in (None, ''):
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return fallback

def _normalize_runtime_status(row: dict[str, Any], now_iso: str | None = None) -> str:
    status = str(row.get('status') or 'scheduled').lower()
    if status == 'cancelled':
        return 'cancelled'
    starts_at = str(row.get('starts_at') or '').strip()
    ends_at = str(row.get('ends_at') or '').strip()
    if not starts_at or not ends_at:
        return status or 'scheduled'
    now_dt = datetime.fromisoformat((now_iso or utc_now_iso()).replace('Z', '+00:00'))
    start_dt = datetime.fromisoformat(starts_at.replace('Z', '+00:00'))
    end_dt = datetime.fromisoformat(ends_at.replace('Z', '+00:00'))
    if now_dt < start_dt:
        return 'scheduled'
    if now_dt > end_dt:
        return 'expired'
    return 'active'

def _normalize_target_ips(raw: Any, fallback_ip: str = '') -> list[str]:
    values = raw if isinstance(raw, list) else _safe_json_loads(raw, [])
    items: list[str] = []
    seen = set()
    for item in values:
        value = str(item or '').strip()
        if value and value not in seen:
            seen.add(value)
            items.append(value)
    fallback = str(fallback_ip or '').strip()
    if fallback and fallback not in items:
        items.append(fallback)
    return items

def _normalize_match_conditions(raw: Any) -> list[dict[str, str]]:
    values = raw if isinstance(raw, list) else _safe_json_loads(raw, [])
    conditions: list[dict[str, str]] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        field = str(item.get('field') or '').strip()
        operator = str(item.get('operator') or '').strip()
        value = str(item.get('value') or '').strip()
        if field not in VALID_CONDITION_FIELDS or operator not in VALID_CONDITION_OPERATORS:
            continue
        conditions.append({'field': field, 'operator': operator, 'value': value})
    return conditions

def _legacy_conditions(window: dict[str, Any]) -> list[dict[str, str]]:
    conditions: list[dict[str, str]] = []
    target_ip = str(window.get('target_ip') or '').strip()
    if target_ip:
        conditions.append({'field': 'alert_ip', 'operator': 'equals', 'value': target_ip})
    title_pattern = str(window.get('title_pattern') or '').strip()
    if title_pattern:
        conditions.append({'field': 'alert_description', 'operator': 'contains', 'value': title_pattern})
    message_pattern = str(window.get('message_pattern') or '').strip()
    if message_pattern:
        conditions.append({'field': 'alert_description', 'operator': 'contains', 'value': message_pattern})
    return conditions

def _normalize_selection_mode(window: dict[str, Any]) -> str:
    mode = str(window.get('selection_mode') or '').strip().lower()
    if mode in VALID_SELECTION_MODES:
        return mode
    if _normalize_match_conditions(window.get('match_conditions') or window.get('match_conditions_json')):
        return 'conditions'
    if str(window.get('title_pattern') or '').strip() or str(window.get('message_pattern') or '').strip():
        return 'conditions'
    return 'resources'

def _normalize_condition_logic(window: dict[str, Any]) -> str:
    logic = str(window.get('condition_logic') or '').strip().lower()
    if logic in VALID_CONDITION_LOGICS:
        return logic
    return 'all'

def _alert_field_value(alert: dict[str, Any], field: str) -> str:
    if field == 'alert_description':
        title = str(alert.get('title') or '').strip()
        message = str(alert.get('message') or '').strip()
        return ' '.join(part for part in [title, message] if part).strip()
    if field == 'alert_ip':
        return str(alert.get('ip_address') or '').strip()
    if field == 'alert_level':
        return str(alert.get('severity') or '').strip().lower()
    return ''

def _match_operator(actual: str, operator: str, expected: str) -> bool:
    actual_value = str(actual or '')
    expected_value = str(expected or '')
    if not expected_value:
        return True
    if operator == 'contains':
        return expected_value.lower() in actual_value.lower()
    if operator == 'equals':
        return actual_value.lower() == expected_value.lower()
    if operator == 'not_contains':
        return expected_value.lower() not in actual_value.lower()
    if operator == 'not_equals':
        return actual_value.lower() != expected_value.lower()
    if operator == 'regex':
        try:
            return re.search(expected_value, actual_value, re.IGNORECASE) is not None
        except re.error:
            return False
    return False

def _match_conditions(window: dict[str, Any], alert: dict[str, Any]) -> bool:
    conditions = [item for item in (window.get('match_conditions') or []) if str(item.get('value') or '').strip()]
    if not conditions:
        return False
    results: list[bool] = []
    for condition in conditions:
        actual = _alert_field_value(alert, condition['field'])
        results.append(_match_operator(actual, condition['operator'], condition['value']))
    logic = _normalize_condition_logic(window)
    if logic == 'any':
        return any(results)
    if logic == 'none':
        return not any(results)
    return all(results)

def _matching_summary(window: dict[str, Any], language: str = 'zh') -> str:
    item = dict(window)
    selection_mode = str(item.get('selection_mode') or '').strip().lower()
    if selection_mode not in VALID_SELECTION_MODES:
        selection_mode = _normalize_selection_mode(item)
    condition_logic = _normalize_condition_logic(item)
    target_ips = _normalize_target_ips(item.get('target_ips') or item.get('target_ips_json'), item.get('target_ip') or '')
    match_conditions = _normalize_match_conditions(item.get('match_conditions') or item.get('match_conditions_json'))
    if selection_mode == 'conditions' and not match_conditions:
        match_conditions = _legacy_conditions(item)
    if selection_mode == 'resources':
        targets = target_ips
        if language == 'zh':
            return f"资源对象：{', '.join(targets) if targets else '未指定'}"
        return f"Resources: {', '.join(targets) if targets else 'n/a'}"
    field_labels = { 'alert_description': ('告警描述', 'Alert Description'),  'alert_ip': ('告警IP', 'Alert IP'),  'alert_level': ('告警等级', 'Alert Level'),}
    operator_labels = {
        'contains': ('包含', 'contains'),
        'equals': ('等于', 'equals'),
        'not_contains': ('不包含', 'not contains'),
        'not_equals': ('不等于', 'not equals'),
        'regex': ('正则表达式', 'regex'),
    }
    logic_labels = { 'all': ('满足全部', 'Match All'),  'any': ('满足任意', 'Match Any'),  'none': ('都不满足', 'Match None'),}
    parts: list[str] = []
    for condition in match_conditions:
        value = str(condition.get('value') or '').strip()
        if not value:
            continue
        field_label = field_labels.get(condition['field'], (condition['field'], condition['field']))[0 if language == 'zh' else 1]
        operator_label = operator_labels.get(condition['operator'], (condition['operator'], condition['operator']))[0 if language == 'zh' else 1]
        parts.append(f"{field_label} {operator_label} {value}")
    prefix = logic_labels.get(condition_logic, logic_labels['all'])[0 if language == 'zh' else 1]
    joined = '；'.join(parts) if language == 'zh' else '; '.join(parts)
    return f"{prefix}：{joined}" if language == 'zh' else f"{prefix}: {joined}"

def _normalize_window_record(window: dict[str, Any]) -> dict[str, Any]:
    item = dict(window)
    item['notify_user_ids'] = [str(value) for value in _safe_json_loads(item.get('notify_user_ids'), []) if str(value).strip()]
    item['selection_mode'] = _normalize_selection_mode(item)
    item['condition_logic'] = _normalize_condition_logic(item)
    item['target_ips'] = _normalize_target_ips(item.get('target_ips') or item.get('target_ips_json'), item.get('target_ip') or '')
    item['target_ip'] = item['target_ips'][0] if item['target_ips'] else str(item.get('target_ip') or '').strip()
    item['match_conditions'] = _normalize_match_conditions(item.get('match_conditions') or item.get('match_conditions_json'))
    if item['selection_mode'] == 'conditions' and not item['match_conditions']:
        item['match_conditions'] = _legacy_conditions(item)
    item['runtime_status'] = item.get('runtime_status') or _normalize_runtime_status(item)
    item['scope_summary'] = _matching_summary(item, 'zh')
    return item

def _alert_matches_normalized_window(item: dict[str, Any], alert: dict[str, Any]) -> bool:
    if item['selection_mode'] == 'resources':
        alert_ip = str(alert.get('ip_address') or '').strip()
        return bool(alert_ip and alert_ip in set(item.get('target_ips') or []))
    return _match_conditions(item, alert)

def alert_matches_window(window: dict[str, Any], alert: dict[str, Any]) -> bool:
    return _alert_matches_normalized_window(_normalize_window_record(window), alert)

def _normalize_window_payload(payload: dict[str, Any], validate_times: bool) -> dict[str, Any]:
    starts_at = str(payload.get('starts_at') or '').strip()
    ends_at = str(payload.get('ends_at') or '').strip()
    selection_mode = str(payload.get('selection_mode') or '').strip().lower()
    condition_logic = _normalize_condition_logic(payload)
    raw_target_ip = str(payload.get('target_ip') or '').strip()
    target_ips = _normalize_target_ips(payload.get('target_ips'), raw_target_ip)
    match_conditions = _normalize_match_conditions(payload.get('match_conditions'))
    legacy_conditions = _legacy_conditions(payload)
    if selection_mode not in VALID_SELECTION_MODES:
        if match_conditions or (legacy_conditions and not target_ips):
            selection_mode = 'conditions'
        elif target_ips and not match_conditions and not legacy_conditions:
            selection_mode = 'resources'
        elif legacy_conditions:
            selection_mode = 'conditions'
        else:
            selection_mode = 'resources'
    if selection_mode == 'conditions' and not match_conditions:
        match_conditions = legacy_conditions
    if validate_times:
        if not starts_at or not ends_at:
            raise ValueError('starts_at and ends_at are required')
        start_dt = datetime.fromisoformat(starts_at.replace('Z', '+00:00'))
        end_dt = datetime.fromisoformat(ends_at.replace('Z', '+00:00'))
        if start_dt >= end_dt:
            raise ValueError('ends_at must be later than starts_at')
    if selection_mode == 'resources' and not target_ips:
        raise ValueError('at least one resource object is required')
    if selection_mode == 'conditions' and not any(str(item.get('value') or '').strip() for item in match_conditions):
        raise ValueError('at least one matching condition is required')
    for condition in match_conditions:
        if condition['operator'] == 'regex' and str(condition.get('value') or '').strip():
            try:
                re.compile(str(condition['value']))
            except re.error as exc:
                raise ValueError(f'invalid regex: {exc}')
    normalized = {
        'name': str(payload.get('name') or '').strip(),
        'target_ip': target_ips[0] if target_ips else raw_target_ip,
        'target_ips': target_ips,
        'selection_mode': selection_mode,
        'condition_logic': condition_logic,
        'match_conditions': match_conditions,
        'title_pattern': str(payload.get('title_pattern') or '').strip(),
        'message_pattern': str(payload.get('message_pattern') or '').strip(),
        'starts_at': starts_at,
        'ends_at': ends_at,
        'notify_user_ids': [str(item) for item in (payload.get('notify_user_ids') or []) if str(item).strip()],
        'reason': str(payload.get('reason') or '').strip(),
        'created_by': str(payload.get('created_by') or 'system').strip() or 'system',
    }
    if not normalized['name']:
        normalized['name'] = f"Maintenance {normalized['target_ip'] or 'Window'}"
    return normalized

def _matching_open_alerts(conn, window, *, visibility=('TRUE', ())):
    normalized = _normalize_window_record(window)
    resources = normalized['selection_mode'] == 'resources'
    target_filter = " AND BTRIM(d.ip_address) = ANY(?)" if resources else ""
    params = [*visibility[1]]
    if resources:
        params.append(normalized['target_ips'])
    rows = conn.execute(
        f'''
        SELECT
            a.id, a.dedupe_key, a.source, a.severity, a.title, a.message,
            a.device_id, a.interface_name, a.created_at, a.resolved_at,
            a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at,
            d.hostname, d.ip_address, d.site
        FROM alert_events a
        LEFT JOIN devices d ON d.id = a.device_id
        WHERE a.resolved_at IS NULL AND ({visibility[0]}){target_filter}
        ORDER BY a.created_at DESC, a.id
        ''', tuple(params)
    ).fetchall()
    matches = []
    for row in rows:
        item = dict(row)
        if resources or _alert_matches_normalized_window(normalized, item):
            matches.append(item)
    return matches

def preview_matches(payload: dict[str, Any], *, visibility=('TRUE', ())) -> dict[str, Any]:
    window = _normalize_window_payload(payload, validate_times=False)
    conn = get_db_connection()
    try:
        matches = _matching_open_alerts(conn, window, visibility=visibility)
        return {
            'count': len(matches),
            'items': [
                {
                    'id': row['id'],
                    'title': row['title'],
                    'message': row['message'],
                    'interface_name': row.get('interface_name'),
                    'created_at': row['created_at'],
                    'hostname': row.get('hostname'),
                    'ip_address': row.get('ip_address'),
                    'site': row.get('site'),
                }
                for row in matches[:100]
            ],
        }
    finally:
        conn.close()

def suppress_existing_alerts(window: dict[str, Any], conn=None) -> list[dict[str, Any]]:
    external_conn = conn is not None
    conn = conn or get_db_connection()
    try:
        matches = _matching_open_alerts(conn, window)
        now_iso = utc_now_iso()
        note = f"Suppressed by maintenance window: {window['name']}"
        if matches:
            changed = conn.execute(
                "UPDATE alert_events SET workflow_status='suppressed', note=?, updated_at=? "
                "WHERE id = ANY(?) AND resolved_at IS NULL RETURNING id",
                (note, now_iso, [row['id'] for row in matches]),
            ).fetchall()
            changed_ids = {row['id'] for row in changed}
            matches = [row for row in matches if row['id'] in changed_ids]
        if not external_conn:
            conn.commit()
        return matches
    finally:
        if not external_conn:
            conn.close()

def create_window(payload: dict[str, Any]) -> dict[str, Any]:
    window = _normalize_window_payload(payload, validate_times=True)
    window_id = str(uuid.uuid4())
    now_iso = utc_now_iso()
    conn = get_db_connection()
    try:
        existing = conn.execute( 'SELECT id FROM alert_maintenance_windows WHERE LOWER(name) = LOWER(?) LIMIT 1',  (window['name'],),).fetchone()
        if existing:
            raise ValueError('name already exists')
        conn.execute(
            '''
            INSERT INTO alert_maintenance_windows (
                id, name, target_ip, target_ips_json, selection_mode, condition_logic, match_conditions_json,
                title_pattern, message_pattern, starts_at, ends_at,
                notify_user_ids, reason, status, created_by, created_at, updated_at, last_match_count
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                window_id,
                window['name'],
                window['target_ip'],
                json.dumps(window['target_ips'], ensure_ascii=False),
                window['selection_mode'],
                window['condition_logic'],
                json.dumps(window['match_conditions'], ensure_ascii=False),
                window['title_pattern'],
                window['message_pattern'],
                window['starts_at'],
                window['ends_at'],
                json.dumps(window['notify_user_ids'], ensure_ascii=False),
                window['reason'],
                'scheduled',
                window['created_by'],
                now_iso,
                now_iso,
                0,
            ),
        )
        persisted = { **window,  'id': window_id,  'created_at': now_iso,  'updated_at': now_iso,  'status': 'scheduled',}
        active = _normalize_runtime_status(persisted, now_iso) == 'active'
        matches = suppress_existing_alerts(persisted, conn=conn) if active else []
        if active:
            persisted['status'] = 'active'
            conn.execute("UPDATE alert_maintenance_windows SET status='active', last_match_count=? WHERE id=?",
                         (len(matches), window_id))
        conn.commit()
        return _normalize_window_record({
            **persisted,
            'notify_user_ids': json.dumps(window['notify_user_ids'], ensure_ascii=False),
            'target_ips_json': json.dumps(window['target_ips'], ensure_ascii=False),
            'condition_logic': window['condition_logic'],
            'match_conditions_json': json.dumps(window['match_conditions'], ensure_ascii=False),
            'last_match_count': len(matches),
        })
    finally:
        conn.close()

def _suppressed_note_for_window(window_name: str) -> str:
    return f"Suppressed by maintenance window: {window_name}"


def _fetch_active_suppressed_counts(conn, window_names: list[str], *, visibility=('TRUE', ())) -> dict[str, int]:
    notes = [_suppressed_note_for_window(name) for name in window_names if str(name or '').strip()]
    if not notes:
        return {}
    placeholders = ', '.join('?' for _ in notes)
    rows = conn.execute(
        f'''
        SELECT note, COUNT(*) AS cnt
        FROM alert_events a
        WHERE ({visibility[0]}) AND resolved_at IS NULL
          AND workflow_status = 'suppressed'
          AND note IN ({placeholders})
        GROUP BY note
        ''',
        (*visibility[1], *notes),
    ).fetchall()
    return {str(row['note'] or ''): int(row['cnt'] or 0) for row in rows}


def list_suppressed_alerts_for_window(window_id: str, limit: int = 50, *, visibility=('TRUE', ())) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 50), 200))
    conn = get_db_connection()
    try:
        win_row = conn.execute(
            'SELECT id, name FROM alert_maintenance_windows WHERE id = ? LIMIT 1',
            (window_id,),
        ).fetchone()
        if not win_row:
            raise ValueError('maintenance window not found')
        note = _suppressed_note_for_window(str(win_row['name'] or ''))
        counts_row = conn.execute(
            f'''
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE resolved_at IS NULL AND workflow_status = 'suppressed') AS active_count
            FROM alert_events a
            WHERE note = ? AND ({visibility[0]})
            ''',
            (note, *visibility[1]),
        ).fetchone()
        total = int((counts_row['total'] if counts_row else 0) or 0)
        active_count = int((counts_row['active_count'] if counts_row else 0) or 0)
        rows = conn.execute(
            f'''
            SELECT
                a.id, a.dedupe_key, a.severity, a.title, a.message,
                a.device_id, a.interface_name, a.created_at, a.resolved_at,
                a.workflow_status, a.note,
                d.hostname, d.ip_address, d.site
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            WHERE a.note = ? AND ({visibility[0]})
            ORDER BY CASE WHEN a.resolved_at IS NULL THEN 0 ELSE 1 END ASC, a.created_at DESC, a.id
            LIMIT ?
            ''',
            (note, *visibility[1], safe_limit),
        ).fetchall()
        items = [
            {
                'id': str(r['id']),
                'dedupe_key': r['dedupe_key'],
                'severity': r['severity'],
                'title': r['title'],
                'message': r['message'],
                'device_id': r['device_id'],
                'interface_name': r['interface_name'],
                'hostname': r['hostname'],
                'ip_address': r['ip_address'],
                'site': r['site'],
                'workflow_status': r['workflow_status'] or 'suppressed',
                'created_at': r['created_at'],
                'resolved_at': r['resolved_at'],
            }
            for r in rows
        ]
        return {
            'window_id': str(win_row['id']),
            'window_name': str(win_row['name']),
            'active_count': active_count,
            'total': total,
            'items': items,
        }
    finally:
        conn.close()


def list_windows(status: str = 'all') -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            '''
                 SELECT id, name, target_ip, target_ips_json, selection_mode, condition_logic, match_conditions_json,
                   title_pattern, message_pattern, starts_at, ends_at,
                   notify_user_ids, reason, status, created_by, created_at, updated_at, last_match_count
            FROM alert_maintenance_windows
            ORDER BY starts_at DESC
            '''
        ).fetchall()
        items: list[dict[str, Any]] = []
        now_iso = utc_now_iso()
        for row in rows:
            item = _normalize_window_record(dict(row))
            item['runtime_status'] = _normalize_runtime_status(item, now_iso)
            if status != 'all' and item['runtime_status'] != status:
                continue
            items.append(item)
        counts_by_note = _fetch_active_suppressed_counts(conn, [str(i.get('name') or '') for i in items])
        for item in items:
            item['suppressed_count'] = counts_by_note.get(_suppressed_note_for_window(str(item.get('name') or '')), 0)
        return items
    finally:
        conn.close()

def list_windows_paginated(status: str = 'all', search: str = '', page: int = 1, page_size: int = 20, *, visibility=('TRUE', ())) -> dict[str, Any]:
    current_page = max(1, int(page or 1))
    current_page_size = max(1, int(page_size or 20))
    now_iso = utc_now_iso()
    runtime_status_expression = '''
        CASE
            WHEN LOWER(COALESCE(status, 'scheduled')) = 'cancelled' THEN 'cancelled'
            WHEN TRIM(COALESCE(starts_at, '')) = '' OR TRIM(COALESCE(ends_at, '')) = ''
                THEN COALESCE(NULLIF(LOWER(status), ''), 'scheduled')
            WHEN REPLACE(REPLACE(starts_at, '.000Z', 'Z'), 'Z', '+00:00') > ? THEN 'scheduled'
            WHEN REPLACE(REPLACE(ends_at, '.000Z', 'Z'), 'Z', '+00:00') < ? THEN 'expired'
            ELSE 'active'
        END
    '''
    selection_mode_expression = '''
        CASE
            WHEN LOWER(TRIM(COALESCE(selection_mode, ''))) IN ('conditions', 'resources')
                THEN LOWER(TRIM(selection_mode))
            WHEN REPLACE(COALESCE(match_conditions_json, '[]'), ' ', '') NOT IN ('[]', 'null')
                OR TRIM(COALESCE(title_pattern, '')) != ''
                OR TRIM(COALESCE(message_pattern, '')) != ''
                THEN 'conditions'
            ELSE 'resources'
        END
    '''
    condition_logic_expression = '''
        CASE
            WHEN LOWER(TRIM(COALESCE(condition_logic, ''))) IN ('all', 'any', 'none')
                THEN LOWER(TRIM(condition_logic))
            ELSE 'all'
        END
    '''
    conditions: list[str] = []
    params: list[Any] = []
    normalized_status = str(status or 'all')
    if normalized_status != 'all':
        conditions.append('runtime_status = ?')
        params.append(normalized_status)
    query = str(search or '').strip().lower()
    if query:
        def escape_like(value: str) -> str:
            return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        escaped_query = escape_like(query)
        search_pattern = f'%{escaped_query}%'
        search_columns = ( 'name', 'target_ip', 'target_ips_json', 'match_conditions_json',  'title_pattern', 'message_pattern', 'reason', 'created_by',)
        search_predicates = [ f"LOWER(COALESCE({column}, '')) LIKE ? ESCAPE '\\'" for column in search_columns]
        search_params: list[Any] = [search_pattern] * len(search_columns)
        # The old search also included the localized scope_summary projection.
        # Its labels map back to these persisted fields so matching stays in SQL.
        resource_prefix = '资源对象：'
        if query in resource_prefix:
            search_predicates.append(f"({selection_mode_expression}) = 'resources'")
        for start in range(len(resource_prefix)):
            prefix_suffix = resource_prefix[start:]
            if query.startswith(prefix_suffix) and len(query) > len(prefix_suffix):
                resource_fragment = query[len(prefix_suffix):].replace(', ', '", "')
                search_predicates.append( f"({selection_mode_expression}) = 'resources' "  "AND LOWER(COALESCE(target_ips_json, '')) LIKE ? ESCAPE '\\'")
                search_params.append(f'%{escape_like(resource_fragment)}%')
        field_labels = ( ('alert_description', '告警描述'),  ('alert_ip', '告警IP'),  ('alert_level', '告警等级'),)
        operator_labels = ( ('contains', '包含'),  ('equals', '等于'),  ('not_contains', '不包含'),  ('not_equals', '不等于'),  ('regex', '正则表达式'),)
        logic_labels = (('all', '满足全部'), ('any', '满足任意'), ('none', '都不满足'))
        for logic, label in logic_labels:
            if query in label:
                search_predicates.append( f"({selection_mode_expression}) = 'conditions' "  f'AND ({condition_logic_expression}) = ?')
                search_params.append(logic)
        for field, label in field_labels:
            if query in label:
                field_pattern = f'%"field": "{field}"%'
                legacy_match = (
                    " OR (" + "LOWER(COALESCE(title_pattern, '')) != '' "
                    "OR LOWER(COALESCE(message_pattern, '')) != '')"
                    if field == 'alert_description'
                    else " OR LOWER(COALESCE(target_ip, '')) != ''" if field == 'alert_ip' else ''
                )
                search_predicates.append(
                    f"({selection_mode_expression}) = 'conditions' AND ("
                    "LOWER(COALESCE(match_conditions_json, '')) LIKE ? ESCAPE '\\'"
                    f'{legacy_match})'
                )
                search_params.append(field_pattern)
        for operator, label in operator_labels:
            if query in label:
                operator_pattern = f'%"operator": "{operator}"%'
                legacy_match = (
                    " OR (LOWER(COALESCE(title_pattern, '')) != '' "
                    "OR LOWER(COALESCE(message_pattern, '')) != '')"
                    if operator == 'contains'
                    else " OR LOWER(COALESCE(target_ip, '')) != ''" if operator == 'equals' else ''
                )
                search_predicates.append(
                    f"({selection_mode_expression}) = 'conditions' AND ("
                    "LOWER(COALESCE(match_conditions_json, '')) LIKE ? ESCAPE '\\'"
                    f'{legacy_match})'
                )
                search_params.append(operator_pattern)
        # A search may include part of a rendered field/operator label and the
        # start of its value (for example, "告警IP 等于 10.0.0.1"). Translate
        # that phrase into a portable LIKE pattern over the serialized condition.
        for logic, logic_label in [(None, '') , *logic_labels]:
            logic_prefix = f'{logic_label}：' if logic else ''
            for field, field_label in field_labels:
                for operator, operator_label in operator_labels:
                    display_prefix = f'{logic_prefix}{field_label} {operator_label} '
                    for start in range(len(display_prefix)):
                        prefix_suffix = display_prefix[start:]
                        prefix_core = prefix_suffix.rstrip()
                        if not prefix_core or not query.startswith(prefix_core):
                            continue
                        remainder = query[len(prefix_core):]
                        if prefix_suffix != prefix_core and remainder and not remainder[0].isspace():
                            continue
                        value_fragment = remainder.strip()
                        json_prefix = f'"field": "{field}", "operator": "{operator}", "value": "'
                        match_predicate = ( f"LOWER(COALESCE(match_conditions_json, '')) LIKE ? ESCAPE '\\'")
                        match_params = [f'%{escape_like(json_prefix + value_fragment)}%']
                        legacy_predicates: list[str] = []
                        if field == 'alert_description' and operator == 'contains':
                            legacy_predicates = [ "LOWER(COALESCE(title_pattern, '')) LIKE ? ESCAPE '\\'",  "LOWER(COALESCE(message_pattern, '')) LIKE ? ESCAPE '\\'",]
                            match_params.extend([f'%{escape_like(value_fragment)}%'] * 2)
                        elif field == 'alert_ip' and operator == 'equals':
                            legacy_predicates = ["LOWER(COALESCE(target_ip, '')) LIKE ? ESCAPE '\\'"]
                            match_params.append(f'%{escape_like(value_fragment)}%')
                        condition_parts = [match_predicate, *legacy_predicates]
                        phrase_predicate = ( f"({selection_mode_expression}) = 'conditions' AND ("  + ' OR '.join(condition_parts)  + ')')
                        if logic:
                            phrase_predicate += f' AND ({condition_logic_expression}) = ?'
                            match_params.append(logic)
                        search_predicates.append(phrase_predicate)
                        search_params.extend(match_params)
        conditions.append('(' + ' OR '.join(search_predicates) + ')')
        params.extend(search_params)
    where_sql = ' AND '.join(conditions) if conditions else '1 = 1'
    window_cte = f'''
        WITH computed_windows AS (
            SELECT
                id, name, target_ip, target_ips_json, selection_mode, condition_logic,
                match_conditions_json, title_pattern, message_pattern, starts_at, ends_at,
                notify_user_ids, reason, status, created_by, created_at, updated_at,
                last_match_count,
                {runtime_status_expression} AS runtime_status
            FROM alert_maintenance_windows
        )
    '''
    conn = get_db_connection()
    try:
        query_params = [now_iso, now_iso, *params]
        total_row = conn.execute( f'{window_cte} SELECT COUNT(*) AS count FROM computed_windows WHERE {where_sql}',  tuple(query_params),).fetchone()
        total = int(total_row['count'] or 0) if total_row else 0
        offset = (current_page - 1) * current_page_size
        rows = conn.execute(
            f'''
            {window_cte}
            SELECT *
            FROM computed_windows
            WHERE {where_sql}
            ORDER BY starts_at DESC, id
            LIMIT ? OFFSET ?
            ''',
            tuple([*query_params, current_page_size, offset]),
        ).fetchall()
        counts_by_note = _fetch_active_suppressed_counts(conn, [str(r['name'] or '') for r in rows], visibility=visibility)
    finally:
        conn.close()
    items = []
    for row in rows:
        item = _normalize_window_record(dict(row))
        item['runtime_status'] = _normalize_runtime_status(item, now_iso)
        item['suppressed_count'] = counts_by_note.get(_suppressed_note_for_window(str(item.get('name') or '')), 0)
        items.append(item)
    return { 'items': items,  'total': total,  'page': current_page,  'page_size': current_page_size,}

def load_maintenance_window_candidates(connection) -> list[dict[str, Any]]:
    """Load and normalize all non-cancelled windows using a caller-owned connection."""
    rows = connection.execute(
        '''
             SELECT id, name, target_ip, target_ips_json, selection_mode, condition_logic, match_conditions_json,
               title_pattern, message_pattern, starts_at, ends_at,
               notify_user_ids, reason, status, created_by, created_at, updated_at, last_match_count
        FROM alert_maintenance_windows
        WHERE status != 'cancelled'
        ORDER BY starts_at DESC
        '''
    ).fetchall()
    return [_normalize_window_record(dict(row)) for row in rows]

def find_active_window_for_alert( alert: dict[str, Any],  conn=None,  candidate_windows: list[dict[str, Any]] | None = None,) -> dict[str, Any] | None:
    if candidate_windows is None:
        external_conn = conn is not None
        conn = conn or get_db_connection()
        try:
            candidates = load_maintenance_window_candidates(conn)
        finally:
            if not external_conn:
                conn.close()
    else:
        candidates = candidate_windows
    # Window schedules can change state between alerts in one batch, so use a
    # fresh timestamp for every lookup even when candidate rows are cached.
    now_iso = utc_now_iso()
    for candidate in candidates:
        item = dict(candidate)
        runtime_status = _normalize_runtime_status(item, now_iso)
        item['runtime_status'] = runtime_status
        if runtime_status != 'active':
            continue
        if _alert_matches_normalized_window(item, alert):
            return item
    return None

def cancel_window(window_id: str) -> None:
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id FROM alert_maintenance_windows WHERE id = ?', (window_id,)).fetchone()
        if not row:
            raise ValueError('maintenance window not found')
        conn.execute( "UPDATE alert_maintenance_windows SET status = 'cancelled', updated_at = ? WHERE id = ?",  (utc_now_iso(), window_id),)
        conn.commit()
    finally:
        conn.close()

def delete_window(window_id: str) -> None:
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id FROM alert_maintenance_windows WHERE id = ?', (window_id,)).fetchone()
        if not row:
            raise ValueError('maintenance window not found')
        conn.execute('DELETE FROM alert_maintenance_windows WHERE id = ?', (window_id,))
        conn.commit()
    finally:
        conn.close()

def reopen_expired_suppressed_alerts() -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        candidates = load_maintenance_window_candidates(conn)
        for window in candidates:
            if window['status'] != 'scheduled' or window['runtime_status'] != 'active':
                continue
            claimed = conn.execute(
                "UPDATE alert_maintenance_windows SET status='active', updated_at=? WHERE id=? AND status='scheduled'",
                (utc_now_iso(), window['id']),
            ).rowcount
            if claimed:
                matched = suppress_existing_alerts(window, conn=conn)
                conn.execute('UPDATE alert_maintenance_windows SET last_match_count=? WHERE id=?',
                             (len(matched), window['id']))
        rows = conn.execute(
            '''
            SELECT
                a.id, a.dedupe_key, a.source, a.severity, a.title, a.message,
                a.device_id, a.interface_name, a.created_at, a.resolved_at,
                a.workflow_status, a.assignee, a.ack_by, a.ack_at, a.note, a.updated_at,
                d.hostname, d.ip_address, d.site, COALESCE(d.tenant_id, 'tenant-default') AS tenant_id
            FROM alert_events a
            LEFT JOIN devices d ON d.id = a.device_id
            WHERE a.resolved_at IS NULL AND COALESCE(a.workflow_status, 'open') = 'suppressed'
            ORDER BY a.created_at ASC
            '''
        ).fetchall()
        now_iso = utc_now_iso()
        reopened: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if find_active_window_for_alert(item, conn=conn, candidate_windows=candidates):
                continue
            changed = conn.execute(
                '''
                UPDATE alert_events
                SET workflow_status = 'open',
                    note = '',
                    updated_at = ?
                WHERE id = ? AND resolved_at IS NULL AND workflow_status='suppressed'
                ''',
                (now_iso, item['id']),
            )
            if not changed.rowcount:
                continue
            item['workflow_status'] = 'open'
            item['note'] = ''
            item['updated_at'] = now_iso
            reopened.append(item)
            try:
                from services.monitoring_notification_outbox_service import enqueue_alert_delivery
                metric_type = _metric_type_from_dedupe_key(item.get('dedupe_key'))
                tenant_id = str(item.get('tenant_id') or 'tenant-default')
                runtime_rule = alert_rule_service.select_rule(
                    alert_rule_service.get_runtime_rules(tenant_id=tenant_id),
                    metric_type,
                    {
                        'tenant_id': tenant_id,
                        'device_id': item.get('device_id') or '',
                        'hostname': item.get('hostname') or '',
                        'ip_address': item.get('ip_address') or '',
                        'site': item.get('site') or '',
                        'interface_name': item.get('interface_name') or '',
                    },
                )
                if runtime_rule and not runtime_rule.get('notify_on_reopen_after_maintenance', True):
                    continue
                channels = (runtime_rule or {}).get('notification_channels') or ['workspace']
                if isinstance(channels, str):
                    channels = [part.strip() for part in channels.split(',') if part.strip()]
                channels = [str(channel).strip().lower() for channel in channels if str(channel).strip()]
                if not channels:
                    channels = ['workspace']
                payload = {
                    'alert_id': item.get('id') or '',
                    'tenant_id': tenant_id,
                    'title': item.get('title') or 'Monitoring alert reopened',
                    'object_name': item.get('interface_name') or item.get('hostname') or item.get('dedupe_key'),
                    'ip_address': item.get('ip_address') or '',
                    'status': 'active',
                    'severity': item.get('severity') or 'warning',
                    'message': f"{item.get('title') or 'Monitoring alert'} remains active after maintenance window",
                    'first_occurrence': item.get('created_at'),
                    'last_occurrence': now_iso,
                    'event_kind': 'reopened',
                    'rule_id': str((runtime_rule or {}).get('id') or ''),
                    'destination_key': item.get('dedupe_key') or 'maintenance-reopen',
                }
                if (runtime_rule or {}).get('notification_group_names') is not None:
                    payload['notification_group_names'] = (runtime_rule or {}).get('notification_group_names')
                if 'workspace' in channels and (settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip():
                    plain = (
                        f"[{payload['severity'].upper()}] {payload['title']}\n"
                        f"对象: {payload['object_name']}  IP: {payload['ip_address']}\n"
                        f"{payload['message']}\n时间: {now_iso}"
                    )
                    enqueue_alert_delivery(
                        delivery_key=f"{item.get('dedupe_key')}:global_webhook:reopened:{now_iso}",
                        channel='global_webhook',
                        payload={ 'msgtype': 'text',  'text': {'content': plain},  **{  key: value for key, value in payload.items()  if key != 'notification_group_names' },},
                        connection=conn,
                    )
                for channel in channels:
                    if channel not in {'workspace', 'feishu', 'dingtalk', 'wechat', 'email', 'global_webhook'}:
                        continue
                    if channel == 'global_webhook' and not (settings.ALERT_NOTIFY_WEBHOOK_URL or '').strip():
                        continue
                    enqueue_alert_delivery(
                        delivery_key=f"{item.get('dedupe_key')}:{channel}:reopened:{now_iso}",
                        channel=channel,
                        payload=( {  key: value for key, value in payload.items()  if key != 'notification_group_names' }  if channel == 'global_webhook' else payload),
                        connection=conn,
                    )
            except Exception:
                # Keep the alert lifecycle transition and its durable delivery
                # intent atomic. The scheduler can retry the whole transaction.
                raise
        # Activating a scheduled window may be the only change this tick.
        conn.commit()
        return reopened
    finally:
        conn.close()

def notify_contacts(window: dict[str, Any], users: list[dict[str, Any]]) -> None:
    if not users:
        return
    normalized = _normalize_window_record(window)
    for user in users:
        raw_channels = user.get('notification_channels') or {}
        channels = _safe_json_loads(raw_channels, {}) if isinstance(raw_channels, str) else raw_channels
        if not isinstance(channels, dict) or not channels:
            continue
        language = str(user.get('preferred_language') or 'zh').lower()
        notification_service.send_all_channels(channels, {
            'title': '维护期已创建' if language == 'zh' else 'Maintenance window created',
            'object_name': normalized['name'],
            'ip_address': normalized['target_ip'] or ', '.join(normalized.get('target_ips') or []),
            'status': 'acknowledged',
            'severity': 'info',
            'message': _matching_summary(normalized, language),
            'first_occurrence': normalized['starts_at'],
            'last_occurrence': normalized['ends_at'],
            'lang': language,
        })
