# -*- coding: utf-8 -*-
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import uuid
from fastapi import APIRouter, Body, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from core.license import enforce_license_for_websocket
from core.rbac import authorize_resource, enforce_resource_scope, is_global_administrator, require_permission, require_role
from core.read_cache import PLAYBOOK_CACHE_TTL_SECONDS, invalidate_read_cache, read_cache
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
import database as database_module
from database import get_db_connection
from services.audit_service import log_audit_event
from services.change_order_service import get_change_order
from services.playbook_execution_approval_service import PlaybookApprovalError, create_execution_approvals, decide_execution_approval, list_execution_approvals
from services.playbook_output_service import PlaybookOutputError, load_output, reencrypt_legacy_output
from services.playbook_version_service import PlaybookVersionError, approve_version, create_version, get_version, list_versions, publish_version, rollback_version, submit_version, update_version, validate_version
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate, enforce_device_site_scope
from .builtin_scenarios import PLATFORMS
from .engine import _pending_rollbacks, _run_playbook
from .manager import ws_manager
from .scenarios import _all_scenarios, _normalize_playbook_platform, _render_phase_commands, extract_approval_steps, resolve_platform_phases, validate_controlled_phases
router = APIRouter()
logger = logging.getLogger("api.playbooks.routes")
MAX_EXECUTION_DEVICES, MAX_EXECUTION_CONCURRENCY, MAX_EXECUTION_VARIABLES, MAX_COMMIT_CONFIRMED_TTL = 200, 20, 64, 3_600
_PHASE_KEYS = ('pre_check', 'execute', 'post_check', 'rollback')
@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _canonical_sha256(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
def _safe_json(raw: object, default):
    try:
        return json.loads(raw or '')
    except (TypeError, json.JSONDecodeError):
        return default
def _require_start(cond: bool, code: str, message: str, *, status_code: int = 403) -> None:
    if not cond:
        raise _playbook_execution_start_error(code, message, status_code=status_code)
def _require_http(cond: bool, status_code: int, detail) -> None:
    if not cond:
        raise HTTPException(status_code=status_code, detail=detail)
def _create_playbook_execution_snapshot(conn, *, playbook_id: str, tenant_id: str | None, name: str, definition: dict, user: dict) -> tuple[str, int, str]:
    encoded = json.dumps(definition, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    checksum = hashlib.sha256(encoded.encode('utf-8')).hexdigest()
    row = conn.execute('SELECT COALESCE(MAX(version_number), 0) + 1 AS next_version FROM playbook_versions WHERE playbook_id = ?', (playbook_id,)).fetchone()
    version_number, snapshot_id, now = int(row['next_version'] if row else 1), str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()
    conn.execute("INSERT INTO playbook_versions (id, playbook_id, tenant_id, version_number, status, name, definition_json, checksum, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, 'SNAPSHOT', ?, ?, ?, ?, ?, ?)", (snapshot_id, playbook_id, tenant_id or None, version_number, name, encoded, checksum, user.get('id') or user.get('user_id') or user.get('username') or 'system', now, now))
    return snapshot_id, version_number, checksum
def _ensure_controlled_phases(phases: object, *, user: dict, operation: str) -> None:
    if not (errors := validate_controlled_phases(phases)):
        return
    log_audit_event(event_type='PLAYBOOK_RAW_COMMAND_REJECTED', category='automation', severity='high', status='denied', summary=f'Rejected raw Playbook steps during {operation}', actor_id=user.get('id') or user.get('user_id'), actor_username=user.get('username'), actor_role=user.get('role'), target_type='playbook', target_id='', details={'operation': operation, 'errors': errors})
    raise HTTPException(status_code=400, detail={'code': errors[0].get('code') or 'INVALID_PLAYBOOK_DEFINITION', 'message': 'Platform registry is enabled; Playbook steps must use bounded published action definitions', 'errors': errors})
def _validate_execution_limits(device_ids: object, variables: object, concurrency: object, dry_run: object, commit_confirmed_ttl: object) -> tuple[list[str], dict, int, bool, int]:
    _require_http(isinstance(device_ids, list) and bool(device_ids), 400, {'code': 'DEVICE_TARGETS_REQUIRED', 'message': 'No devices selected'})
    norm_ids = [str(did or '').strip() for did in device_ids]
    _require_http(all(norm_ids), 400, {'code': 'INVALID_DEVICE_TARGET', 'message': 'device_ids must contain non-empty ids'})
    _require_http(len(set(norm_ids)) == len(norm_ids), 400, {'code': 'DUPLICATE_DEVICE_TARGET', 'message': 'device_ids must not contain duplicates'})
    _require_http(len(norm_ids) <= MAX_EXECUTION_DEVICES, 400, {'code': 'DEVICE_LIMIT_EXCEEDED', 'message': f'At most {MAX_EXECUTION_DEVICES} devices may be executed at once'})
    _require_http(not isinstance(concurrency, bool) and isinstance(concurrency, int) and 1 <= concurrency <= MAX_EXECUTION_CONCURRENCY, 400, {'code': 'CONCURRENCY_LIMIT_EXCEEDED', 'message': f'concurrency must be an integer between 1 and {MAX_EXECUTION_CONCURRENCY}'})
    _require_http(isinstance(variables, dict) and len(variables) <= MAX_EXECUTION_VARIABLES, 400, {'code': 'VARIABLE_LIMIT_EXCEEDED', 'message': f'variables must be an object with at most {MAX_EXECUTION_VARIABLES} entries'})
    _require_http(isinstance(dry_run, bool), 400, {'code': 'INVALID_DRY_RUN', 'message': 'dry_run must be boolean'})
    _require_http(not isinstance(commit_confirmed_ttl, bool) and isinstance(commit_confirmed_ttl, int) and 0 <= commit_confirmed_ttl <= MAX_COMMIT_CONFIRMED_TTL, 400, {'code': 'COMMIT_TTL_LIMIT_EXCEEDED', 'message': f'commit_confirmed_ttl must be between 0 and {MAX_COMMIT_CONFIRMED_TTL} seconds'})
    return norm_ids, variables, concurrency, dry_run, commit_confirmed_ttl
def _call_service_err(err_cls, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except err_cls as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
def _call_playbook_version(fn, *args, **kwargs):
    return _call_service_err(PlaybookVersionError, fn, *args, **kwargs)
def _call_playbook_approval(fn, *args, **kwargs):
    return _call_service_err(PlaybookApprovalError, fn, *args, **kwargs)
def _playbook_execution_start_error(code: str, message: str, *, status_code: int = 403) -> HTTPException:
    return HTTPException(status_code=status_code, detail={'code': code, 'message': message})
def _launch_playbook_task(payload: dict, run_as: dict) -> None:
    asyncio.create_task(_run_playbook(payload['execution_id'], payload['device_ids'], payload['phases'], payload['variables'], payload['dry_run'], payload['concurrency'], payload['platform'], payload['commit_confirmed_ttl'], run_as, payload.get('change_order_binding')))
def _mark_pending_failed(conn, execution_id: str) -> None:
    conn.rollback()
    conn.execute("UPDATE playbook_executions SET status = 'failed', updated_at = ? WHERE id = ? AND status = 'pending'", (datetime.now(timezone.utc).isoformat(), execution_id))
    conn.commit()
def _prepare_playbook_execution_for_run(execution_id: str) -> tuple[dict, dict]:
    with _db() as conn:
        try:
            row = conn.execute('SELECT * FROM playbook_executions WHERE id = ?', (execution_id,)).fetchone()
            _require_start(bool(row), 'EXECUTION_NOT_FOUND', 'Playbook execution not found', status_code=404)
            execution = dict(row)
            _require_start(str(execution.get('status') or '').lower() == 'pending', 'EXECUTION_NOT_PENDING', 'Playbook execution is not ready to start', status_code=409)
            snapshot_id = str(execution.get('playbook_version_id') or '').strip()
            _require_start(bool(snapshot_id), 'EXECUTION_SNAPSHOT_REQUIRED', 'Execution snapshot is missing', status_code=409)
            snap_row = conn.execute('SELECT id, playbook_id, tenant_id, status, definition_json, checksum, created_by FROM playbook_versions WHERE id = ?', (snapshot_id,)).fetchone()
            _require_start(bool(snap_row), 'EXECUTION_SNAPSHOT_MISSING', 'Execution snapshot is unavailable', status_code=409)
            snapshot = dict(snap_row)
            _require_start(snapshot.get('status') == 'SNAPSHOT', 'EXECUTION_SNAPSHOT_INVALID', 'Execution snapshot is no longer valid', status_code=409)
            definition = _safe_json(snapshot.get('definition_json'), None)
            _require_start(isinstance(definition, dict), 'EXECUTION_SNAPSHOT_INVALID', 'Execution snapshot definition is invalid', status_code=409)
            _require_start(hmac.compare_digest(_canonical_sha256(definition), str(snapshot.get('checksum') or '')), 'EXECUTION_SNAPSHOT_CHECKSUM_MISMATCH', 'Execution snapshot checksum is invalid', status_code=409)
            exec_tenant = str(execution.get('tenant_id') or '')
            _require_start(str(snapshot.get('tenant_id') or '') == exec_tenant and str(snapshot.get('playbook_id') or '') == str(execution.get('scenario_id') or ''), 'EXECUTION_SNAPSHOT_BINDING_INVALID', 'Execution does not match its snapshot', status_code=409)
            creator_key = str(snapshot.get('created_by') or '').strip()
            _require_start(bool(creator_key), 'EXECUTION_OPERATOR_UNAVAILABLE', 'Original execution operator is unavailable')
            actor_row = conn.execute("SELECT id, username, role, role_profile, tenant_id, scope_mode, status FROM users WHERE id = ?", (creator_key,)).fetchone() or conn.execute("SELECT id, username, role, role_profile, tenant_id, scope_mode, status FROM users WHERE username = ? AND status = 'active'", (creator_key,)).fetchone()
            _require_start(bool(actor_row) and str(actor_row['status'] or '') == 'active', 'EXECUTION_OPERATOR_UNAVAILABLE', 'Original execution operator is inactive or unavailable')
            run_as = {**dict(actor_row), 'user_id': actor_row['id']}
            _require_start(creator_key in {str(run_as.get('id') or ''), str(run_as.get('username') or '')}, 'EXECUTION_OPERATOR_BINDING_INVALID', 'Execution operator does not match its snapshot')
            _require_start(not (TENANT_ISOLATION_ENABLED and not is_global_administrator(run_as) and (not str(run_as.get('tenant_id') or '') or str(run_as.get('tenant_id') or '') != exec_tenant)), 'EXECUTION_TENANT_SCOPE_DENIED', 'Original operator is outside the execution tenant')
            _require_start(authorize_resource(run_as, 'playbook', 'execute', tenant_id=exec_tenant or None), 'EXECUTION_PERMISSION_REVOKED', 'Original operator no longer has Playbook execution permission')
            from api.change_orders.helpers import assert_explicit_execution_profile
            try:
                assert_explicit_execution_profile(run_as, 'playbook')
                assert_explicit_execution_profile(run_as, 'command')
            except HTTPException as exc:
                raise _playbook_execution_start_error('EXECUTION_PERMISSION_REVOKED', str(exc.detail)) from exc
            stored_dids, stored_vars, stored_phases = _safe_json(execution.get('device_ids') or '[]', None), _safe_json(execution.get('variables') or '{}', None), _safe_json(execution.get('phases_json') or '{}', None)
            _require_start(stored_dids is not None and stored_vars is not None and isinstance(stored_phases, dict), 'EXECUTION_PAYLOAD_INVALID', 'Stored execution payload is invalid', status_code=409)
            try:
                device_ids, variables, concurrency, dry_run, commit_ttl = _validate_execution_limits(stored_dids, stored_vars, int(execution.get('concurrency') or 1), bool(execution.get('dry_run')), int(execution.get('commit_confirmed_ttl') or 0))
            except (TypeError, ValueError):
                raise _playbook_execution_start_error('EXECUTION_PAYLOAD_INVALID', 'Stored execution limits are invalid', status_code=409)
            snap_match = (
                isinstance(definition.get('device_ids'), list) and definition.get('device_ids') == device_ids
                and definition.get('variables') == variables and definition.get('phases') == stored_phases
                and definition.get('platform') == execution.get('platform') and definition.get('scenario_id') == execution.get('scenario_id')
                and not isinstance(definition.get('concurrency'), bool) and definition.get('concurrency') == concurrency
                and isinstance(definition.get('dry_run'), bool) and definition.get('dry_run') == dry_run
                and not isinstance(definition.get('commit_confirmed_ttl'), bool) and definition.get('commit_confirmed_ttl') == commit_ttl
            )
            _require_start(snap_match, 'EXECUTION_SNAPSHOT_BINDING_INVALID', 'Execution payload does not match its approved snapshot', status_code=409)
            snapshot_phases = definition['phases']
            _ensure_controlled_phases(snapshot_phases, user=run_as, operation='resume')
            _assert_playbook_device_scope(conn, device_ids, run_as)
            binding = definition.get('change_order_binding')
            if binding is not None:
                _require_start(isinstance(binding, dict) and str(binding.get('execution_id') or '') == execution_id and str(binding.get('actor_id') or '') == str(run_as.get('id') or '') and bool(str(binding.get('device_ids') or '')), 'CHANGE_ORDER_BINDING_INVALID', 'Change-order execution identity does not match its snapshot', status_code=409)
                try:
                    refreshed = _assert_change_order_playbook_scope(conn, order_number=str(binding.get('order_number') or ''), actor=run_as, device_ids=device_ids, variables=variables, phases=snapshot_phases, platform=str(definition.get('platform') or ''), scenario_id=str(definition.get('scenario_id') or ''), selected_version_id=str(binding.get('playbook_version_id') or ''), execution_id=execution_id, consume=False)
                except HTTPException as exc:
                    raise _playbook_execution_start_error('CHANGE_ORDER_AUTHORIZATION_INVALID', str(exc.detail), status_code=exc.status_code) from exc
                _require_start(all(refreshed.get(k) == binding.get(k) for k in ('request_hash', 'approval_snapshot_hash', 'order_id')), 'CHANGE_ORDER_BINDING_INVALID', 'Change-order authorization does not match the queued Playbook snapshot', status_code=409)
                order_row = conn.execute('SELECT id FROM change_orders WHERE id = ?', (str(binding.get('order_id') or ''),)).fetchone()
                order = get_change_order(conn, str(order_row['id'])) if order_row else None
                detail = order.get('result_detail') if order and isinstance(order.get('result_detail'), dict) else {}
                _require_start(str(detail.get('execution_started_by') or '') == str(run_as.get('id') or '') and str(detail.get('execution_request_hash') or '') == str(binding.get('request_hash') or ''), 'CHANGE_ORDER_AUTHORIZATION_CONSUMED', 'Change-order single-use authorization is missing or belongs to another run', status_code=409)
            expected = {s['step_path']: s for s in extract_approval_steps(snapshot_phases)}
            approvals = [dict(r) for r in conn.execute("SELECT step_path, title, message, required_role, status, requested_by, requested_by_username, tenant_id, decided_by FROM playbook_execution_approvals WHERE execution_id = ? ORDER BY step_path", (execution_id,)).fetchall()]
            by_path = {str(a.get('step_path') or ''): a for a in approvals}
            _require_start(len(approvals) == len(expected) == len(by_path) and set(by_path) == set(expected), 'EXECUTION_APPROVAL_BINDING_INVALID', 'Approval records do not match the execution snapshot', status_code=409)
            actor_keys = {str(run_as.get('id') or ''), str(run_as.get('username') or ''), creator_key}
            for path, exp in expected.items():
                a = by_path[path]
                valid = a.get('status') == 'APPROVED' and all(a.get(k) == exp[k] for k in ('title', 'message', 'required_role')) and str(a.get('requested_by') or '') in actor_keys and str(a.get('requested_by_username') or '') == str(run_as.get('username') or '') and str(a.get('tenant_id') or '') == exec_tenant and bool(str(a.get('decided_by') or '').strip()) and str(a.get('decided_by') or '') not in actor_keys
                _require_start(valid, 'EXECUTION_APPROVAL_BINDING_INVALID', 'Execution approvals are incomplete or do not match the original operator')
            updated = conn.execute("UPDATE playbook_executions SET status = 'running', updated_at = ? WHERE id = ? AND status = 'pending'", (datetime.now(timezone.utc).isoformat(), execution_id))
            _require_start(getattr(updated, 'rowcount', 0) == 1, 'EXECUTION_NOT_PENDING', 'Playbook execution was already claimed', status_code=409)
            conn.commit()
            return {'execution_id': execution_id, 'device_ids': device_ids, 'phases': snapshot_phases, 'variables': variables, 'dry_run': dry_run, 'concurrency': concurrency, 'platform': str(definition.get('platform') or 'cisco_ios'), 'commit_confirmed_ttl': commit_ttl, 'change_order_binding': binding, 'status': 'running'}, run_as
        except HTTPException:
            _mark_pending_failed(conn, execution_id)
            raise
        except Exception as exc:
            _mark_pending_failed(conn, execution_id)
            logger.exception('Failed to authorize Playbook execution before run execution_id=%s', execution_id)
            raise _playbook_execution_start_error('EXECUTION_AUTHORIZATION_UNAVAILABLE', 'Playbook execution authorization could not be verified', status_code=503) from exc
def _resume_approved_execution(execution: dict) -> dict:
    payload, run_as = _prepare_playbook_execution_for_run(str(execution.get('id') or ''))
    _launch_playbook_task(payload, run_as)
    return payload
def _fetch_devices_map(conn, device_ids: list[str]) -> dict[str, dict]:
    ph = ','.join('?' for _ in device_ids)
    return {str(r['id']): dict(r) for r in conn.execute(f"SELECT id, tenant_id, site_id, site, device_group_id FROM devices WHERE id IN ({ph})", device_ids).fetchall()}
def _device_scope(dev: dict) -> dict[str, str]:
    return {'tenant_id': str(dev.get('tenant_id') or ''), 'site_id': str(dev.get('site_id') or dev.get('site') or ''), 'device_group_id': str(dev.get('device_group_id') or '')}
def _assert_execution_scope(conn, execution_id: str, user: dict, *, action: str = 'view') -> dict:
    row = conn.execute('SELECT id, tenant_id, device_ids FROM playbook_executions WHERE id = ?', (execution_id,)).fetchone()
    _require_http(bool(row), 404, "Execution not found")
    execution = dict(row)
    if is_global_administrator(user):
        return execution
    exec_tenant, user_tenant = str(execution.get('tenant_id') or ''), tenant_scope_for_user(user)
    _require_http(not (TENANT_ISOLATION_ENABLED and (not exec_tenant or not user_tenant or exec_tenant != user_tenant)), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Execution belongs to another tenant or has no tenant scope'})
    _require_http(authorize_resource(user, 'playbook', action, tenant_id=exec_tenant), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Insufficient permission for this execution scope'})
    device_ids = _safe_json(execution.get('device_ids') or '[]', None)
    _require_http(isinstance(device_ids, list), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Execution device scope is invalid'})
    if norm_ids := [str(did or '').strip() for did in device_ids if str(did or '').strip()]:
        by_id = _fetch_devices_map(conn, norm_ids)
        _require_http(len(by_id) == len(set(norm_ids)), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Execution device scope is unavailable'})
        for did in norm_ids:
            scope = _device_scope(by_id[did])
            _require_http(not (TENANT_ISOLATION_ENABLED and scope['tenant_id'] != exec_tenant) and authorize_resource(user, 'playbook', action, **scope), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Insufficient permission for an execution device scope', 'device_id': did})
    return execution
def _assert_playbook_device_scope(conn, device_ids: list[str], user: dict) -> list[dict]:
    norm_ids = [str(did or '').strip() for did in device_ids]
    _require_http(bool(norm_ids) and all(norm_ids), 400, {'code': 'DEVICE_ID_REQUIRED', 'message': 'Every selected device must have an id'})
    _require_http(len(set(norm_ids)) == len(norm_ids), 400, {'code': 'DUPLICATE_DEVICE_ID', 'message': 'A device may only be selected once per execution'})
    by_id = _fetch_devices_map(conn, norm_ids)
    if missing := [did for did in norm_ids if did not in by_id]:
        raise HTTPException(status_code=404, detail={'code': 'DEVICE_NOT_FOUND', 'message': 'One or more selected devices do not exist', 'device_ids': missing[:32]})
    is_global_admin, user_tenant = is_global_administrator(user), tenant_scope_for_user(user)
    for did in norm_ids:
        scope = _device_scope(by_id[did])
        _require_http(not (TENANT_ISOLATION_ENABLED and not is_global_admin and (not user_tenant or not scope['tenant_id'] or user_tenant != scope['tenant_id'])), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Selected device belongs to another or unscoped tenant', 'device_id': did})
        for rt in ('playbook', 'command'):
            _require_http(authorize_resource(user, rt, 'execute', **scope), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Insufficient permission for the selected device scope', 'resource_type': rt, 'device_id': did})
    return [by_id[did] for did in norm_ids]
def _audit_playbook_output_read(request: Request | None, user: dict, *, execution_id: str, device_id: str | None = None, source: str) -> None:
    log_audit_event(event_type='PLAYBOOK_OUTPUT_READ', category='automation', severity='medium', status='success', summary=f'Read Playbook execution output {execution_id}', actor_id=user.get('id'), actor_username=user.get('username'), actor_role=user.get('role'), source_ip=request.client.host if request and request.client else None, target_type='playbook_execution', target_id=execution_id, device_id=device_id, execution_id=execution_id, details={'source': source})
def _load_output_or_http(ciphertext: str | None, legacy_json: str | None) -> object:
    try:
        return load_output(ciphertext, legacy_json)
    except PlaybookOutputError as exc:
        raise HTTPException(status_code=503, detail={'code': 'PLAYBOOK_OUTPUT_UNAVAILABLE', 'message': str(exc)}) from exc
def _reencrypt_legacy_output_or_http(legacy_json: str) -> tuple[str, str, str]:
    try:
        return reencrypt_legacy_output(legacy_json)
    except PlaybookOutputError as exc:
        raise HTTPException(status_code=503, detail={'code': 'PLAYBOOK_OUTPUT_UNAVAILABLE', 'message': str(exc)}) from exc
@router.get("/playbooks/platforms")
async def list_platforms(user=require_permission("playbook", "view")):
    return PLATFORMS
@router.get("/playbooks/scenarios")
async def list_scenarios(user=require_permission("playbook", "view")):
    return _all_scenarios(None if is_global_administrator(user) else tenant_scope_for_user(user))
@router.post("/playbooks/scenarios", status_code=201)
async def create_custom_scenario(request: Request, payload: dict = Body(...), user=require_permission("playbook", "create")):
    scenario_id, name = (payload.get('id') or '').strip() or f"custom-{uuid.uuid4().hex[:10]}", (payload.get('name') or '').strip()
    _require_http(bool(name), 400, 'Scenario name is required')
    platforms = payload.get('supported_platforms') or []
    _require_http(bool(platforms), 400, 'At least one supported platform is required')
    default_platform, platform_phases = payload.get('default_platform') or platforms[0], payload.get('platform_phases') or {}
    _require_http(default_platform in platform_phases, 400, 'platform_phases must include the default platform')
    _ensure_controlled_phases(platform_phases, user=user, operation='create')
    _require_http(scenario_id not in {s.get('id') for s in _all_scenarios()}, 409, 'Scenario id already exists')
    now = datetime.now().isoformat()
    doc = {
        'id': scenario_id, 'name': name, 'name_zh': payload.get('name_zh') or name, 'description': payload.get('description') or '',
        'description_zh': payload.get('description_zh') or payload.get('description') or '', 'category': payload.get('category') or 'Custom',
        'icon': payload.get('icon') or '🧩', 'risk': payload.get('risk') or 'medium', 'supported_platforms': platforms,
        'default_platform': default_platform, 'variables': payload.get('variables') or [], 'platform_phases': platform_phases, 'is_custom': True,
    }
    with _db() as conn:
        conn.execute('INSERT INTO custom_scenarios (id, data_json, tenant_id, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)', (scenario_id, json.dumps(doc), tenant_id_for_write(user=user), user.get('username') or 'admin', now, now))
        conn.commit()
    log_audit_event(event_type='SCENARIO_CREATE', category='automation', severity='medium', status='success', summary=f"Created scenario {name}", actor_id=user.get('id'), actor_username=user.get('username') or 'admin', actor_role=user.get('role') or 'Viewer', source_ip=request.client.host if request and request.client else None, target_type='scenario', target_id=scenario_id, target_name=name, details={'risk': doc['risk'], 'platforms': platforms})
    return doc
@router.get("/playbooks/summary")
def playbook_summary(site_id: str = Query(default='all'), user=require_permission("playbook", "view")):
    with _db() as conn:
        enforce_resource_scope(user, 'asset', 'view', conn=conn)
        scope, tenant_scope = allowed_resource_scope(conn, user, 'asset', 'view'), None if is_global_administrator(user) else tenant_scope_for_user(user)
        _require_http(not (TENANT_ISOLATION_ENABLED and not tenant_scope and not is_global_administrator(user)), 403, 'A tenant assignment is required')
        now = datetime.now(timezone.utc).replace(microsecond=0)
        where = ["LOWER(COALESCE(e.status, '')) = 'failed'", "NOT (COALESCE(e.scenario_id, '') = 'instant' AND COALESCE(e.scenario_name, '') LIKE 'Config Backup · %')", "CAST(NULLIF(e.created_at, '') AS TIMESTAMPTZ) >= ?::timestamptz"]
        params: list = [(now - timedelta(hours=24)).isoformat()]
        if tenant_scope:
            where.append('e.tenant_id = ?')
            params.append(tenant_scope)
        dev_sql, dev_params = device_scope_predicate(scope, device_alias='summary_target_device')
        invalid = ['summary_target_device.id IS NULL'] + ([f'NOT ({dev_sql})'] if dev_sql else []) + (["COALESCE(summary_target_device.tenant_id, 'tenant-default') <> ?"] if scope.tenant_id else [])
        arr_expr = "CASE WHEN jsonb_typeof(COALESCE(NULLIF(e.device_ids, ''), '[]')::jsonb) = 'array' THEN COALESCE(NULLIF(e.device_ids, ''), '[]')::jsonb ELSE '[]'::jsonb END"
        where.append(f"NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text({arr_expr}) AS summary_target(device_id) LEFT JOIN devices summary_target_device ON summary_target_device.id = summary_target.device_id WHERE {' OR '.join(invalid)})")
        params.extend(dev_params)
        if scope.tenant_id:
            params.append(scope.tenant_id)
        req_site = str(site_id or 'all').strip() or 'all'
        if req_site.lower() != 'all':
            site = enforce_device_site_scope(conn, user, req_site, 'view', 'asset')
            where.append(f"EXISTS (SELECT 1 FROM jsonb_array_elements_text({arr_expr}) AS summary_site_target(device_id) JOIN devices summary_site_device ON summary_site_device.id = summary_site_target.device_id LEFT JOIN physical_assets summary_site_asset ON summary_site_asset.id = summary_site_device.asset_id WHERE COALESCE(NULLIF(summary_site_asset.site_id, ''), NULLIF(summary_site_device.site_id, '')) = ? OR (COALESCE(NULLIF(summary_site_asset.site_id, ''), NULLIF(summary_site_device.site_id, '')) IS NULL AND summary_site_device.site IN (?, ?)))")
            params.extend((req_site, str(site.get('site_name') or ''), str(site.get('site_code') or '')))
        row = conn.execute(f"SELECT COUNT(*) AS failed_count, MAX(e.created_at) AS latest_failure_at FROM playbook_executions e WHERE {' AND '.join(where)}", tuple(params)).fetchone()
    return {'status': 'ready', 'failed_count': int(row['failed_count'] or 0), 'latest_failure_at': str(row['latest_failure_at']) if row['latest_failure_at'] else None, 'window_hours': 24, 'as_of': now.isoformat(), 'scope': {'site_id': req_site, 'kind': 'site' if req_site.lower() != 'all' else 'all_authorized_sites'}}
@router.get("/playbooks")
def list_playbooks(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=500), status: str = Query('all'), scenario: str = Query(''), user=require_permission("playbook", "view")):
    cache_key = f"{user.get('id') or user.get('user_id') or user.get('username') or ''}:{user.get('role') or ''}:{tenant_scope_for_user(user) or ''}:{page}:{page_size}:{status}:{scenario}"
    hit, cached = read_cache.get('playbooks', cache_key)
    if hit:
        return cached
    clauses, params = [], []
    if tenant_scope := (None if is_global_administrator(user) else tenant_scope_for_user(user)):
        clauses.append("tenant_id = ?")
        params.append(tenant_scope)
    if status != 'all':
        clauses.append("status = ?")
        params.append(status)
    if scenario:
        clauses.append("scenario_name LIKE ?")
        params.append(f"%{scenario}%")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _db() as conn:
        rows = conn.execute(f"SELECT id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, playbook_version_id, total_devices, success_count, failed_count, partial_count, created_at, updated_at FROM playbook_executions {where_sql} ORDER BY created_at DESC", params).fetchall()
        authorized = []
        for r in rows:
            try:
                _assert_execution_scope(conn, str(r['id']), user, action='view')
            except HTTPException:
                continue
            d = dict(r)
            if not d.get('total_devices'):
                d['total_devices'] = len(_safe_json(d.get('device_ids', '[]'), []))
            authorized.append(d)
    offset = (page - 1) * page_size
    response = {"items": authorized[offset:offset + page_size], "total": len(authorized), "page": page, "page_size": page_size}
    read_cache.set('playbooks', cache_key, response, PLAYBOOK_CACHE_TTL_SECONDS)
    return response
@router.get("/playbooks/{playbook_id}/versions")
async def list_playbook_versions(playbook_id: str, include_snapshots: bool = Query(False), user=require_permission("playbook", "view")):
    return {"success": True, "data": _call_playbook_version(list_versions, playbook_id, user, include_snapshots=include_snapshots)}
@router.post("/playbooks/{playbook_id}/versions", status_code=201)
async def create_playbook_version(playbook_id: str, payload: dict = Body(...), user=require_permission("playbook", "create")):
    return {"success": True, "data": _call_playbook_version(create_version, playbook_id, payload, user)}
@router.get("/playbook-versions/{version_id}")
async def get_playbook_version(version_id: str, user=require_permission("playbook", "view")):
    return {"success": True, "data": _call_playbook_version(get_version, version_id, user)}
@router.put("/playbook-versions/{version_id}")
async def update_playbook_version(version_id: str, payload: dict = Body(...), user=require_permission("playbook", "edit_draft")):
    return {"success": True, "data": _call_playbook_version(update_version, version_id, payload, user)}
@router.get("/playbooks/{execution_id}/approvals")
async def get_playbook_execution_approvals(execution_id: str, user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='view')
    return {"success": True, "data": _call_playbook_approval(list_execution_approvals, execution_id, user)}
async def _decide_playbook_execution_approval(execution_id: str, approval_id: str, decision: str, payload: dict, user: dict):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='approve')
        if decision == 'APPROVED':
            snap = conn.execute("SELECT v.created_by FROM playbook_executions e LEFT JOIN playbook_versions v ON v.id = e.playbook_version_id WHERE e.id = ?", (execution_id,)).fetchone()
            ck = str(snap['created_by'] or '').strip() if snap else ''
            creator = (conn.execute('SELECT id, username FROM users WHERE id = ?', (ck,)).fetchone() or conn.execute('SELECT id, username FROM users WHERE username = ?', (ck,)).fetchone()) if ck else None
            _require_http(bool(creator), 409, {'code': 'EXECUTION_OPERATOR_UNAVAILABLE', 'message': 'Original execution operator is unavailable'})
            cur_id, cur_name = str(user.get('id') or user.get('user_id') or ''), str(user.get('username') or '')
            _require_http(not ((cur_id and str(creator['id'] or '') == cur_id) or (cur_name and str(creator['username'] or '') == cur_name)), 403, {'code': 'SELF_APPROVAL_FORBIDDEN', 'message': 'The execution requester cannot approve their own Playbook'})
    result = _call_playbook_approval(decide_execution_approval, execution_id, approval_id, decision, {**user, 'id': user.get('id') or user.get('user_id')}, str(payload.get('reason') or ''))
    execution = result.get('execution') or {}
    exec_status, exec_started, exec_err = execution.get('status'), False, None
    if result.get('should_start'):
        try:
            exec_status, exec_started = _resume_approved_execution(execution).get('status') or exec_status, True
        except HTTPException as exc:
            exec_status, exec_err = 'failed', exc.detail
    approval = result.get('approval') or {}
    st_low = str(approval.get('status') or decision).lower()
    log_audit_event(event_type='PLAYBOOK_EXECUTION_APPROVAL', category='automation', severity='high', status=st_low, summary=f'Playbook execution approval {st_low}', actor_id=user.get('id') or user.get('user_id'), actor_username=user.get('username'), actor_role=user.get('role'), target_type='playbook_execution', target_id=execution_id, execution_id=execution_id, details={'approval_id': approval_id, 'step_path': approval.get('step_path'), 'status': approval.get('status'), 'execution_status': exec_status, 'execution_started': exec_started, 'execution_start_error': exec_err})
    return {'approval': approval, 'execution_id': execution_id, 'execution_status': exec_status, 'execution_started': exec_started, 'execution_start_error': exec_err}
@router.post("/playbooks/{execution_id}/approvals/{approval_id}/approve")
async def approve_playbook_execution_approval(execution_id: str, approval_id: str, payload: dict = Body(default={}), user=require_permission("playbook", "approve")):
    return {"success": True, "data": await _decide_playbook_execution_approval(execution_id, approval_id, 'APPROVED', payload, user)}
@router.post("/playbooks/{execution_id}/approvals/{approval_id}/reject")
async def reject_playbook_execution_approval(execution_id: str, approval_id: str, payload: dict = Body(default={}), user=require_permission("playbook", "approve")):
    return {"success": True, "data": await _decide_playbook_execution_approval(execution_id, approval_id, 'REJECTED', payload, user)}
@router.post("/playbook-versions/{version_id}/validate")
async def validate_playbook_version(version_id: str, user=require_permission("playbook", "test")):
    return {"success": True, "data": _call_playbook_version(validate_version, version_id, user)}
@router.post("/playbook-versions/{version_id}/submit")
async def submit_playbook_version(version_id: str, user=require_permission("playbook", "submit")):
    return {"success": True, "data": _call_playbook_version(submit_version, version_id, user)}
@router.post("/playbook-versions/{version_id}/approve")
async def approve_playbook_version(version_id: str, user=require_permission("playbook", "approve")):
    return {"success": True, "data": _call_playbook_version(approve_version, version_id, user)}
@router.post("/playbook-versions/{version_id}/publish")
async def publish_playbook_version(version_id: str, user=require_permission("playbook", "publish")):
    return {"success": True, "data": _call_playbook_version(publish_version, version_id, user)}
@router.post("/playbooks/{playbook_id}/rollback")
async def rollback_playbook_version(playbook_id: str, payload: dict = Body(...), user=require_permission("playbook", "rollback")):
    _require_http(bool(version_id := str(payload.get("version_id") or "").strip()), 400, {"code": "INVALID_ROLLBACK_REQUEST", "message": "version_id is required"})
    return {"success": True, "data": _call_playbook_version(rollback_version, playbook_id, version_id, user)}
@router.get("/playbooks/{playbook_id}")
async def get_playbook(playbook_id: str, request: Request, user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, playbook_id, user, action='view')
        row = conn.execute('SELECT * FROM playbook_executions WHERE id = ?', (playbook_id,)).fetchone()
    _require_http(bool(row), 404, "Playbook execution not found")
    _audit_playbook_output_read(request, user, execution_id=playbook_id, source='execution_record')
    result = dict(row)
    if 'results_encrypted' in result:
        result['results_json'] = json.dumps(_load_output_or_http(result.pop('results_encrypted'), result.get('results_json')), ensure_ascii=False)
    return result
@router.delete("/playbooks/{execution_id}")
async def delete_execution(execution_id: str, user=require_role("Administrator")):
    with _db() as conn:
        _require_http(bool(conn.execute('SELECT id FROM playbook_executions WHERE id = ?', (execution_id,)).fetchone()), 404, "Execution not found")
        conn.execute('DELETE FROM execution_device_results WHERE execution_id = ?', (execution_id,))
        conn.execute('DELETE FROM playbook_executions WHERE id = ?', (execution_id,))
        conn.commit()
    invalidate_read_cache('playbooks')
    return {"ok": True}
@router.get("/playbooks/{execution_id}/summary")
async def get_execution_summary(execution_id: str, user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='view')
        row = conn.execute("SELECT id, scenario_name, platform, device_ids, status, dry_run, author, playbook_version_id, total_devices, success_count, failed_count, partial_count, created_at, updated_at FROM playbook_executions WHERE id = ?", (execution_id,)).fetchone()
        _require_http(bool(row), 404, "Execution not found")
        d = dict(row)
        if not d.get('total_devices'):
            d['total_devices'] = len(_safe_json(d.get('device_ids', '[]'), []))
        if not d.get('success_count') and not d.get('failed_count'):
            try:
                counts = conn.execute("SELECT SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) as sc, SUM(CASE WHEN status IN ('failed','error') THEN 1 ELSE 0 END) as fc FROM execution_device_results WHERE execution_id = ?", (execution_id,)).fetchone()
                if counts and (counts['sc'] or counts['fc']):
                    d['success_count'], d['failed_count'] = counts['sc'] or 0, counts['fc'] or 0
            except Exception:
                pass
        if not d.get('success_count') and not d.get('failed_count'):
            try:
                rj = conn.execute("SELECT results_json, results_encrypted FROM playbook_executions WHERE id = ?", (execution_id,)).fetchone()
                if rj and (rj['results_json'] or rj['results_encrypted']):
                    statuses = [v.get('status', 'success') if isinstance(v, dict) else 'success' for v in _load_output_or_http(rj['results_encrypted'], rj['results_json']).values()]
                    d['success_count'] = sum(st == 'success' for st in statuses)
                    d['failed_count'] = sum(st in ('failed', 'error', 'blocked') for st in statuses)
                    d['partial_count'] = len(statuses) - d['success_count'] - d['failed_count']
            except Exception:
                pass
    try:
        d['duration_ms'] = int((datetime.fromisoformat(d['updated_at']) - datetime.fromisoformat(d['created_at'])).total_seconds() * 1000)
    except Exception:
        d['duration_ms'] = 0
    return d
@router.get("/playbooks/{execution_id}/full")
async def get_execution_full(execution_id: str, request: Request, user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='view')
        row = conn.execute("SELECT id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, phases_encrypted, playbook_version_id, total_devices, success_count, failed_count, partial_count, created_at, updated_at FROM playbook_executions WHERE id = ?", (execution_id,)).fetchone()
    _require_http(bool(row), 404, "Execution not found")
    d = dict(row)
    for field in ('device_ids', 'variables'):
        if d.get(field):
            d[field] = _safe_json(d[field], d[field])
    d['phases'] = _load_output_or_http(d.pop('phases_encrypted', None), d.get('phases_json'))
    _audit_playbook_output_read(request, user, execution_id=execution_id, source='full_execution')
    return d
@router.get("/playbooks/{execution_id}/devices")
async def get_execution_devices(execution_id: str, status: str = Query('all'), page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), search: str = Query(''), user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='view')
        offset = (page - 1) * page_size
        if conn.execute("SELECT COUNT(*) FROM execution_device_results WHERE execution_id = ?", (execution_id,)).fetchone()[0] > 0:
            clauses, params = ["execution_id = ?"], [execution_id]
            if status != 'all':
                clauses.append("status = ?")
                params.append(status)
            if search:
                clauses.append("(hostname LIKE ? OR ip_address LIKE ?)")
                params.extend([f"%{search}%", f"%{search}%"])
            where_sql = "WHERE " + " AND ".join(clauses)
            total = conn.execute(f"SELECT COUNT(*) FROM execution_device_results {where_sql}", params).fetchone()[0]
            rows = conn.execute(f"SELECT id, device_id, hostname, ip_address, status, error_message, started_at, completed_at, duration_ms FROM execution_device_results {where_sql} ORDER BY CASE status WHEN 'failed' THEN 0 WHEN 'error' THEN 0 WHEN 'partial_failure' THEN 1 WHEN 'post_check_failed' THEN 1 ELSE 2 END, hostname LIMIT ? OFFSET ?", [*params, page_size, offset]).fetchall()
            return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}
        exec_row = conn.execute("SELECT results_json, results_encrypted, device_ids FROM playbook_executions WHERE id = ?", (execution_id,)).fetchone()
        _require_http(bool(exec_row), 404, "Execution not found")
        try:
            results, dids = _load_output_or_http(exec_row['results_encrypted'], exec_row['results_json']), _safe_json(exec_row['device_ids'] or '[]', [])
        except Exception:
            results, dids = {}, []
        items = []
        for did in dids:
            r, dev = results.get(did, {}), conn.execute("SELECT hostname, ip_address FROM devices WHERE id = ?", (did,)).fetchone()
            items.append({"device_id": did, "hostname": dev['hostname'] if dev else did, "ip_address": dev['ip_address'] if dev else '', "status": r.get('status', 'success'), "error_message": r.get('error', ''), "started_at": None, "completed_at": None, "duration_ms": 0})
    if status != 'all':
        items = [i for i in items if i['status'] == status]
    if search:
        sq = search.lower()
        items = [i for i in items if sq in i['hostname'].lower() or sq in i['ip_address'].lower()]
    items.sort(key=lambda x: (0 if x['status'] in ('failed', 'error') else (1 if 'fail' in x['status'] else 2), x['hostname']))
    return {"items": items[offset:offset + page_size], "total": len(items), "page": page, "page_size": page_size}
@router.get("/playbooks/{execution_id}/devices/{device_id}")
async def get_execution_device_detail(execution_id: str, device_id: str, request: Request, user=require_permission("playbook", "view")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='view')
        if row := conn.execute("SELECT * FROM execution_device_results WHERE execution_id = ? AND (device_id = ? OR ip_address = ?)", (execution_id, device_id, device_id)).fetchone():
            res = dict(row)
            if 'phases_encrypted' in res:
                legacy = str(res.get('phases_json') or '').strip()
                if not res.get('phases_encrypted') and legacy and legacy != '{}':
                    ct, ph, exp = _reencrypt_legacy_output_or_http(legacy)
                    conn.execute("UPDATE execution_device_results SET phases_encrypted = ?, phases_json = ?, raw_output_expires_at = ? WHERE id = ? AND (phases_encrypted IS NULL OR phases_encrypted = '') AND phases_json = ?", (ct, ph, exp, res.get('id'), res.get('phases_json')))
                    conn.commit()
                    if refreshed := conn.execute("SELECT * FROM execution_device_results WHERE id = ?", (res.get('id'),)).fetchone():
                        res = dict(refreshed)
                res['phases'] = _load_output_or_http(res.pop('phases_encrypted'), res.get('phases_json'))
            elif res.get('phases_json'):
                res['phases'] = _load_output_or_http(None, res.get('phases_json'))
            _audit_playbook_output_read(request, user, execution_id=execution_id, device_id=device_id, source='device_result')
            return res
        exec_row = conn.execute("SELECT results_json, results_encrypted FROM playbook_executions WHERE id = ?", (execution_id,)).fetchone()
        _require_http(bool(exec_row), 404, "Execution not found")
        device_data = _load_output_or_http(exec_row['results_encrypted'], exec_row['results_json']).get(device_id)
        _require_http(bool(device_data), 404, "Device result not found")
        dev = conn.execute("SELECT hostname, ip_address FROM devices WHERE id = ?", (device_id,)).fetchone()
    _audit_playbook_output_read(request, user, execution_id=execution_id, device_id=device_id, source='legacy_results')
    return {"device_id": device_id, "hostname": dev['hostname'] if dev else device_id, "ip_address": dev['ip_address'] if dev else '', "status": device_data.get('status', 'success'), "error_message": device_data.get('error', ''), "phases_json": json.dumps(device_data.get('phases', {})), "started_at": None, "completed_at": None, "duration_ms": 0}
@router.post("/playbooks/{execution_id}/devices/{device_id}/parse")
async def parse_device_output(execution_id: str, device_id: str, request: Request, payload: dict = Body(...), user=require_permission("playbook", "test")):
    from core.platform_utils import normalize_device_platform
    from core.textfsm import _find_template, _template_platform_candidates, parse_with_textfsm
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='test')
        device_row = conn.execute('SELECT platform, vendor FROM devices WHERE id = ? OR ip_address = ?', (device_id, device_id)).fetchone()
    _require_http(bool(device_row), 404, 'Device not found')
    actual_platform = normalize_device_platform(device_row['vendor'], device_row['platform'] or '')
    req_platform = (payload.get('platform') or '').strip()
    _require_http(not (req_platform and not set(_template_platform_candidates(actual_platform)).intersection(_template_platform_candidates(req_platform))), 400, f"Parser platform '{req_platform}' does not match device platform '{actual_platform}'")
    command, raw_output = (payload.get('command') or '').strip(), payload.get('output')
    if raw_output is None:
        with _db() as conn:
            row = conn.execute("SELECT phases_json, phases_encrypted, hostname FROM execution_device_results WHERE execution_id = ? AND (device_id = ? OR ip_address = ?)", (execution_id, device_id, device_id)).fetchone()
        _require_http(bool(row), 404, "Device result not found")
        try:
            phases = _load_output_or_http(row['phases_encrypted'], row['phases_json'])
            raw_output = phases.get('execute', {}).get('output', '')
            if not command and (cmds := phases.get('execute', {}).get('commands', [])):
                command = cmds[0]
        except Exception:
            raw_output = ''
        _audit_playbook_output_read(request, user, execution_id=execution_id, device_id=device_id, source='parse_from_device_result')
    if not raw_output:
        return {'success': False, 'message': '没有可解析的输出内容', 'data': None}
    if not actual_platform or not command:
        return {'success': False, 'message': '需要提供 platform 和 command 参数', 'data': None}
    if not _find_template(actual_platform, command):
        return {'success': False, 'message': f'未找到 {actual_platform} / {command} 的解析模板', 'data': None, 'has_template': False}
    if not (records := parse_with_textfsm(actual_platform, command, raw_output)):
        return {'success': True, 'message': '模板匹配为空，请检查输出格式是否与模板一致', 'data': {'records': [], 'count': 0, 'fields': []}, 'has_template': True}
    return {'success': True, 'message': f'解析成功，共 {len(records)} 条记录', 'data': {'records': records, 'count': len(records), 'fields': list(records[0].keys())}, 'has_template': True}
@router.post("/playbooks/preview")
async def preview_playbook(payload: dict = Body(...), user=require_permission("playbook", "test")):
    user = user if isinstance(user, dict) else {"id": "direct-preview", "username": "direct-preview", "role": "Administrator"}
    scenario_id, variables, req_platform = payload.get('scenario_id'), payload.get('variables', {}), payload.get('platform', 'cisco_ios')
    platform = _normalize_playbook_platform(req_platform)
    tenant_id = None if is_global_administrator(user) else tenant_scope_for_user(user)
    try:
        scenarios = _all_scenarios(tenant_id)
    except TypeError:
        scenarios = _all_scenarios()
    scenario = next((s for s in scenarios if s['id'] == scenario_id), None)
    _require_http(bool(scenario), 404, "Scenario not found")
    try:
        phases, resolved = resolve_platform_phases(scenario.get('platform_phases', {}), platform)
    except KeyError:
        raise HTTPException(status_code=400, detail=f"Platform '{platform}' not supported for this scenario")
    _ensure_controlled_phases(phases, user=user, operation='preview')
    return {"platform": resolved, "requested_platform": req_platform, **{p: _render_phase_commands(phases.get(p, []), variables) for p in _PHASE_KEYS}, "action_codes": {p: [str(s.get('action_code')).strip() for s in phases.get(p, []) if isinstance(s, dict) and s.get('action_code')] for p in _PHASE_KEYS}, "registry_actions_enabled": True}
def _normalized_phase_commands(value, variables: dict) -> list[str]:
    _require_http(isinstance(value, list), 409, '工单模板阶段缺少已审批命令列表')
    _require_http(not any(isinstance(item, dict) for item in value), 409, '关联工单不支持未纳入工单命令快照的 Playbook 动作步骤')
    return _render_phase_commands(value, variables)
def _assert_change_order_playbook_scope(conn, *, order_number: str, actor: dict, device_ids: list[str], variables: dict, phases: dict, platform: str, scenario_id: str, selected_version_id: str, execution_id: str, consume: bool) -> dict:
    from api.automation import _normalize_execution_commands, _resolve_change_order_target_ids
    from api.change_orders.helpers import APPROVAL_SNAPSHOT_VERSION, approval_snapshot_hash, assert_change_order_window_open, assert_explicit_execution_profile, assert_order_mfa_valid, resolve_active_order_implementer
    from .engine import PLATFORM_SAVE_COMMANDS
    from .scenarios import resolve_platform_value
    actor_id = str(actor.get('id') or actor.get('user_id') or '')
    actor_row = conn.execute('SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE id = ?', (actor_id,)).fetchone()
    _require_http(bool(actor_row) and str(actor_row['status'] or '').lower() == 'active', 403, 'Playbook 操作人账号已停用或不可用')
    actor, actor_name = {**actor, **dict(actor_row), 'user_id': actor_id}, str(actor_row['username'] or '')
    if database_module._USE_PG:
        conn.execute('SELECT id FROM change_orders WHERE order_number = ? FOR UPDATE', (order_number,))
    row = conn.execute('SELECT id FROM change_orders WHERE order_number = ?', (order_number,)).fetchone()
    _require_http(bool(row), 404, '未找到关联变更工单')
    order = get_change_order(conn, str(row['id']))
    _require_http(bool(order) and str(order.get('status') or '') == 'implementing', 409, '关联变更工单必须处于实施中状态')
    _require_http(str(order.get('order_type') or '') == 'config_change', 409, '关联工单不是配置变更工单')
    _require_http(actor_id == str(resolve_active_order_implementer(conn, order).get('id') or ''), 403, '只有工单指定的实施人可以启动关联 Playbook')
    approver_id = str(order.get('final_approver_id') or order.get('approver_id') or '')
    _require_http(bool(approver_id) and approver_id != actor_id, 403, '关联工单的终审人必须独立于 Playbook 实施人')
    enforce_resource_scope(actor, 'pam', 'intervene', tenant_id=str(order.get('tenant_id') or '').strip() or None)
    assert_explicit_execution_profile(actor, 'command')
    assert_explicit_execution_profile(actor, 'playbook')
    detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
    _require_http(int(detail.get('approval_snapshot_version') or 0) == APPROVAL_SNAPSHOT_VERSION, 409, '关联工单使用旧版审批快照，必须重新审批')
    approved_snapshot = approval_snapshot_hash(order)
    _require_http(str(detail.get('approval_snapshot_hash') or '') == approved_snapshot and str(detail.get('executing_snapshot_hash') or '') == approved_snapshot, 409, '关联工单审批快照缺失或已变化')
    assert_change_order_window_open(order)
    assert_order_mfa_valid(order, actor_id, actor_name)
    _require_http(not (consume and str(detail.get('execution_started_at') or '').strip()), 409, '关联工单的单次执行授权已被消费')
    expected_dids = _resolve_change_order_target_ids(conn, order.get('target_devices') or [])
    _require_http(len(device_ids) == len(set(device_ids)) == len(expected_dids) and set(device_ids) == set(expected_dids), 409, 'Playbook 目标设备与工单审批范围不一致')
    _assert_playbook_device_scope(conn, device_ids, actor)
    target_rows = conn.execute(f"SELECT id, platform, vendor FROM devices WHERE id IN ({','.join('?' for _ in expected_dids)})", tuple(expected_dids)).fetchall()
    _require_http(len(target_rows) == len(expected_dids) and all(_normalize_playbook_platform(r['platform'], r['vendor']) == platform for r in target_rows), 409, '工单目标设备平台与已审批 Playbook 平台不一致')
    template = order.get('command_template') if isinstance(order.get('command_template'), dict) else {}
    tmpl_scenario_id, tmpl_platform = str(template.get('scenario_id') or '').strip(), str(template.get('platform') or '').strip()
    _require_http(not template or (bool(tmpl_scenario_id) and tmpl_scenario_id == str(scenario_id or '').strip()), 409, '工单绑定场景与当前 Playbook 不匹配')
    _require_http(not tmpl_platform or tmpl_platform == platform, 409, '工单绑定平台与当前 Playbook 平台不匹配')
    norm_vars = {str(k): '' if v is None else str(v) for k, v in variables.items()}
    _require_http(not template or norm_vars == (template.get('variables') if isinstance(template.get('variables'), dict) else {}), 409, 'Playbook 参数与工单最终审批的参数不一致')
    preview = template.get('preview') if isinstance(template.get('preview'), dict) else {}
    try:
        playbook_phases, _ = resolve_platform_phases(phases, platform)
    except KeyError as exc:
        raise HTTPException(status_code=409, detail='工单目标平台没有对应的 Playbook 阶段') from exc
    actual_cmds, expected_cmds_map = {}, {}
    for pname in _PHASE_KEYS:
        actual, expected = _normalized_phase_commands(playbook_phases.get(pname, []), norm_vars), _normalize_execution_commands(preview.get(pname) or [])
        _require_http(not template or actual == expected, 409, f'Playbook {pname} 命令与工单审批快照不一致')
        _require_http(bool(template) or pname == 'execute' or not actual, 409, '未绑定场景模板的工单不能授权额外的 Playbook 检查或回退命令')
        actual_cmds[pname], expected_cmds_map[pname] = actual, expected
    expected_commands = _normalize_execution_commands(order.get('commands') or [])
    implicit_save = str(resolve_platform_value(PLATFORM_SAVE_COMMANDS, platform) or '').strip()
    if actual_cmds['execute'] and implicit_save:
        _require_http(not template or expected_commands == expected_cmds_map['execute'], 409, '工单最终命令与已审批模板不一致')
        _require_http(expected_commands == actual_cmds['execute'] + [implicit_save], 409, 'Playbook 将自动执行设备保存命令；工单未明确批准该命令')
    else:
        _require_http(expected_commands == actual_cmds['execute'] and (not template or expected_commands == expected_cmds_map['execute']), 409, 'Playbook 执行命令与工单最终审批命令不一致')
    execution_id = str(uuid.uuid4())
    request_hash = _canonical_sha256({'order_id': str(order.get('id') or ''), 'approval_snapshot_hash': approved_snapshot, 'device_ids': sorted(device_ids), 'variables': norm_vars, 'phases': phases, 'platform': platform, 'scenario_id': str(scenario_id or ''), 'playbook_version_id': selected_version_id, 'actor_id': actor_id})
    if consume:
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        execs = detail.get('playbook_execution_events') if isinstance(detail.get('playbook_execution_events'), list) else []
        execs.append({'execution_id': execution_id, 'request_hash': request_hash, 'status': 'queued', 'actor_id': actor_id, 'actor_username': actor_name, 'created_at': now})
        detail.update({'playbook_execution_events': execs, 'execution_started_at': now, 'execution_started_by': actor_id, 'execution_request_hash': request_hash})
        conn.execute("UPDATE change_orders SET result_detail_json = ?, updated_at = ? WHERE id = ? AND status = 'implementing'", (json.dumps(detail, ensure_ascii=False, sort_keys=True), now, str(order['id'])))
    return {'execution_id': execution_id, 'request_hash': request_hash, 'order_id': str(order.get('id') or ''), 'order_number': str(order.get('order_number') or ''), 'approval_snapshot_hash': approved_snapshot, 'actor_id': actor_id, 'device_ids': expected_dids, 'playbook_version_id': selected_version_id, 'approved_commands': expected_commands, 'phase_commands': actual_cmds, 'implicit_save_command': implicit_save, 'scenario_id': tmpl_scenario_id or str(scenario_id or '')}
@router.post("/playbooks/execute")
async def execute_playbook(request: Request, payload: dict = Body(...), user=require_permission("playbook", "execute")):
    scenario_id = payload.get('scenario_id')
    device_ids, variables, concurrency, dry_run, commit_ttl = _validate_execution_limits(payload.get('device_ids', []), payload.get('variables', {}), payload.get('concurrency', 1), payload.get('dry_run', False), payload.get('commit_confirmed_ttl', 0))
    change_ticket, req_version_id = str(payload.get('change_ticket') or '').strip(), str(payload.get('playbook_version_id') or '').strip()
    author, actor_id, actor_role = user.get('username') or payload.get('author', 'admin'), user.get('id') or user.get('user_id'), user.get('role') or 'Viewer'
    selected_version = _call_playbook_version(get_version, req_version_id, user) if req_version_id else None
    if selected_version:
        version_tenant = str(selected_version.get('tenant_id') or '')
        _require_http(not (TENANT_ISOLATION_ENABLED and not is_global_administrator(user) and version_tenant and version_tenant != str(user.get('tenant_id') or '')), 403, {'code': 'RESOURCE_SCOPE_DENIED', 'message': 'Playbook version is outside the current tenant scope'})
        _require_http(selected_version.get('status') == 'PUBLISHED', 400, {'code': 'PLAYBOOK_VERSION_NOT_PUBLISHED', 'message': 'Only a published Playbook version can be executed'})
        scenario_id = scenario_id or selected_version.get('playbook_id')
    version_def = (selected_version or {}).get('definition') or {}
    req_platform = payload.get('platform') or version_def.get('platform') or 'cisco_ios'
    platform = _normalize_playbook_platform(req_platform)
    tenant_scope, tenant_id = None if is_global_administrator(user) else tenant_scope_for_user(user), tenant_id_for_write(user=user)
    scenario = None if selected_version else next((s for s in _all_scenarios(tenant_scope) if s['id'] == scenario_id), None)
    custom_phases = version_def.get('phases') if selected_version else payload.get('phases')
    _require_http(bool(scenario) or bool(custom_phases), 404, "Scenario not found and no custom phases provided")
    execution_id = str(uuid.uuid4())
    if scenario:
        phases_for_exec = scenario.get('platform_phases', {})
        try:
            resolve_platform_phases(phases_for_exec, platform)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Platform '{platform}' not supported for this scenario")
    else:
        phases_for_exec = custom_phases
    _ensure_controlled_phases(phases_for_exec, user=user, operation='execute')
    approval_steps = extract_approval_steps(phases_for_exec)
    scenario_name = selected_version.get('name') if selected_version else (scenario['name'] if scenario else payload.get('name', 'Custom Playbook'))
    scenario_risk = str((scenario or {}).get('risk') or version_def.get('risk') or 'low').lower()
    with _db() as conn:
        from api.change_orders.helpers import assert_explicit_execution_profile
        assert_explicit_execution_profile(user, 'playbook')
        assert_explicit_execution_profile(user, 'command')
        _assert_playbook_device_scope(conn, device_ids, user)
        resolved_order = binding = None
        if change_ticket:
            binding = _assert_change_order_playbook_scope(conn, order_number=change_ticket, actor=user, device_ids=device_ids, variables=variables, phases=phases_for_exec, platform=platform, scenario_id=scenario_id, selected_version_id=req_version_id, execution_id=execution_id, consume=True)
            resolved_order = {'id': binding['order_id'], 'order_number': binding['order_number']}
        else:
            _require_http(scenario_risk == 'low', 400, '该风险等级的 Playbook 必须填写已审批的变更工单号')
        snap_id, snap_ver, snap_sum = _create_playbook_execution_snapshot(conn, playbook_id=str(scenario_id or 'custom'), tenant_id=tenant_id, name=scenario_name, definition={'scenario_id': scenario_id or 'custom', 'platform': platform, 'requested_platform': req_platform, 'device_ids': device_ids, 'variables': variables, 'phases': phases_for_exec, 'dry_run': dry_run, 'concurrency': concurrency, 'commit_confirmed_ttl': commit_ttl, 'base_playbook_version_id': req_version_id or None, 'change_order_binding': binding}, user=user)
        now_iso = datetime.now().isoformat()
        conn.execute("INSERT INTO playbook_executions (id, scenario_id, scenario_name, platform, device_ids, variables, status, dry_run, author, concurrency, phases_json, playbook_version_id, tenant_id, commit_confirmed_ttl, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (execution_id, scenario_id or 'custom', scenario_name, platform, json.dumps(device_ids), json.dumps(variables), 'awaiting_approval' if approval_steps else 'pending', int(dry_run), author, concurrency, json.dumps(phases_for_exec), snap_id, tenant_id, commit_ttl, now_iso, now_iso))
        approvals = create_execution_approvals(conn, execution_id, phases_for_exec, {**user, 'id': actor_id, 'tenant_id': tenant_id or ''}) if approval_steps else []
        conn.commit()
    invalidate_read_cache('playbooks')
    start_error = None
    if not approvals:
        try:
            _launch_playbook_task(*_prepare_playbook_execution_for_run(execution_id))
        except HTTPException as exc:
            start_error = exc.detail
    log_audit_event(
        event_type='PLAYBOOK_EXECUTION', category='automation', severity='high' if not dry_run else 'medium',
        status='awaiting_approval' if approvals else ('denied' if start_error else 'pending'),
        summary=f"Queued playbook {scenario_name} for approval" if approvals else (f"Blocked playbook {scenario_name} before execution" if start_error else f"Started playbook {scenario_name} for {len(device_ids)} device(s)"),
        actor_id=str(actor_id) if actor_id is not None else None, actor_username=author, actor_role=actor_role,
        source_ip=request.client.host if request.client else None, target_type='playbook', target_id=execution_id,
        target_name=scenario_name, execution_id=execution_id,
        details={'scenario_id': scenario_id or 'custom', 'platform': platform, 'device_count': len(device_ids), 'dry_run': dry_run, 'concurrency': concurrency, 'change_order_number': (resolved_order or {}).get('order_number'), 'change_order_auto_matched': False, 'base_playbook_version_id': req_version_id or None, 'playbook_version_id': snap_id, 'playbook_version_number': snap_ver, 'playbook_version_checksum': snap_sum, 'approval_count': len(approvals), 'execution_start_error': start_error},
    )
    return {"execution_id": execution_id, "status": "awaiting_approval" if approvals else ('failed' if start_error else 'pending'), "approval_ids": [a['id'] for a in approvals], "playbook_version_id": snap_id, "playbook_version_number": snap_ver, "playbook_version_checksum": snap_sum, "change_order_number": (resolved_order or {}).get('order_number'), "change_order_auto_matched": False, "execution_start_error": start_error}
def _authorize_ws_execution(token: str, execution_id: str, *, initial: bool) -> str | None:
    from api.users import validate_session_token
    from core.rbac import is_business_profile_user
    if not token:
        return "Missing authentication token"
    if not (ws_user := validate_session_token(token)):
        return "Invalid or expired session" if initial else "Session expired or revoked"
    if initial and is_business_profile_user(ws_user):
        return "Execution access denied"
    with _db() as conn:
        try:
            _assert_execution_scope(conn, execution_id, ws_user, action='view')
        except HTTPException:
            return "Execution access denied" if initial else "Execution access revoked"
    return None
@router.websocket("/ws/playbook/{execution_id}")
async def playbook_ws(websocket: WebSocket, execution_id: str):
    try:
        enforce_license_for_websocket("/api/ws/playbook/{execution_id}")
    except HTTPException as exc:
        code = str(exc.detail.get("code") or "LICENSE_DENIED") if isinstance(exc.detail, dict) else str(exc.detail or "LICENSE_DENIED")
        reason = code.encode("utf-8")[:120].decode("utf-8", errors="ignore")
        await websocket.close(code=4403 if exc.status_code == 403 else 1011, reason=reason)
        return
    from core.app_bootstrap import register_active_websocket, unregister_active_websocket
    token = websocket.query_params.get('token', '')
    if reason := _authorize_ws_execution(token, execution_id, initial=True):
        await websocket.close(code=1008, reason=reason)
        return
    register_active_websocket(websocket, ("automation",), asyncio.get_running_loop())
    try:
        await ws_manager.connect(execution_id, websocket)
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=20)
            except asyncio.TimeoutError:
                data = None
            if reason := _authorize_ws_execution(token, execution_id, initial=False):
                await websocket.close(code=1008, reason=reason)
                break
            if data == 'ping':
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        unregister_active_websocket(websocket)
        ws_manager.disconnect(execution_id, websocket)
@router.post("/playbooks/executions/{execution_id}/confirm-commit")
async def confirm_commit(execution_id: str, user=require_permission("playbook", "execute")):
    with _db() as conn:
        _assert_execution_scope(conn, execution_id, user, action='execute')
    if task := _pending_rollbacks.pop(execution_id, None):
        task.cancel()
        logger.info(f"Commit confirmed for execution {execution_id}, auto-rollback cancelled")
        return {"status": "confirmed", "execution_id": execution_id, "message": "Commit confirmed. Auto-rollback cancelled."}
    return {"status": "no_pending", "execution_id": execution_id, "message": "No pending commit confirmation found (already confirmed or timed out)."}
