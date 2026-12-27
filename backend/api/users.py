import asyncio
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
import random
import re
import secrets as _secrets
import struct
import threading as _session_cache_threading
import time
import uuid
import bcrypt
from fastapi import APIRouter, Body, HTTPException, Request, Response
from slowapi import Limiter
from core.client_ip import client_ip_for_rate_limit, resolve_client_address
from core.config import settings
from core.rbac import BUSINESS_PROFILES, VIEWER_PROFILES, enforce_resource_scope, is_global_administrator, is_system_administrator, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from services import notification_service
from services.audit_service import log_audit_event
from services.auth_ticket_store import captcha_tickets as _captcha_store, mfa_tickets as _mfa_store
router = APIRouter()
logger = logging.getLogger(__name__)
limiter = Limiter(key_func=client_ip_for_rate_limit)
ALLOWED_CHANGE_GROUPS = {'requester', 'initial_reviewer', 'final_approver', 'implementer'}
_sessions: dict[str, dict] = {}
_SESSION_TTL = max(300, int(settings.SESSION_TTL_SECONDS))
_SESSION_IDLE_TIMEOUT = max(60, int(getattr(settings, 'SESSION_IDLE_TIMEOUT_SECONDS', 1800)))
_SESSION_TOUCH_THROTTLE_SECONDS = 30.0
_login_failures: dict[str, dict] = {}
_MAX_LOGIN_ATTEMPTS, _LOCKOUT_SECONDS = 10, 900
GRAFANA_SESSION_COOKIE = 'nexora_grafana_session'
_SESSION_CACHE_LOCK = _session_cache_threading.Lock()
_SESSION_CACHE: dict[tuple[str, str], tuple[float, float, dict]] = {}
_SESSION_CACHE_MAX_ENTRIES = 2048
_RESET_CODE_EXPIRE_MIN, _RESET_CODE_LENGTH, _RESET_TICKET_TTL = 5, 6, 600
_RESET_TICKET_SECRET = os.environ.get("NETOPS_RESET_SECRET") or os.urandom(32).hex()
_USER_FULL_COLS = 'id, username, role, role_profile, status, last_login as lastLogin, avatar_url, group_name, change_groups_json, notification_channels, preferred_language, display_name, phone, email, mfa_enabled, ai_copilot_enabled'
_USER_CREATE_COLS = 'id, username, role, role_profile, status, last_login as lastLogin, avatar_url, group_name, change_groups_json, notification_channels, preferred_language, display_name, phone, email, ai_copilot_enabled'
_USER_LOGIN_PROFILE_COLS = 'id, username, role, role_profile, avatar_url, group_name, change_groups_json, notification_channels, preferred_language, mfa_enabled, ai_copilot_enabled'
_USER_SESSION_COLS = 'id, username, role, role_profile, avatar_url, group_name, change_groups_json, notification_channels, preferred_language, display_name, phone, email, mfa_enabled, ai_copilot_enabled'
_GLOBAL_CHANNELS_SQL = 'SELECT platform, webhook_url, enabled, secret, creator_username FROM global_notification_channels'
_PROFILE_DEFAULT_SCOPES = {
    'Change Requester': (
        ('asset', ['view']), ('pam', ['create_change', 'view']), ('change_order', ['create', 'update', 'view']),
        ('incident_ticket', ['view', 'create', 'confirm_close', 'cancel', 'link_change_order']),
        ('service_request', ['view', 'create', 'confirm_complete', 'cancel', 'link_change_order']), ('service_catalog', ['view']),
    ),
    'Platform Viewer': tuple(
        (rt, ['view']) for rt in (
            'asset', 'rack', 'wan_link', 'platform', 'command', 'textfsm', 'playbook', 'script',
            'change_order', 'incident_ticket', 'service_request', 'service_catalog',
            'knowledge_source', 'knowledge_catalog', 'knowledge_collection',
        )
    ),
}
_READ_ONLY_COPILOT_PROFILES = frozenset(_PROFILE_DEFAULT_SCOPES)
_USER_DELETE_HISTORY_CHECKS = (
    ("audit_events", "actor_id = ?"),
    ("change_orders", "requester_id = ? OR approver_id = ? OR initial_reviewer_id = ? OR final_approver_id = ? OR assigned_initial_reviewer_id = ? OR assigned_final_approver_id = ? OR emergency_review_owner_id = ?"),
    ("incident_tickets", "created_by_id = ? OR assignee_id = ?"),
    ("service_requests", "requester_id = ? OR assignee_id = ?"),
    ("pam_sessions", "platform_user_id = ? OR remote_desktop_requester_id = ?"),
    ("pam_approval_requests", "requester_id = ? OR approver_id = ?"),
    ("scripts", "created_by_id = ? OR approver_id = ?"),
    ("scheduled_jobs", "created_by_id = ?"),
)
_USER_DELETE_CLEANUP_SQL = tuple(
    f'DELETE FROM {t} WHERE user_id = ?' for t in (
        'sessions', 'user_resource_scopes', 'notification_reads', 'topology_layouts',
        'change_order_bookmarks', 'ticket_assignment_group_members', 'legacy_user_rbac_assignments',
    )
)
_PASSWORD_RULES = (
    (r'[A-Z]', '密码必须包含至少一个大写字母 (A-Z) / Password must contain at least one uppercase letter'),
    (r'[a-z]', '密码必须包含至少一个小写字母 (a-z) / Password must contain at least one lowercase letter'),
    (r'[0-9]', '密码必须包含至少一个数字 (0-9) / Password must contain at least one digit'),
    (r'[!@#$%^&*()_+\-=\[\]{}|;:\'",.<>?/\\`~]', '密码必须包含至少一个特殊字符 (如 !@#$%^&* 等) / Password must contain at least one special character'),
)
_WEAK_PASSWORD_PATTERNS = ('password', '12345678', 'qwerty', 'admin123', 'letmein', 'welcome', 'changeme')
_WEBHOOK_MASK_RULES = (('/hook/', 12, '-****-****-****-'), ('access_token=', 8, '****'), ('key=', 8, '****'))
@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()
def _db_exec(sql: str, params: tuple = ()) -> None:
    with _db() as conn:
        conn.execute(sql, params)
        conn.commit()
def _bearer_token(request: Request | None) -> str:
    auth = request.headers.get('Authorization', '') if request else ''
    return auth.replace('Bearer ', '', 1) if auth.startswith('Bearer ') else ''
def _audit_net(request) -> dict:
    """Client address and user agent for audit rows, resolved once per request."""
    resolved = resolve_client_address(request)
    headers = getattr(request, "headers", None) or {}
    return {"source_ip": resolved.ip, "ip_source": resolved.source, "user_agent": str(headers.get("user-agent") or "")[:256] or None}
def _audit_identity(event_type: str, summary: str, request: Request | None, *, severity: str = 'medium', status: str = 'success', actor_id: str | None = None, actor_username: str = '', actor_role: str = 'unknown', target_type: str = 'session', target_id: str | None = None, target_name: str | None = None, details: dict | None = None, audit_net: dict | None = None) -> None:
    extra = {k: v for k, v in (('actor_id', actor_id), ('target_id', target_id), ('target_name', target_name), ('details', details)) if v is not None}
    log_audit_event(event_type=event_type, category='identity', severity=severity, status=status, summary=summary, actor_username=actor_username, actor_role=actor_role, target_type=target_type, **(audit_net if audit_net is not None else _audit_net(request)), **extra)
def _normalize_account_profile(role: str, requested_profile) -> str:
    profile = str(requested_profile or '').strip()
    if role == 'Administrator':
        if profile and profile != 'System Administrator':
            raise HTTPException(status_code=400, detail='Unsupported administrator profile')
        return profile
    if role != 'Viewer':
        return ''
    if (effective := profile or 'Change Requester') not in VIEWER_PROFILES:
        raise HTTPException(status_code=400, detail='Unsupported account profile')
    return effective
def _is_system_admin_row(row) -> bool:
    return row is not None and str(row['role'] or '').strip() == 'Administrator' and str(row['role_profile'] or '').strip() == 'System Administrator'
def _count_active_system_admins(conn, *, exclude_user_id: str | None = None) -> int:
    sql = "SELECT COUNT(*) AS cnt FROM users WHERE role = 'Administrator' AND role_profile = 'System Administrator' AND status = 'active'"
    row = conn.execute(sql + (" AND id != ?" if exclude_user_id else ""), (exclude_user_id,) if exclude_user_id else ()).fetchone()
    return int((row['cnt'] if row is not None else 0) or 0)
def _ensure_admin_mutation_allowed(actor: dict, *, target_row=None, target_role: str | None = None, target_profile: str | None = None) -> None:
    actor_is_sys_admin = is_system_administrator(actor)
    if target_row is not None and _is_system_admin_row(target_row) and not actor_is_sys_admin:
        raise HTTPException(status_code=403, detail='Only a System Administrator may manage System Administrator accounts')
    current_role = str(target_row['role'] or '').strip() if target_row is not None else ''
    if (current_role == 'Administrator' or str(target_role or '').strip() == 'Administrator' or str(target_profile or '').strip() == 'System Administrator') and not actor_is_sys_admin:
        raise HTTPException(status_code=403, detail='Only a System Administrator may create or modify Administrator accounts')
