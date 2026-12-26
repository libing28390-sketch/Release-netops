"""Asset remote desktop profiles and the authenticated PAM Guacamole tunnel."""
from __future__ import annotations
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlsplit
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
import httpx
from pydantic import BaseModel, ConfigDict, Field
import websockets
from core.config import settings
from core.license import enforce_license_for_websocket
from core.rbac import require_permission
from core.tenant_policy import tenant_id_for_write
from database import get_db_connection
from services.audit_service import log_audit_event
from services.guacamole_service import ( GuacamoleConnection, GuacamoleServiceError, build_connection_parameters, create_connection, release_authorization, )
from services.pam_access_endpoints import ( encrypt_request_token, find_idempotent_session, normalize_target_host, request_fingerprint, resolve_allowed_target_ip, )
from services.pam_remote_desktop import ( TICKET_TTL_SECONDS, build_session_id, build_session_ticket, enforce_asset_scope, list_asset_profiles, list_scoped_profiles, load_asset, resolve_remote_desktop_credentials, save_asset_profile, ticket_digest, utc_iso, utc_now, valid_ticket_format, )
logger = logging.getLogger(__name__)
router = APIRouter()
ws_router = APIRouter()
REMOTE_RECORDING_SUFFIX = ".guac"
REMOTE_RECORDING_CONTENT_TYPE = "application/octet-stream"
REMOTE_DESKTOP_MAX_SECONDS = 8 * 60 * 60
REMOTE_DESKTOP_LEASE_SECONDS = 60
REMOTE_DESKTOP_LEASE_REFRESH_SECONDS = 10
REMOTE_DESKTOP_STATUS_POLL_SECONDS = 2
LICENSE_RECHECK_INTERVAL_SECONDS = 12.0
MAX_WS_FRAME_BYTES = 16 * 1024 * 1024
_DIAGNOSTIC_GUACAMOLE_INSTRUCTIONS = frozenset({ "ack", "args", "audio", "connect", "disconnect", "error", "image", "nop", "ready", "select", "size", "sync", "timezone", "video", })
_ERROR_MESSAGES = { "REMOTE_DESKTOP_CONNECT_TIMEOUT": "Remote desktop connection timed out", "REMOTE_DESKTOP_FRAME_TOO_LARGE": "Remote desktop message exceeded the allowed size", }
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)
def _session_user_id(user: dict) -> str:
    return str(user.get("user_id") or user.get("id") or "").strip()
@contextmanager
def _db(*, rollback_on_error: bool = False):
    conn = get_db_connection()
    try:
        yield conn
    except Exception:
        if rollback_on_error:
            conn.rollback()
        raise
    finally:
        conn.close()
class RemoteDesktopProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_name: str = Field(default="", max_length=120)
    target_host: str = Field(default="", max_length=253)
    enabled: bool = True
    port: int | None = Field(default=None, ge=1, le=65535)
    normal_credential_id: str | None = Field(default=None, max_length=200)
    admin_credential_id: str | None = Field(default=None, max_length=200)
    rdp_domain: str = Field(default="", max_length=255)
    rdp_security_mode: Literal["any", "nla", "tls", "rdp"] = "nla"
    rdp_cert_fingerprint: str = Field(default="", max_length=64)
    clipboard_enabled: bool = False
class RemoteDesktopProfileCreateInput(RemoteDesktopProfileInput):
    protocol: Literal["rdp", "vnc"]
class RemoteDesktopSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=200)
    profile_id: str = Field(default="", max_length=200)
    protocol: Literal["rdp", "vnc"] | None = None
    access_level: Literal["normal", "admin"] = "normal"
    reason: str = Field(min_length=3, max_length=1000)
    request_id: str = Field(default="", max_length=160)
    fixed_pin: str | None = Field(default=None, max_length=16)
    mfa_code: str | None = Field(default=None, max_length=16)
@router.get("/assets/{asset_id}/remote-desktop-profiles")
def get_remote_desktop_profiles(asset_id: str, user=require_permission("asset", "view")):
    with _db() as conn:
        enforce_asset_scope(user, load_asset(conn, asset_id), "view")
        return {"success": True, "data": list_asset_profiles(conn, asset_id)}
