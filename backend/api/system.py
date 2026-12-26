import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import logging
import re
from time import monotonic
from fastapi import APIRouter, Request, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from typing import Dict, Any
import os
from core.version import VERSION, EDITION, BUILD_DATE
from core.config import settings
from core.crypto import decrypt_credential
from core.license import (
    RELEASE_BINARY_ENFORCED,
    activate_license_document,
    collect_license_usage,
    get_license_status,
    preview_license_document,
    set_admin_module_state,
)
from core.rbac import _get_current_user, require_role
from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
from services.connection_profile import resolve_ssh_port
from services.vault_service import resolve_device_credentials
from services.rack_scope_service import enforce_loaded_resource
router = APIRouter(prefix="/system", tags=["System"])
LOCAL_TERMINAL_TOKEN_TTL_SECONDS = 20 * 60
LOCAL_TERMINAL_RELAY_PREFIX = "local-relay-"
SSH_RELAY_CHUNK_SIZE = 64 * 1024
LICENSE_RECHECK_INTERVAL_SECONDS = 12.0
WINDOWS_AGENT_VERSION = "1.3.4"
LEGACY_WINDOWS_AGENT_URL = "https://github.com/libing28390-sketch/Release-netops/releases/latest/download/NexoraTerminalAgent.exe"
LEGACY_WINDOWS_AGENT_URLS = (
    LEGACY_WINDOWS_AGENT_URL,
    f"https://github.com/libing28390-sketch/Release-netops/releases/download/terminal-agent-v{WINDOWS_AGENT_VERSION}/NexoraTerminalAgent.exe",
)
DEFAULT_WINDOWS_AGENT_URL = ( "https://gitee.com/leerbon/nexora/releases/download/"  f"terminal-agent-v{WINDOWS_AGENT_VERSION}/NexoraTerminalAgent.exe")
logger = logging.getLogger(__name__)

def _get_system_name() -> str:
    system_name = settings.PROJECT_NAME
    try:
        conn = get_db_connection()
        try:
            row = conn.execute( "SELECT value FROM system_settings WHERE key = 'platform_settings'").fetchone()
            if row:
                import json as _json
                val = row[0] if isinstance(row, (list, tuple)) else row['value']
                ps = _json.loads(val)
                if ps.get('system_name'):
                    system_name = ps['system_name']
        finally:
            conn.close()
    except Exception:
        pass
    return system_name

class LicenseActivateRequest(BaseModel):
    license_content: str = Field(..., min_length=16, max_length=65536)
    enable_modules: list[str] | None = None
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=16)


class LicensePreviewRequest(BaseModel):
    license_content: str = Field(..., min_length=16, max_length=65536)


class LicenseModuleToggleRequest(BaseModel):
    module: str = Field(..., min_length=1, max_length=64)
    enabled: bool
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=16)


def _row_val(row: Any, idx: int, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        return row[idx]


def _lookup_admin_auth_row(username: str) -> tuple[Any | None, bool]:
    """Return (user_row, users_table_present). Fails closed with HTTP 503 on DB error."""
    try:
        conn = get_db_connection()
    except Exception as exc:
        logger.warning("[System] Failed to open DB for admin re-auth (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "REAUTH_UNAVAILABLE",
                "message": "Authentication store is unavailable for administrator re-authentication",
            },
        ) from exc
    try:
        has_users = (
            conn.execute(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = current_schema() AND table_name = 'users' LIMIT 1"
            ).fetchone()
            is not None
        )
        if not has_users:
            return None, False
        row = conn.execute(
            "SELECT id, username, password FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        return row, True
    except Exception as exc:
        logger.warning("[System] Failed to query user for admin re-auth (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "REAUTH_UNAVAILABLE",
                "message": "Failed to verify administrator re-authentication state",
            },
        ) from exc
    finally:
        conn.close()