def _ensure_not_last_system_admin(conn, existing, user_id: str, detail: str) -> None:
    if _is_system_admin_row(existing) and _count_active_system_admins(conn, exclude_user_id=user_id) < 1:
        raise HTTPException(status_code=409, detail=detail)
def _require_admin_tenant_scope(actor: dict) -> tuple[bool, str]:
    global_admin, actor_tenant_id = is_global_administrator(actor), str(actor.get('tenant_id') or '').strip()
    if TENANT_ISOLATION_ENABLED and not actor_tenant_id and not global_admin:
        raise HTTPException(status_code=403, detail='Administrator must be assigned to a tenant')
    return global_admin, actor_tenant_id
def _load_admin_target(conn, actor: dict, user_id: str, action: str, *, global_admin: bool, actor_tenant_id: str):
    if not (existing := conn.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()):
        raise HTTPException(status_code=404, detail='User not found')
    if TENANT_ISOLATION_ENABLED and not global_admin and str(existing['tenant_id'] or '').strip() != actor_tenant_id:
        raise HTTPException(status_code=404, detail='User not found')
    enforce_resource_scope(actor, 'user', action, tenant_id=None if global_admin or not TENANT_ISOLATION_ENABLED else actor_tenant_id)
    return existing
def _user_has_history_references(conn, user_id: str) -> str | None:
    return next((t for t, pred in _USER_DELETE_HISTORY_CHECKS if conn.execute(f"SELECT 1 FROM {t} WHERE {pred} LIMIT 1", tuple([user_id] * pred.count('?'))).fetchone()), None)
