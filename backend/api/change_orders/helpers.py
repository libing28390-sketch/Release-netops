from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import logging
import os
import re
import sys
from typing import Optional
import uuid
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from core.rbac import require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED
from database import get_db_connection
from services.change_order_service import ( control_sheet_implementer, control_sheet_result_reviewer, normalize_control_sheet_identity, )
logger = logging.getLogger(__name__)
_BASE_FEATURE_TEMPLATE_REQUIRED: bool = os.environ.get('FEATURE_TEMPLATE_REQUIRED', '0').strip() == '1'
_BASE_FEATURE_CONTROL_SHEET: bool = os.environ.get('FEATURE_CONTROL_SHEET', '0').strip() == '1'
_RISK_RANK = {'low': 0, 'medium': 1, 'high': 2, 'critical': 3}
APPROVAL_SNAPSHOT_VERSION = 2
CHANGE_WINDOW_TIMEZONE = ZoneInfo('Asia/Shanghai')
_BLOCKED_CMD_PATTERNS = ( (r'\bwrite\s+erase\b', '清空启动配置'), (r'\berase\s+startup-config\b', '清空启动配置'), (r'\breset\s+saved-configuration\b', '清空已保存配置'), (r'\bfactory[- ]?reset\b', '恢复出厂设置'), (r'(^|\s)format(\s|$)', '格式化存储'), (r'\brm\s+-rf\s+/(?:\s|$)', '递归删除根目录'), (r'\bdel\s+/[sq]\b', 'Windows 递归删除'), )
_HIGH_CMD_PATTERNS = ( (r'(^|\s)(reload|reboot)(\s|$)', '设备重启'), (r'(^|\s)(shutdown|undo\s+shutdown|no\s+shutdown)(\s|$)', '接口或系统启停'), (r'\b(no|undo|delete)\s+(router|protocols?|bgp|ospf|isis|aaa|ssh)\b', '关键控制面删除'), (r'\b(access-list|acl|firewall|traffic-policy|route-policy)\b', '安全或路由策略变更'), (r'\b(username|local-user|aaa|authentication|authorization)\b', '账号或认证配置变更'), (r'\b(management|mgmt|vty|ssh)\b', '管理通道变更'), )
ALLOWED_STATUSES = { 'draft', 'initial_review', 'final_review', 'approved', 'implementing', 'completed', 'implementation_review', 'implementation_result_review', 'rollback_in_progress', 'rolled_back', 'rejected', 'failed', 'cancelled', 'pending', 'executing', }
ALLOWED_TRANSITIONS = {
    'draft': {'initial_review', 'cancelled'},
    'initial_review': {'final_review', 'rejected', 'cancelled'},
    'final_review': {'approved', 'rejected', 'cancelled', 'initial_review'},
    'approved': {'implementing', 'cancelled'},
    'implementing': {'completed', 'implementation_review', 'failed', 'rollback_in_progress', 'cancelled'},
    'rollback_in_progress': {'rolled_back', 'failed'},
    'failed': {'implementation_review', 'rollback_in_progress', 'cancelled'},
    'implementation_review': {'completed', 'implementation_result_review'},
    'implementation_result_review': {'completed', 'failed'},
    'rejected': {'draft', 'cancelled'},
    'completed': set(),
    'rolled_back': set(),
    'cancelled': set(),
    'pending': {'approved', 'rejected', 'cancelled'},
    'executing': {'completed', 'failed', 'rollback_in_progress', 'cancelled'},
}
assert ALLOWED_STATUSES <= ALLOWED_TRANSITIONS.keys(), ( "ALLOWED_TRANSITIONS is missing keys for: " + str(ALLOWED_STATUSES - ALLOWED_TRANSITIONS.keys()) )
STATUS_ZH = { 'draft': '草稿', 'initial_review': '初审中', 'final_review': '终审中', 'approved': '审批完成', 'implementing': '实施中', 'implementation_review': '实施结果复核中', 'implementation_result_review': '实施结果初审中', 'completed': '完成', 'rollback_in_progress': '回溯中', 'rolled_back': '已回溯', 'rejected': '已驳回', 'failed': '执行失败', 'cancelled': '已取消', }
_TEMPLATE_REQUIRED_STATUSES = frozenset({'initial_review', 'final_review', 'approved', 'implementing', 'completed'})
def scan_change_commands(commands: list, platform: str = '') -> dict:
    flattened: list[str] = []
    for command in commands or []:
        flattened.extend(str(command or '').splitlines())
    findings: list[dict] = []
    for index, raw_line in enumerate(flattened, start=1):
        line = raw_line.strip()
        if not line or line.startswith(('#', '!', '//')):
            continue
        lowered = line.lower()
        for patterns, risk, action in ((_BLOCKED_CMD_PATTERNS, 'critical', 'block'), (_HIGH_CMD_PATTERNS, 'high', 'require_approval')):
            hit = next((reason for pat, reason in patterns if re.search(pat, lowered)), None)
            if hit:
                findings.append({'line': index, 'command': line, 'risk': risk, 'action': action, 'reason': hit})
                break
    max_risk = max((item['risk'] for item in findings), key=lambda r: _RISK_RANK[r], default='low')
    return { 'platform': platform or 'unknown', 'scanned_lines': len(flattened), 'max_risk': max_risk, 'blocked': any(item['action'] == 'block' for item in findings), 'findings': findings, }
