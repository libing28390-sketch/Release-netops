from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from typing import Optional
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from api.change_orders.helpers import ( _build_command_template_snapshot, _normalize_assignment_payload, _normalize_command_template_payload, _validate_assignment_rules, _validate_control_sheet_completeness, _validate_template_completeness, is_order_result_review_participant, is_template_required, resolve_active_order_implementer, validate_emergency_change_details, validate_template_parameters, )
from api.change_orders.schemas import ChangeOrderCreate, ChangeOrderUpdate, EmergencyReviewRequest, TemplateValidateRequest
from core.rbac import authorize_resource, enforce_resource_scope, is_global_administrator, require_change_requester, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
import database as database_module
from database import PROJECT_ROOT, get_db_connection
from services import incident_ticket_service
from services.audit_service import log_audit_event
from services.change_order_service import ( _today_str, control_sheet_business_confirmer, control_sheet_implementer, control_sheet_result_reviewer, create_change_order, delete_change_order, get_change_order, get_summary, list_change_orders, update_change_order, )
from services.monitoring_incident_service import append_incident_timeline
logger = logging.getLogger(__name__)
router = APIRouter()
_SERVER_MANAGED_FIELDS = { 'approver_id', 'approver_username', 'actual_start', 'actual_end', 'result_summary', 'result_detail', 'rejected_reason', }
_EMERGENCY_CLEAR_FIELDS = { 'emergency_reason': '', 'emergency_review_owner_id': '', 'emergency_review_due_at': None, 'emergency_review_status': '', 'emergency_reviewed_by_id': '', 'emergency_reviewed_by': '', 'emergency_reviewed_at': None, 'emergency_review_note': '', }
@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _utc_now_z() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
def _resolve_user_id_from_ref(ref: dict, conn=None) -> str:
    uid = str(ref.get('id') or '').strip()
    username = str(ref.get('username') or '').strip()
    if uid or not username:
        return uid
    if conn is not None:
        row = conn.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()
        return str(row['id'] or '') if row else ''
    with _db() as own_conn:
        row = own_conn.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()
        return str(row['id'] or '') if row else ''
def _require_change_order_access(order: dict, user: dict, action: str = 'view') -> None:
    if str(order.get('status') or '') in {'implementation_review', 'implementation_result_review'} and action != 'view':
        raise HTTPException(status_code=409, detail='实施结果审核中，不能修改工单或附件')
    tenant_id = str(order.get('tenant_id') or '').strip()
    user_id = str(user.get('user_id') or user.get('id') or '').strip()
    is_requester = bool(user_id and order.get('requester_id') and user_id == str(order.get('requester_id') or ''))
    confirmer_id = _resolve_user_id_from_ref(control_sheet_business_confirmer(order.get('control_sheet')))
    is_business_confirmer = bool(action == 'view' and user_id and confirmer_id and user_id == confirmer_id)
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user):
        if not tenant_id or not str(user.get('tenant_id') or '').strip() or tenant_id != tenant_scope_for_user(user):
            raise HTTPException(status_code=404, detail='Change order not found')
    is_result_review_participant = False
    if action == 'view' and user_id:
        with _db() as conn:
            is_result_review_participant = is_order_result_review_participant(conn, order, user_id)
    if user.get('role_profile') == 'Change Requester' and not (is_requester or is_business_confirmer or is_result_review_participant):
        raise HTTPException(status_code=404, detail='Change order not found')
    if is_business_confirmer or is_result_review_participant:
        return
    enforce_resource_scope(user, 'change_order', action, tenant_id=tenant_id or None)
def _require_tenant_view_scope(user: dict) -> str:
    tenant_scope = '' if is_global_administrator(user) else (tenant_scope_for_user(user) or '')
    if TENANT_ISOLATION_ENABLED and not tenant_scope and not is_global_administrator(user):
        raise HTTPException(status_code=403, detail='A tenant assignment is required')
    enforce_resource_scope(user, 'pam', 'view', tenant_id=tenant_scope or None)
    enforce_resource_scope(user, 'change_order', 'view', tenant_id=tenant_scope or None)
    return tenant_scope