async def _hash_password(plain: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(None, lambda: bcrypt.hashpw(plain.encode('utf-8'), bcrypt.gensalt()).decode('utf-8'))
def _is_bcrypt_hash(value: str) -> bool:
    return value.startswith(('$2b$', '$2a$'))
async def _verify_password(plain: str, hashed: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(None, lambda: bcrypt.checkpw(plain.encode('utf-8'), hashed.encode('utf-8'))) if _is_bcrypt_hash(hashed) else plain == hashed
def _validate_password_strength(password: str) -> str | None:
    if len(password) < 10:
        return '密码长度不能少于10位 / Password must be at least 10 characters'
    for pattern, message in _PASSWORD_RULES:
        if not re.search(pattern, password):
            return message
    lower = password.lower()
    return next((f'密码不能包含常见弱口令片段 ({wp}) / Password contains commonly used weak pattern' for wp in _WEAK_PASSWORD_PATTERNS if wp in lower), None)
def _validate_new_user_fields(username: str, password: str, display_name: str, phone: str, email: str, role: str, group_name: str) -> str | None:
    checks = (
        (bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]{2,31}', username)), 'Username must start with a letter and contain 3-32 letters, digits, dot, underscore, or hyphen'),
        (not (pwd_err := _validate_password_strength(password)), pwd_err or ''),
        (bool(re.fullmatch(r"[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff .'-]{1,49}", display_name)), 'Display name must contain 2-50 Chinese or English characters'),
        (bool(re.fullmatch(r'\+?[0-9][0-9\s().-]{6,24}', phone)) and 7 <= len(re.sub(r'\D', '', phone)) <= 15, 'Phone must contain 7-15 digits and may include a country code'),
        (len(email) <= 254 and bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]{2,}', email)), 'Enter a valid email address'),
        (role in ('Administrator', 'Operator', 'Viewer'), 'Invalid role'),
        (len(group_name) <= 100, 'Group name must be 100 characters or fewer'),
    )
    return next((msg for ok, msg in checks if not ok), None)
def _normalize_change_groups(raw_groups) -> list[str]:
    return list(dict.fromkeys(v for item in (raw_groups if isinstance(raw_groups, (list, tuple, set)) else ()) if (v := str(item or '').strip()) in ALLOWED_CHANGE_GROUPS))
def _mask_webhook_url(url: str) -> str:
    if not url:
        return ''
    for sep, min_len, mask in _WEBHOOK_MASK_RULES:
        if sep in url and (sep != '/hook/' or 'feishu.cn' in url):
            base, token = url.split(sep, 1)
            return f"{base}{sep}{f'{token[:4]}{mask}{token[-4:]}' if len(token) > min_len else '****'}"
    return f"{url[:12]}***{url[-6:]}" if len(url) > 24 else '***'
def _clean_unmasked(value: object) -> str:
    return '' if ('***' in (s := str(value or '').strip()) or '****' in s) else s
def _fetch_global_notification_channels() -> list[dict]:
    with _db() as conn:
        return [dict(r) for r in conn.execute(_GLOBAL_CHANNELS_SQL).fetchall()]
def _build_user_channels(user_channels: dict, shared_rows: list[dict]) -> dict:
    user_channels = user_channels if isinstance(user_channels, dict) else {}
    shared_by_platform = {r['platform']: r for r in shared_rows}
    out: dict[str, dict] = {}
    for platform in (*shared_by_platform, *(p for p in ('feishu', 'dingtalk', 'wechat', 'email') if p not in shared_by_platform)):
        s_row, pref = shared_by_platform.get(platform), user_channels.get(platform, {})
        pref = pref if isinstance(pref, dict) else {}
        p_url, p_sec = _clean_unmasked(pref.get('webhook_url')), _clean_unmasked(pref.get('secret'))
        eff_url = p_url or ((s_row.get('webhook_url') or '').strip() if s_row else '')
        eff_sec = p_sec or (str(s_row.get('secret') or '').strip() if s_row else '')
        enabled = bool(pref.get('enabled')) if 'enabled' in pref else (bool(s_row.get('enabled')) if s_row else bool(p_url))
        entry: dict = {'webhook_url': _mask_webhook_url(eff_url), 'enabled': enabled, 'secret': '***' if eff_sec else '', 'creator_username': s_row.get('creator_username') if s_row else ''}
        if platform == 'email':
            entry.update({'active_enabled': pref.get('active_enabled') is not False, 'recovery_enabled': pref.get('recovery_enabled') is not False})
        out[platform] = entry
    return out
def _safe_json(raw: object, default):
    try:
        return json.loads(raw or ('{}' if isinstance(default, dict) else '[]'))
    except Exception:
        return default
def _hydrate_user_row(row, shared_channels: list[dict] | None = None) -> dict:
    result = dict(row)
    user_channels = _safe_json(result.get('notification_channels'), {})
    try:
        result['notification_channels'] = _build_user_channels(user_channels, _fetch_global_notification_channels() if shared_channels is None else shared_channels)
    except Exception as exc:
        logger.error(f"Error hydrating user row: {exc}")
        result['notification_channels'] = user_channels
    result['change_groups'] = _normalize_change_groups(_safe_json(result.pop('change_groups_json', None), []))
    for field in ('group_name', 'display_name', 'phone', 'email'):
        result[field] = str(result.get(field) or '')
    result['ai_copilot_enabled'] = str(result.get('role') or '') == 'Viewer' and str(result.get('role_profile') or '').strip() in _READ_ONLY_COPILOT_PROFILES and bool(result.get('ai_copilot_enabled', 0))
    return result
def _grant_profile_scopes(conn, user_id: str, tenant_id: str, role_profile: str) -> None:
    if not (scopes := _PROFILE_DEFAULT_SCOPES.get(role_profile)):
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    for resource_type, actions in scopes:
        conn.execute("INSERT INTO user_resource_scopes (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at) VALUES (?, ?, ?, 'tenant', ?, ?, ?)", (f"scope-{uuid.uuid4().hex[:12]}", user_id, resource_type, tenant_id, json.dumps(actions), now_iso))
def _check_lockout(username: str) -> int | None:
    with _db() as conn:
        row = conn.execute('SELECT locked_until FROM login_failures WHERE username = ?', (username,)).fetchone()
    locked_until = (row['locked_until'] or 0) if row else 0
    return int(locked_until - time.time()) if (locked_until and time.time() < locked_until) else None
def _record_login_failure(username: str):
    with _db() as conn:
        row = conn.execute('SELECT count, locked_until FROM login_failures WHERE username = ?', (username,)).fetchone()
        new_count = (row['count'] + 1) if row else 1
        locked_until = time.time() + _LOCKOUT_SECONDS * min(max(1, new_count // _MAX_LOGIN_ATTEMPTS), 4) if new_count >= _MAX_LOGIN_ATTEMPTS else 0
        conn.execute('INSERT INTO login_failures (username, count, locked_until) VALUES (?, ?, ?) ON CONFLICT(username) DO UPDATE SET count = ?, locked_until = ?', (username, new_count, locked_until, new_count, locked_until))
        conn.commit()
def _clear_login_failures(username: str):
    _db_exec('DELETE FROM login_failures WHERE username = ?', (username,))
def _raise_locked(remaining: int, prefix: str) -> None:
    raise HTTPException(status_code=429, detail=f"{prefix}请在 {remaining} 秒（约 {max(1, (remaining + 59) // 60)} 分钟）后再试，或联系系统管理员。")
def _create_token() -> str:
    return hmac.new(os.urandom(32), str(time.time()).encode(), hashlib.sha256).hexdigest()
def generate_totp_secret() -> str:
    return base64.b32encode(_secrets.token_bytes(10)).decode('utf-8').replace('=', '')
def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    try:
        cleaned = secret.strip().replace(" ", "")
        key, val_code = base64.b32decode(cleaned + '=' * ((8 - len(cleaned) % 8) % 8), casefold=True), int(code.strip())
    except Exception:
        return False
    step = int(time.time() / 30)
    for t in range(step - window, step + window + 1):
        digest = hmac.new(key, struct.pack(">Q", t), hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        if (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000 == val_code:
            return True
    return False
def _clean_expired_captchas():
    _captcha_store.purge_expired()
def _generate_cyber_captcha() -> dict:
    _clean_expired_captchas()
    code, captcha_id, w, h = ''.join(random.choices("3456789ABCDEFGHJKLMNPQRSTUVWXY", k=4)), uuid.uuid4().hex, 120, 40
    colors = [("#1d4ed8", "#2563eb"), ("#6d28d9", "#7c3aed"), ("#047857", "#059669"), ("#be185d", "#db2777")]
    random.shuffle(colors)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="border-radius:10px;background:#f8fafc;overflow:hidden;border:1px solid rgba(226,232,240,0.9);">'
        '<defs><linearGradient id="bgG" x1="0%" y1="0%" x2="100%" y2="100%"><stop offset="0%" stop-color="#ffffff"/><stop offset="100%" stop-color="#f1f5f9"/></linearGradient></defs>'
        f'<rect width="{w}" height="{h}" fill="url(#bgG)"/>',
        *(f'<line x1="{x}" y1="0" x2="{x}" y2="{h}" stroke="rgba(148,163,184,0.12)" stroke-width="1"/>' for x in range(12, w, 16)),
        *(f'<line x1="0" y1="{y}" x2="{w}" y2="{y}" stroke="rgba(148,163,184,0.12)" stroke-width="1"/>' for y in range(8, h, 10)),
        *(f'<path d="M 0 {random.randint(8, h - 8)} C {random.randint(25, 55)} {random.randint(4, h - 4)}, {random.randint(65, 95)} {random.randint(4, h - 4)}, {w} {random.randint(8, h - 8)}" stroke="{random.choice(["#3b82f6", "#8b5cf6", "#06b6d4", "#10b981"])}" stroke-width="1.2" fill="none" opacity="0.3"/>' for _ in range(2)),
        *(f'<circle cx="{random.randint(4, w - 4):.1f}" cy="{random.randint(4, h - 4):.1f}" r="{random.uniform(0.7, 1.4):.1f}" fill="{random.choice(["#3b82f6", "#8b5cf6", "#10b981", "#64748b"])}" opacity="{random.uniform(0.2, 0.5):.2f}"/>' for _ in range(16)),
        *(f'<text x="{(x := [14, 40, 66, 92][i] + random.randint(-2, 2))}" y="{(y := 27 + random.randint(-2, 2))}" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, monospace, sans-serif" font-size="{random.randint(20, 23)}" font-weight="800" fill="{colors[i][0]}" transform="rotate({random.randint(-10, 10)} {x} {y})" letter-spacing="1">{ch}</text>' for i, ch in enumerate(code)),
        '</svg>',
    ]
    _captcha_store.put(captcha_id, {"code": code.upper()}, 300)
    return {"captcha_id": captcha_id, "image": "data:image/svg+xml;base64," + base64.b64encode(''.join(svg).encode('utf-8')).decode('utf-8'), "expires_in": 300}
def _verify_captcha(captcha_id: str, code: str) -> bool:
    entry = _captcha_store.consume(captcha_id) if (captcha_id and code) else None
    return bool(entry) and entry.get('code', '').strip().upper() == code.strip().upper()
@router.get("/captcha/generate")
@limiter.limit("60/minute")
async def generate_captcha(request: Request):
    return {"success": True, **_generate_cyber_captcha()}
def _session_cache_ttl_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get('SESSION_CACHE_TTL_SECONDS', '15')))
    except (TypeError, ValueError):
        return 15.0
def _session_cache_namespace() -> str:
    return os.environ.get('DATABASE_URL', '')
def invalidate_session_cache(*, token: str | None = None, user_id: str | None = None, username: str | None = None, clear_all: bool = False) -> None:
    with _SESSION_CACHE_LOCK:
        if clear_all:
            return _SESSION_CACHE.clear()
        ns = _session_cache_namespace()
        if token:
            _SESSION_CACHE.pop((ns, token), None)
        if user_id or username:
            uid, uname = str(user_id or '').strip(), str(username or '').strip().lower()
            for k in [k for k, (_, _, p) in _SESSION_CACHE.items() if k[0] == ns and ((uid and str(p.get('user_id') or '') == uid) or (uname and str(p.get('username') or '').lower() == uname))]:
                _SESSION_CACHE.pop(k, None)
def _session_is_expired(created_at: float, last_active_at: float, now_wall: float) -> bool:
    return (now_wall - created_at) > _SESSION_TTL or (now_wall - last_active_at) > _SESSION_IDLE_TIMEOUT
def get_cached_session_fast(token: str) -> dict | None:
    ttl = _session_cache_ttl_seconds()
    if not token or ttl <= 0:
        return None
    key, now_mono, now_wall = (_session_cache_namespace(), token), time.monotonic(), time.time()
    with _SESSION_CACHE_LOCK:
        if not (entry := _SESSION_CACHE.get(key)):
            return None
        last_active_at = float(entry[2].get('last_active_at', entry[1]))
        if (now_mono - entry[0]) > ttl or _session_is_expired(entry[1], last_active_at, now_wall):
            _SESSION_CACHE.pop(key, None)
            return None
        return dict(entry[2])
def _clean_sessions():
    now_ts = time.time()
    _db_exec('DELETE FROM sessions WHERE created_at < ? OR COALESCE(last_active_at, created_at) < ?', (now_ts - _SESSION_TTL, now_ts - _SESSION_IDLE_TIMEOUT))
    invalidate_session_cache(clear_all=True)
def _store_session(token: str, user_dict: dict):
    now_ts, user_id = time.time(), user_dict['id']
    max_sessions = max(0, int(getattr(settings, 'MAX_CONCURRENT_SESSIONS_PER_USER', 0) or 0))
    evicted: list[str] = []
    with _db() as conn:
        if max_sessions > 0:
            # Serialize concurrent logins for the same user so the cap cannot be exceeded.
            conn.execute('SELECT id FROM users WHERE id = ? FOR UPDATE', (user_id,))
        conn.execute('DELETE FROM sessions WHERE user_id = ? AND (created_at < ? OR COALESCE(last_active_at, created_at) < ?)', (user_id, now_ts - _SESSION_TTL, now_ts - _SESSION_IDLE_TIMEOUT))
        if max_sessions > 0:
            rows = conn.execute('SELECT token FROM sessions WHERE user_id = ? ORDER BY created_at ASC, token ASC', (user_id,)).fetchall()
            if (excess := len(rows) - max_sessions + 1) > 0:
                evicted = [str(r['token']) for r in rows[:excess]]
                conn.execute(f"DELETE FROM sessions WHERE token IN ({','.join('?' for _ in evicted)})", tuple(evicted))
        conn.execute('INSERT INTO sessions (token, user_id, username, role, created_at, last_active_at) VALUES (?, ?, ?, ?, ?, ?)', (token, user_id, user_dict['username'], user_dict['role'], now_ts, now_ts))
        conn.commit()
    for t in (*evicted, token):
        invalidate_session_cache(token=t)
def _get_session(token: str, *, use_cache: bool = True, touch: bool = False) -> dict | None:
    now_wall = time.time()
    if use_cache and (cached := get_cached_session_fast(token)) is not None:
        if not touch or (now_wall - float(cached.get('last_active_at', cached.get('created_at', 0.0)))) < _SESSION_TOUCH_THROTTLE_SECONDS:
            return cached
    with _db() as conn:
        row = conn.execute("SELECT s.token, s.user_id, s.created_at, COALESCE(s.last_active_at, s.created_at) AS last_active_at, u.username, u.role, COALESCE(u.role_profile, '') AS role_profile, COALESCE(u.tenant_id, '') AS tenant_id, COALESCE(u.scope_mode, 'legacy') AS scope_mode, COALESCE(u.ai_copilot_enabled, 0) AS ai_copilot_enabled FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ? AND u.status = 'active'", (token,)).fetchone()
        if not row:
            return None
        try:
            created_at = float(row['created_at'])
        except (ValueError, TypeError):
            created_at = 0.0
            logger.error(f"[Auth Session Debug] Failed to convert created_at '{row['created_at']}' to float")
        try:
            last_active_at = float(row['last_active_at']) if row['last_active_at'] is not None else created_at
        except (ValueError, TypeError):
            last_active_at = created_at
        if _session_is_expired(created_at, last_active_at, now_wall):
            conn.execute('DELETE FROM sessions WHERE token = ?', (token,))
            conn.commit()
            invalidate_session_cache(token=token)
            return None
        if touch and (now_wall - last_active_at) >= _SESSION_TOUCH_THROTTLE_SECONDS:
            conn.execute('UPDATE sessions SET last_active_at = ? WHERE token = ?', (now_wall, token))
            conn.commit()
            last_active_at = now_wall
    payload = dict(row)
    payload['last_active_at'] = last_active_at
    payload['ai_copilot_enabled'] = str(payload.get('role') or '') == 'Viewer' and bool(payload.get('ai_copilot_enabled', 0))
    if use_cache and _session_cache_ttl_seconds() > 0:
        with _SESSION_CACHE_LOCK:
            if len(_SESSION_CACHE) >= _SESSION_CACHE_MAX_ENTRIES:
                _SESSION_CACHE.clear()
            _SESSION_CACHE[(_session_cache_namespace(), token)] = (time.monotonic(), created_at, dict(payload))
    return payload
def _delete_session(token: str):
    invalidate_session_cache(token=token)
    _db_exec('DELETE FROM sessions WHERE token = ?', (token,))
def _request_is_https(request: Request) -> bool:
    return request.url.scheme.lower() == 'https' or str(request.headers.get('x-forwarded-proto') or '').split(',', 1)[0].strip().lower() == 'https'
def _set_grafana_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(key=GRAFANA_SESSION_COOKIE, value=token, max_age=_SESSION_TTL, httponly=True, secure=_request_is_https(request), samesite='lax', path='/grafana')
def _clear_grafana_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(key=GRAFANA_SESSION_COOKIE, path='/grafana', httponly=True, secure=_request_is_https(request), samesite='lax')
def validate_session_token(token: str, *, touch: bool = False) -> dict | None:
    return _get_session(token, touch=touch) if token else None
def validate_session_token_fresh(token: str) -> dict | None:
    return _get_session(token, use_cache=False) if token else None
def _get_session_user(request: Request, *, touch: bool = False) -> dict:
    token = _bearer_token(request)
    sess = _get_session(token, touch=True) if (touch and token) else validate_session_token(token)
    if not sess:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return sess
def _require_user_administrator(request: Request) -> dict:
    session = _get_session_user(request)
    if session.get('role') != 'Administrator':
        raise HTTPException(status_code=403, detail='Administrator permission required')
    _require_admin_tenant_scope(session)
    return session
def _complete_login_session(conn, user_dict: dict, request: Request, response: Response | None, *, audit_event: str, audit_summary: str, clear_key: str, audit_net: dict | None = None) -> dict:
    _clean_sessions()
    token, last_login = _create_token(), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _store_session(token, user_dict)
    # Never hold a DB connection across nested helper calls to avoid pool self-deadlock.
    with _db() as sconn:
        sconn.execute('UPDATE users SET last_login = ? WHERE id = ?', (last_login, user_dict['id']))
        sconn.commit()
        profile_row = sconn.execute(f'SELECT {_USER_LOGIN_PROFILE_COLS} FROM users WHERE id = ?', (user_dict['id'],)).fetchone()
        shared = [dict(r) for r in sconn.execute(_GLOBAL_CHANNELS_SQL).fetchall()]
    _clear_login_failures(clear_key)
    _audit_identity(audit_event, audit_summary, request, severity='low', status='success', actor_id=str(user_dict['id']), actor_username=user_dict['username'], actor_role=user_dict['role'], target_type='session', target_id=str(user_dict['id']), target_name=user_dict['username'], audit_net=audit_net)
    profile = _hydrate_user_row(profile_row, shared_channels=shared)
    profile['lastLogin'] = last_login
    if response is not None:
        _set_grafana_session_cookie(response, request, token)
    return {"success": True, "token": token, "user": profile}
@router.get("/users")
def read_users(request: Request):
    actor = _require_user_administrator(request)
    global_admin, tenant_id = is_global_administrator(actor), tenant_scope_for_user(actor)
    enforce_resource_scope(actor, 'user', 'view', tenant_id=None if global_admin or not TENANT_ISOLATION_ENABLED else tenant_id)
    with _db() as conn:
        users = conn.execute(f'SELECT {_USER_FULL_COLS} FROM users' + ('' if global_admin or tenant_id is None else ' WHERE tenant_id = ?'), () if global_admin or tenant_id is None else (tenant_id,)).fetchall()
        shared = [dict(r) for r in conn.execute(_GLOBAL_CHANNELS_SQL).fetchall()]
    return [_hydrate_user_row(u, shared_channels=shared) for u in users]
@router.post("/users")
async def create_user(request: Request, user: dict = Body(...)):
    actor = _require_user_administrator(request)
    global_admin, actor_tenant_id = is_global_administrator(actor), tenant_scope_for_user(actor)
    req_tenant = str(user.get('tenant_id') or '').strip()
    tenant_id = tenant_id_for_write(requested=req_tenant, user=actor)
    if TENANT_ISOLATION_ENABLED and (not tenant_id or (not global_admin and req_tenant and req_tenant != actor_tenant_id)):
        raise HTTPException(status_code=403, detail='User must be assigned to the administrator tenant')
    enforce_resource_scope(actor, 'user', 'create', tenant_id=tenant_id if TENANT_ISOLATION_ENABLED else None)
    user_id, raw_password = user.get('id') or str(uuid.uuid4()), str(user.get('password') or '')
    username, group_name = str(user.get('username') or '').strip(), str(user.get('group_name') or '').strip()
    display_name, phone, email, role = (str(user.get(k) or '').strip() for k in ('display_name', 'phone', 'email', 'role'))
    if role not in ('Administrator', 'Viewer'):
        raise HTTPException(status_code=400, detail='Account type must be Administrator or Viewer')
    role_profile = _normalize_account_profile(role, user.get('role_profile'))
    _ensure_admin_mutation_allowed(actor, target_role=role, target_profile=role_profile)
    change_groups = [] if role_profile in BUSINESS_PROFILES else _normalize_change_groups(user.get('change_groups'))
    ai_copilot_enabled = int(role == 'Viewer' and role_profile in _READ_ONLY_COPILOT_PROFILES and user.get('ai_copilot_enabled') is True)
    if err := _validate_new_user_fields(username, raw_password, display_name, phone, email, role, group_name):
        raise HTTPException(status_code=400, detail=err)
    hashed = await _hash_password(raw_password)
    with _db() as conn:
        try:
            if conn.execute('SELECT 1 FROM users WHERE username = ? LIMIT 1', (username,)).fetchone():
                raise HTTPException(status_code=409, detail='Username already exists')
            conn.execute('INSERT INTO users (id, username, password, role, role_profile, status, last_login, avatar_url, group_name, change_groups_json, display_name, phone, email, tenant_id, scope_mode, ai_copilot_enabled) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (user_id, username, hashed, role, role_profile or '', 'active', 'Never', user.get('avatar_url'), group_name, json.dumps(change_groups, ensure_ascii=False), display_name, phone, email, tenant_id, 'restricted' if role == 'Viewer' else 'legacy', ai_copilot_enabled))
            _grant_profile_scopes(conn, user_id, tenant_id, role_profile)
            conn.commit()
            _audit_identity('USER_CREATE', f"Created user {username}", request, actor_username=actor.get('username') or user.get('actor_username') or 'admin', actor_role=actor.get('role') or user.get('actor_role') or 'Administrator', target_type='user', target_id=user_id, target_name=username, details={'role': user.get('role'), 'group_name': group_name, 'change_groups': change_groups})
            return _hydrate_user_row(conn.execute(f'SELECT {_USER_CREATE_COLS} FROM users WHERE id = ?', (user_id,)).fetchone())
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
@router.post("/switch-user")
def switch_user(request: Request, response: Response, payload: dict = Body(...)):
    target_username, current_sess = payload.get('username'), validate_session_token(_bearer_token(request))
    if not current_sess or current_sess['role'] != 'Administrator':
        raise HTTPException(status_code=403, detail="Only administrators can switch users")
    with _db() as conn:
        if not (user := conn.execute("SELECT * FROM users WHERE username = ? AND status = 'active'", (target_username,)).fetchone()):
            raise HTTPException(status_code=404, detail="Target user not found")
        if _is_system_admin_row(user) and not is_system_administrator(current_sess):
            raise HTTPException(status_code=403, detail='Only a System Administrator may switch into a System Administrator account')
        if TENANT_ISOLATION_ENABLED and not is_global_administrator(current_sess):
            actor_tid = str(current_sess.get('tenant_id') or '').strip()
            if not actor_tid or str(user['tenant_id'] or '').strip() != actor_tid:
                raise HTTPException(status_code=404, detail="Target user not found")
        user_dict = dict(user)
    new_token = _create_token()
    _store_session(new_token, user_dict)
    _set_grafana_session_cookie(response, request, new_token)
    with _db() as conn:
        profile_row = conn.execute('SELECT id, username, role, role_profile, avatar_url, group_name, change_groups_json, notification_channels, preferred_language, ai_copilot_enabled FROM users WHERE id = ?', (user_dict['id'],)).fetchone()
        shared = [dict(r) for r in conn.execute(_GLOBAL_CHANNELS_SQL).fetchall()]
    _audit_identity('USER_SWITCH', f"Admin {current_sess['username']} switched to user {target_username}", request, actor_username=current_sess['username'], actor_role='Administrator', target_type='user', target_id=str(user_dict['id']), target_name=target_username)
    return {"success": True, "token": new_token, "user": _hydrate_user_row(profile_row, shared_channels=shared)}
@router.post("/login")
@limiter.limit("20/minute")
async def login(request: Request, response: Response, payload: dict = Body(...)):
    username, password = payload.get('username'), payload.get('password')
    safe_username = (username or '')[:64]
    logger.info(f"Login attempt for user: {safe_username}")
    if (remaining := _check_lockout(safe_username)) is not None:
        _audit_identity('LOGIN_LOCKED', f"Login blocked for {safe_username} (account locked)", request, severity='high', status='failed', actor_username=safe_username, target_name=safe_username)
        _raise_locked(remaining, "密码错误次数过多，账号已被锁定。")
    with _db() as fail_conn:
        prior_row = fail_conn.execute('SELECT count FROM login_failures WHERE username = ?', (safe_username,)).fetchone()
    if (prior_row['count'] if prior_row else 0) >= 3:
        cid, ccode = payload.get('captcha_id'), payload.get('captcha_code')
        if not cid or not ccode:
            raise HTTPException(status_code=400, detail="密码已连续错误3次以上，请输入图形验证码", headers={"X-Captcha-Required": "true"})
        if not _verify_captcha(cid, ccode):
            raise HTTPException(status_code=400, detail="图形验证码错误或已失效，请重新输入", headers={"X-Captcha-Required": "true"})
    try:
        with _db() as conn:
            user_row = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        user_dict = dict(user_row) if user_row else None
        if user_dict and await _verify_password(password, user_dict['password']):
            if str(user_dict['status'] or '').strip().lower() != 'active':
                _audit_identity('LOGIN_BLOCKED_INACTIVE', f"Login rejected for inactive user {safe_username}", request, severity='high', status='failed', actor_id=str(user_dict.get('id') or ''), actor_username=safe_username, actor_role=str(user_dict.get('role') or 'unknown'), target_id=str(user_dict.get('id') or ''), target_name=safe_username)
                raise HTTPException(status_code=403, detail='Account is disabled')
            if not _is_bcrypt_hash(user_dict['password']):
                hashed = await _hash_password(password)
                _db_exec('UPDATE users SET password = ? WHERE id = ?', (hashed, user_dict['id']))
                user_dict['password'] = hashed
                logger.info(f"Migrated password to bcrypt for user: {safe_username}")
            if user_dict['mfa_enabled']:
                temp_token = _create_token()
                _mfa_store.put(temp_token, {"user_id": str(user_dict['id']), "username": user_dict['username']}, 300)
                _audit_identity('LOGIN_MFA_CHALLENGE', f"Password verified for {safe_username}; MFA challenge issued", request, severity='low', status='pending', actor_id=str(user_dict['id']), actor_username=user_dict['username'], actor_role=user_dict['role'], target_id=str(user_dict['id']), target_name=user_dict['username'])
                return {"success": True, "mfa_required": True, "temp_token": temp_token}
            return _complete_login_session(None, user_dict, request, response, audit_event='LOGIN_SUCCESS', audit_summary=f"User {safe_username} logged in", clear_key=safe_username)
        _record_login_failure(safe_username)
        with _db() as fail_conn:
            fail_row = fail_conn.execute('SELECT count, locked_until FROM login_failures WHERE username = ?', (safe_username,)).fetchone()
        cnt, locked_until = (fail_row['count'], fail_row['locked_until']) if fail_row else (0, 0)
        _audit_identity('LOGIN_FAILED', f"Failed login attempt for user {safe_username} (count={cnt})", request, severity='medium', status='failed', actor_username=safe_username, target_name=safe_username)
        if locked_until and time.time() < locked_until:
            _raise_locked(int(locked_until - time.time()), f"密码连续错误达到 {_MAX_LOGIN_ATTEMPTS} 次，账号已被安全锁定。")
        if cnt >= 3:
            raise HTTPException(status_code=401, detail=f"用户名或密码错误。连续失败超过 {_MAX_LOGIN_ATTEMPTS} 次将锁定账号（当前已连续失败 {cnt} 次，剩余 {max(0, _MAX_LOGIN_ATTEMPTS - cnt)} 次机会）。请输入图形验证码。", headers={"X-Captcha-Required": "true"})
        raise HTTPException(status_code=401, detail="用户名或密码错误，请重新输入")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Login error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")
def _generate_reset_ticket(username: str, method: str = 'mfa') -> str:
    payload = f"{username}:{method}:{int(time.time())}"
    return base64.urlsafe_b64encode(f"{payload}:{hmac.new(_RESET_TICKET_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()}".encode()).decode()
def _verify_reset_ticket(ticket: str, expected_username: str = None) -> tuple[bool, str, str]:
    if not ticket or not isinstance(ticket, str):
        return False, "", "缺少重置凭证 / Reset ticket is missing"
    try:
        parts = base64.urlsafe_b64decode(ticket.encode()).decode().split(":")
        if len(parts) != 4:
            return False, "", "重置凭证无效或已损坏 / Invalid reset ticket"
        username, method, ts_str, sig = parts
        if time.time() - int(ts_str) > _RESET_TICKET_TTL:
            return False, "", "重置凭证已过期（有效期10分钟），请重新验证 / Reset ticket expired, please verify again"
        expected = hmac.new(_RESET_TICKET_SECRET.encode(), f"{username}:{method}:{int(ts_str)}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False, "", "重置凭证校验失败 / Reset ticket signature mismatch"
        if expected_username and username.strip().lower() != expected_username.strip().lower():
            return False, "", "重置凭证与账户不匹配 / Reset ticket user mismatch"
        return True, username, ""
    except Exception:
        return False, "", "重置凭证解析失败 / Failed to parse reset ticket"
def _consume_reset_code(conn, username: str, code: str, *, missing_msg: str, expired_msg: str, wrong_msg: str) -> None:
    if not (row := conn.execute("SELECT id, code, expires_at FROM password_reset_codes WHERE username = ? AND used = 0 ORDER BY created_at DESC LIMIT 1", (username,)).fetchone()):
        raise HTTPException(status_code=400, detail=missing_msg)
    if time.time() > row['expires_at']:
        conn.execute("UPDATE password_reset_codes SET used = 1 WHERE id = ?", (row['id'],))
        conn.commit()
        raise HTTPException(status_code=400, detail=expired_msg)
    if not hmac.compare_digest(code, row['code']):
        raise HTTPException(status_code=400, detail=wrong_msg)
    conn.execute("UPDATE password_reset_codes SET used = 1 WHERE id = ?", (row['id'],))
    conn.commit()
def _send_platform_code(platform: str, ch: dict, username: str, code: str, lang: str) -> tuple[bool, str]:
    if platform == 'feishu':
        return notification_service.send_feishu_verification_code(ch['webhook_url'], username, code, _RESET_CODE_EXPIRE_MIN, lang)
    if platform == 'dingtalk':
        return notification_service.send_dingtalk_verification_code(ch['webhook_url'], username, code, _RESET_CODE_EXPIRE_MIN, lang, secret=ch.get('secret', ''))
    return notification_service.send_wechat_verification_code(ch['webhook_url'], username, code, _RESET_CODE_EXPIRE_MIN, lang)
@router.post("/forgot-password/send-code")
@limiter.limit("3/minute")
def forgot_password_send_code(request: Request, payload: dict = Body(...)):
    if not (username := (payload.get('username') or '').strip()):
        raise HTTPException(status_code=400, detail="请输入用户名 / Username is required")
    with _db() as conn:
        try:
            user = conn.execute('SELECT id, username, notification_channels, preferred_language FROM users WHERE username = ?', (username,)).fetchone()
            if not user:
                return {"success": True, "message": "如果该用户名存在并配置了通知渠道，验证码已发送。"}
            channels = _safe_json(user['notification_channels'], {})
            enabled = [(p, channels.get(p) or {}) for p in ('feishu', 'dingtalk', 'wechat') if (channels.get(p) or {}).get('enabled') and (channels.get(p) or {}).get('webhook_url', '').strip()]
            if not enabled:
                return {"success": False, "message": "该账户未配置有效的通知渠道（飞书/钉钉/企业微信），请使用 MFA 身份验证器找回或联系管理员。"}
            code, now = ''.join(str(_secrets.randbelow(10)) for _ in range(_RESET_CODE_LENGTH)), time.time()
            conn.execute("UPDATE password_reset_codes SET used = 1 WHERE username = ? AND used = 0", (username,))
            conn.execute("INSERT INTO password_reset_codes (username, code, created_at, expires_at, used) VALUES (?, ?, ?, ?, 0)", (username, code, now, now + _RESET_CODE_EXPIRE_MIN * 60))
            conn.commit()
            lang, sent_to = (user['preferred_language'] or 'zh').lower(), []
            for platform, ch in enabled:
                ok, msg = _send_platform_code(platform, ch, username, code, lang)
                if platform == 'feishu' and not ok:
                    logger.warning(f"Feishu verification code send failed for {username}: {msg}")
                sent_to.append({"platform": platform, "success": ok})
            if not any(s['success'] for s in sent_to):
                return {"success": False, "message": "通知渠道验证码发送失败，请稍后重试或使用 MFA 验证器找回。"}
            _audit_identity('PASSWORD_RESET_REQUESTED', f"Password reset code sent for user {username}", request, actor_username=username, target_type='user', target_name=username)
            return {"success": True, "message": "验证码已成功发送到您的通知渠道。", "channels": sent_to}
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(f"Forgot password error: {exc}")
            raise HTTPException(status_code=500, detail="服务器内部错误，请稍后重试")
@router.post("/forgot-password/verify-code")
@limiter.limit("10/minute")
def forgot_password_verify_code(request: Request, payload: dict = Body(...)):
    username, code = (payload.get('username') or '').strip(), (payload.get('code') or '').strip()
    if not username or not code:
        raise HTTPException(status_code=400, detail="请输入用户名与6位数字验证码")
    with _db() as conn:
        _consume_reset_code(conn, username, code, missing_msg="验证码无效或不存在，请重新获取验证码", expired_msg="验证码已过期，请点击重新发送", wrong_msg="验证码错误，请核对后重新输入")
    return {"success": True, "message": "验证码核验通过", "reset_ticket": _generate_reset_ticket(username, method='notification'), "username": username}
@router.post("/forgot-password/verify-mfa")
@limiter.limit("10/minute")
def forgot_password_verify_mfa(request: Request, payload: dict = Body(...)):
    username, code = (payload.get('username') or '').strip(), (payload.get('code') or '').strip()
    if not username or not code:
        raise HTTPException(status_code=400, detail="请输入用户名与手机验证器显示的 6 位动态码")
    with _db() as conn:
        user = conn.execute('SELECT id, username, role, mfa_enabled, mfa_secret FROM users WHERE username = ?', (username,)).fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="账户不存在，请核对用户名")
    if not user['mfa_enabled'] or not user['mfa_secret']:
        raise HTTPException(status_code=400, detail="该账户未开启 MFA 二次认证，无法使用动态码找回")
    if not verify_totp(user['mfa_secret'], code, window=1):
        raise HTTPException(status_code=400, detail="MFA 动态验证码错误或已失效，请查看手机验证器最新动态码后重试")
    return {"success": True, "message": "MFA 动态验证码校验成功", "reset_ticket": _generate_reset_ticket(user['username'], method='mfa'), "username": user['username']}
async def _execute_password_reset(request: Request, payload: dict, *, mfa_mode: bool) -> dict:
    username, new_password = (payload.get('username') or '').strip(), payload.get('new_password', '')
    reset_ticket, code = payload.get('reset_ticket', ''), (payload.get('code') or '').strip()
    if not username or not new_password:
        raise HTTPException(status_code=400, detail="用户名和新密码为必填项")
    if pwd_error := _validate_password_strength(new_password):
        raise HTTPException(status_code=400, detail=pwd_error)
    with _db() as conn:
        try:
            user = conn.execute('SELECT id, username, role, mfa_enabled, mfa_secret FROM users WHERE username = ?', (username,)).fetchone() if mfa_mode else None
            if mfa_mode and not user:
                raise HTTPException(status_code=404, detail="账户不存在，请核对用户名")
            if reset_ticket:
                ok, _, err_msg = _verify_reset_ticket(reset_ticket, expected_username=username)
                if not ok:
                    raise HTTPException(status_code=400, detail=err_msg)
            elif code:
                if mfa_mode:
                    if not user['mfa_enabled'] or not user['mfa_secret']:
                        raise HTTPException(status_code=400, detail="该账户未开启 MFA 二次认证")
                    if not verify_totp(user['mfa_secret'], code, window=1):
                        raise HTTPException(status_code=400, detail="MFA 动态验证码错误或已失效，请重新输入")
                else:
                    _consume_reset_code(conn, username, code, missing_msg="验证码无效或已过期，请重新获取", expired_msg="验证码已过期，请重新获取", wrong_msg="验证码不正确")
            else:
                raise HTTPException(status_code=400, detail="缺少重置凭证或动态验证码" if mfa_mode else "缺少重置凭证或验证码，无法修改密码")
            hashed = await _hash_password(new_password)
            where_col, where_val = ('id', user['id']) if mfa_mode else ('username', username)
            conn.execute(f'UPDATE users SET password = ? WHERE {where_col} = ?', (hashed, where_val))
            conn.execute('DELETE FROM login_failures WHERE username = ?', (username,))
            conn.execute('DELETE FROM sessions WHERE user_id = ?' if mfa_mode else 'DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ?)', (where_val,))
            conn.commit()
            invalidate_session_cache(user_id=str(user['id'])) if mfa_mode else invalidate_session_cache(username=username)
            _audit_identity('PASSWORD_RESET_COMPLETED', f"Password reset completed{' with MFA' if mfa_mode else ''} for user {username}", request, severity='high', actor_id=str(user['id']) if mfa_mode else None, actor_username=username, actor_role=(user['role'] or 'unknown') if mfa_mode else 'unknown', target_type='user', target_id=str(user['id']) if mfa_mode else None, target_name=username, details={'method': 'totp'} if mfa_mode else None)
            return {"success": True, "message": "密码重置成功，请使用新密码重新登录。"}
        except HTTPException:
            raise
        except Exception as exc:
            logger.error(f"{'MFA password' if mfa_mode else 'Password'} reset error: {exc}")
            raise HTTPException(status_code=500, detail="MFA 密码重置发生异常，请稍后重试" if mfa_mode else "密码重置发生异常，请稍后重试")
@router.post("/forgot-password/reset")
@limiter.limit("5/minute")
async def forgot_password_reset(request: Request, payload: dict = Body(...)):
    return await _execute_password_reset(request, payload, mfa_mode=False)
@router.post("/forgot-password/mfa-reset")
@limiter.limit("5/minute")
async def forgot_password_mfa_reset(request: Request, payload: dict = Body(...)):
    return await _execute_password_reset(request, payload, mfa_mode=True)
def _sync_global_notification_channels(conn, channels_raw: dict, auth_username: str, can_override: bool) -> None:
    now_iso = datetime.now().isoformat()
    for platform, cfg in channels_raw.items():
        if not isinstance(cfg, dict) or str(platform).strip().lower() == 'email':
            continue
        existing = conn.execute('SELECT webhook_url, secret, creator_username, enabled FROM global_notification_channels WHERE platform = ?', (platform,)).fetchone()
        new_url, new_sec, new_en = str(cfg.get('webhook_url') or '').strip(), str(cfg.get('secret') or '').strip(), int(bool(cfg.get('enabled')))
        if not existing:
            vals = (new_url, new_sec, new_en, auth_username)
        else:
            creator = existing['creator_username'] or auth_username
            vals = (new_url if _clean_unmasked(new_url) else existing['webhook_url'], new_sec if _clean_unmasked(new_sec) else existing['secret'], new_en, creator) if (auth_username == creator or can_override) else (existing['webhook_url'], existing['secret'], existing['enabled'], creator)
        conn.execute('INSERT INTO global_notification_channels (platform, webhook_url, enabled, secret, creator_username, updated_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(platform) DO UPDATE SET webhook_url=excluded.webhook_url, enabled=excluded.enabled, secret=excluded.secret, updated_at=excluded.updated_at', (platform, vals[0], vals[2], vals[1], vals[3], now_iso))
async def _update_user_record(user_id: str, request: Request, user: dict, session: dict, session_token: str, *, self_profile: bool = False):
    is_self, is_admin = self_profile or str(session.get('user_id') or '') == str(user_id), session.get('role') == 'Administrator'
    if not is_self and not is_admin:
        raise HTTPException(status_code=403, detail='You may only update your own profile')
    with _db() as conn:
        try:
            can_manage, global_admin, actor_tid = is_admin and not is_self, is_global_administrator(session), str(session.get('tenant_id') or '').strip()
            existing = _load_admin_target(conn, session, user_id, 'update', global_admin=global_admin, actor_tenant_id=actor_tid) if can_manage else conn.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="User not found")
            ed, existing_tid = dict(existing), str(existing['tenant_id'] or '').strip()
            username = user.get('username', existing['username']) if can_manage else existing['username']
            role = user.get('role', existing['role']) if can_manage else existing['role']
            if can_manage:
                if role == 'Operator' and str(existing['role'] or '') == 'Operator':
                    role_profile = str(existing['role_profile'] or '')
                elif role not in ('Administrator', 'Viewer'):
                    raise HTTPException(status_code=400, detail='Account type must be Administrator or Viewer')
                else:
                    req_prof = user.get('role_profile') if 'role_profile' in user else (existing['role_profile'] if str(existing['role'] or '') in ('Viewer', 'Administrator') else '')
                    role_profile = _normalize_account_profile(role, req_prof)
                _ensure_admin_mutation_allowed(session, target_row=existing, target_role=role, target_profile=role_profile)
                if role != 'Administrator' or role_profile != 'System Administrator':
                    _ensure_not_last_system_admin(conn, existing, user_id, 'Cannot demote the last active System Administrator')
            else:
                role_profile = str(existing['role_profile'] or '')
            ai_copilot = (user.get('ai_copilot_enabled') is True if 'ai_copilot_enabled' in user else str(existing['role'] or '') == 'Viewer' and bool(existing['ai_copilot_enabled'])) if (can_manage and role == 'Viewer' and role_profile in _READ_ONLY_COPILOT_PROFILES) else (False if can_manage else bool(existing['ai_copilot_enabled']))
            group_name = str((user.get('group_name', existing['group_name']) if can_manage else existing['group_name']) or '').strip()
            change_groups = [] if role_profile in BUSINESS_PROFILES else _normalize_change_groups(user.get('change_groups', _safe_json(ed.get('change_groups_json'), [])) if can_manage else _safe_json(ed.get('change_groups_json'), []))
            preferred_lang = user.get('preferred_language', ed.get('preferred_language', 'zh'))
            preferred_lang = preferred_lang if preferred_lang in ('zh', 'en') else 'zh'
            notif_raw = user.get('notification_channels')
            if isinstance(notif_raw, dict):
                _sync_global_notification_channels(conn, notif_raw, session['username'], global_admin or can_manage)
            fixed_pin = user.get('fixedPin')
            if fixed_pin is not None and str(fixed_pin) != '':
                if str(existing['role'] or '').lower() not in ('administrator', 'admin'):
                    raise HTTPException(status_code=403, detail='Only administrator accounts may configure a fixed PIN')
                if not str(fixed_pin).isdigit() or len(str(fixed_pin)) != 6:
                    raise HTTPException(status_code=400, detail='Fixed PIN must be exactly 6 digits')
            hashed_pin = await _hash_password(str(fixed_pin)) if fixed_pin else ed.get('fixed_pin', '')
            fields = [
                ('username', username), ('role', role), ('role_profile', role_profile or ''),
                ('avatar_url', user.get('avatar_url', existing['avatar_url'])), ('group_name', group_name),
                ('change_groups_json', json.dumps(change_groups, ensure_ascii=False)),
                ('notification_channels', json.dumps(notif_raw) if notif_raw is not None else (existing['notification_channels'] or '{}')),
                ('preferred_language', preferred_lang), ('fixed_pin', hashed_pin),
                *( (k, str(user.get(k, ed.get(k, '')) or '').strip()) for k in ('display_name', 'phone', 'email') ),
                ('ai_copilot_enabled', int(ai_copilot)),
            ]
            password, old_password = user.get('password'), user.get('old_password') or user.get('oldPassword')
            if password:
                if not old_password or not await _verify_password(old_password, existing['password']):
                    raise HTTPException(status_code=400, detail="Current password is incorrect / 当前密码不正确")
                if strength_err := _validate_password_strength(password):
                    raise HTTPException(status_code=400, detail=strength_err)
                fields.append(('password', await _hash_password(password)))
            conn.execute(f"UPDATE users SET {', '.join(f'{c} = ?' for c, _ in fields)} WHERE id = ?", tuple([*(v for _, v in fields), user_id]))
            if password:
                conn.execute('DELETE FROM sessions WHERE user_id = ? AND token != ?', (user_id, session_token))
            if can_manage and (str(existing['role'] or '') != str(role or '') or str(existing['role_profile'] or '') != str(role_profile or '')):
                conn.execute('UPDATE users SET scope_mode = ? WHERE id = ?', ('restricted' if role == 'Viewer' else 'legacy', user_id))
                conn.execute('DELETE FROM user_resource_scopes WHERE user_id = ?', (user_id,))
                if role_profile in _PROFILE_DEFAULT_SCOPES:
                    tid = existing_tid or tenant_id_for_write(user=session)
                    if TENANT_ISOLATION_ENABLED and not tid:
                        raise HTTPException(status_code=403, detail='Ordinary users must be assigned to a tenant')
                    _grant_profile_scopes(conn, user_id, tid, role_profile)
            conn.commit()
            invalidate_session_cache(user_id=str(user_id))
            result = conn.execute(f'SELECT {_USER_FULL_COLS} FROM users WHERE id = ?', (user_id,)).fetchone()
            _audit_identity('USER_UPDATE', f"Updated user {username}", request, actor_username=session['username'], actor_role=session['role'], target_type='user', target_id=user_id, target_name=username, details={'role': role, 'group_name': group_name, 'change_groups': change_groups})
            return _hydrate_user_row(result)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))
@router.put("/users/me/profile")
async def update_own_profile(request: Request, user: dict = Body(...)):
    token, session = _bearer_token(request), _get_session_user(request)
    if not (user_id := str(session.get('user_id') or '').strip()):
        raise HTTPException(status_code=401, detail='Authenticated user ID is unavailable')
    return await _update_user_record(user_id, request, user, session, token, self_profile=True)
@router.put("/users/{user_id}")
async def update_user(user_id: str, request: Request, user: dict = Body(...)):
    return await _update_user_record(user_id, request, user, _get_session_user(request), _bearer_token(request))
@router.post("/users/{user_id}/status")
def set_user_status(user_id: str, request: Request, payload: dict = Body(...), actor=require_role("Administrator")):
    target_status, actor_id = str(payload.get('status') or '').strip().lower(), str(actor.get('user_id') or actor.get('id') or '')
    if target_status not in ('active', 'disabled'):
        raise HTTPException(status_code=400, detail="status must be 'active' or 'disabled'")
    if target_status == 'disabled' and actor_id == str(user_id):
        raise HTTPException(status_code=400, detail='不能停用当前登录账号 / Cannot disable your own account')
    global_admin, actor_tid = _require_admin_tenant_scope(actor)
    with _db() as conn:
        existing = _load_admin_target(conn, actor, user_id, 'update', global_admin=global_admin, actor_tenant_id=actor_tid)
        _ensure_admin_mutation_allowed(actor, target_row=existing)
        if target_status == 'disabled':
            _ensure_not_last_system_admin(conn, existing, user_id, '不能停用最后一个活跃的超级管理员 / Cannot disable the last active System Administrator')
        conn.execute('UPDATE users SET status = ? WHERE id = ?', (target_status, user_id))
        if target_status == 'disabled':
            conn.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
        conn.commit()
        invalidate_session_cache(user_id=str(user_id))
        row = conn.execute(f'SELECT {_USER_FULL_COLS} FROM users WHERE id = ?', (user_id,)).fetchone()
    _audit_identity('USER_STATUS_CHANGE', f"Changed status of user {existing['username']} to {target_status}", request, severity='high' if target_status == 'disabled' else 'medium', actor_id=actor_id, actor_username=str(actor.get('username') or ''), actor_role=str(actor.get('role') or 'Administrator'), target_type='user', target_id=str(user_id), target_name=str(existing['username']), details={'status': target_status})
    return _hydrate_user_row(row)
@router.post("/users/{user_id}/reset-password")
async def admin_reset_user_password(user_id: str, request: Request, payload: dict = Body(...), actor=require_role("Administrator")):
    if not is_system_administrator(actor):
        raise HTTPException(status_code=403, detail='仅超级管理员可免原密码重置他人密码 / Only a System Administrator may reset user passwords')
    actor_id, new_password = str(actor.get('user_id') or actor.get('id') or ''), str(payload.get('new_password') or '')
    if actor_id == str(user_id):
        raise HTTPException(status_code=400, detail='修改本人密码请使用个人资料并验证原密码 / Use your profile with old_password to change your own password')
    if strength_err := _validate_password_strength(new_password):
        raise HTTPException(status_code=400, detail=strength_err)
    hashed = await _hash_password(new_password)
    with _db() as conn:
        if not (existing := conn.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()):
            raise HTTPException(status_code=404, detail='User not found')
        _ensure_admin_mutation_allowed(actor, target_row=existing)
        conn.execute('UPDATE users SET password = ? WHERE id = ?', (hashed, user_id))
        conn.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
        conn.commit()
    invalidate_session_cache(user_id=str(user_id))
    _audit_identity('USER_PASSWORD_RESET', f"System Administrator {actor.get('username')} reset password for user {existing['username']}", request, severity='high', actor_id=actor_id, actor_username=str(actor.get('username') or ''), actor_role=str(actor.get('role') or 'Administrator'), target_type='user', target_id=str(user_id), target_name=str(existing['username']))
    return {'success': True, 'user_id': str(user_id)}
@router.delete("/users/{user_id}")
def delete_user(user_id: str, request: Request, actor=require_role("Administrator")):
    actor_id = str(actor.get('user_id') or actor.get('id') or '')
    if actor_id == str(user_id):
        raise HTTPException(status_code=400, detail='不能删除当前登录账号 / Cannot delete your own account')
    global_admin, actor_tid = _require_admin_tenant_scope(actor)
    with _db() as conn:
        existing = _load_admin_target(conn, actor, user_id, 'delete', global_admin=global_admin, actor_tenant_id=actor_tid)
        _ensure_admin_mutation_allowed(actor, target_row=existing)
        _ensure_not_last_system_admin(conn, existing, user_id, '不能删除最后一个活跃的超级管理员 / Cannot delete the last active System Administrator')
        if (ref_table := _user_has_history_references(conn, user_id)) is not None:
            raise HTTPException(status_code=409, detail=f'该用户存在业务或审计操作记录（{ref_table}），无法物理删除，请改用停用 / User has history in {ref_table}; disable instead')
        target_username = str(existing['username'])
        for sql in _USER_DELETE_CLEANUP_SQL:
            conn.execute(sql, (user_id,))
        conn.execute('DELETE FROM users WHERE id = ?', (user_id,))
        conn.commit()
    invalidate_session_cache(user_id=str(user_id))
    _audit_identity('USER_DELETE', f"Deleted unused user {target_username}", request, severity='high', actor_id=actor_id, actor_username=str(actor.get('username') or ''), actor_role=str(actor.get('role') or 'Administrator'), target_type='user', target_id=str(user_id), target_name=target_username)
    return {'success': True, 'deleted_id': str(user_id)}
@router.get("/session")
def check_session(request: Request):
    touch = str(request.headers.get('X-Nexora-Activity') or '').strip() == '1'
    sess = _get_session_user(request, touch=touch)
    with _db() as conn:
        if not (user := conn.execute(f'SELECT {_USER_SESSION_COLS} FROM users WHERE id = ?', (sess['user_id'],)).fetchone()):
            raise HTTPException(status_code=401, detail="Session user not found")
        return {"success": True, "user": _hydrate_user_row(user)}
def _enforce_grafana_asset_scope(user: dict) -> None:
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user):
        raise HTTPException(status_code=403, detail={"code": "GRAFANA_GLOBAL_SCOPE_REQUIRED", "message": "The shared Grafana datasource requires cross-tenant access"})
    enforce_resource_scope(user, "asset", "view")