async def _verify_admin_reauth(
    user: Dict[str, Any],
    current_password: str,
    *,
    require_on_db_user: bool = True,
) -> None:
    """Verify administrator password re-authentication when applicable."""
    from api.users import _is_bcrypt_hash, _verify_password

    username = str((user or {}).get("username") or "").strip()
    if not username:
        if RELEASE_BINARY_ENFORCED:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "REAUTH_REQUIRED",
                    "message": "Administrator password re-authentication required",
                },
            )
        return

    row, has_users = _lookup_admin_auth_row(username)
    if not has_users:
        if RELEASE_BINARY_ENFORCED:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "REAUTH_UNAVAILABLE",
                    "message": "Authentication store is unavailable for administrator re-authentication",
                },
            )
        return
    if row is None:
        if RELEASE_BINARY_ENFORCED:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "REAUTH_REQUIRED",
                    "message": "Administrator account not found for re-authentication",
                },
            )
        return

    stored_pw = str(_row_val(row, 2, "password") or "")
    pw_provided = bool(str(current_password or ""))
    must_verify_pw = bool(stored_pw) and (
        require_on_db_user
        or _is_bcrypt_hash(stored_pw)
        or pw_provided
    )
    if must_verify_pw:
        if not pw_provided or not await _verify_password(current_password, stored_pw):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "REAUTH_REQUIRED",
                    "message": "Administrator password re-authentication required",
                },
            )


def _read_license_usage() -> tuple[Dict[str, int] | None, bool]:
    try:
        conn = get_db_connection()
        try:
            usage = collect_license_usage(conn)
        finally:
            conn.close()
        return usage, False
    except Exception as exc:
        logger.warning("[System] Failed to collect license usage (%s): %s", type(exc).__name__, exc)
        return None, True


@router.get("/info")
async def get_system_info(request: Request) -> Dict[str, Any]:
    system_name = _get_system_name()
    lic_status = get_license_status()
    user = None
    if request.headers.get("authorization"):
        try:
            user = _get_current_user(request)
        except HTTPException:
            user = None
    if user is None:
        anon_license = lic_status.to_anonymous_dict()
        return {
            "version": VERSION,
            "edition": lic_status.edition,
            "build_date": BUILD_DATE,
            "project_name": settings.PROJECT_NAME,
            "system_name": system_name,
            "requires_activation": bool(anon_license["requires_activation"]),
            "license": anon_license,
        }
    is_admin = str(user.get("role", "")).strip() == "Administrator"
    usage, usage_error = _read_license_usage()
    managed_devices = None if usage_error or usage is None else usage.get("devices", 0)
    return {
        "version": VERSION,
        "edition": lic_status.edition,
        "build_date": BUILD_DATE,
        "project_name": settings.PROJECT_NAME,
        "system_name": system_name,
        "managed_devices": managed_devices,
        "usage_error": usage_error,
        "sla": "99.99%",
        "inspection_coverage": "100%",
        "license": lic_status.to_public_dict(
            usage=usage,
            include_admin_fields=is_admin,
            usage_error=usage_error,
        ),
        "environment": settings.ENVIRONMENT,
    }


@router.get("/license")
async def get_license_info(_user=require_role("Viewer")) -> Dict[str, Any]:
    usage, usage_error = _read_license_usage()
    lic_status = get_license_status(force_refresh=True)
    is_admin = str(_user.get("role", "")).strip() == "Administrator"
    return {
        "success": True,
        "data": lic_status.to_public_dict(
            usage=usage,
            include_admin_fields=is_admin,
            usage_error=usage_error,
        ),
        "message": "",
    }


@router.post("/license/preview")
async def preview_license(body: LicensePreviewRequest, _user=require_role("Administrator")) -> Dict[str, Any]:
    preview = preview_license_document(body.license_content)
    preview["mfa_required"] = False
    return {
        "success": True,
        "data": preview,
        "message": "",
    }


@router.post("/license/modules")
async def update_license_module(body: LicenseModuleToggleRequest, _user=require_role("Administrator")) -> Dict[str, Any]:
    await _verify_admin_reauth(
        _user,
        body.current_password,
        require_on_db_user=True,
    )
    actor = str(_user.get("username") or "administrator")
    status = set_admin_module_state(
        body.module,
        body.enabled,
        actor=actor,
    )
    usage, usage_error = _read_license_usage()
    return {
        "success": True,
        "data": status.to_public_dict(
            usage=usage,
            include_admin_fields=True,
            usage_error=usage_error,
        ),
        "message": f"Module '{body.module}' {'enabled' if body.enabled else 'paused'}",
    }


