# -*- coding: utf-8 -*-
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import uuid
from database import get_db_connection
from services.playbook_output_service import cleanup_expired_playbook_outputs, protect_output
from services.vault_service import resolve_device_credentials
from .builtin_scenarios import PLATFORM_SAVE_COMMANDS, PLATFORM_SHOW_RUNNING
from .manager import ws_manager
from .scenarios import ( _render_phase_commands, _render_template, resolve_platform_phases, resolve_platform_value, select_controlled_steps, )
logger = logging.getLogger("api.playbooks.engine")
_device_locks: dict[str, asyncio.Lock] = {}
_pending_rollbacks: dict[str, asyncio.Task] = {}
_SHOW_PREFIXES = ('show ', 'display ', 'ping ', 'traceroute ', 'tracert ', 'dir ', 'more ', 'terminal ', 'debug ', 'undebug ')
_BLOCKED_NOTIFY_TOKENS = ("password", "passwd", "secret", "token", "private", "credential", "community", "api_key")
def _get_device_lock(device_id: str) -> asyncio.Lock:
    if device_id not in _device_locks:
        _device_locks[device_id] = asyncio.Lock()
    return _device_locks[device_id]
def _append_change_order_execution_fact(binding: dict | None, event: dict) -> None:
    if not isinstance(binding, dict) or not binding.get('order_id'):
        return
    from services.change_order_service import get_change_order
    import database as database_module
    conn = get_db_connection()
    try:
        order_id = str(binding.get('order_id') or '')
        if database_module._USE_PG:
            conn.execute('SELECT id FROM change_orders WHERE id = ? FOR UPDATE', (order_id,))
        order = get_change_order(conn, order_id)
        if not order:
            logger.error('Bound change order disappeared before execution event recording')
            return
        detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
        key = 'playbook_execution_events' if event.get('kind') != 'rollback' else 'rollback_events'
        records = detail.get(key) if isinstance(detail.get(key), list) else []
        records.append({ 'execution_id': str(binding.get('execution_id') or ''), 'request_hash': str(binding.get('request_hash') or ''), 'actor_id': str(binding.get('actor_id') or ''), 'actor_username': str(binding.get('actor_username') or ''), **event, 'created_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(), })
        detail[key] = records
        conn.execute( 'UPDATE change_orders SET result_detail_json = ?, updated_at = ? WHERE id = ?', (json.dumps(detail, ensure_ascii=False, sort_keys=True), datetime.now(timezone.utc).isoformat(), order_id), )
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception('Failed to append Playbook execution fact to a change order')
    finally:
        conn.close()
def _record_rollback_fact(binding: dict | None, device_id: str, reason: str, rollback_result: dict | None) -> None:
    ok = bool((rollback_result or {}).get('success'))
    _append_change_order_execution_fact(binding, { 'kind': 'rollback', 'status': 'completed' if ok else 'failed', 'device_id': device_id, 'reason': reason, 'success': ok, })
def _validate_change_order_execution_binding( conn, *, binding: dict, execution_id: str, device_ids: list[str], phases: dict, variables: dict, platform: str, actor: dict, ) -> None:
    from fastapi import HTTPException
    from api.automation import _normalize_execution_commands, _resolve_change_order_target_ids
    from api.change_orders.helpers import ( APPROVAL_SNAPSHOT_VERSION, approval_snapshot_hash, assert_change_order_window_open, assert_explicit_execution_profile, assert_order_mfa_valid, resolve_active_order_implementer, )
    from core.rbac import authorize_resource, enforce_resource_scope
    from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_scope_for_user
    from services.change_order_service import get_change_order
    from .scenarios import _normalize_playbook_platform
    actor_id = str(actor.get('id') or actor.get('user_id') or '')
    if actor_id != str(binding.get('actor_id') or '') or str(binding.get('execution_id') or '') != execution_id:
        raise HTTPException(status_code=403, detail='Playbook 实施人身份与工单执行授权不一致')
    actor_row = conn.execute('SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE id = ?', (actor_id,)).fetchone()
    if not actor_row or str(actor_row['status'] or '').lower() != 'active':
        raise HTTPException(status_code=403, detail='Playbook 实施人账号已停用或不可用')
    actor = {**actor, **dict(actor_row), 'user_id': actor_id}
    order = get_change_order(conn, str(binding.get('order_id') or ''))
    if not order or str(order.get('order_number') or '') != str(binding.get('order_number') or ''):
        raise HTTPException(status_code=409, detail='关联变更工单不存在或编号不匹配')
    if str(order.get('status') or '') != 'implementing':
        raise HTTPException(status_code=409, detail='关联变更工单已离开实施中状态')
    if str(resolve_active_order_implementer(conn, order).get('id') or '') != actor_id:
        raise HTTPException(status_code=403, detail='Playbook 操作人已不再是工单指定实施人')
    approver_id = str(order.get('final_approver_id') or order.get('approver_id') or '')
    if not approver_id or approver_id == actor_id:
        raise HTTPException(status_code=403, detail='终审人不能执行关联 Playbook')
    tenant_id = str(order.get('tenant_id') or '').strip()
    if TENANT_ISOLATION_ENABLED and tenant_scope_for_user(actor) != tenant_id:
        raise HTTPException(status_code=403, detail='Playbook 实施人不在工单租户范围内')
    enforce_resource_scope(actor, 'pam', 'intervene', tenant_id=tenant_id or None)
    assert_explicit_execution_profile(actor, 'command')
    assert_explicit_execution_profile(actor, 'playbook')
    detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
    if int(detail.get('approval_snapshot_version') or 0) != APPROVAL_SNAPSHOT_VERSION:
        raise HTTPException(status_code=409, detail='关联工单使用旧版审批快照')
    current_snapshot = approval_snapshot_hash(order)
    if any(str(v or '') != current_snapshot for v in (binding.get('approval_snapshot_hash'), detail.get('approval_snapshot_hash'), detail.get('executing_snapshot_hash'))):
        raise HTTPException(status_code=409, detail='关联工单审批快照已变化')
    if ( not str(detail.get('execution_started_at') or '').strip() or str(detail.get('execution_started_by') or '') != actor_id or str(detail.get('execution_request_hash') or '') != str(binding.get('request_hash') or '') ):
        raise HTTPException(status_code=409, detail='关联工单的单次授权未消费或属于其他执行')
    assert_change_order_window_open(order)
    assert_order_mfa_valid(order, actor_id, str(actor_row['username'] or ''))
    expected_device_ids = _resolve_change_order_target_ids(conn, order.get('target_devices') or [])
    if ( set(device_ids) != set(expected_device_ids) or len(device_ids) != len(expected_device_ids) or set(device_ids) != set(binding.get('device_ids') or []) or len(device_ids) != len(set(device_ids)) ):
        raise HTTPException(status_code=409, detail='Playbook 目标设备与工单审批范围不一致')
    normalized_variables = {str(k): '' if v is None else str(v) for k, v in variables.items()}
    expected_hash = hashlib.sha256(json.dumps({
        'order_id': str(order.get('id') or ''), 'approval_snapshot_hash': current_snapshot,
        'device_ids': sorted(device_ids), 'variables': normalized_variables, 'phases': phases,
        'platform': platform, 'scenario_id': str(binding.get('scenario_id') or ''),
        'playbook_version_id': str(binding.get('playbook_version_id') or ''), 'actor_id': actor_id,
    }, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    if expected_hash != str(binding.get('request_hash') or ''):
        raise HTTPException(status_code=409, detail='Playbook 请求内容与单次工单授权不一致')
    if not authorize_resource(actor, 'playbook', 'execute', tenant_id=tenant_id or None):
        raise HTTPException(status_code=403, detail='Playbook 执行权限已撤销')
    placeholders = ','.join('?' for _ in device_ids)
    devices = conn.execute(f'SELECT id, tenant_id, site_id, site, device_group_id, platform, vendor FROM devices WHERE id IN ({placeholders})', tuple(device_ids)).fetchall()
    if len(devices) != len(device_ids):
        raise HTTPException(status_code=409, detail='Playbook 目标设备已不存在')
    normalized_platform = _normalize_playbook_platform(platform)
    for device in devices:
        if _normalize_playbook_platform(device['platform'], device['vendor']) != normalized_platform:
            raise HTTPException(status_code=409, detail='Playbook 目标设备平台已变化')
        device_scope = {'tenant_id': str(device['tenant_id'] or ''), 'site_id': device['site_id'] or device['site'] or None, 'device_group_id': device['device_group_id'] or None}
        for resource in ('command', 'playbook'):
            if not authorize_resource(actor, resource, 'execute', **device_scope):
                raise HTTPException(status_code=403, detail='Playbook 设备执行权限已撤销')
    try:
        selected_phases, _ = resolve_platform_phases(phases, platform)
    except KeyError as exc:
        raise HTTPException(status_code=409, detail='工单平台对应的 Playbook 阶段不可用') from exc
    recalculated: dict[str, list] = {}
    for phase_name in ('pre_check', 'execute', 'post_check', 'rollback'):
        phase_steps = selected_phases.get(phase_name, [])
        if not isinstance(phase_steps, list):
            raise HTTPException(status_code=409, detail='关联工单 Playbook 阶段格式无效')
        if any(isinstance(item, dict) for item in phase_steps):
            raise HTTPException(status_code=409, detail='关联工单 Playbook 含未授权动作步骤')
        recalculated[phase_name] = _render_phase_commands(phase_steps, normalized_variables)
    if recalculated != binding.get('phase_commands'):
        raise HTTPException(status_code=409, detail='Playbook 命令阶段与工单单次授权不一致')
    approved_commands = _normalize_execution_commands(order.get('commands') or [])
    if approved_commands != binding.get('approved_commands'):
        raise HTTPException(status_code=409, detail='工单命令范围与 Playbook 授权不一致')
    save_command = str(resolve_platform_value(PLATFORM_SAVE_COMMANDS, platform) or '').strip()
    if save_command != str(binding.get('implicit_save_command') or ''):
        raise HTTPException(status_code=409, detail='Playbook 自动保存命令已变化')
    exec_commands = recalculated['execute']
    if exec_commands and save_command:
        if approved_commands != exec_commands + [save_command]:
            raise HTTPException(status_code=409, detail='Playbook 自动保存命令不在最终审批范围内')
    elif approved_commands != exec_commands:
        raise HTTPException(status_code=409, detail='Playbook 执行命令不在最终审批范围内')
def _redact_execution_value(value):
    from services.platform_registry_service import redact_raw_output
    if isinstance(value, dict):
        return {k: _redact_execution_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_execution_value(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_redact_execution_value(v) for v in value)
    return redact_raw_output(value) if isinstance(value, str) else value
def _phase_action_steps(phase_templates) -> list[dict]:
    if not isinstance(phase_templates, list):
        return []
    actions: list[dict] = []
    for step in phase_templates:
        if not isinstance(step, dict):
            continue
        action_code = str(step.get("action_code") or "").strip()
        if not action_code:
            continue
        repeat = step.get("repeat", 1)
        repeat = 1 if (isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 1) else min(repeat, 10)
        action = {"action_code": action_code, "parameters": step.get("parameters") or {}}
        actions.extend(dict(action) for _ in range(repeat))
    return actions
def _phase_notification_steps(phase_templates) -> list[dict]:
    if not isinstance(phase_templates, list):
        return []
    return [ {"title": str(s.get("title", "")).strip(), "message": str(s.get("message", "")).strip(), "severity": str(s.get("severity", "info")).strip().lower()} for s in phase_templates if isinstance(s, dict) and str(s.get("type") or "").strip() == "notification" ]
def _safe_notification_variables(variables: dict | None) -> dict:
    return { str(k): v for k, v in (variables or {}).items() if not any(tok in str(k).lower() for tok in _BLOCKED_NOTIFY_TOKENS) and isinstance(v, (str, int, float, bool)) and len(str(v)) <= 256 }
def _attach_notification_result(base_result: dict | None, notification_result: dict | None) -> dict:
    result = dict(base_result or {"success": True, "commands": [], "output": ""})
    if notification_result:
        result["notifications"] = notification_result.get("notifications", [])
        result["notification_success"] = bool(notification_result.get("notification_success", True))
    return result
async def _execute_notification_steps( execution_id: str, device: dict, notification_steps: list[dict], *, variables: dict, dry_run: bool, actor: dict | None ) -> dict:
    if not notification_steps:
        return {"notifications": [], "notification_success": True}
    tenant_id = str((actor or {}).get("tenant_id") or device.get("tenant_id") or "").strip()
    safe_vars = _safe_notification_variables(variables)
    items: list[dict] = []
    for step in notification_steps:
        title = _render_template(step.get("title", ""), safe_vars).strip()
        message = _render_template(step.get("message", ""), safe_vars).strip()
        severity = str(step.get("severity") or "info").strip().lower()
        item: dict = {"title": title[:120], "severity": severity, "success": False}
        if not tenant_id:
            item["error_code"] = "NOTIFICATION_TENANT_REQUIRED"
        elif dry_run:
            item.update({"success": True, "status": "dry_run_skipped", "delivered": 0})
        else:
            try:
                from services.notification_service import dispatch_to_tenant_users
                dispatch_result = await asyncio.to_thread( dispatch_to_tenant_users, { "title": title, "object_name": device.get("hostname") or device.get("id") or "device", "ip_address": device.get("ip_address") or "", "status": "active", "severity": severity, "message": message, }, tenant_id, )
                failed = [str(r.get("platform") or "unknown") for r in dispatch_result if not r.get("success")]
                item.update({ "success": not failed, "status": "delivered" if dispatch_result else "no_configured_channels", "delivered": sum(1 for r in dispatch_result if r.get("success")), })
                if failed:
                    item["failed_channels"] = failed
            except Exception:
                item["error_code"] = "NOTIFICATION_DISPATCH_FAILED"
        items.append(item)
        try:
            from services.audit_service import log_audit_event
            log_audit_event(
                event_type="PLAYBOOK_NOTIFICATION", category="automation",
                severity=severity if severity in {"critical", "major", "warning", "info", "low"} else "info",
                status="success" if item.get("success") else "failed",
                summary="Playbook notification step processed",
                actor_id=(actor or {}).get("id"), actor_username=(actor or {}).get("username"), actor_role=(actor or {}).get("role"),
                target_type="playbook_execution", target_id=execution_id, device_id=device.get("id"), execution_id=execution_id,
                details={"tenant_id": tenant_id, "title": title[:120], "status": item.get("status"), "error_code": item.get("error_code"), "failed_channels": item.get("failed_channels", [])},
            )
        except Exception:
            logger.warning("[Playbook] Failed to audit notification step", exc_info=True)
    await ws_manager.emit(execution_id, {"type": "notifications", "device_id": device.get("id"), "notifications": items, "dry_run": dry_run})
    return {"notifications": items, "notification_success": all(item.get("success") for item in items)}
def _bind_legacy_phase_commands(device: dict, phases: dict) -> tuple[dict, list[str]]:
    if not device.get('platform_profile_id'):
        return phases, []
    from services.platform_registry_service import resolve_device_action_code
    bound_phases, rejected = {}, []
    for phase, steps in (phases or {}).items():
        if not isinstance(steps, list):
            bound_phases[phase] = steps
            continue
        converted = []
        for step in steps:
            if isinstance(step, dict) and (step.get('action_code') or str(step.get('type') or '').strip() in {'branch', 'notification', 'approval'}):
                converted.append(step)
            elif isinstance(step, str) and (action_code := resolve_device_action_code(str(device.get('id') or ''), step)):
                converted.append({'action_code': action_code, 'parameters': {}})
            else:
                rejected.append(f'{phase}:{step}')
        bound_phases[phase] = converted
    return bound_phases, rejected
async def _execute_registry_actions(execution_id: str, device: dict, action_steps: list[dict], *, dry_run: bool, actor: dict | None) -> dict:
    from services.platform_registry_service import execute_platform_action, preview_platform_action
    user = actor or {"id": "system-playbook", "username": "system-playbook", "role": "Administrator", "tenant_id": device.get("tenant_id") or ""}
    items, all_ok = [], True
    for step in action_steps:
        action_code = step["action_code"]
        try:
            if action_code == "get_transceivers":
                if dry_run:
                    result = {"success": True, "command": None, "source": "snmp", "parse_status": "preview", "records": []}
                else:
                    from services.operational_data_service import collect_operational_data
                    op = await asyncio.to_thread(collect_operational_data, device, categories=["transceiver"], auth_role="normal", policy_override_categories={"transceiver"})
                    cat = next((c for c in op.get("categories", []) if c.get("key") == "transceiver"), {})
                    result = { "success": bool(cat.get("success")), "command": None, "source": cat.get("source") or "snmp", "adapter": cat.get("adapter") or {}, "parse_status": cat.get("parse_status"), "records": cat.get("records") or [], "error_code": cat.get("error_code"), "error": cat.get("error"), }
            else:
                result = await asyncio.to_thread( preview_platform_action if dry_run else execute_platform_action, str(device["id"]), action_code, user=user, parameters=step.get("parameters") or {}, )
            records = result.get("records") or []
            item = { "action_code": action_code, "success": bool(result.get("success")), **{k: result.get(k) for k in ("command", "source", "adapter", "parse_status", "command_checksum", "resolved_command_checksum", "platform_release_id", "release_checksum", "error_code", "error")}, "records": records, "count": len(records), }
        except Exception as exc:
            item = {"action_code": action_code, "success": False, "error_code": getattr(exc, "code", "ACTION_FAILED"), "error": str(exc)}
        all_ok = all_ok and item["success"]
        items.append(item)
    await ws_manager.emit(execution_id, {"type": "platform_actions", "device_id": device.get("id"), "actions": items, "dry_run": dry_run})
    return {"success": all_ok, "actions": items, "commands": [i["command"] for i in items if i.get("command")], "output": json.dumps(items, ensure_ascii=False)}
def _merge_phase_results(command_result: dict | None, action_result: dict | None) -> dict:
    if command_result is None:
        return action_result or {"success": True, "commands": [], "output": ""}
    if action_result is None:
        return command_result
    return { "success": bool(command_result.get("success", False) and action_result.get("success", False)), "commands": (command_result.get("commands") or []) + (action_result.get("commands") or []), "actions": action_result.get("actions") or [], "output": "\n\n".join(item for item in (command_result.get("output"), action_result.get("output")) if item), }
def _save_snapshot(hostname: str, config_text: str) -> None:
    snap_dir = os.path.join(os.path.dirname(__file__), '..', '..', 'backup', 'snapshots')
    os.makedirs(snap_dir, exist_ok=True)
    filename = os.path.join(snap_dir, f"{hostname}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_change.txt")
    try:
        with open(filename, 'w', encoding='utf-8') as f:
            f.write(config_text)
        logger.info(f"Pre-change snapshot saved: {filename}")
    except Exception as e:
        logger.warning(f"Failed to save snapshot for {hostname}: {e}")
async def _save_device_result_to_db(execution_id: str, device_id: str, device: dict, device_result: dict, started_at_iso: str) -> None:
    completed_at_iso = datetime.now().isoformat()
    try:
        duration_ms = int((datetime.fromisoformat(completed_at_iso) - datetime.fromisoformat(started_at_iso)).total_seconds() * 1000)
    except Exception:
        duration_ms = 0
    try:
        conn = get_db_connection()
        phases_encrypted, phases_json, raw_output_expires_at, _ = protect_output(device_result.get('phases', {}))
        cleanup_expired_playbook_outputs(conn)
        conn.execute(
            '''INSERT INTO execution_device_results (id, execution_id, device_id, hostname, ip_address, status, error_message, phases_json, phases_encrypted, raw_output_expires_at, started_at, completed_at, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET execution_id=excluded.execution_id, device_id=excluded.device_id, hostname=excluded.hostname, ip_address=excluded.ip_address, status=excluded.status, error_message=excluded.error_message, phases_json=excluded.phases_json, phases_encrypted=excluded.phases_encrypted, raw_output_expires_at=excluded.raw_output_expires_at, started_at=excluded.started_at, completed_at=excluded.completed_at, duration_ms=excluded.duration_ms''',
            ( str(uuid.uuid4()), execution_id, device_id, device.get('hostname') or device_id, device.get('ip_address') or device.get('ip') or '', device_result.get('status', 'success'), _redact_execution_value(device_result.get('error', '')), phases_json, phases_encrypted, raw_output_expires_at, started_at_iso, completed_at_iso, duration_ms, ),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning(f"[DB] Failed to save device result for {device_id}: {e}")
async def _run_phase_bundle( execution_id: str, service, device: dict, phase_name: str, raw_steps, variables: dict, *, dry_run: bool, actor: dict | None, is_config: bool | None = False, start_event_type: str = "phase_start", done_event_type: str = "phase_done", include_dry_run_flag: bool = False, include_hostname: bool = False, ) -> tuple[dict | None, list]:
    steps = select_controlled_steps(raw_steps, variables=variables, device=device)
    cmds = _render_phase_commands(steps, variables)
    actions = _phase_action_steps(steps)
    notifications = _phase_notification_steps(steps)
    if not cmds and not actions and not notifications:
        return None, cmds
    start_ev: dict = { "type": start_event_type, "device_id": device['id'], "commands": cmds, "actions": [s["action_code"] for s in actions], "notifications": [{"title": s["title"], "severity": s["severity"]} for s in notifications], }
    if start_event_type == "phase_start":
        start_ev["phase"] = phase_name
    if include_hostname:
        start_ev["hostname"] = device.get('hostname', device.get('id', ''))
    if include_dry_run_flag:
        start_ev["dry_run"] = True
    await ws_manager.emit(execution_id, start_ev)
    if dry_run and phase_name == "execute":
        cmd_out = {"commands": cmds, "output": "[DRY-RUN] Commands not sent to device", "success": True}
    elif cmds:
        cfg = (not all(any(c.lower().strip().startswith(p) for p in _SHOW_PREFIXES) for c in cmds if c.strip())) if is_config is None else is_config
        cmd_out = await _exec_commands(service, device, cmds, is_config=cfg)
    else:
        cmd_out = None
    act_out = await _execute_registry_actions(execution_id, device, actions, dry_run=dry_run, actor=actor) if actions else None
    merged = _merge_phase_results(cmd_out, act_out)
    notif_out = await _execute_notification_steps(execution_id, device, notifications, variables=variables, dry_run=dry_run, actor=actor) if notifications else None
    output = _attach_notification_result(merged, notif_out)
    done_ev: dict = {"type": done_event_type, "device_id": device['id'], "output": output}
    if done_event_type == "phase_done":
        done_ev["phase"] = phase_name
    if include_hostname:
        done_ev["hostname"] = device.get('hostname', device.get('id', ''))
    if include_dry_run_flag:
        done_ev["dry_run"] = True
    await ws_manager.emit(execution_id, done_ev)
    return output, cmds
async def _run_playbook( execution_id: str, device_ids: list, phases: dict, variables: dict, dry_run: bool, concurrency: int, platform: str = 'cisco_ios', commit_confirmed_ttl: int = 0, actor: dict | None = None, change_order_binding: dict | None = None, ):
    from services.automation_service import AutomationService
    conn = get_db_connection()
    if change_order_binding:
        try:
            _validate_change_order_execution_binding( conn, binding=change_order_binding, execution_id=execution_id, device_ids=device_ids, phases=phases, variables=variables, platform=platform, actor=actor or {}, )
        except Exception as exc:
            conn.execute("UPDATE playbook_executions SET status='failed', updated_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(), execution_id))
            conn.commit()
            conn.close()
            _append_change_order_execution_fact(change_order_binding, { 'kind': 'authorization_failed', 'status': 'failed', 'reason': str(getattr(exc, 'detail', None) or 'Playbook work-order authorization could not be revalidated')[:500], })
            logger.warning('Bound Playbook execution denied before device operations id=%s', execution_id)
            await ws_manager.emit(execution_id, {'type': 'complete', 'execution_id': execution_id, 'status': 'failed', 'error': 'Change-order authorization could not be revalidated'})
            return
    conn.execute("UPDATE playbook_executions SET status='running', updated_at=? WHERE id=?", (datetime.now().isoformat(), execution_id))
    conn.commit()
    device_rows = conn.execute(f"SELECT * FROM devices WHERE id IN ({','.join('?' * len(device_ids))})", device_ids).fetchall()
    devices = {}
    for d in device_rows:
        dd = dict(d)
        creds = resolve_device_credentials(dd)
        dd['username'] = creds.get('normal_username') or creds.get('username') or ''
        dd['password'] = creds.get('normal_password') or creds.get('password') or ''
        dd['enable_password'] = creds.get('enable_password') or ''
        devices[d['id']] = dd
    conn.close()
    total, results, overall_ok = len(device_ids), {}, True
    await ws_manager.emit(execution_id, {"type": "start", "execution_id": execution_id, "total_devices": total, "dry_run": dry_run, "timestamp": datetime.now().isoformat()})
    semaphore = asyncio.Semaphore(concurrency)
    async def _finish_device(device_id: str, device: dict, device_result: dict, started_at_iso: str):
        await _save_device_result_to_db(execution_id, device_id, device, device_result, started_at_iso)
        results[device_id] = device_result
    async def _process_device(device_id: str, idx: int):
        nonlocal overall_ok
        started_at_iso = datetime.now().isoformat()
        device = devices.get(device_id)
        if not device:
            await ws_manager.emit(execution_id, {"type": "device_error", "device_id": device_id, "error": "Device not found in DB"})
            await _finish_device(device_id, {}, {"status": "error", "error": "not found", "phases": {}}, started_at_iso)
            return
        hostname = device.get('hostname', device_id)
        service = AutomationService(driver_type='mock' if device.get('ip_address') in ['127.0.0.1', '0.0.0.0', 'localhost'] else 'netmiko')
        device_result: dict = {"status": "success", "phases": {}}
        try:
            device_phases, resolved_platform = resolve_platform_phases(phases, device.get('platform'), device.get('vendor'))
            device_phases, rejected = _bind_legacy_phase_commands(device, device_phases)
            if rejected:
                overall_ok = False
                device_result.update({"status": "error", "error_code": "RAW_COMMAND_NOT_BOUND_TO_PLATFORM_RELEASE", "error": "Bound devices may execute only published platform action_code steps", "rejected_steps": rejected[:32]})
                await ws_manager.emit(execution_id, {"type": "device_error", "device_id": device_id, "hostname": hostname, "error": device_result["error"], "error_code": device_result["error_code"]})
                await _finish_device(device_id, device, device_result, started_at_iso)
                return
            device_result["platform"] = resolved_platform
        except KeyError as exc:
            overall_ok = False
            device_result.update({"status": "error", "error": str(exc)})
            await ws_manager.emit(execution_id, {"type": "device_error", "device_id": device_id, "hostname": hostname, "error": str(exc)})
            await _finish_device(device_id, device, device_result, started_at_iso)
            return
        async with semaphore:
            async with _get_device_lock(device_id):
                await ws_manager.emit(execution_id, {"type": "device_start", "device_id": device_id, "hostname": hostname, "index": idx, "total": total})
                pre_out, _ = await _run_phase_bundle(execution_id, service, device, "pre_check", device_phases.get('pre_check', []), variables, dry_run=dry_run, actor=actor, is_config=False)
                if pre_out is not None:
                    device_result["phases"]["pre_check"] = pre_out
                    if not pre_out.get("success", True) or not pre_out.get("notification_success", True):
                        overall_ok = False
                if not dry_run:
                    snap_cmd = resolve_platform_value(PLATFORM_SHOW_RUNNING, device.get('platform'), device.get('vendor'))
                    if snap_cmd and not device.get('platform_profile_id'):
                        snap_out = await _exec_commands(service, device, [snap_cmd], is_config=False)
                        if snap_out.get('success'):
                            _save_snapshot(hostname, snap_out.get('output', ''))
                            device_result["snapshot"] = "saved"
                        await ws_manager.emit(execution_id, {"type": "snapshot", "device_id": device_id, "hostname": hostname, "status": "saved" if snap_out.get('success') else "failed"})
                exec_out, exec_cmds = await _run_phase_bundle( execution_id, service, device, "execute", device_phases.get('execute', []), variables, dry_run=dry_run, actor=actor, is_config=None, include_dry_run_flag=dry_run, )
                if exec_out is not None:
                    device_result["phases"]["execute"] = exec_out
                    if not dry_run:
                        if not exec_out.get("notification_success", True):
                            overall_ok = False
                        if not exec_out.get("success", True):
                            overall_ok = False
                            device_result["status"] = "failed"
                            rb = await _do_rollback(execution_id, service, device, device_phases, variables, actor)
                            device_result["phases"]["rollback"] = {"triggered": True, "reason": "execute_failed", "success": bool((rb or {}).get('success'))}
                            _record_rollback_fact(change_order_binding, device_id, 'execute_failed', rb)
                            await _finish_device(device_id, device, device_result, started_at_iso)
                            return
                if not dry_run:
                    post_out, _ = await _run_phase_bundle(execution_id, service, device, "post_check", device_phases.get('post_check', []), variables, dry_run=False, actor=actor, is_config=False)
                    if post_out is not None:
                        device_result["phases"]["post_check"] = post_out
                        if not post_out.get("notification_success", True):
                            overall_ok = False
                        if not post_out.get("success", True):
                            overall_ok = False
                            device_result["status"] = "post_check_failed"
                            await ws_manager.emit(execution_id, {"type": "post_check_failed", "device_id": device_id, "hostname": hostname, "message": "Post-check failed, triggering automatic rollback"})
                            rb = await _do_rollback(execution_id, service, device, device_phases, variables, actor)
                            device_result["phases"]["rollback"] = {"triggered": True, "reason": "post_check_failed", "success": bool((rb or {}).get('success'))}
                            _record_rollback_fact(change_order_binding, device_id, 'post_check_failed', rb)
                            await _finish_device(device_id, device, device_result, started_at_iso)
                            return
                    if exec_cmds:
                        save_cmd = resolve_platform_value(PLATFORM_SAVE_COMMANDS, device.get('platform'), device.get('vendor'))
                        if save_cmd:
                            await ws_manager.emit(execution_id, {"type": "phase_start", "device_id": device_id, "phase": "save", "commands": [save_cmd]})
                            save_output = await _exec_commands(service, device, [save_cmd], is_config=False)
                            device_result["phases"]["save"] = save_output
                            await ws_manager.emit(execution_id, {"type": "phase_done", "device_id": device_id, "phase": "save", "output": save_output})
                await ws_manager.emit(execution_id, {"type": "device_done", "device_id": device_id, "hostname": hostname, "status": device_result["status"]})
                await _finish_device(device_id, device, device_result, started_at_iso)
    await asyncio.gather(*(_process_device(did, i) for i, did in enumerate(device_ids)))
    final_status = 'dry_run_complete' if dry_run else ('success' if overall_ok else 'partial_failure')
    success_c = sum(1 for r in results.values() if r.get('status') == 'success')
    failed_c = sum(1 for r in results.values() if r.get('status') in ('failed', 'error'))
    partial_c = sum(1 for r in results.values() if 'partial' in r.get('status', '') or 'check_failed' in r.get('status', ''))
    conn2 = get_db_connection()
    results_encrypted, results_json, raw_output_expires_at, _ = protect_output(results)
    cleanup_expired_playbook_outputs(conn2)
    conn2.execute( """UPDATE playbook_executions SET status=?, results_json=?, results_encrypted=?, raw_output_expires_at=?, updated_at=?, total_devices=?, success_count=?, failed_count=?, partial_count=? WHERE id=?""", (final_status, results_json, results_encrypted, raw_output_expires_at, datetime.now().isoformat(), total, success_c, failed_c, partial_c, execution_id), )
    conn2.commit()
    conn2.close()
    rollback_device_ids = [did for did, r in results.items() if (r.get('phases') or {}).get('rollback', {}).get('triggered')]
    save_statuses = { did: ('success' if ((r.get('phases') or {}).get('save') or {}).get('success') else 'failed') for did, r in results.items() if change_order_binding and change_order_binding.get('implicit_save_command') }
    _append_change_order_execution_fact(change_order_binding, {
        'kind': 'execution_result', 'status': final_status, 'total_devices': total,
        'success_count': success_c, 'failed_count': failed_c, 'partial_count': partial_c,
        'device_statuses': {did: r.get('status') for did, r in results.items()},
        'approved_commands': (change_order_binding or {}).get('approved_commands', []),
        'implicit_save_command': (change_order_binding or {}).get('implicit_save_command', ''),
        'save_statuses': save_statuses, 'rollback_device_ids': rollback_device_ids,
    })
    if commit_confirmed_ttl > 0 and overall_ok and not dry_run:
        async def _auto_rollback():
            await asyncio.sleep(commit_confirmed_ttl)
            if execution_id not in _pending_rollbacks:
                return
            del _pending_rollbacks[execution_id]
            await ws_manager.emit(execution_id, {"type": "commit_confirmed_timeout", "message": f"Commit not confirmed within {commit_confirmed_ttl}s, auto-rollback triggered", "execution_id": execution_id})
            for did in device_ids:
                dev = devices.get(did)
                if not dev:
                    continue
                svc = AutomationService(driver_type='mock' if dev.get('ip_address') in ['127.0.0.1', '0.0.0.0', 'localhost'] else 'netmiko')
                try:
                    dev_phases, _ = resolve_platform_phases(phases, dev.get('platform'), dev.get('vendor'))
                except KeyError as exc:
                    logger.warning("[Rollback] No platform phases for %s: %s", did, exc)
                    continue
                rb = await _do_rollback(execution_id, svc, dev, dev_phases, variables, actor)
                _record_rollback_fact(change_order_binding, did, 'commit_confirmation_timeout', rb)
        _pending_rollbacks[execution_id] = asyncio.create_task(_auto_rollback())
        await ws_manager.emit(execution_id, {"type": "commit_confirm_pending", "execution_id": execution_id, "ttl": commit_confirmed_ttl, "message": f"Changes deployed. Auto-rollback in {commit_confirmed_ttl}s unless confirmed."})
    await ws_manager.emit(execution_id, { "type": "complete", "execution_id": execution_id, "status": final_status, "summary": {"total": total, "success": success_c, "failed": sum(1 for r in results.values() if r.get("status") != "success")}, "timestamp": datetime.now().isoformat(), })
async def _exec_commands(service, device: dict, commands: list, is_config: bool) -> dict:
    loop = asyncio.get_event_loop()
    def _run():
        try:
            results = service.execute_commands(device, commands, is_config=is_config)
            output_lines, all_ok, cmd_iter = [], True, iter(commands)
            joined_cfg = " | ".join(commands)
            for r in results:
                cmd_label = next(cmd_iter, None)
                ok = bool(r.get('success', False))
                body = (r.get('output') or r.get('stdout') or '') if ok else f"ERROR: {r.get('error') or r.get('stderr') or ''}"
                if not ok:
                    all_ok = False
                output_lines.append(f"# {joined_cfg if is_config else cmd_label}\n{body}" if cmd_label else body)
            if is_config and all_ok:
                from core.cmd_cache import clear_cmd_cache
                clear_cmd_cache(device.get('ip_address') or device.get('hostname') or '')
            return {"success": all_ok, "output": "\n\n".join(output_lines), "commands": commands}
        except Exception as e:
            return {"success": False, "output": str(e), "commands": commands, "error": str(e)}
    return await loop.run_in_executor(None, _run)
async def _do_rollback(execution_id: str, service, device: dict, phases: dict, variables: dict, actor: dict | None = None):
    output, _ = await _run_phase_bundle( execution_id, service, device, "rollback", phases.get('rollback', []), variables, dry_run=False, actor=actor, is_config=True, start_event_type="rollback_start", done_event_type="rollback_done", include_hostname=True, )
    if output is None:
        await ws_manager.emit(execution_id, {"type": "rollback", "device_id": device['id'], "hostname": device.get('hostname', device.get('id', '')), "status": "no_rollback_defined"})
        return {'success': False, 'status': 'no_rollback_defined'}
    return output
