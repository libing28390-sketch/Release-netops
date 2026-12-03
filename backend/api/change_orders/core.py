import logging
import os
import json
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Body
from fastapi.responses import FileResponse
from database import get_db_connection, PROJECT_ROOT
from core.rbac import (
    authorize_resource,
    enforce_resource_scope,
    is_global_administrator,
    require_change_requester,
    require_role,
)
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from services.audit_service import log_audit_event
from services.monitoring_incident_service import append_incident_timeline
from services.change_order_service import (
    create_change_order,
    update_change_order,
    get_change_order,
    list_change_orders,
    get_summary,
    delete_change_order,
    control_sheet_business_confirmer,
    control_sheet_implementer,
    control_sheet_result_reviewer,
)
from services import incident_ticket_service
from api.change_orders.schemas import (
    TemplateValidateRequest,
    ChangeOrderCreate,
    ChangeOrderUpdate,
    EmergencyReviewRequest,
)
from api.change_orders.helpers import (
    is_template_required,
    validate_template_parameters,
    _build_command_template_snapshot,
    _normalize_assignment_payload,
    _normalize_command_template_payload,
    _validate_assignment_rules,
    _validate_template_completeness,
    _validate_control_sheet_completeness,
    validate_emergency_change_details,
    resolve_active_order_implementer,
    is_order_result_review_participant,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _require_change_order_access(order: dict, user: dict, action: str = 'view') -> None:
    """Apply tenant, resource-action, and requester ownership checks to an order."""
    if str(order.get('status') or '') in {'implementation_review', 'implementation_result_review'} and action != 'view':
        raise HTTPException(status_code=409, detail='实施结果审核中，不能修改工单或附件')
    tenant_id = str(order.get('tenant_id') or '').strip()
    user_id = str(user.get('user_id') or user.get('id') or '').strip()
    requester_id = str(order.get('requester_id') or '')
    is_requester = bool(user_id and requester_id and user_id == requester_id)
    business_confirmer = control_sheet_business_confirmer(order.get('control_sheet'))
    confirmer_id = str(business_confirmer.get('id') or '').strip()
    if not confirmer_id and str(business_confirmer.get('username') or '').strip():
        conn = get_db_connection()
        try:
            confirmer_row = conn.execute(
                'SELECT id FROM users WHERE username = ?',
                (str(business_confirmer.get('username') or '').strip(),),
            ).fetchone()
            confirmer_id = str(confirmer_row['id'] or '') if confirmer_row else ''
        finally:
            conn.close()
    is_business_confirmer = bool(
        action == 'view'
        and user_id
        and confirmer_id
        and user_id == confirmer_id
    )
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user):
        if not tenant_id or not str(user.get('tenant_id') or '').strip():
            raise HTTPException(status_code=404, detail='Change order not found')
        if tenant_id != tenant_scope_for_user(user):
            raise HTTPException(status_code=404, detail='Change order not found')
    is_result_review_participant = False
    if action == 'view' and user_id:
        conn = get_db_connection()
        try:
            is_result_review_participant = is_order_result_review_participant(conn, order, user_id)
        finally:
            conn.close()
    if user.get('role_profile') == 'Change Requester':
        if not is_requester and not is_business_confirmer and not is_result_review_participant:
            raise HTTPException(status_code=404, detail='Change order not found')
    if is_business_confirmer or is_result_review_participant:
        # This grants view access to this single order so the named confirmer
        # or result reviewer can review evidence. It does not grant update or
        # assignment actions.
        return
    enforce_resource_scope(user, 'change_order', action, tenant_id=tenant_id or None)


def _parse_iso_to_utc(value: str) -> Optional[datetime]:
    """Parse stored change-window timestamps using the same UTC policy as execution."""
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

# ── Summary ──────────────────────────────────────────────────────────