@router.post("/license/activate")
async def activate_license(body: LicenseActivateRequest, _user=require_role("Administrator")) -> Dict[str, Any]:
    await _verify_admin_reauth(
        _user,
        body.current_password,
        require_on_db_user=False,
    )
    actor = str(_user.get("username") or "administrator")
    status = activate_license_document(
        body.license_content,
        actor=actor,
        enable_modules=body.enable_modules,
    )
    usage, usage_error = _read_license_usage()
    return {
        "success": True,
        "data": status.to_public_dict(
            usage=usage,
            include_admin_fields=True,
            usage_error=usage_error,
        ),
        "message": "License activated",
    }

@router.get("/check-update")
async def check_for_updates() -> Dict[str, Any]:
    latest_version = VERSION
    return {
        "current_version": VERSION,
        "latest_version": latest_version,
        "update_available": latest_version != VERSION,
        "changelog": [ "优化 Linux/Docker 运行时稳定性。",  "修复定时备份任务中的权限拦截问题。",  "改进许可证验证引擎，支持版本授权控制。"] if latest_version != VERSION else [],
        "severity": "important",
        "release_date": "2026-05-10"
    }

@router.get("/download-terminal-agent")
def download_terminal_agent(platform: str = "windows"):
    """Return the workstation Agent matching the browser workstation OS.

    The Nexora server is Linux/Docker-only from v1.0.9, but operators may
    access it from Windows workstations. The Windows Agent is therefore a
    workstation artifact and can be served from a configured release URL.
    """
    from fastapi.responses import FileResponse, StreamingResponse
    from urllib.error import HTTPError, URLError
    from urllib.request import Request as UrlRequest, urlopen
    platform_key = (platform or "windows").strip().lower()
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    scripts_root = os.path.join(project_root, "scripts")
    if platform_key in {"ubuntu", "linux", "unix"}:
        installer_path = os.path.join(scripts_root, "install-terminal-agent.sh")
        if not os.path.exists(installer_path):
            return {"success": False, "error": "Linux Terminal Agent installer is not available in this release"}
        return FileResponse(installer_path, media_type="text/x-shellscript", filename="install-terminal-agent.sh")
    if platform_key not in {"windows", "win"}:
        return {"success": False, "error": "Unsupported Terminal Agent platform"}
    executable_path = os.path.join(project_root, "artifacts", "terminal-agent", f"v{WINDOWS_AGENT_VERSION}", "NexoraTerminalAgent.exe")
    if os.path.exists(executable_path):
        return FileResponse(executable_path, media_type="application/vnd.microsoft.portable-executable", filename="NexoraTerminalAgent.exe")
    release_url = os.environ.get("TERMINAL_AGENT_WINDOWS_URL", "").strip()
    if not release_url or release_url in LEGACY_WINDOWS_AGENT_URLS:
        release_url = DEFAULT_WINDOWS_AGENT_URL
    if release_url.startswith(("https://", "http://")):
        try:
            remote_response = urlopen( UrlRequest(release_url, headers={"User-Agent": "Nexora-NetOps/Terminal-Agent"}),  timeout=20,)
        except (HTTPError, URLError, TimeoutError) as exc:
            return { "success": False,  "error": f"Windows Terminal Agent download is unavailable: {exc}",}
        def stream_executable():
            try:
                while True:
                    chunk = remote_response.read(1024 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                remote_response.close()
        return StreamingResponse(
            stream_executable(),
            media_type="application/vnd.microsoft.portable-executable",
            headers={ "Content-Disposition": 'attachment; filename="NexoraTerminalAgent.exe"',  "Cache-Control": "no-store",},
        )
    return { "success": False,  "error": "Windows Terminal Agent executable is not available. Configure TERMINAL_AGENT_WINDOWS_URL or use the Linux installer.",}

@router.get("/exchange-token")
async def exchange_token(token: str) -> Dict[str, Any]:
    if token.startswith(LOCAL_TERMINAL_RELAY_PREFIX):
        return {"success": False, "error": "Terminal Agent upgrade required for SSH relay"}
    return _exchange_terminal_token(token)

def _exchange_terminal_token(token: str, *, relay: bool = False) -> Dict[str, Any]:
    conn = get_db_connection()
    try:
        res = conn.execute(
            "SELECT * FROM pam_sessions WHERE session_token = ? "
            "AND COALESCE(session_kind, 'ssh_terminal') != 'device_web' LIMIT 1 FOR UPDATE",
            (token,),
        ).fetchone()
        if not res:
            return {"success": False, "error": "Invalid session token"}
        session_data = dict(res)
        if relay and (
            not token.startswith(LOCAL_TERMINAL_RELAY_PREFIX)
            or session_data.get("connect_method") != "local"
            or session_data.get("status") not in {"pending", "connecting"}
        ):
            return {"success": False, "error": "Invalid SSH relay ticket"}
        if session_data.get("token_consumed"):
            return {"success": False, "error": "Token already consumed"}
        expires_at_str = session_data.get("token_expires_at")
        try:
            expires_at = datetime.strptime(expires_at_str, '%Y-%m-%dT%H:%M:%S+00:00').replace(tzinfo=timezone.utc)
        except Exception:
            try:
                expires_at = datetime.fromisoformat(expires_at_str)
            except Exception:
                return {"success": False, "error": "Invalid expiry time format in session"}
        if datetime.now(timezone.utc) > expires_at:
            return {"success": False, "error": "Token expired"}
        host = session_data.get("target_ip")
        user = session_data.get("login_username")
        target_port = resolve_ssh_port(session_data)
        # Relay tickets are bound to the inventory record authorized at creation.
        if relay:
            if session_data.get('device_id'):
                dev_res = conn.execute( 'SELECT * FROM devices WHERE id = ? AND ip_address = ?', (session_data['device_id'], host),).fetchone()
            else:
                dev_res = conn.execute( 'SELECT * FROM physical_assets WHERE id = ? AND management_ip = ?', (session_data['asset_id'], host),).fetchone()
        else:
            dev_res = conn.execute("SELECT * FROM devices WHERE ip_address = ? LIMIT 1", (host,)).fetchone()
            if not dev_res:
                dev_res = conn.execute("SELECT * FROM physical_assets WHERE management_ip = ? LIMIT 1", (host,)).fetchone()
        if not dev_res:
            return {"success": False, "error": f"Device/Asset with IP {host} not found in database"}
        device_data = dict(dev_res)
        # A physical asset lookup does not carry the device-side asset_id
        # column, so add the link before resolving role-specific credentials.
        # This keeps the protocol handler aligned with the Web/PAM path.
        if not device_data.get('asset_id') and device_data.get('management_ip'):
            device_data['asset_id'] = device_data.get('id')
        target_port = resolve_ssh_port(session_data) if session_data.get("target_port") else resolve_ssh_port(device_data)
        resolved_credentials = resolve_device_credentials(device_data)
        password = ""
        if relay:
            role = session_data['access_level']
            if role in {'normal', 'admin'} and user == resolved_credentials.get(f'{role}_username'):
                password = resolved_credentials.get(f'{role}_password') or ''
        elif user == resolved_credentials.get('normal_username'):
            password = resolved_credentials.get('normal_password') or ''
        elif user == resolved_credentials.get('admin_username'):
            password = resolved_credentials.get('admin_password') or ''
        elif user == device_data.get("username"):
            # Legacy single-account records are still supported, but only as
            # a final fallback after the two explicit CMDB roles.
            password = resolved_credentials.get('password') or ''
        if not password:
            return {"success": False, "error": f"Password for user {user} on {host} not found"}
        # Decrypt password
        plain_password = decrypt_credential(password)
        if not plain_password:
            plain_password = password
        # Consume token
        conn.execute(
            "UPDATE pam_sessions SET token_consumed = 1, "
            "status = CASE WHEN ? = 1 THEN 'connecting' ELSE status END, updated_at = ? WHERE session_token = ?",
            (int(relay), datetime.now(timezone.utc).isoformat(timespec='seconds'), token),
        )
        conn.commit()
        return { "success": True,  **({'session_id': session_data['id']} if relay else {}),  "ip": host,  "port": target_port,  "user": user,  "password": plain_password}
    except Exception as e:
        logger.exception('[System] Terminal token exchange failed')
        error = 'SSH relay ticket exchange failed' if relay else f'Internal error during exchange: {e}'
        return {"success": False, "error": error}
    finally:
        conn.close()

def _update_terminal_relay_status(session_id: str, status: str, reason: str = '', duration: int = 0) -> bool:
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    conn = get_db_connection()
    try:
        if status == 'active':
            result = conn.execute(
                "UPDATE pam_sessions SET status = 'active', connected_at = ?, updated_at = ? "
                "WHERE id = ? AND status = 'connecting' AND token_consumed = 1",
                (now, now, session_id),
            )
        else:
            result = conn.execute(
                "UPDATE pam_sessions SET status = ?, closed_at = ?, close_reason = ?, duration_seconds = ?, updated_at = ? "
                "WHERE id = ? AND status IN ('active', 'connecting')",
                (status, now, reason, duration, now, session_id),
            )
        conn.commit()
        return result.rowcount == 1
    finally:
        conn.close()

def expire_pending_terminal_relays(conn, now: str) -> None:
    conn.execute(
        "UPDATE pam_sessions SET status = 'timeout', closed_at = ?, updated_at = ?, "
        "close_reason = 'local_ssh_relay_ticket_expired' "
        "WHERE status IN ('pending', 'connecting') AND token_consumed = 0 "
        "AND session_token LIKE ? AND token_expires_at <= ?",
        (now, now, f'{LOCAL_TERMINAL_RELAY_PREFIX}%', now),
    )
    conn.commit()

def _terminal_relay_is_active(session_id: str) -> bool:
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT status FROM pam_sessions WHERE id = ?", (session_id,)).fetchone()
        return bool(row and row['status'] == 'active')
    finally:
        conn.close()

def _load_terminal_relay_required_modules(session_id: str) -> tuple[str, ...]:
    from api.pam import _get_live_license_status_fail_closed, _required_ws_modules_for_session
    conn = get_db_connection()
    try:
        sess_row = conn.execute("SELECT * FROM pam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not sess_row:
            return ('pam',)
        session = dict(sess_row)
        dev_row = conn.execute("SELECT * FROM devices WHERE id = ?", (session.get('device_id') or '',)).fetchone() if session.get('device_id') else None
        asset_row = conn.execute("SELECT * FROM physical_assets WHERE id = ?", (session.get('asset_id') or '',)).fetchone() if session.get('asset_id') else None
        _ok, lic_status, _reason = _get_live_license_status_fail_closed()
        return _required_ws_modules_for_session(
            session,
            dict(dev_row) if dev_row else None,
            dict(asset_row) if asset_row else None,
            status=lic_status,
        )
    finally:
        conn.close()

async def _forward_terminal_relay(
    websocket: WebSocket,
    reader,
    writer,
    session_id: str,
    *,
    required_modules: tuple[str, ...] = ('terminal_basic', 'pam'),
) -> str:
    async def from_client():
        while True:
            data = await websocket.receive_bytes()
            if not 0 < len(data) <= SSH_RELAY_CHUNK_SIZE:
                raise ValueError('Invalid SSH relay frame size')
            writer.write(data)
            await writer.drain()
    async def from_device():
        while data := await reader.read(SSH_RELAY_CHUNK_SIZE):
            await websocket.send_bytes(data)
    async def until_revoked():
        # A kill request can be handled by a worker which doesn't own this socket.
        while await asyncio.to_thread(_terminal_relay_is_active, session_id):
            await asyncio.sleep(2)
    async def until_license_revoked():
        from api.pam import _check_live_session_entitlement
        while True:
            await asyncio.sleep(LICENSE_RECHECK_INTERVAL_SECONDS)
            allowed, _st, lic_reason = await asyncio.to_thread(
                _check_live_session_entitlement,
                required_modules,
                protocol='ssh',
                write=True,
            )
            if not allowed:
                logger.warning('SSH relay session %s revoked (%s); disconnecting', session_id, lic_reason)
                return 'license_revoked'
    tasks = [asyncio.create_task(coro) for coro in (from_client(), from_device(), until_revoked(), until_license_revoked())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            result = task.result()
            if result == 'license_revoked':
                return 'license_revoked'
        return 'local_ssh_relay_disconnected'
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

async def local_terminal_relay(websocket: WebSocket, active_sessions: dict) -> None:
    auth = websocket.headers.get('Authorization', '')
    prefix = f'Bearer {LOCAL_TERMINAL_RELAY_PREFIX}'
    if not auth.startswith(prefix) or len(auth) != len(prefix) + 32:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    details = await asyncio.to_thread(_exchange_terminal_token, auth[7:], relay=True)
    if not details['success']:
        await websocket.send_json(details)
        await websocket.close(code=1008)
        return
    session_id = details.pop('session_id')
    active_sessions[session_id] = {'ws': websocket, 'loop': asyncio.get_running_loop()}
    started = monotonic()
    writer = None
    ready = False
    status, reason = 'closed', 'local_ssh_relay_disconnected'
    try:
        required_modules = await asyncio.to_thread(_load_terminal_relay_required_modules, session_id)
        from api.pam import _check_live_session_entitlement
        entitled, _st, lic_reason = await asyncio.to_thread(
            _check_live_session_entitlement,
            required_modules,
            protocol='ssh',
            write=True,
        )
        if not entitled:
            logger.warning('SSH relay session %s rejected before connect (%s, required=%s)', session_id, lic_reason, required_modules)
            status, reason = 'closed', 'license_revoked'
            with suppress(Exception):
                await asyncio.wait_for(
                    websocket.send_json({'success': False, 'code': 'LICENSE_REVOKED', 'error': 'License revoked or module disabled'}),
                    timeout=5.0,
                )
            return
        with suppress(Exception):
            from core.app_bootstrap import register_active_websocket
            register_active_websocket(websocket, required_modules, asyncio.get_running_loop())
        try:
            reader, writer = await asyncio.wait_for( asyncio.open_connection(details['ip'], details['port']), timeout=8,)
        except (OSError, TimeoutError) as exc:
            logger.info('SSH relay could not connect for session %s: %s', session_id, exc)
            status, reason = 'error', 'local_ssh_relay_connect_failed'
            await websocket.send_json({'success': False, 'error': 'SSH relay could not connect to the device'})
            return
        if not await asyncio.to_thread(_update_terminal_relay_status, session_id, 'active'):
            return
        await websocket.send_json(details)
        ready = True
        reason = await _forward_terminal_relay(websocket, reader, writer, session_id, required_modules=required_modules)
        if reason == 'license_revoked':
            with suppress(Exception):
                await asyncio.wait_for(
                    websocket.send_json({
                        'type': 'notice',
                        'level': 'error',
                        'code': 'LICENSE_REVOKED',
                        'message': 'License revoked or module disabled; SSH relay disconnected',
                    }),
                    timeout=5.0,
                )
    except (WebSocketDisconnect, OSError):
        pass
    except Exception:
        logger.exception('SSH relay failed for session %s', session_id)
        status, reason = 'error', 'local_ssh_relay_failed'
        if not ready:
            with suppress(Exception):
                await websocket.send_json({'success': False, 'error': 'SSH relay could not start'})
    finally:
        active_sessions.pop(session_id, None)
        if writer is not None:
            writer.close()
            with suppress(OSError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), timeout=2)
        try:
            await asyncio.to_thread(_update_terminal_relay_status, session_id, status, reason, int(monotonic() - started))
        finally:
            safe_reason = str(reason or '').encode('utf-8')[:123].decode('utf-8', errors='ignore')
            close_code = 4403 if reason == 'license_revoked' else (1000 if status == 'closed' else 1011)
            with suppress(Exception):
                await asyncio.wait_for(websocket.close(code=close_code, reason=safe_reason), timeout=5.0)

@router.post("/launch-terminal")
async def launch_terminal(payload: Dict[str, Any], request: Request) -> Dict[str, Any]:
    import logging
    import uuid
    from datetime import datetime, timezone, timedelta
    from services.audit_service import log_audit_event
    logger = logging.getLogger(__name__)
    app_type = payload.get("app_type")
    path = payload.get("path")
    host = payload.get("host")
    user = payload.get("user")
    requester_username = payload.get("requester_username", "unknown")
    access_level = payload.get("access_level", "normal")  # 'normal' | 'admin'
    mfa_code = payload.get("mfa_code")
    fixed_pin = payload.get("fixed_pin")
    # ── 特权账号登录必须先通过 MFA 审批 ──────────────────────────
    auth_session = None
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        from api.users import validate_session_token
        auth_session = validate_session_token(auth_header[7:].strip())
    if not auth_session or not auth_session.get('username'):
        return {"success": False, "error": "需要有效的登录会话"}
    requester_username = auth_session['username']
    if access_level not in {'normal', 'admin'}:
        raise HTTPException(status_code=400, detail='Invalid terminal access level')
    if app_type not in {'standard', 'xshell', 'putty', 'securecrt', 'mobaxterm'}:
        raise HTTPException(status_code=400, detail='Unsupported terminal client')
    # A read-only session must never mint a credential exchange token.
    if auth_session.get('role') not in {'Operator', 'Administrator'}:
        raise HTTPException(status_code=403, detail='Terminal execution permission required')
    if access_level == "admin":
        from api.pam import _check_live_session_entitlement, _raise_session_license_error
        pam_entitled, _pam_status, pam_reason = _check_live_session_entitlement(('pam',), protocol='ssh', write=True)
        if not pam_entitled:
            _raise_session_license_error(pam_reason, required_module='pam', message='Privileged terminal access requires the PAM module')
        if not auth_session or not auth_session.get('username'):
            return {"success": False, "error": "管理员访问需要有效的登录会话"}
        if not mfa_code or not fixed_pin:
            return { "success": False,  "requires_mfa": True,  "error": "特权访问需要 MFA 验证",}
        from api.pam import _verify_mfa_totp
        ok, err = _verify_mfa_totp(requester_username, fixed_pin, mfa_code)
        if not ok:
            return {"success": False, "error": err or "MFA 验证失败"}
    # ──────────────────────────────────────────────────────────────
    # 1. Fetch the password from DB
    conn = get_db_connection()
    try:
        device_row = conn.execute("SELECT * FROM devices WHERE ip_address = ? LIMIT 1", (host,)).fetchone()
        asset_row = None
        if device_row and device_row['asset_id']:
            asset_row = conn.execute( "SELECT * FROM physical_assets WHERE id = ? LIMIT 1",  (device_row['asset_id'],),).fetchone()
        if not device_row:
            asset_row = conn.execute("SELECT * FROM physical_assets WHERE management_ip = ? LIMIT 1", (host,)).fetchone()
        if not device_row and not asset_row:
            return {"success": False, "error": f"Device/Asset with IP {host} not found in database"}
        device_data = dict(device_row or asset_row)
        if asset_row:
            device_data['asset_id'] = asset_row['id']
        scope_data = dict(asset_row or device_row)
        if scope_data.get('site_id'):
            site = conn.execute('SELECT tenant_id FROM sites WHERE id = ?', (scope_data['site_id'],)).fetchone()
            if site:
                scope_data['site_tenant_id'] = site['tenant_id']
        enforce_loaded_resource(auth_session, scope_data, 'command', 'execute')
        if asset_row:
            enforce_loaded_resource(auth_session, scope_data, 'asset', 'view')
        from api.pam import _check_live_session_entitlement, _is_mandatory_pam_target, _raise_session_license_error
        mandatory_pam = _is_mandatory_pam_target(dict(device_row) if device_row else None, dict(asset_row) if asset_row else None)
        requires_pam = (access_level == 'admin') or mandatory_pam
        entitled, _lic_status, ent_reason = _check_live_session_entitlement(
            ('pam',) if requires_pam else ('terminal_basic', 'pam'),
            protocol='ssh',
            write=True,
        )
        if not entitled:
            err_msg = (
                'Privileged terminal access requires the PAM module'
                if access_level == 'admin'
                else 'Mandatory PAM target requires the PAM module and cannot downgrade to terminal_basic'
                if mandatory_pam
                else 'Terminal relay requires terminal_basic or pam module'
            )
            _raise_session_license_error(ent_reason, required_module='pam' if requires_pam else 'terminal_basic', message=err_msg)
        target_port = resolve_ssh_port(device_data)
        resolved = resolve_device_credentials(device_data)
        role_prefix = 'admin' if access_level == 'admin' else 'normal'
        login_user = resolved.get(f'{role_prefix}_username') or ''
        password = resolved.get(f'{role_prefix}_password') or ''
        if not login_user or not password:
            return {"success": False, "error": f"{role_prefix} credentials for {host} not found"}
        # The asset role is authoritative. Ignore a stale generic username
        # sent by an older client and launch the selected role account.
        user = login_user
        # The relay carries encrypted SSH. Track the connection lifecycle in PAM.
        asset_id = asset_row['id'] if asset_row else None
        device_id = device_row['id'] if device_row else ""
        hostname = device_data.get("hostname") or host
        session_id = f"session-{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc)
        now_str = now.strftime('%Y-%m-%dT%H:%M:%S+00:00')
        expires_at = (now + timedelta(seconds=LOCAL_TERMINAL_TOKEN_TTL_SECONDS)).strftime('%Y-%m-%dT%H:%M:%S+00:00')
        session_token = f"{LOCAL_TERMINAL_RELAY_PREFIX}{uuid.uuid4().hex}"
        try:
            conn.execute('''
                INSERT INTO pam_sessions (
                    id, tenant_id, asset_id, device_id, requester_username, access_level,
                    login_username, connect_method, target_ip, target_port,
                    status, connected_at, closed_at, close_reason,
                    duration_seconds, recording_path,
                    session_token, token_expires_at, token_consumed,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                session_id, tenant_id_for_write(user=auth_session), asset_id, device_id, requester_username, access_level,
                user, 'local', host, target_port,
                'pending', None, None, '',
                0, '',  # no recording for local sessions
                session_token, expires_at, 0,
                now_str, now_str,
            ))
            audit_kwargs = dict(
                event_type='pam.session.local_launch',
                category='access',
                severity='info' if access_level == 'normal' else 'warning',
                status='open',
                summary=f'Local SSH relay requested: {user}@{host} via {app_type} ({access_level})',
                actor_username=requester_username,
                target_type='asset',
                target_id=asset_id,
                target_name=hostname,
                device_id=device_id,
                details={
                    'session_id': session_id,
                    'app_type': app_type,
                    'login_username': user,
                    'access_level': access_level,
                    'note': 'SSH relay carries encrypted traffic without command recording',
                },
            )
            if requires_pam:
                try:
                    log_audit_event(**audit_kwargs, conn=conn)
                except Exception as audit_err:
                    conn.rollback()
                    raise HTTPException(
                        status_code=503,
                        detail={'code': 'PAM_AUDIT_UNAVAILABLE', 'message': 'Audit service unavailable; controlled PAM operation rejected'},
                    ) from audit_err
                conn.commit()
            else:
                conn.commit()
                log_audit_event(**audit_kwargs)
        except HTTPException:
            raise
        except Exception as db_err:
            logger.exception("[System] Failed to create local SSH relay session")
            raise HTTPException(status_code=503, detail="Unable to create SSH relay session") from db_err
        # ─────────────────────────────────────────────────────────────
    finally:
        conn.close()
    # Executable paths belong to the workstation Agent. Never execute a
    # client-selected program (or shell command) on the API host.
    return {
        "success": True,
        "session_id": session_id,
        "client_side": True,
        "terminal_mode": "relay",
        "session_token": session_token,
        "port": target_port,
        "path_unavailable": bool(path),
    }