@router.put("/assets/{asset_id}/remote-desktop-profiles/{profile_key}")
def put_remote_desktop_profile( asset_id: str, profile_key: str, payload: RemoteDesktopProfileInput, user=require_permission("asset", "update") ):
    with _db(rollback_on_error=True) as conn:
        asset = load_asset(conn, asset_id)
        enforce_asset_scope(user, asset, "update")
        if profile_key in {"rdp", "vnc"}:
            protocol, profile_id = profile_key, ""
        else:
            existing = conn.execute( "SELECT protocol FROM asset_remote_desktop_profiles WHERE id = ? AND asset_id = ?", (profile_key, asset_id), ).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Remote desktop profile not found")
            protocol, profile_id = str(existing["protocol"]), profile_key
        profile = save_asset_profile(conn, asset_id, protocol, payload.model_dump(), str(user.get("username") or ""), profile_id=profile_id)
        log_audit_event(
            event_type="asset.remote_desktop_profile.updated", category="access", severity="info", status="success",
            summary=f"Remote desktop profile updated for asset {asset_id}",
            actor_id=_session_user_id(user), actor_username=str(user.get("username") or ""), actor_role=str(user.get("role") or ""),
            target_type="asset", target_id=asset_id, target_name=str(asset.get("hostname") or asset_id),
            details={ "profile_id": profile["id"], "protocol": profile["protocol"], "enabled": profile["enabled"], "port": profile["port"], "rdp_security_mode": profile["rdp_security_mode"], },
            conn=conn,
        )
        conn.commit()
        return {"success": True, "data": profile}
@router.post("/assets/{asset_id}/remote-desktop-profiles", status_code=201)
def create_remote_desktop_profile( asset_id: str, payload: RemoteDesktopProfileCreateInput, user=require_permission("asset", "update") ):
    with _db(rollback_on_error=True) as conn:
        enforce_asset_scope(user, load_asset(conn, asset_id), "update")
        profile = save_asset_profile(conn, asset_id, payload.protocol, payload.model_dump(), str(user.get("username") or ""), create_new=True)
        conn.commit()
        return {"success": True, "data": profile}
@router.delete("/assets/{asset_id}/remote-desktop-profiles/{profile_id}")
def delete_remote_desktop_profile(asset_id: str, profile_id: str, user=require_permission("asset", "update")):
    with _db(rollback_on_error=True) as conn:
        enforce_asset_scope(user, load_asset(conn, asset_id), "update")
        deleted = conn.execute("DELETE FROM asset_remote_desktop_profiles WHERE id = ? AND asset_id = ?", (profile_id, asset_id))
        if getattr(deleted, "rowcount", 0) != 1:
            raise HTTPException(status_code=404, detail="Remote desktop profile not found")
        conn.commit()
        return {"success": True, "data": {"ok": True}}
@router.get("/pam/remote-desktop-profiles")
def get_batch_remote_desktop_profiles( asset_ids: str = Query(default="", max_length=12000), user=require_permission("asset", "view") ):
    requested = list(dict.fromkeys(item.strip() for item in asset_ids.split(",") if item.strip()))
    if len(requested) > 200:
        raise HTTPException(status_code=422, detail="At most 200 assets may be requested")
    with _db() as conn:
        return {"success": True, "data": list_scoped_profiles(conn, user, requested)}
def _profile_for_session(conn, asset_id: str, profile_id: str = "", protocol: str = "") -> dict:
    if profile_id:
        row = conn.execute("SELECT * FROM asset_remote_desktop_profiles WHERE id = ? AND asset_id = ?", (profile_id, asset_id)).fetchone()
    elif protocol:
        rows = conn.execute( "SELECT * FROM asset_remote_desktop_profiles WHERE asset_id = ? AND protocol = ? ORDER BY created_at, id", (asset_id, protocol), ).fetchall()
        if len(rows) > 1:
            raise HTTPException(status_code=409, detail="Multiple remote desktop profiles match; profile_id is required")
        row = rows[0] if rows else None
    else:
        raise HTTPException(status_code=422, detail="profile_id is required")
    if not row:
        raise HTTPException(status_code=404, detail="Remote desktop profile not found")
    profile = dict(row)
    if not bool(profile.get("enabled")):
        raise HTTPException(status_code=409, detail="Remote desktop profile is disabled")
    return profile
def _resolve_asset_host(asset: dict, profile: dict | None = None) -> str:
    host = str((profile or {}).get("target_host") or "").strip() or str(asset.get("management_ip") or "").strip()
    try:
        return resolve_allowed_target_ip(host)
    except HTTPException as exc:
        raise HTTPException(status_code=422, detail="Asset or endpoint target host is invalid") from exc
def _new_remote_recording_location(session_id: str) -> tuple[str, str]:
    configured_root = str(os.getenv("GUACAMOLE_RECORDING_DIR", "") or "").strip() or str( Path(settings.STORAGE_SPOOL_ROOT).expanduser() / "remote_desktop_recordings" )
    root = Path(configured_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = (root / session_id).resolve()
    try:
        directory.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail="Recording path configuration is invalid") from exc
    directory.mkdir(mode=0o700, parents=False, exist_ok=True)
    if directory.is_symlink():
        raise HTTPException(status_code=500, detail="Recording path configuration is invalid")
    guacd_root = str(os.getenv("GUACAMOLE_GUACD_RECORDING_DIR", "/recordings") or "/recordings").rstrip("/")
    if not guacd_root.startswith("/") or ".." in Path(guacd_root).parts:
        raise HTTPException(status_code=500, detail="Recording path configuration is invalid")
    return str(directory / f"{session_id}{REMOTE_RECORDING_SUFFIX}"), f"{guacd_root}/{session_id}"
