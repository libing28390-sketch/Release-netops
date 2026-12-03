"""Server-owned PAM endpoint lookup, projection, and retry idempotency helpers."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from core.crypto import decrypt_credential, encrypt_credential
from core.rbac import is_global_administrator
from services.connection_profile import resolve_ssh_port
from services.rack_scope_service import allowed_resource_scope
from core.tenant_policy import TENANT_ISOLATION_ENABLED


MAX_ACCESS_ENDPOINT_ASSETS = 200


def _admin_mfa_ready(conn, username: str) -> bool:
    row = conn.execute(
        "SELECT fixed_pin, mfa_enabled, mfa_secret FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    if not row:
        return False
    user_row = dict(row)
    return bool(
        str(user_row.get("fixed_pin") or "").strip()
        and int(user_row.get("mfa_enabled") or 0) == 1
        and str(user_row.get("mfa_secret") or "").strip()
    )


def normalize_target_host(value: object, *, allow_empty: bool = False) -> str:
    """Validate a server-configured address without accepting a URL or path."""
    host = str(value or "").strip()
    if not host and allow_empty:
        return ""
    if not host or len(host) > 253 or any(char in host for char in "/?#@\r\n\t"):
        raise HTTPException(status_code=422, detail="Target host must be a host name or IP address")
    try:
        import ipaddress

        address = ipaddress.ip_address(host)
        if getattr(address, "ipv4_mapped", None) is not None:
            address = address.ipv4_mapped
        if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
            raise HTTPException(status_code=422, detail="Target host is outside the permitted target range")
        return host
    except ValueError:
        import re

        labels = host.rstrip(".").split(".")
        if not labels or any(
            not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in labels
        ):
            raise HTTPException(status_code=422, detail="Target host must be a host name or IP address")
        if host.rstrip(".").lower() == "localhost" or host.rstrip(".").lower().endswith(".localhost"):
            raise HTTPException(status_code=422, detail="Loopback host names are not permitted")
    return host


def resolve_allowed_target_ip(value: object) -> str:
    """Resolve a managed target once and reject DNS answers outside target ranges."""
    host = normalize_target_host(value)
    try:
        import ipaddress

        return str(ipaddress.ip_address(host))
    except ValueError:
        pass

    import socket

    try:
        answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(status_code=422, detail="Target host could not be resolved") from exc
    addresses = list(dict.fromkeys(str(answer[4][0]) for answer in answers if answer and answer[4]))
    if not addresses:
        raise HTTPException(status_code=422, detail="Target host has no usable address")
    resolved: list[str] = []
    for address in addresses:
        try:
            resolved.append(normalize_target_host(address))
        except HTTPException as exc:
            raise HTTPException(
                status_code=422,
                detail="Target host resolves to a prohibited address",
            ) from exc
    return resolved[0]


def _target_host(asset: dict, device: dict | None = None) -> str:
    return str((device or {}).get("ip_address") or asset.get("management_ip") or "").strip()


def _access_scope_allows(
    user: dict,
    scope,
    *,
    tenant_id: str,
    site_id: str,
    device_group_id: str,
) -> bool:
    target_tenant = str(tenant_id or "").strip()
    user_tenant = str(user.get("tenant_id") or "").strip()
    system_admin = user.get("role") == "Administrator" and user.get("role_profile") == "System Administrator"
    global_admin = is_global_administrator(user)

    if TENANT_ISOLATION_ENABLED and target_tenant:
        if not user_tenant and not global_admin:
            return False
        if user_tenant and user_tenant != target_tenant and not system_admin:
            return False
    if scope.tenant_id and target_tenant and str(scope.tenant_id) != target_tenant:
        return False

    has_object_scope = scope.site_ids is not None or scope.device_group_ids is not None
    if not has_object_scope:
        return True
    normalized_site = str(site_id or "").strip()
    normalized_group = str(device_group_id or "").strip()
    site_match = scope.site_ids is not None and normalized_site in scope.site_ids
    group_match = scope.device_group_ids is not None and normalized_group in scope.device_group_ids
    return bool(site_match or group_match)


def _has_ssh_credentials(
    device: dict,
    asset: dict,
    access_level: str,
    resolved_device_credentials: dict | None = None,
) -> bool:
    from api.pam import _resolve_session_creds

    try:
        credentials = _resolve_session_creds(
            device, asset, access_level,
            resolved_device_credentials=resolved_device_credentials,
        )
    except HTTPException:
        return False
    # PAM's WebSocket bridge requires both values and disables agent/key
    # fallback, so a username-only legacy row is not a usable endpoint.
    return bool(str(credentials.get("username") or "").strip() and credentials.get("password"))


def _has_remote_desktop_credentials(
    conn,
    asset: dict,
    profile: dict,
    protocol: str,
    level: str,
    *,
    device: dict | None = None,
    resolved_device_credentials: dict | None = None,
    credential_map: dict[str, dict] | None = None,
) -> bool:
    from services.pam_remote_desktop import resolve_remote_desktop_credentials

    try:
        username, password = resolve_remote_desktop_credentials(
            conn, asset, profile, protocol, level,
            device=device,
            resolved_device_credentials=resolved_device_credentials,
            credential_map=credential_map,
        )
    except HTTPException:
        return False
    return bool(password and (protocol != "rdp" or username))


def list_access_endpoints(conn, user: dict, asset_ids: list[str]) -> list[dict]:
    """List enabled configured endpoints in the caller's visible asset scope."""
    requested = list(dict.fromkeys(str(value or "").strip() for value in asset_ids if str(value or "").strip()))
    if len(requested) > MAX_ACCESS_ENDPOINT_ASSETS:
        raise HTTPException(status_code=422, detail="At most 200 assets may be requested")
    if not requested:
        return []

    asset_rows = conn.execute(
        """SELECT pa.*, s.tenant_id AS site_tenant_id
               FROM physical_assets pa
               LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ANY(?)
              ORDER BY pa.id""",
        (requested,),
    ).fetchall()
    assets = {str(row["id"]): dict(row) for row in asset_rows}
    if not assets:
        return []
    visible_ids = list(assets)

    devices_by_asset: dict[str, dict] = {}
    device_rows = conn.execute(
        """SELECT * FROM devices WHERE asset_id = ANY(?) ORDER BY asset_id, id""",
        (visible_ids,),
    ).fetchall()
    for row in device_rows:
        devices_by_asset.setdefault(str(row["asset_id"]), dict(row))

    from core.rbac import ROLE_HIERARCHY

    asset_scope = allowed_resource_scope(conn, user, "asset", "view")
    pam_scope = allowed_resource_scope(conn, user, "pam", "view")

    visible_assets: dict[str, dict] = {}
    visible_devices: dict[str, dict] = {}
    create_allowed: dict[str, bool] = {}
    role = str(user.get("role") or "")
    session_role_allowed = ROLE_HIERARCHY.get(role, 0) >= ROLE_HIERARCHY["Operator"]
    for asset_id, asset in assets.items():
        device = devices_by_asset.get(asset_id) or {}
        site_id = str(asset.get("site_id") or device.get("site_id") or device.get("site") or "").strip()
        device_group_id = str(device.get("device_group_id") or "").strip()
        asset_tenant = str(asset.get("site_tenant_id") or asset.get("tenant_id") or "").strip()
        device_tenant = str(device.get("tenant_id") or "").strip()
        asset_visible = _access_scope_allows(
            user,
            asset_scope,
            tenant_id=asset_tenant or device_tenant,
            site_id=site_id,
            device_group_id=device_group_id,
        )
        pam_visible = _access_scope_allows(
            user,
            pam_scope,
            tenant_id=device_tenant or asset_tenant,
            site_id=site_id,
            device_group_id=device_group_id,
        )
        if not asset_visible:
            continue
        visible_assets[asset_id] = asset
        if device:
            visible_devices[asset_id] = device
        create_allowed[asset_id] = bool(session_role_allowed and pam_visible)

    assets = visible_assets
    devices_by_asset = visible_devices
    if not assets:
        return []
    visible_ids = list(assets)

    ssh_rows = conn.execute(
        """SELECT * FROM asset_ssh_access_profiles
             WHERE asset_id = ANY(?)
             ORDER BY asset_id, port, profile_name, id""",
        (visible_ids,),
    ).fetchall()
    web_rows = conn.execute(
        """SELECT * FROM asset_web_access_profiles
             WHERE asset_id = ANY(?)
             ORDER BY asset_id, profile_name, scheme, port, path, id""",
        (visible_ids,),
    ).fetchall()
    remote_rows = conn.execute(
        """SELECT * FROM asset_remote_desktop_profiles
             WHERE asset_id = ANY(?)
             ORDER BY asset_id, protocol, profile_name, port, id""",
        (visible_ids,),
    ).fetchall()

    # All credential references used by the requested assets/profiles are
    # loaded once. The credential resolver below receives the preloaded device,
    # asset and credential rows, so profile count does not multiply DB queries.
    credential_ids: set[str] = set()
    for item in [*assets.values(), *devices_by_asset.values()]:
        for field in ("credential_id", "admin_credential_id"):
            reference = str(item.get(field) or "").strip()
            if reference:
                credential_ids.add(reference)
    for row in remote_rows:
        profile = dict(row)
        for field in ("normal_credential_id", "admin_credential_id"):
            reference = str(profile.get(field) or "").strip()
            if reference:
                credential_ids.add(reference)

    credential_map: dict[str, dict] = {}
    credential_reference_counts: dict[str, int] = {}
    if credential_ids:
        credential_id_list = sorted(credential_ids)
        credential_rows = conn.execute(
            "SELECT * FROM credentials WHERE id = ANY(?)",
            (credential_id_list,),
        ).fetchall()
        credential_map = {str(row["id"]): dict(row) for row in credential_rows}
        reference_rows = conn.execute(
            """SELECT credential_id, COUNT(*) AS reference_count
                 FROM (
                      SELECT id AS device_id, credential_id FROM devices
                       WHERE credential_id = ANY(?)
                      UNION
                      SELECT id AS device_id, admin_credential_id AS credential_id FROM devices
                       WHERE admin_credential_id = ANY(?)
                 ) AS device_credential_refs
                GROUP BY credential_id""",
            (credential_id_list, credential_id_list),
        ).fetchall()
        credential_reference_counts = {
            str(row["credential_id"]): int(row["reference_count"] or 0)
            for row in reference_rows
        }

    vault_credentials: dict[str, dict | None] = {}
    vault_paths = {
        str(device.get("vault_path") or "").strip()
        for device in devices_by_asset.values()
        if str(device.get("credential_source") or "local").strip().lower() == "vault"
        and str(device.get("vault_path") or "").strip()
    }
    if vault_paths:
        from services.vault_service import read_credentials, vault_available

        if vault_available():
            for vault_path in sorted(vault_paths):
                vault_credentials[vault_path] = read_credentials(vault_path)

    from services.vault_service import resolve_device_credentials

    resolved_device_credentials: dict[str, dict] = {}
    for asset_id, device in devices_by_asset.items():
        # PAM uses the SSH roles only; suppressing the unrelated SNMP binding
        # prevents the resolver from issuing an extra per-device credential read.
        pam_device = {**device, "snmp_credential_id": ""}
        resolved_device_credentials[asset_id] = resolve_device_credentials(
            pam_device,
            conn=conn,
            asset_data=assets[asset_id],
            credential_map=credential_map,
            credential_reference_counts=credential_reference_counts,
            vault_credentials=vault_credentials,
        )

    ssh_credentials_by_asset: dict[str, tuple[bool, bool]] = {}
    for asset_id, device in devices_by_asset.items():
        asset = assets[asset_id]
        resolved = resolved_device_credentials.get(asset_id)
        ssh_credentials_by_asset[asset_id] = (
            _has_ssh_credentials(device, asset, "normal", resolved),
            _has_ssh_credentials(device, asset, "admin", resolved),
        )

    remote_credentials_cache: dict[tuple[str, str, str, str], bool] = {}

    def remote_credential_allowed(asset_id: str, profile: dict, protocol: str, level: str) -> bool:
        asset = assets[asset_id]
        device = devices_by_asset.get(asset_id) or {}
        explicit_ref = str(profile.get(f"{level}_credential_id") or "").strip()
        inherited_ref = str(asset.get(f"{level}_credential_id") or "").strip()
        if not inherited_ref and level == "normal":
            inherited_ref = str(asset.get("credential_id") or "").strip()
        credential_ref = explicit_ref or inherited_ref
        if credential_ref:
            cache_key = ("credential", credential_ref, protocol, level)
        else:
            cache_key = ("device", str(device.get("id") or asset_id), protocol, level)
        if cache_key not in remote_credentials_cache:
            remote_credentials_cache[cache_key] = _has_remote_desktop_credentials(
                conn,
                asset,
                profile,
                protocol,
                level,
                device=device,
                resolved_device_credentials=resolved_device_credentials.get(asset_id),
                credential_map=credential_map,
            )
        return remote_credentials_cache[cache_key]

    mfa_ready = _admin_mfa_ready(conn, str(user.get("username") or ""))
    output: list[dict] = []

    def add_endpoint(
        *, asset_id: str, endpoint_id: str, profile_id: str, name: str,
        protocol: str, host: str, port: int, path: str, source_type: str,
        access_mode: str, normal_credentials: bool, privileged_credentials: bool,
        enabled: bool = True,
    ) -> None:
        authorized = create_allowed.get(asset_id, False)
        try:
            normalize_target_host(host)
            target_is_valid = True
        except HTTPException:
            target_is_valid = False
        output.append({
            "id": endpoint_id,
            "profile_id": profile_id,
            "asset_id": asset_id,
            "name": name,
            "protocol": protocol,
            "host": host,
            "port": int(port or 0),
            "path": path or "",
            "source_type": source_type,
            "access_mode": access_mode,
            "normal_allowed": bool(enabled and authorized and target_is_valid and normal_credentials),
            "privileged_allowed": bool(enabled and authorized and target_is_valid and privileged_credentials and mfa_ready and protocol not in {"http", "https", "web"}),
            "enabled": bool(enabled),
        })

    for asset_id, asset in assets.items():
        device = devices_by_asset.get(asset_id) or {}
        host = _target_host(asset, device)
        method = str(device.get("connection_method") or "ssh").strip().lower()
        if device and method in {"", "ssh"} and host:
            try:
                port = int(resolve_ssh_port(device))
            except (TypeError, ValueError):
                port = 22
            add_endpoint(
                asset_id=asset_id,
                endpoint_id=f"primary-ssh:{asset_id}",
                profile_id="",
                name="Primary SSH",
                protocol="ssh",
                host=host,
                port=port,
                path="",
                source_type="legacy_ssh",
                access_mode="pam_terminal",
            normal_credentials=ssh_credentials_by_asset.get(asset_id, (False, False))[0],
            privileged_credentials=ssh_credentials_by_asset.get(asset_id, (False, False))[1],
            )

    for row in ssh_rows:
        profile = dict(row)
        asset_id = str(profile.get("asset_id") or "")
        if asset_id not in assets:
            continue
        asset = assets[asset_id]
        device = devices_by_asset.get(asset_id) or {}
        host = str(profile.get("target_host") or "").strip() or _target_host(asset, device)
        add_endpoint(
            asset_id=asset_id,
            endpoint_id=str(profile["id"]),
            profile_id=str(profile["id"]),
            name=str(profile.get("profile_name") or "SSH"),
            protocol="ssh",
            host=host,
            port=int(profile.get("port") or 22),
            path="",
            source_type="ssh_profile",
            access_mode="pam_terminal",
            normal_credentials=ssh_credentials_by_asset.get(asset_id, (False, False))[0],
            privileged_credentials=ssh_credentials_by_asset.get(asset_id, (False, False))[1],
            enabled=bool(profile.get("enabled")),
        )

    for row in web_rows:
        profile = dict(row)
        asset_id = str(profile.get("asset_id") or "")
        if asset_id not in assets:
            continue
        asset = assets[asset_id]
        target_host = str(profile.get("target_host") or "").strip() or str(asset.get("management_ip") or "").strip()
        add_endpoint(
            asset_id=asset_id,
            endpoint_id=str(profile["id"]),
            profile_id=str(profile["id"]),
            name=str(profile.get("profile_name") or "Web management"),
            protocol=str(profile.get("scheme") or "https").lower(),
            host=target_host,
            port=int(profile.get("port") or 443),
            path=str(profile.get("path") or "/"),
            source_type="web_profile",
            access_mode="pam_web_agent",
            # Web Agent launches a controlled browser and permits operator
            # login without storing a profile credential. Privileged Web is
            # deliberately disabled until that route supports MFA step-up.
            normal_credentials=True,
            privileged_credentials=False,
            enabled=bool(profile.get("enabled")),
        )

    for row in remote_rows:
        profile = dict(row)
        asset_id = str(profile.get("asset_id") or "")
        if asset_id not in assets:
            continue
        asset = assets[asset_id]
        protocol = str(profile.get("protocol") or "").lower()
        target_host = str(profile.get("target_host") or "").strip() or str(asset.get("management_ip") or "").strip()
        add_endpoint(
            asset_id=asset_id,
            endpoint_id=str(profile["id"]),
            profile_id=str(profile["id"]),
            name=str(profile.get("profile_name") or protocol.upper()),
            protocol=protocol,
            host=target_host,
            port=int(profile.get("port") or (3389 if protocol == "rdp" else 5900)),
            path="",
            source_type="remote_desktop_profile",
            access_mode="pam_guacamole",
            normal_credentials=remote_credential_allowed(asset_id, profile, protocol, "normal"),
            privileged_credentials=remote_credential_allowed(asset_id, profile, protocol, "admin"),
            enabled=bool(profile.get("enabled")),
        )

    return output