def _load_order(
    conn,
    order_id: str,
    user: dict,
    action: str = 'view',
    *,
    for_update: bool = False,
    include_attachment_hashes: bool = True,
) -> dict:
    if for_update and database_module._USE_PG:
        conn.execute('SELECT id FROM change_orders WHERE id = ? FOR UPDATE', (order_id,))
    order = get_change_order(conn, order_id, include_attachment_hashes=include_attachment_hashes)
    if not order:
        raise HTTPException(status_code=404, detail='Change order not found')
    _require_change_order_access(order, user, action)
    return order
def _audit_order(conn, event_type: str, order: dict, user: dict, summary: str, *, severity: str = 'medium', details: dict | None = None, actor_id: str | None = None) -> None:
    kwargs: dict = { 'event_type': event_type, 'category': 'change_order', 'severity': severity, 'status': 'open', 'summary': summary, 'actor_id': actor_id if actor_id is not None else user.get('user_id'), 'actor_username': user.get('username'), 'actor_role': user.get('role'), 'target_type': 'change_order', 'target_id': order['id'], 'target_name': order['order_number'], 'conn': conn, }
    if details is not None:
        kwargs['details'] = details
    log_audit_event(**kwargs)
def _validate_incident_links(conn, incident_id: str, ticket_id: str, target_devices: list, user: dict) -> None:
    if not incident_id:
        return
    incident_ticket_service.validate_incident_target_devices(conn, incident_id=incident_id, target_devices=target_devices, user=user, action='view')
    if ticket_id:
        incident_ticket_service.validate_ticket_link_context(conn, ticket_id=ticket_id, incident_id=incident_id, target_devices=target_devices, user=user)