def _parse_iso_utc(raw: object, *, default_tz=timezone.utc) -> datetime | None:
    text = str(raw or '').strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    return (parsed.replace(tzinfo=default_tz) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
def _parse_change_window_to_utc(value: object) -> datetime | None:
    return _parse_iso_utc(value, default_tz=CHANGE_WINDOW_TIMEZONE)
def _snapshot_time_value(value: object) -> str:
    raw = str(value or '').strip()
    parsed = _parse_change_window_to_utc(raw)
    return parsed.isoformat() if parsed else raw
def _validate_change_window(order: dict, now: datetime | None, *, require_started: bool) -> tuple[datetime, datetime]:
    raw_start, raw_end = str(order.get('scheduled_start') or '').strip(), str(order.get('scheduled_end') or '').strip()
    start, end = _parse_change_window_to_utc(raw_start), _parse_change_window_to_utc(raw_end)
    if not raw_start or not raw_end:
        msg = '变更窗口缺失，必须重新申请并重新审批' if require_started else '变更窗口缺失，必须调整后重新提交审批'
        raise HTTPException(status_code=409, detail=msg)
    if start is None or end is None or start >= end:
        msg = '变更窗口无效，必须修正后重新审批' if require_started else '变更窗口无效，必须修正后重新提交审批'
        raise HTTPException(status_code=409, detail=msg)
    current = (now or datetime.now(timezone.utc))
    current = (current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current).astimezone(timezone.utc)
    if require_started and current < start:
        raise HTTPException(status_code=409, detail='变更窗口尚未开始，暂不能实施')
    if current >= end:
        msg = '变更窗口已结束，必须重新申请并重新审批' if require_started else '变更窗口已结束，请调整实施时间并重新提交审批'
        raise HTTPException(status_code=409, detail=msg)
    return start, end
def assert_change_order_window_open(order: dict, now: datetime | None = None) -> tuple[datetime, datetime]:
    return _validate_change_window(order, now, require_started=True)
def assert_change_order_window_approvable(order: dict, now: datetime | None = None) -> tuple[datetime, datetime]:
    return _validate_change_window(order, now, require_started=False)
def approval_snapshot_hash(order: dict) -> str:
    attachments = order.get('control_sheet_attachments')
    attachment_scope = sorted( ( { 'id': str(item.get('id') or ''), 'file_name': str(item.get('file_name') or ''), 'file_size': int(item.get('file_size') or 0), 'created_at': str(item.get('created_at') or ''), 'sha256': str(item.get('sha256') or ''), } for item in (attachments if isinstance(attachments, list) else []) if isinstance(item, dict) ), key=lambda item: (item['id'], item['created_at'], item['file_name']), )
    payload = {
        'version': APPROVAL_SNAPSHOT_VERSION,
        'title': order.get('title') or '', 'description': order.get('description') or '',
        'requester_id': str(order.get('requester_id') or ''),
        'assigned_initial_reviewer_id': str(order.get('assigned_initial_reviewer_id') or ''),
        'assigned_final_approver_id': str(order.get('assigned_final_approver_id') or ''),
        'order_type': order.get('order_type') or '',
        'emergency_reason': str(order.get('emergency_reason') or '').strip(),
        'emergency_review_owner_id': str(order.get('emergency_review_owner_id') or '').strip(),
        'emergency_review_due_at_utc': _snapshot_time_value(order.get('emergency_review_due_at')),
        'priority': order.get('priority') or '',
        'target_devices': order.get('target_devices') or [], 'commands': order.get('commands') or [],
        'rollback_plan': order.get('rollback_plan') or '', 'risk_level': order.get('risk_level') or '',
        'scheduled_start_utc': _snapshot_time_value(order.get('scheduled_start')),
        'scheduled_end_utc': _snapshot_time_value(order.get('scheduled_end')),
        'authorization_exempt': bool(order.get('authorization_exempt')),
        'command_template': order.get('command_template') or {},
        'control_sheet': normalize_control_sheet_identity(order.get('control_sheet')),
        'control_sheet_attachments': attachment_scope,
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
def resolve_active_order_implementer(conn, order: dict) -> dict:
    implementer_id = str(control_sheet_implementer(normalize_control_sheet_identity(order.get('control_sheet'))).get('id') or '').strip()
    if not implementer_id:
        raise HTTPException(status_code=409, detail='工单未指定实施人，必须指派实施人并重新审批')
    row = conn.execute('SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE id = ?', (implementer_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=403, detail='指定实施人账号不存在，不能实施')
    implementer = dict(row)
    if str(implementer.get('status') or '').lower() != 'active':
        raise HTTPException(status_code=403, detail='指定实施人账号已停用，不能实施')
    if TENANT_ISOLATION_ENABLED and str(implementer.get('tenant_id') or '') != str(order.get('tenant_id') or ''):
        raise HTTPException(status_code=403, detail='指定实施人与工单不属于同一租户')
    return implementer
def _lookup_user_by_id_or_name(conn, user_id: str, username: str):
    if user_id:
        return conn.execute('SELECT id, username, status, tenant_id FROM users WHERE id = ?', (user_id,)).fetchone()
    return conn.execute('SELECT id, username, status, tenant_id FROM users WHERE username = ?', (username,)).fetchone()
def _resolve_active_review_identity(conn, order: dict, user_id: str, username: str, label: str) -> dict:
    stable_id, display_name = str(user_id or '').strip(), str(username or '').strip()
    if not stable_id and not display_name:
        return {}
    row = _lookup_user_by_id_or_name(conn, stable_id, display_name)
    if not row or str(row['status'] or '').lower() != 'active':
        raise HTTPException(status_code=409, detail=f'{label}账号不存在或已停用')
    reviewer = dict(row)
    if TENANT_ISOLATION_ENABLED and str(reviewer.get('tenant_id') or '') != str(order.get('tenant_id') or ''):
        raise HTTPException(status_code=409, detail=f'{label}必须属于工单所在租户')
    return reviewer
def resolve_active_order_result_reviewer(conn, order: dict, *, required: bool = False) -> dict:
    configured = control_sheet_result_reviewer(order.get('control_sheet'))
    if not configured:
        if required:
            raise HTTPException(status_code=409, detail='工单未指定实施结果复核人')
        return {}
    return _resolve_active_review_identity(conn, order, configured.get('id'), configured.get('username'), '实施结果复核人')
def resolve_active_order_initial_reviewer(conn, order: dict) -> dict:
    reviewer_id = str(order.get('initial_reviewer_id') or order.get('assigned_initial_reviewer_id') or '').strip()
    reviewer_username = str(order.get('initial_reviewer_username') or order.get('assigned_initial_reviewer_username') or '').strip()
    if not reviewer_id and not reviewer_username:
        raise HTTPException(status_code=409, detail='工单未保留原初审人身份')
    return _resolve_active_review_identity(conn, order, reviewer_id, reviewer_username, '原初审人')
def is_order_result_review_participant(conn, order: dict, actor_id: str) -> bool:
    for resolver in (resolve_active_order_result_reviewer, resolve_active_order_initial_reviewer):
        try:
            identity = resolver(conn, order)
        except HTTPException:
            identity = {}
        if identity and str(identity.get('id') or '') == str(actor_id or ''):
            return True
    return False
def assert_explicit_execution_profile(user: dict, resource_type: str, action: str = 'execute') -> None:
    if user.get('role') == 'Administrator' and not str(user.get('role_profile') or '').strip():
        raise HTTPException(status_code=403, detail=f'管理员账号必须具备明确的 {resource_type}.{action} 执行权限配置')
def assert_order_mfa_valid(order: dict, user_id: str, username: str, now: datetime | None = None) -> None:
    detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
    if str(detail.get('mfa_verified_by_id') or '') != str(user_id or '') or str(detail.get('mfa_verified_by') or '') != str(username or ''):
        raise HTTPException(status_code=403, detail='实施 MFA 身份与当前账号不一致')
    verified_at = _parse_iso_utc(detail.get('mfa_verified_at'))
    if verified_at is None:
        raise HTTPException(status_code=403, detail='实施授权缺少有效的 MFA 记录')
    current = (now or datetime.now(timezone.utc))
    current = (current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current).astimezone(timezone.utc)
    age = (current - verified_at).total_seconds()
    if age < -30 or age > 300:
        raise HTTPException(status_code=403, detail='实施 MFA 已过期或时间无效，请重新完成实施授权')
def assert_order_verification_complete(order: dict, *, rollback: bool = False) -> None:
    detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
    records = detail.get('verification_records') if isinstance(detail.get('verification_records'), list) else []
    current_snapshot = approval_snapshot_hash(order)
    current_records = [item for item in records if isinstance(item, dict) and str(item.get('approval_snapshot_hash') or '') == current_snapshot]
    if rollback:
        rollback_started_at = str(detail.get('rollback_started_at') or '').strip()
        if not rollback_started_at:
            raise HTTPException(status_code=409, detail='回退恢复验证缺少回退开始记录')
        rollback_started = _parse_iso_utc(rollback_started_at)
        if rollback_started is None:
            raise HTTPException(status_code=409, detail='回退开始时间无效，不能完成回退')
        current_records = [ rec for rec in current_records if (rec_dt := _parse_iso_utc(rec.get('created_at'))) is not None and rec_dt >= rollback_started ]
    technical = [item for item in current_records if item.get('kind') == 'technical']
    if not technical or technical[-1].get('result') != 'passed':
        raise HTTPException(status_code=409, detail='回退完成前必须记录回退后的技术恢复验证' if rollback else '完成工单前必须有通过的技术验证记录')
    control_sheet = normalize_control_sheet_identity(order.get('control_sheet'))
    bc = control_sheet.get('business_confirmer') or {}
    if any(str(v or '').strip() for v in (control_sheet.get('business_verify'), bc.get('id'), bc.get('username'))):
        business = [item for item in current_records if item.get('kind') == 'business']
        if not business or business[-1].get('result') != 'passed':
            raise HTTPException( status_code=409, detail='该工单已配置业务验证，回退完成前必须有通过的业务恢复验证' if rollback else '该工单已配置业务验证，完成前必须有通过的业务验证记录', )
def is_template_required() -> bool:
    co = sys.modules.get('api.change_orders')
    return co.FEATURE_TEMPLATE_REQUIRED if (co and hasattr(co, 'FEATURE_TEMPLATE_REQUIRED')) else _BASE_FEATURE_TEMPLATE_REQUIRED
def is_control_sheet_enabled() -> bool:
    co = sys.modules.get('api.change_orders')
    return co.FEATURE_CONTROL_SHEET if (co and hasattr(co, 'FEATURE_CONTROL_SHEET')) else _BASE_FEATURE_CONTROL_SHEET
def _validate_assignment_rules(requester_username: str, payload: dict):
    rev_id, rev_name = str(payload.get('assigned_initial_reviewer_id') or '').strip(), str(payload.get('assigned_initial_reviewer_username') or '').strip()
    app_id, app_name = str(payload.get('assigned_final_approver_id') or '').strip(), str(payload.get('assigned_final_approver_username') or '').strip()
    if rev_name and rev_name == requester_username:
        raise HTTPException(status_code=400, detail='申请人不能作为指定的初审人')
    if app_name and app_name == requester_username:
        raise HTTPException(status_code=400, detail='申请人不能作为指定的终审人')
    if rev_id and rev_id == app_id:
        raise HTTPException(status_code=400, detail='初审人与终审人不能为同一人')
    control_sheet = normalize_control_sheet_identity(payload.get('control_sheet'))
    implementer = control_sheet_implementer(control_sheet)
    imp_id, imp_name = str(implementer.get('id') or '').strip().casefold(), str(implementer.get('username') or '').strip().casefold()
    if not imp_id and not imp_name:
        return
    def _same(uid: object, uname: object) -> bool:
        cid, cname = str(uid or '').strip().casefold(), str(uname or '').strip().casefold()
        return (imp_id == cid) if (imp_id and cid) else bool(imp_name and cname and imp_name == cname)
    co_rev = control_sheet.get('co_reviewer') if isinstance(control_sheet.get('co_reviewer'), dict) else {}
    b_conf = control_sheet.get('business_confirmer') if isinstance(control_sheet.get('business_confirmer'), dict) else {}
    for uid, uname, msg in ( (rev_id, rev_name, '实施人不能同时担任初审人'), (app_id, app_name, '实施人不能同时担任终审人'), (co_rev.get('id') or control_sheet.get('co_reviewer_id'), co_rev.get('username') or control_sheet.get('co_reviewer_username'), '复核人不能与实施人相同'), (b_conf.get('id'), b_conf.get('username'), '实施人不能同时担任业务确认人'), ):
        if _same(uid, uname):
            raise HTTPException(status_code=400, detail=msg)
def validate_emergency_change_details(conn, order: dict) -> dict:
    if str(order.get('order_type') or '') != 'emergency':
        return order
    reason = str(order.get('emergency_reason') or '').strip()
    reviewer_id = str(order.get('emergency_review_owner_id') or '').strip()
    due_raw = str(order.get('emergency_review_due_at') or '').strip()
    for val, msg in ((reason, '紧急变更必须填写紧急原因'), (reviewer_id, '紧急变更必须指定事后复核人'), (due_raw, '紧急变更必须设置事后复核期限')):
        if not val:
            raise HTTPException(status_code=422, detail=msg)
    due_at = _parse_change_window_to_utc(due_raw)
    if due_at is None:
        raise HTTPException(status_code=422, detail='事后复核期限格式无效')
    if due_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail='事后复核期限必须晚于当前时间')
    reviewer_row = conn.execute('SELECT id, status, tenant_id FROM users WHERE id = ?', (reviewer_id,)).fetchone()
    if not reviewer_row or str(reviewer_row['status'] or '').lower() != 'active':
        raise HTTPException(status_code=422, detail='事后复核人不存在或未启用')
    tenant_id = str(order.get('tenant_id') or '')
    if tenant_id and str(reviewer_row['tenant_id'] or '') != tenant_id:
        raise HTTPException(status_code=422, detail='事后复核人必须属于同一租户')
    if reviewer_id == str(order.get('requester_id') or ''):
        raise HTTPException(status_code=422, detail='事后复核人必须与申请人分离')
    try:
        implementer = resolve_active_order_implementer(conn, order)
    except HTTPException as exc:
        raise HTTPException(status_code=422, detail='紧急变更必须先指定有效的实施人') from exc
    if reviewer_id == str(implementer.get('id') or ''):
        raise HTTPException(status_code=422, detail='事后复核人必须与实施人分离')
    return { **order, 'emergency_reason': reason, 'emergency_review_owner_id': reviewer_id, 'emergency_review_due_at': due_at.isoformat().replace('+00:00', 'Z'), 'emergency_review_status': 'pending', 'emergency_reviewed_by_id': '', 'emergency_reviewed_by': '', 'emergency_reviewed_at': None, 'emergency_review_note': '', }
def _validate_template_completeness(payload: dict):
    if payload.get('status') not in _TEMPLATE_REQUIRED_STATUSES:
        return
    tpl = payload.get('command_template') or {}
    if not tpl or tpl.get('mode') != 'template' or not str(tpl.get('scenario_id') or '').strip():
        raise HTTPException(status_code=400, detail='提交初审前必须选择场景化命令模板并渲染出可执行命令')
    if not (tpl.get('preview') or {}).get('execute'):
        raise HTTPException(status_code=400, detail='提交初审前必须渲染出可执行命令')
def _validate_control_sheet_completeness(conn, order_id: str, payload: dict, new_status: str):
    if new_status == 'initial_review':
        cs = payload.get('control_sheet') if isinstance(payload.get('control_sheet'), dict) else {}
        missing: list[str] = []
        ct = cs.get('change_time')
        if not isinstance(ct, dict) or not str(ct.get('start') or '').strip() or not str(ct.get('end') or '').strip():
            missing.append('变更时间')
        imp = cs.get('implementer')
        if not isinstance(imp, dict) or not (str(imp.get('id') or '').strip() or str(imp.get('username') or '').strip()):
            missing.append('实施人')
        device_ips = cs.get('device_ips')
        if not isinstance(device_ips, list) or not any(str(v or '').strip() for v in device_ips):
            missing.append('目标设备')
        for field, label in (('pre_check', '变更前检查'), ('execution', '人工实施步骤'), ('post_verify', '变更后验证'), ('business_verify', '业务验证'), ('rollback_plan', '回退命令')):
            val = cs.get(field)
            if not isinstance(val, str) or not val.strip():
                missing.append(label)
        if missing:
            raise HTTPException(status_code=400, detail=f'提交初审前必须填写完整的变更控制表：{"、".join(missing)}')
    if new_status == 'implementing':
        count = conn.execute("SELECT COUNT(*) FROM change_order_control_sheet_attachments WHERE order_id = ?", (order_id,)).fetchone()[0]
        if count == 0:
            raise HTTPException(status_code=400, detail='进入实施阶段前必须上传至少一个附件（变更控制表扫描件/截图）')
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
def _parse_change_groups(raw_value) -> set[str]:
    if isinstance(raw_value, str):
        try:
            raw_value = json.loads(raw_value or '[]')
        except Exception:
            raw_value = []
    if not isinstance(raw_value, (list, tuple, set)):
        return set()
    return {str(item or '').strip() for item in raw_value if str(item or '').strip()}
def _resolve_assignment_user(conn, user_id: str, stage: str) -> dict:
    row = conn.execute('SELECT id, username, role, change_groups_json FROM users WHERE id = ?', (user_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail='Selected reviewer does not exist')
    user = dict(row)
    groups = _parse_change_groups(user.get('change_groups_json'))
    stage_rules = { 'initial': ('Initial reviewer must be an Administrator', 'initial_reviewer', 'Selected user is not in the initial review group'), 'final': ('Final approver must be an Administrator', 'final_approver', 'Selected user is not in the final approval group'), }
    if stage in stage_rules:
        role_msg, req_group, group_msg = stage_rules[stage]
        if user.get('role') != 'Administrator':
            raise HTTPException(status_code=400, detail=role_msg)
        if req_group not in groups:
            raise HTTPException(status_code=400, detail=group_msg)
    return {'id': str(user.get('id') or ''), 'username': str(user.get('username') or '')}
def _normalize_assignment_payload(conn, payload: dict, *, tenant_id: str = '') -> dict:
    normalized = dict(payload)
    for id_field, name_field, stage in ( ('assigned_initial_reviewer_id', 'assigned_initial_reviewer_username', 'initial'), ('assigned_final_approver_id', 'assigned_final_approver_username', 'final'), ):
        if id_field not in normalized and name_field not in normalized:
            continue
        assignee_id = str(normalized.get(id_field) or '').strip()
        if not assignee_id:
            normalized[id_field], normalized[name_field] = '', ''
            continue
        assignee = _resolve_assignment_user(conn, assignee_id, stage)
        normalized[id_field], normalized[name_field] = assignee['id'], assignee['username']
    configured = control_sheet_result_reviewer(normalized.get('control_sheet'))
    rev_id, rev_name = str(configured.get('id') or '').strip(), str(configured.get('username') or '').strip()
    if rev_id or rev_name:
        row = _lookup_user_by_id_or_name(conn, rev_id, rev_name)
        if not row or str(row['status'] or '').lower() != 'active':
            raise HTTPException(status_code=400, detail='指定的实施结果复核人不存在或未启用')
        if TENANT_ISOLATION_ENABLED and tenant_id and str(row['tenant_id'] or '') != tenant_id:
            raise HTTPException(status_code=400, detail='实施结果复核人必须属于工单所在租户')
    return normalized
def _load_actor_change_groups(conn, user_id: str) -> set[str]:
    if not user_id:
        return set()
    row = conn.execute('SELECT change_groups_json FROM users WHERE id = ?', (user_id,)).fetchone()
    return _parse_change_groups(row['change_groups_json']) if row else set()
def _valid_ipv4_octets(val_str: str) -> bool:
    octets = val_str.split('.')
    return len(octets) == 4 and all(o.isdigit() and 0 <= int(o) <= 255 for o in octets)
def validate_variable_value(key: str, val: str, var_type: str = "text", platform: str = "", variables: dict = None) -> Optional[str]:
    val_str = str(val).strip()
    if not val_str:
        return None
    kl, pl = key.lower(), (platform or "").lower()
    is_acl_number = ("acl" in kl) and ("name" not in kl)
    is_as_number = any(w == "as" for w in re.split(r'[^a-zA-Z0-9]', kl))
    if is_as_number:
        if '.' in val_str:
            parts = val_str.split('.')
            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                return f"AS 号 '{key}' ASdot 格式非法 (应为 X.Y 格式)"
            high, low = int(parts[0]), int(parts[1])
            if not (0 <= high <= 65535 and 0 <= low <= 65535 and (high or low)):
                return f"AS 号 '{key}' ASdot 格式非法 (高低 16 位均需在 0-65535 之间且不能同时为 0)"
        elif not val_str.isdigit():
            return f"AS 号 '{key}' 必须是正整数或 ASdot 点分十进制格式"
        elif not (1 <= int(val_str) <= 4294967295):
            return f"AS 号 '{key}' 必须在 1 到 4294967295 之间"
    if (var_type == "number" or is_acl_number or any(k in kl for k in ("vlan", "port", "key_size", "modulus", "process"))) and not is_as_number:
        if not val_str.isdigit():
            return f"变量 '{key}' 的值必须是正整数"
        num = int(val_str)
        for kw, lo, hi, label in (("vlan", 1, 4094, "VLAN ID"), ("port", 1, 65535, "端口号"), ("process", 1, 65535, "OSPF 进程 ID")):
            if kw in kl and not (lo <= num <= hi):
                return f"{label} '{key}' 必须在 {lo} 到 {hi} 之间"
        if is_acl_number:
            if "cisco" in pl and not ((1 <= num <= 199) or (1300 <= num <= 1999) or (2000 <= num <= 2699)):
                return f"思科 ACL 编号 '{key}' 必须在 1-199 或 1300-1999 或 2000-2699 之间"
            if ("huawei" in pl or "h3c" in pl) and not (2000 <= num <= 6999):
                return f"华为/H3C ACL 编号 '{key}' 必须在 2000-6999 之间"
            if "arista" in pl and not (1 <= num <= 199):
                return f"Arista ACL 编号 '{key}' 必须在 1-199 之间"
    if any(k in kl for k in ("wildcard", "inverse_mask")) and not _valid_ipv4_octets(val_str):
        return f"反掩码 '{key}' 必须是合法的点分十进制格式 (如 0.0.0.255)"
    if ("mask" in kl) and ("wildcard" not in kl):
        try:
            if val_str.isdigit():
                if "cisco" in pl:
                    return f"思科子网掩码 '{key}' 必须是点分十进制格式 (如 255.255.255.0)，不支持输入数字位数 '{val_str}'"
                if not (0 <= int(val_str) <= 32):
                    return f"子网掩码 '{key}' 必须在 0 到 32 之间"
            else:
                if not _valid_ipv4_octets(val_str):
                    return f"子网掩码 '{key}' 必须是合法的点分十进制格式 (如 255.255.255.0)"
                ipaddress.IPv4Network(f"0.0.0.0/{val_str}")
        except ValueError:
            return f"子网掩码 '{key}' 格式非法"
    if "area" in kl:
        if "juniper" in pl:
            if not re.match(r'^\d+\.\d+\.\d+\.\d+$', val_str):
                return f"Juniper OSPF 区域 ID '{key}' 必须为点分十进制 IP 格式 (如 0.0.0.0)"
            try:
                ipaddress.ip_address(val_str)
            except ValueError:
                return f"OSPF 区域 ID '{key}' 格式非法"
        elif val_str.isdigit():
            if not (0 <= int(val_str) <= 4294967295):
                return f"OSPF 区域 ID '{key}' 必须在 0 到 4294967295 之间"
        else:
            try:
                ipaddress.ip_address(val_str)
            except ValueError:
                return f"OSPF 区域 ID '{key}' 必须是正整数或点分十进制 IP 格式 (如 0.0.0.0)"
    if any(k in kl for k in ("address_family", "bgp_family", "addr_family")) or kl == "family":
        valid_kw = ("ipv4", "ipv6", "inet", "inet6", "vpnv4", "vpnv6", "l2vpn", "evpn", "unicast", "multicast")
        if not all(any(vk in w for vk in valid_kw) for w in re.split(r'[^a-zA-Z0-9-]', val_str.lower()) if w):
            return f"地址簇 '{key}' 格式非法 (支持如 ipv4 unicast, ipv4-family, inet unicast 等)"
    if any(k in kl for k in ("interface", "intf")) and not any(k in kl for k in ("type", "description")):
        if "cisco" in pl and not re.match(r'^(gi|gigabitethernet|fa|fastethernet|te|tengigabitethernet|tw|twentyfivegige|fo|fortygige|hu|hundredgige|vl|vlan|lo|loopback|se|serial|pos|port-channel)\s*\d+([\/\d\.]+)*$', val_str, re.IGNORECASE):
            return f"思科接口名称 '{key}' 格式不正确 (如 GigabitEthernet0/1, Vlan10, GigabitEthernet0/1.10)"
        if "huawei" in pl or "h3c" in pl:
            if re.match(r'^(ge|gigabitethernet|xge|xgigabitethernet)', val_str, re.IGNORECASE):
                if not re.match(r'^(ge|gigabitethernet|xge|xgigabitethernet)\s*\d+/\d+/\d+(\.\d+)?$', val_str, re.IGNORECASE):
                    return f"华为/H3C物理接口名称 '{key}' 必须是三级槽位格式 (如 GigabitEthernet0/0/1 或 GE0/0/1)"
            elif not re.match(r'^(eth-trunk|vlanif|loopback|lo|null)\s*\d+(\.\d+)?$', val_str, re.IGNORECASE):
                return f"华为/H3C逻辑接口名称 '{key}' 格式不正确 (如 Vlanif10, Eth-Trunk1)"
        elif "juniper" in pl and not re.match(r'^((ge|xe|et|ae|fe|lo|vlan|irb)-\d+/\d+/\d+(\.\d+)?|lo0\.\d+|ae\d+(\.\d+)?|(vlan|irb)\.\d+)$', val_str, re.IGNORECASE):
            return f"Juniper接口名称 '{key}' 格式不正确 (如 ge-0/0/0, ge-0/0/0.10, ae1.10, lo0.0)"
        elif "arista" in pl and not re.match(r'^(eth|ethernet|vlan|loopback|port-channel|lo)\s*\d+([\/\d\.]+)*$', val_str, re.IGNORECASE):
            return f"Arista接口名称 '{key}' 格式不正确 (如 Ethernet1, Vlan10, Ethernet1.10)"
    if any(ind in kl for ind in ("ip", "host", "server", "neighbor", "gateway", "network", "src", "dst", "router")) and not any(k in kl for k in ("mask", "wildcard")):
        strict_ip = any(ind in kl for ind in ("ip", "network", "src", "dst", "addr", "router_id")) and not any(k in kl for k in ("name", "domain"))
        if strict_ip and not re.match(r'^[\d\./]+$', val_str):
            return f"IP地址/网段 '{key}' 格式非法"
        if not strict_ip and not re.match(r'^[\w\.\-\/]+$', val_str):
            return f"IP地址/主机名 '{key}' 的格式不正确"
        if re.match(r'^[\d\./]+$', val_str):
            has_mask = bool(variables and any("mask" in k.lower() or "wildcard" in k.lower() for k in variables))
            host_only = any(k in kl for k in ("router_id", "peer_ip", "neighbor_ip", "server_ip", "gateway"))
            if host_only or (any(p in pl for p in ("cisco", "huawei", "h3c")) and has_mask):
                if '/' in val_str:
                    return f"变量 '{key}' 必须是纯 IP 地址，不能带 '/' 掩码位数"
                try:
                    ipaddress.ip_address(val_str)
                except ValueError:
                    return f"IP地址 '{key}' 格式非法"
            else:
                try:
                    ipaddress.ip_network(val_str, strict=False) if '/' in val_str else ipaddress.ip_address(val_str)
                except ValueError:
                    return f"IP地址/网段 '{key}' 格式非法"
    return None
_CISCO_CHECKS = {
    'bgp': (["show ip bgp summary", "show ip route"], ["show ip bgp summary", "show ip route"]),
    'ospf': (["show ip ospf neighbor", "show ip route"], ["show ip ospf neighbor", "show ip route"]),
    'routing': (["show ip route"], ["show ip route"]),
    'acl': (["show ip access-lists"], ["show ip access-lists"]),
    'auth': (["show run | include ssh", "show run | include aaa"], ["show ssh", "show run | include ssh"]),
    'security': (["show running-config"], ["show running-config"]),
    'switching': (["show vlan brief", "show interfaces status"], ["show vlan brief", "show interfaces status"]),
    'snmp': (["show snmp"], ["show snmp"]),
    'ntp': (["show ntp status"], ["show ntp status"]),
    'default': (["show version", "show running-config | include interface"], ["show running-config | include interface", "show interfaces status"]),
}
_PRE_POST_TABLE: dict[str, dict[str, tuple[list[str], list[str]]]] = {
    'cisco': _CISCO_CHECKS,
    'arista': {**_CISCO_CHECKS, 'security': (["show ip access-lists"], ["show ip access-lists"]), 'switching': (["show vlan"], ["show vlan"])},
    'huawei': {
        'bgp': (["display bgp peer", "display ip routing-table"], ["display bgp peer", "display ip routing-table"]),
        'ospf': (["display ospf peer brief", "display ip routing-table"], ["display ospf peer brief", "display ip routing-table"]),
        'routing': (["display ip routing-table"], ["display ip routing-table"]),
        'acl': (["display acl all"], ["display acl all"]),
        'auth': (["display local-user"], ["display local-user"]),
        'security': (["display current-configuration"], ["display current-configuration"]),
        'switching': (["display vlan"], ["display vlan"]),
        'snmp': (["display snmp-agent sys-info"], ["display snmp-agent sys-info"]),
        'ntp': (["display ntp-service status"], ["display ntp-service status"]),
        'default': (["display version", "display current-configuration | include interface"], ["display current-configuration | include interface", "display interface"]),
    },
    'juniper': {
        'bgp': (["show bgp summary", "show route"], ["show bgp summary", "show route"]),
        'ospf': (["show ospf neighbor", "show route"], ["show ospf neighbor", "show route"]),
        'routing': (["show route"], ["show route"]),
        'acl': (["show firewall"], ["show firewall"]),
        'security': (["show system services"], ["show system services"]),
        'switching': (["show vlans"], ["show vlans"]),
        'snmp': (["show snmp mib"], ["show snmp mib"]),
        'ntp': (["show ntp status"], ["show ntp status"]),
        'default': (["show version", "show configuration | display set | grep interface"], ["show configuration | display set | grep interface", "show interfaces"]),
    },
}
def get_pre_post_checks(platform: str, category: str, name: str) -> tuple[list[str], list[str]]:
    plat, cat, nm = platform.lower(), (category or "").lower(), (name or "").lower()
    vendor = 'cisco' if 'cisco' in plat else ('huawei' if ('huawei' in plat or 'h3c' in plat) else ('juniper' if 'juniper' in plat else ('arista' if 'arista' in plat else '')))
    if not vendor:
        return ([], [])
    tbl = _PRE_POST_TABLE[vendor]
    if cat == "routing" or any(k in nm for k in ("bgp", "ospf", "route")):
        key = 'bgp' if 'bgp' in nm else ('ospf' if 'ospf' in nm else 'routing')
    elif cat == "security" or any(k in nm for k in ("acl", "ssh", "aaa", "tacacs")):
        if vendor == 'arista':
            key = 'security'
        elif vendor == 'juniper':
            key = 'acl' if ('acl' in nm or 'filter' in nm) else 'security'
        else:
            key = 'acl' if 'acl' in nm else ('auth' if any(k in nm for k in ("ssh", "aaa", "tacacs")) else 'security')
    elif cat == "switching" or "vlan" in nm:
        key = 'switching'
    elif cat == "management" or "snmp" in nm or "ntp" in nm:
        key = 'snmp' if 'snmp' in nm else 'ntp'
    else:
        key = 'default'
    pre, post = tbl[key]
    return (list(pre), list(post))
def _load_config_template(template_id: str) -> dict | None:
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT id, name, category, vendor, content, rollback FROM templates WHERE id = ?', (template_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()
def _config_template_phases(template: dict, platform: str) -> dict:
    pre_check, post_check = get_pre_post_checks(platform, template.get('category') or '', template.get('name') or '')
    content, rollback = str(template.get('content') or ''), str(template.get('rollback') or '')
    return { 'pre_check': pre_check, 'execute': [content] if content.strip() else [], 'post_check': post_check, 'rollback': [rollback] if rollback.strip() else [], }
def validate_template_parameters(scenario_id: str, source_kind: str, platform: str, variables: dict, target_devices: list = []) -> list[str]:
    errors: list[str] = []
    from api.playbooks import _all_scenarios
    if source_kind == 'config_template':
        template = _load_config_template(scenario_id)
        if not template:
            return [f"配置模板 '{scenario_id}' 不存在"]
        content = template.get('content') or ''
        unique_vars = sorted(set(re.findall(r'\{\{\s*([\w.-]+)(?:\s*\|\s*[^}]+)?\s*\}\}', content)))
        variable_defs = []
        for k in unique_vars:
            kl = k.lower()
            is_req = not any(x in kl for x in ("group_name", "family", "description"))
            if kl == 'family' or any(x in kl for x in ('address_family', 'bgp_family', 'addr_family')):
                variable_defs.append({ 'key': k, 'label': k, 'type': 'select', 'required': is_req, 'options': [ 'ipv4 unicast', 'ipv4 multicast', 'ipv6 unicast', 'ipv6 multicast', 'vpnv4 unicast', 'vpnv6 unicast', 'l2vpn evpn', 'ipv4-family unicast', 'ipv4-family vpnv4', 'ipv6-family unicast', 'inet unicast', 'inet6 unicast', ], })
            else:
                variable_defs.append({'key': k, 'label': k, 'type': 'text', 'required': is_req})
        phases = _config_template_phases(template, platform)
    else:
        scenario = next((item for item in _all_scenarios() if item.get('id') == scenario_id), None)
        if not scenario:
            return [f"变更场景 '{scenario_id}' 不存在"]
        variable_defs = scenario.get('variables') or []
        phases = (scenario.get('platform_phases') or {}).get(platform)
        if not phases:
            return [f"所选场景不支持平台 '{platform}'"]
    var_type_map = {str(v.get('key') or '').strip(): v.get('type', 'text') for v in variable_defs}
    for variable in variable_defs:
        key = str(variable.get('key') or '').strip()
        if key and variable.get('required') and not str(variables.get(key, '')).strip():
            errors.append(f"必填变量 '{variable.get('label') or key}' 不能为空")
    for key, val in variables.items():
        if err := validate_variable_value(key, val, var_type_map.get(key, 'text'), platform, variables):
            errors.append(err)
    from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError
    from jinja2.sandbox import SandboxedEnvironment
    env = SandboxedEnvironment(undefined=StrictUndefined)
    strict_vars = {k: str(v) for k, v in variables.items()}
    try:
        for templates_list in phases.values():
            for tmpl_str in templates_list:
                env.from_string(tmpl_str).render(**strict_vars)
    except TemplateSyntaxError as e:
        errors.append(f"模板语法错误: {e.message} (行 {e.lineno})")
    except UndefinedError as e:
        errors.append(f"缺失或未定义变量: {e.message}")
    except Exception as e:
        errors.append(f"模板渲染出错: {str(e)}")
    for device in target_devices or []:
        dev_platform = device.get('platform', '')
        if dev_platform and platform and dev_platform.split('_')[0].lower() != platform.split('_')[0].lower():
            errors.append(f"设备 '{device.get('hostname', 'Unknown')}' 的平台是 '{dev_platform}'，与模板的适配平台 '{platform}' 不兼容")
    return errors
def _build_command_template_snapshot(template_payload: dict, target_devices: list = None, status: str = 'draft') -> dict:
    if target_devices is None:
        target_devices = []
    if not isinstance(template_payload, dict):
        raise HTTPException(status_code=400, detail='command_template must be an object')
    scenario_id = str(template_payload.get('scenario_id') or '').strip()
    if not scenario_id:
        raise HTTPException(status_code=400, detail='command_template.scenario_id is required')
    source_kind = str(template_payload.get('source_kind') or 'scenario').strip().lower()
    from api.playbooks import _all_scenarios, _render_phase_commands
    if source_kind == 'config_template':
        template = _load_config_template(scenario_id)
        if not template:
            raise HTTPException(status_code=400, detail='Selected configuration template does not exist')
        platform = str(template_payload.get('platform') or '').strip()
        if not platform:
            raise HTTPException(status_code=400, detail='command_template.platform is required for config template mode')
        scenario = { 'id': template['id'], 'name': template.get('name') or '', 'name_zh': template.get('name') or '', 'variables': [], 'platform_phases': {platform: _config_template_phases(template, platform)}, 'default_platform': platform, 'supported_platforms': [platform], }
    else:
        scenario = next((item for item in _all_scenarios() if item.get('id') == scenario_id), None)
        if not scenario:
            raise HTTPException(status_code=400, detail='Selected scenario does not exist')
    supported_platforms = scenario.get('supported_platforms') or []
    default_platform = str(scenario.get('default_platform') or (supported_platforms[0] if supported_platforms else '')).strip()
    platform = str(template_payload.get('platform') or default_platform).strip()
    phases = (scenario.get('platform_phases') or {}).get(platform)
    if not phases:
        raise HTTPException(status_code=400, detail=f"Platform '{platform}' is not supported by the selected scenario")
    raw_variables = template_payload.get('variables') or {}
    if not isinstance(raw_variables, dict):
        raise HTTPException(status_code=400, detail='command_template.variables must be an object')
    variables = {str(key): '' if value is None else str(value) for key, value in raw_variables.items()}
    if status != 'draft':
        if errors := validate_template_parameters(scenario_id, source_kind, platform, variables, target_devices):
            raise HTTPException(status_code=400, detail="、".join(errors))
    missing_labels = []
    for variable in scenario.get('variables') or []:
        key = str(variable.get('key') or '').strip()
        if not key:
            continue
        value = str(variables.get(key, '')).strip()
        if variable.get('required') and not value:
            missing_labels.append(str(variable.get('label') or key))
        options = variable.get('options') or []
        if value and options and str(variable.get('type') or '') == 'select' and value not in [str(item) for item in options]:
            raise HTTPException(status_code=400, detail=f"Invalid option for variable '{key}'")
    if missing_labels:
        raise HTTPException(status_code=400, detail=f"Missing required scenario variables: {', '.join(missing_labels)}")
    preview = {p: _render_phase_commands(phases.get(p, []), variables) for p in ('pre_check', 'execute', 'post_check', 'rollback')}
    if not preview['execute']:
        raise HTTPException(status_code=400, detail='Selected scenario rendered no executable commands')
    return { 'mode': 'template', 'source_kind': source_kind, 'scenario_id': scenario_id, 'scenario_name': str(scenario.get('name') or ''), 'scenario_name_zh': str(scenario.get('name_zh') or scenario.get('name') or ''), 'platform': platform, 'variables': variables, 'preview': preview, 'generated_at': _utc_now_iso(), }
def _apply_command_guard(normalized: dict, commands: list, platform: str) -> dict:
    guard = scan_change_commands(commands, platform)
    if guard['blocked']:
        raise HTTPException(status_code=400, detail={'message': '命令守卫阻断了不可逆高危命令', 'guard': guard})
    normalized['command_guard'] = guard
    if _RISK_RANK[guard['max_risk']] > _RISK_RANK.get(str(normalized.get('risk_level') or 'low'), 0):
        normalized['risk_level'] = guard['max_risk']
    return guard
def _normalize_command_template_payload(payload: dict) -> dict:
    normalized = dict(payload)
    if 'command_template' not in normalized:
        return normalized
    template_payload = normalized.get('command_template') or {}
    status, order_type = normalized.get('status', 'draft'), normalized.get('order_type', 'config_change')
    if not template_payload:
        if is_template_required() and status in _TEMPLATE_REQUIRED_STATUSES and order_type == 'config_change':
            raise HTTPException(status_code=400, detail='非草稿状态的配置变更工单必须携带有效的场景化模板')
        normalized['command_template'] = {}
        _apply_command_guard(normalized, normalized.get('commands') or [], str(normalized.get('platform') or ''))
        return normalized
    snapshot = _build_command_template_snapshot(template_payload, normalized.get('target_devices') or [], status)
    snapshot['command_guard'] = _apply_command_guard(normalized, snapshot['preview']['execute'], snapshot.get('platform') or '')
    normalized['command_template'] = snapshot
    normalized['commands'] = snapshot['preview']['execute']
    normalized['rollback_plan'] = '\n'.join(snapshot['preview']['rollback']) if snapshot['preview']['rollback'] else str(normalized.get('rollback_plan') or '')
    return normalized
