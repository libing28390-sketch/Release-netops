"""
change_order_service.py — Change Order / Ticket Management Service
Ticket number format: BG + YYYYMMDD + 4-digit sequential number
Example: BG202603280001
"""
import json
import hashlib
import os
import re
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from database import PROJECT_ROOT

_CHANGE_WINDOW_TIMEZONE = ZoneInfo('Asia/Shanghai')
_DATE_ONLY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_MINUTE_PRECISION_RE = re.compile(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?:[zZ]|[+-]\d{2}:?\d{2})?$')

def normalize_control_sheet_identity(value: dict | None) -> dict:
    """Return the control sheet with canonical, ID-based person references.

    The flat identity fields were written by older clients.  Read them for
    compatibility, but keep only the nested canonical references in the
    normalized value so there is one source of truth going forward.
    """
    control_sheet = dict(value) if isinstance(value, dict) else {}
    def _person(primary: str, aliases: tuple[str, ...]) -> dict:
        raw = control_sheet.get(primary)
        person = dict(raw) if isinstance(raw, dict) else {}
        user_id = str(person.get('id') or '').strip()
        username = str(person.get('username') or '').strip()
        # Older nested aliases (for example business_verifier) precede flat
        # duplicate fields so a populated identity is not shadowed by a stale
        # legacy scalar value.
        for alias in aliases:
            nested = control_sheet.get(alias)
            if not isinstance(nested, dict):
                continue
            if not user_id:
                user_id = str(nested.get('id') or '').strip()
            if not username:
                username = str(nested.get('username') or '').strip()
        if not user_id:
            for alias in aliases:
                user_id = str(control_sheet.get(f'{alias}_id') or '').strip()
                if user_id:
                    break
        if not username:
            for alias in aliases:
                username = str(control_sheet.get(f'{alias}_username') or '').strip()
                if username:
                    break
        return {'id': user_id, 'username': username} if user_id or username else {}
    implementer = _person('implementer', ('implementer',))
    business_confirmer = _person('business_confirmer', ('business_confirmer', 'business_verifier'))
    control_sheet.pop('implementer_id', None)
    control_sheet.pop('implementer_username', None)
    control_sheet.pop('business_confirmer_id', None)
    control_sheet.pop('business_confirmer_username', None)
    control_sheet.pop('business_verifier_id', None)
    control_sheet.pop('business_verifier_username', None)
    control_sheet.pop('business_verifier', None)
    if implementer:
        control_sheet['implementer'] = implementer
    else:
        control_sheet.pop('implementer', None)
    if business_confirmer:
        control_sheet['business_confirmer'] = business_confirmer
    else:
        control_sheet.pop('business_confirmer', None)
    return control_sheet

def control_sheet_implementer(control_sheet: dict | None) -> dict:
    """Resolve the canonical implementer from canonical or legacy fields."""
    return normalize_control_sheet_identity(control_sheet).get('implementer') or {'id': '', 'username': ''}

def control_sheet_business_confirmer(control_sheet: dict | None) -> dict:
    """Resolve the canonical business verifier from all supported old fields."""
    return normalize_control_sheet_identity(control_sheet).get('business_confirmer') or {'id': '', 'username': ''}

def control_sheet_result_reviewer(control_sheet: dict | None) -> dict:
    """Read the optional result reviewer from the existing control-sheet field."""
    values = control_sheet if isinstance(control_sheet, dict) else {}
    nested = values.get('co_reviewer')
    nested = nested if isinstance(nested, dict) else {}
    user_id = str(nested.get('id') or values.get('co_reviewer_id') or '').strip()
    username = str(nested.get('username') or values.get('co_reviewer_username') or '').strip()
    return {'id': user_id, 'username': username} if user_id or username else {}

def _control_sheet_attachment_sha256(file_path: str) -> str:
    """Hash an attachment only when its resolved path stays in the managed folder."""
    root = os.path.realpath(os.path.join(str(PROJECT_ROOT), 'data', 'change_order_attachments'))
    resolved = os.path.realpath(str(file_path or ''))
    try:
        if os.path.commonpath((root, resolved)) != root or not os.path.isfile(resolved):
            return ''
        digest = hashlib.sha256()
        with open(resolved, 'rb') as file_handle:
            for chunk in iter(lambda: file_handle.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()
    except (OSError, ValueError):
        return ''

def archive_change_order_approval_authorization( result_detail: dict,  *,  actor: dict,  reason: str,  at: str,) -> None:
    """Preserve and invalidate the current one-time authorization facts."""
    authorization_fields = (
        'approval_snapshot_hash', 'approval_snapshot_version', 'executing_snapshot_hash',
        'execution_token_id', 'execution_token_consumed_at', 'mfa_verified_at',
        'mfa_verified_by_id', 'mfa_verified_by', 'execution_started_at',
        'execution_started_by', 'execution_request_hash',
    )
    previous = { key: result_detail.get(key)  for key in authorization_fields  if result_detail.get(key) not in (None, '')}
    if not previous:
        return
    history = result_detail.get('invalidated_approval_authorizations')
    if not isinstance(history, list):
        history = []
    history.append({  'authorization': previous,  'invalidated_at': at,  'invalidated_by': {'id': actor.get('id'), 'username': actor.get('username')},  'reason': reason, })
    result_detail['invalidated_approval_authorizations'] = history
    for key in authorization_fields:
        result_detail.pop(key, None)
    for key in ('initial_review_at', 'approved_at', 'approval_comment'):
        result_detail.pop(key, None)

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
# Alias used by bookmark / template helpers
_now = _utc_now_iso
_SAFE_CONTROL_SHEET_JSONB_SQL = (
    "(CASE WHEN NULLIF(btrim(control_sheet_json), '') IS NOT NULL "
    "AND left(btrim(control_sheet_json), 1) = '{' "
    "THEN control_sheet_json::jsonb ELSE '{}'::jsonb END)"
)
_CONTROL_SHEET_IMPLEMENTER_ID_SQL = (
    f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{implementer,id}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'implementer_id', ''), '')"
)
_CONTROL_SHEET_IMPLEMENTER_USERNAME_SQL = (
    f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{implementer,username}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'implementer_username', ''), '')"
)
_CONTROL_SHEET_BUSINESS_CONFIRMER_ID_SQL = (
    f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{business_confirmer,id}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{business_verifier,id}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'business_confirmer_id', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'business_verifier_id', ''), '')"
)
_CONTROL_SHEET_BUSINESS_CONFIRMER_USERNAME_SQL = (
    f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{business_confirmer,username}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{business_verifier,username}}', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'business_confirmer_username', ''), "
    f"NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'business_verifier_username', ''), '')"
)
_CONTROL_SHEET_CO_REVIEWER_USERNAME_SQL = (
    f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{co_reviewer,username}}', ''), "
    f"{_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'co_reviewer_username', '')"
)