def _parse_iso_to_utc(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    return (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
@router.get('/change-orders/summary')
def api_change_order_summary(user=require_role("Viewer")):
    with _db() as conn:
        tenant_scope = _require_tenant_view_scope(user)
        requester_scope = str(user.get('user_id') or '') if user.get('role_profile') == 'Change Requester' else ''
        summary = get_summary( conn, user_id=str(user.get('user_id') or ''), username=user.get('username', ''), tenant_id=tenant_scope, requester_id=requester_scope, )
        return { 'success': True, 'data': summary, 'scope': {'kind': 'authorized_change_orders'}, 'as_of': datetime.now(timezone.utc).replace(microsecond=0).isoformat(), }
@router.get('/change-orders/assignment-options')
def api_change_order_assignment_options(user=require_role("Viewer")):
    tenant_id = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and not tenant_id and not is_global_administrator(user):
        raise HTTPException(status_code=403, detail='A tenant assignment is required')
    if not (authorize_resource(user, 'change_order', 'create', tenant_id=tenant_id or None) or authorize_resource(user, 'change_order', 'view', tenant_id=tenant_id or None)):
        raise HTTPException(status_code=403, detail='Insufficient permission to view change order assignees')
    clauses = ["LOWER(TRIM(COALESCE(status, ''))) = 'active'"]
    params: list[str] = []
    if not is_global_administrator(user) and tenant_id:
        clauses.append("COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?")
        params.append(tenant_id)
    with _db() as conn:
        rows = conn.execute( "SELECT id, username, role, role_profile, status, group_name, change_groups_json, display_name " f"FROM users WHERE {' AND '.join(clauses)} ORDER BY username", tuple(params), ).fetchall()
        options = []
        for row in rows:
            try:
                groups = json.loads(row['change_groups_json'] or '[]')
            except (TypeError, ValueError):
                groups = []
            options.append({ **{k: str(row[k] or '') for k in ('id', 'username', 'role', 'role_profile', 'status', 'group_name', 'display_name')}, 'change_groups': groups if isinstance(groups, list) else [], })
        return {'success': True, 'data': options}
@router.get('/change-orders')
def api_list_change_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str = Query('', description='Filter by status'),
    priority: str = Query('', description='Filter by priority'),
    search: str = Query('', description='Search in order number / title'),
    requester: str = Query('', description='Filter by requester username'),
    assignee: str = Query('', description='Filter by assignee (reviewer/approver)'),
    bookmarked: str = Query('', description='Filter bookmarked by user_id'),
    my_todo: str = Query('', description='Filter personal todo by username'),
    group_todo: str = Query('', description='Filter group todo by comma-separated change_groups'),
    my_participated: str = Query('', description='Filter orders where user is involved'),
    my_drafts: str = Query('', description='Filter draft orders by requester username'),
    order_type: str = Query('', description='Filter by order type'),
    created_from: str = Query('', description='Filter created_at >= ISO datetime'),
    created_to: str = Query('', description='Filter created_at <= ISO datetime'),
    completed_from: str = Query('', description='Filter actual_end >= ISO datetime'),
    completed_to: str = Query('', description='Filter actual_end <= ISO datetime'),
    scheduled_from: str = Query('', description='Filter scheduled_start >= ISO datetime'),
    scheduled_to: str = Query('', description='Filter scheduled_end <= ISO datetime'),
    my_todo_kind: str = Query('', description='Filter my_todo by kind (review/implement/business_verification/modify)'),
    mode: str = Query('', description='Use summary for compact list payload'),
    user=require_role("Viewer"),
):
    with _db() as conn:
        tenant_scope = _require_tenant_view_scope(user)
        requester_scope = str(user.get('user_id') or '') if user.get('role_profile') == 'Change Requester' else ''
        if ( user.get('role_profile') == 'Change Requester' and (my_todo or my_todo_kind == 'business_verification') and not (my_drafts or my_participated or group_todo) ):
            requester_scope = ''
            my_todo = str(user.get('username') or '')
            if not my_todo_kind or my_todo_kind == 'review':
                my_todo_kind = 'personal'
        try:
            orders, total = list_change_orders(
                conn, page=page, page_size=page_size, status=status, priority=priority, search=search,
                requester=requester, assignee=assignee, bookmarked_by=bookmarked, my_todo=my_todo,
                group_todo=group_todo, exclude_requester=user.get('username', ''), my_participated=my_participated,
                my_drafts=my_drafts, order_type=order_type, created_from=created_from, created_to=created_to,
                completed_from=completed_from, completed_to=completed_to, scheduled_from=scheduled_from,
                scheduled_to=scheduled_to, my_todo_kind=my_todo_kind,
                my_todo_user_id=str(user.get('user_id') or user.get('id') or ''),
                tenant_id=tenant_scope, requester_id=requester_scope,
                summary_only=(mode.strip().lower() == 'summary'),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {'success': True, 'data': orders, 'total': total, 'page': page, 'page_size': page_size}
@router.get('/change-orders/validate-ticket/{order_number}')
def api_validate_change_ticket(order_number: str, user=require_role("Viewer")):
    with _db() as conn:
        row = conn.execute( "SELECT id, order_number, title, status, scheduled_start, scheduled_end, tenant_id, requester_id " "FROM change_orders WHERE order_number = ?", (order_number.strip(),), ).fetchone()
        if not row:
            return {'success': True, 'data': {'found': False, 'valid': False, 'reason': 'not_found', 'message': '未找到该变更工单'}}
        order = dict(row)
        _require_change_order_access(order, user, 'view')
        status, scheduled_start, scheduled_end = order.get('status', ''), order.get('scheduled_start', ''), order.get('scheduled_end', '')
        base = {'found': True, 'status': status, 'title': order.get('title', ''), 'order_number': order.get('order_number', '')}
        if status not in {'approved', 'implementing'}:
            return {'success': True, 'data': {**base, 'valid': False, 'reason': 'invalid_status', 'message': f'工单状态为 {status}，必须已审批通过或处于实施中才能执行'}}
        now = datetime.now(timezone.utc)
        time_ok, reason, message = True, 'ok', ''
        if scheduled_start:
            start_dt = _parse_iso_to_utc(scheduled_start)
            if start_dt is None:
                time_ok, reason, message = False, 'invalid_schedule', f'计划开始时间格式无效：{scheduled_start}'
            elif now < start_dt:
                time_ok, reason, message = False, 'not_started', f'变更窗口尚未开始（计划开始：{scheduled_start}）'
        if time_ok and scheduled_end:
            end_dt = _parse_iso_to_utc(scheduled_end)
            if end_dt is None:
                time_ok, reason, message = False, 'invalid_schedule', f'计划结束时间格式无效：{scheduled_end}'
            elif now > end_dt:
                time_ok, reason, message = False, 'expired', f'变更窗口已超时（计划结束：{scheduled_end}）'
        return { 'success': True, 'data': {**base, 'valid': time_ok, 'reason': reason, 'scheduled_start': scheduled_start, 'scheduled_end': scheduled_end, 'message': message or '工单有效，可以执行'}, }
@router.get('/change-orders/{order_id}')
def api_get_change_order(order_id: str, user=require_role("Viewer")):
    with _db() as conn:
        return {'success': True, 'data': _load_order(conn, order_id, user, 'view')}
@router.get('/change-orders/{order_id}/timeline')
def api_get_change_order_timeline(order_id: str, user=require_role("Viewer")):
    with _db() as conn:
        _load_order(conn, order_id, user, 'view', include_attachment_hashes=False)
        rows = conn.execute( "SELECT id, event_type, summary, actor_username, created_at, details_json " "FROM audit_events WHERE category = 'change_order' AND target_id = ? ORDER BY created_at ASC, id ASC", (order_id,), ).fetchall()
        timeline = [ {k: dict(row).get(k, '') for k in ('id', 'event_type', 'summary', 'actor_username', 'created_at')} for row in rows ]
        return {'success': True, 'data': timeline}
@router.post('/change-orders/validate')
def api_validate_template(body: TemplateValidateRequest, user=require_role("Viewer")):
    with _db():
        errors = validate_template_parameters( scenario_id=body.scenario_id, source_kind=body.source_kind, platform=body.platform, variables=body.variables, target_devices=body.target_devices, )
        preview = {}
        if not errors:
            try:
                snapshot = _build_command_template_snapshot( {'scenario_id': body.scenario_id, 'source_kind': body.source_kind, 'platform': body.platform, 'variables': body.variables}, body.target_devices, 'draft', )
                preview = snapshot.get('preview') or {}
            except Exception as e:
                errors.append(f"生成预览失败: {str(e)}")
        return {'success': True, 'valid': not errors, 'errors': errors, 'preview': preview}
@router.post('/change-orders')
def api_create_change_order(body: ChangeOrderCreate, user=Depends(require_change_requester)):
    with _db() as conn:
        tenant_id = tenant_id_for_write(user=user)
        if TENANT_ISOLATION_ENABLED and not tenant_scope_for_user(user) and not is_global_administrator(user):
            raise HTTPException(status_code=403, detail='A tenant assignment is required to create a change order')
        enforce_resource_scope(user, 'pam', 'create_change', tenant_id=tenant_id or None)
        enforce_resource_scope(user, 'change_order', 'create', tenant_id=tenant_id or None)
        payload = _normalize_command_template_payload(_normalize_assignment_payload(conn, body.model_dump()))
        incident_id_value = str(payload.get('incident_id') or '').strip()
        incident_ticket_id = str(payload.get('incident_ticket_id') or '').strip()
        if incident_ticket_id and not incident_id_value:
            raise HTTPException(status_code=422, detail='incident_ticket_id requires incident_id')
        _validate_incident_links(conn, incident_id_value, incident_ticket_id, payload.get('target_devices') or [], user)
        if payload.get('status') not in {'draft', 'initial_review'}:
            raise HTTPException(status_code=400, detail='New change orders must start as draft or initial_review')
        if payload.get('status') == 'initial_review' and payload.get('order_type') == 'emergency':
            payload.update(validate_emergency_change_details(conn, {**payload, 'requester_id': str(user.get('user_id') or ''), 'tenant_id': tenant_id}))
        _validate_assignment_rules(user.get('username'), payload)
        if is_template_required():
            _validate_template_completeness(payload)
        if payload.get('status') != 'draft' and not payload.get('assigned_initial_reviewer_id'):
            raise HTTPException(status_code=400, detail='提交初审时必须指定初审人')
        if payload.get('status') == 'initial_review':
            _validate_control_sheet_completeness(conn, None, payload, 'initial_review')
        if database_module._USE_PG:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (f"change_order_number:{_today_str()}",))
        order = create_change_order(
            conn,
            title=payload['title'], description=payload['description'], incident_id=payload.get('incident_id', ''),
            order_type=payload['order_type'], priority=payload['priority'], status=payload.get('status', 'draft'),
            requester_id=user.get('user_id', ''), requester_username=user.get('username', ''), tenant_id=tenant_id,
            assigned_initial_reviewer_id=payload.get('assigned_initial_reviewer_id', ''),
            assigned_initial_reviewer_username=payload.get('assigned_initial_reviewer_username', ''),
            assigned_final_approver_id=payload.get('assigned_final_approver_id', ''),
            assigned_final_approver_username=payload.get('assigned_final_approver_username', ''),
            command_template=payload.get('command_template') or {}, target_devices=payload['target_devices'],
            commands=payload['commands'], rollback_plan=payload['rollback_plan'], risk_level=payload['risk_level'],
            scheduled_start=payload['scheduled_start'], scheduled_end=payload['scheduled_end'],
            authorization_exempt=bool(payload.get('authorization_exempt')),
            emergency_reason=str(payload.get('emergency_reason') or ''),
            emergency_review_owner_id=str(payload.get('emergency_review_owner_id') or ''),
            emergency_review_due_at=str(payload.get('emergency_review_due_at') or ''),
            control_sheet=payload.get('control_sheet') or {}, commit=False,
        )
        _audit_order( conn, 'change_order.created', order, user, f"变更工单 {order['order_number']} 已创建: {payload['title']}", details={ 'assigned_initial_reviewer_id': payload.get('assigned_initial_reviewer_id', ''), 'assigned_final_approver_id': payload.get('assigned_final_approver_id', ''), }, )
        if payload.get('incident_id'):
            append_incident_timeline( conn, str(payload['incident_id']), 'work_order_created', str(user.get('username') or 'system'), f"Work order {order['order_number']} created for incident", {'order_id': order['id'], 'order_number': order['order_number'], 'status': order.get('status')}, )
        if incident_ticket_id:
            incident_ticket_service.link_change_order( conn, ticket_id=incident_ticket_id, change_order_id=str(order['id']), incident_id=incident_id_value, target_devices=payload.get('target_devices') or [], actor=user, )
        conn.commit()
        return {'success': True, 'data': order, 'message': f"工单 {order['order_number']} 创建成功"}
@router.put('/change-orders/{order_id}')
def api_update_change_order(order_id: str, body: ChangeOrderUpdate, user=require_role("Viewer")):
    with _db() as conn:
        raw_updates = body.model_dump(exclude_none=True)
        if not raw_updates:
            raise HTTPException(status_code=400, detail='No fields to update')
        existing = _load_order(conn, order_id, user, 'update', for_update=True)
        if user.get('role') != 'Administrator' and str(existing.get('requester_id') or '') != str(user.get('user_id') or ''):
            raise HTTPException(status_code=403, detail='Only the requester or an administrator can edit this change order')
        if existing.get('status') not in {'draft', 'rejected'}:
            raise HTTPException(status_code=409, detail='Only draft or rejected change orders can be edited')
        if forbidden := sorted(_SERVER_MANAGED_FIELDS.intersection(raw_updates)):
            raise HTTPException(status_code=400, detail=f'Server-managed fields cannot be updated directly: {", ".join(forbidden)}')
        target_status = raw_updates.get('status', existing.get('status'))
        allowed_statuses = {'draft', 'initial_review'} | ({'rejected'} if existing.get('status') == 'rejected' else set())
        if target_status not in allowed_statuses:
            raise HTTPException(status_code=400, detail=f'Invalid edit status: {target_status}')
        updates = _normalize_command_template_payload(_normalize_assignment_payload(conn, raw_updates))
        if existing.get('status') == 'rejected' and target_status in {'draft', 'initial_review'}:
            updates.update({k: '' for k in ( 'initial_reviewer_id', 'initial_reviewer_username', 'final_approver_id', 'final_approver_username', 'approver_id', 'approver_username', 'assigned_final_approver_id', 'assigned_final_approver_username', )})
            result_detail = dict(existing.get('result_detail') or {})
            for key in ('initial_review_at', 'approved_at', 'rejected_by', 'rejected_at', 'rejected_stage'):
                result_detail.pop(key, None)
            updates['result_detail'] = result_detail
        full_payload = {**existing, **updates}
        if full_payload.get('order_type') != 'emergency':
            updates.update(_EMERGENCY_CLEAR_FIELDS)
            full_payload = {**existing, **updates}
        elif target_status == 'initial_review':
            validated = validate_emergency_change_details(conn, full_payload)
            updates.update({ **_EMERGENCY_CLEAR_FIELDS, 'emergency_reason': validated['emergency_reason'], 'emergency_review_owner_id': validated['emergency_review_owner_id'], 'emergency_review_due_at': validated['emergency_review_due_at'], 'emergency_review_status': 'pending', })
            full_payload = {**existing, **updates}
        _validate_assignment_rules(existing.get('requester_username'), full_payload)
        linked_ticket = conn.execute( "SELECT t.id, t.source_incident_id FROM incident_ticket_links l " "JOIN incident_tickets t ON t.id = l.ticket_id WHERE l.change_order_id = ? ORDER BY l.created_at, l.id LIMIT 1", (order_id,), ).fetchone()
        resulting_incident_id = str(full_payload.get('incident_id') or '').strip()
        if linked_ticket and resulting_incident_id != str(linked_ticket['source_incident_id'] or ''):
            raise HTTPException(status_code=422, detail='A linked incident ticket must remain aligned with incident_id')
        _validate_incident_links(conn, resulting_incident_id, str(linked_ticket['id']) if linked_ticket else '', full_payload.get('target_devices') or [], user)
        if full_payload.get('status') == 'initial_review' and not full_payload.get('assigned_initial_reviewer_id'):
            raise HTTPException(status_code=400, detail='An initial reviewer is required before submission')
        if is_template_required():
            _validate_template_completeness(full_payload)
        if full_payload.get('status') == 'initial_review' and existing.get('status') != 'initial_review':
            _validate_control_sheet_completeness(conn, order_id, full_payload, 'initial_review')
        order = update_change_order(conn, order_id, updates, commit=False)
        _audit_order(conn, 'change_order.updated', order, user, f"变更工单 {order['order_number']} 已更新", severity='low', details=updates)
        conn.commit()
        return {'success': True, 'data': order}
@router.post('/change-orders/{order_id}/emergency-review')
def api_record_emergency_review(order_id: str, body: EmergencyReviewRequest, user=require_role("Operator")):
    outcome, note = str(body.outcome or '').strip(), str(body.note or '').strip()
    if outcome not in {'accepted', 'follow_up_required'}:
        raise HTTPException(status_code=422, detail='事后复核结论无效')
    if not note or len(note) > 4000:
        raise HTTPException(status_code=422, detail='事后复核说明必填且不能超过 4000 字')
    with _db() as conn:
        order = _load_order(conn, order_id, user, 'update', for_update=True)
        if str(order.get('order_type') or '') != 'emergency':
            raise HTTPException(status_code=409, detail='该工单不是紧急变更')
        if str(order.get('emergency_review_status') or '') != 'pending':
            raise HTTPException(status_code=409, detail='该紧急变更已完成事后复核')
        if str(order.get('status') or '') not in {'completed', 'rolled_back'} or not order.get('actual_end'):
            raise HTTPException(status_code=409, detail='实施结果完成或已回退后，才能进行事后复核')
        actor_id = str(user.get('user_id') or user.get('id') or '')
        if not str(order.get('emergency_review_owner_id') or '') or actor_id != str(order.get('emergency_review_owner_id') or ''):
            raise HTTPException(status_code=403, detail='只有指定的事后复核人可以登记复核结论')
        if actor_id == str(order.get('requester_id') or ''):
            raise HTTPException(status_code=403, detail='申请人不能复核自己的紧急变更')
        implementer_id = _resolve_user_id_from_ref(control_sheet_implementer(order.get('control_sheet')), conn=conn)
        if actor_id and actor_id == implementer_id:
            raise HTTPException(status_code=403, detail='实施人不能复核自己的紧急变更')
        now = _utc_now_z()
        result_detail = dict(order.get('result_detail') or {})
        result_detail['emergency_post_review'] = { 'outcome': outcome, 'note': note, 'reviewer_id': actor_id, 'reviewer_username': str(user.get('username') or ''), 'reviewed_at': now, }
        updated = update_change_order( conn, order_id, { 'emergency_review_status': outcome, 'emergency_reviewed_by_id': actor_id, 'emergency_reviewed_by': str(user.get('username') or ''), 'emergency_reviewed_at': now, 'emergency_review_note': note, 'result_detail': result_detail, }, commit=False, )
        _audit_order( conn, 'change_order.emergency_post_review', order, user, f"紧急变更 {order['order_number']} 事后复核：{outcome}", severity='medium' if outcome == 'accepted' else 'high', details={'outcome': outcome, 'review_note': note}, actor_id=actor_id, )
        conn.commit()
        return {'success': True, 'order': updated}
@router.delete('/change-orders/{order_id}')
def api_delete_change_order(order_id: str, user=require_role("Administrator")):
    with _db() as conn:
        existing = _load_order(conn, order_id, user, 'delete', include_attachment_hashes=False)
        att_rows = conn.execute(
            'SELECT file_path FROM change_order_control_sheet_attachments WHERE order_id = ?',
            (order_id,),
        ).fetchall()
        attachment_paths = [str(row['file_path'] or '') for row in att_rows if row['file_path']]
        delete_change_order(conn, order_id, commit=False)
        _audit_order(conn, 'change_order.deleted', existing, user, f"变更工单 {existing['order_number']} 已删除", severity='high')
        conn.commit()
    for file_path in attachment_paths:
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                logger.warning('Failed to remove attachment file for deleted change order %s', order_id, exc_info=True)
    return {'success': True, 'message': f"工单 {existing['order_number']} 已删除"}
@router.get('/change-orders/{order_id}/attachments/{attachment_id}')
def api_get_attachment(order_id: str, attachment_id: str, user=require_role("Viewer")):
    with _db() as conn:
        _load_order(conn, order_id, user, 'view', include_attachment_hashes=False)
        row = conn.execute( 'SELECT file_path, file_name FROM change_order_control_sheet_attachments WHERE id = ? AND order_id = ?', (attachment_id, order_id), ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Attachment not found')
        return FileResponse(row['file_path'], filename=row['file_name'])
@router.delete('/change-orders/{order_id}/attachments/{attachment_id}')
def api_delete_attachment(order_id: str, attachment_id: str, user=require_role("Operator")):
    with _db() as conn:
        order = _load_order(conn, order_id, user, 'update', include_attachment_hashes=False)
        if str(order.get('status') or '') in {'completed', 'rolled_back', 'cancelled'}:
            raise HTTPException(status_code=409, detail='终态工单不能更改附件')
        if str(order.get('status') or '') in {'implementing', 'executing'} and str((order.get('result_detail') or {}).get('execution_started_at') or '').strip():
            raise HTTPException(status_code=409, detail='设备操作已经开始，不能更改附件')
        row = conn.execute( 'SELECT file_path FROM change_order_control_sheet_attachments WHERE id = ? AND order_id = ?', (attachment_id, order_id), ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Attachment not found')
        file_path = row['file_path']
        conn.execute('DELETE FROM change_order_control_sheet_attachments WHERE id = ?', (attachment_id,))
        from api.change_orders.attachments import _record_attachment_scope_change
        _record_attachment_scope_change(conn, order, user, reason=f'工单附件已删除: {attachment_id}', occurred_at=_utc_now_z())
        conn.commit()
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                logger.warning('Failed to remove deleted change-order attachment file', exc_info=True)
        return {'success': True, 'message': '附件已删除'}
