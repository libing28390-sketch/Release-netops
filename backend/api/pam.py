"""PAM (Privileged Access Management) — Controlled Session Gateway."""
import asyncio
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Optional
import uuid
from fastapi import APIRouter, Body, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from core.config import settings
from core.license import enforce_license_for_websocket
from core.rbac import ROLE_HIERARCHY, enforce_resource_scope, require_permission
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from drivers.ssh_compat import build_ssh_error_guidance, filter_ssh_algorithm_names, get_ssh_error_code, normalize_ssh_algorithm_profile
from services.audit_service import log_audit_event
from services.connection_profile import resolve_ssh_port
from services.pam_access_endpoints import encrypt_request_token, find_idempotent_session, list_access_endpoints, request_fingerprint, resolve_allowed_target_ip
from services.pam_audit_service import (
    CommandAssembler, PromptParser, assess_command, build_command_submission, check_jit_grant,
    create_approval_request, create_batch_operation, create_change_transaction, create_deferred_action,
    create_jit_grant, create_rollback_checkpoint, decide_approval, detect_behavior_risk,
    explain_command_risk, generate_session_summary, mark_command_event, persist_command_submission,
    queue_external_event, reconcile_tacacs_event, record_command_output, record_file_transfer,
    record_session_intervention, redact_output, review_break_glass, revoke_jit_grant,
    update_batch_progress, verify_rollback_checkpoint,
)
from services.pam_recording_storage import delete_pam_recording, finalize_pam_recording, recording_spool_path
from services.storage_service import StorageError, StorageNotFound, build_storage_service, iter_stream
from services.vault_service import resolve_device_credentials
router, ws_router = APIRouter(), APIRouter()
logger = logging.getLogger(__name__)
PAM_SESSION_TOKEN_TTL_MINUTES = 20
LICENSE_RECHECK_INTERVAL_SECONDS = 12.0
_MANDATORY_PAM_GOVERNANCE_MODES = frozenset({'pam_mandatory', 'strict_pam', 'pam_required'})
_UNAVAILABLE_LICENSE_REASONS = frozenset({'policy_state_unavailable', 'license_status_unavailable'})
_active_sessions: dict[str, dict] = {}
mfa_store: dict[str, dict] = {}
_ANSI_ESCAPE_RE = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
_HIGH_RISK = ('rm -rf', 'shutdown', 'reboot', 'reload', 'erase ', 'drop table', 'truncate ', 'delete from', 'format ', 'mkfs')
_MED_RISK = ('rm ', 'config t', 'wr erase', 'write erase', 'delete ', 'passwd', 'userdel', 'iptables -F', 'no ip routing', 'clear config')
_RECORDING_MEDIA_TYPES = {'.cast': 'application/octet-stream', '.gif': 'image/gif', '.apng': 'image/apng', '.mp4': 'video/mp4', '.zip': 'application/zip', '.guac': 'application/octet-stream'}
_SESSION_COLUMN_DEFAULTS = {
    'session_kind': "'ssh_terminal'", 'web_profile_id': 'NULL', 'target_scheme': "''", 'target_path': "''",
    'recording_status': "''", 'recording_spool_path': "''", 'storage_backend': "'local'", 'storage_bucket': "''",
    'object_key': "''", 'object_version_id': "''", 'object_size': '0', 'object_sha256': "''", 'content_type': "''",
    'storage_status': "'LEGACY'", 'storage_error': "''", 'storage_updated_at': "''", 'agent_id': 'NULL',
    'last_heartbeat_at': 'NULL', 'remote_desktop_protocol': "''",
}
_SESSION_LIST_COLUMNS = (
    'id', 'asset_id', 'device_id', 'requester_username', 'access_level', 'session_kind', 'web_profile_id',
    'login_username', 'connect_method', 'remote_desktop_protocol', 'target_ip', 'target_port', 'target_scheme',
    'target_path', 'status', 'connected_at', 'closed_at', 'close_reason', 'duration_seconds', 'command_count',
    'recording_path', 'recording_status', 'agent_id', 'recording_spool_path', 'storage_backend', 'storage_bucket',
    'object_key', 'object_version_id', 'object_size', 'object_sha256', 'content_type', 'storage_status',
    'storage_error', 'storage_updated_at', 'last_heartbeat_at', 'risk_level', 'risk_summary',
    'target_hostname', 'archived', 'created_at', 'updated_at',
)
_CSV_COLUMNS = (
    ('session_id', 'id', ''), ('session_kind', 'session_kind', 'ssh_terminal'), ('status', 'status', ''),
    ('device', 'asset_hostname', ''), ('target_ip', 'target_ip', ''), ('requester', 'requester_username', ''),
    ('login_account', 'login_username', ''), ('access_level', 'access_level', ''), ('connect_method', 'connect_method', ''),
    ('risk_level', 'risk_level', ''), ('risk_summary', 'risk_summary', ''), ('connected_at', 'connected_at', ''),
    ('closed_at', 'closed_at', ''), ('duration_seconds', 'duration_seconds', 0), ('command_count', 'command_count', 0),
    ('close_reason', 'close_reason', ''),
)
@contextmanager
def _db_conn():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')
def _future_utc(minutes: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%S+00:00')
def _user_tenant(user: dict) -> str:
    return str(user.get('tenant_id') or 'tenant-default')
def _user_actor(user: dict) -> str:
    return str(user.get('username') or user.get('id') or 'unknown')
def _pam_call(fn, *, status_code: int = 400, catch: tuple = (ValueError,)):
    try:
        return fn()
    except catch as exc:
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
def _as_dict(val: object) -> dict:
    return val if isinstance(val, dict) else {}
def _as_list(val: object) -> list:
    return val if isinstance(val, list) else []
def _parse_dt(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        except (TypeError, ValueError):
            return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
def _calc_duration(start_ts: object) -> int:
    return int((datetime.now(timezone.utc) - start).total_seconds()) if (start := _parse_dt(start_ts)) else 0
def _enforce_requester_scope(requester_username: str, user: dict) -> None:
    requested = str(requester_username or '').strip()
    if not requested:
        return
    if isinstance(user, dict) and str(user.get('role') or '').strip() != 'Administrator' and str(user.get('role_profile') or '').strip() != 'System Administrator' and requested != str(user.get('username') or '').strip():
        raise HTTPException(status_code=403, detail={'code': 'PAM_REQUESTER_SCOPE_DENIED', 'message': 'Only administrators can query another requester'})
def _pam_session_tenant_allowed(user: dict, row_tenant_id: object) -> bool:
    if not TENANT_ISOLATION_ENABLED:
        return True
    user_tenant = tenant_scope_for_user(user) or 'tenant-default'
    row_tenant = str(row_tenant_id or 'tenant-default').strip() or 'tenant-default'
    return user_tenant == 'tenant-default' or row_tenant in {user_tenant, 'tenant-default'}
def _load_scoped_session(conn, session_id: str, user, *, detail: str = 'Session not found', cols: str = '*') -> dict:
    row = conn.execute(f'SELECT {cols} FROM pam_sessions WHERE id = ?', (session_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=detail)
    data = dict(row)
    if isinstance(user, dict) and not _pam_session_tenant_allowed(user, data.get('tenant_id')):
        raise HTTPException(status_code=404, detail=detail)
    return data
def _is_mandatory_pam_target(device: dict | None, asset: dict | None) -> bool:
    """Return True when a target requires PAM control and must never downgrade to terminal_basic."""
    dev = device or {}
    ast = asset or {}
    try:
        if int(dev.get('is_managed') or 0) == 1:
            return True
    except (TypeError, ValueError):
        pass
    gov = str(ast.get('credential_governance_mode') or '').strip().lower()
    return gov in _MANDATORY_PAM_GOVERNANCE_MODES

def _get_live_license_status_fail_closed() -> tuple[bool, object | None, str]:
    """Check live policy_revision-aware license status (fail closed)."""
    from core.license import get_license_status, get_live_policy_revision
    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, None, 'policy_state_unavailable'
    try:
        status = get_license_status(force_refresh=False)
        if int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    except Exception:
        return False, None, 'license_status_unavailable'
    eff_state = str(getattr(status, 'effective_state', '') or '')
    if not eff_state and callable(getattr(status, '_resolved_effective_state', None)):
        eff_state = str(status._resolved_effective_state() or '')
    if not bool(getattr(status, 'valid', False)) or eff_state in {
        'minimal_recovery',
        'expired_readonly',
        'policy_state_unavailable',
        'license_status_unavailable',
    }:
        return False, status, eff_state or str(getattr(status, 'error_code', '') or 'license_invalid')
    return True, status, eff_state or 'active'

def _check_live_session_entitlement(
    required_modules: tuple[str, ...],
    *,
    protocol: str = 'ssh',
    write: bool = True,
) -> tuple[bool, object | None, str]:
    """Verify at least one required module is live-entitled with device access (fail closed)."""
    from core.device_access_policy import can_access_device
    ok, status, reason = _get_live_license_status_fail_closed()
    if not ok or status is None:
        return False, status, reason
    mods = tuple(str(m).strip().lower() for m in required_modules if str(m).strip())
    if not mods:
        return False, status, 'missing_required_module'
    if not any(can_access_device(status, mod, protocol=protocol, write=write) for mod in mods):
        has_mod = getattr(status, 'has_module', None)
        if callable(has_mod) and any(bool(has_mod(mod)) for mod in mods):
            return False, status, f'device_access_denied:{protocol}'
        return False, status, f"module_revoked:{','.join(mods)}"
    return True, status, reason

def _required_ws_modules_for_session(
    session: dict,
    device: dict | None,
    asset: dict | None,
    status: object | None = None,
) -> tuple[str, ...]:
    """Determine authorizing module(s) for a session without downgrading mandatory/privileged PAM."""
    level = str(session.get('access_level') or 'normal').strip().lower()
    kind = str(session.get('session_kind') or 'ssh_terminal').strip().lower()
    if level == 'admin' or kind != 'ssh_terminal' or _is_mandatory_pam_target(device, asset):
        return ('pam',)
    has_mod = getattr(status, 'has_module', None)
    if callable(has_mod):
        has_term = bool(has_mod('terminal_basic'))
        has_pam = bool(has_mod('pam'))
        if has_pam and not has_term:
            return ('pam',)
        if has_term and not has_pam:
            return ('terminal_basic',)
    return ('terminal_basic', 'pam')

def _raise_session_license_error(reason: str, *, required_module: str, message: str) -> None:
    if reason in _UNAVAILABLE_LICENSE_REASONS:
        raise HTTPException(status_code=503, detail={'code': reason.upper(), 'message': 'License state unavailable'})
    raise HTTPException(
        status_code=403,
        detail={'code': 'LICENSE_MODULE_DISABLED', 'module': required_module, 'message': message},
    )

def _authorize_pam_session_create(user: dict, asset: dict, device: dict | None = None, *, conn=None) -> None:
    if ROLE_HIERARCHY.get(str(user.get('role') or ''), 0) < ROLE_HIERARCHY['Operator']:
        raise HTTPException(status_code=403, detail='Insufficient permissions')
    device = device or {}
    site_id = str(asset.get('site_id') or device.get('site_id') or device.get('site') or '').strip() or None
    group_id = str(device.get('device_group_id') or '').strip() or None
    dev_tenant = str(device.get('tenant_id') or '').strip() or None
    asset_tenant = str(asset.get('site_tenant_id') or asset.get('tenant_id') or '').strip() or None
    enforce_resource_scope(user, 'pam', 'view', tenant_id=dev_tenant or asset_tenant, site_id=site_id, device_group_id=group_id, conn=conn)
    enforce_resource_scope(user, 'asset', 'view', tenant_id=asset_tenant or dev_tenant, site_id=site_id, device_group_id=group_id, conn=conn)
def _pam_session_columns(conn) -> set[str]:
    try:
        rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?", ('pam_sessions',)).fetchall()
        return {str(r[0] if not hasattr(r, 'keys') else r['column_name']) for r in rows}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return set()
def get_asyncssh_compatible_algorithms(profile: object = None) -> dict[str, list[str]]:
    try:
        import asyncssh.encryption, asyncssh.kex, asyncssh.mac, asyncssh.public_key
        return {
            'encryption_algs': filter_ssh_algorithm_names(asyncssh.encryption.get_encryption_algs(), 'encryption', profile),
            'kex_algs': filter_ssh_algorithm_names(asyncssh.kex.get_kex_algs(), 'kex', profile),
            'mac_algs': filter_ssh_algorithm_names(asyncssh.mac.get_mac_algs(), 'mac', profile),
            'server_host_key_algs': filter_ssh_algorithm_names(asyncssh.public_key.get_public_key_algs(), 'server_host_key', profile),
        }
    except Exception:
        return {}
def recover_stale_sessions_on_startup():
    with _db_conn() as conn:
        try:
            now = _utc_now()
            orphaned = conn.execute(
                "SELECT * FROM pam_sessions WHERE status IN ('connecting', 'active') AND (COALESCE(remote_desktop_protocol, '') = '' OR remote_desktop_lease_until IS NULL OR remote_desktop_lease_until < ?)",
                (now,),
            ).fetchall()
            stale_spools: list[tuple[str, str, str]] = []
            for orphan in orphaned:
                oid, keys = orphan['id'], orphan.keys()
                conn.execute(
                    """UPDATE pam_sessions SET status='closed', closed_at=?, close_reason='server_restart', duration_seconds=?, updated_at=?,
                       remote_desktop_recording_closed = CASE WHEN COALESCE(remote_desktop_protocol, '') <> '' THEN TRUE ELSE remote_desktop_recording_closed END,
                       recording_status = CASE WHEN COALESCE(remote_desktop_protocol, '') <> '' AND COALESCE(recording_spool_path, '') <> '' THEN 'captured' ELSE recording_status END,
                       storage_status = CASE WHEN COALESCE(remote_desktop_protocol, '') <> '' AND COALESCE(recording_spool_path, '') <> '' THEN 'PENDING' ELSE storage_status END
                       WHERE id=?""",
                    (now, _calc_duration(orphan['connected_at']), now, oid),
                )
                if 'recording_spool_path' in keys and (spool := str(orphan['recording_spool_path'] or '')):
                    stale_spools.append((oid, spool, str(orphan['content_type'] or '') if 'content_type' in keys else ''))
            if orphaned:
                conn.commit()
                logger.info(f"[PAM] Recovered {len(orphaned)} stale session(s) from previous server instance")
                for sid, spool, ctype in stale_spools:
                    threading.Thread(target=finalize_pam_recording, args=(sid, spool), kwargs={'content_type': ctype or None}, daemon=True, name=f'pam-recording-finalize-{sid[:12]}').start()
        except Exception as exc:
            logger.warning(f"[PAM] Stale session recovery error: {exc}")

class SessionCreateIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    asset_id: str
    ssh_profile_id: str = Field(default='', max_length=200)
    request_id: str = Field(default='', max_length=160)
    access_level: str = 'normal'
    connect_method: str = 'web'
    reason: str = ''
    mfa_code: Optional[str] = None
    fixed_pin: Optional[str] = None
    mfa_nonce: Optional[str] = None
    requester_username: str = 'Admin'

class AccessRequestIn(BaseModel):
    asset_id: str
    access_level: str = 'normal'
    reason: str = ''
    requester_username: str = 'unknown'
    requester_user_id: str = ''

class AccessReviewIn(BaseModel):
    reviewer_username: str = 'admin'
    comment: str = ''
    ttl_minutes: int = 5
def _resolve_session_creds(device: dict, asset: dict, access_level: str, *, resolved_device_credentials: dict | None = None) -> dict:
    from core.crypto import decrypt_credential
    creds = resolved_device_credentials if resolved_device_credentials is not None else resolve_device_credentials(device)
    platform = (device.get('platform') or '').lower()
    is_server = any(p in platform for p in ('linux', 'windows', 'server')) or 'server' in str(device.get('device_category') or '').lower()
    is_admin = access_level == 'admin'
    user_key, pass_key = ('admin_username', 'admin_password') if is_admin else ('normal_username', 'normal_password')
    fallback_user = ('root' if is_admin else 'user') if is_server else 'admin'
    username = creds.get(user_key) or (asset.get(user_key) if asset else '') or fallback_user
    password = creds.get(pass_key) or ''
    if not password and asset and (raw := asset.get(pass_key) or ('' if is_admin else asset.get('password'))):
        password = decrypt_credential(raw) or ''
    return {'username': username or '', 'password': password or ''}
def _ssh_failure_message(error: Exception) -> tuple[str, str | None]:
    raw = str(error or '').strip()
    code = get_ssh_error_code(raw)
    return (f'{code}: {build_ssh_error_guidance(raw)}', code) if code else (f'ssh_connection_failed: {raw or "SSH connection failed"}', None)
def _verify_mfa_totp(username: str, fixed_pin: str, mfa_code: str) -> tuple[bool, str]:
    import bcrypt
    from api.users import verify_totp
    if not username:
        return False, '无法识别当前用户身份'
    pin, code = str(fixed_pin or ''), str(mfa_code or '')
    if not pin.isdigit() or len(pin) != 6:
        return False, '固定安全码必须是 6 位数字'
    if not code.isdigit() or len(code) != 6:
        return False, 'MFA 验证码必须是 6 位数字'
    with _db_conn() as conn:
        row = conn.execute("SELECT fixed_pin, mfa_enabled, mfa_secret FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        return False, '用户不存在'
    stored_hash = str(row['fixed_pin'] or '')
    if not stored_hash:
        return False, '请先在个人设置中配置 6 位固定安全码'
    if not stored_hash.startswith(('$2a$', '$2b$', '$2y$')):
        return False, '固定安全码存储格式不安全，请重新保存固定安全码'
    try:
        pin_ok = bcrypt.checkpw(pin.encode('utf-8'), stored_hash.encode('utf-8'))
    except (ValueError, TypeError):
        pin_ok = False
    if not pin_ok:
        return False, '固定安全码验证失败'
    if int(row['mfa_enabled'] or 0) != 1 or not row['mfa_secret']:
        return False, '请先在个人设置中启用 MFA 验证器'
    return (True, '') if verify_totp(str(row['mfa_secret']), code, window=1) else (False, 'MFA 验证码错误或已过期')
def _session_created_response(session_id: str, token: str, level: str, asset_id: str, hostname: str, ip: str) -> dict:
    return {
        'session_id': session_id, 'session_token': token, 'requires_mfa': False,
        'connect': {'ws_url': f'/api/pam/ws/{token}', 'expires_in_seconds': PAM_SESSION_TOKEN_TTL_MINUTES * 60},
        'access_level': level, 'asset': {'id': asset_id, 'hostname': hostname, 'management_ip': ip},
    }

@router.get('/pam/access-endpoints')
def list_pam_access_endpoints(asset_ids: str = Query(default='', max_length=12000), user=require_permission('asset', 'view')):
    with _db_conn() as conn:
        return {'items': list_access_endpoints(conn, user, list(dict.fromkeys(i.strip() for i in asset_ids.split(',') if i.strip())))}

@router.post('/pam/sessions')
def create_session(payload: SessionCreateIn, request: Request):
    with _db_conn() as conn:
        asset_row = conn.execute('SELECT pa.*, s.tenant_id AS site_tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.id = ?', (payload.asset_id,)).fetchone()
        if not asset_row:
            raise HTTPException(status_code=404, detail='Asset not found')
        device_row = conn.execute('SELECT * FROM devices WHERE asset_id = ? ORDER BY id LIMIT 1', (payload.asset_id,)).fetchone()
        if not device_row:
            raise HTTPException(status_code=404, detail='No linked device found for this asset')
        asset, device = dict(asset_row), dict(device_row)
        auth_header, auth_session = request.headers.get('Authorization', ''), None
        if auth_header.startswith('Bearer '):
            from api.users import validate_session_token
            auth_session = validate_session_token(auth_header[7:].strip())
        if not auth_session or not auth_session.get('username'):
            raise HTTPException(status_code=401, detail='Not authenticated')
        requester = auth_session['username']
        if TENANT_ISOLATION_ENABLED and not _pam_session_tenant_allowed(auth_session, device.get('tenant_id') or asset.get('site_tenant_id') or asset.get('tenant_id')):
            raise HTTPException(status_code=404, detail='Asset not found')
        _authorize_pam_session_create(auth_session, asset, device, conn=conn)
        ssh_profile_id = str(payload.ssh_profile_id or '').strip()
        if ssh_profile_id:
            profile_row = conn.execute('SELECT id, asset_id, profile_name, target_host, enabled, port FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?', (ssh_profile_id, payload.asset_id)).fetchone()
            if not profile_row:
                raise HTTPException(status_code=404, detail='SSH profile not found')
            ssh_profile = dict(profile_row)
            if not bool(ssh_profile.get('enabled')):
                raise HTTPException(status_code=409, detail='SSH profile is disabled')
            ip = str(ssh_profile.get('target_host') or '').strip() or str(device.get('ip_address') or asset.get('management_ip') or '').strip()
            target_port, endpoint_id, source_type = int(ssh_profile.get('port') or 22), ssh_profile_id, 'ssh_profile'
        else:
            ip = str(device.get('ip_address') or asset.get('management_ip') or '').strip()
            target_port, endpoint_id, source_type = int(resolve_ssh_port(device or asset)), f'primary-ssh:{payload.asset_id}', 'legacy_ssh'
        ip = resolve_allowed_target_ip(ip)
        if not 1 <= target_port <= 65535:
            raise HTTPException(status_code=422, detail='Invalid SSH endpoint port')
        level = (payload.access_level or 'normal').strip().lower()
        if level not in ('normal', 'admin'):
            raise HTTPException(status_code=400, detail='Invalid access_level')
        mandatory_pam = _is_mandatory_pam_target(device, asset)
        requires_pam = (level == 'admin') or mandatory_pam
        req_mods = ('pam',) if requires_pam else ('terminal_basic', 'pam')
        entitled, lic_status, ent_reason = _check_live_session_entitlement(req_mods, protocol='ssh', write=True)
        if not entitled:
            err_msg = (
                'Privileged access requires the PAM module'
                if level == 'admin'
                else 'Mandatory PAM target requires the PAM module and cannot downgrade to terminal_basic'
                if mandatory_pam
                else 'Terminal access requires the terminal_basic or pam module'
            )
            _raise_session_license_error(ent_reason, required_module='pam' if requires_pam else 'terminal_basic', message=err_msg)
        has_mod = getattr(lic_status, 'has_module', None)
        controlled_pam_op = requires_pam or (callable(has_mod) and bool(has_mod('pam')) and not bool(has_mod('terminal_basic')))
        fingerprint = request_fingerprint(asset_id=payload.asset_id, device_id=str(device.get('id') or ''), profile_id=endpoint_id, protocol='ssh', access_level=level, reason=payload.reason)
        if replay := find_idempotent_session(conn, username=requester, session_kind='ssh_terminal', request_id=payload.request_id, fingerprint=fingerprint):
            return _session_created_response(replay['id'], replay['replay_token'], replay.get('access_level') or level, replay['asset_id'], asset.get('hostname') or '', replay.get('target_ip') or ip)
        if level == 'admin':
            if not payload.mfa_code or not payload.fixed_pin:
                return {'requires_mfa': True, 'asset_id': payload.asset_id, 'message': '特权访问需要 MFA 验证'}
            ok, err = _verify_mfa_totp(requester, payload.fixed_pin, payload.mfa_code)
            if not ok:
                raise HTTPException(status_code=403, detail=err)
        creds = _resolve_session_creds(device, asset, level)
        if not creds['username'] or not creds['password']:
            raise HTTPException(status_code=422, detail=f'No usable {"admin" if level == "admin" else "normal"} credentials configured for this asset')
        session_id, session_token, now, req_id = f"session-{uuid.uuid4().hex[:12]}", f"pam-sess-{uuid.uuid4().hex}", _utc_now(), str(payload.request_id or '').strip()
        conn.execute(
            """INSERT INTO pam_sessions (id, tenant_id, asset_id, device_id, requester_username, access_level, session_kind,
               login_username, connect_method, target_ip, target_port, target_hostname, status, session_token, token_expires_at,
               token_consumed, ssh_profile_id, client_request_id, client_request_fingerprint, client_request_token, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'ssh_terminal', ?, ?, ?, ?, ?, 'connecting', ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
            (session_id, tenant_id_for_write(user=auth_session), payload.asset_id, device['id'], requester, level, creds['username'], payload.connect_method, ip, target_port, asset.get('hostname') or device.get('hostname') or ip, session_token, _future_utc(PAM_SESSION_TOKEN_TTL_MINUTES), ssh_profile_id, req_id, fingerprint, encrypt_request_token(session_token) if req_id else '', now, now),
        )
        audit_kwargs = dict(
            event_type='pam.session.created', category='access', severity='info' if level == 'normal' else 'warning', status='open',
            summary=f'PAM session created for {asset.get("hostname") or ip} ({level})',
            actor_username=requester, target_type='asset', target_id=payload.asset_id, target_name=asset.get('hostname') or ip, device_id=device['id'],
            details={'session_id': session_id, 'access_level': level, 'connect_method': payload.connect_method, 'target_port': target_port, 'ssh_profile_id': ssh_profile_id, 'endpoint_id': endpoint_id, 'source_type': source_type, 'ssh_algorithm_profile': normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile') or asset.get('ssh_algorithm_profile')), 'reason': payload.reason},
        )
        if controlled_pam_op:
            try:
                log_audit_event(**audit_kwargs, conn=conn)
            except Exception as exc:
                conn.rollback()
                raise HTTPException(
                    status_code=503,
                    detail={'code': 'PAM_AUDIT_UNAVAILABLE', 'message': 'Audit service unavailable; controlled PAM operation rejected'},
                ) from exc
            conn.commit()
        else:
            conn.commit()
            log_audit_event(**audit_kwargs)
    return _session_created_response(session_id, session_token, level, asset['id'], asset.get('hostname') or '', ip)

@router.get('/pam/sessions')
def list_sessions(
    status: str = '', requester_username: str = '', search: str = '', access_level: str = '',
    connect_method: str = '', risk_level: str = '', page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200), user=require_permission('pam', 'view'),
):
    from api.system import expire_pending_terminal_relays
    lic_ok, lic_status, lic_reason = _get_live_license_status_fail_closed()
    if not lic_ok or lic_status is None:
        _raise_session_license_error(lic_reason, required_module='terminal_basic', message='License invalid or expired')
    has_mod = getattr(lic_status, 'has_module', None)
    has_pam = callable(has_mod) and bool(has_mod('pam'))
    has_terminal = callable(has_mod) and bool(has_mod('terminal_basic'))
    if not has_pam and not has_terminal:
        _raise_session_license_error('missing_module', required_module='terminal_basic', message='Session history requires terminal_basic or pam')
    if not has_pam:
        actor_name = str(user.get('username') or '').strip() if isinstance(user, dict) else ''
        requested = str(requester_username or '').strip()
        if requested and requested != actor_name:
            raise HTTPException(
                status_code=403,
                detail={'code': 'LICENSE_MODULE_DISABLED', 'module': 'pam', 'message': 'Viewing another user session history requires PAM'},
            )
        requester_username = actor_name
    else:
        _enforce_requester_scope(requester_username, user)
    with _db_conn() as conn:
        expire_pending_terminal_relays(conn, _utc_now())
        session_cols = _pam_session_columns(conn)
        conds, params = [], []
        if not has_pam:
            conds.append("COALESCE(session_kind, 'ssh_terminal') = 'ssh_terminal'")
        tenant_id = (tenant_scope_for_user(user) or ('tenant-default' if TENANT_ISOLATION_ENABLED else None)) if isinstance(user, dict) else None
        if TENANT_ISOLATION_ENABLED and tenant_id and 'tenant_id' in session_cols:
            conds.append("(tenant_id = ? OR tenant_id = 'tenant-default' OR tenant_id IS NULL)")
            params.append(tenant_id)
        if status:
            ns = status.strip().lower()
            conds.append("status IN ('active', 'connecting')" if ns == 'active' else ("status NOT IN ('active', 'connecting', 'pending')" if ns == 'history' else 'status = ?'))
            if ns not in ('active', 'history'):
                params.append(ns)
        if requester_username:
            conds.append('requester_username = ?')
            params.append(requester_username.strip())
        for val, col, allowed in ((access_level, 'access_level', {'normal', 'admin'}), (connect_method, 'connect_method', {'web', 'local'})):
            if val:
                if (nv := val.strip().lower()) not in allowed:
                    raise HTTPException(status_code=400, detail=f'Invalid {col} filter')
                conds.append(f'{col} = ?')
                params.append(nv)
        if risk_level:
            nr = risk_level.strip().lower()
            if nr not in ('risky', 'safe'):
                raise HTTPException(status_code=400, detail='Invalid risk_level filter')
            conds.append("LOWER(CAST(risk_level AS TEXT)) IN ('1', '2', 'medium', 'high', 'critical')" if nr == 'risky' else "(risk_level IS NULL OR LOWER(CAST(risk_level AS TEXT)) IN ('', '0', 'low', 'safe'))")
        if search:
            q = f"%{search.strip()}%"
            conds.append("(target_hostname LIKE ? OR target_ip LIKE ? OR requester_username LIKE ? OR login_username LIKE ?)")
            params.extend([q] * 4)
        where = f"WHERE {' AND '.join(conds)}" if conds else ''
        total = conn.execute(f'SELECT COUNT(*) FROM pam_sessions {where}', params).fetchone()[0]
        selected = [c if c in session_cols else f"{_SESSION_COLUMN_DEFAULTS.get(c, 'NULL')} AS {c}" for c in _SESSION_LIST_COLUMNS]
        rows = [dict(r) for r in conn.execute(f"SELECT {', '.join(selected)} FROM pam_sessions {where} ORDER BY created_at DESC LIMIT ? OFFSET ?", [*params, page_size, (page - 1) * page_size]).fetchall()]
        unique_ids = list({r['asset_id'] for r in rows if r.get('asset_id')})
        hostname_map = {a['id']: (a['hostname'] or '') for a in conn.execute(f"SELECT id, hostname FROM physical_assets WHERE id IN ({', '.join(['?'] * len(unique_ids))})", unique_ids).fetchall()} if unique_ids else {}
    for item in rows:
        item['asset_hostname'] = (hostname_map.get(item.get('asset_id')) if item.get('asset_id') else None) or item.get('target_hostname') or ''
        if item['id'] in _active_sessions:
            item['status'] = 'active'
        item['recording_available'] = bool(item.get('recording_path') or item.get('recording_spool_path') or (item.get('object_key') and item.get('storage_status') == 'READY'))
    return {'items': rows, 'total': total, 'page': page, 'page_size': page_size}

@router.get('/pam/sessions/export.csv')
def export_sessions_csv(status: str = '', requester_username: str = '', search: str = '', access_level: str = '', connect_method: str = '', risk_level: str = '', user=require_permission('pam', 'view')):
    items, page = [], 1
    while True:
        res = list_sessions(status=status, requester_username=requester_username, search=search, access_level=access_level, connect_method=connect_method, risk_level=risk_level, page=page, page_size=200, user=user)
        batch = res.get('items') or []
        items.extend(batch)
        if len(items) >= res.get('total', 0) or not batch or len(items) >= 10000:
            break
        page += 1
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([h for h, _, _ in _CSV_COLUMNS] + ['recording_available'])
    for i in items:
        writer.writerow([i.get(k, d) for _, k, d in _CSV_COLUMNS] + ['yes' if i.get('recording_available') else 'no'])
    return Response(content=('\ufeff' + out.getvalue()).encode('utf-8'), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename="pam_sessions.csv"'})

@router.post('/pam/sessions/{session_id}/kill')
async def kill_session(session_id: str, user=require_permission('pam', 'intervene')):
    with _db_conn() as conn:
        row = _load_scoped_session(conn, session_id, user)
    if row['status'] in ('closed', 'error'):
        _active_sessions.pop(session_id, None)
        return {'ok': True, 'message': 'Session already closed'}
    _update_session_status(session_id, 'closed', close_reason='admin_kill')
    if entry := _active_sessions.pop(session_id, None):
        ws, loop = (entry.get('ws'), entry.get('loop')) if isinstance(entry, dict) else (entry, None)
        if ws is not None:
            try:
                (asyncio.run_coroutine_threadsafe(_safe_close_ws(ws, reason='Session terminated by administrator'), loop) if loop is not None and loop.is_running() else asyncio.create_task(_safe_close_ws(ws, reason='Session terminated by administrator')))
            except Exception as err:
                logger.warning(f"[PAM] kill_session: failed to schedule WS close for {session_id}: {err}")
    log_audit_event(event_type='pam.session.killed', category='access', severity='warning', status='closed', summary=f'PAM session {session_id} force-terminated by admin', target_type='session', target_id=session_id, device_id=row['device_id'])
    return {'ok': True}

@router.get('/pam/sessions/{session_id}/recording')
def get_session_recording(session_id: str, user=require_permission('pam', 'view')):
    with _db_conn() as conn:
        row_dict = _load_scoped_session(conn, session_id, user, detail='Recording not found')
        if row_dict.get('session_kind') == 'remote_desktop' and isinstance(user, dict):
            from services.pam_remote_desktop import enforce_asset_scope, load_asset
            try:
                enforce_asset_scope(user, load_asset(conn, str(row_dict.get('asset_id') or '')), 'view')
            except HTTPException as exc:
                raise HTTPException(status_code=404, detail='Recording not found') from exc
    object_key = str(row_dict.get('object_key') or '').strip()
    spool_path, legacy_path = str(row_dict.get('recording_spool_path') or '').strip(), str(row_dict.get('recording_path') or '').strip()
    suffix = Path(object_key or spool_path or legacy_path).suffix.lower()
    if row_dict.get('session_kind') == 'remote_desktop':
        if not bool(row_dict.get('remote_desktop_recording_closed')):
            raise HTTPException(status_code=409, detail='Recording is not complete')
        if suffix == '.guac' and spool_path:
            from services.pam_recording_storage import _is_stable_guac_file
            if not _is_stable_guac_file(Path(spool_path)):
                raise HTTPException(status_code=409, detail='Recording is still being finalized')
    safe_id = ''.join(c for c in str(session_id) if c.isalnum() or c in {'-', '_'})[:100] or 'session'
    filename = f"recording_{safe_id}{suffix if suffix in _RECORDING_MEDIA_TYPES else '.bin'}"
    if object_key and str(row_dict.get('storage_status') or 'LEGACY').upper() == 'READY':
        try:
            pid = str(row_dict.get('storage_config_id') or '').strip()
            service = build_storage_service(storage_config_id=pid or None, backend_name=(str(row_dict.get('storage_backend') or '').strip().lower() or None) if not pid else None, bucket=str(row_dict.get('storage_bucket') or '').strip() or None)
            stream = service.get_stream(object_key)
        except StorageNotFound as exc:
            raise HTTPException(status_code=404, detail='Recording not found') from exc
        except StorageError as exc:
            raise HTTPException(status_code=503, detail='Recording storage unavailable') from exc
        return StreamingResponse(iter_stream(stream), media_type=_RECORDING_MEDIA_TYPES.get(suffix, row_dict.get('content_type') or 'application/octet-stream'), headers={'Content-Disposition': f'attachment; filename="{filename}"'})
    path = spool_path or legacy_path
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail='Recording not found')
    return FileResponse(path, media_type=_RECORDING_MEDIA_TYPES.get(suffix, 'application/octet-stream'), filename=filename)
async def _safe_send_ws_text(ws: WebSocket, payload: str, *, timeout: float = 5.0) -> None:
    try:
        await asyncio.wait_for(ws.send_text(payload), timeout=timeout)
    except Exception:
        pass
async def _safe_close_ws(ws: WebSocket, *, code: int = 1000, reason: str = '', timeout: float = 5.0):
    safe_reason = str(reason or '').encode('utf-8')[:123].decode('utf-8', errors='ignore')
    try:
        await asyncio.wait_for(ws.close(code=code, reason=safe_reason), timeout=timeout)
    except Exception:
        pass
def _validate_token(token: str) -> dict | None:
    with _db_conn() as conn:
        row = conn.execute('SELECT * FROM pam_sessions WHERE session_token = ?', (token,)).fetchone()
    if not row or int((data := dict(row)).get('token_consumed') or 0) == 1:
        return None
    if (expires := data.get('token_expires_at') or '') and (dt := _parse_dt(expires)) and dt < datetime.now(timezone.utc):
        return None
    return data
def _consume_token(session_id: str):
    with _db_conn() as conn:
        conn.execute("UPDATE pam_sessions SET token_consumed=1, updated_at=? WHERE id=?", (_utc_now(), session_id))
        conn.commit()

async def _enforce_ws_license(websocket: WebSocket, route_path: str) -> bool:
    try:
        enforce_license_for_websocket(route_path)
        return True
    except HTTPException as exc:
        code = str(exc.detail.get('code') or 'LICENSE_DENIED') if isinstance(exc.detail, dict) else str(exc.detail or 'LICENSE_DENIED')
        reason = code.encode('utf-8')[:120].decode('utf-8', errors='ignore')
        await websocket.close(code=4403 if exc.status_code == 403 else 1011, reason=reason)
        return False

@ws_router.websocket('/pam/ws/local-terminal')
async def local_terminal_relay_ws(websocket: WebSocket):
    if not await _enforce_ws_license(websocket, '/api/pam/ws/local-terminal'):
        return
    from core.app_bootstrap import register_active_websocket, unregister_active_websocket
    from api.system import local_terminal_relay
    register_active_websocket(websocket, ('terminal_basic', 'pam'), asyncio.get_running_loop())
    try:
        await local_terminal_relay(websocket, _active_sessions)
    finally:
        unregister_active_websocket(websocket)
def _append_cast_output(recording_path: str, elapsed: float, data: str) -> None:
    if not recording_path:
        return
    try:
        with open(recording_path, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps([elapsed, "o", data]) + "\n")
    except Exception:
        pass

@ws_router.websocket('/pam/ws/{session_token}')
async def pam_terminal_ws(websocket: WebSocket, session_token: str):
    if not await _enforce_ws_license(websocket, '/api/pam/ws/{session_token}'):
        return
    from core.app_bootstrap import register_active_websocket, unregister_active_websocket
    register_active_websocket(websocket, ('terminal_basic', 'pam'), asyncio.get_running_loop())
    try:
        await _pam_terminal_ws_body(websocket, session_token)
    finally:
        unregister_active_websocket(websocket)

async def _pam_terminal_ws_body(websocket: WebSocket, session_token: str):
    from api.system import LOCAL_TERMINAL_RELAY_PREFIX
    session = None if session_token.startswith(LOCAL_TERMINAL_RELAY_PREFIX) else _validate_token(session_token)
    if not session:
        await websocket.accept()
        await websocket.send_text(json.dumps({'type': 'error', 'message': 'Invalid or expired session token'}))
        await websocket.close(code=1008)
        return
    session_id = session['id']
    await websocket.accept()
    if prev := _active_sessions.pop(session_id, None):
        prev_ws = prev.get('ws') if isinstance(prev, dict) else prev
        if prev_ws is not None and prev_ws is not websocket:
            await _safe_close_ws(prev_ws, reason='Superseded by new connection')
    with _db_conn() as conn:
        dev_row = conn.execute('SELECT * FROM devices WHERE id = ?', (session['device_id'],)).fetchone()
        asset_row = conn.execute('SELECT * FROM physical_assets WHERE id = ?', (session['asset_id'],)).fetchone()
    if not dev_row:
        await websocket.close(code=1011, reason='Device not found')
        return
    device, asset = dict(dev_row), dict(asset_row) if asset_row else {}
    lic_ok, lic_status, _lic_reason = await asyncio.to_thread(_get_live_license_status_fail_closed)
    required_modules = _required_ws_modules_for_session(session, device, asset, status=lic_status)
    if not lic_ok or lic_status is None:
        _update_session_status(session_id, 'closed', close_reason='license_revoked')
        await _safe_send_ws_text(websocket, json.dumps({'type': 'error', 'code': 'LICENSE_REVOKED', 'message': 'License expired or unavailable; session rejected'}))
        await _safe_close_ws(websocket, code=4403, reason='license_revoked')
        return
    entitled, _ent_status, ent_reason = await asyncio.to_thread(
        _check_live_session_entitlement,
        required_modules,
        protocol='ssh',
        write=True,
    )
    if not entitled:
        logger.warning('[PAM] Session %s rejected by live entitlement (%s, required=%s)', session_id, ent_reason, required_modules)
        _update_session_status(session_id, 'closed', close_reason='license_revoked')
        await _safe_send_ws_text(websocket, json.dumps({'type': 'error', 'code': 'LICENSE_REVOKED', 'message': 'Required module revoked; mandatory PAM targets cannot downgrade to terminal_basic'}))
        await _safe_close_ws(websocket, code=4403, reason='license_revoked')
        return
    from core.app_bootstrap import register_active_websocket
    register_active_websocket(websocket, required_modules, asyncio.get_running_loop())
    has_pam_mod = callable(getattr(lic_status, 'has_module', None)) and bool(lic_status.has_module('pam'))
    creds = _resolve_session_creds(device, asset, session['access_level'])
    username, password = creds['username'], creds['password']
    ip, port = session['target_ip'] or device.get('ip_address') or '', resolve_ssh_port(session if session.get('target_port') else device)
    if not ip or not username or not password:
        _update_session_status(session_id, 'error', close_reason='missing_credentials')
        await websocket.close(code=1011, reason='Missing SSH credentials')
        return
    try:
        import asyncssh

        class _BannerClient(asyncssh.SSHClient):
            def __init__(self):
                super().__init__()
                self.auth_banner_text = ""
            def auth_banner(self, message: str, language: str) -> None:
                if message:
                    self.auth_banner_text += message
        client_ref = [None]
        logger.info(f"[PAM] Attempting SSH connection to {ip}:{port} as {username}...")
        algs = get_asyncssh_compatible_algorithms(device.get('ssh_algorithm_profile') or asset.get('ssh_algorithm_profile'))
        ssh_conn = await asyncssh.connect(
            ip, port=port, username=username, password=password, known_hosts=None,
            client_factory=lambda: client_ref.__setitem__(0, _BannerClient()) or client_ref[0],
            login_timeout=15, agent_path=None, client_keys=[],
            encryption_algs=algs.get('encryption_algs'), kex_algs=algs.get('kex_algs'),
            mac_algs=algs.get('mac_algs'), server_host_key_algs=algs.get('server_host_key_algs'),
        )
        ssh_proc = await ssh_conn.create_process(term_type='xterm-256color', term_size=(80, 24), request_pty=True, encoding=None)
        _consume_token(session_id)
    except Exception as exc:
        safe_msg, error_code = _ssh_failure_message(exc)
        logger.error('[PAM] SSH connection failed for session %s code=%s', session_id, error_code or 'ssh_connection_failed', exc_info=True)
        _update_session_status(session_id, 'error', close_reason=f"ssh_connection_failed:{error_code or 'unknown'}")
        try:
            await websocket.send_text(json.dumps({'type': 'error', 'message': safe_msg}, ensure_ascii=False))
            await websocket.close(code=1011, reason=error_code or 'ssh_connection_failed')
        except Exception:
            pass
        return
    recording_path, start_time = (str(recording_spool_path(session_id, '.cast')) if has_pam_mod else ''), time.time()
    if recording_path:
        try:
            with open(recording_path, 'w', encoding='utf-8') as f:
                f.write(json.dumps({"version": 2, "width": 80, "height": 24, "timestamp": int(start_time), "title": f"PAM Session: {username}@{ip}", "env": {"TERM": "xterm-256color"}}) + "\n")
        except Exception as exc:
            logger.warning(f"Failed to initialize recording for {session_id}: {exc}")
            recording_path = ""
    _update_session_status(session_id, 'active', recording_spool_path=recording_path)
    _active_sessions[session_id] = {'ws': websocket, 'loop': asyncio.get_running_loop()}
    try:
        log_audit_event(event_type='pam.session.connected', category='access', severity='info', status='open', summary=f'PAM terminal connected: {username}@{ip} (session {session_id})', target_type='session', target_id=session_id, device_id=session['device_id'], details={'login_username': username, 'target_ip': ip, 'access_level': session['access_level'], 'recording': recording_path})
    except Exception as audit_exc:
        if required_modules == ('pam',):
            logger.error('[PAM] Connected audit write failed for controlled session %s: %s', session_id, audit_exc)
            _active_sessions.pop(session_id, None)
            for closer in (ssh_proc.close, ssh_conn.close):
                try:
                    closer()
                except Exception:
                    pass
            _update_session_status(session_id, 'error', close_reason='audit_unavailable')
            await _safe_send_ws_text(websocket, json.dumps({'type': 'error', 'code': 'PAM_AUDIT_UNAVAILABLE', 'message': 'Audit service unavailable; controlled PAM session rejected'}))
            await _safe_close_ws(websocket, code=1011, reason='audit_unavailable')
            return
        logger.warning('[PAM] Connected audit write failed for basic session %s: %s', session_id, audit_exc)
    if client_ref[0] and client_ref[0].auth_banner_text:
        banner = client_ref[0].auth_banner_text
        banner = banner if banner.endswith(('\r\n', '\n')) else banner + '\r\n'
        try:
            await websocket.send_text(json.dumps({'type': 'output', 'data': banner}))
            _append_cast_output(recording_path, 0.1, banner)
        except Exception as b_err:
            logger.warning(f"[PAM] Failed to send auth banner for {session_id}: {b_err}")
    close_reason, last_activity_ts = 'user_disconnect', [time.time()]
    assembler, prompt_parser = CommandAssembler(), PromptParser()
    command_index, command_history, cli_mode_state = 0, [], ['unknown']
    active_cmd_id: str | None = None
    audit_tasks: set[asyncio.Task] = set()
    audit_tail: asyncio.Task | None = None
    prev_hash = str(session.get('last_event_hash') or '') or None
    IDLE_TIMEOUT_SECONDS = 300
    vp = str(device.get('platform') or 'unknown')
    try:
        def schedule_audit_write(fn, *args, **kwargs) -> asyncio.Task:
            nonlocal audit_tail
            prev_task = audit_tail
            async def _run():
                if prev_task:
                    await prev_task
                await asyncio.to_thread(fn, *args, **kwargs)
            task = asyncio.create_task(_run())
            audit_tasks.add(task)
            task.add_done_callback(audit_tasks.discard)
            audit_tail = task
            return task
        async def upstream():
            nonlocal command_index, active_cmd_id, prev_hash
            async for message in websocket.iter_text():
                data = json.loads(message)
                if data.get('type') == 'input':
                    if raw_input := str(data.get('data') or ''):
                        last_activity_ts[0] = time.time()
                        ssh_proc.stdin.write(raw_input.encode('utf-8'))
                        for cmd in assembler.feed(raw_input):
                            command_index += 1
                            decision = assess_command(cmd, vendor_platform=vp, context={'change_window': session.get('change_window') or 'normal'}, asset={'criticality': device.get('criticality') or device.get('importance') or 'normal'}, source_type='interactive', history=command_history)
                            sub = build_command_submission(tenant_id=str(session.get('tenant_id') or 'tenant-default'), session_id=session_id, actor_id=str(session.get('requester_username') or username), device_id=str(session.get('device_id') or ''), source_type='interactive', command_index=command_index, decision=decision, vendor_platform=vp, cli_mode=cli_mode_state[0], previous_hash=prev_hash, enforcement_mode='audit_only')
                            prev_hash, active_cmd_id = sub['operation'].get('event_hash') or prev_hash, sub['command']['id']
                            command_history.append(decision.command_safe)
                            schedule_audit_write(persist_command_submission, sub)
                            schedule_audit_write(mark_command_event, active_cmd_id, accepted_state='accepted', execution_status='executing', started_at=_utc_now())
                        await ssh_proc.stdin.drain()
                elif data.get('type') == 'resize':
                    try:
                        ssh_proc.change_terminal_size(data.get('cols', 80), data.get('rows', 24))
                    except Exception:
                        pass
        async def downstream():
            while not ssh_proc.stdout.at_eof():
                try:
                    if output_bytes := await ssh_proc.stdout.read(4096):
                        output_str = output_bytes.decode('utf-8', errors='replace')
                        safe_output, _ = redact_output(output_str)
                        cmd_evt_id = active_cmd_id
                        try:
                            await websocket.send_text(json.dumps({'type': 'output', 'data': safe_output}))
                        except Exception as ws_err:
                            logger.info(f"[PAM] WebSocket send failed for session {session_id}, client disconnected: {ws_err}")
                            break
                        if (ctx := await asyncio.to_thread(prompt_parser.parse, output_str, vendor_platform=vp)).mode != 'unknown':
                            cli_mode_state[0] = ctx.mode
                        if cmd_evt_id:
                            schedule_audit_write(record_command_output, command_event_id=cmd_evt_id, output=output_str, device_state='observed')
                            schedule_audit_write(mark_command_event, cmd_evt_id, execution_status='completed', finished_at=_utc_now())
                        _append_cast_output(recording_path, time.time() - start_time, safe_output)
                    else:
                        await asyncio.sleep(0.05)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.error("[PAM] SSH read error for session %s", session_id, exc_info=True)
                    break
                await asyncio.sleep(0.01)
        async def idle_watchdog():
            warned = False
            while True:
                await asyncio.sleep(10)
                idle = time.time() - last_activity_ts[0]
                if not warned and idle >= IDLE_TIMEOUT_SECONDS - 60:
                    await _safe_send_ws_text(websocket, json.dumps({'type': 'notice', 'level': 'warning', 'message': '\r\n\x1b[33m[系统提示] 会话已空闲 4 分钟，1 分钟内无操作将被自动断开。\x1b[0m\r\n'}))
                    warned = True
                if idle >= IDLE_TIMEOUT_SECONDS:
                    await _safe_send_ws_text(websocket, json.dumps({'type': 'notice', 'level': 'error', 'message': '\r\n\x1b[31m[系统提示] 会话空闲超时（5 分钟），已自动断开。\x1b[0m\r\n'}))
                    logger.info(f"[PAM] Session {session_id} idle timeout ({IDLE_TIMEOUT_SECONDS}s), disconnecting")
                    return
        async def license_watchdog():
            while True:
                await asyncio.sleep(LICENSE_RECHECK_INTERVAL_SECONDS)
                allowed, _st, reason = await asyncio.to_thread(
                    _check_live_session_entitlement,
                    required_modules,
                    protocol='ssh',
                    write=True,
                )
                if not allowed:
                    await _safe_send_ws_text(websocket, json.dumps({
                        'type': 'notice',
                        'level': 'error',
                        'code': 'LICENSE_REVOKED',
                        'message': '\r\n\x1b[31m[系统提示] 授权已失效或模块已停用，会话已自动断开。\x1b[0m\r\n',
                    }))
                    logger.warning('[PAM] Session %s revoked (%s); disconnecting', session_id, reason)
                    return reason
        tasks = [asyncio.create_task(c) for c in (upstream(), downstream(), _session_heartbeat(session_id), idle_watchdog(), license_watchdog())]
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if any(t.done() and t.get_coro().__name__ == 'idle_watchdog' for t in tasks):
            close_reason = 'idle_timeout'
        elif any(t.done() and t.get_coro().__name__ == 'license_watchdog' for t in tasks):
            close_reason = 'license_revoked'
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except WebSocketDisconnect:
        close_reason = 'user_disconnect'
    except Exception:
        logger.error('[PAM] Session %s error', session_id, exc_info=True)
        close_reason = 'error: session_relay_failed'
    finally:
        _active_sessions.pop(session_id, None)
        for closer in (ssh_proc.close, ssh_conn.close):
            try:
                closer()
            except Exception:
                pass
        await _safe_close_ws(websocket, code=4403 if close_reason == 'license_revoked' else 1000, reason=close_reason)
        if audit_tasks:
            try:
                await asyncio.wait_for(asyncio.gather(*tuple(audit_tasks), return_exceptions=True), timeout=5.0)
            except asyncio.TimeoutError:
                logger.warning('[PAM] Timed out waiting for audit tasks on session %s close', session_id)
        _update_session_status(session_id, 'closed', close_reason=close_reason)
        log_audit_event(event_type='pam.session.closed', category='access', severity='info', status='closed', summary=f'PAM terminal closed: session {session_id} ({close_reason})', target_type='session', target_id=session_id, device_id=session['device_id'])
async def _session_heartbeat(session_id: str):
    try:
        while True:
            await asyncio.sleep(60)
            try:
                with _db_conn() as conn:
                    conn.execute("UPDATE pam_sessions SET updated_at=? WHERE id=? AND status='active'", (_utc_now(), session_id))
                    conn.commit()
            except Exception:
                pass
    except asyncio.CancelledError:
        pass
def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub('', text)
_MAX_CAST_FALLBACK_BYTES = 16 * 1024 * 1024

def _iter_cast_stream(lines):
    """Yield (timestamp, clean_line) tuples reconstructed from asciinema .cast lines."""
    buf, last_time = "", 0
    for line in lines:
        if not line or not line.strip():
            continue
        try:
            event = json.loads(line)
            if not isinstance(event, list) or len(event) < 3 or event[1] != 'o':
                continue
            t_val, data = event[0], event[2]
            for ch in data:
                if ch in ('\r', '\n'):
                    yield last_time, _strip_ansi(buf).strip()
                    buf, last_time = "", t_val
                elif ord(ch) >= 32:
                    buf += ch
                elif ord(ch) in (8, 127):
                    buf = buf[:-1]
        except Exception:
            continue
    if buf:
        yield last_time, _strip_ansi(buf).strip()

def _iter_cast_lines(recording_path: str):
    """Yield (timestamp, clean_line) tuples reconstructed from an asciinema .cast file."""
    with open(recording_path, 'r', encoding='utf-8', errors='ignore') as f:
        yield from _iter_cast_stream(f)

def _extract_cast_commands(lines) -> list[dict]:
    filtered = []
    for ts, clean in _iter_cast_stream(lines):
        if len(clean) <= 2:
            continue
        text = clean
        for p in ('#', '>', '$'):
            if p in text and len(parts := text.split(p)) > 1 and parts[-1].strip():
                text = parts[-1].strip()
        if 1 < len(text) < 120 and not text.startswith('[') and (not filtered or filtered[-1]['text'] != text):
            filtered.append({"time": ts, "text": text, "risk_level": _cmd_risk_level(text)})
    return filtered

def _read_cast_lines_from_storage(row_dict: dict) -> list[str]:
    object_key = str(row_dict.get('object_key') or '').strip()
    if not object_key or str(row_dict.get('storage_status') or 'LEGACY').upper() != 'READY':
        return []
    try:
        pid = str(row_dict.get('storage_config_id') or '').strip()
        service = build_storage_service(
            storage_config_id=pid or None,
            backend_name=(str(row_dict.get('storage_backend') or '').strip().lower() or None) if not pid else None,
            bucket=str(row_dict.get('storage_bucket') or '').strip() or None,
        )
        stream = service.get_stream(object_key)
    except (StorageNotFound, StorageError) as exc:
        logger.warning("[PAM] Recording fallback unavailable for session %s (%s): %s", row_dict.get('id'), object_key, exc)
        return []
    chunks = bytearray()
    for chunk in iter_stream(stream):
        if not chunk:
            continue
        remaining = _MAX_CAST_FALLBACK_BYTES - len(chunks)
        if remaining <= 0:
            break
        chunks.extend(chunk[:remaining])
    return chunks.decode('utf-8', errors='ignore').splitlines()

def _cmd_risk_level(text: str) -> int:
    low = text.lower()
    return 2 if any(r in low for r in _HIGH_RISK) else (1 if any(r in low for r in _MED_RISK) else 0)
def _scan_session_for_risk(session_id: str, recording_path: str):
    try:
        found_high, found_med = set(), set()
        if recording_path and os.path.exists(recording_path):
            for _, line in _iter_cast_lines(recording_path):
                if len(cmd := line.lower()) <= 1:
                    continue
                found_high.update(r for r in _HIGH_RISK if r in cmd)
                found_med.update(r for r in _MED_RISK if r in cmd)
        with _db_conn() as conn:
            try:
                structured = conn.execute(
                    "SELECT command_safe, risk_level FROM pam_command_events WHERE session_id = ? ORDER BY command_index ASC",
                    (session_id,),
                ).fetchall()
            except Exception:
                structured = []
            for item in structured:
                text = str(item['command_safe'] or '').strip()
                rc = str(item['risk_level'] or '').strip().upper()
                matched_high = [r for r in _HIGH_RISK if r in text.lower()] if text else []
                matched_med = [r for r in _MED_RISK if r in text.lower()] if text else []
                found_high.update(matched_high)
                found_med.update(matched_med)
                if rc in {'L3', 'L4', 'HIGH', 'CRITICAL'} and text and not matched_high:
                    found_high.add(text)
                elif rc in {'L2', 'MEDIUM'} and text and not matched_med:
                    found_med.add(text)
            risk_level, summary = (
                (2, f"检测到极高风险指令: {', '.join(sorted(found_high))}")
                if found_high
                else ((1, f"检测到中等风险指令: {', '.join(sorted(found_med))}") if found_med else (0, ""))
            )
            logger.info(f"[PAM RISK] Scanning session {session_id} complete. Risk Level: {risk_level}")
            conn.execute("UPDATE pam_sessions SET risk_level = ?, risk_summary = ? WHERE id = ?", (risk_level, summary, session_id))
            conn.commit()
    except Exception as exc:
        logger.error(f"[PAM RISK] Scan failed for {session_id}: {exc}")
def _scan_and_finalize_recording(session_id: str, spool_path: str, content_type: str | None = None) -> None:
    _scan_session_for_risk(session_id, spool_path)
    finalize_pam_recording(session_id, spool_path, content_type=content_type)

@router.get('/pam/sessions/{session_id}/commands')
def get_session_commands(session_id: str, user=require_permission('pam', 'view')):
    with _db_conn() as conn:
        row = conn.execute("SELECT * FROM pam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            return {"commands": [], "risk_level": 0, "risk_summary": ""}
        if isinstance(user, dict) and not _pam_session_tenant_allowed(user, row['tenant_id']):
            raise HTTPException(status_code=404, detail='Session not found')
        try:
            structured = conn.execute("SELECT command_safe, risk_level, created_at FROM pam_command_events WHERE session_id = ? ORDER BY command_index ASC", (session_id,)).fetchall()
        except Exception:
            structured = []
        if structured:
            start_dt, commands = _parse_dt(row['created_at']), []
            for item in structured:
                if not (text := str(item['command_safe'] or '').strip()):
                    continue
                ev_dt, rc = _parse_dt(item['created_at']), str(item['risk_level'] or '').upper()
                commands.append({"time": max(0.0, (ev_dt - start_dt).total_seconds()) if ev_dt and start_dt else 0.0, "text": text, "risk_level": 2 if rc in {'L3', 'L4', 'HIGH', 'CRITICAL'} else (1 if rc in {'L2', 'MEDIUM'} else 0)})
            conn.execute("UPDATE pam_sessions SET command_count = CASE WHEN COALESCE(command_count, 0) < ? THEN ? ELSE command_count END WHERE id = ?", (len(commands), len(commands), session_id))
            conn.commit()
            return {"commands": commands, "risk_level": row['risk_level'], "risk_summary": row['risk_summary']}
    row_dict = dict(row)
    path = str(row_dict.get('recording_spool_path') or row_dict.get('recording_path') or '').strip()
    is_low_risk = str(row_dict.get('risk_level') or '').strip().lower() in ('', '0', 'low', 'safe')
    if path and os.path.exists(path):
        if is_low_risk:
            threading.Thread(target=_scan_session_for_risk, args=(session_id, path), daemon=True).start()
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            filtered = _extract_cast_commands(f)
    else:
        lines = _read_cast_lines_from_storage(row_dict)
        if not lines:
            return {"commands": [], "risk_level": row_dict.get('risk_level', 0), "risk_summary": row_dict.get('risk_summary', '')}
        filtered = _extract_cast_commands(lines)
    return {"commands": filtered, "risk_level": row_dict.get('risk_level', 0), "risk_summary": row_dict.get('risk_summary', '')}

@router.get('/pam/sessions/{session_id}/command-events')
def get_session_command_events(session_id: str, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0), user=require_permission('pam', 'view')):
    capped = min(limit, 500)
    with _db_conn() as conn:
        try:
            if isinstance(user, dict):
                _load_scoped_session(conn, session_id, user, cols='tenant_id')
            rows = conn.execute("SELECT id, command_index, command_safe, canonical_action, vendor_platform, cli_mode, risk_level, risk_dimensions_json, policy_decision, confirmation_required, accepted_state, execution_status, started_at, finished_at, created_at FROM pam_command_events WHERE session_id = ? ORDER BY command_index ASC LIMIT ? OFFSET ?", (session_id, capped, offset)).fetchall()
            items = []
            for r in rows:
                item = dict(r)
                try:
                    item['risk_dimensions'] = json.loads(item.pop('risk_dimensions_json') or '{}')
                except Exception:
                    item['risk_dimensions'] = {}
                items.append(item)
            total = conn.execute("SELECT COUNT(*) AS c FROM pam_command_events WHERE session_id = ?", (session_id,)).fetchone()['c']
            return {'items': items, 'total': int(total or 0), 'limit': capped, 'offset': offset}
        except HTTPException:
            raise
        except Exception:
            return {'items': [], 'total': 0, 'limit': capped, 'offset': offset}

@router.post('/pam/approvals')
def request_pam_approval(payload: dict = Body(...), user=require_permission('pam', 'request_approval')):
    return _pam_call(lambda: create_approval_request(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), command_event_id=str(payload.get('command_event_id') or ''), requester_id=_user_actor(user), reason=str(payload.get('reason') or ''), ttl_seconds=int(payload.get('ttl_seconds') or 900)))

@router.post('/pam/approvals/{approval_id}/decision')
def decide_pam_approval(approval_id: str, payload: dict = Body(...), user=require_permission('pam', 'approve')):
    return _pam_call(lambda: decide_approval(approval_id, approver_id=_user_actor(user), approved=bool(payload.get('approved')), mfa_verified=bool(payload.get('mfa_verified')), decision_note=str(payload.get('decision_note') or ''), tenant_id=_user_tenant(user)))

@router.post('/pam/change-transactions')
def create_pam_change_transaction(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: create_change_transaction(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), device_id=payload.get('device_id'), created_by=_user_actor(user), ticket_id=payload.get('ticket_id'), risk_level=str(payload.get('risk_level') or 'L3'), diff=_as_dict(payload.get('diff')), rollback_plan=_as_dict(payload.get('rollback_plan')), target_type=str(payload.get('target_type') or 'device'), target_name=str(payload.get('target_name') or ''), config_diff_id=payload.get('config_diff_id'), commit_model=str(payload.get('commit_model') or 'direct')))

@router.post('/pam/sessions/{session_id}/interventions')
def intervene_pam_session(session_id: str, payload: dict = Body(...), user=require_permission('pam', 'intervene')):
    return _pam_call(lambda: record_session_intervention(tenant_id=_user_tenant(user), session_id=session_id, action=str(payload.get('action') or ''), actor_id=_user_actor(user), reason=str(payload.get('reason') or '')))

@router.post('/pam/jit-grants')
def create_pam_jit_grant(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    actor = _user_actor(user)
    subject = str(payload.get('subject_user_id') or actor) if user.get('role') == 'Administrator' else actor
    return _pam_call(lambda: create_jit_grant(tenant_id=_user_tenant(user), subject_user_id=subject, scope=_as_dict(payload.get('scope')), allowed_actions=_as_list(payload.get('allowed_actions')), denied_actions=_as_list(payload.get('denied_actions')), created_by=actor, reason=str(payload.get('reason') or ''), starts_at=payload.get('starts_at'), ends_at=payload.get('ends_at'), break_glass=bool(payload.get('break_glass')), mfa_verified=bool(payload.get('mfa_verified'))))

@router.post('/pam/jit-grants/{grant_id}/revoke')
def revoke_pam_jit_grant(grant_id: str, user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: revoke_jit_grant(grant_id, tenant_id=_user_tenant(user), actor_id=_user_actor(user)))

@router.post('/pam/jit-grants/{grant_id}/check')
def check_pam_jit_grant(grant_id: str, payload: dict = Body(...), user=require_permission('pam', 'view')):
    return check_jit_grant(grant_id=grant_id, tenant_id=_user_tenant(user), subject_user_id=_user_actor(user), action=str(payload.get('action') or ''), at=payload.get('at'))

@router.post('/pam/break-glass/{grant_id}/review')
def review_pam_break_glass(grant_id: str, payload: dict = Body(...), user=require_permission('pam', 'approve')):
    return _pam_call(lambda: review_break_glass(grant_id=grant_id, tenant_id=_user_tenant(user), reviewed_by=_user_actor(user), accepted=bool(payload.get('accepted')), note=str(payload.get('note') or '')))

@router.post('/pam/file-transfers')
def audit_pam_file_transfer(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: record_file_transfer(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), actor_id=_user_actor(user), file_name=str(payload.get('file_name') or ''), direction=str(payload.get('direction') or ''), content_hash=str(payload.get('content_hash') or ''), size_bytes=int(payload.get('size_bytes') or 0), approved=bool(payload.get('approved')), mfa_verified=bool(payload.get('mfa_verified'))))

@router.post('/pam/batch-operations')
def create_pam_batch_operation(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: create_batch_operation(tenant_id=_user_tenant(user), created_by=_user_actor(user), target_ids=_as_list(payload.get('target_ids')), command_risk_score=int(payload.get('command_risk_score') or 70), asset_criticality=str(payload.get('asset_criticality') or 'normal'), topology_impact=int(payload.get('topology_impact') or 0), concurrency=int(payload.get('concurrency') or 1), canary_count=int(payload.get('canary_count') or 1), failure_threshold=float(payload.get('failure_threshold') or 0.1), change_transaction_id=payload.get('change_transaction_id'), scheduled_at=payload.get('scheduled_at')), catch=(TypeError, ValueError))

@router.post('/pam/batch-operations/{operation_id}/progress')
def update_pam_batch_progress(operation_id: str, payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: update_batch_progress(operation_id=operation_id, tenant_id=_user_tenant(user), completed_count=int(payload.get('completed_count') or 0), failed_count=int(payload.get('failed_count') or 0)), catch=(TypeError, ValueError))

@router.post('/pam/deferred-actions')
def create_pam_deferred_action(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: create_deferred_action(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), command_event_id=payload.get('command_event_id'), action_code=str(payload.get('action_code') or ''), execute_at=str(payload.get('execute_at') or ''), created_by=_user_actor(user), risk_level=str(payload.get('risk_level') or 'L3'), reason=str(payload.get('reason') or '')))

@router.post('/pam/behavior-risk')
def detect_pam_behavior_risk(payload: dict = Body(...), user=require_permission('pam', 'view')):
    return detect_behavior_risk(tenant_id=_user_tenant(user), user_id=_user_actor(user), session_id=payload.get('session_id'), metrics=_as_dict(payload.get('metrics')))

@router.post('/pam/tacacs/reconcile')
def reconcile_pam_tacacs(payload: dict = Body(...), user=require_permission('pam', 'view')):
    return reconcile_tacacs_event(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), command_event_id=payload.get('command_event_id'), nexora_action=str(payload.get('nexora_action') or ''), external_action=str(payload.get('external_action') or ''), metadata=_as_dict(payload.get('metadata')))

@router.post('/pam/rollback-checkpoints')
def create_pam_rollback_checkpoint(payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: create_rollback_checkpoint(tenant_id=_user_tenant(user), change_transaction_id=str(payload.get('change_transaction_id') or ''), device_id=payload.get('device_id'), checkpoint_type=str(payload.get('checkpoint_type') or 'pre_change'), snapshot_id=payload.get('snapshot_id'), details=_as_dict(payload.get('details'))))

@router.post('/pam/rollback-checkpoints/{checkpoint_id}/verify')
def verify_pam_rollback_checkpoint(checkpoint_id: str, payload: dict = Body(...), user=require_permission('pam', 'create_change')):
    return _pam_call(lambda: verify_rollback_checkpoint(checkpoint_id=checkpoint_id, tenant_id=_user_tenant(user), health_state=str(payload.get('health_state') or 'UNKNOWN'), passed=bool(payload.get('passed')), details=_as_dict(payload.get('details'))))

@router.post('/pam/sessions/{session_id}/summary')
def summarize_pam_session(session_id: str, user=require_permission('pam', 'view')):
    return _pam_call(lambda: generate_session_summary(tenant_id=_user_tenant(user), session_id=session_id))

@router.get('/pam/command-events/{command_event_id}/risk-explanation')
def explain_pam_command_risk(command_event_id: str, user=require_permission('pam', 'view')):
    return _pam_call(lambda: explain_command_risk(command_event_id=command_event_id, tenant_id=_user_tenant(user)), status_code=404)

@router.post('/pam/external-events')
def queue_pam_external_event(payload: dict = Body(...), user=require_permission('pam', 'view')):
    return _pam_call(lambda: queue_external_event(tenant_id=_user_tenant(user), session_id=payload.get('session_id'), event_type=str(payload.get('event_type') or 'pam.audit'), destination_type=str(payload.get('destination_type') or 'json'), payload=_as_dict(payload.get('payload'))))
def _cleanup_old_sessions():
    with _db_conn() as conn:
        try:
            row = conn.execute("SELECT value FROM system_settings WHERE key = 'pam_retention_days'").fetchone()
            days = int(row[0]) if row else 30
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%S+00:00')
            old = conn.execute("SELECT * FROM pam_sessions WHERE created_at < ? AND (COALESCE(recording_path, '') <> '' OR COALESCE(recording_spool_path, '') <> '' OR COALESCE(object_key, '') <> '')", (cutoff,)).fetchall()
            if not old:
                return
            logger.info(f"[PAM PURGE] Found {len(old)} sessions older than {days} days")
            for s in old:
                try:
                    delete_pam_recording(s)
                    conn.execute("UPDATE pam_sessions SET recording_path='', recording_spool_path='', object_key='', storage_status='DELETED', storage_error='', storage_updated_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(), s['id']))
                except Exception as exc:
                    logger.error(f"[PAM PURGE] Failed to delete recording for {s['id']}: {exc}")
            conn.commit()
        except Exception as exc:
            logger.error(f"[PAM PURGE] Cleanup task failed: {exc}")
def _update_session_status(session_id: str, status: str, close_reason: str = None, recording_spool_path: str = None):
    with _db_conn() as conn:
        now = _utc_now()
        if status in ('closed', 'error', 'timeout'):
            row = conn.execute('SELECT * FROM pam_sessions WHERE id = ?', (session_id,)).fetchone()
            keys = row.keys() if row else ()
            spool = recording_spool_path or (str(row['recording_spool_path'] or '') if row and 'recording_spool_path' in keys else '')
            legacy = str(row['recording_path'] or '') if row and 'recording_path' in keys else ''
            duration = _calc_duration(row['connected_at'] or row['created_at']) if row else 0
            conn.execute("UPDATE pam_sessions SET status=?, closed_at=?, close_reason=?, duration_seconds=?, recording_spool_path=?, storage_status = CASE WHEN ? <> '' AND COALESCE(object_key, '') = '' THEN 'PENDING' ELSE storage_status END, updated_at=? WHERE id=?", (status, now, close_reason, duration, spool, spool, now, session_id))
            conn.commit()
            if spool:
                threading.Thread(target=_scan_and_finalize_recording, args=(session_id, spool), daemon=True, name=f'pam-recording-finalize-{session_id[:12]}').start()
            elif legacy:
                threading.Thread(target=_scan_session_for_risk, args=(session_id, legacy), daemon=True).start()
            else:
                threading.Thread(target=_scan_session_for_risk, args=(session_id, ''), daemon=True).start()
            threading.Thread(target=_cleanup_old_sessions, daemon=True).start()
            return
        if recording_spool_path:
            conn.execute("UPDATE pam_sessions SET status=?, recording_spool_path=?, storage_status='PENDING', storage_error='', connected_at=?, updated_at=? WHERE id=?", (status, recording_spool_path, now, now, session_id))
        else:
            conn.execute("UPDATE pam_sessions SET status=?, updated_at=? WHERE id=?", (status, now, session_id))
        conn.commit()

@router.post('/pam/access-request')
def create_access_request(payload: AccessRequestIn, user=require_permission('pam', 'request_approval')):
    level = (payload.access_level or 'normal').strip().lower()
    if level not in ('normal', 'admin'):
        raise HTTPException(status_code=400, detail='Invalid access_level')
    with _db_conn() as conn:
        if not (asset := conn.execute('SELECT id, hostname, management_ip FROM physical_assets WHERE id = ?', (payload.asset_id,)).fetchone()):
            raise HTTPException(status_code=404, detail='Asset not found')
        req_id, now, expires_at, status = f"pam-req-{uuid.uuid4().hex[:12]}", _utc_now(), _future_utc(5), 'approved' if level == 'normal' else 'pending'
        conn.execute("INSERT INTO pam_access_requests (id, asset_id, requester_user_id, requester_username, access_level, reason, status, expires_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (req_id, payload.asset_id, user.get('user_id') or user.get('id') or '', user['username'], level, payload.reason, status, expires_at, now, now))
        conn.commit()
    return {'request_id': req_id, 'access_level': level, 'status': status, 'expires_at': expires_at, 'asset': dict(asset)}

@router.get('/pam/access-requests')
def list_access_requests(status: str = '', requester_username: str = '', limit: int = 50, user=require_permission('pam', 'view')):
    _enforce_requester_scope(requester_username, user)
    if user.get('role') != 'Administrator':
        requester_username = user['username']
    conds, params = [], []
    if status:
        conds.append('status = ?')
        params.append(status.strip().lower())
    if requester_username:
        conds.append('requester_username = ?')
        params.append(requester_username.strip())
    where = f"WHERE {' AND '.join(conds)}" if conds else ''
    with _db_conn() as conn:
        rows = conn.execute(f'SELECT * FROM pam_access_requests {where} ORDER BY created_at DESC LIMIT ?', [*params, max(1, min(limit, 200))]).fetchall()
    return {'items': [dict(r) for r in rows]}
def _review_access_request(request_id: str, payload: AccessReviewIn, user: dict, target_status: str) -> dict:
    with _db_conn() as conn:
        if not (row := conn.execute('SELECT * FROM pam_access_requests WHERE id = ? FOR UPDATE', (request_id,)).fetchone()):
            raise HTTPException(status_code=404, detail='Request not found')
        if target_status == 'approved':
            actor_id = str(user.get('user_id') or user.get('id') or '')
            if (actor_id and str(row['requester_user_id'] or '') == actor_id) or row['requester_username'] == user['username']:
                raise HTTPException(status_code=403, detail='Cannot approve your own access request')
        if row['status'] != 'pending':
            return {'ok': True, 'status': row['status'], 'message': 'Already finalized'}
        now = _utc_now()
        if target_status == 'approved':
            expires_at = _future_utc(max(1, min(payload.ttl_minutes, 30)))
            conn.execute("UPDATE pam_access_requests SET status='approved', reviewer_username=?, review_comment=?, expires_at=?, updated_at=? WHERE id=?", (user['username'], payload.comment, expires_at, now, request_id))
            conn.commit()
            return {'ok': True, 'status': 'approved', 'request_id': request_id, 'expires_at': expires_at}
        conn.execute("UPDATE pam_access_requests SET status='rejected', reviewer_username=?, review_comment=?, updated_at=? WHERE id=?", (user['username'], payload.comment, now, request_id))
        conn.commit()
        return {'ok': True, 'status': 'rejected', 'request_id': request_id}

@router.post('/pam/access-requests/{request_id}/approve')
def approve_access_request(request_id: str, payload: AccessReviewIn, user=require_permission('pam', 'approve')):
    return _review_access_request(request_id, payload, user, 'approved')

@router.post('/pam/access-requests/{request_id}/reject')
def reject_access_request(request_id: str, payload: AccessReviewIn, user=require_permission('pam', 'approve')):
    return _review_access_request(request_id, payload, user, 'rejected')

@router.post('/pam/mfa/request')
async def request_mfa(data: dict):
    import random
    from services import notification_service
    username, approver_id = data.get("username", "Admin"), data.get("approver_id")
    if not approver_id:
        return {"success": False, "error": "请先选择审批人"}
    now, last = time.time(), mfa_store.get(username)
    if last and (now - last.get('last_sent_at', 0)) < 60:
        return {"success": False, "error": f"发送频率过快，请在 {int(60 - (now - last.get('last_sent_at', 0)))} 秒后重试"}
    code, index = f"{random.randint(100000, 999999)}", f"{random.randint(1, 99):02d}"
    mfa_store[username] = {"code": code, "nonce": index, "expire": now + 300, "last_sent_at": now}
    feishu_url, approver_name = "", "Admin"
    with _db_conn() as conn:
        if row := conn.execute("SELECT username, notification_channels FROM users WHERE id = ?", (approver_id,)).fetchone():
            approver_name = row['username']
            try:
                feishu_url = json.loads(row['notification_channels'] or '{}').get('feishu', {}).get('webhook_url') or ''
            except Exception:
                pass
        if not feishu_url and (grow := conn.execute("SELECT webhook_url FROM global_notification_channels WHERE platform = 'feishu'").fetchone()) and grow[0]:
            feishu_url = grow[0]
    if not feishu_url:
        return {"success": False, "error": f"未检测到飞书配置。请确保审批人 {approver_name} 或全局设置中已配置 Webhook 地址。"}
    ok, msg = notification_service.send_feishu_mfa_access_code(feishu_url, username, code, expires_min=5, approver_name=approver_name, index=index)
    if ok:
        return {"success": True, "index": index, "message": f"验证码 [索引 #{index}] 已成功发送至审批人 {approver_name} 的飞书"}
    logger.error(f"[MFA] Feishu send failed: {msg}")
    return {"success": False, "error": f"飞书推送失败: {msg}"}

@router.post('/pam/sessions/{session_id}/export')
async def export_session_video(session_id: str):
    import shutil
    msg = "服务器未安装渲染引擎 (agg)。请在服务器上安装 asciinema-agg 以支持视频导出。" if not shutil.which('agg') else "导出功能暂处于维护状态，请下载 .cast 文件使用本地播放器查看。"
    return {"success": False, "error": msg}

@router.post('/pam/mfa/verify')
async def verify_mfa(data: dict):
    ok, err = _verify_mfa_totp(data.get("current_username"), data.get("fixed_password"), data.get("mfa_code"))
    return {"success": True} if ok else {"success": False, "error": err}