@router.post("/grafana/session")
def create_grafana_session(request: Request, response: Response, user=require_role("Viewer")):
    _enforce_grafana_asset_scope(user)
    if not (token := _bearer_token(request)):
        raise HTTPException(status_code=401, detail="Authentication required")
    _set_grafana_session_cookie(response, request, token)
    return {"success": True}
@router.get("/grafana/auth")
def authenticate_grafana_proxy(response: Response, user=require_role("Viewer")):
    _enforce_grafana_asset_scope(user)
    username = str(user.get('username') or '').strip()
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9._-]{2,31}', username):
        if not (uid := re.sub(r'[^A-Za-z0-9_-]', '', str(user.get('user_id') or ''))):
            raise HTTPException(status_code=401, detail="Grafana identity is unavailable")
        username = f'nexora-{uid}'
    response.headers['X-Grafana-User'] = username
    response.headers['X-Grafana-Role'] = 'Admin' if (user.get('role') == 'Administrator' or user.get('role_profile') == 'System Administrator') else 'Viewer'
    response.status_code = 204
    return response
@router.post("/logout")
def logout(request: Request, response: Response, user=require_role("Viewer")):
    if token := _bearer_token(request):
        _delete_session(token)
    _clear_grafana_session_cookie(response, request)
    return {"success": True}