@router.get('/change-orders/summary')
def api_change_order_summary(user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        tenant_scope = '' if is_global_administrator(user) else (tenant_scope_for_user(user) or '')
        if TENANT_ISOLATION_ENABLED and not tenant_scope and not is_global_administrator(user):
            raise HTTPException(status_code=403, detail='A tenant assignment is required')
        enforce_resource_scope(user, 'pam', 'view', tenant_id=tenant_scope or None)
        enforce_resource_scope(user, 'change_order', 'view', tenant_id=tenant_scope or None)
        requester_scope = (
            str(user.get('user_id') or '')
            if user.get('role_profile') == 'Change Requester'
            else ''
        )
        summary = get_summary(
            conn,
            user_id=str(user.get('user_id') or ''),
            username=user.get('username', ''),
            tenant_id=tenant_scope,
            requester_id=requester_scope,
        )
        return {
            'success': True,
            'data': summary,
            'scope': {'kind': 'authorized_change_orders'},
            'as_of': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
    finally:
        conn.close()


@router.get('/change-orders/assignment-options')
def api_change_order_assignment_options(user=require_role("Viewer")):
    """Return minimal same-tenant identities needed to assign a change order."""
    tenant_id = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and not tenant_id and not is_global_administrator(user):
        raise HTTPException(status_code=403, detail='A tenant assignment is required')

    can_create = authorize_resource(
        user, 'change_order', 'create', tenant_id=tenant_id or None,
    )
    can_view = authorize_resource(
        user, 'change_order', 'view', tenant_id=tenant_id or None,
    )
    if not can_create and not can_view:
        raise HTTPException(status_code=403, detail='Insufficient permission to view change order assignees')

    clauses = ["LOWER(TRIM(COALESCE(status, ''))) = 'active'"]
    params: list[str] = []
    if not is_global_administrator(user) and tenant_id:
        clauses.append("COALESCE(NULLIF(tenant_id, ''), 'tenant-default') = ?")
        params.append(tenant_id)

    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, username, role, role_profile, status, group_name, "
            "change_groups_json, display_name FROM users WHERE "
            + ' AND '.join(clauses) + ' ORDER BY username',
            tuple(params),
        ).fetchall()
        options = []
        for row in rows:
            try:
                groups = json.loads(row['change_groups_json'] or '[]')
            except (TypeError, ValueError):
                groups = []
            options.append({
                'id': str(row['id'] or ''),
                'username': str(row['username'] or ''),
                'role': str(row['role'] or ''),
                'role_profile': str(row['role_profile'] or ''),
                'status': str(row['status'] or ''),
                'group_name': str(row['group_name'] or ''),
                'display_name': str(row['display_name'] or ''),
                'change_groups': groups if isinstance(groups, list) else [],
            })
        return {'success': True, 'data': options}
    finally:
        conn.close()


# ── List / Search ────────────────────────────────────────────────────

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
    user=require_role("Viewer"),
):
    conn = get_db_connection()
    try:
        tenant_scope = '' if is_global_administrator(user) else (tenant_scope_for_user(user) or '')
        if TENANT_ISOLATION_ENABLED and not tenant_scope and not is_global_administrator(user):
            raise HTTPException(status_code=403, detail='A tenant assignment is required')
        enforce_resource_scope(user, 'pam', 'view', tenant_id=tenant_scope or None)
        enforce_resource_scope(user, 'change_order', 'view', tenant_id=tenant_scope or None)
        requester_scope = (
            str(user.get('user_id') or '')
            if user.get('role_profile') == 'Change Requester'
            else ''
        )
        if (
            user.get('role_profile') == 'Change Requester'
            and (my_todo or my_todo_kind == 'business_verification')
            and not my_drafts
            and not my_participated
            and not group_todo
        ):
            # The service applies exact requester/implementer/confirmer
            # predicates to a personal todo query. Do not widen unrelated list filters.
            requester_scope = ''
            my_todo = str(user.get('username') or '')
            if not my_todo_kind or my_todo_kind == 'review':
                my_todo_kind = 'personal'
        orders, total = list_change_orders(
            conn, page=page, page_size=page_size,
            status=status, priority=priority,
            search=search, requester=requester,
            assignee=assignee, bookmarked_by=bookmarked,
            my_todo=my_todo, group_todo=group_todo,
            exclude_requester=user.get('username', ''),
            my_participated=my_participated, my_drafts=my_drafts,
            order_type=order_type,
            created_from=created_from, created_to=created_to,
            completed_from=completed_from, completed_to=completed_to,
            scheduled_from=scheduled_from, scheduled_to=scheduled_to,
            my_todo_kind=my_todo_kind,
            my_todo_user_id=str(user.get('user_id') or user.get('id') or ''),
            tenant_id=tenant_scope,
            requester_id=requester_scope,
        )
        return {'success': True, 'data': orders, 'total': total, 'page': page, 'page_size': page_size}
    finally:
        conn.close()