def request_fingerprint(*, asset_id: str, device_id: str, profile_id: str, protocol: str, access_level: str, reason: str) -> str:
    canonical = json.dumps(
        {
            "asset_id": str(asset_id or ""),
            "device_id": str(device_id or ""),
            "profile_id": str(profile_id or ""),
            "protocol": str(protocol or ""),
            "access_level": str(access_level or "normal"),
            "reason": str(reason or "").strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_idempotent_session(conn, *, username: str, session_kind: str, request_id: str, fingerprint: str) -> dict | None:
    key = str(request_id or "").strip()
    if not key:
        return None
    if len(key) > 160:
        raise HTTPException(status_code=422, detail="request_id is too long")
    # Serialize identical attempts before lookup/insertion. The unique index
    # remains the final invariant; the transaction lock makes concurrent retries
    # return the first request's token instead of a uniqueness error.
    lock_identity = f"{username}\x1f{session_kind}\x1f{key}"
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(?, 0))",
        (lock_identity,),
    )
    row = conn.execute(
        """SELECT id, asset_id, access_level, session_kind, status, request_id,
                  session_token, client_request_token, client_request_fingerprint,
                  token_expires_at, token_consumed, target_ip, target_port,
                  remote_desktop_protocol
             FROM pam_sessions
            WHERE requester_username = ? AND session_kind = ? AND client_request_id = ?
            FOR UPDATE""",
        (username, session_kind, key),
    ).fetchone()
    if not row:
        return None
    session = dict(row)
    if not hmac.compare_digest(str(session.get("client_request_fingerprint") or ""), fingerprint):
        raise HTTPException(status_code=409, detail="request_id was already used for another PAM request")
    if int(session.get("token_consumed") or 0) != 0:
        raise HTTPException(status_code=409, detail="This PAM request token was already consumed")
    try:
        expires_at = datetime.fromisoformat(str(session.get("token_expires_at") or "").replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="This PAM request token is no longer available") from exc
    if expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="This PAM request token expired")
    encrypted = str(session.get("client_request_token") or "")
    token = decrypt_credential(encrypted) if encrypted else str(session.get("session_token") or "")
    if not token:
        raise HTTPException(status_code=409, detail="This PAM request token is no longer available")
    session["replay_token"] = token
    return session


def encrypt_request_token(token: str) -> str:
    return encrypt_credential(str(token or "")) if token else ""


__all__ = [
    "MAX_ACCESS_ENDPOINT_ASSETS",
    "encrypt_request_token",
    "find_idempotent_session",
    "list_access_endpoints",
    "normalize_target_host",
    "resolve_allowed_target_ip",
    "request_fingerprint",
]