def _get_system_name() -> str:
    from core.system_identity import get_system_name
    return get_system_name()
@router.post("/users/{user_id}/notify-test")
def test_notification_channel(user_id: str, request: Request, payload: dict = Body(...), user=require_role("Viewer")):
    if (platform := (payload.get('platform') or '').strip().lower()) not in ('feishu', 'dingtalk', 'wechat'):
        raise HTTPException(status_code=400, detail="platform must be feishu | dingtalk | wechat")
    if str((user or {}).get('role') or '') != 'Administrator' and str((user or {}).get('user_id') or (user or {}).get('id') or '') != str(user_id):
        raise HTTPException(status_code=403, detail="You may only test your own notification channel")
    webhook_url, secret = (payload.get('webhook_url') or '').strip(), (payload.get('secret') or '').strip()
    with _db() as conn:
        if not webhook_url:
            if not (user_row := conn.execute('SELECT username, notification_channels FROM users WHERE id = ?', (user_id,)).fetchone()):
                raise HTTPException(status_code=404, detail="User not found")
            ch = _safe_json(user_row['notification_channels'], {}).get(platform) or {}
            webhook_url, secret, username = ch.get('webhook_url', '').strip(), ch.get('secret', '').strip(), user_row['username']
            if not webhook_url:
                raise HTTPException(status_code=400, detail=f"{platform} webhook_url is not configured")
        else:
            user_row = conn.execute('SELECT username FROM users WHERE id = ?', (user_id,)).fetchone()
            username = user_row['username'] if user_row else str(user_id)
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    alert = {'title': f'{_get_system_name()} 连通性测试', 'object_name': f'{platform.capitalize()} 机器人', 'ip_address': 'webhook', 'status': 'active', 'severity': 'info', 'message': f'用户 {username} 发起的 Webhook 连通性测试，配置验证成功！', 'first_occurrence': ts, 'last_occurrence': ts}
    senders = {'feishu': lambda: notification_service.send_feishu(webhook_url, alert), 'dingtalk': lambda: notification_service.send_dingtalk(webhook_url, alert, secret=secret), 'wechat': lambda: notification_service.send_wechat(webhook_url, alert)}
    ok, msg = senders[platform]()
    if ok:
        return {"success": True, "platform": platform, "message": "Test message sent successfully"}
    raise HTTPException(status_code=502, detail=f"Send failed: {msg[:300]}")