_SUMMARY_LIST_COLUMNS = (
    "id, order_number, title, order_type, priority, status, "
    "requester_id, requester_username, approver_id, approver_username, "
    "initial_reviewer_id, initial_reviewer_username, "
    "final_approver_id, final_approver_username, "
    "assigned_initial_reviewer_id, assigned_initial_reviewer_username, "
    "assigned_final_approver_id, assigned_final_approver_username, "
    "risk_level, scheduled_start, scheduled_end, actual_start, actual_end, "
    "created_at, updated_at, tenant_id, incident_id, authorization_exempt, control_sheet_json"
)


def _normalize_filter_bound_to_utc(value: str, *, is_upper: bool, naive_tz=timezone.utc) -> str:
    """Normalize a date/datetime filter bound into canonical UTC ISO ``...Z`` text."""
    raw = str(value or '').strip()
    if not raw:
        return ''
    if _DATE_ONLY_RE.fullmatch(raw):
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f'Invalid datetime filter: {raw}') from exc
        if is_upper:
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=0)
        else:
            parsed = parsed.replace(hour=0, minute=0, second=0, microsecond=0)
        return parsed.replace(tzinfo=naive_tz).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    is_minute_precision = bool(_MINUTE_PRECISION_RE.fullmatch(raw))
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00').replace('z', '+00:00'))
    except ValueError as exc:
        raise ValueError(f'Invalid datetime filter: {raw}') from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=naive_tz)
    if is_minute_precision and is_upper:
        parsed = parsed.replace(second=59, microsecond=0)
    else:
        parsed = parsed.replace(microsecond=0)
    return parsed.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _scheduled_col_as_timestamptz_sql(column: str) -> str:
    # Avoid '?' inside SQL regexes because _PgCursor._adapt rewrites '?' to '%s'.
    return (
        "(CASE "
        f"WHEN btrim({column}) ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[T ][0-9]{{2}}:[0-9]{{2}}(:[0-9]{{2}}([.][0-9]+){{0,1}}){{0,1}}([zZ]|[+-][0-9]{{2}}:{{0,1}}[0-9]{{2}})$' "
        f"THEN btrim({column})::timestamptz "
        f"WHEN btrim({column}) ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[T ][0-9]{{2}}:[0-9]{{2}}(:[0-9]{{2}}([.][0-9]+){{0,1}}){{0,1}}$' "
        f"THEN (replace(btrim({column}), ' ', 'T')::timestamp AT TIME ZONE 'Asia/Shanghai') "
        "ELSE NULL END)"
    )

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%d')

def generate_order_number(conn) -> str:
    """Generate the next change order number for today: BG + YYYYMMDD + 0001~9999."""
    today = _today_str()
    prefix = f"BG{today}"
    row = conn.execute( "SELECT order_number FROM change_orders WHERE order_number LIKE ? ORDER BY order_number DESC LIMIT 1",  (f"{prefix}%",),).fetchone()
    if row:
        last_seq = int(row['order_number'][-4:])
        next_seq = last_seq + 1
    else:
        next_seq = 1
    return f"{prefix}{next_seq:04d}"