def create_remote_desktop_session(payload: RemoteDesktopSessionInput, user: dict) -> dict:
    username, requester_id = str(user.get("username") or "").strip(), _session_user_id(user)
    if not username or not requester_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A session reason is required")
    with _db(rollback_on_error=True) as conn:
        asset = load_asset(conn, payload.asset_id)
        enforce_asset_scope(user, asset, "view")
        device_row = conn.execute("SELECT * FROM devices WHERE asset_id = ? ORDER BY id LIMIT 1", (payload.asset_id,)).fetchone()
        device = dict(device_row) if device_row else None
        from api.pam import _authorize_pam_session_create, _check_live_session_entitlement, _raise_session_license_error, _verify_mfa_totp
        _authorize_pam_session_create(user, asset, device, conn=conn)
        profile = _profile_for_session(conn, payload.asset_id, str(payload.profile_id or "").strip(), str(payload.protocol or "").strip().lower())
        protocol = str(profile.get("protocol") or "").lower()
        if (payload.protocol and str(payload.protocol).lower() != protocol) or protocol not in {"rdp", "vnc"}:
            raise HTTPException(status_code=404, detail="Remote desktop profile not found")
        entitled, _lic_status, ent_reason = _check_live_session_entitlement(("pam",), protocol=protocol, write=True)
        if not entitled:
            _raise_session_license_error(ent_reason, required_module="pam", message="Remote desktop sessions require the PAM module")
        device_id = str((device or {}).get("id") or "")
        fingerprint = request_fingerprint( asset_id=payload.asset_id, device_id=device_id, profile_id=str(profile.get("id") or ""), protocol=protocol, access_level=payload.access_level, reason=reason, )
        replay = find_idempotent_session(conn, username=username, session_kind="remote_desktop", request_id=payload.request_id, fingerprint=fingerprint)
        if replay:
            return { "session_id": replay["id"], "session_token": replay["replay_token"], "expires_at": replay["token_expires_at"], "protocol": replay.get("remote_desktop_protocol") or protocol, "connect": {"ws_url": f"/api/pam/remote-desktop-ws/{replay['replay_token']}"}, }
        if payload.access_level == "admin":
            if not payload.fixed_pin or not payload.mfa_code:
                raise HTTPException(status_code=403, detail="Privileged remote desktop access requires MFA")
            verified, message = _verify_mfa_totp(username, payload.fixed_pin, payload.mfa_code)
            if not verified:
                raise HTTPException(status_code=403, detail=message)
        login_username, _ = resolve_remote_desktop_credentials(conn, asset, profile, protocol, payload.access_level)
        session_id = build_session_id(protocol)
        ticket, ticket_hash, expires = build_session_ticket()
        target_host = _resolve_asset_host(asset, profile)
        now, target_name = utc_iso(), str(asset.get("hostname") or target_host)
        req_id = str(payload.request_id or "").strip()
        conn.execute(
            """INSERT INTO pam_sessions ( id, tenant_id, asset_id, device_id, requester_username, access_level, session_kind, login_username, connect_method, target_ip, target_port, target_hostname, status, session_token, token_expires_at, token_consumed, remote_desktop_protocol, remote_desktop_profile_id, remote_desktop_ticket_hash, remote_desktop_requester_id, client_request_id, client_request_fingerprint, client_request_token, remote_desktop_recording_closed, recording_status, storage_status, created_at, updated_at ) VALUES ( ?, ?, ?, ?, ?, ?, 'remote_desktop', ?, 'web', ?, ?, ?, 'pending', NULL, ?, 0, ?, ?, ?, ?, ?, ?, ?, FALSE, 'not_started', 'LEGACY', ?, ? )""",
            ( session_id, tenant_id_for_write(user=user), payload.asset_id, device_id, username, payload.access_level, login_username, target_host, int(profile["port"]), target_name, expires.isoformat(), protocol, str(profile["id"]), ticket_hash, requester_id, req_id, fingerprint, encrypt_request_token(ticket) if req_id else "", now, now, ),
        )
        try:
            log_audit_event(
                event_type="pam.remote_desktop_session.created", category="access",
                severity="warning" if payload.access_level == "admin" else "info", status="open",
                summary=f"PAM {protocol.upper()} session requested for {target_name}",
                actor_id=requester_id, actor_username=username, actor_role=str(user.get("role") or ""),
                target_type="asset", target_id=payload.asset_id, target_name=target_name, device_id=device_id or None,
                details={"session_id": session_id, "protocol": protocol, "profile_id": str(profile["id"]), "access_level": payload.access_level, "reason": reason},
                conn=conn,
            )
        except Exception as exc:
            conn.rollback()
            raise HTTPException(
                status_code=503,
                detail={"code": "PAM_AUDIT_UNAVAILABLE", "message": "Audit service unavailable; remote desktop session rejected"},
            ) from exc
        conn.commit()
        return { "session_id": session_id, "session_token": ticket, "expires_at": expires.isoformat(), "protocol": protocol, "connect": {"ws_url": f"/api/pam/remote-desktop-ws/{ticket}"}, }