# ── Validate ticket for automation execution ─────────────────────────

@router.get('/change-orders/validate-ticket/{order_number}')
def api_validate_change_ticket(order_number: str, user=require_role("Viewer")):
    """Validate a change order number for automation execution time window check."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, order_number, title, status, scheduled_start, scheduled_end, tenant_id, requester_id FROM change_orders WHERE order_number = ?",
            (order_number.strip(),),
        ).fetchone()
        if not row:
            return {
                'success': True,
                'data': {
                    'found': False,
                    'valid': False,
                    'reason': 'not_found',
                    'message': '未找到该变更工单',
                },
            }
        order = dict(row)
        _require_change_order_access(order, user, 'view')
        status = order.get('status', '')
        scheduled_start = order.get('scheduled_start', '')
        scheduled_end = order.get('scheduled_end', '')

        # Check status: only approved/implementing orders allow execution
        executable_statuses = {'approved', 'implementing'}
        if status not in executable_statuses:
            return {
                'success': True,
                'data': {
                    'found': True,
                    'valid': False,
                    'reason': 'invalid_status',
                    'status': status,
                    'title': order.get('title', ''),
                    'order_number': order.get('order_number', ''),
                    'message': f'工单状态为 {status}，必须已审批通过或处于实施中才能执行',
                },
            }

        # Check time window
        now = datetime.now(timezone.utc)
        time_ok = True
        reason = 'ok'
        message = ''

        if scheduled_start:
            start_dt = _parse_iso_to_utc(scheduled_start)
            if start_dt is None:
                time_ok = False
                reason = 'invalid_schedule'
                message = f'计划开始时间格式无效：{scheduled_start}'
            elif now < start_dt:
                time_ok = False
                reason = 'not_started'
                message = f'变更窗口尚未开始（计划开始：{scheduled_start}）'

        if time_ok and scheduled_end:
            end_dt = _parse_iso_to_utc(scheduled_end)
            if end_dt is None:
                time_ok = False
                reason = 'invalid_schedule'
                message = f'计划结束时间格式无效：{scheduled_end}'
            elif now > end_dt:
                time_ok = False
                reason = 'expired'
                message = f'变更窗口已超时（计划结束：{scheduled_end}）'

        return {
            'success': True,
            'data': {
                'found': True,
                'valid': time_ok,
                'reason': reason,
                'status': status,
                'title': order.get('title', ''),
                'order_number': order.get('order_number', ''),
                'scheduled_start': scheduled_start,
                'scheduled_end': scheduled_end,
                'message': message or '工单有效，可以执行',
            },
        }
    finally:
        conn.close()


@router.get('/change-orders/{order_id}')
def api_get_change_order(order_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        order = get_change_order(conn, order_id)
        if not order:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(order, user, 'view')
        return {'success': True, 'data': order}
    finally:
        conn.close()


@router.get('/change-orders/{order_id}/timeline')
def api_get_change_order_timeline(order_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        order = get_change_order(conn, order_id)
        if not order:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(order, user, 'view')
        rows = conn.execute(
            '''
            SELECT id, event_type, summary, actor_username, created_at, details_json
            FROM audit_events
            WHERE category = 'change_order' AND target_id = ?
            ORDER BY created_at ASC, id ASC
            ''',
            (order_id,),
        ).fetchall()
        timeline = []
        for row in rows:
            item = dict(row)
            timeline.append({
                'id': item.get('id', ''),
                'event_type': item.get('event_type', ''),
                'summary': item.get('summary', ''),
                'actor_username': item.get('actor_username', ''),
                'created_at': item.get('created_at', ''),
            })
        return {'success': True, 'data': timeline}
    finally:
        conn.close()


# ── Create ───────────────────────────────────────────────────────────

@router.post('/change-orders/validate')
def api_validate_template(body: TemplateValidateRequest, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        errors = validate_template_parameters(
            scenario_id=body.scenario_id,
            source_kind=body.source_kind,
            platform=body.platform,
            variables=body.variables,
            target_devices=body.target_devices
        )

        preview = {}
        if not errors:
            try:
                snapshot = _build_command_template_snapshot({
                    'scenario_id': body.scenario_id,
                    'source_kind': body.source_kind,
                    'platform': body.platform,
                    'variables': body.variables
                }, body.target_devices, 'draft')
                preview = snapshot.get('preview') or {}
            except Exception as e:
                errors.append(f"生成预览失败: {str(e)}")

        return {
            'success': True,
            'valid': len(errors) == 0,
            'errors': errors,
            'preview': preview
        }
    finally:
        conn.close()


@router.post('/change-orders')
def api_create_change_order(body: ChangeOrderCreate, user=Depends(require_change_requester)):
    conn = get_db_connection()
    try:
        tenant_id = tenant_id_for_write(user=user)
        if TENANT_ISOLATION_ENABLED and not tenant_scope_for_user(user) and not is_global_administrator(user):
            raise HTTPException(status_code=403, detail='A tenant assignment is required to create a change order')
        enforce_resource_scope(user, 'pam', 'create_change', tenant_id=tenant_id or None)
        enforce_resource_scope(user, 'change_order', 'create', tenant_id=tenant_id or None)
        payload = _normalize_assignment_payload(conn, body.model_dump())
        payload = _normalize_command_template_payload(payload)
        incident_id_value = str(payload.get('incident_id') or '').strip()
        incident_ticket_id = str(payload.get('incident_ticket_id') or '').strip()
        if incident_ticket_id and not incident_id_value:
            raise HTTPException(status_code=422, detail='incident_ticket_id requires incident_id')
        if incident_id_value:
            incident_ticket_service.validate_incident_target_devices(
                conn,
                incident_id=incident_id_value,
                target_devices=payload.get('target_devices') or [],
                user=user,
                action='view',
            )
            if incident_ticket_id:
                incident_ticket_service.validate_ticket_link_context(
                    conn,
                    ticket_id=incident_ticket_id,
                    incident_id=incident_id_value,
                    target_devices=payload.get('target_devices') or [],
                    user=user,
                )

        if payload.get('status') not in {'draft', 'initial_review'}:
            raise HTTPException(status_code=400, detail='New change orders must start as draft or initial_review')

        if payload.get('status') == 'initial_review' and payload.get('order_type') == 'emergency':
            payload.update(validate_emergency_change_details(conn, {
                **payload,
                'requester_id': str(user.get('user_id') or ''),
                'tenant_id': tenant_id,
            }))
        
        _validate_assignment_rules(user.get('username'), payload)
        
        if is_template_required():
            _validate_template_completeness(payload)

        if payload.get('status') != 'draft' and not payload.get('assigned_initial_reviewer_id'):
            raise HTTPException(status_code=400, detail='提交初审时必须指定初审人')
        
        if payload.get('status') == 'initial_review':
            _validate_control_sheet_completeness(conn, None, payload, 'initial_review')

        # The human-readable number is derived from the current daily maximum;
        # serialize PostgreSQL creators to avoid duplicate numbers under load.
        import database as database_module
        if database_module._USE_PG:
            conn.execute('LOCK TABLE change_orders IN SHARE ROW EXCLUSIVE MODE')

        order = create_change_order(
            conn,
            title=payload['title'],
            description=payload['description'],
            incident_id=payload.get('incident_id', ''),
            order_type=payload['order_type'],
            priority=payload['priority'],
            status=payload.get('status', 'draft'),
            requester_id=user.get('user_id', ''),
            requester_username=user.get('username', ''),
            tenant_id=tenant_id,
            assigned_initial_reviewer_id=payload.get('assigned_initial_reviewer_id', ''),
            assigned_initial_reviewer_username=payload.get('assigned_initial_reviewer_username', ''),
            assigned_final_approver_id=payload.get('assigned_final_approver_id', ''),
            assigned_final_approver_username=payload.get('assigned_final_approver_username', ''),
            command_template=payload.get('command_template') or {},
            target_devices=payload['target_devices'],
            commands=payload['commands'],
            rollback_plan=payload['rollback_plan'],
            risk_level=payload['risk_level'],
            scheduled_start=payload['scheduled_start'],
            scheduled_end=payload['scheduled_end'],
            authorization_exempt=bool(payload.get('authorization_exempt')),
            emergency_reason=str(payload.get('emergency_reason') or ''),
            emergency_review_owner_id=str(payload.get('emergency_review_owner_id') or ''),
            emergency_review_due_at=str(payload.get('emergency_review_due_at') or ''),
            control_sheet=payload.get('control_sheet') or {},
            commit=False,
        )
        log_audit_event(
            event_type='change_order.created',
            category='change_order',
            severity='medium',
            status='open',
            summary=f"变更工单 {order['order_number']} 已创建: {payload['title']}",
            actor_id=user.get('user_id'),
            actor_username=user.get('username'),
            actor_role=user.get('role'),
            target_type='change_order',
            target_id=order['id'],
            target_name=order['order_number'],
            details={
                'assigned_initial_reviewer_id': payload.get('assigned_initial_reviewer_id', ''),
                'assigned_final_approver_id': payload.get('assigned_final_approver_id', ''),
            },
            conn=conn,
        )
        if payload.get('incident_id'):
            append_incident_timeline(
                conn,
                str(payload['incident_id']),
                'work_order_created',
                str(user.get('username') or 'system'),
                f"Work order {order['order_number']} created for incident",
                {'order_id': order['id'], 'order_number': order['order_number'], 'status': order.get('status')},
            )
        if incident_ticket_id:
            incident_ticket_service.link_change_order(
                conn,
                ticket_id=incident_ticket_id,
                change_order_id=str(order['id']),
                incident_id=incident_id_value,
                target_devices=payload.get('target_devices') or [],
                actor=user,
            )
        conn.commit()
        return {'success': True, 'data': order, 'message': f"工单 {order['order_number']} 创建成功"}
    finally:
        conn.close()


@router.put('/change-orders/{order_id}')
def api_update_change_order(order_id: str, body: ChangeOrderUpdate, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        raw_updates = body.model_dump(exclude_none=True)
        if not raw_updates:
            raise HTTPException(status_code=400, detail='No fields to update')

        # Serialize edit decisions on PostgreSQL so concurrent submit/update
        # requests cannot both validate against the same stale status.
        import database as database_module
        if database_module._USE_PG:
            conn.execute('SELECT id FROM change_orders WHERE id = ? FOR UPDATE', (order_id,))

        existing = get_change_order(conn, order_id)
        if not existing:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(existing, user, 'update')
        is_admin = user.get('role') == 'Administrator'
        is_requester = str(existing.get('requester_id') or '') == str(user.get('user_id') or '')
        if not is_admin and not is_requester:
            raise HTTPException(status_code=403, detail='Only the requester or an administrator can edit this change order')
        if existing.get('status') not in {'draft', 'rejected'}:
            raise HTTPException(status_code=409, detail='Only draft or rejected change orders can be edited')

        server_managed_fields = {
            'approver_id', 'approver_username', 'actual_start', 'actual_end',
            'result_summary', 'result_detail', 'rejected_reason',
        }
        forbidden_fields = sorted(server_managed_fields.intersection(raw_updates))
        if forbidden_fields:
            raise HTTPException(
                status_code=400,
                detail=f'Server-managed fields cannot be updated directly: {", ".join(forbidden_fields)}',
            )

        target_status = raw_updates.get('status', existing.get('status'))
        allowed_edit_statuses = {'draft', 'initial_review'}
        if existing.get('status') == 'rejected':
            allowed_edit_statuses.add('rejected')
        if target_status not in allowed_edit_statuses:
            raise HTTPException(status_code=400, detail=f'Invalid edit status: {target_status}')

        updates = _normalize_assignment_payload(conn, raw_updates)
        updates = _normalize_command_template_payload(updates)

        # Editing a rejected ticket starts a clean review cycle. Keep the
        # rejection reason for traceability, but discard recorded decisions.
        if existing.get('status') == 'rejected' and target_status in {'draft', 'initial_review'}:
            updates.update({
                'initial_reviewer_id': '',
                'initial_reviewer_username': '',
                'final_approver_id': '',
                'final_approver_username': '',
                'approver_id': '',
                'approver_username': '',
                'assigned_final_approver_id': '',
                'assigned_final_approver_username': '',
            })
            result_detail = dict(existing.get('result_detail') or {})
            for key in ('initial_review_at', 'approved_at', 'rejected_by', 'rejected_at', 'rejected_stage'):
                result_detail.pop(key, None)
            updates['result_detail'] = result_detail

        full_payload = {**existing, **updates}
        if full_payload.get('order_type') != 'emergency':
            updates.update({
                'emergency_reason': '',
                'emergency_review_owner_id': '',
                'emergency_review_due_at': None,
                'emergency_review_status': '',
                'emergency_reviewed_by_id': '',
                'emergency_reviewed_by': '',
                'emergency_reviewed_at': None,
                'emergency_review_note': '',
            })
            full_payload = {**existing, **updates}
        elif target_status == 'initial_review':
            validated_emergency = validate_emergency_change_details(conn, full_payload)
            updates.update({
                'emergency_reason': validated_emergency['emergency_reason'],
                'emergency_review_owner_id': validated_emergency['emergency_review_owner_id'],
                'emergency_review_due_at': validated_emergency['emergency_review_due_at'],
                'emergency_review_status': 'pending',
                'emergency_reviewed_by_id': '',
                'emergency_reviewed_by': '',
                'emergency_reviewed_at': None,
                'emergency_review_note': '',
            })
            full_payload = {**existing, **updates}
        _validate_assignment_rules(existing.get('requester_username'), full_payload)

        linked_ticket = conn.execute(
            """
            SELECT t.id, t.source_incident_id
              FROM incident_ticket_links l
              JOIN incident_tickets t ON t.id = l.ticket_id
             WHERE l.change_order_id = ?
             ORDER BY l.created_at, l.id LIMIT 1
            """,
            (order_id,),
        ).fetchone()
        resulting_incident_id = str(full_payload.get('incident_id') or '').strip()
        if linked_ticket and resulting_incident_id != str(linked_ticket['source_incident_id'] or ''):
            raise HTTPException(status_code=422, detail='A linked incident ticket must remain aligned with incident_id')
        if resulting_incident_id:
            incident_ticket_service.validate_incident_target_devices(
                conn,
                incident_id=resulting_incident_id,
                target_devices=full_payload.get('target_devices') or [],
                user=user,
                action='view',
            )
            if linked_ticket:
                incident_ticket_service.validate_ticket_link_context(
                    conn,
                    ticket_id=str(linked_ticket['id']),
                    incident_id=resulting_incident_id,
                    target_devices=full_payload.get('target_devices') or [],
                    user=user,
                )

        if full_payload.get('status') == 'initial_review' and not full_payload.get('assigned_initial_reviewer_id'):
            raise HTTPException(status_code=400, detail='An initial reviewer is required before submission')
        
        if is_template_required():
            _validate_template_completeness(full_payload)
        
        if full_payload.get('status') == 'initial_review' and existing.get('status') != 'initial_review':
             _validate_control_sheet_completeness(conn, order_id, full_payload, 'initial_review')

        order = update_change_order(conn, order_id, updates, commit=False)
        log_audit_event(
            event_type='change_order.updated',
            category='change_order',
            severity='low',
            status='open',
            summary=f"变更工单 {order['order_number']} 已更新",
            actor_id=user.get('user_id'),
            actor_username=user.get('username'),
            actor_role=user.get('role'),
            target_type='change_order',
            target_id=order['id'],
            target_name=order['order_number'],
            details=updates,
            conn=conn,
        )
        conn.commit()
        return {'success': True, 'data': order}
    finally:
        conn.close()


@router.post('/change-orders/{order_id}/emergency-review')
def api_record_emergency_review(
    order_id: str,
    body: EmergencyReviewRequest,
    user=require_role("Operator"),
):
    outcome = str(body.outcome or '').strip()
    note = str(body.note or '').strip()
    if outcome not in {'accepted', 'follow_up_required'}:
        raise HTTPException(status_code=422, detail='事后复核结论无效')
    if not note or len(note) > 4000:
        raise HTTPException(status_code=422, detail='事后复核说明必填且不能超过 4000 字')
    conn = get_db_connection()
    try:
        import database as database_module
        if database_module._USE_PG:
            conn.execute('SELECT id FROM change_orders WHERE id = ? FOR UPDATE', (order_id,))
        order = get_change_order(conn, order_id)
        if not order:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(order, user, 'update')
        if str(order.get('order_type') or '') != 'emergency':
            raise HTTPException(status_code=409, detail='该工单不是紧急变更')
        if str(order.get('emergency_review_status') or '') != 'pending':
            raise HTTPException(status_code=409, detail='该紧急变更已完成事后复核')
        if str(order.get('status') or '') not in {'completed', 'rolled_back'} or not order.get('actual_end'):
            raise HTTPException(status_code=409, detail='实施结果完成或已回退后，才能进行事后复核')
        result_detail = dict(order.get('result_detail') or {})
        actor_id = str(user.get('user_id') or user.get('id') or '')
        reviewer_id = str(order.get('emergency_review_owner_id') or '')
        if not reviewer_id or actor_id != reviewer_id:
            raise HTTPException(status_code=403, detail='只有指定的事后复核人可以登记复核结论')
        if actor_id == str(order.get('requester_id') or ''):
            raise HTTPException(status_code=403, detail='申请人不能复核自己的紧急变更')
        implementation = control_sheet_implementer(order.get('control_sheet'))
        implementer_id = str(implementation.get('id') or '').strip()
        if not implementer_id and str(implementation.get('username') or '').strip():
            implementer_row = conn.execute(
                'SELECT id FROM users WHERE username = ?',
                (str(implementation.get('username') or '').strip(),),
            ).fetchone()
            implementer_id = str(implementer_row['id'] or '') if implementer_row else ''
        if actor_id and actor_id == implementer_id:
            raise HTTPException(status_code=403, detail='实施人不能复核自己的紧急变更')

        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        result_detail['emergency_post_review'] = {
            'outcome': outcome,
            'note': note,
            'reviewer_id': actor_id,
            'reviewer_username': str(user.get('username') or ''),
            'reviewed_at': now,
        }
        updated = update_change_order(
            conn,
            order_id,
            {
                'emergency_review_status': outcome,
                'emergency_reviewed_by_id': actor_id,
                'emergency_reviewed_by': str(user.get('username') or ''),
                'emergency_reviewed_at': now,
                'emergency_review_note': note,
                'result_detail': result_detail,
            },
            commit=False,
        )
        log_audit_event(
            event_type='change_order.emergency_post_review',
            category='change_order',
            severity='medium' if outcome == 'accepted' else 'high',
            status='open',
            summary=f"紧急变更 {order['order_number']} 事后复核：{outcome}",
            actor_id=actor_id,
            actor_username=user.get('username'),
            actor_role=user.get('role'),
            target_type='change_order',
            target_id=order_id,
            target_name=order['order_number'],
            details={'outcome': outcome, 'review_note': note},
            conn=conn,
        )
        conn.commit()
        return {'success': True, 'order': updated}
    finally:
        conn.close()


@router.delete('/change-orders/{order_id}')
def api_delete_change_order(order_id: str, user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        existing = get_change_order(conn, order_id)
        if not existing:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(existing, user, 'delete')
        delete_change_order(conn, order_id, commit=False)
        log_audit_event(
            event_type='change_order.deleted',
            category='change_order',
            severity='high',
            status='open',
            summary=f"变更工单 {existing['order_number']} 已删除",
            actor_id=user.get('user_id'),
            actor_username=user.get('username'),
            actor_role=user.get('role'),
            target_type='change_order',
            target_id=order_id,
            target_name=existing['order_number'],
            conn=conn,
        )
        conn.commit()
        return {'success': True, 'message': f"工单 {existing['order_number']} 已删除"}
    finally:
        conn.close()


@router.get('/change-orders/{order_id}/attachments/{attachment_id}')
def api_get_attachment(order_id: str, attachment_id: str, user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        order = get_change_order(conn, order_id)
        if not order:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(order, user, 'view')
        row = conn.execute(
            'SELECT file_path, file_name FROM change_order_control_sheet_attachments WHERE id = ? AND order_id = ?',
            (attachment_id, order_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Attachment not found')
        
        return FileResponse(row['file_path'], filename=row['file_name'])
    finally:
        conn.close()


@router.delete('/change-orders/{order_id}/attachments/{attachment_id}')
def api_delete_attachment(order_id: str, attachment_id: str, user=require_role("Operator")):
    conn = get_db_connection()
    try:
        order = get_change_order(conn, order_id)
        if not order:
            raise HTTPException(status_code=404, detail='Change order not found')
        _require_change_order_access(order, user, 'update')
        if str(order.get('status') or '') in {'completed', 'rolled_back', 'cancelled'}:
            raise HTTPException(status_code=409, detail='终态工单不能更改附件')
        if str(order.get('status') or '') in {'implementing', 'executing'} and str((order.get('result_detail') or {}).get('execution_started_at') or '').strip():
            raise HTTPException(status_code=409, detail='设备操作已经开始，不能更改附件')
        row = conn.execute(
            'SELECT file_path FROM change_order_control_sheet_attachments WHERE id = ? AND order_id = ?',
            (attachment_id, order_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Attachment not found')

        file_path = row['file_path']
        conn.execute('DELETE FROM change_order_control_sheet_attachments WHERE id = ?', (attachment_id,))
        from api.change_orders.attachments import _record_attachment_scope_change
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
        _record_attachment_scope_change(
            conn,
            order,
            user,
            reason=f'工单附件已删除: {attachment_id}',
            occurred_at=now,
        )
        conn.commit()
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
            except OSError:
                logger.warning('Failed to remove deleted change-order attachment file', exc_info=True)
        return {'success': True, 'message': '附件已删除'}
    finally:
        conn.close()