def create_change_order(conn, *, title: str, description: str = '',
                        incident_id: str = '',
                        order_type: str = 'config_change', priority: str = 'medium',
                        status: str = 'draft',
                        requester_id: str = '', requester_username: str = '',
                        tenant_id: str = '',
                        assigned_initial_reviewer_id: str = '',
                        assigned_initial_reviewer_username: str = '',
                        assigned_final_approver_id: str = '',
                        assigned_final_approver_username: str = '',
                        command_template: dict | None = None,
                        target_devices: list | None = None,
                        commands: list | None = None,
                        rollback_plan: str = '',
                        risk_level: str = 'low',
                        scheduled_start: str = '',
                        scheduled_end: str = '',
                        authorization_exempt: bool = False,
                        emergency_reason: str = '',
                        emergency_review_owner_id: str = '',
                        emergency_review_due_at: str = '',
                        control_sheet: dict | None = None,
                        commit: bool = True) -> dict:
    order_id = str(uuid.uuid4())
    order_number = generate_order_number(conn)
    now = _utc_now_iso()
    conn.execute(
        '''
        INSERT INTO change_orders (
            id, order_number, title, description, incident_id, order_type, priority, status,
            requester_id, requester_username, tenant_id,
            assigned_initial_reviewer_id, assigned_initial_reviewer_username,
            assigned_final_approver_id, assigned_final_approver_username,
            command_template_json,
            target_devices_json, commands_json, rollback_plan, risk_level,
            scheduled_start, scheduled_end,
            authorization_exempt,
            emergency_reason, emergency_review_owner_id, emergency_review_due_at,
            emergency_review_status,
            control_sheet_json,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            order_id, order_number, title, description, incident_id, order_type, priority, status,
            requester_id, requester_username, tenant_id,
            assigned_initial_reviewer_id, assigned_initial_reviewer_username,
            assigned_final_approver_id, assigned_final_approver_username,
            json.dumps(command_template or {}, ensure_ascii=False),
            json.dumps(target_devices or [], ensure_ascii=False),
            json.dumps(commands or [], ensure_ascii=False),
            rollback_plan, risk_level,
            scheduled_start, scheduled_end,
            1 if authorization_exempt else 0,
            emergency_reason, emergency_review_owner_id,
            emergency_review_due_at or None,
            'pending' if order_type == 'emergency' and emergency_reason and emergency_review_owner_id and emergency_review_due_at else '',
            json.dumps(normalize_control_sheet_identity(control_sheet), ensure_ascii=False),
            now, now,
        ),
    )
    if commit:
        conn.commit()
    return get_change_order(conn, order_id)

def update_change_order(conn, order_id: str, updates: dict, *, commit: bool = True) -> dict | None:
    existing = get_change_order(conn, order_id)
    if not existing:
        return None
    allowed_fields = {
        'title', 'description', 'incident_id', 'order_type', 'priority', 'status',
        'approver_id', 'approver_username',
        'initial_reviewer_id', 'initial_reviewer_username',
        'final_approver_id', 'final_approver_username',
        'assigned_initial_reviewer_id', 'assigned_initial_reviewer_username',
        'assigned_final_approver_id', 'assigned_final_approver_username',
        'command_template_json',
        'target_devices_json', 'commands_json',
        'rollback_plan', 'risk_level',
        'scheduled_start', 'scheduled_end',
        'authorization_exempt',
        'emergency_reason', 'emergency_review_owner_id', 'emergency_review_due_at',
        'emergency_review_status', 'emergency_reviewed_by_id', 'emergency_reviewed_by',
        'emergency_reviewed_at', 'emergency_review_note',
        'actual_start', 'actual_end',
        'result_summary', 'result_detail_json',
        'approval_token', 'rejected_reason',
        'control_sheet_json',
    }
    # Convert list fields to JSON strings
    if 'target_devices' in updates:
        updates['target_devices_json'] = json.dumps(updates.pop('target_devices'), ensure_ascii=False)
    if 'commands' in updates:
        updates['commands_json'] = json.dumps(updates.pop('commands'), ensure_ascii=False)
    if 'result_detail' in updates:
        updates['result_detail_json'] = json.dumps(updates.pop('result_detail'), ensure_ascii=False)
    if 'command_template' in updates:
        updates['command_template_json'] = json.dumps(updates.pop('command_template'), ensure_ascii=False)
    if 'control_sheet' in updates:
        updates['control_sheet_json'] = json.dumps( normalize_control_sheet_identity(updates.pop('control_sheet')),  ensure_ascii=False,)
    set_parts = []
    values = []
    for key, val in updates.items():
        if key in allowed_fields:
            if key == 'authorization_exempt':
                # This flag is stored as INTEGER in the PostgreSQL schema.
                # psycopg2 binds Python bool as PostgreSQL BOOLEAN, which is
                # not implicitly assignable to an INTEGER column.
                val = 1 if val else 0
            set_parts.append(f"{key} = ?")
            values.append(val)
    if not set_parts:
        return existing
    set_parts.append("updated_at = ?")
    values.append(_utc_now_iso())
    values.append(order_id)
    conn.execute( f"UPDATE change_orders SET {', '.join(set_parts)} WHERE id = ?",  values,)
    if commit:
        conn.commit()
    return get_change_order(conn, order_id)

def get_change_order(conn, order_id: str, *, include_attachment_hashes: bool = True) -> dict | None:
    row = conn.execute("SELECT * FROM change_orders WHERE id = ?", (order_id,)).fetchone()
    if not row:
        return None
    order = _row_to_dict(row)
    # Fetch attachments
    attachments_rows = conn.execute(
        "SELECT id, file_path, file_name, file_size, created_at FROM change_order_control_sheet_attachments WHERE order_id = ? ORDER BY created_at ASC, id ASC",
        (order_id,)
    ).fetchall()
    order['control_sheet_attachments'] = []
    for attachment_row in attachments_rows:
        attachment = dict(attachment_row)
        file_path = attachment.pop('file_path', '')
        if include_attachment_hashes:
            attachment['sha256'] = _control_sheet_attachment_sha256(file_path)
        order['control_sheet_attachments'].append(attachment)
    # Add control_sheet_missing banner for historical/completed orders that
    # have no control_sheet data (e.g. rows created before the feature was
    # added).  The UI uses this flag to display a warning.
    cs = order.get('control_sheet') or {}
    has_cs_data = bool(cs)
    has_attachments = bool(order['control_sheet_attachments'])
    terminal_statuses = {'completed', 'rolled_back', 'cancelled', 'failed'}
    if order.get('status') in terminal_statuses and not has_cs_data and not has_attachments:
        order['control_sheet_missing'] = True
    else:
        order['control_sheet_missing'] = False
    return order

def _result_review_todo_sql(user_id: str, username: str) -> tuple[str, list[str]]:
    reviewer_id = f"COALESCE(NULLIF({_SAFE_CONTROL_SHEET_JSONB_SQL} #>> '{{co_reviewer,id}}', ''), {_SAFE_CONTROL_SHEET_JSONB_SQL} ->> 'co_reviewer_id', '')"
    reviewer_name = _CONTROL_SHEET_CO_REVIEWER_USERNAME_SQL
    initial_id = "COALESCE(NULLIF(initial_reviewer_id, ''), assigned_initial_reviewer_id, '')"
    initial_name = "COALESCE(NULLIF(initial_reviewer_username, ''), assigned_initial_reviewer_username, '')"
    return (
        f"((status = 'implementation_review' AND ({reviewer_id} = ? OR ({reviewer_id} = '' AND {reviewer_name} = ?))) OR "
        f"(status = 'implementation_result_review' AND ({initial_id} = ? OR ({initial_id} = '' AND {initial_name} = ?))))",
        [user_id, username, user_id, username],
    )

def _build_group_todo_conditions(groups: set[str], exclude_requester: str = '') -> tuple[list[str], list[str]]:
    """
    Build the 'group_todo' filter fragment (Property 6).
    Contracts:
    - initial_reviewer: status='initial_review' AND assigned_initial_reviewer_id is empty
    - final_approver: status='final_review' AND assigned_final_approver_id is empty
    """
    conditions = []
    params = []
    gconds = []
    if 'initial_reviewer' in groups:
        gconds.append("(status = 'initial_review' AND (assigned_initial_reviewer_id IS NULL OR assigned_initial_reviewer_id = ''))")
    if 'final_approver' in groups:
        gconds.append("(status = 'final_review' AND (assigned_final_approver_id IS NULL OR assigned_final_approver_id = ''))")
    if gconds:
        conditions.append(f"({' OR '.join(gconds)})")
        if exclude_requester:
            conditions.append("requester_username != ?")
            params.append(exclude_requester)
    else:
        conditions.append("1=0")
    return conditions, params

def _build_list_where(
    *,
    status: str = '',
    priority: str = '',
    search: str = '',
    requester: str = '',
    assignee: str = '',
    bookmarked_by: str = '',
    my_todo: str = '',
    group_todo: str = '',
    my_participated: str = '',
    my_drafts: str = '',
    order_type: str = '',
    created_from: str = '',
    created_to: str = '',
    completed_from: str = '',
    completed_to: str = '',
    scheduled_from: str = '',
    scheduled_to: str = '',
    exclude_requester: str = '',
    my_todo_kind: str = '',
    my_todo_user_id: str = '',
    tenant_id: str = '',
    requester_id: str = '',
) -> tuple[str, list]:
    """Build the WHERE clause and bound params shared by list and summary queries."""
    conditions = []
    params = []
    if tenant_id:
        conditions.append("tenant_id = ?")
        params.append(tenant_id)
    if requester_id:
        conditions.append("requester_id = ?")
        params.append(requester_id)
    business_todo_sql = (
        "(status IN ('implementing', 'failed', 'rollback_in_progress') AND ("
        f"{_CONTROL_SHEET_BUSINESS_CONFIRMER_ID_SQL} = ? OR "
        f"({_CONTROL_SHEET_BUSINESS_CONFIRMER_ID_SQL} = '' AND {_CONTROL_SHEET_BUSINESS_CONFIRMER_USERNAME_SQL} = ?) OR "
        f"({_CONTROL_SHEET_BUSINESS_CONFIRMER_ID_SQL} = '' AND {_CONTROL_SHEET_BUSINESS_CONFIRMER_USERNAME_SQL} = '' AND requester_id = ?)"
        "))"
    )
    business_todo_params = [my_todo_user_id, my_todo, my_todo_user_id]
    implementer_todo_sql = (
        f"({_CONTROL_SHEET_IMPLEMENTER_ID_SQL} = ? OR "
        f"({_CONTROL_SHEET_IMPLEMENTER_ID_SQL} = '' AND {_CONTROL_SHEET_IMPLEMENTER_USERNAME_SQL} = ?) OR "
        f"({_CONTROL_SHEET_IMPLEMENTER_ID_SQL} = '' AND {_CONTROL_SHEET_IMPLEMENTER_USERNAME_SQL} = '' AND requester_username = ?))"
    )
    implementer_todo_params = [my_todo_user_id, my_todo, my_todo]
    if my_drafts:
        conditions.append("(requester_username = ? AND status = 'draft')")
        params.append(my_drafts)
    elif my_participated:
        conditions.append(
            "("
            "requester_username = ?"
            " OR assigned_initial_reviewer_username = ?"
            " OR assigned_final_approver_username = ?"
            " OR initial_reviewer_username = ?"
            " OR final_approver_username = ?"
            " OR approver_username = ?"
            f" OR {_CONTROL_SHEET_CO_REVIEWER_USERNAME_SQL} = ?"
            ")"
        )
        params.extend([my_participated] * 7)
    elif my_todo:
        if my_todo_kind == 'review':
            conditions.append(
                "("
                "(assigned_initial_reviewer_username = ? AND status = 'initial_review' AND requester_username != ?)"
                " OR (assigned_final_approver_username = ? AND status = 'final_review' AND requester_username != ?)"
                ")"
            )
            params.extend([my_todo, my_todo, my_todo, my_todo])
        elif my_todo_kind == 'implement':
            # Explicit implementers own the operational queue. Historical
            # orders without an implementer retain the requester fallback.
            conditions.append("(status IN ('approved', 'implementing', 'executing', 'failed', 'rollback_in_progress') AND " + implementer_todo_sql + ")")
            params.extend(implementer_todo_params)
        elif my_todo_kind == 'personal':
            conditions.append(
                "((requester_username = ? AND status IN ('draft', 'rejected')) "
                "OR (status IN ('approved', 'implementing', 'executing', 'failed', 'rollback_in_progress') AND "
                + implementer_todo_sql
                + f") OR {business_todo_sql})"
            )
            params.extend([my_todo, *implementer_todo_params, *business_todo_params])
        elif my_todo_kind == 'modify':
            conditions.append("(requester_username = ? AND status IN ('draft', 'rejected'))")
            params.append(my_todo)
        elif my_todo_kind == 'business_verification':
            conditions.append(business_todo_sql)
            params.extend(business_todo_params)
        else:
            conditions.append(
                "("
                "(requester_username = ? AND status IN ('draft', 'rejected'))"
                " OR (assigned_initial_reviewer_username = ? AND status = 'initial_review' AND requester_username != ?)"
                " OR (assigned_final_approver_username = ? AND status = 'final_review' AND requester_username != ?)"
                " OR (status IN ('approved', 'implementing', 'executing', 'failed', 'rollback_in_progress') AND "
                + implementer_todo_sql
                + ")"
                f" OR {business_todo_sql}"
                ")"
            )
            params.extend([my_todo, my_todo, my_todo, my_todo, my_todo, *implementer_todo_params, *business_todo_params])
    if my_todo and my_todo_kind in {'', 'review', 'personal'} and not my_drafts and not my_participated:
        review_sql, review_params = _result_review_todo_sql(my_todo_user_id, my_todo)
        conditions[-1] = f"({conditions[-1]} OR {review_sql})"
        params.extend(review_params)
    if group_todo:
        groups = {g.strip() for g in group_todo.split(',') if g.strip()}
        g_conds, g_params = _build_group_todo_conditions(groups, exclude_requester)
        conditions.extend(g_conds)
        params.extend(g_params)
    if status:
        conditions.append("status = ?")
        params.append(status)
    if priority:
        conditions.append("priority = ?")
        params.append(priority)
    if requester:
        conditions.append("requester_username = ?")
        params.append(requester)
    if assignee:
        conditions.append(
            "(assigned_initial_reviewer_username = ? OR assigned_final_approver_username = ? "
            "OR initial_reviewer_username = ? OR final_approver_username = ? "
            f"OR {_CONTROL_SHEET_IMPLEMENTER_ID_SQL} = ? "
            f"OR {_CONTROL_SHEET_IMPLEMENTER_USERNAME_SQL} = ? "
            f"OR {_CONTROL_SHEET_BUSINESS_CONFIRMER_ID_SQL} = ? "
            f"OR {_CONTROL_SHEET_BUSINESS_CONFIRMER_USERNAME_SQL} = ?)"
        )
        params.extend([assignee, assignee, assignee, assignee, assignee, assignee, assignee, assignee])
    if bookmarked_by:
        conditions.append("id IN (SELECT order_id FROM change_order_bookmarks WHERE user_id = ?)")
        params.append(bookmarked_by)
    norm_search = search.strip() if search else ''
    if norm_search:
        escaped = norm_search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(
            "(order_number ILIKE ? ESCAPE '\\' OR title ILIKE ? ESCAPE '\\' OR description ILIKE ? ESCAPE '\\')"
        )
        like = f"%{escaped}%"
        params.extend([like, like, like])
    if order_type:
        conditions.append("order_type = ?")
        params.append(order_type)
    if created_from:
        conditions.append("created_at >= ?")
        params.append(_normalize_filter_bound_to_utc(created_from, is_upper=False))
    if created_to:
        conditions.append("created_at <= ?")
        params.append(_normalize_filter_bound_to_utc(created_to, is_upper=True))
    if completed_from:
        conditions.append("actual_end >= ?")
        params.append(_normalize_filter_bound_to_utc(completed_from, is_upper=False))
    if completed_to:
        conditions.append("actual_end <= ?")
        params.append(_normalize_filter_bound_to_utc(completed_to, is_upper=True))
    if scheduled_from:
        bound = _normalize_filter_bound_to_utc(scheduled_from, is_upper=False, naive_tz=_CHANGE_WINDOW_TIMEZONE)
        conditions.append(f"{_scheduled_col_as_timestamptz_sql('scheduled_start')} >= ?::timestamptz")
        params.append(bound)
    if scheduled_to:
        bound = _normalize_filter_bound_to_utc(scheduled_to, is_upper=True, naive_tz=_CHANGE_WINDOW_TIMEZONE)
        conditions.append(f"{_scheduled_col_as_timestamptz_sql('scheduled_end')} <= ?::timestamptz")
        params.append(bound)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return where, params


def list_change_orders(conn, *, page: int = 1, page_size: int = 20,
                       status: str = '', priority: str = '',
                       search: str = '', requester: str = '',
                       assignee: str = '',
                       bookmarked_by: str = '',
                       my_todo: str = '',
                       group_todo: str = '',
                       my_participated: str = '',
                       my_drafts: str = '',
                       order_type: str = '',
                       created_from: str = '',
                       created_to: str = '',
                       completed_from: str = '',
                       completed_to: str = '',
                       scheduled_from: str = '',
                       scheduled_to: str = '',
                       exclude_requester: str = '',
                       my_todo_kind: str = '',
                       my_todo_user_id: str = '',
                       tenant_id: str = '',
                       requester_id: str = '',
                       summary_only: bool = False) -> tuple[list[dict], int]:
    """List change orders with optional filters.

    View Filter Semantics (Property 6 contract — design.md §View Filter Semantics):

    ``my_drafts=U``
        Returns only rows where ``requester_username == U AND status == 'draft'``.
        This is a **strict** filter: no other statuses are included.

        **Rejected rows (status == 'rejected') do NOT appear here.**
        They belong in ``my_todo`` under the ``follow_up`` bucket
        (``requester_username == U AND status == 'rejected'``).
        Callers that want to show a user their rejected orders must use
        ``my_todo`` (optionally filtered by ``my_todo_kind='modify'``).

    ``my_todo=U``
        Returns rows partitioned into three buckets, each annotated with a
        ``todo_kind`` label:

        * ``review``   — ``assigned_initial_reviewer_username == U AND status == 'initial_review' AND requester_username != U``
                         OR ``assigned_final_approver_username == U AND status == 'final_review' AND requester_username != U``
        * ``implement`` — explicit control-sheet implementer (or requester for legacy orders
                          with no implementer) in an implementation status
        * ``business_verification`` — explicit business confirmer (or requester when no
                                      confirmer is configured) during implementation/rollback
        * ``modify``   — ``requester_username == U AND status IN ('draft', 'rejected')``

        The ``review`` bucket excludes rows where the requester is the same as
        the reviewer (dual-role orders are rejected at creation time by
        ``_validate_assignment_rules``; this exclusion is a belt-and-suspenders
        guard for any historical data).

    ``group_todo=G``
        Returns unassigned work items for permission group(s) ``G``:

        * ``initial_reviewer ∈ G`` → ``status == 'initial_review' AND (assigned_initial_reviewer_id IS NULL OR == '')``
        * ``final_approver ∈ G``   → ``status == 'final_review'   AND (assigned_final_approver_id   IS NULL OR == '')``

        Rows where ``requester_username == exclude_requester`` are excluded so
        that a user does not see their own orders in the group queue.

        The SQL fragment is produced by ``_build_group_todo_conditions`` and is
        shared with ``get_summary`` to keep both in lock-step.
    """
    where, params = _build_list_where(
        status=status,
        priority=priority,
        search=search,
        requester=requester,
        assignee=assignee,
        bookmarked_by=bookmarked_by,
        my_todo=my_todo,
        group_todo=group_todo,
        my_participated=my_participated,
        my_drafts=my_drafts,
        order_type=order_type,
        created_from=created_from,
        created_to=created_to,
        completed_from=completed_from,
        completed_to=completed_to,
        scheduled_from=scheduled_from,
        scheduled_to=scheduled_to,
        exclude_requester=exclude_requester,
        my_todo_kind=my_todo_kind,
        my_todo_user_id=my_todo_user_id,
        tenant_id=tenant_id,
        requester_id=requester_id,
    )
    total = conn.execute(f"SELECT COUNT(*) FROM change_orders {where}", params).fetchone()[0]
    offset = (page - 1) * page_size
    select_cols = _SUMMARY_LIST_COLUMNS if summary_only else "*"
    rows = conn.execute(
        f"SELECT {select_cols} FROM change_orders {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        params + [page_size, offset],
    ).fetchall()
    results = []
    attachments_map = {}
    if not summary_only:
        ids = [r['id'] for r in rows]
        if ids:
            placeholders = ','.join(['?'] * len(ids))
            att_rows = conn.execute(
                f"SELECT id, order_id, file_name, file_size FROM change_order_control_sheet_attachments WHERE order_id IN ({placeholders})",
                tuple(ids)
            ).fetchall()
            for ar in att_rows:
                oid = ar['order_id']
                if oid not in attachments_map:
                    attachments_map[oid] = []
                attachments_map[oid].append(dict(ar))
    for r in rows:
        if summary_only:
            d = _summary_row_to_dict(r)
        else:
            d = _row_to_dict(r)
            d['control_sheet_attachments'] = attachments_map.get(d['id'], [])
        # Add todo_kind label (Task 16.2 — Property 6 bucket labels)
        # Mapping per design.md §Fix Implementation 1.5 → 2 (extended in Step 9.7):
        #   review    — assigned initial/final reviewer + matching status + requester != U
        #   implement — requester == U AND status IN
        #               ('approved','implementing','executing','failed','rollback_in_progress')
        #               (the requester drives the entire post-approval lifecycle)
        #   modify    — requester == U AND status IN ('draft', 'rejected')
        # The review bucket excludes rows where requester_username == U (dual-role guard).
        if my_todo:
            req = d.get('requester_username', '')
            rev_initial = d.get('assigned_initial_reviewer_username', '')
            rev_final = d.get('assigned_final_approver_username', '')
            st = d.get('status', '')
            control_sheet = d.get('control_sheet') if isinstance(d.get('control_sheet'), dict) else {}
            implementer = control_sheet_implementer(control_sheet)
            business_confirmer = control_sheet_business_confirmer(control_sheet)
            is_implementer = (
                str(implementer.get('id') or '') == my_todo_user_id
                or ( not str(implementer.get('id') or '')  and str(implementer.get('username') or '') == my_todo)
                or ( not str(implementer.get('id') or '')  and not str(implementer.get('username') or '')  and req == my_todo)
            )
            is_business_verifier = (
                str(business_confirmer.get('id') or '') == my_todo_user_id
                or ( not str(business_confirmer.get('id') or '')  and str(business_confirmer.get('username') or '') == my_todo)
                or ( not str(business_confirmer.get('id') or '')  and not str(business_confirmer.get('username') or '')  and str(d.get('requester_id') or '') == my_todo_user_id)
            )
            if st in {'implementation_review', 'implementation_result_review'}:
                d['todo_kind'] = 'review'
            elif my_todo_kind == 'business_verification' and is_business_verifier and st in ('implementing', 'failed', 'rollback_in_progress'):
                d['todo_kind'] = 'business_verification'
            elif is_implementer and st in ('approved', 'implementing', 'executing', 'failed', 'rollback_in_progress'):
                d['todo_kind'] = 'implement'
            elif is_business_verifier and st in ('implementing', 'failed', 'rollback_in_progress'):
                d['todo_kind'] = 'business_verification'
            elif (rev_initial == my_todo and st == 'initial_review' and req != my_todo) or \
               (rev_final == my_todo and st == 'final_review' and req != my_todo):
                d['todo_kind'] = 'review'
            elif (
                req == my_todo
                and st in ('approved', 'implementing', 'executing', 'failed', 'rollback_in_progress')
                and not str(implementer.get('id') or '')
                and not str(implementer.get('username') or '')
            ):
                d['todo_kind'] = 'implement'
            elif req == my_todo and st in ('draft', 'rejected'):
                d['todo_kind'] = 'modify'
        elif group_todo:
            if d['status'] == 'initial_review':
                d['todo_kind'] = 'group_initial_review'
            elif d['status'] == 'final_review':
                d['todo_kind'] = 'group_final_review'
        results.append(d)
    return results, total

def get_summary(conn, user_id: str = '', username: str = '', *, tenant_id: str = '', requester_id: str = '') -> dict:
    summary_where = " WHERE tenant_id = ?" if tenant_id else ""
    summary_params = (tenant_id,) if tenant_id else ()
    if requester_id:
        summary_where += (" AND " if summary_where else " WHERE ") + "requester_id = ?"
        summary_params = (*summary_params, requester_id)
    total = 0
    by_status: dict[str, int] = {}
    by_priority: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for row in conn.execute(
        f"SELECT status, priority, order_type, COUNT(*) AS cnt FROM change_orders{summary_where} GROUP BY status, priority, order_type",
        summary_params,
    ):
        cnt = int(row['cnt'] or 0)
        total += cnt
        st = row['status']
        pr = row['priority']
        ot = row['order_type']
        by_status[st] = by_status.get(st, 0) + cnt
        by_priority[pr] = by_priority.get(pr, 0) + cnt
        by_type[ot] = by_type.get(ot, 0) + cnt
    my_todo_count = 0
    group_todo_count = 0
    bookmarked_count = 0
    if user_id:
        bm_conditions = ["b.user_id = ?"]
        bm_params: list[str] = [user_id]
        if tenant_id:
            bm_conditions.append("o.tenant_id = ?")
            bm_params.append(tenant_id)
        if requester_id:
            bm_conditions.append("o.requester_id = ?")
            bm_params.append(requester_id)
        bookmarked_count = conn.execute(
            f"SELECT COUNT(*) FROM change_order_bookmarks b "
            f"JOIN change_orders o ON o.id = b.order_id "
            f"WHERE {' AND '.join(bm_conditions)}",
            tuple(bm_params),
        ).fetchone()[0]
    if user_id and username:
        # Pure COUNT(*) using the exact same predicates as list_change_orders.
        todo_where, todo_params = _build_list_where(
            my_todo=username,
            my_todo_user_id=user_id,
            tenant_id=tenant_id,
        )
        my_todo_count = conn.execute(
            f"SELECT COUNT(*) FROM change_orders {todo_where}",
            todo_params,
        ).fetchone()[0]
        row = conn.execute('SELECT change_groups_json FROM users WHERE id = ?', (user_id,)).fetchone()
        groups = set()
        if row:
            raw_groups = row[0]
            if isinstance(raw_groups, str):
                try:
                    raw_groups = json.loads(raw_groups or '[]')
                except Exception:
                    raw_groups = []
            if isinstance(raw_groups, (list, tuple, set)):
                groups = {str(item or '').strip() for item in raw_groups if str(item or '').strip()}
        if groups and not requester_id:
            g_conds, g_params = _build_group_todo_conditions(groups, username)
            where = f"WHERE {' AND '.join(g_conds)}"
            if tenant_id:
                where += " AND tenant_id = ?"
                g_params.append(tenant_id)
            group_todo_count = conn.execute(f"SELECT COUNT(*) FROM change_orders {where}", tuple(g_params)).fetchone()[0]
    return {
        'total': total,
        'by_status': by_status,
        'by_priority': by_priority,
        'by_type': by_type,
        'my_todo_count': my_todo_count,
        'group_todo_count': group_todo_count,
        'bookmarked_count': bookmarked_count,
    }

def delete_change_order(conn, order_id: str, *, commit: bool = True) -> bool:
    row = conn.execute("SELECT id FROM change_orders WHERE id = ?", (order_id,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM change_order_bookmarks WHERE order_id = ?", (order_id,))
    conn.execute("DELETE FROM change_orders WHERE id = ?", (order_id,))
    if commit:
        conn.commit()
    return True
# ── Bookmarks ────────────────────────────────────────────────────────

def toggle_bookmark(conn, user_id: str, order_id: str) -> bool:
    """Toggle bookmark. Returns True if bookmarked, False if removed."""
    existing = conn.execute( "SELECT id FROM change_order_bookmarks WHERE user_id = ? AND order_id = ?",  (user_id, order_id),).fetchone()
    if existing:
        conn.execute("DELETE FROM change_order_bookmarks WHERE id = ?", (existing['id'],))
        conn.commit()
        return False
    conn.execute( "INSERT INTO change_order_bookmarks (id, user_id, order_id, created_at) VALUES (?, ?, ?, ?)",  (str(uuid.uuid4()), user_id, order_id, _now()),)
    conn.commit()
    return True

def get_user_bookmarks(conn, user_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT b.order_id FROM change_order_bookmarks b "
        "JOIN change_orders o ON o.id = b.order_id "
        "WHERE b.user_id = ?",
        (user_id,),
    ).fetchall()
    return [r['order_id'] for r in rows]
# ── Templates ────────────────────────────────────────────────────────

def save_order_as_template(conn, *, name: str, description: str,  order: dict, creator_id: str,  creator_username: str) -> dict:
    tid = str(uuid.uuid4())
    now = _now()
    conn.execute(
        """INSERT INTO change_order_templates
           (id, name, description, order_type, priority, target_devices_json,
            commands_json, rollback_plan, risk_level, creator_id,
            creator_username, source_order_id, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (tid, name, description, order.get('order_type', 'config_change'),
         order.get('priority', 'medium'),
         json.dumps(order.get('target_devices', []), ensure_ascii=False),
         json.dumps(order.get('commands', []), ensure_ascii=False),
         order.get('rollback_plan', ''),
         order.get('risk_level', 'low'),
         creator_id, creator_username, order.get('id', ''), now, now),
    )
    conn.commit()
    return {'id': tid, 'name': name, 'created_at': now}

def list_templates(conn, creator_id: str = '') -> list[dict]:
    if creator_id:
        rows = conn.execute( "SELECT * FROM change_order_templates WHERE creator_id = ? ORDER BY created_at DESC",  (creator_id,),).fetchall()
    else:
        rows = conn.execute( "SELECT * FROM change_order_templates ORDER BY created_at DESC").fetchall()
    result = []
    for r in rows:
        d = dict(r)
        for jf in ('target_devices_json', 'commands_json'):
            raw = d.get(jf, '') or ''
            try:
                d[jf.replace('_json', '')] = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                d[jf.replace('_json', '')] = []
        result.append(d)
    return result

def delete_template(conn, template_id: str) -> bool:
    row = conn.execute("SELECT id FROM change_order_templates WHERE id = ?", (template_id,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM change_order_templates WHERE id = ?", (template_id,))
    conn.commit()
    return True

def get_template(conn, template_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM change_order_templates WHERE id = ?", (template_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    for jf in ('target_devices_json', 'commands_json'):
        raw = d.get(jf, '') or ''
        try:
            d[jf.replace('_json', '')] = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            d[jf.replace('_json', '')] = []
    return d

def _summary_row_to_dict(row) -> dict:
    d = dict(row)
    raw = d.pop('control_sheet_json', '') or ''
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            parsed = {}
        d['control_sheet'] = normalize_control_sheet_identity(parsed)
    except (json.JSONDecodeError, TypeError):
        d['control_sheet'] = {}
    d['description'] = ''
    d['rollback_plan'] = ''
    d['target_devices'] = []
    d['commands'] = []
    d['command_template'] = {}
    d['result_detail'] = {}
    d['control_sheet_attachments'] = []
    if 'authorization_exempt' in d:
        d['authorization_exempt'] = bool(d.get('authorization_exempt'))
    return d


def _row_to_dict(row) -> dict:
    d = dict(row)
    for json_field in ('target_devices_json', 'commands_json', 'result_detail_json', 'command_template_json', 'control_sheet_json'):
        raw = d.get(json_field, '') or ''
        try:
            parsed = json.loads(raw)
            # Ensure dict types for template and control sheet
            if json_field in ('command_template_json', 'control_sheet_json') and not isinstance(parsed, dict):
                parsed = {}
            if json_field == 'control_sheet_json':
                parsed = normalize_control_sheet_identity(parsed)
            d[json_field.replace('_json', '')] = parsed
        except (json.JSONDecodeError, TypeError):
            if json_field in ('target_devices_json', 'commands_json'):
                d[json_field.replace('_json', '')] = []
            else:
                d[json_field.replace('_json', '')] = {}
    if 'authorization_exempt' in d:
        d['authorization_exempt'] = bool(d.get('authorization_exempt'))
    return d