@router.post("/mfa/setup")
def mfa_setup(request: Request):
    sess = _get_session_user(request)
    with _db() as conn:
        if not (user := conn.execute('SELECT username, mfa_secret, mfa_enabled FROM users WHERE id = ?', (sess['user_id'],)).fetchone()):
            raise HTTPException(status_code=404, detail="User not found")
    if user['mfa_enabled']:
        raise HTTPException(status_code=409, detail="MFA is already enabled; disable it before enrolling again")
    secret, sys_name = user['mfa_secret'] or generate_totp_secret(), _get_system_name()
    return {"success": True, "secret": secret, "qr_code_uri": f"otpauth://totp/{sys_name}:{user['username']}?secret={secret}&issuer={sys_name}"}
@router.post("/mfa/enable")
def mfa_enable(request: Request, payload: dict = Body(...)):
    sess, code, secret = _get_session_user(request), payload.get('code'), payload.get('secret')
    if not code or not secret:
        raise HTTPException(status_code=400, detail="code and secret are required")
    if not verify_totp(secret, code, window=1):
        raise HTTPException(status_code=400, detail="验证码错误，请重新输入")
    with _db() as conn:
        if conn.execute('UPDATE users SET mfa_secret = ?, mfa_enabled = 1 WHERE id = ? AND COALESCE(mfa_enabled, 0) = 0', (secret, sess['user_id'])).rowcount != 1:
            raise HTTPException(status_code=409, detail="MFA is already enabled or user is unavailable")
        conn.commit()
    return {"success": True, "message": "MFA 开启成功"}