@router.post("/pam/remote-desktop-sessions")
def post_remote_desktop_session(payload: RemoteDesktopSessionInput, user=require_permission("asset", "view")):
    return create_remote_desktop_session(payload, user)
def _same_origin(websocket: WebSocket) -> bool:
    origin = str(websocket.headers.get("origin") or "").strip()
    if not origin:
        return False
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        return False
    request_host = str(websocket.headers.get("x-forwarded-host") or websocket.headers.get("host") or "").split(",", 1)[0].strip().lower()
    forwarded_proto = str(websocket.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    expected_scheme = forwarded_proto if forwarded_proto in {"http", "https"} else ("https" if websocket.url.scheme == "wss" else "http")
    if parsed.netloc.lower() == request_host and parsed.scheme == expected_scheme:
        return True
    configured = [item.strip().rstrip("/").lower() for item in os.getenv("CORS_ORIGINS", "").split(",") if item.strip()]
    return origin.rstrip("/").lower() in configured and "*" not in configured
def _user_for_ticket(conn, requester_id: str) -> dict:
    row = conn.execute( "SELECT id, username, role, role_profile, tenant_id, scope_mode, status FROM users WHERE id = ?", (requester_id,), ).fetchone()
    if not row or str(row["status"] or "").strip().lower() != "active":
        raise HTTPException(status_code=404, detail="Remote desktop ticket is invalid")
    return { "id": str(row["id"]), "user_id": str(row["id"]), "username": str(row["username"] or ""), "role": str(row["role"] or ""), "role_profile": str(row["role_profile"] or ""), "tenant_id": str(row["tenant_id"] or ""), "scope_mode": str(row["scope_mode"] or "legacy"), }
def _claim_ticket(ticket: str, lease_owner: str) -> dict:
    digest = ticket_digest(ticket)
    with _db(rollback_on_error=True) as conn:
        row = conn.execute( "SELECT * FROM pam_sessions WHERE session_kind = 'remote_desktop' AND remote_desktop_ticket_hash = ? FOR UPDATE", (digest,), ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Remote desktop ticket is invalid")
        session = dict(row)
        try:
            expires = datetime.fromisoformat(str(session.get("token_expires_at") or "").replace("Z", "+00:00"))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Remote desktop ticket is invalid") from exc
        if int(session.get("token_consumed") or 0) != 0 or expires <= _now() or session.get("status") != "pending":
            raise HTTPException(status_code=409, detail="Remote desktop ticket was consumed or expired")
        user = _user_for_ticket(conn, str(session.get("remote_desktop_requester_id") or ""))
        asset = load_asset(conn, str(session.get("asset_id") or ""))
        try:
            enforce_asset_scope(user, asset, "view")
        except HTTPException as exc:
            raise HTTPException(status_code=404, detail="Remote desktop ticket is invalid") from exc
        profile = conn.execute( "SELECT * FROM asset_remote_desktop_profiles WHERE id = ? AND asset_id = ? AND protocol = ? FOR UPDATE", (str(session.get("remote_desktop_profile_id") or ""), str(session.get("asset_id") or ""), str(session.get("remote_desktop_protocol") or "")), ).fetchone()
        if not profile or not bool(profile["enabled"]):
            raise HTTPException(status_code=409, detail="Remote desktop profile is disabled")
        profile = dict(profile)
        protocol, access_level = str(session.get("remote_desktop_protocol") or ""), str(session.get("access_level") or "normal")
        from api.pam import _check_live_session_entitlement
        entitled, _lic_status, _ent_reason = _check_live_session_entitlement(("pam",), protocol=protocol or "rdp", write=True)
        if not entitled:
            conn.execute(
                "UPDATE pam_sessions SET status = 'closed', closed_at = ?, close_reason = 'license_revoked', updated_at = ? WHERE id = ?",
                (utc_iso(), utc_iso(), session["id"]),
            )
            conn.commit()
            raise HTTPException(status_code=403, detail="Remote desktop license revoked")
        username, password = resolve_remote_desktop_credentials(conn, asset, profile, protocol, access_level)
        now = _now()
        updated = conn.execute(
            """UPDATE pam_sessions SET token_consumed = 1, status = 'connecting', remote_desktop_lease_owner = ?, remote_desktop_lease_until = ?, last_heartbeat_at = ?, updated_at = ? WHERE id = ? AND token_consumed = 0 AND status = 'pending' AND remote_desktop_ticket_hash = ? AND token_expires_at > ?""",
            (lease_owner, (now + timedelta(seconds=REMOTE_DESKTOP_LEASE_SECONDS)).isoformat(), now.isoformat(), now.isoformat(), session["id"], digest, now.isoformat()),
        )
        if getattr(updated, "rowcount", 0) != 1:
            raise HTTPException(status_code=409, detail="Remote desktop ticket was consumed or expired")
        conn.commit()
        return { "session": session, "asset": asset, "profile": profile, "user": user, "username": username, "password": password, "protocol": protocol, "access_level": access_level, "target_host": normalize_target_host(session.get("target_ip") or ""), "lease_owner": lease_owner, }
def _db_exec(sql: str, params: tuple = ()) -> None:
    with _db() as conn:
        conn.execute(sql, params)
        conn.commit()
def _persist_recording_path(session_id: str, path: str) -> None:
    _db_exec( "UPDATE pam_sessions SET recording_spool_path = ?, recording_status = 'recording', " "storage_status = 'PENDING', storage_error = '', updated_at = ? WHERE id = ? AND session_kind = 'remote_desktop'", (path, utc_iso(), session_id), )
def _store_guacamole_connection(session_id: str, lease_owner: str, connection: GuacamoleConnection) -> None:
    _db_exec( "UPDATE pam_sessions SET remote_desktop_guac_id = ?, updated_at = ? " "WHERE id = ? AND remote_desktop_lease_owner = ? AND status IN ('connecting', 'active')", (connection.connection_id, utc_iso(), session_id, lease_owner), )
def _mark_session_active(session_id: str, lease_owner: str) -> bool:
    now_iso = utc_iso()
    with _db() as conn:
        updated = conn.execute( "UPDATE pam_sessions SET status = 'active', connected_at = COALESCE(connected_at, ?), closed_at = NULL, " "close_reason = '', duration_seconds = 0, last_heartbeat_at = ?, updated_at = ? " "WHERE id = ? AND remote_desktop_lease_owner = ? AND status = 'connecting'", (now_iso, now_iso, now_iso, session_id, lease_owner), )
        conn.commit()
        return getattr(updated, "rowcount", 0) == 1
def _heartbeat_and_check(session_id: str, lease_owner: str, refresh: bool) -> bool:
    with _db() as conn:
        row = conn.execute("SELECT status, remote_desktop_lease_owner FROM pam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row or row["remote_desktop_lease_owner"] != lease_owner or row["status"] not in {"connecting", "active"}:
            return False
        if refresh:
            now = _now()
            conn.execute( "UPDATE pam_sessions SET remote_desktop_lease_until = ?, last_heartbeat_at = ?, updated_at = ? " "WHERE id = ? AND remote_desktop_lease_owner = ? AND status IN ('connecting', 'active')", ((now + timedelta(seconds=REMOTE_DESKTOP_LEASE_SECONDS)).isoformat(), now.isoformat(), now.isoformat(), session_id, lease_owner), )
            conn.commit()
        return True
def _finalize_session_state( session_id: str, lease_owner: str, *, reason: str, connected: bool, recording_path: str, recording_ready: bool ) -> None:
    now = _now()
    now_iso = now.isoformat()
    with _db() as conn:
        row = conn.execute("SELECT status, connected_at, close_reason FROM pam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            return
        duration = 0
        if row["connected_at"]:
            try:
                duration = max(0, int((now - datetime.fromisoformat(str(row["connected_at"]).replace("Z", "+00:00"))).total_seconds()))
            except (TypeError, ValueError):
                duration = 0
        status = str(row["status"] or "")
        if status not in {"closed", "error"}:
            status = "closed" if connected else "error"
        close_reason = str(row["close_reason"] or "") or reason[:120]
        if recording_path:
            extra_sql = "" if recording_ready else ", storage_updated_at = ?"
            params: list[Any] = [status, now_iso, close_reason, duration, recording_path]
            if not recording_ready:
                params.append(now_iso)
            params.extend([now_iso, session_id, lease_owner])
            conn.execute( f"UPDATE pam_sessions SET status = ?, closed_at = ?, close_reason = ?, duration_seconds = ?, " f"remote_desktop_recording_closed = TRUE, recording_spool_path = ?, recording_status = 'captured', " f"storage_status = 'PENDING', storage_error = ''{extra_sql}, remote_desktop_lease_until = NULL, updated_at = ? " f"WHERE id = ? AND remote_desktop_lease_owner = ?", tuple(params), )
        else:
            conn.execute( "UPDATE pam_sessions SET status = ?, closed_at = ?, close_reason = ?, duration_seconds = ?, " "remote_desktop_recording_closed = TRUE, recording_status = 'not_started', " "remote_desktop_lease_until = NULL, updated_at = ? WHERE id = ? AND remote_desktop_lease_owner = ?", (status, now_iso, close_reason, duration, now_iso, session_id, lease_owner), )
        conn.commit()
def _recording_file_ready(path: str) -> bool:
    try:
        target = Path(path)
        return not target.is_symlink() and target.is_file() and target.stat().st_size > 0
    except OSError:
        return False
async def _wait_for_recording_close(path: str, timeout_seconds: float = 5.0) -> bool:
    deadline, last, stable_checks = time.monotonic() + timeout_seconds, None, 0
    while time.monotonic() < deadline:
        try:
            stat = await asyncio.to_thread(Path(path).stat)
            current = (int(stat.st_size), int(stat.st_mtime_ns))
            if stat.st_size > 0 and current == last:
                stable_checks += 1
                if stable_checks >= 2:
                    return True
            else:
                stable_checks = 0
            last = current
        except OSError:
            last, stable_checks = None, 0
        await asyncio.sleep(0.4)
    return False
async def _finalize_recording_if_ready(session_id: str, spool_path: str) -> None:
    if not spool_path or not await _wait_for_recording_close(spool_path):
        return
    from services.pam_recording_storage import finalize_pam_recording
    await asyncio.to_thread(finalize_pam_recording, session_id, spool_path, content_type=REMOTE_RECORDING_CONTENT_TYPE)
def _parse_instruction_name(value: str) -> set[str]:
    names: set[str] = set()
    cursor, n = 0, len(value)
    while cursor < n:
        elements: list[str] = []
        while cursor < n:
            sep = value.find(".", cursor)
            if sep < 0 or not value[cursor:sep].isdigit():
                return names
            length = int(value[cursor:sep])
            cursor = sep + 1
            end = cursor + length
            if end >= n:
                return names
            elements.append(value[cursor:end])
            delim = value[end]
            cursor = end + 1
            if delim == ";":
                if elements:
                    names.add(elements[0])
                break
            if delim != ",":
                return names
    return names
def _record_instruction_diagnostics(counts: dict[str, int], value: str) -> None:
    for name in _parse_instruction_name(value):
        label = "internal" if not name else (name if name in _DIAGNOSTIC_GUACAMOLE_INSTRUCTIONS else "other")
        counts[label] = counts.get(label, 0) + 1
def _is_interactive_session_instruction(instruction_names: set[str]) -> bool:
    return bool({"ready", "sync"} & instruction_names)
def _supports_guacamole_subprotocol(header_value: str | None) -> bool:
    return "guacamole" in {p.strip() for p in str(header_value or "").split(",") if p.strip()}
async def _send_client_error(websocket: WebSocket, status: int, message: str) -> None:
    try:
        await websocket.send_json({"type": "error", "status": status, "message": message})
    except Exception:
        pass
async def _proxy_tunnel(websocket: WebSocket, claimed: dict, lease_owner: str) -> None:
    session, profile, protocol = claimed["session"], claimed["profile"], claimed["protocol"]
    session_id = str(session["id"])
    username, password = str(claimed["username"] or ""), str(claimed["password"] or "")
    target_host, target_port = str(claimed["target_host"]), int(session.get("target_port") or 0)
    if not 1 <= target_port <= 65535:
        raise HTTPException(status_code=409, detail="Remote desktop session target snapshot is invalid")
    spool_path, connection, upstream = "", None, None
    ready_event = asyncio.Event()
    client_task = server_task = None
    relay_started, close_reason, error = False, "client_disconnect", None
    client_counts: dict[str, int] = {}
    server_counts: dict[str, int] = {}
    client_frames = server_frames = 0
    try:
        spool_path, guac_recording_dir = _new_remote_recording_location(session_id)
        parameters = build_connection_parameters( protocol=protocol, hostname=target_host, port=target_port, username=username, password=password, profile=profile, guac_recording_dir=guac_recording_dir, recording_name=session_id, )
        if protocol == "rdp":
            logger.info("Remote desktop session %s: RDP certificate fingerprint pin %s", session_id, "configured" if parameters.get("cert-fingerprints") else "not configured")
        connection = await create_connection(session_id=session_id, protocol=protocol, parameters=parameters)
        await asyncio.to_thread(_persist_recording_path, session_id, spool_path)
        await asyncio.to_thread(_store_guacamole_connection, session_id, lease_owner, connection)
        try:
            upstream = await _connect_guacamole_tunnel(connection)
        except Exception as exc:
            raise GuacamoleServiceError("GUACAMOLE_TUNNEL_FAILED") from exc
        if not _supports_guacamole_subprotocol(websocket.headers.get("sec-websocket-protocol")):
            raise RuntimeError("REMOTE_DESKTOP_SUBPROTOCOL_REQUIRED")
        await websocket.accept(subprotocol="guacamole")
        relay_started, opened_at, last_refresh, last_license_check, session_active = True, time.monotonic(), 0.0, time.monotonic(), False
        async def client_to_guacamole() -> None:
            nonlocal client_frames
            while True:
                incoming = await websocket.receive()
                if incoming.get("type") == "websocket.disconnect":
                    return
                data = incoming.get("text") if incoming.get("text") is not None else incoming.get("bytes")
                if data is None:
                    continue
                if len(data) > MAX_WS_FRAME_BYTES:
                    raise RuntimeError("REMOTE_DESKTOP_FRAME_TOO_LARGE")
                client_frames += 1
                if isinstance(data, str):
                    _record_instruction_diagnostics(client_counts, data)
                await upstream.send(data)
        async def guacamole_to_client() -> None:
            nonlocal session_active, server_frames
            async for message in upstream:
                server_frames += 1
                diag: str | None = message if isinstance(message, str) else None
                if diag is None and isinstance(message, bytes):
                    try:
                        diag = message.decode("utf-8")
                    except UnicodeDecodeError:
                        pass
                if diag is not None:
                    names = _parse_instruction_name(diag)
                    _record_instruction_diagnostics(server_counts, diag)
                    if _is_interactive_session_instruction(names) and not session_active:
                        session_active = await asyncio.to_thread(_mark_session_active, session_id, lease_owner)
                        ready_event.set()
                await (websocket.send_text(message) if isinstance(message, str) else websocket.send_bytes(message))
        client_task = asyncio.create_task(client_to_guacamole(), name=f"rdp-client-{session_id}")
        server_task = asyncio.create_task(guacamole_to_client(), name=f"rdp-guac-{session_id}")
        deadline = opened_at + REMOTE_DESKTOP_MAX_SECONDS
        while True:
            if client_task.done() or server_task.done():
                for completed in (client_task, server_task):
                    if completed.done() and not completed.cancelled():
                        try:
                            completed.result()
                        except WebSocketDisconnect:
                            pass
                        except Exception as exc:
                            error = exc
                close_reason = "upstream_closed" if server_task.done() else "client_disconnect"
                break
            current = time.monotonic()
            if current >= deadline:
                close_reason = "maximum_duration"
                break
            if current - last_license_check >= LICENSE_RECHECK_INTERVAL_SECONDS:
                from api.pam import _check_live_session_entitlement, _safe_close_ws
                allowed, _st, lic_reason = await asyncio.to_thread(
                    _check_live_session_entitlement,
                    ("pam",),
                    protocol=protocol,
                    write=True,
                )
                if not allowed:
                    close_reason = "license_revoked"
                    logger.warning("Remote desktop session %s revoked (%s); disconnecting", session_id, lic_reason)
                    await _send_client_error(websocket, 4403, "Remote desktop license revoked; session disconnected")
                    await _safe_close_ws(websocket, code=4403, reason="license_revoked")
                    break
                last_license_check = current
            if current - last_refresh >= REMOTE_DESKTOP_LEASE_REFRESH_SECONDS:
                if not await asyncio.to_thread(_heartbeat_and_check, session_id, lease_owner, True):
                    close_reason = "session_revoked"
                    break
                last_refresh = current
            await asyncio.sleep(min(REMOTE_DESKTOP_STATUS_POLL_SECONDS, LICENSE_RECHECK_INTERVAL_SECONDS))
        if not ready_event.is_set() and error is None and close_reason not in {"license_revoked", "session_revoked"}:
            try:
                await asyncio.wait_for(ready_event.wait(), timeout=20)
            except asyncio.TimeoutError:
                error, close_reason = RuntimeError("REMOTE_DESKTOP_CONNECT_TIMEOUT"), "connect_timeout"
    except Exception as exc:
        error = exc
        close_reason = exc.code.lower() if isinstance(exc, GuacamoleServiceError) else "remote_desktop_error"
    finally:
        for task in (client_task, server_task):
            if task and not task.done():
                task.cancel()
        for task in (client_task, server_task):
            if task:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        if upstream is not None:
            try:
                await upstream.close(code=1000, reason="session closed")
            except Exception:
                pass
        if connection is not None:
            await release_authorization(connection)
        recording_ready = await _wait_for_recording_close(spool_path) if (spool_path and relay_started) else False
        await asyncio.to_thread( _finalize_session_state, session_id, lease_owner, reason=close_reason if error is None else "connection_error", connected=ready_event.is_set(), recording_path=spool_path if relay_started else "", recording_ready=recording_ready, )
        if recording_ready:
            await _finalize_recording_if_ready(session_id, spool_path)
        if error is not None and relay_started:
            safe_msg = ( "Remote desktop gateway could not establish the session" if isinstance(error, GuacamoleServiceError) else _ERROR_MESSAGES.get(str(error), "Remote desktop connection failed") )
            await _send_client_error(websocket, 519, safe_msg)
            try:
                await websocket.close(code=1011, reason=safe_msg)
            except Exception:
                pass
        if relay_started and (error is not None or not ready_event.is_set()):
            logger.warning( "Remote desktop session %s tunnel handshake diagnostics: client_frames=%s client_opcodes=%s server_frames=%s server_opcodes=%s ready=%s", session_id, client_frames, sorted(client_counts.items()), server_frames, sorted(server_counts.items()), ready_event.is_set(), )
        password = username = ""
        try:
            await asyncio.to_thread(_audit_remote_desktop_closed, session_id, close_reason, error)
        except Exception:
            logger.warning("Remote desktop close audit write failed for session %s", session_id)
def _guacamole_origin(websocket_url: str) -> str:
    parsed = urlsplit(websocket_url)
    return f"{'https' if parsed.scheme == 'wss' else 'http'}://{parsed.netloc}"
async def _connect_guacamole_tunnel(connection: GuacamoleConnection):
    return await websockets.connect( connection.websocket_url, subprotocols=["guacamole"], origin=_guacamole_origin(connection.websocket_url), proxy=None, open_timeout=10, close_timeout=3, max_size=MAX_WS_FRAME_BYTES, ping_interval=20, ping_timeout=20, )
def _audit_remote_desktop_closed(session_id: str, reason: str, error: Exception | None) -> None:
    with _db() as conn:
        row = conn.execute( "SELECT asset_id, device_id, target_hostname, requester_username, access_level, remote_desktop_protocol " "FROM pam_sessions WHERE id = ?", (session_id,), ).fetchone()
        if not row:
            return
        protocol = str(row["remote_desktop_protocol"] or "")
        log_audit_event(
            event_type="pam.remote_desktop_session.closed" if error is None else "pam.remote_desktop_session.failed",
            category="access",
            severity="warning" if error is not None or reason in {"admin_kill", "session_revoked"} else "info",
            status="closed" if error is None else "error",
            summary=f"PAM {protocol.upper()} session {'closed' if error is None else 'failed'} for session {session_id}",
            actor_username=str(row["requester_username"] or ""), target_type="asset",
            target_id=str(row["asset_id"] or ""), target_name=str(row["target_hostname"] or ""),
            device_id=str(row["device_id"] or "") or None,
            details={ "session_id": session_id, "protocol": protocol, "access_level": str(row["access_level"] or "normal"), "close_reason": reason, "error_code": getattr(error, "code", "REMOTE_DESKTOP_ERROR") if error else "", },
            conn=conn,
        )
        conn.commit()
@ws_router.websocket("/pam/remote-desktop-ws/{ticket}")
async def remote_desktop_websocket(websocket: WebSocket, ticket: str):
    try:
        enforce_license_for_websocket("/api/pam/remote-desktop-ws/{ticket}")
    except HTTPException as exc:
        code = str(exc.detail.get("code") or "LICENSE_DENIED") if isinstance(exc.detail, dict) else str(exc.detail or "LICENSE_DENIED")
        reason = code.encode("utf-8")[:120].decode("utf-8", errors="ignore")
        await websocket.close(code=4403 if exc.status_code == 403 else 1011, reason=reason)
        return
    from core.app_bootstrap import register_active_websocket, unregister_active_websocket
    register_active_websocket(websocket, ("pam",), asyncio.get_running_loop())
    try:
        if not _same_origin(websocket) or not valid_ticket_format(ticket):
            await websocket.close(code=1008, reason="Invalid remote desktop session")
            return
        lease_owner = secrets.token_urlsafe(18)
        try:
            claimed = await asyncio.to_thread(_claim_ticket, ticket, lease_owner)
        except HTTPException:
            await websocket.close(code=1008, reason="Remote desktop ticket is invalid or expired")
            return
        try:
            await _proxy_tunnel(websocket, claimed, lease_owner)
        finally:
            with _db() as conn:
                conn.execute( "UPDATE pam_sessions SET remote_desktop_lease_until = NULL, updated_at = ? " "WHERE id = ? AND remote_desktop_lease_owner = ?", (utc_iso(), claimed["session"]["id"], lease_owner), )
                conn.commit()
    finally:
        unregister_active_websocket(websocket)
__all__ = [ "RemoteDesktopProfileInput", "RemoteDesktopSessionInput", "create_remote_desktop_session", "get_batch_remote_desktop_profiles", "get_remote_desktop_profiles", "post_remote_desktop_session", "put_remote_desktop_profile", "remote_desktop_websocket", "router", "ws_router", ]