@router.post("/mfa/disable")
async def mfa_disable(request: Request, payload: dict = Body(...)):
    sess, password = _get_session_user(request), payload.get('password')
    if not password:
        raise HTTPException(status_code=400, detail="password is required")
    with _db() as conn:
        user = conn.execute('SELECT password FROM users WHERE id = ?', (sess['user_id'],)).fetchone()
        if not user or not await _verify_password(password, user['password']):
            raise HTTPException(status_code=400, detail="当前密码错误，无法关闭 MFA")
        conn.execute('UPDATE users SET mfa_secret = ?, mfa_enabled = 0 WHERE id = ?', ('', sess['user_id']))
        conn.commit()
    return {"success": True, "message": "MFA 关闭成功"}
@router.post("/mfa/verify")
async def mfa_verify(request: Request, payload: dict = Body(...), response: Response = None):
    temp_token, code = payload.get('temp_token'), payload.get('code')
    if not temp_token or not code:
        raise HTTPException(status_code=400, detail="temp_token and code are required")
    _mfa_store.purge_expired()
    if not (token_info := _mfa_store.get(temp_token)):
        raise HTTPException(status_code=400, detail="验证链接已失效或已过期，请重新登录")
    username, audit_net = token_info["username"], _audit_net(request)
    if (remaining := _check_lockout(username)) is not None:
        _mfa_store.discard(temp_token)
        _audit_identity('LOGIN_LOCKED', f"MFA verification blocked for {username} (account locked)", request, severity='high', status='failed', actor_username=username, target_name=username, audit_net=audit_net)
        _raise_locked(remaining, "错误次数过多，账号已被锁定。")
    if (attempts := _mfa_store.bump_attempts(temp_token)) is None:
        raise HTTPException(status_code=400, detail="验证链接已失效或已过期，请重新登录")
    if attempts >= 5:
        _mfa_store.discard(temp_token)
    with _db() as conn:
        user_row = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
    user = dict(user_row) if user_row else None
    if not user or user['status'] != 'active' or not user['mfa_enabled'] or not user['mfa_secret']:
        raise HTTPException(status_code=400, detail="未启用 MFA 二次认证或用户不存在")
    if not verify_totp(user['mfa_secret'], code, window=1):
        _record_login_failure(username)
        _audit_identity('LOGIN_MFA_FAILED', f"MFA verification failed for user {username}", request, severity='medium', status='failed', actor_id=str(user['id']), actor_username=username, actor_role=str(user['role'] or 'unknown'), target_id=str(user['id']), target_name=username, audit_net=audit_net)
        raise HTTPException(status_code=401, detail="二次验证码错误")
    if attempts < 5 and _mfa_store.consume(temp_token) is None:
        raise HTTPException(status_code=400, detail="验证链接已失效或已过期，请重新登录")
    return _complete_login_session(None, user, request, response, audit_event='LOGIN_SUCCESS_MFA', audit_summary=f"User {username} logged in via MFA", clear_key=username, audit_net=audit_net)
