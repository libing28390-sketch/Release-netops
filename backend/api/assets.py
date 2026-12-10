"""
assets.py - Physical Asset Management (PAM) API
Provides CRUD for servers and network devices with physical/location metadata.
When asset_type='network_device', a linked record in the `devices` table is
auto-created / synced / cascade-deleted so that the asset registry serves as
the single source of truth (Plan-A).
"""

import json
import os
import uuid
import logging
import threading
import time
import ipaddress
from pathlib import Path
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from database import get_db_connection
from core.crypto import encrypt_credential, decrypt_credential
from core.rbac import enforce_resource_scope, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write
from core.context import request_id_var
from drivers.ssh_compat import (
    build_paramiko_compatibility_kwargs,
    build_ssh_error_guidance,
    build_system_ssh_open_cmd,
    get_ssh_error_code,
    normalize_ssh_algorithm_profile,
)
from services import tag_service
from services import rack_scope_service
from services.vault_service import credential_is_shared, resolve_collector_credentials
from services.config_vendor_platform_service import canonical_vendor
from services.site_identity_service import (
    ReservedSystemSiteError,
    is_reserved_system_site,
    resolve_canonical_site_id,
)
from services.pam_web_service import replace_asset_web_profiles
from services.audit_service import log_audit_event
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from core.read_cache import invalidate_read_cache
from schemas.schemas import StackMemberCreate, StackMemberUpdate
from schemas.web import WebAccessProfileInput
from services.pam_access_endpoints import normalize_target_host

import ping3
import socket
from scrapli import Scrapli

logger = logging.getLogger(__name__)

# Asset inventory is a CMDB surface.  Keep reads available to authenticated
# viewers, while write/external-action routes below declare their stronger
# role requirements explicitly.  This also prevents newly added asset routes
# from accidentally becoming anonymous endpoints.
router = APIRouter(dependencies=[require_role("Viewer")])

_ASSET_IDENTITY_FIELDS = ('hostname', 'asset_tag', 'management_ip')
_ASSET_IMMUTABLE_AFTER_CREATE_FIELDS = (
    'asset_type', 'asset_tag', 'vendor', 'model', 'hostname', 'management_ip', 'u_height',
)
_ASSET_IDENTITY_LABELS = {
    'hostname': '主机名',
    'asset_tag': '资产编号',
    'serial_number': '序列号',
    'management_ip': '管理IP',
}
_ASSET_RACK_SYNC_FIELDS = frozenset({
    'hostname', 'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
    'rack_height_u', 'rack_placement_status', 'rack_placement_source',
    'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'u_height',
    'planned_start_u', 'serial_number', 'vendor', 'model', 'power_watts',
    'device_role', 'asset_origin',
})
_ASSET_DEVICE_TYPE_FIELDS = frozenset({'vendor', 'model', 'power_watts', 'device_role', 'u_height'})
_ASSET_DEVICE_SYNC_FIELDS = frozenset({
    'asset_type', 'hostname', 'management_ip', 'serial_number', 'model', 'device_role', 'site_id', 'lifecycle_status',
    'vendor', 'platform', 'connection_method', 'ssh_algorithm_profile', 'snmp_port',
    'snmp_collection_enabled',
    'snmp_credential_id', 'auth_model', 'device_category', 'function', 'zone',
    'power_watts', 'management_port', 'snmp_community', 'username', 'normal_username',
    'admin_username', 'password', 'normal_password', 'admin_password', 'enable_password',
    'credential_id', 'admin_credential_id',
})
_ASSET_MONITORING_SYNC_FIELDS = frozenset({
    'asset_type', 'hostname', 'management_ip', 'status', 'lifecycle_status', 'vendor',
    'platform', 'connection_method', 'management_port', 'snmp_port',
    'snmp_credential_id', 'snmp_community', 'snmp_collection_enabled', 'credential_id', 'admin_credential_id',
})

# The inventory tables contain operational, credential-governance and
# migration-only columns that are not part of the public asset contract.  Keep
# the compatibility SQL joins for now, but make the response projection
# explicit so a future schema column cannot silently become an API field.
_PUBLIC_ASSET_FIELDS = frozenset({
    'id', 'asset_type', 'asset_tag', 'serial_number', 'serial_number_source', 'vendor', 'model',
    'hostname', 'site_id', 'site_name', 'site_code',
    'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
    'rack_height_u', 'rack_placement_status', 'rack_placement_source',
    'rack_dimension_status', 'rack_location_note', 'rack_model_key',
    'u_height', 'planned_start_u', 'management_ip', 'business_ip',
    'device_role', 'vlan', 'uplink_switch', 'uplink_port', 'status',
    'online_status', 'lifecycle_status', 'onboarding_status', 'asset_origin', 'purchase_date',
    'warranty_expiry', 'department', 'notes', 'platform',
    'connection_method', 'username', 'normal_username', 'admin_username',
    'ssh_algorithm_profile',
    'password', 'normal_password', 'admin_password', 'enable_password',
    'snmp_community',
    'snmp_port', 'management_port', 'device_category', 'function', 'zone',
    'snmp_collection_enabled', 'snmp_optical_power_mode',
    'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode',
    'winrm_cert_fingerprint',
    'power_watts', 'device_id', 'is_managed', 'takeover_error',
    'credential_id', 'admin_credential_id', 'snmp_credential_id',
    'snmp_credential_name',
    'password_set', 'normal_password_set', 'admin_password_set',
    'enable_password_set', 'snmp_community_set', 'created_at', 'updated_at',
})

# Connectivity verification is an outbound network capability.  Keep the
# safety limits process-local for the current deployment, while making the
# defaults conservative enough that a single worker cannot be used as an
# unbounded scanner.  A shared rate limiter can be added later without
# changing the endpoint contract.
_CONNECTIVITY_MAX_CONCURRENT = max(
    1, min(int(os.environ.get('ASSET_VERIFY_MAX_CONCURRENCY', '4')), 32)
)
_CONNECTIVITY_TIMEOUT_SECONDS = max(
    0.2, min(float(os.environ.get('ASSET_VERIFY_TIMEOUT_SECONDS', '1')), 5.0)
)
_CONNECTIVITY_SSH_TIMEOUT_SECONDS = max(
    1.0, min(float(os.environ.get('ASSET_VERIFY_SSH_TIMEOUT_SECONDS', '5')), 10.0)
)
_CONNECTIVITY_RATE_LIMIT = max(
    1, min(int(os.environ.get('ASSET_VERIFY_RATE_LIMIT', '10')), 60)
)
_CONNECTIVITY_RATE_WINDOW_SECONDS = max(
    10.0, min(float(os.environ.get('ASSET_VERIFY_RATE_WINDOW_SECONDS', '60')), 600.0)
)
_CONNECTIVITY_SEMAPHORE = threading.BoundedSemaphore(_CONNECTIVITY_MAX_CONCURRENT)


def _import_model_probe_concurrency() -> int:
    """Review #28: concurrent ENTITY-MIB model walks during import.

    ``ASSET_IMPORT_MODEL_PROBE_CONCURRENCY`` (default 4, was a global 1). Each
    walk targets a different device, so a global single slot only made a
    200-device import take tens of minutes.
    """
    try:
        return max(1, min(16, int(os.environ.get("ASSET_IMPORT_MODEL_PROBE_CONCURRENCY", "4"))))
    except (TypeError, ValueError):
        return 4
_CONNECTIVITY_RATE_LOCK = threading.Lock()
_CONNECTIVITY_RATE_BUCKETS: dict[str, deque[float]] = {}

_ALLOWED_PRIVATE_NETWORKS = (
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('fc00::/7'),
)
_CLOUD_METADATA_NETWORKS = (
    ipaddress.ip_network('169.254.169.254/32'),  # AWS/Azure/GCP/OCI
    ipaddress.ip_network('100.100.100.200/32'),  # Alibaba Cloud
)


def _connectivity_http_error(code: str, message: str, *, status_code: int = 422) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={'code': code, 'message': message},
    )


def _validate_connectivity_target(value: object) -> str:
    """Validate an asset management IP before any outbound network call.

    Only literal IP addresses are accepted.  RFC1918/ULA addresses remain
    valid because they are normal data-centre management targets; link-local,
    loopback, multicast, unspecified, documentation/reserved, shared/CGNAT
    and cloud-metadata ranges are rejected.
    """

    raw = str(value or '').strip()
    try:
        address = ipaddress.ip_address(raw)
    except ValueError as exc:
        raise _connectivity_http_error(
            'CONNECTIVITY_TARGET_INVALID',
            '资产管理地址必须是有效的 IP 地址。',
        ) from exc

    mapped = getattr(address, 'ipv4_mapped', None)
    metadata_address = mapped or address
    if any(metadata_address in network for network in _CLOUD_METADATA_NETWORKS):
        raise _connectivity_http_error(
            'CONNECTIVITY_TARGET_NOT_ALLOWED',
            '云元数据地址不允许进行连通性验证。',
        )
    if (
        address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
    ):
        raise _connectivity_http_error(
            'CONNECTIVITY_TARGET_NOT_ALLOWED',
            '环回、链路本地、组播、未指定或保留地址不允许进行连通性验证。',
        )

    if address.is_private:
        if not any(address in network for network in _ALLOWED_PRIVATE_NETWORKS):
            raise _connectivity_http_error(
                'CONNECTIVITY_TARGET_NOT_ALLOWED',
                '该私有或共享地址段不在允许的机房管理地址范围内。',
            )
    elif not address.is_global:
        raise _connectivity_http_error(
            'CONNECTIVITY_TARGET_NOT_ALLOWED',
            '该地址段不允许进行连通性验证。',
        )
    return str(address)


def _validate_connectivity_port(value: object) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise _connectivity_http_error(
            'CONNECTIVITY_PORT_INVALID',
            'SSH 管理端口必须是 1 到 65535 之间的整数。',
        ) from exc
    if not 1 <= port <= 65535:
        raise _connectivity_http_error(
            'CONNECTIVITY_PORT_INVALID',
            'SSH 管理端口必须是 1 到 65535 之间的整数。',
        )
    return port


def _acquire_connectivity_slot(asset_id: str) -> None:
    if not _CONNECTIVITY_SEMAPHORE.acquire(blocking=False):
        raise _connectivity_http_error(
            'CONNECTIVITY_BUSY',
            '当前连通性验证请求过多，请稍后重试。',
            status_code=429,
        )
    now = time.monotonic()
    try:
        with _CONNECTIVITY_RATE_LOCK:
            bucket = _CONNECTIVITY_RATE_BUCKETS.setdefault(str(asset_id), deque())
            cutoff = now - _CONNECTIVITY_RATE_WINDOW_SECONDS
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= _CONNECTIVITY_RATE_LIMIT:
                raise _connectivity_http_error(
                    'CONNECTIVITY_RATE_LIMITED',
                    '该资产的连通性验证次数已达到限制，请稍后重试。',
                    status_code=429,
                )
            bucket.append(now)
    except Exception:
        _CONNECTIVITY_SEMAPHORE.release()
        raise


def _find_asset_identity_duplicates(
    conn,
    values: dict,
    exclude_asset_id: str = '',
    fields: tuple[str, ...] | None = None,
) -> list[dict]:
    """Find non-empty identity fields already used by another physical asset."""
    duplicates = []
    for field in (_ASSET_IDENTITY_FIELDS if fields is None else fields):
        value = str(values.get(field) or '').strip()
        if not value:
            continue
        query = (
            f"SELECT id, hostname FROM physical_assets "
            f"WHERE LOWER(TRIM({field})) = LOWER(TRIM(?)) "
            f"AND TRIM(COALESCE({field}, '')) <> ''"
        )
        params: list[str] = [value]
        if exclude_asset_id:
            query += ' AND id != ?'
            params.append(exclude_asset_id)
        existing = conn.execute(query, params).fetchone()
        if existing:
            duplicates.append({
                'field': field,
                'label': _ASSET_IDENTITY_LABELS[field],
                'value': value,
                'existing_id': existing['id'],
                'existing_hostname': existing['hostname'] or '',
            })
    return duplicates


def _asset_identity_key(value: object) -> str:
    """Match the normalization used by the asset identity unique indexes."""
    return str(value or '').strip().lower()


def _identity_duplicate_detail(duplicates: list[dict]) -> str:
    parts = [f"{item['label']}「{item['value']}」" for item in duplicates]
    return '资产唯一性校验失败：' + '、'.join(parts) + '已存在，请修改后再提交。'


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')


def _tenant_id_from_authenticated_user(user: dict) -> str:
    """Return the persisted organization label for a newly linked device."""
    return tenant_id_for_write(user=user)


def _management_port_for_storage(body) -> int:
    method = str(getattr(body, 'connection_method', '') or 'ssh').lower()
    if method in {'web', 'none'}:
        return 0
    value = getattr(body, 'management_port', None)
    if method == 'winrm':
        return int(getattr(body, 'winrm_port', None) or value or 5986)
    return int(value or (830 if method == 'netconf' else 22))


def _get_asset_web_profiles(conn, asset_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT id, asset_id, profile_name, scheme, target_host, port, path, enabled,
                  credential_mode, normal_username, normal_password,
                  admin_username, admin_password, credential_id, admin_credential_id,
                  created_at, updated_at
           FROM asset_web_access_profiles WHERE asset_id = ?
           ORDER BY enabled DESC, profile_name, scheme, port""",
        (asset_id,),
    ).fetchall()
    return [_sanitize_web_profile(dict(row)) for row in rows]


def _sanitize_web_profile(item: dict) -> dict:
    item['enabled'] = bool(item.get('enabled'))
    for field in ('normal_password', 'admin_password'):
        item[f'{field}_set'] = bool(item.get(field))
        item[field] = ''
    return item


def _sanitize_asset_item(item: dict) -> dict:
    """Return the explicit public asset projection without secret columns.

    Asset list/detail endpoints historically selected ``physical_assets.*``
    for convenience.  Keep the compatibility query during the migration
    window, but allow only the stable UI/CMDB fields below to leave the API
    boundary.  Encrypted/secret values become presence flags.
    """

    source = dict(item)
    for sensitive in ('password', 'normal_password', 'admin_password', 'enable_password'):
        if sensitive in source:
            source[f'{sensitive}_set'] = bool(source.get(sensitive))
    if 'snmp_community' in source or 'snmp_credential_id' in source:
        source['snmp_community_set'] = bool(source.get('snmp_community') or source.get('snmp_credential_id'))
    source['ssh_algorithm_profile'] = normalize_ssh_algorithm_profile(
        source.get('ssh_algorithm_profile')
    )
    if '_device_collection_policy' in source:
        from services.collection_plan_service import parse_collection_policy

        optical_power = parse_collection_policy(source['_device_collection_policy']).get('snmp_optical_power')
        source['snmp_optical_power_mode'] = (
            'on' if optical_power is True else 'off' if optical_power is False else 'auto'
        )

    # A Vault path and credential-governance internals are deliberately not
    # represented in this allowlist, even when they are present in a joined
    # row.  Do not echo empty placeholders that clients might persist.
    projected = {
        key: source[key]
        for key in _PUBLIC_ASSET_FIELDS
        if key in source
    }
    for key in ('password', 'normal_password', 'admin_password', 'enable_password', 'snmp_community'):
        if key in projected:
            projected[key] = ''

    item.clear()
    item.update(projected)
    return item


def _asset_placement_map(
    conn,
    asset_ids: list[str],
    user: object = None,
) -> dict[str, dict]:
    """Return canonical placement DTOs keyed by physical asset ID.

    ``physical_assets`` keeps a denormalized compatibility projection for the
    existing inventory UI. RackVision consumers must be able to distinguish
    that projection from the authoritative ``rack_devices`` row, so asset
    list/detail responses expose a nested ``placement`` object built from the
    canonical row. The query is batched to avoid one placement lookup per
    asset and applies both asset and rack visibility scopes before returning
    rack identity fields.
    """

    normalized_ids = sorted({str(asset_id).strip() for asset_id in asset_ids if str(asset_id).strip()})
    if not normalized_ids:
        return {}

    asset_placeholders = ','.join('?' for _ in normalized_ids)
    clauses = [f'rd.asset_id IN ({asset_placeholders})']
    params: list[str] = list(normalized_ids)

    if isinstance(user, dict):
        asset_scope = rack_scope_service.allowed_resource_scope(conn, user, 'asset', 'view')
        asset_predicates: list[str] = []
        asset_scope_params: list[str] = []
        if asset_scope.site_ids is not None and asset_scope.site_ids:
            site_placeholders = ','.join('?' for _ in asset_scope.site_ids)
            asset_predicates.append(f'pa.site_id IN ({site_placeholders})')
            asset_scope_params.extend(asset_scope.site_ids)
        if asset_scope.device_group_ids is not None and asset_scope.device_group_ids:
            group_placeholders = ','.join('?' for _ in asset_scope.device_group_ids)
            asset_predicates.append(
                f'''EXISTS (
                       SELECT 1 FROM devices placement_asset_scope_device
                        WHERE placement_asset_scope_device.asset_id = pa.id
                          AND placement_asset_scope_device.device_group_id IN ({group_placeholders})
                   )'''
            )
            asset_scope_params.extend(asset_scope.device_group_ids)
        if asset_scope.site_ids is not None or asset_scope.device_group_ids is not None:
            if not asset_predicates:
                return {}
            clauses.append('(' + ' OR '.join(asset_predicates) + ')')
            params.extend(asset_scope_params)
        if asset_scope.tenant_id:
            clauses.append(
                '''EXISTS (
                       SELECT 1 FROM sites placement_asset_scope_site
                        WHERE placement_asset_scope_site.id = pa.site_id
                          AND placement_asset_scope_site.tenant_id = ?
                   )'''
            )
            params.append(asset_scope.tenant_id)

        rack_scope = rack_scope_service.allowed_rack_scope(conn, user, 'view')
        rack_predicates: list[str] = []
        rack_scope_params: list[str] = []
        if rack_scope.site_ids is not None and rack_scope.site_ids:
            site_placeholders = ','.join('?' for _ in rack_scope.site_ids)
            rack_predicates.append(f'r.site_id IN ({site_placeholders})')
            rack_scope_params.extend(rack_scope.site_ids)
        if rack_scope.device_group_ids is not None and rack_scope.device_group_ids:
            group_placeholders = ','.join('?' for _ in rack_scope.device_group_ids)
            rack_predicates.append(
                f'''EXISTS (
                       SELECT 1 FROM rack_devices placement_rack_scope_placement
                       JOIN devices placement_rack_scope_device
                         ON placement_rack_scope_device.asset_id = placement_rack_scope_placement.asset_id
                        WHERE placement_rack_scope_placement.rack_id = r.id
                          AND placement_rack_scope_device.device_group_id IN ({group_placeholders})
                   )'''
            )
            rack_scope_params.extend(rack_scope.device_group_ids)
        if rack_scope.site_ids is not None or rack_scope.device_group_ids is not None:
            if not rack_predicates:
                return {}
            clauses.append('(' + ' OR '.join(rack_predicates) + ')')
            params.extend(rack_scope_params)
        if rack_scope.tenant_id:
            clauses.append(
                '''EXISTS (
                       SELECT 1 FROM sites placement_rack_scope_site
                        WHERE placement_rack_scope_site.id = r.site_id
                          AND placement_rack_scope_site.tenant_id = ?
                   )'''
            )
            params.append(rack_scope.tenant_id)

    rows = conn.execute(
        f'''SELECT rd.id AS placement_id, rd.asset_id, rd.rack_id,
                   r.rack_code, r.rack_name, r.name AS rack_display_name,
                   r.site_id AS rack_site_id,
                   r.location_id AS rack_location_id,
                   rl.name AS rack_location_name,
                   r.room AS rack_room,
                   r.row AS rack_row,
                   r.mount_form AS rack_mount_form,
                   r.ip_rating AS rack_ip_rating,
                   rs.site_code AS rack_site_code,
                   rs.site_name AS rack_site_name,
                   rd.device_type_id, rd.start_u, rd.position, rd.mount_kind,
                   rd.height_u, rd.placement_status, rd.placement_source,
                   rd.dimension_status, rd.location_note, rd.model_key,
                   rd.status, rd.serial_number, rd.updated_at
              FROM rack_devices rd
              JOIN physical_assets pa ON pa.id = rd.asset_id
              JOIN racks r ON r.id = rd.rack_id
              LEFT JOIN sites rs ON rs.id = r.site_id
              LEFT JOIN locations rl ON rl.id = r.location_id
             WHERE {' AND '.join(clauses)}
             ORDER BY rd.asset_id, rd.updated_at DESC, rd.id''',
        params,
    ).fetchall()

    placements: dict[str, dict] = {}
    for row in rows:
        source = dict(row)
        asset_id = str(source.get('asset_id') or '').strip()
        if not asset_id or asset_id in placements:
            # The canonical uniqueness index prevents this in clean data. A
            # legacy duplicate must not make the API return nondeterministic
            # placement data, so keep the newest row selected by the query.
            continue
        start_u = source.get('start_u')
        height_u = source.get('height_u')
        try:
            end_u = int(start_u) + int(height_u) - 1 if start_u is not None and height_u is not None else None
        except (TypeError, ValueError):
            end_u = None
        placements[asset_id] = {
            'id': source.get('placement_id'),
            'asset_id': asset_id,
            'rack_id': source.get('rack_id'),
            'rack_code': source.get('rack_code') or '',
            'rack_name': source.get('rack_display_name') or source.get('rack_name') or '',
            'rack_site_id': source.get('rack_site_id') or '',
            'rack_site_code': source.get('rack_site_code') or '',
            'rack_site_name': source.get('rack_site_name') or '',
            'rack_location_id': source.get('rack_location_id') or '',
            'rack_location_name': source.get('rack_location_name') or source.get('rack_room') or '',
            'rack_room': source.get('rack_room') or '',
            'rack_row': source.get('rack_row') or '',
            'rack_mount_form': source.get('rack_mount_form') or '',
            'rack_ip_rating': source.get('rack_ip_rating') or '',
            'device_type_id': source.get('device_type_id'),
            'start_u': start_u,
            'end_u': end_u,
            'height_u': height_u,
            'position': source.get('position') or 'unknown',
            'mount_kind': source.get('mount_kind') or 'unknown',
            'placement_status': source.get('placement_status') or 'unknown',
            'placement_source': source.get('placement_source') or 'legacy_rack_device',
            'dimension_status': source.get('dimension_status') or 'unknown',
            'location_note': source.get('location_note') or '',
            'model_key': source.get('model_key') or '',
            'status': source.get('status') or 'active',
            'serial_number': source.get('serial_number') or '',
        }
    return placements


_ASSET_AUDIT_FIELDS = frozenset({
    'id', 'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model',
    'hostname', 'site_id', 'rack_id', 'rack_position', 'rack_mount_kind',
    'rack_height_u', 'rack_placement_status', 'rack_placement_source',
    'rack_dimension_status', 'rack_location_note', 'rack_model_key',
    'u_height', 'planned_start_u', 'management_ip', 'business_ip',
    'device_role', 'status', 'lifecycle_status', 'asset_origin',
    'platform', 'connection_method', 'device_id', 'is_managed',
    'ssh_algorithm_profile',
    'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode',
    'winrm_cert_fingerprint',
    'credential_id', 'admin_credential_id', 'snmp_credential_id',
})


def _asset_audit_projection(value: object) -> dict:
    """Project an asset row for audit without persisting credential material."""

    if value is None:
        return {}
    source = dict(value) if hasattr(value, 'keys') else dict(value or {})
    return {
        key: source.get(key)
        for key in _ASSET_AUDIT_FIELDS
        if key in source
    }


def _audit_asset_event(
    conn,
    *,
    event_type: str,
    summary: str,
    user: object,
    asset_id: str | None = None,
    target_name: str | None = None,
    status: str = 'success',
    before: object = None,
    after: object = None,
    details: dict | None = None,
) -> None:
    """Write a redacted asset audit event in the caller's transaction."""

    actor = user if isinstance(user, dict) else {}
    request_id = request_id_var.get('-')
    log_audit_event(
        event_type=event_type,
        category='asset',
        severity='info' if status == 'success' else 'warning',
        status=status,
        summary=summary,
        actor_id=actor.get('user_id') or actor.get('id'),
        actor_username=actor.get('username'),
        actor_role=actor.get('role'),
        target_type='physical_asset',
        target_id=asset_id,
        target_name=target_name,
        request_id='' if request_id == '-' else request_id,
        before=_asset_audit_projection(before),
        after=_asset_audit_projection(after),
        details=details or {},
        conn=conn,
    )


def _asset_scope_clauses(
    conn,
    user,
    *,
    action: str = 'view',
    alias: str = 'pa',
) -> tuple[list[str], list[str]]:
    """Build one SQL visibility filter for physical assets.

    Physical asset site grants match the asset's site; device-group grants
    match through the associated ``devices`` row. A caller with both grants
    sees the union of those objects. Tenant scope is resolved through the
    linked site only while tenant isolation is enabled.
    Direct service-level tests intentionally omit the FastAPI dependency and
    therefore keep the legacy unfiltered behavior when ``user`` is not a
    resolved session dictionary.
    """

    if not isinstance(user, dict):
        return [], []

    scope = rack_scope_service.allowed_resource_scope(conn, user, 'asset', action)
    clauses: list[str] = []
    params: list[str] = []
    object_predicates: list[str] = []
    object_params: list[str] = []
    if scope.site_ids is not None and scope.site_ids:
        placeholders = ','.join('?' for _ in scope.site_ids)
        object_predicates.append(f'{alias}.site_id IN ({placeholders})')
        object_params.extend(scope.site_ids)
    if scope.device_group_ids is not None and scope.device_group_ids:
        placeholders = ','.join('?' for _ in scope.device_group_ids)
        object_predicates.append(
            f'''EXISTS (
                   SELECT 1 FROM devices asset_scope_device
                    WHERE asset_scope_device.asset_id = {alias}.id
                      AND asset_scope_device.device_group_id IN ({placeholders})
               )'''
        )
        object_params.extend(scope.device_group_ids)
    if scope.site_ids is not None or scope.device_group_ids is not None:
        if not object_predicates:
            return ['1 = 0'], []
        clauses.append('(' + ' OR '.join(object_predicates) + ')')
        params.extend(object_params)
    if scope.tenant_id:
        clauses.append(
            f'''EXISTS (
                   SELECT 1 FROM sites asset_scope_site
                    WHERE asset_scope_site.id = {alias}.site_id
                      AND asset_scope_site.tenant_id = ?
               )'''
        )
        params.append(scope.tenant_id)
    return clauses, params


def _enforce_asset_row_scope(user, row, action: str = 'view') -> None:
    if isinstance(user, dict):
        rack_scope_service.enforce_loaded_resource(user, dict(row), 'asset', action)


def _enforce_asset_site_scope(conn, user, site_id: str, action: str = 'create') -> None:
    """Check the target site's tenant/site grant before an asset write."""

    if not isinstance(user, dict):
        return
    requested = str(site_id or '').strip()
    if requested:
        rack_scope_service.enforce_site(
            conn,
            user,
            requested,
            action,
            resource_type='asset',
        )
        return

    # An asset without a site cannot be assigned to a tenant-scoped user.
    # Keep legacy unscoped service calls and tenant-less operators compatible,
    # while preventing a real session from creating an orphaned cross-scope
    # record that it could not subsequently read or manage.
    enforce_resource_scope(user, 'asset', action)
    if TENANT_ISOLATION_ENABLED and user.get('role') != 'Administrator' and str(user.get('tenant_id') or '').strip():
        raise HTTPException(
            status_code=422,
            detail={
                'code': 'ASSET_SITE_REQUIRED',
                'message': '租户范围内的资产必须绑定有效站点后才能保存。',
            },
        )


# ── helpers: devices ↔ physical_assets sync ──────────────────────────

def _platform_from_vendor(vendor: str, asset_type: str = 'network_device') -> str:
    """Map an asset vendor to the canonical persisted platform identity.

    H3C is persisted as the single public ``h3c_comware`` platform.  The
    concrete Comware release is selected by ``platform_profile_id``.
    """
    v = (vendor or '').lower()
    if 'cisco' in v:
        return 'cisco_iosxe'
    if 'huawei' in v:
        return 'huawei_vrp'
    if 'h3c' in v or 'comware' in v:
        return 'h3c_comware'
    if 'arista' in v:
        return 'arista_eos'
    if 'juniper' in v:
        return 'juniper_junos'
    if 'ruijie' in v or 'rgos' in v or '锐捷' in v:
        return 'ruijie_rgos'
    if 'zte' in v or 'zhongxing' in v or '中兴' in v:
        return 'zte_zxros'
    if 'raisecom' in v or '瑞斯康达' in v:
        return 'raisecom_ros'
    if 'maipu' in v or '迈普' in v:
        return 'maipu'
    if 'hillstone' in v or 'stoneos' in v or '山石' in v:
        return 'hillstone_stoneos'
    if 'dptech' in v or '迪普' in v:
        if 'fw' in v or 'firewall' in v or '防火墙' in v or asset_type == 'firewall':
            return 'dptech_conplat_fw'
        return 'dptech_conplat'
    if any(x in v for x in ['ubuntu', 'debian', 'centos', 'redhat', 'linux']):
        return 'linux'

    if asset_type == 'server':
        return 'linux'
    return 'cisco_iosxe'


_VENDOR_PLATFORM_RULES: tuple[tuple[str, set[str], str], ...] = (
    ('cisco', {'cisco', 'ios', 'iosxe', 'cisco_ios', 'cisco_iosxe', 'cisco_xe', 'cisco_nxos', 'nxos', 'nexus'}, 'cisco_ios'),
    ('huawei', {'huawei', 'huawei_vrp', 'huawei_vrpv8', 'huawei_yunshan', 'vrp', 'ce', 'ce_vrp', 'ne'}, 'huawei_vrp'),
    ('华为', {'huawei', 'huawei_vrp', 'huawei_vrpv8', 'huawei_yunshan', 'vrp', 'ce', 'ce_vrp', 'ne'}, 'huawei_vrp'),
    ('h3c', {'h3c_comware'}, 'h3c_comware'),
    ('comware', {'h3c_comware'}, 'h3c_comware'),
    ('arista', {'arista', 'arista_eos', 'eos'}, 'arista_eos'),
    ('juniper', {'juniper', 'juniper_junos', 'junos'}, 'juniper_junos'),
    ('ruijie', {'ruijie', 'ruijie_os', 'ruijie_rgos', 'rgos'}, 'ruijie_rgos'),
    ('zte', {'zte', 'zte_zxros', 'zxros'}, 'zte_zxros'),
    ('raisecom', {'raisecom', 'raisecom_ros', 'raisecom_ros5', 'raisecom_ros_5'}, 'raisecom_ros'),
    ('瑞斯康达', {'raisecom', 'raisecom_ros', 'raisecom_ros5', 'raisecom_ros_5'}, 'raisecom_ros'),
    ('maipu', {'maipu', 'maipu_network', 'maipu_mypower', 'mypower'}, 'maipu'),
    ('hillstone', {'hillstone_stoneos'}, 'hillstone_stoneos'),
    ('stoneos', {'hillstone_stoneos'}, 'hillstone_stoneos'),
    ('山石', {'hillstone_stoneos'}, 'hillstone_stoneos'),
    ('dptech', {'dptech', 'dptech_ios', 'dptech_conplat', 'dptech_conplat_fw', 'conplat'}, 'dptech_conplat'),
)

_SERVER_PLATFORMS = {
    'linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows', 'windows_server', 'esxi',
}


def _normalize_asset_platform(vendor: str, platform: str, asset_type: str = 'network_device') -> str:
    """Keep the persisted platform compatible with the selected asset vendor/type."""
    raw = str(platform or '').strip()
    normalized = raw.lower()
    normalized = {
        'huawei yunshan os': 'huawei_yunshan',
        'huawei_yunshan_os': 'huawei_yunshan',
        'yunshan': 'huawei_yunshan',
        'yunshanos': 'huawei_yunshan',
        'yunshan_os': 'huawei_yunshan',
        'yunshan os': 'huawei_yunshan',
        '华为云杉': 'huawei_yunshan',
        '华为 yunshan os（云杉）': 'huawei_yunshan',
        '华为 yunshan os (云杉)': 'huawei_yunshan',
        'h3c': 'h3c_comware',
        'comware': 'h3c_comware',
        'hillstone': 'hillstone_stoneos',
        'stoneos': 'hillstone_stoneos',
        'hillstone stoneos': 'hillstone_stoneos',
        '山石': 'hillstone_stoneos',
        '山石 stoneos': 'hillstone_stoneos',
    }.get(normalized, normalized)
    if asset_type == 'server':
        return raw if normalized in _SERVER_PLATFORMS else 'linux'

    vendor_normalized = str(vendor or '').strip().lower()
    for vendor_marker, allowed, default_platform in _VENDOR_PLATFORM_RULES:
        if vendor_marker in vendor_normalized:
            if normalized in allowed:
                if normalized == 'huawei_yunshan':
                    return normalized
                if default_platform == 'hillstone_stoneos':
                    return default_platform
                return raw
            if raw:
                logger.warning(
                    "Correcting incompatible asset platform vendor=%s platform=%s -> %s",
                    vendor,
                    raw,
                    default_platform,
                )
            return default_platform
    return raw or _platform_from_vendor(vendor, asset_type)


def _safe_encrypt(plaintext: str) -> str:
    """Encrypt credential, return empty string if encryption key is not configured."""
    if not plaintext:
        return plaintext
    try:
        return encrypt_credential(plaintext)
    except RuntimeError:
        logger.warning('CREDENTIAL_ENCRYPTION_KEY not configured, storing empty password')
        return ''


def _safe_encrypt_snmp_community(community: str) -> str:
    """Persist a community or fail visibly instead of silently dropping it."""
    if not community:
        return community
    try:
        return encrypt_credential(community)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=500,
            detail='SNMP Community 无法安全存储，请先配置 CREDENTIAL_ENCRYPTION_KEY。',
        ) from exc


def _validate_snmp_credential_row(row, *, requested: str) -> str:
    """Validate an SNMPv2/v3 vault profile without returning its secret."""
    credential_type = str(row['credential_type'] or '').strip().lower()
    if credential_type == 'snmpv2':
        stored_community = str(row['snmp_community'] or '')
        community = decrypt_credential(stored_community)
        if community is None:
            raise HTTPException(status_code=422, detail='SNMPv2 凭据无法解密，请检查加密密钥或重新保存凭据')
        if not str(community).strip():
            raise HTTPException(status_code=422, detail='SNMPv2 凭据未配置 Community')
        return credential_type
    if credential_type == 'snmpv3':
        username = str(row['username'] or '').strip()
        level = str(row['snmp_security_level'] or '').strip().lower()
        if level not in {'noauthnopriv', 'authnopriv', 'authpriv'} or not username:
            raise HTTPException(status_code=422, detail='SNMPv3 凭据缺少有效用户名或安全级别')
        if level != 'noauthnopriv' and not (decrypt_credential(row['snmp_auth_password']) or '').strip():
            raise HTTPException(status_code=422, detail='SNMPv3 凭据未配置认证密码')
        if level == 'authpriv' and not (decrypt_credential(row['snmp_priv_password']) or '').strip():
            raise HTTPException(status_code=422, detail='SNMPv3 凭据未配置加密密码')
        auth_algorithm = str(row['snmp_auth_protocol'] or 'SHA').strip().upper()
        if level != 'noauthnopriv' and auth_algorithm not in {
            'MD5', 'SHA', 'SHA-224', 'SHA-256', 'SHA-384', 'SHA-512',
        }:
            raise HTTPException(status_code=422, detail='SNMPv3 认证算法不受 LibreNMS 支持')
        privacy_algorithm = str(row['snmp_priv_protocol'] or 'AES').strip().upper()
        if level == 'authpriv' and privacy_algorithm not in {'AES', 'DES'}:
            raise HTTPException(status_code=422, detail='SNMPv3 加密算法不受 LibreNMS 添加设备 API 支持')
        return credential_type
    raise HTTPException(status_code=422, detail=f'SNMP凭据类型不受支持: {requested}')


def _resolve_snmp_credential_id(conn, value: str | None) -> str:
    """Validate and normalize an independent SNMPv2/v3 credential binding."""
    requested = str(value or '').strip()
    if not requested:
        return ''
    row = conn.execute(
        '''SELECT *
           FROM credentials WHERE id = ? OR credential_name = ?''',
        (requested, requested),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=422, detail=f'SNMP凭据不存在: {requested}')
    _validate_snmp_credential_row(row, requested=requested)
    return str(row['id'])


def _resolve_snmp_credential_binding(conn, body) -> str:
    """Resolve the import-friendly SNMP credential name/id into its id.

    ``snmp_credential_id`` is the established API field and already accepts
    either a credential id or its unique name.  ``snmp_credential_name`` is a
    compatibility alias for spreadsheet/import clients that expose a name as
    a separate column.  Keep the established field authoritative when both
    are supplied, so existing callers cannot be silently redirected by the
    alias.
    """
    if not getattr(body, 'snmp_community', None) and getattr(body, 'community', None):
        body.snmp_community = str(getattr(body, 'community') or '').strip()
    requested_id = str(getattr(body, 'snmp_credential_id', '') or '').strip()
    requested_name = str(getattr(body, 'snmp_credential_name', '') or '').strip()
    requested = requested_id or requested_name
    if not requested:
        body.snmp_credential_id = ''
        return ''
    row = conn.execute(
        '''SELECT *
           FROM credentials WHERE id = ? OR credential_name = ?''',
        (requested, requested),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=422, detail=f'SNMP凭据不存在: {requested}')
    credential_type = _validate_snmp_credential_row(row, requested=requested)
    body.snmp_credential_id = str(row['id'])
    if hasattr(body, 'snmp_credential_name'):
        body.snmp_credential_name = str(row['credential_name'] or '')
    if credential_type == 'snmpv2' and not getattr(body, 'snmp_community', None):
        body.snmp_community = decrypt_credential(row['snmp_community']) or str(row['snmp_community'] or '').strip()
    return credential_type


def _create_device_local_credential(
    conn,
    *,
    hostname: str,
    device_id: str,
    suffix: str = '',
    username: str = '',
    password: str = '',
    enable_password: str = '',
    snmp_community: str = '',
) -> str:
    """Create a device-local credential record for one account role.

    These records are deliberately marked ``unbound``: they are storage and
    display metadata for credentials entered on one device, not shared
    credential-center authorities.  The device/asset fields remain the source
    used for local connection and rotation workflows.
    """
    credential_id = f"cred-{uuid.uuid4().hex[:12]}"
    name_suffix = suffix.strip()
    credential_name = f"cred-{hostname or 'device'}-{device_id[:8]}{name_suffix}"
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        '''INSERT INTO credentials
           (id, credential_name, credential_type, username, account_role,
            encrypted_password, enable_password, snmp_community, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (
            credential_id,
            credential_name,
            'ssh_password',
            username or '',
            'unbound',
            _safe_encrypt(password) if password else '',
            _safe_encrypt(enable_password) if enable_password else '',
            _safe_encrypt_snmp_community(snmp_community) if snmp_community else '',
            now,
        ),
    )
    return credential_id


def _sync_device_type_power(conn, vendor: str, model: str, power_watts: int, device_role: str = 'switch', u_height: int = 1) -> None:
    """Sync power_watts and role to device_types table to ensure rack power calculation is accurate."""
    if not model:
        return
    v = (vendor or '').strip()
    m = model.strip()
    p = power_watts or 0
    row = conn.execute('SELECT id, u_height, power_watts FROM device_types WHERE model = ? AND vendor = ?', (m, v)).fetchone()
    if row:
        updates = []
        params = []
        if p > 0 and row['power_watts'] != p:
            updates.append("power_watts = ?")
            params.append(p)
        if u_height > 0 and row['u_height'] != u_height:
            updates.append("u_height = ?")
            params.append(u_height)
        if updates:
            updates.append("updated_at = ?")
            params.append(_utc_now())
            params.append(row['id'])
            conn.execute(f"UPDATE device_types SET {', '.join(updates)} WHERE id = ?", params)
    else:
        dt_id = str(uuid.uuid4())
        now = _utc_now()
        conn.execute(
            '''INSERT INTO device_types (id, model, vendor, u_height, device_role, is_full_depth, description, power_watts, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (dt_id, m, v, u_height or 1, device_role or 'switch', 1, 'Auto-created from asset onboarding', p, now, now)
        )


def _pre_resolve_credential(conn, body) -> None:
    existing_cred_id = getattr(body, 'credential_id', '') or ''
    if existing_cred_id:
        cred_row = conn.execute(
            'SELECT id, username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ? OR credential_name = ?',
            (existing_cred_id, existing_cred_id)
        ).fetchone()
        if not cred_row:
            raise HTTPException(status_code=422, detail=f'普通凭据不存在: {existing_cred_id}')
        body.credential_id = cred_row['id']
        from core.crypto import decrypt_credential
        c_dict = dict(cred_row)
        dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
        dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
        dec_snmp = decrypt_credential(c_dict.get('snmp_community')) or ''
        c_user = c_dict.get('username') or ''

        # An explicit binding wins over any stale/manual secret in the
        # request. The vault row is the canonical value for this role.
        body.username = c_user
        body.normal_username = c_user
        body.normal_password = dec_pwd
        body.enable_password = dec_enable
        # An explicitly entered Community is authoritative.  In particular,
        # ``public`` is a valid SNMPv2c value and must not be replaced by an
        # empty value from an SSH credential that has no SNMP secret.
        if not getattr(body, 'snmp_community', None):
            body.snmp_community = dec_snmp

    existing_admin_cred_id = getattr(body, 'admin_credential_id', '') or ''
    if existing_admin_cred_id:
        cred_row = conn.execute(
            'SELECT id, username, encrypted_password, enable_password FROM credentials WHERE id = ? OR credential_name = ?',
            (existing_admin_cred_id, existing_admin_cred_id)
        ).fetchone()
        if not cred_row:
            raise HTTPException(status_code=422, detail=f'特权凭据不存在: {existing_admin_cred_id}')
        body.admin_credential_id = cred_row['id']
        from core.crypto import decrypt_credential
        c_dict = dict(cred_row)
        dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
        dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
        c_user = c_dict.get('username') or ''

        body.admin_username = c_user
        body.admin_password = dec_pwd
        # A privileged credential owns the enable secret when both roles are
        # bound. This prevents the normal credential from winning by order.
        body.enable_password = dec_enable


def _asset_credential_input_changed(row, body) -> bool:
    """Whether an asset edit actually changes a credential binding or input."""
    for field in ('credential_id', 'admin_credential_id'):
        requested = getattr(body, field, None)
        if requested is not None and str(requested or '').strip() != str(row[field] or '').strip():
            return True

    for field in ('username', 'normal_username', 'admin_username'):
        requested = getattr(body, field, None)
        if requested is not None and str(requested or '') != str(row[field] or ''):
            return True

    # The editor intentionally submits blank secret fields to mean "keep the
    # stored value". Only a non-empty secret is an explicit credential edit.
    return any(
        bool(getattr(body, field, None))
        for field in (
            'password', 'normal_password', 'admin_password', 'enable_password',
            'snmp_community',
        )
    )


def _create_linked_device(conn, asset_id: str, body, user: dict) -> str:
    """Create a devices row linked to a physical_assets row."""
    device_id = str(uuid.uuid4())
    tenant_id = _tenant_id_from_authenticated_user(user)
    platform = _normalize_asset_platform(
        body.vendor,
        getattr(body, 'platform', ''),
        body.asset_type,
    )
    method = getattr(body, 'connection_method', '') or 'ssh'
    uname = getattr(body, 'username', '') or ''
    pwd = getattr(body, 'password', '') or ''
    community = getattr(body, 'snmp_community', '') or ''
    port = getattr(body, 'snmp_port', None) or 161
    mgmt_port = _management_port_for_storage(body)

    # PAM (dual-account) fields
    normal_user = getattr(body, 'normal_username', '') or ''
    normal_pwd  = getattr(body, 'normal_password', '') or ''
    admin_user  = getattr(body, 'admin_username', '')  or ''
    admin_pwd   = getattr(body, 'admin_password', '')  or ''
    enable_pwd  = getattr(body, 'enable_password', '') or ''
    auth_model  = getattr(body, 'auth_model', '') or 'single'

    # Auto-detect dual-account mode if PAM credentials are provided
    if auth_model == 'single' and (normal_user or admin_user or normal_pwd or admin_pwd):
        auth_model = 'dual'

    # If PAM is in use but legacy username/password are empty, fill them from
    # the admin side so existing code paths that still read username/password
    # (e.g. quick connectivity check) keep working.
    if auth_model == 'dual':
        if not uname and admin_user:
            uname = admin_user
        if not pwd and admin_pwd:
            pwd = admin_pwd

    # If credentials are provided during import, mark onboarding as verified
    # so the user doesn't have to manually verify each device before takeover.
    has_creds = bool((uname and pwd) or (admin_user and admin_pwd) or (normal_user and normal_pwd))

    existing_cred_id = getattr(body, 'credential_id', '') or ''
    existing_admin_cred_id = getattr(body, 'admin_credential_id', '') or ''
    is_bound = False
    is_admin_bound = False
    credential_id = ''
    admin_credential_id = ''

    if existing_cred_id:
        # Check if credential exists in DB (either by ID or by name)
        cred_row = conn.execute(
            'SELECT id, username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ? OR credential_name = ?',
            (existing_cred_id, existing_cred_id)
        ).fetchone()
        if cred_row:
            credential_id = cred_row['id']
            has_creds = True
            is_bound = True
            from core.crypto import decrypt_credential
            c_dict = dict(cred_row)
            dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
            dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
            dec_snmp = decrypt_credential(c_dict.get('snmp_community')) or ''
            c_user = c_dict.get('username') or ''

            # Sync back to local fields
            if not uname: uname = c_user
            if not normal_user: normal_user = c_user
            if not normal_pwd: normal_pwd = dec_pwd
            if not enable_pwd: enable_pwd = dec_enable
            # Preserve an explicit asset-local Community, including the very
            # common SNMPv2c value ``public``.
            if not community: community = dec_snmp

    if existing_admin_cred_id:
        # Check if admin credential exists in DB (either by ID or by name)
        cred_row = conn.execute(
            'SELECT id, username, encrypted_password, enable_password FROM credentials WHERE id = ? OR credential_name = ?',
            (existing_admin_cred_id, existing_admin_cred_id)
        ).fetchone()
        if cred_row:
            admin_credential_id = cred_row['id']
            has_creds = True
            is_admin_bound = True
            from core.crypto import decrypt_credential
            c_dict = dict(cred_row)
            dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
            dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
            c_user = c_dict.get('username') or ''

            # Sync back to local fields
            if not admin_user: admin_user = c_user
            if not admin_pwd: admin_pwd = dec_pwd
            if not enable_pwd: enable_pwd = dec_enable

    existing_snmp_cred_id = getattr(body, 'snmp_credential_id', '') or ''
    if existing_snmp_cred_id and not community:
        snmp_row = conn.execute(
            'SELECT id, credential_name, credential_type, snmp_community FROM credentials WHERE id = ? OR credential_name = ?',
            (existing_snmp_cred_id, existing_snmp_cred_id)
        ).fetchone()
        if snmp_row:
            from core.crypto import decrypt_credential
            dec_snmp = decrypt_credential(snmp_row['snmp_community']) or str(snmp_row['snmp_community'] or '').strip()
            if dec_snmp:
                community = dec_snmp

    onboarding = 'verified' if has_creds else 'pending_credentials'

    resolved_pwd = normal_pwd or pwd or admin_pwd or ''
    enc_pwd = _safe_encrypt(resolved_pwd) if resolved_pwd else ''
    enc_enable = _safe_encrypt(enable_pwd) if enable_pwd else ''
    enc_snmp = _safe_encrypt_snmp_community(community) if community else ''
    resolved_uname = normal_user or uname or admin_user or ''

    # Manual dual-account entry creates two separate device-local records so
    # the credential center can distinguish the normal and privileged account.
    # They remain ``unbound`` and therefore do not expose a shared vault secret.
    # A separately bound SNMPv2 credential supplies ``community`` for SNMP
    # polling, but must not create an SSH credential-center binding.
    has_legacy_login_credential = bool(uname or pwd or (community and not existing_snmp_cred_id))
    if not is_bound and (
        normal_user or normal_pwd
        or (auth_model != 'dual' and has_legacy_login_credential)
    ):
        credential_id = _create_device_local_credential(
            conn,
            hostname=body.hostname,
            device_id=device_id,
            username=normal_user or uname,
            password=normal_pwd or (pwd if auth_model != 'dual' else ''),
            enable_password=enable_pwd if auth_model != 'dual' else '',
            snmp_community=community,
        )
    if not is_admin_bound and auth_model == 'dual' and (admin_user or admin_pwd):
        admin_credential_id = _create_device_local_credential(
            conn,
            hostname=body.hostname,
            device_id=device_id,
            suffix='-admin',
            username=admin_user,
            password=admin_pwd,
            enable_password=enable_pwd,
        )

    conn.execute('''
        INSERT INTO devices (
            id, tenant_id, asset_id, hostname, ip_address, platform, status, compliance,
            username, password, sn, model, version, role, site, uptime,
            connection_method, vendor, snmp_community, snmp_port,
            normal_username, normal_password, admin_username, admin_password,
            enable_password, auth_model, device_category, function, zone, power_watts,
            onboarding_status, credential_id, admin_credential_id, management_port
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
    ''', (
        device_id, tenant_id, asset_id,
        body.hostname, body.management_ip,
        platform, 'pending', 'unknown',
        uname, '', # password column empty
        body.serial_number, body.model, '', body.device_role,
        body.site_id, '0d 0h', method, body.vendor,
        _safe_encrypt_snmp_community(community), port,
        normal_user, '', # normal_password column empty
        admin_user,  '', # admin_password column empty
        '', # enable_password column empty
        auth_model,
        getattr(body, 'device_category', '') or '',
        getattr(body, 'function', '') or '',
        getattr(body, 'zone', 'Unknown') or 'Unknown',
        getattr(body, 'power_watts', 0) or 0,
        onboarding,
        credential_id or '',
        admin_credential_id or '',
         mgmt_port
    ))
    conn.execute(
        'UPDATE devices SET ssh_algorithm_profile = ? WHERE id = ?',
        (normalize_ssh_algorithm_profile(getattr(body, 'ssh_algorithm_profile', None)), device_id),
    )
    # The physical asset is the canonical source for CMDB location. Keep the
    # normalized foreign-key-style field populated for device inventory and
    # topology consumers; ``site`` remains only as a legacy display field.
    conn.execute('UPDATE devices SET site_id = ? WHERE id = ?', (body.site_id, device_id))
    conn.execute('UPDATE devices SET snmp_credential_id = ? WHERE id = ?', (getattr(body, 'snmp_credential_id', '') or '', device_id))
    conn.execute(
        'UPDATE devices SET snmp_collection_enabled = ? WHERE id = ?',
        (bool(getattr(body, 'snmp_collection_enabled', True)), device_id),
    )
    optical_mode = getattr(body, 'snmp_optical_power_mode', 'on')
    if body.asset_type == 'network_device' and optical_mode in {'on', 'off'}:
        conn.execute(
            'UPDATE devices SET collection_policy_json = ? WHERE id = ?',
            (json.dumps({'snmp_optical_power': optical_mode == 'on'}), device_id),
        )
    conn.execute(
        '''UPDATE physical_assets
           SET credential_id = ?, admin_credential_id = ?, snmp_credential_id = ?,
               snmp_community = CASE WHEN snmp_community IS NULL OR snmp_community = '' THEN ? ELSE snmp_community END
           WHERE id = ?''',
        (credential_id or '', admin_credential_id or '', getattr(body, 'snmp_credential_id', '') or '', _safe_encrypt_snmp_community(community), asset_id),
    )
    # Asset create/import owns the surrounding transaction.  Do not let the
    # automatic status tag seed or commit release a row SAVEPOINT used by
    # detailed batch import.
    tag_service.sync_device_status_tag(conn, device_id, 'pending', commit=False)
    return device_id


def _resolve_asset_tag_ids(conn, body) -> list[str] | None:
    """Resolve interactive tag IDs and import-friendly stable tag codes."""
    raw_ids = list(getattr(body, 'tag_ids', None) or [])
    raw_codes = getattr(body, 'tag_codes', None) or ''
    tokens = raw_ids + [item.strip() for item in str(raw_codes).replace(';', ',').replace('，', ',').split(',') if item.strip()]
    if not tokens and getattr(body, 'tag_ids', None) is None and getattr(body, 'tag_codes', None) is None:
        return None
    resolved: list[str] = []
    for token in tokens:
        row = conn.execute('SELECT id FROM tag_definitions WHERE id = ? OR code = ?', (token, token.lower())).fetchone()
        if not row:
            raise HTTPException(status_code=422, detail=f'标签不存在或已停用: {token}')
        resolved.append(str(row['id']))
    return list(dict.fromkeys(resolved))


def _sync_asset_tags(conn, asset_id: str, tag_ids: list[str] | None) -> None:
    if tag_ids is None:
        return
    device_row = conn.execute('SELECT id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
    if not device_row:
        raise HTTPException(status_code=422, detail='资产尚未关联设备，无法绑定标签')
    try:
        tag_service.set_device_tags(
            conn,
            str(device_row['id']),
            tag_ids,
            created_by='asset-management',
            commit=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _sync_device_from_asset(
    conn,
    asset_id: str,
    body,
    changed_fields: set[str] | None = None,
) -> None:
    """Push basic-info changes from asset to its linked device row."""
    row = conn.execute(
        'SELECT id, credential_id, admin_credential_id, snmp_credential_id '
        'FROM devices WHERE asset_id = ?',
        (asset_id,),
    ).fetchone()
    if not row:
        return
    device_id = row['id']
    credential_id = row['credential_id']
    admin_credential_id = row['admin_credential_id']

    # Extract manual fields from body
    username = getattr(body, 'username', None)
    pwd = getattr(body, 'password', None)
    enable_pwd = getattr(body, 'enable_password', None)
    community = getattr(body, 'snmp_community', None)
    normal_username = getattr(body, 'normal_username', None)
    admin_username = getattr(body, 'admin_username', None)
    normal_pwd = getattr(body, 'normal_password', None)
    admin_pwd = getattr(body, 'admin_password', None)

    input_credential_id = getattr(body, 'credential_id', None)
    input_admin_credential_id = getattr(body, 'admin_credential_id', None)
    sync_primary_credentials = changed_fields is None or bool(changed_fields & {
        'credential_id', 'username', 'normal_username', 'password', 'normal_password',
        'enable_password', 'snmp_community',
    })
    sync_admin_credentials = changed_fields is None or bool(changed_fields & {
        'admin_credential_id', 'admin_username', 'admin_password', 'enable_password',
    })
    sync_snmp_credentials = changed_fields is None or bool(changed_fields & {
        'snmp_credential_id', 'snmp_community',
    })

    # If a new credential_id is passed, update binding
    if (
        sync_primary_credentials
        and input_credential_id is not None
        and str(input_credential_id or '').strip() != str(credential_id or '').strip()
    ):
        if input_credential_id:
            # Lookup credential in DB
            cred_row = conn.execute(
                'SELECT id, username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ? OR credential_name = ?',
                (input_credential_id, input_credential_id)
            ).fetchone()
            if cred_row:
                input_id = cred_row['id']
                if input_id != credential_id:
                    conn.execute('UPDATE devices SET credential_id = ? WHERE id = ?', (input_id, device_id))
                    conn.execute('UPDATE physical_assets SET credential_id = ? WHERE id = ?', (input_id, asset_id))
                    credential_id = input_id

                    # Decrypt and sync to local fields
                    from core.crypto import decrypt_credential
                    c_dict = dict(cred_row)
                    dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
                    dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
                    dec_snmp = decrypt_credential(c_dict.get('snmp_community')) or ''
                    c_user = c_dict.get('username') or ''

                    conn.execute('''
                        UPDATE devices
                        SET normal_username = ?, normal_password = ?,
                            enable_password = ?, snmp_community = ?
                        WHERE id = ?
                    ''', (c_user, _safe_encrypt(dec_pwd), _safe_encrypt(dec_enable), _safe_encrypt_snmp_community(dec_snmp), device_id))

                    conn.execute('''
                        UPDATE physical_assets
                        SET normal_username = ?, normal_password = ?,
                            enable_password = ?, snmp_community = ?
                        WHERE id = ?
                    ''', (c_user, _safe_encrypt(dec_pwd), _safe_encrypt(dec_enable), _safe_encrypt_snmp_community(dec_snmp), asset_id))
        else:
            # Clear binding
            if credential_id:
                conn.execute('UPDATE devices SET credential_id = NULL WHERE id = ?', (device_id,))
                conn.execute('UPDATE physical_assets SET credential_id = \'\' WHERE id = ?', (asset_id,))
                credential_id = None

    # If a new admin_credential_id is passed, update binding
    if (
        sync_admin_credentials
        and input_admin_credential_id is not None
        and str(input_admin_credential_id or '').strip() != str(admin_credential_id or '').strip()
    ):
        if input_admin_credential_id:
            # Lookup credential in DB
            cred_row = conn.execute(
                'SELECT id, username, encrypted_password, enable_password FROM credentials WHERE id = ? OR credential_name = ?',
                (input_admin_credential_id, input_admin_credential_id)
            ).fetchone()
            if cred_row:
                input_id = cred_row['id']
                if input_id != admin_credential_id:
                    conn.execute('UPDATE devices SET admin_credential_id = ? WHERE id = ?', (input_id, device_id))
                    conn.execute('UPDATE physical_assets SET admin_credential_id = ? WHERE id = ?', (input_id, asset_id))
                    admin_credential_id = input_id

                    # Decrypt and sync to local fields
                    from core.crypto import decrypt_credential
                    c_dict = dict(cred_row)
                    dec_pwd = decrypt_credential(c_dict.get('encrypted_password')) or ''
                    dec_enable = decrypt_credential(c_dict.get('enable_password')) or ''
                    c_user = c_dict.get('username') or ''

                    conn.execute('''
                        UPDATE devices
                        SET admin_username = ?, admin_password = ?, enable_password = ?
                        WHERE id = ?
                    ''', (c_user, _safe_encrypt(dec_pwd), _safe_encrypt(dec_enable), device_id))

                    conn.execute('''
                        UPDATE physical_assets
                        SET admin_username = ?, admin_password = ?, enable_password = ?
                        WHERE id = ?
                    ''', (c_user, _safe_encrypt(dec_pwd), _safe_encrypt(dec_enable), asset_id))
        else:
            # Clear binding
            if admin_credential_id:
                conn.execute('UPDATE devices SET admin_credential_id = NULL WHERE id = ?', (device_id,))
                conn.execute('UPDATE physical_assets SET admin_credential_id = \'\' WHERE id = ?', (asset_id,))
                admin_credential_id = None

    # If a new snmp_credential_id is passed, update binding
    input_snmp_credential_id = getattr(body, 'snmp_credential_id', None)
    if (
        sync_snmp_credentials
        and input_snmp_credential_id is not None
        and str(input_snmp_credential_id or '').strip() != str(row['snmp_credential_id'] or '').strip()
    ):
        if input_snmp_credential_id:
            cred_row = conn.execute(
                'SELECT id, credential_name, snmp_community FROM credentials WHERE id = ? OR credential_name = ?',
                (input_snmp_credential_id, input_snmp_credential_id),
            ).fetchone()
            if cred_row:
                input_id = cred_row['id']
                from core.crypto import decrypt_credential
                dec_snmp = decrypt_credential(cred_row['snmp_community']) or str(cred_row['snmp_community'] or '').strip()
                conn.execute('UPDATE devices SET snmp_credential_id = ?, snmp_community = ? WHERE id = ?',
                             (input_id, _safe_encrypt_snmp_community(dec_snmp), device_id))
                conn.execute('UPDATE physical_assets SET snmp_credential_id = ?, snmp_community = ? WHERE id = ?',
                             (input_id, _safe_encrypt_snmp_community(dec_snmp), asset_id))
        else:
            conn.execute('UPDATE devices SET snmp_credential_id = \'\' WHERE id = ?', (device_id,))
            conn.execute('UPDATE physical_assets SET snmp_credential_id = \'\' WHERE id = ?', (asset_id,))

    # Sync credential row if it's device-specific
    if sync_primary_credentials and credential_id:
        cred_row = conn.execute('SELECT credential_name, username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ?', (credential_id,)).fetchone()
        if cred_row:
            # Check if this credential is device-specific
            cred_name = cred_row['credential_name'] or ''
            is_device_specific = cred_name.startswith(f"cred-{body.hostname or ''}-") or cred_name.startswith(f"cred-device-")
            if is_device_specific:
                # A device-local credential referenced by credential_id belongs
                # to the normal-account slot.  Do not overwrite its username
                # with the generic/privileged device username (often ``admin``).
                stored_uname = normal_username if normal_username is not None else cred_row['username']
                local_password = normal_pwd if normal_pwd is not None else pwd
                stored_pwd = _safe_encrypt(local_password) if local_password is not None and local_password != '' else cred_row['encrypted_password']
                stored_enable = _safe_encrypt(enable_pwd) if enable_pwd is not None and enable_pwd != '' else cred_row['enable_password']
                stored_snmp = _safe_encrypt_snmp_community(community) if community is not None and community != '' else cred_row['snmp_community']
                conn.execute('''
                    UPDATE credentials
                    SET username = ?, encrypted_password = ?, enable_password = ?, snmp_community = ?
                    WHERE id = ?
                ''', (stored_uname, stored_pwd, stored_enable, stored_snmp, credential_id))
    elif sync_primary_credentials and not admin_credential_id:
        # Create credential_id if missing and we have local credentials
        if normal_username not in (None, '') or normal_pwd not in (None, '') or username not in (None, '') or (pwd is not None and pwd != '') or (enable_pwd is not None and enable_pwd != '') or (community is not None and community != ''):
            credential_id = _create_device_local_credential(
                conn,
                hostname=body.hostname or 'device',
                device_id=device_id,
                username=normal_username or username or '',
                password=normal_pwd or (pwd or ''),
                enable_password=enable_pwd or '',
                snmp_community=community or '',
            )

            conn.execute('UPDATE devices SET credential_id = ? WHERE id = ?', (credential_id, device_id))

    # A normal credential may already exist while the privileged account was
    # entered manually later.  Create the missing device-local admin record and
    # bind it to the admin slot instead of leaving the privileged password only
    # in the device columns.
    if sync_admin_credentials and not admin_credential_id and (
        admin_username not in (None, '') or admin_pwd not in (None, '')
    ):
        admin_credential_id = _create_device_local_credential(
            conn,
            hostname=body.hostname or 'device',
            device_id=device_id,
            suffix='-admin',
            username=admin_username or '',
            password=admin_pwd or '',
            enable_password=enable_pwd or '',
        )
        conn.execute('UPDATE devices SET admin_credential_id = ? WHERE id = ?', (admin_credential_id, device_id))
        conn.execute('UPDATE physical_assets SET admin_credential_id = ? WHERE id = ?', (admin_credential_id, asset_id))

    updates = {
        'hostname': body.hostname if changed_fields is None or 'hostname' in changed_fields else None,
        'ip_address': body.management_ip if changed_fields is None or 'management_ip' in changed_fields else None,
        'sn': body.serial_number if changed_fields is None or 'serial_number' in changed_fields else None,
        'model': body.model if changed_fields is None or 'model' in changed_fields else None,
        'role': body.device_role if changed_fields is None or 'device_role' in changed_fields else None,
        'site': body.site_id if changed_fields is None or 'site_id' in changed_fields else None,
        'site_id': body.site_id if changed_fields is None or 'site_id' in changed_fields else None,
        'vendor': body.vendor if changed_fields is None or 'vendor' in changed_fields else None,
        'platform': _normalize_asset_platform(
            getattr(body, 'vendor', None) or '',
            getattr(body, 'platform', None) or '',
            getattr(body, 'asset_type', None) or 'network_device',
        ) if getattr(body, 'platform', None) is not None and (changed_fields is None or 'platform' in changed_fields) else None,
        'connection_method': getattr(body, 'connection_method', None) if changed_fields is None or 'connection_method' in changed_fields else None,
        'ssh_algorithm_profile': (
            normalize_ssh_algorithm_profile(getattr(body, 'ssh_algorithm_profile'))
            if getattr(body, 'ssh_algorithm_profile', None) is not None and (changed_fields is None or 'ssh_algorithm_profile' in changed_fields)
            else None
        ),
        'snmp_port': getattr(body, 'snmp_port', None) if changed_fields is None or 'snmp_port' in changed_fields else None,
        'snmp_collection_enabled': (
            getattr(body, 'snmp_collection_enabled', None)
            if changed_fields is None or 'snmp_collection_enabled' in changed_fields
            else None
        ),
        'snmp_credential_id': getattr(body, 'snmp_credential_id', None) if changed_fields is None or 'snmp_credential_id' in changed_fields else None,
        'auth_model': getattr(body, 'auth_model', None) if changed_fields is None or 'auth_model' in changed_fields else None,
        'device_category': getattr(body, 'device_category', None) if changed_fields is None or 'device_category' in changed_fields else None,
        'function': getattr(body, 'function', None) if changed_fields is None or 'function' in changed_fields else None,
        'zone': getattr(body, 'zone', None) if changed_fields is None or 'zone' in changed_fields else None,
        'power_watts': getattr(body, 'power_watts', None) if changed_fields is None or 'power_watts' in changed_fields else None,
        'management_port': getattr(body, 'management_port', None) if changed_fields is None or 'management_port' in changed_fields else None,
    }

    if getattr(body, 'snmp_community', None) not in (None, '') and (changed_fields is None or 'snmp_community' in changed_fields):
        updates['snmp_community'] = _safe_encrypt_snmp_community(body.snmp_community)

    if getattr(body, 'username', None) is not None and (changed_fields is None or 'username' in changed_fields): updates['username'] = body.username
    if getattr(body, 'normal_username', None) is not None and (changed_fields is None or 'normal_username' in changed_fields): updates['normal_username'] = body.normal_username
    if getattr(body, 'admin_username', None) is not None and (changed_fields is None or 'admin_username' in changed_fields): updates['admin_username'] = body.admin_username

    if sync_primary_credentials or sync_admin_credentials:
        updates['password'] = ''
        updates['normal_password'] = ''
        updates['admin_password'] = ''
        updates['enable_password'] = ''

    set_parts = []
    params = []
    for col, val in updates.items():
        if val is not None:
            set_parts.append(f'{col} = ?')
            params.append(val)
    if set_parts:
        params.append(row['id'])
        conn.execute(f"UPDATE devices SET {', '.join(set_parts)} WHERE id = ?", params)



def _sync_rack_device_from_asset(
    conn,
    asset_id: str,
    obj,
    user: dict | None = None,
    *,
    sync_device_type: bool = True,
) -> None:
    # obj can be a dict, DictRow, or a Pydantic model
    def get_val(key, default=None):
        if hasattr(obj, key):
            val = getattr(obj, key)
            if val is not None:
                return val
        try:
            val = obj[key]
            if val is not None:
                return val
        except (KeyError, TypeError, IndexError):
            pass
        return default

    hostname = get_val('hostname')
    rack = get_val('rack')
    rack_id = get_val('rack_id')
    rack_position = get_val('rack_position')
    rack_mount_kind = get_val('rack_mount_kind')
    rack_height_u = get_val('rack_height_u')
    rack_placement_status = get_val('rack_placement_status')
    rack_dimension_status = get_val('rack_dimension_status')
    rack_location_note = get_val('rack_location_note', '')
    rack_model_key = get_val('rack_model_key', '')
    u_height = get_val('u_height', 1)
    planned_start_u = get_val('planned_start_u')
    serial_number = get_val('serial_number', '')
    vendor = get_val('vendor', '')
    model = get_val('model', '')
    power_watts = get_val('power_watts', 0)
    device_role = get_val('device_role', 'switch')

    if planned_start_u in (None, '', 'null'):
        planned_start_u = None
    else:
        try:
            planned_start_u = int(planned_start_u)
        except (ValueError, TypeError):
            planned_start_u = None

    try:
        u_height = int(u_height)
    except (ValueError, TypeError):
        u_height = 1

    existing = conn.execute("SELECT id FROM rack_devices WHERE asset_id = ? LIMIT 1", (asset_id,)).fetchone()

    # SNMP may supply the exact chassis model after the asset transaction. A
    # rack placement cannot reference a model-less device type yet, so retain
    # the requested rack coordinates and finish placement during enrichment.
    if not str(model or '').strip():
        rack_reference = rack_id or rack
        if rack_reference:
            from services import rack_service

            resolved_rack = rack_service.resolve_rack_reference(conn, rack_reference)
            if not resolved_rack:
                raise ValueError(f"Rack '{rack_reference}' does not exist")
            if isinstance(user, dict):
                scope_row = conn.execute(
                    """SELECT r.*, s.tenant_id AS site_tenant_id
                         FROM racks r LEFT JOIN sites s ON s.id = r.site_id
                        WHERE r.id = ?""",
                    (resolved_rack['id'],),
                ).fetchone()
                if scope_row:
                    rack_scope_service.enforce_loaded_rack(user, dict(scope_row), "update")
        return

    from services import rack_service
    rack_reference = rack_id or rack
    resolved_rack = rack_service.resolve_rack_reference(conn, rack_reference)
    rack_row = (
        {'id': resolved_rack['id'], 'total_u': resolved_rack['total_u']}
        if resolved_rack
        else None
    )

    if not rack_row:
        if existing:
            if isinstance(user, dict):
                old_rack_row = conn.execute(
                    """SELECT r.*, s.tenant_id AS site_tenant_id
                         FROM racks r LEFT JOIN sites s ON s.id = r.site_id
                        WHERE r.id = (SELECT rack_id FROM rack_devices WHERE id = ?)""",
                    (existing['id'],),
                ).fetchone()
                if old_rack_row:
                    rack_scope_service.enforce_loaded_rack(user, dict(old_rack_row), "update")
            rack_service.delete_rack_device(conn, existing['id'], commit=False)
        if rack or rack_id:
            raise ValueError(f"Rack '{rack_id or rack}' does not exist")
        return

    if isinstance(user, dict):
        scope_row = conn.execute(
            """SELECT r.*, s.tenant_id AS site_tenant_id
                 FROM racks r LEFT JOIN sites s ON s.id = r.site_id
                WHERE r.id = ?""",
            (rack_row['id'],),
        ).fetchone()
        if scope_row:
            rack_scope_service.enforce_loaded_rack(user, dict(scope_row), "update")

    # Resolve the device type before deciding whether a missing start_u means
    # "uninstalled" (legacy asset form) or an explicit non-U placement.
    if sync_device_type:
        _sync_device_type_power(conn, vendor, model, power_watts, device_role, u_height)
    dt_row = conn.execute(
        "SELECT id, default_mount_kind, dimension_status FROM device_types WHERE model = ? AND vendor = ?",
        (model, vendor),
    ).fetchone()
    if not dt_row:
        raise ValueError(f"Failed to resolve device type for vendor '{vendor}' model '{model}'")
    device_type_id = dt_row['id']

    explicit_mount_kind = rack_mount_kind not in (None, '')
    mount_kind = str(rack_mount_kind or dt_row['default_mount_kind'] or 'u_mount').strip().lower()
    if planned_start_u is None and not explicit_mount_kind and not rack_position and not rack_location_note:
        if existing:
            from services import rack_service
            rack_service.delete_rack_device(conn, existing['id'], commit=False)
        return

    if rack_height_u in (None, '', 'null'):
        rack_height_u = u_height if mount_kind == 'u_mount' else None
    else:
        try:
            rack_height_u = int(rack_height_u)
        except (ValueError, TypeError):
            rack_height_u = None
    position = rack_position or ('front' if mount_kind == 'u_mount' else 'unknown')
    placement_source = get_val('rack_placement_source') or get_val('placement_source') or (
        'legacy_asset' if str(get_val('asset_origin', '')).lower() == 'legacy' else 'asset_import'
    )
    placement_status = rack_placement_status or ('estimated' if mount_kind == 'u_mount' else 'unknown')
    dimension_status = rack_dimension_status or dt_row['dimension_status'] or 'unknown'

    if existing:
        rack_service.update_rack_device(
            conn,
            existing['id'],
            name=hostname,
            rack_id=rack_row['id'],
            device_type_id=device_type_id,
            start_u=planned_start_u,
            position=position,
            mount_kind=mount_kind,
            height_u=rack_height_u,
            placement_status=placement_status,
            placement_source=placement_source,
            dimension_status=dimension_status,
            location_note=rack_location_note,
            model_key=rack_model_key,
            serial_number=serial_number,
            asset_id=asset_id,
            commit=False,
        )
    else:
        rack_service.create_rack_device(
            conn,
            name=hostname,
            rack_id=rack_row['id'],
            device_type_id=device_type_id,
            start_u=planned_start_u,
            position=position,
            mount_kind=mount_kind,
            height_u=rack_height_u,
            placement_status=placement_status,
            placement_source=placement_source,
            dimension_status=dimension_status,
            location_note=rack_location_note,
            model_key=rack_model_key,
            serial_number=serial_number,
            asset_id=asset_id,
            commit=False,
        )



def _sync_enriched_asset_rack_device(item: dict, actor) -> dict[str, str]:
    """Resolve a newly detected model into the asset's rack device type."""
    device_id = str(item.get('device_id') or '').strip()
    conn = get_db_connection()
    try:
        device_row = conn.execute('SELECT asset_id FROM devices WHERE id = ?', (device_id,)).fetchone()
        asset_id = str(dict(device_row or {}).get('asset_id') or '').strip()
        if not asset_id:
            return {'status': 'skipped', 'message': '设备未关联实体资产'}

        asset_row = conn.execute(
            'SELECT * FROM physical_assets WHERE id = ?', (asset_id,)
        ).fetchone()
        if not asset_row:
            return {'status': 'skipped', 'message': '实体资产已不存在'}
        asset = dict(asset_row)
        if not str(asset.get('model') or '').strip():
            return {'status': 'unresolved', 'message': 'SNMP 未获取到可用于机柜关联的型号'}

        # Preserve canonical placement inputs supplied with the import. When a
        # model is blank, the first asset transaction cannot create a
        # rack_devices row yet, so its API request snapshot completes this
        # projection after SNMP returns the exact model.
        for field in (
            'rack_id', 'rack_position', 'rack_mount_kind', 'rack_height_u',
            'rack_placement_status', 'rack_placement_source', 'rack_dimension_status',
            'rack_location_note', 'rack_model_key', 'planned_start_u', 'u_height',
            'device_role', 'power_watts',
        ):
            value = item.get(field)
            if asset.get(field) in (None, '') and value not in (None, ''):
                asset[field] = value

        placement = conn.execute(
            'SELECT * FROM rack_devices WHERE asset_id = ? LIMIT 1', (asset_id,)
        ).fetchone()
        placement_values = dict(placement) if placement else {}
        if not placement and not (asset.get('rack_id') or asset.get('rack')):
            return {'status': 'skipped', 'message': '资产未配置机柜位置'}

        # Older placements may predate the physical-asset projection. Reuse
        # their canonical coordinates so a model update does not detach them.
        if placement:
            for asset_field, placement_field in (
                ('rack_id', 'rack_id'),
                ('planned_start_u', 'start_u'),
                ('rack_position', 'position'),
                ('rack_mount_kind', 'mount_kind'),
                ('rack_height_u', 'height_u'),
                ('rack_placement_status', 'placement_status'),
                ('rack_dimension_status', 'dimension_status'),
                ('rack_location_note', 'location_note'),
            ):
                if asset.get(asset_field) in (None, ''):
                    asset[asset_field] = placement_values.get(placement_field)

        model_key = str(
            (placement_values.get('model_key') if placement else None)
            or asset.get('rack_model_key')
            or ''
        ).strip()
        if model_key.casefold().startswith('generic_'):
            asset['rack_model_key'] = ''
            if placement:
                conn.execute(
                    'UPDATE rack_devices SET model_key = ? WHERE id = ?',
                    ('', placement_values['id']),
                )

        _sync_rack_device_from_asset(conn, asset_id, asset, actor)
        conn.commit()
        refreshed = conn.execute(
            'SELECT 1 FROM rack_devices WHERE asset_id = ? LIMIT 1', (asset_id,)
        ).fetchone()
        return {
            'status': 'synced' if refreshed else 'skipped',
            'message': '机柜设备型号已同步' if refreshed else '资产尚未安装到机柜',
        }
    except Exception as exc:
        conn.rollback()
        logger.warning(
            'Asset import rack model sync failed for device %s (%s)',
            str(device_id or ''),
            type(exc).__name__,
        )
        return {'status': 'failed', 'message': '型号已保存，但机柜设备类型同步失败'}
    finally:
        conn.close()


def _cleanup_telemetry_fk_references(conn, *, device_id: str | None = None, asset_id: str | None = None) -> None:
    """Remove telemetry child rows bottom-up so ON DELETE RESTRICT FKs never block deletion."""
    conditions: list[str] = []
    params: list[str] = []
    if device_id:
        conditions.append('device_id = ?')
        params.append(device_id)
    if asset_id:
        conditions.append('asset_id = ?')
        params.append(asset_id)
    if not conditions:
        return
    cfg_rows = conn.execute(
        f"SELECT id FROM telemetry_device_configs WHERE {' OR '.join(conditions)}",
        params,
    ).fetchall()
    cfg_ids = [r['id'] if isinstance(r, dict) else r[0] for r in cfg_rows]
    if not cfg_ids:
        return
    cfg_ph = ','.join('?' for _ in cfg_ids)
    sub_rows = conn.execute(
        f'SELECT id FROM telemetry_subscriptions WHERE config_id IN ({cfg_ph})',
        cfg_ids,
    ).fetchall()
    sub_ids = [r['id'] if isinstance(r, dict) else r[0] for r in sub_rows]
    if sub_ids:
        sub_ph = ','.join('?' for _ in sub_ids)
        conn.execute(f'DELETE FROM telemetry_subscription_runtime WHERE subscription_id IN ({sub_ph})', sub_ids)
        conn.execute(
            f'DELETE FROM telemetry_config_jobs WHERE subscription_id IN ({sub_ph}) OR device_config_id IN ({cfg_ph})',
            [*sub_ids, *cfg_ids],
        )
    else:
        conn.execute(f'DELETE FROM telemetry_config_jobs WHERE device_config_id IN ({cfg_ph})', cfg_ids)
    conn.execute(f'DELETE FROM telemetry_subscriptions WHERE config_id IN ({cfg_ph})', cfg_ids)
    conn.execute(f'DELETE FROM telemetry_device_configs WHERE id IN ({cfg_ph})', cfg_ids)


def cleanup_device_fk_references(conn, device_id: str, asset_id: str | None = None) -> None:
    """Clean up all non-cascading (NO ACTION / RESTRICT) FK references to a device."""
    interface_cursor = conn.execute(
        'SELECT id FROM interfaces WHERE device_id = ?', (device_id,)
    )
    interface_rows = interface_cursor.fetchall() if hasattr(interface_cursor, 'fetchall') else []
    interface_ids = [r['id'] if isinstance(r, dict) else r[0] for r in interface_rows]
    conn.execute('DELETE FROM ip_addresses WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM ip_inventory WHERE device_id = ?', (device_id,))
    conn.execute('UPDATE prefixes SET gateway_device_id = NULL WHERE gateway_device_id = ?', (device_id,))
    if interface_ids:
        placeholders = ','.join('?' for _ in interface_ids)
        conn.execute(
            f'DELETE FROM ip_addresses WHERE interface_id IN ({placeholders})',
            interface_ids,
        )
        conn.execute(
            f'UPDATE prefixes SET gateway_interface_id = NULL WHERE gateway_interface_id IN ({placeholders})',
            interface_ids,
        )
        conn.execute(
            f'DELETE FROM topology_links WHERE source_interface_id IN ({placeholders}) OR target_interface_id IN ({placeholders})',
            [*interface_ids, *interface_ids],
        )

    # Delete from all tables with NO ACTION / RESTRICT FKs referencing devices(id)
    conn.execute('DELETE FROM ipam_fhrp_group_members WHERE device_id = ?', (device_id,))
    _cleanup_telemetry_fk_references(conn, device_id=device_id, asset_id=asset_id)
    conn.execute('DELETE FROM links WHERE source_device_id = ? OR target_device_id = ?', (device_id, device_id))
    conn.execute('DELETE FROM jobs WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM config_snapshots WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM topology_links WHERE source_device_id = ? OR target_device_id = ?', (device_id, device_id))
    conn.execute('DELETE FROM topology_discovery_run_devices WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM topology_observations WHERE source_device_id = ? OR target_device_id = ?', (device_id, device_id))
    conn.execute('DELETE FROM compliance_findings WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM device_health_samples WHERE device_id = ?', (device_id,))
    # Server telemetry tables were introduced with explicit foreign keys but
    # without cascade rules on older PostgreSQL installations.  Remove both
    # raw and hourly samples in this transaction before deleting the device.
    conn.execute('DELETE FROM device_telemetry_samples WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM device_telemetry_hourly WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM config_drift_results WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM capacity_snapshots WHERE device_id = ?', (device_id,))
    conn.execute('DELETE FROM inspection_results WHERE device_id = ?', (device_id,))
    # Tags are a many-to-many association and the FK is intentionally kept
    # explicit for compatibility with existing PostgreSQL installations.
    conn.execute("DELETE FROM tag_assignments WHERE resource_type='device' AND resource_id = ?", (device_id,))

    # WAN links are device-owned records without a database FK on older
    # installations.  Clean them in the same asset-delete transaction before
    # removing the linked device row.
    from services.wan_link_service import delete_wan_links_for_device
    delete_wan_links_for_device(conn, device_id)


def _delete_linked_device(conn, asset_id: str) -> str | None:
    """Cascade-delete the devices row linked to the asset, cleaning up all FK references first."""
    row = conn.execute('SELECT id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
    if not row:
        return None
    device_id = row['id'] if isinstance(row, dict) else row[0]
    cleanup_device_fk_references(conn, device_id, asset_id=asset_id)
    conn.execute('DELETE FROM devices WHERE id = ?', (device_id,))
    # Credentials are managed resources, not children of an asset. Deleting
    # an asset only removes the device binding; credential cleanup is an
    # explicit action from the credential center after all device references
    # have been cleared.
    return str(device_id)


def _invalidate_deleted_device_snmp_result_cache(device_ids: list[str] | tuple[str, ...]) -> None:
    """Clear local IF-MIB cache scopes after their device deletion commits."""
    try:
        from services.snmp_service import invalidate_snmp_result_cache_scope
    except Exception as exc:  # noqa: BLE001
        logger.warning('Unable to load SNMP result cache invalidator (%s)', type(exc).__name__)
        return

    for device_id in dict.fromkeys(str(item or '').strip() for item in device_ids):
        if not device_id:
            continue
        try:
            invalidate_snmp_result_cache_scope(device_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                'Failed to invalidate SNMP result cache after deleting device %s (%s)',
                device_id,
                type(exc).__name__,
            )


# ── Pydantic Models ──────────────────────────────────────────────────

def _validate_asset_ip_address(raw_value: object, field_name: str = '管理IP') -> str:
    raw = str(raw_value or '').strip()
    if not raw:
        return ''
    import ipaddress
    try:
        ipaddress.ip_address(raw)
        return raw
    except ValueError:
        raise ValueError(f"{field_name} '{raw}' 不是有效的 IPv4 或 IPv6 地址")


class AssetCreate(BaseModel):
    asset_type: str  # 'server' | 'network_device'
    asset_tag: str = ''
    serial_number: str = ''
    vendor: str = ''
    model: str = ''
    hostname: str = ''
    site_id: str = ''
    rack: str = ''
    rack_unit: str = ''
    # Canonical rack placement inputs. Legacy rack/rack_unit/planned_start_u
    # remain accepted during the migration window; rack_devices is the write
    # model and these fields are projected back to physical_assets.
    rack_id: Optional[str] = None
    rack_position: Optional[str] = None
    rack_mount_kind: Optional[str] = None
    rack_height_u: Optional[int] = None
    rack_placement_status: Optional[str] = None
    rack_placement_source: Optional[str] = None
    rack_dimension_status: Optional[str] = None
    rack_location_note: str = ''
    rack_model_key: str = ''
    u_height: int = 1
    planned_start_u: Optional[int] = None
    management_ip: str = ''
    business_ip: str = ''
    device_role: str = ''  # switch/router/firewall/ap - only for network_device
    vlan: str = ''
    uplink_switch: str = ''
    uplink_port: str = ''
    status: str = 'active'
    lifecycle_status: str = 'staging'
    asset_origin: str = 'new'
    takeover_exempt_reason: str = ''
    purchase_date: str = ''
    warranty_expiry: str = ''
    department: str = ''
    notes: str = ''
    # Network-device-only fields (forwarded to devices table)
    platform: str = ''
    connection_method: str = 'ssh'
    ssh_algorithm_profile: str = 'auto'
    username: str = ''
    password: str = ''
    # PAM fields
    normal_username: str = ''
    normal_password: str = ''
    admin_username: str = ''
    admin_password: str = ''
    enable_password: str = ''
    auth_model: str = 'single'
    snmp_community: str = ''
    # Compatibility alias used by older spreadsheets/API clients.
    community: Optional[str] = None
    snmp_port: int = 161
    snmp_collection_enabled: bool = True
    snmp_optical_power_mode: Literal['auto', 'on', 'off'] = 'on'
    management_port: int = 22
    winrm_enabled: bool = False
    winrm_port: int = 5986
    winrm_auth_mode: str = 'ntlm'
    winrm_tls_mode: str = 'pin_fingerprint'
    winrm_cert_fingerprint: str = ''
    device_category: str = ''
    function: str = ''
    zone: str = 'Unknown'
    power_watts: int = 0
    credential_id: Optional[str] = ''
    admin_credential_id: Optional[str] = ''
    snmp_credential_id: Optional[str] = ''
    # Import clients may expose a dedicated name column.  The established
    # ``snmp_credential_id`` field remains the canonical output/binding field.
    snmp_credential_name: Optional[str] = ''
    tag_ids: list[str] = []
    tag_codes: str = ''
    web_profiles: list[WebAccessProfileInput] = Field(default_factory=list)

    @field_validator('management_ip', 'business_ip', mode='before')
    @classmethod
    def validate_ips(cls, v, info):
        label = '管理IP' if info.field_name == 'management_ip' else '业务IP'
        return _validate_asset_ip_address(v, label)

    @field_validator('connection_method', mode='before')
    @classmethod
    def validate_connection_method(cls, v):
        method = str(v or 'ssh').strip().lower()
        if method not in {'ssh', 'netconf', 'winrm', 'web', 'none'}:
            raise ValueError('Connection method must be ssh, netconf, winrm, web or none')
        return method

    @field_validator('ssh_algorithm_profile', mode='before')
    @classmethod
    def validate_ssh_algorithm_profile(cls, v):
        return normalize_ssh_algorithm_profile(v)

    @field_validator('winrm_auth_mode', mode='before')
    @classmethod
    def validate_winrm_auth_mode(cls, v):
        value = str(v or 'ntlm').strip().lower()
        if value not in {'ntlm', 'basic'}:
            raise ValueError('WinRM authentication mode must be ntlm or basic')
        return value

    @field_validator('winrm_tls_mode', mode='before')
    @classmethod
    def validate_winrm_tls_mode(cls, v):
        value = str(v or 'pin_fingerprint').strip().lower()
        if value not in {'verify_ca', 'pin_fingerprint', 'insecure_lab'}:
            raise ValueError('WinRM TLS mode must be verify_ca, pin_fingerprint or insecure_lab')
        return value

    @field_validator('winrm_port', mode='before')
    @classmethod
    def validate_windows_ports(cls, v):
        value = int(v)
        if value < 1 or value > 65535:
            raise ValueError('Windows management port must be between 1 and 65535')
        return value

    @field_validator('u_height', mode='before')
    @classmethod
    def validate_u_height(cls, v):
        if v is None or v == '':
            return 1
        try:
            return max(1, min(60, int(v)))
        except (ValueError, TypeError):
            return 1

    @field_validator('planned_start_u', mode='before')
    @classmethod
    def validate_planned_start_u(cls, v):
        if v is None or v == '':
            return None
        try:
            vi = int(v)
        except (ValueError, TypeError):
            return None
        if vi < 1 or vi > 60:
            return None
        return vi

    @field_validator('power_watts', mode='before')
    @classmethod
    def validate_power_watts(cls, v):
        if v is None or v == '':
            return 0
        try:
            return int(v)
        except (ValueError, TypeError):
            return 0

    @field_validator('snmp_port', mode='before')
    @classmethod
    def validate_snmp_port(cls, v):
        if v is None or v == '':
            return 161
        try:
            return int(v)
        except (ValueError, TypeError):
            return 161

    @field_validator('management_port', mode='before')
    @classmethod
    def validate_management_port(cls, v):
        if v is None or v == '':
            return 22
        try:
            return max(0, min(65535, int(v)))
        except (ValueError, TypeError):
            return 22


class AssetImportRemoteDesktopProfile(BaseModel):
    protocol: Literal['rdp', 'vnc']
    profile_name: str = Field(default='', max_length=120)
    enabled: bool = True
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    normal_credential_id: Optional[str] = Field(default=None, max_length=200)
    admin_credential_id: Optional[str] = Field(default=None, max_length=200)
    rdp_domain: str = Field(default='', max_length=255)
    rdp_security_mode: Literal['any', 'nla', 'tls', 'rdp'] = 'nla'
    rdp_cert_fingerprint: str = Field(default='', max_length=64)
    clipboard_enabled: bool = False


class AssetImportTelemetrySubscription(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    template_id: str = Field(min_length=1, max_length=160)
    template_version: int = Field(gt=0)
    interval_seconds: int = Field(ge=5, le=86400)
    path_filters: list[str] = Field(default_factory=list, max_length=128)


class AssetImportTelemetryConfig(BaseModel):
    profile_id: str = Field(min_length=1, max_length=160)
    collector_id: str = Field(min_length=1, max_length=160)
    device_source_address: Optional[str] = Field(
        default=None,
        max_length=64,
        description="设备 Telemetry 上送时使用的源 IP；NAT 场景下可与接收端看到的 allowed_sources 不同。",
    )
    credential_id: Optional[str] = Field(default=None, max_length=160)
    tls_profile_id: Optional[str] = Field(default=None, max_length=160)
    allowed_sources: list[str] = Field(
        min_length=1,
        max_length=32,
        description="Telemetry 接收端实际观察到的来源 IP allowlist，可因 NAT 与 device_source_address 不同。",
    )
    enabled: bool = False
    revision: int = Field(default=1, gt=0)
    subscriptions: list[AssetImportTelemetrySubscription] = Field(default_factory=list, max_length=32)


class AssetImportCreate(AssetCreate):
    remote_desktop_profiles: list[AssetImportRemoteDesktopProfile] = Field(default_factory=list)
    telemetry_config: Optional[AssetImportTelemetryConfig] = None


class AssetUpdate(BaseModel):
    asset_type: Optional[str] = None
    asset_tag: Optional[str] = None
    serial_number: Optional[str] = None
    vendor: Optional[str] = None
    model: Optional[str] = None
    hostname: Optional[str] = None
    site_id: Optional[str] = None
    rack: Optional[str] = None
    rack_unit: Optional[str] = None
    rack_id: Optional[str] = None
    rack_position: Optional[str] = None
    rack_mount_kind: Optional[str] = None
    rack_height_u: Optional[int] = None
    rack_placement_status: Optional[str] = None
    rack_placement_source: Optional[str] = None
    rack_dimension_status: Optional[str] = None
    rack_location_note: Optional[str] = None
    rack_model_key: Optional[str] = None
    u_height: Optional[int] = None
    planned_start_u: Optional[int] = None
    management_ip: Optional[str] = None
    business_ip: Optional[str] = None
    device_role: Optional[str] = None
    vlan: Optional[str] = None
    uplink_switch: Optional[str] = None
    uplink_port: Optional[str] = None
    status: Optional[str] = None
    lifecycle_status: Optional[str] = None
    asset_origin: Optional[str] = None
    purchase_date: Optional[str] = None
    warranty_expiry: Optional[str] = None
    department: Optional[str] = None
    notes: Optional[str] = None
    # Network-device-only fields (forwarded to devices table)
    platform: Optional[str] = None
    connection_method: Optional[str] = None
    ssh_algorithm_profile: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    # PAM fields
    normal_username: Optional[str] = None
    normal_password: Optional[str] = None
    admin_username: Optional[str] = None
    admin_password: Optional[str] = None
    enable_password: Optional[str] = None   # Cisco enable secret / privilege exec password
    auth_model: Optional[str] = None
    snmp_community: Optional[str] = None
    # Compatibility alias used by older spreadsheets/API clients.
    community: Optional[str] = None
    snmp_port: Optional[int] = None
    snmp_collection_enabled: Optional[bool] = None
    snmp_optical_power_mode: Optional[Literal['auto', 'on', 'off']] = None
    management_port: Optional[int] = None
    winrm_enabled: Optional[bool] = None
    winrm_port: Optional[int] = None
    winrm_auth_mode: Optional[str] = None
    winrm_tls_mode: Optional[str] = None
    winrm_cert_fingerprint: Optional[str] = None
    device_category: Optional[str] = None
    function: Optional[str] = None
    zone: Optional[str] = None
    power_watts: Optional[int] = None
    production_mode: Optional[str] = None
    takeover_exempt_reason: Optional[str] = None
    credential_id: Optional[str] = None
    admin_credential_id: Optional[str] = None
    snmp_credential_id: Optional[str] = None
    snmp_credential_name: Optional[str] = None
    tag_ids: Optional[list[str]] = None
    tag_codes: Optional[str] = None
    web_profiles: Optional[list[WebAccessProfileInput]] = None

    @field_validator('management_ip', 'business_ip', mode='before')
    @classmethod
    def validate_ips_update(cls, v, info):
        if v is None:
            return None
        label = '管理IP' if info.field_name == 'management_ip' else '业务IP'
        return _validate_asset_ip_address(v, label)

    @field_validator('connection_method', mode='before')
    @classmethod
    def validate_connection_method(cls, v):
        if v is None:
            return None
        method = str(v).strip().lower()
        if method not in {'ssh', 'netconf', 'winrm', 'web', 'none'}:
            raise ValueError('Connection method must be ssh, netconf, winrm, web or none')
        return method

    @field_validator('ssh_algorithm_profile', mode='before')
    @classmethod
    def validate_ssh_algorithm_profile(cls, v):
        if v is None:
            return None
        return normalize_ssh_algorithm_profile(v)

    @field_validator('winrm_auth_mode', mode='before')
    @classmethod
    def validate_winrm_auth_mode(cls, v):
        if v is None:
            return None
        value = str(v).strip().lower()
        if value not in {'ntlm', 'basic'}:
            raise ValueError('WinRM authentication mode must be ntlm or basic')
        return value

    @field_validator('winrm_tls_mode', mode='before')
    @classmethod
    def validate_winrm_tls_mode(cls, v):
        if v is None:
            return None
        value = str(v).strip().lower()
        if value not in {'verify_ca', 'pin_fingerprint', 'insecure_lab'}:
            raise ValueError('WinRM TLS mode must be verify_ca, pin_fingerprint or insecure_lab')
        return value

    @field_validator('winrm_port', mode='before')
    @classmethod
    def validate_windows_ports(cls, v):
        if v is None:
            return None
        value = int(v)
        if value < 1 or value > 65535:
            raise ValueError('Windows management port must be between 1 and 65535')
        return value

    @field_validator('power_watts', mode='before')
    @classmethod
    def validate_power_watts_update(cls, v):
        if v is None or v == '':
            return 0
        try:
            return int(v)
        except (ValueError, TypeError):
            return 0



class BatchTakeoverRequest(BaseModel):
    asset_ids: list[str]


class BatchAssetDeleteRequest(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=1000)

    @field_validator('asset_ids')
    @classmethod
    def normalize_asset_ids(cls, value: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(str(asset_id).strip() for asset_id in value if str(asset_id).strip()))
        if not normalized:
            raise ValueError('asset_ids must contain at least one asset ID')
        return normalized


class BatchAssetSnmpSyncRequest(BaseModel):
    asset_ids: list[str] = Field(min_length=1)

    @field_validator('asset_ids')
    @classmethod
    def normalize_asset_ids(cls, value: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(str(asset_id).strip() for asset_id in value if str(asset_id).strip()))
        if not normalized:
            raise ValueError('asset_ids must contain at least one asset ID')
        return normalized


# ── Summary ──────────────────────────────────────────────────────────

_ASSET_SEVERITIES = frozenset({"critical", "major", "warning", "healthy"})


def _asset_severity_sql() -> str:
    """Keep server-side severity summaries and filters aligned with the inventory UI."""

    online_status = "LOWER(COALESCE(NULLIF(TRIM(d.status), ''), CASE " \
        "WHEN LOWER(COALESCE(pa.status, '')) = 'active' THEN 'online' " \
        "WHEN LOWER(COALESCE(pa.status, '')) IN ('inactive', 'maintenance', 'decommissioned') THEN 'offline' " \
        "ELSE 'pending' END))"
    lifecycle_status = "LOWER(COALESCE(NULLIF(TRIM(d.lifecycle_status), ''), pa.lifecycle_status, ''))"
    asset_status = "LOWER(COALESCE(pa.status, ''))"
    return f"""CASE
        WHEN {online_status} = 'offline'
          OR {asset_status} IN ('inactive', 'decommissioned')
          OR {lifecycle_status} = 'decommissioned'
          THEN 'critical'
        WHEN {asset_status} = 'maintenance' OR {lifecycle_status} = 'maintenance'
          THEN 'major'
        WHEN (
            (COALESCE(pa.warranty_expiry, '') <> '' AND pa.warranty_expiry <= ? AND pa.warranty_expiry >= ?)
            OR {asset_status} = 'in_storage'
            OR {lifecycle_status} = 'staging'
        ) THEN 'warning'
        ELSE 'healthy'
    END"""

@router.get('/assets/summary')
def asset_summary(_user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        scope_clauses, scope_params = _asset_scope_clauses(conn, _user)
        scope_where = (' WHERE ' + ' AND '.join(scope_clauses)) if scope_clauses else ''
        total = conn.execute(
            f'SELECT COUNT(*) FROM physical_assets pa{scope_where}',
            scope_params,
        ).fetchone()[0]
        servers = conn.execute(
            f"SELECT COUNT(*) FROM physical_assets pa{scope_where}"
            " AND pa.asset_type = 'server'" if scope_where else
            "SELECT COUNT(*) FROM physical_assets pa WHERE pa.asset_type = 'server'",
            scope_params,
        ).fetchone()[0]
        network = conn.execute(
            f"SELECT COUNT(*) FROM physical_assets pa{scope_where}"
            " AND pa.asset_type = 'network_device'" if scope_where else
            "SELECT COUNT(*) FROM physical_assets pa WHERE pa.asset_type = 'network_device'",
            scope_params,
        ).fetchone()[0]

        # Warranty expiring within 90 days
        now_str = _utc_now()[:10]
        future_str = (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%d')
        warranty_soon = conn.execute(
            f"SELECT COUNT(*) FROM physical_assets pa{scope_where}"
            " AND pa.warranty_expiry != '' AND pa.warranty_expiry <= ? AND pa.warranty_expiry >= ?"
            if scope_where else
            "SELECT COUNT(*) FROM physical_assets pa WHERE pa.warranty_expiry != '' AND pa.warranty_expiry <= ? AND pa.warranty_expiry >= ?",
            [*scope_params, future_str, now_str],
        ).fetchone()[0]

        # By status
        by_status = {}
        for row in conn.execute(
            f'SELECT pa.status, COUNT(*) as cnt FROM physical_assets pa{scope_where} GROUP BY pa.status',
            scope_params,
        ):
            by_status[row['status']] = row['cnt']

        # By vendor (top 10)
        by_vendor = {}
        for row in conn.execute(
            f"SELECT pa.vendor, COUNT(*) as cnt FROM physical_assets pa{scope_where}"
            " AND pa.vendor != '' GROUP BY pa.vendor ORDER BY cnt DESC LIMIT 10"
            if scope_where else
            "SELECT pa.vendor, COUNT(*) as cnt FROM physical_assets pa WHERE pa.vendor != '' GROUP BY pa.vendor ORDER BY cnt DESC LIMIT 10",
            scope_params,
        ):
            by_vendor[row['vendor']] = row['cnt']

        # By CMDB site
        by_site = {}
        for row in conn.execute(
            f"""SELECT COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), 'unassigned') AS site_name,
                      COUNT(*) AS cnt
               FROM physical_assets pa
               LEFT JOIN sites s ON s.id = pa.site_id
               {('WHERE ' + ' AND '.join(scope_clauses)) if scope_clauses else ''}
               GROUP BY s.site_name, s.site_code
               ORDER BY cnt DESC""",
            scope_params,
        ):
            by_site[row['site_name']] = row['cnt']

        # By department
        by_department = {}
        for row in conn.execute(
            f"SELECT pa.department, COUNT(*) as cnt FROM physical_assets pa{scope_where}"
            " AND pa.department != '' GROUP BY pa.department ORDER BY cnt DESC"
            if scope_where else
            "SELECT pa.department, COUNT(*) as cnt FROM physical_assets pa WHERE pa.department != '' GROUP BY pa.department ORDER BY cnt DESC",
            scope_params,
        ):
            by_department[row['department']] = row['cnt']

        # The home page and asset inventory both use physical assets as their
        # authority. Match the inventory's network-device + server total and
        # its device-status fallback for assets without an associated device.
        availability_clauses = [
            *scope_clauses,
            "pa.asset_type IN ('network_device', 'server')",
        ]
        availability_where = ' WHERE ' + ' AND '.join(availability_clauses)
        online_status_expr = (
            "COALESCE(NULLIF(d.status, ''), CASE "
            "WHEN pa.status = 'active' THEN 'online' "
            "WHEN pa.status IN ('inactive', 'maintenance', 'decommissioned') THEN 'offline' "
            "ELSE 'pending' END)"
        )
        platform_expr = "COALESCE(NULLIF(TRIM(pa.platform), ''), 'unknown')"
        by_online_status = {}
        by_platform = {}
        by_severity = {severity: 0 for severity in _ASSET_SEVERITIES}
        severity_expr = _asset_severity_sql()
        for row in conn.execute(
            f'''SELECT {online_status_expr} AS online_status,
                       {platform_expr} AS platform,
                       {severity_expr} AS severity,
                       COUNT(DISTINCT pa.id) AS cnt
                  FROM physical_assets pa
                  LEFT JOIN devices d ON d.asset_id = pa.id
                  {availability_where}
                 GROUP BY 1, 2, 3
                 ORDER BY 2, 1''',
            [future_str, now_str, *scope_params],
        ):
            count = int(row['cnt'])
            online_status = str(row['online_status'] or 'unknown').strip().lower() or 'unknown'
            platform = str(row['platform'] or 'unknown').strip() or 'unknown'
            severity = str(row['severity'] or '').strip().lower()
            by_online_status[online_status] = by_online_status.get(online_status, 0) + count
            by_platform[platform] = by_platform.get(platform, 0) + count
            if severity in by_severity:
                by_severity[severity] += count

        return {
            'total': total,
            'by_type': {'server': servers, 'network_device': network},
            'by_online_status': by_online_status,
            'by_severity': by_severity,
            'by_platform': by_platform,
            'warranty_expiring_soon': warranty_soon,
            'by_status': by_status,
            'by_vendor': by_vendor,
            'by_site': by_site,
            'by_department': by_department,
        }
    finally:
        conn.close()


# ── List / Search ────────────────────────────────────────────────────

@router.get('/assets')
def list_assets(
    asset_type: str = 'all',
    vendor: str = '',
    site_id: str = '',
    department: str = '',
    device_category: str = '',
    lifecycle_status: str = '',
    status: str = 'all',
    severity: str = 'all',
    device_role: str = '',
    tag_ids: str = '',
    tag_match_all: bool = True,
    q: str = '',
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=1000),
    _user=require_role("Viewer"),
):
    if severity != 'all' and severity not in _ASSET_SEVERITIES:
        raise HTTPException(status_code=422, detail='Invalid severity')

    conn = get_db_connection()
    try:
        conditions = []
        params = []
        scope_clauses, scope_params = _asset_scope_clauses(conn, _user)
        conditions.extend(scope_clauses)
        params.extend(scope_params)

        if asset_type != 'all':
            conditions.append('pa.asset_type = ?')
            params.append(asset_type)
        if vendor:
            conditions.append('pa.vendor = ?')
            params.append(vendor)
        if site_id:
            conditions.append('pa.site_id = ?')
            params.append(site_id)
        if department:
            conditions.append('pa.department = ?')
            params.append(department)
        if device_category:
            conditions.append('pa.device_category = ?')
            params.append(device_category)
        if lifecycle_status and lifecycle_status != 'all':
            # Device onboarding is the authoritative lifecycle state for a
            # linked device; standalone assets use their own lifecycle field.
            conditions.append(
                "COALESCE(NULLIF(d.lifecycle_status, ''), NULLIF(pa.lifecycle_status, ''), 'staging') = ?"
            )
            params.append(lifecycle_status)
        if status != 'all':
            if status in ('online', 'offline', 'pending'):
                conditions.append(
                    "COALESCE(NULLIF(d.status, ''), CASE WHEN pa.status = 'active' THEN 'online' WHEN pa.status IN ('inactive', 'maintenance', 'decommissioned') THEN 'offline' ELSE 'pending' END) = ?"
                )
            else:
                conditions.append('pa.status = ?')
            params.append(status)
        if device_role:
            conditions.append('pa.device_role = ?')
            params.append(device_role)
        requested_tag_ids = [item.strip() for item in tag_ids.split(',') if item.strip()][:100]
        if requested_tag_ids:
            tag_exists = [
                "EXISTS (SELECT 1 FROM tag_assignments dt_filter WHERE dt_filter.resource_type='device' AND dt_filter.resource_id = d.id AND dt_filter.tag_id = ?)"
                for _ in requested_tag_ids
            ]
            if tag_match_all:
                conditions.extend(tag_exists)
            else:
                conditions.append(f"({' OR '.join(tag_exists)})")
            params.extend(requested_tag_ids)
        if q:
            conditions.append(
                "(pa.asset_tag LIKE ? OR pa.serial_number LIKE ? OR pa.hostname LIKE ? OR pa.vendor LIKE ? OR pa.model LIKE ? OR pa.management_ip LIKE ? OR pa.business_ip LIKE ? OR pa.rack LIKE ? OR s.site_name LIKE ? OR s.site_code LIKE ?)"
            )
            like = f'%{q}%'
            params.extend([like] * 10)
        if severity != 'all':
            now_str = _utc_now()[:10]
            future_str = (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%d')
            conditions.append(f"({_asset_severity_sql()}) = ?")
            params.extend([future_str, now_str, severity])

        where = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''
        total = conn.execute(
            f'''SELECT COUNT(*) FROM physical_assets pa
                LEFT JOIN devices d ON d.asset_id = pa.id
                LEFT JOIN sites s ON s.id = pa.site_id{where}''',
            params,
        ).fetchone()[0]

        offset = (page - 1) * page_size
        rows = conn.execute(
            f'''SELECT pa.*,
                d.id AS device_id,
                COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled,
                d.collection_policy_json AS _device_collection_policy,
                s.site_name,
                s.site_code,
                s.tenant_id AS site_tenant_id,
                d.lifecycle_status AS device_lifecycle_status,
                d.onboarding_status AS onboarding_status,
                COALESCE(NULLIF(d.status, ''), CASE WHEN pa.status = 'active' THEN 'online' WHEN pa.status IN ('inactive', 'maintenance', 'decommissioned') THEN 'offline' ELSE 'pending' END) AS online_status,
                COALESCE(NULLIF(pa.normal_username,''), d.normal_username, '') AS normal_username,
                COALESCE(NULLIF(pa.admin_username,''),  d.admin_username,  '') AS admin_username,
                COALESCE(NULLIF(pa.username,''),        d.username,        '') AS username,
                sc.credential_name AS snmp_credential_name
            FROM physical_assets pa
            LEFT JOIN devices d ON d.asset_id = pa.id
            LEFT JOIN sites s ON s.id = pa.site_id
            LEFT JOIN credentials sc ON sc.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), d.snmp_credential_id)
            {where} ORDER BY pa.created_at DESC LIMIT ? OFFSET ?''',
            params + [page_size, offset]
        ).fetchall()

        # Sanitise sensitive fields: convert encrypted password columns into
        # boolean *_set flags so the frontend can show "configured/not configured"
        # without exposing ciphertext.
        items = []
        for r in rows:
            item = dict(r)
            if item.get('device_lifecycle_status'):
                item['lifecycle_status'] = item['device_lifecycle_status']
            item.pop('device_lifecycle_status', None)
            _sanitize_asset_item(item)
            items.append(item)

        placement_map = _asset_placement_map(
            conn,
            [str(item.get('id') or '') for item in items],
            _user,
        )
        from services.asset_chassis_serial_service import get_asset_chassis_members_map
        from services.stack_member_service import get_stack_member_counts_map

        item_asset_ids = [str(item.get('id') or '') for item in items]
        chassis_map = get_asset_chassis_members_map(conn, item_asset_ids)
        stack_counts_map = get_stack_member_counts_map(conn, item_asset_ids)
        for item in items:
            aid = str(item.get('id') or '')
            item['placement'] = placement_map.get(aid)
            item['chassis_members'] = chassis_map.get(aid, [])
            sc = stack_counts_map.get(aid) or {}
            item['stack_member_count'] = int(sc.get('stack_member_count') or 0)
            item['placed_member_count'] = int(sc.get('placed_member_count') or 0)
            item['unplaced_member_count'] = int(sc.get('unplaced_member_count') or 0)

        # Return tag definitions alongside assets so the asset inventory can
        # filter and display the same tags managed under /assets/tags.
        device_ids = [str(item.get('device_id') or '') for item in items if item.get('device_id')]
        tag_map: dict[str, list[dict]] = {}
        if device_ids:
            placeholders = ','.join('?' for _ in device_ids)
            tag_rows = conn.execute(
                    f'''SELECT dt.resource_id AS device_id, td.id, td.category, td.code, td.code AS value, td.label,
                           td.label_zh, td.color, td.icon, td.description,
                           td.sort_order, td.built_in, td.created_at, td.source_type, td.is_system
                    FROM tag_assignments dt
                    JOIN tag_definitions td ON td.id = dt.tag_id
                    WHERE dt.resource_type='device' AND dt.resource_id IN ({placeholders})
                    ORDER BY td.category, td.sort_order, td.code''',
                device_ids,
            ).fetchall()
            for tag_row in tag_rows:
                tag = dict(tag_row)
                device_id = str(tag.pop('device_id'))
                tag_map.setdefault(device_id, []).append(tag)
        for item in items:
            item['tags'] = tag_map.get(str(item.get('device_id') or ''), [])

        asset_ids = [str(item.get('id') or '') for item in items if item.get('id')]
        web_profile_map: dict[str, list[dict]] = {}
        if asset_ids:
            placeholders = ','.join('?' for _ in asset_ids)
            web_rows = conn.execute(
                f'''SELECT id, asset_id, profile_name, scheme, port, path, enabled,
                           credential_mode, normal_username, normal_password,
                           admin_username, admin_password, credential_id, admin_credential_id,
                           created_at, updated_at
                    FROM asset_web_access_profiles
                    WHERE asset_id IN ({placeholders})
                    ORDER BY profile_name, scheme, port''',
                asset_ids,
            ).fetchall()
            for web_row in web_rows:
                profile = _sanitize_web_profile(dict(web_row))
                web_profile_map.setdefault(str(profile['asset_id']), []).append(profile)
        for item in items:
            item['web_profiles'] = web_profile_map.get(str(item.get('id') or ''), [])

        return {
            'items': items,
            'total': total,
            'page': page,
            'page_size': page_size,
            'total_pages': max(1, -(-total // page_size)),
        }
    finally:
        conn.close()


@router.get('/assets/tree')
def asset_tree(_user=require_role("Viewer")):
    """Return a compact, server-side asset classification tree source."""
    conn = get_db_connection()
    try:
        scope_clauses, scope_params = _asset_scope_clauses(conn, _user)
        rows = conn.execute(
            f'''SELECT
                 COALESCE(NULLIF(pa.asset_type, ''), 'other') AS asset_type,
                 COALESCE(NULLIF(pa.device_category, ''), 'other') AS device_category,
                 COALESCE(NULLIF(pa.site_id, ''), 'unassigned') AS site_id,
                 COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), 'Unassigned site') AS site_name,
                 COALESCE(NULLIF(d.status, ''),
                   CASE
                     WHEN pa.status = 'active' THEN 'online'
                     WHEN pa.status IN ('inactive', 'maintenance', 'decommissioned') THEN 'offline'
                     ELSE 'pending'
                   END
                 ) AS online_status,
                 COUNT(*) AS asset_count
               FROM physical_assets pa
               LEFT JOIN sites s ON s.id = pa.site_id
               LEFT JOIN devices d ON d.asset_id = pa.id
               {('WHERE ' + ' AND '.join(scope_clauses)) if scope_clauses else ''}
               GROUP BY pa.site_id, s.site_name, s.site_code, pa.asset_type,
                        pa.device_category, pa.device_role, pa.status, d.status
               ORDER BY site_name, pa.asset_type, pa.device_category, pa.device_role, online_status''',
            scope_params,
        ).fetchall()
        return {'items': [dict(row) for row in rows]}
    finally:
        conn.close()


def _build_asset_import_template(
    snmp_credential_names: list[str],
    *,
    site_names: list[str] | None = None,
    rack_names: list[str] | None = None,
    access_credential_names: list[str] | None = None,
) -> bytes:
    """Build the streamlined 6-sheet asset import workbook with refined styling and direct column dropdowns."""
    from io import BytesIO

    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation

    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)

    # Refined modern executive palette: deep slate-navy optional headers + royal blue required headers
    header_fill_optional = PatternFill(start_color='1E293B', end_color='1E293B', fill_type='solid')
    header_fill_required = PatternFill(start_color='1D4ED8', end_color='1D4ED8', fill_type='solid')
    example_fill = PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid')
    header_border = Border(
        left=Side(style='thin', color='334155'),
        right=Side(style='thin', color='334155'),
        top=Side(style='thin', color='1E293B'),
        bottom=Side(style='medium', color='0F172A'),
    )
    body_border = Border(
        left=Side(style='thin', color='E2E8F0'),
        right=Side(style='thin', color='E2E8F0'),
        top=Side(style='thin', color='E2E8F0'),
        bottom=Side(style='thin', color='E2E8F0'),
    )
    header_font = Font(name='Microsoft YaHei', size=10, bold=True, color='FFFFFF')
    body_font = Font(name='Microsoft YaHei', size=10, color='0F172A')
    example_font = Font(name='Microsoft YaHei', size=10, color='334155')
    header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    body_align = Alignment(horizontal='left', vertical='center', wrap_text=True)

    clean_sites = sorted({str(s).strip() for s in (site_names or []) if str(s or '').strip()}, key=str.casefold)
    clean_racks = sorted({str(r).strip() for r in (rack_names or []) if str(r or '').strip()}, key=str.casefold)
    clean_access_creds = sorted({str(c).strip() for c in (access_credential_names or []) if str(c or '').strip()}, key=str.casefold)
    sample_site = clean_sites[0] if clean_sites else 'WH-DC-01'

    def init_sheet(
        title: str,
        columns: list[tuple[str, int, bool]],
        example_row: list[object] | None = None,
    ):
        ws = workbook.create_sheet(title)
        ws.views.sheetView[0].showGridLines = True
        ws.row_dimensions[1].height = 28
        for col_idx, (label, width, is_required) in enumerate(columns, start=1):
            cell = ws.cell(row=1, column=col_idx, value=label)
            cell.fill = header_fill_required if is_required else header_fill_optional
            cell.font = header_font
            cell.alignment = header_align
            cell.border = header_border
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width
        if example_row is not None:
            ws.row_dimensions[2].height = 24
            for col_idx, value in enumerate(example_row, start=1):
                cell = ws.cell(row=2, column=col_idx, value=value)
                cell.fill = example_fill
                cell.font = example_font
                cell.alignment = body_align
                cell.border = body_border
        ws.freeze_panes = 'A2'
        return ws

    # 1. 网络设备 (20 clean core columns, 1 example row)
    network_columns: list[tuple[str, int, bool]] = [
        ('资产编号 *', 18, True),
        ('管理IP *', 16, True),
        ('主机名', 16, False),
        ('厂商', 16, False),
        ('型号', 18, False),
        ('平台', 22, False),
        ('序列号', 20, False),
        ('设备分类', 14, False),
        ('角色', 14, False),
        ('站点', 16, False),
        ('机柜', 14, False),
        ('起始U位', 10, False),
        ('U高度', 10, False),
        ('绑定普通凭据', 18, False),
        ('绑定特权凭据', 18, False),
        ('SNMP凭据名称（选填）', 22, False),
        ('录入来源 *', 14, True),
        ('投产状态 *', 14, True),
        ('免上收投产原因', 22, False),
        ('备注', 28, False),
    ]
    network_example = [
        'NET-DC01-001', '192.168.10.11', 'sw-core-01', 'Huawei', 'CE6865', 'Huawei VRPv8',
        '2102351ABC001', '交换机', '核心层', sample_site, '', '', 1,
        '', '', '', '新设备', '待投产', '', '核心交换机示例（导入前请替换或删除）',
    ]
    network_sheet = init_sheet('网络设备', network_columns, network_example)

    # 2. 服务器 (23 clean core columns, 1 example row)
    server_columns: list[tuple[str, int, bool]] = [
        ('资产编号 *', 18, True),
        ('管理IP *', 16, True),
        ('业务IP', 16, False),
        ('主机名', 16, False),
        ('厂商', 16, False),
        ('型号', 18, False),
        ('平台', 18, False),
        ('序列号', 20, False),
        ('设备分类', 16, False),
        ('角色', 14, False),
        ('VLAN', 12, False),
        ('上联交换机', 16, False),
        ('上联端口', 14, False),
        ('站点', 16, False),
        ('机柜', 14, False),
        ('起始U位', 10, False),
        ('U高度', 10, False),
        ('绑定普通凭据', 18, False),
        ('绑定特权凭据', 18, False),
        ('录入来源 *', 14, True),
        ('投产状态 *', 14, True),
        ('免上收投产原因', 22, False),
        ('备注', 28, False),
    ]
    server_example = [
        'SRV-DC01-001', '10.0.1.10', '192.168.1.10', 'web-srv-01', 'Dell', 'PowerEdge R750',
        'Linux (Generic)', 'CZJ2345G0HN', '机架式服务器', '业务服务器', 'VLAN100', 'sw-core-01', 'GE0/0/1',
        sample_site, '', '', 2, '', '', '新设备', '待投产', '', '业务服务器示例（导入前请替换或删除）',
    ]
    server_sheet = init_sheet('服务器', server_columns, server_example)

    # 3. 管理入口 (optional: unconfigured assets default to SSH:22 automatically; 1 plain-text example row)
    mgmt_columns: list[tuple[str, int, bool]] = [
        ('资产编号', 18, False),
        ('主机名', 20, False),
        ('管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', 42, False),
        ('端口（可留空自动默认）', 24, False),
        ('登录路径（Web填写，如 /login）', 30, False),
        ('是否启用', 12, False),
        ('凭据模式（默认继承资产）', 28, False),
        ('绑定凭据（推荐）', 22, False),
        ('绑定特权凭据（推荐）', 26, False),
        ('备注（填写场景）', 42, False),
    ]
    mgmt_example = [
        'SRV-DC01-001', 'web-srv-01', 'HTTPS', 443, '/login', '是', '继承资产凭据', '', '',
        '仅需额外配置 Web/NETCONF/NONE 时填写；默认已自动开通 SSH:22',
    ]
    mgmt_sheet = init_sheet('管理入口', mgmt_columns, mgmt_example)

    # 4. 远程桌面 (optional; 1 concise example row)
    rdp_columns: list[tuple[str, int, bool]] = [
        ('资产编号 *', 18, True),
        ('主机名 *', 16, True),
        ('远程桌面协议 *', 16, True),
        ('是否启用', 12, False),
        ('端口', 10, False),
        ('RDP 域', 14, False),
        ('RDP 安全模式', 16, False),
        ('RDP 证书 SHA-256 指纹', 28, False),
        ('允许剪贴板', 14, False),
        ('配置名称', 18, False),
    ]
    rdp_example = [
        'SRV-DC01-001', 'web-srv-01', 'RDP', '是', 3389, '', 'nla', '', '否', 'RDP 管理示例',
    ]
    rdp_sheet = init_sheet('远程桌面', rdp_columns, rdp_example)

    # 5. Telemetry采集 (optional; 1 concise example row)
    telemetry_columns: list[tuple[str, int, bool]] = [
        ('资产编号 *', 18, True),
        ('协议档 ID *', 24, True),
        ('采集器 ID *', 20, True),
        ('TLS 配置 ID *', 22, True),
        ('设备上送源 IP（可选）', 22, False),
        ('接收端允许来源 IP *', 22, True),
        ('订阅名称 *', 20, True),
        ('模板 ID *', 22, True),
        ('模板版本 *', 12, True),
        ('周期秒 *', 12, True),
        ('采集路径（可选）', 28, False),
        ('启用设备配置', 14, False),
    ]
    telemetry_example = [
        'NET-DC01-001', 'huawei-grpc-dialout', 'collector-01', 'tls-prod-01', '',
        '192.168.10.11', 'if-traffic-30s', 'tpl-huawei-if', 1, 30, '', '否',
    ]
    telemetry_sheet = init_sheet('Telemetry采集', telemetry_columns, telemetry_example)
    telemetry_notes = (
        '按资产编号关联“网络设备”工作表。',
        '来自 Telemetry 管理页的官方协议档 ID。',
        '来自 Telemetry 管理页的专用接收器 ID；不能填写 SNMP 采集器 ID。',
        '来自 Telemetry 管理页的活动 TLS 配置 ID；不得填写证书或私钥内容。',
        '设备侧配置的 Telemetry 上送源 IP；可留空。',
        '接收端实际观察到的来源 IP 白名单（必填），多个地址以逗号分隔。',
        '此资产下的订阅名称；同一设备内必须唯一。',
        '已发布订阅模板的 ID。',
        '订阅模板的已发布版本号（正整数）。',
        '采样周期秒数（5~86400）。',
        '可选；多个路径以逗号分隔，留空使用模板全部路径。',
        '留空默认“否”（保持停用），完成设备侧 gRPC Dial-out 配置后再启用。',
    )
    for col_idx, note in enumerate(telemetry_notes, start=1):
        telemetry_sheet.cell(row=1, column=col_idx).comment = Comment(note, 'NetOps')

    # 6. 填写说明 (placed last, concise 10-row quick guide)
    guide_sheet = workbook.create_sheet('填写说明')
    guide_headers = [('项目', 20), ('规则', 16), ('说明', 82)]
    guide_sheet.row_dimensions[1].height = 28
    for col_idx, (label, width) in enumerate(guide_headers, start=1):
        cell = guide_sheet.cell(row=1, column=col_idx, value=label)
        cell.fill = header_fill_optional
        cell.font = header_font
        cell.alignment = header_align
        cell.border = header_border
        guide_sheet.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width
    guide_rows = [
        ('工作表顺序', '按需填写', '主表：“网络设备”“服务器”（每台一行）；扩展表：“管理入口”“远程桌面”“Telemetry采集”均按需选填。'),
        ('必填字段', '蓝底 * 标识', '网络设备和服务器均必须填写：资产编号、管理IP、录入来源（新设备/存量设备）、投产状态。'),
        ('下拉选择', '点击单元格右侧', '厂商、平台、设备分类、角色、站点、机柜、凭据、录入来源、投产状态等受约束列均已配置直接下拉选择。'),
        ('默认 SSH', '无需填管理入口', '未在“管理入口”中单独配置时，系统自动为资产开通 SSH:22（继承资产凭据）；仅需 HTTP/HTTPS/NETCONF 或 NONE 时才填写“管理入口”。'),
        ('机柜自动同步', '先导入站点和机柜', '上架时填写“站点 + 机柜名称或编码 + 起始U位”，非 1U 设备请填写 U高度。机房/空间、列、安装方式与防护等级从已关联的机柜读取。'),
        ('凭据安全', '不填明文密码', '“绑定普通凭据 / 绑定特权凭据 / SNMP凭据名称”均引用凭据中心名称，表格内不存放明文密码。'),
        ('SNMP 自动发现', '主机名/型号选填', '网络设备绑定有效 SNMP Profile 后，系统会尝试自动补充主机名、型号与整机 SN（不保证所有型号支持）。'),
        ('存量设备投产', '条件必填', '录入来源为“存量设备”且投产状态直接填“已投产”时，“免上收投产原因”至少填写 5 个字符。'),
        ('示例行处理', '导入前替换', '每张业务表第 2 行为精简示例，正式导入前请替换为真实数据或删除不需要的示例行。'),
        ('向下兼容', '支持老模板', '旧版 37 列模板及旧版“资产信息”单表仍可直接导入，无需重新整理历史表格。'),
    ]
    for row_idx, row_vals in enumerate(guide_rows, start=2):
        guide_sheet.row_dimensions[row_idx].height = 24
        for col_idx, val in enumerate(row_vals, start=1):
            cell = guide_sheet.cell(row=row_idx, column=col_idx, value=val)
            cell.font = body_font
            cell.alignment = body_align
            cell.border = body_border
    guide_sheet.freeze_panes = 'A2'

    # Hidden _Lists sheet driving direct cross-sheet range dropdowns (100% compatible with both Excel & WPS!)
    lists_sheet = workbook.create_sheet('_Lists')
    lists_sheet.sheet_state = 'hidden'
    next_list_col = 1

    def register_list_col(header: str, values: list[str], defined_name: str | None = None) -> str:
        nonlocal next_list_col
        col_letter = openpyxl.utils.get_column_letter(next_list_col)
        lists_sheet.cell(row=1, column=next_list_col, value=header).data_type = 's'
        for idx, val in enumerate(values, start=2):
            c = lists_sheet.cell(row=idx, column=next_list_col, value=val)
            c.data_type = 's'
        end_row = len(values) + 1
        ref = f"'_Lists'!${col_letter}$2:${col_letter}${end_row}"
        if defined_name:
            workbook.defined_names.add(DefinedName(defined_name, attr_text=ref))
        next_list_col += 1
        return f'={ref}'

    def bind_dropdown(
        ws,
        col_letter: str,
        formula: str,
        *,
        strict: bool = True,
        prompt_title: str = '下拉选择',
        prompt: str = '请点击单元格右侧下拉箭头选择。',
    ) -> None:
        dv = DataValidation(
            type='list',
            formula1=formula,
            allow_blank=True,
            errorStyle='stop' if strict else 'warning',
        )
        dv.errorTitle = '选项无效'
        dv.error = '请从下拉列表中选择系统支持的选项。'
        dv.promptTitle = prompt_title
        dv.prompt = prompt
        dv.showErrorMessage = True
        dv.showInputMessage = False
        ws.add_data_validation(dv)
        dv.add(f'{col_letter}2:{col_letter}2000')

    net_vendors_ref = register_list_col('NetworkVendors', [
        'Cisco', 'Huawei', 'H3C', 'Arista', 'Juniper', 'Ruijie', 'ZTE', 'Raisecom',
        'Maipu', 'DPtech', 'DCN', 'FiberHome', 'Nokia', 'Aruba', 'Extreme Networks',
        'Ruckus', 'MikroTik', 'Ubiquiti', 'D-Link', 'TP-Link', 'Dell', 'Brocade',
        'Ciena', 'Alcatel-Lucent Enterprise', 'Allied Telesis', 'Edgecore', 'Fortinet',
        'Palo Alto', 'Hillstone', 'Sangfor', 'Check Point', 'Sophos', 'SonicWall',
        'WatchGuard', 'F5', 'A10 Networks', 'Barracuda', 'Venustech', 'NSFOCUS',
        'Topsec', 'Qi An Xin',
    ], 'NetworkVendors')
    net_platforms_ref = register_list_col('NetworkPlatforms', [
        'Cisco IOS', 'Cisco NX-OS', 'Cisco IOS-XE', 'Cisco IOS-XR', 'Cisco ASA/Firepower',
        'Huawei VRPv5', 'Huawei VRPv8', 'Huawei YunShan OS', 'Huawei SmartAX', 'Huawei USG',
        'H3C Comware', 'Arista EOS', 'Juniper JunOS', 'Juniper SRX', 'Ruijie RGOS',
        'ZTE ZXROS', 'Raisecom ROS', 'Maipu Network OS', 'DPTech Conplat (Switch)',
        'DPTech Conplat FW (Firewall)', 'DCN Network OS', 'FiberHome Fengine', 'Nokia SR OS',
        'Aruba AOS-CX', 'Aruba AOS', 'Extreme EXOS', 'Extreme VOSS', 'Ruckus FastIron',
        'MikroTik RouterOS', 'Ubiquiti EdgeOS/EdgeSwitch', 'Ubiquiti UniFi', 'D-Link Network',
        'TP-Link Omada', 'Dell OS10', 'Brocade FastIron', 'Ciena SAOS', 'ALE AOS',
        'AlliedWare Plus', 'Edgecore OcNOS', 'FortiOS', 'PAN-OS', 'Hillstone StoneOS',
        'Sangfor NGAF / Network Secure', 'Check Point Gaia', 'Sophos Firewall', 'SonicOS',
        'WatchGuard Fireware', 'F5 BIG-IP', 'A10 ACOS', 'Barracuda CloudGen Firewall',
        'Venustech USG', 'NSFOCUS Firewall/WAF', 'Topsec Firewall', 'Qi An Xin Firewall',
    ], 'NetworkPlatforms')
    net_cats_ref = register_list_col('NetworkCategories', [
        '交换机', '路由器', '防火墙', '负载均衡', '无线控制器', '无线AP', 'SD-WAN边缘', 'VPN网关', '其他网络设备',
    ])
    net_roles_ref = register_list_col('NetworkRoles', [
        '核心层', '汇聚层', '接入层', '边缘设备', '交换机', '路由器', '防火墙', '无线控制器',
        '无线接入点', '负载均衡', 'WAF', 'VPN 网关', 'SD-WAN 边缘', 'OOB 管理交换机', '其他网络设备',
    ])
    origins_ref = register_list_col('AssetOrigins', ['新设备', '存量设备'])
    lifecycles_ref = register_list_col('LifecycleStates', ['待投产', '已投产', '维护中', '已退役'])
    srv_vendors_ref = register_list_col('ServerVendors', ['Dell', 'HP', 'Lenovo', 'Inspur', 'Huawei', 'Generic Server'])
    srv_platforms_ref = register_list_col('ServerPlatforms', [
        'Linux (Generic)', 'Ubuntu', 'CentOS', 'Debian', 'Red Hat (RHEL)', 'Windows Server', 'VMware ESXi',
    ])
    srv_cats_ref = register_list_col('ServerCategories', [
        '机架式服务器', '刀片服务器', '塔式服务器', '高密度服务器', 'GPU服务器', '存储服务器', '虚拟化宿主机', '其他服务器',
    ])
    srv_roles_ref = register_list_col('ServerRoles', [
        '业务服务器', '数据库服务器', 'Web服务器', '文件服务器', '中间件服务器', '虚拟化宿主机', '存储服务器', '备份服务器', '其他服务器',
    ])
    mgmt_proto_ref = register_list_col('MgmtProtocols', ['SSH', 'NETCONF', 'HTTP', 'HTTPS', 'NONE'])
    yes_no_ref = register_list_col('YesNo', ['是', '否'])
    cred_mode_ref = register_list_col('CredModes', ['继承资产凭据', '独立凭据'])
    rdp_proto_ref = register_list_col('RdpProtocols', ['RDP', 'VNC'])
    rdp_sec_ref = register_list_col('RdpSecurity', ['nla', 'any', 'tls', 'rdp'])

    sites_ref = register_list_col('Sites', clean_sites) if clean_sites else None
    racks_ref = register_list_col('Racks', clean_racks) if clean_racks else None
    access_creds_ref = register_list_col('AccessCredentials', clean_access_creds) if clean_access_creds else None

    # Bind direct dropdowns to 网络设备
    bind_dropdown(network_sheet, 'D', net_vendors_ref, strict=False)
    bind_dropdown(network_sheet, 'F', net_platforms_ref, strict=False)
    bind_dropdown(network_sheet, 'H', net_cats_ref, strict=True)
    bind_dropdown(network_sheet, 'I', net_roles_ref, strict=True)
    if sites_ref:
        bind_dropdown(network_sheet, 'J', sites_ref, strict=False)
    if racks_ref:
        bind_dropdown(network_sheet, 'K', racks_ref, strict=False)
    if access_creds_ref:
        bind_dropdown(network_sheet, 'N', access_creds_ref, strict=False)
        bind_dropdown(network_sheet, 'O', access_creds_ref, strict=False)
    bind_dropdown(network_sheet, 'Q', origins_ref, strict=True)
    bind_dropdown(network_sheet, 'R', lifecycles_ref, strict=True)

    # Bind direct dropdowns to 服务器
    bind_dropdown(server_sheet, 'E', srv_vendors_ref, strict=False)
    bind_dropdown(server_sheet, 'G', srv_platforms_ref, strict=False)
    bind_dropdown(server_sheet, 'I', srv_cats_ref, strict=True)
    bind_dropdown(server_sheet, 'J', srv_roles_ref, strict=True)
    if sites_ref:
        bind_dropdown(server_sheet, 'N', sites_ref, strict=False)
    if racks_ref:
        bind_dropdown(server_sheet, 'O', racks_ref, strict=False)
    if access_creds_ref:
        bind_dropdown(server_sheet, 'R', access_creds_ref, strict=False)
        bind_dropdown(server_sheet, 'S', access_creds_ref, strict=False)
    bind_dropdown(server_sheet, 'T', origins_ref, strict=True)
    bind_dropdown(server_sheet, 'U', lifecycles_ref, strict=True)

    # Bind direct dropdowns to 管理入口 / 远程桌面 / Telemetry采集
    bind_dropdown(mgmt_sheet, 'C', mgmt_proto_ref, strict=True)
    bind_dropdown(mgmt_sheet, 'F', yes_no_ref, strict=True)
    bind_dropdown(mgmt_sheet, 'G', cred_mode_ref, strict=True)
    if access_creds_ref:
        bind_dropdown(mgmt_sheet, 'H', access_creds_ref, strict=False)
        bind_dropdown(mgmt_sheet, 'I', access_creds_ref, strict=False)

    bind_dropdown(rdp_sheet, 'C', rdp_proto_ref, strict=True)
    bind_dropdown(rdp_sheet, 'D', yes_no_ref, strict=True)
    bind_dropdown(rdp_sheet, 'G', rdp_sec_ref, strict=True)
    bind_dropdown(rdp_sheet, 'I', yes_no_ref, strict=True)

    bind_dropdown(telemetry_sheet, 'L', yes_no_ref, strict=True)

    # Dynamic vault SNMP credential profile dropdown (hidden _SNMPCredentials sheet)
    names = sorted({str(name).strip() for name in snmp_credential_names if str(name or '').strip()}, key=str.casefold)
    if names:
        helper_sheet = workbook.create_sheet('_SNMPCredentials')
        helper_sheet['A1'] = 'SNMP credential profile names'
        for row_number, credential_name in enumerate(names, start=2):
            cell = helper_sheet.cell(row=row_number, column=1, value=credential_name)
            cell.data_type = 's'
        helper_sheet.sheet_state = 'hidden'
        workbook.defined_names.add(DefinedName(
            'SNMPCredentialNames',
            attr_text=f"'_SNMPCredentials'!$A$2:$A${len(names) + 1}",
        ))
        snmp_dv = DataValidation(
            type='list',
            formula1=f"='_SNMPCredentials'!$A$2:$A${len(names) + 1}",
            allow_blank=True,
            errorStyle='stop',
        )
        snmp_dv.errorTitle = 'SNMP 凭据无效'
        snmp_dv.error = '请选择凭据中心中已存在且配置完整的 SNMPv2/v3 Profile。'
        snmp_dv.promptTitle = '选择 SNMP Profile'
        snmp_dv.prompt = '只列出凭据中心中配置完整的 SNMPv2/v3 Profile；不使用凭据中心时可留空。'
        snmp_dv.showErrorMessage = True
        snmp_dv.showInputMessage = True
        network_sheet.add_data_validation(snmp_dv)
        snmp_dv.add('P2:P2000')

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _asset_import_template_site_names(conn) -> list[str]:
    rows = conn.execute(
        """SELECT id, site_code,
                  COALESCE(NULLIF(BTRIM(site_name), ''), site_code) AS label
             FROM sites
            ORDER BY label"""
    ).fetchall()
    return [
        str(row['label'] or '').strip()
        for row in rows
        if not is_reserved_system_site(row['id'])
        and not is_reserved_system_site(row['site_code'])
        and str(row['label'] or '').strip()
    ]


@router.get('/assets/import-template', response_class=Response)
def download_asset_import_template(_user=require_role('Operator')):
    """Download the asset template with credential choices from the current vault."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            '''SELECT credential_name FROM credentials
               WHERE credential_name IS NOT NULL
                 AND (
                      (LOWER(COALESCE(credential_type, '')) = 'snmpv2'
                       AND NULLIF(BTRIM(COALESCE(snmp_community, '')), '') IS NOT NULL)
                   OR (LOWER(COALESCE(credential_type, '')) = 'snmpv3'
                       AND NULLIF(BTRIM(COALESCE(username, '')), '') IS NOT NULL
                       AND LOWER(COALESCE(snmp_security_level, '')) IN ('noauthnopriv', 'authnopriv', 'authpriv')
                       AND (LOWER(COALESCE(snmp_security_level, '')) = 'noauthnopriv'
                            OR NULLIF(BTRIM(COALESCE(snmp_auth_password, '')), '') IS NOT NULL)
                       AND (LOWER(COALESCE(snmp_security_level, '')) = 'noauthnopriv'
                            OR UPPER(COALESCE(NULLIF(BTRIM(snmp_auth_protocol), ''), 'SHA'))
                               IN ('MD5', 'SHA', 'SHA-224', 'SHA-256', 'SHA-384', 'SHA-512'))
                       AND (LOWER(COALESCE(snmp_security_level, '')) <> 'authpriv'
                            OR (NULLIF(BTRIM(COALESCE(snmp_priv_password, '')), '') IS NOT NULL
                                AND UPPER(COALESCE(NULLIF(BTRIM(snmp_priv_protocol), ''), 'AES'))
                                    IN ('AES', 'DES'))))
                 )
               ORDER BY credential_name'''
        ).fetchall()
        credential_names = [str(row['credential_name'] or '').strip() for row in rows]
        try:
            site_names = _asset_import_template_site_names(conn)
        except Exception:
            site_names = []
        try:
            rack_rows = conn.execute(
                "SELECT name FROM racks WHERE name IS NOT NULL AND BTRIM(name) <> '' ORDER BY name"
            ).fetchall()
            rack_names = [str(r['name'] or '').strip() for r in rack_rows if str(r['name'] or '').strip()]
        except Exception:
            rack_names = []
        try:
            access_rows = conn.execute(
                """SELECT credential_name FROM credentials
                   WHERE credential_name IS NOT NULL AND BTRIM(credential_name) <> ''
                     AND LOWER(COALESCE(credential_type, '')) NOT IN ('snmpv2', 'snmpv3')
                   ORDER BY credential_name"""
            ).fetchall()
            access_credential_names = [
                str(r['credential_name'] or '').strip() for r in access_rows if str(r['credential_name'] or '').strip()
            ]
        except Exception:
            access_credential_names = []
    finally:
        conn.close()

    try:
        content = _build_asset_import_template(
            credential_names,
            site_names=site_names,
            rack_names=rack_names,
            access_credential_names=access_credential_names,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to build asset import template')
        raise HTTPException(status_code=500, detail='资产导入模板暂时不可用。') from exc

    return Response(
        content=content,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={
            'Content-Disposition': 'attachment; filename="asset_import_template.xlsx"',
            'Cache-Control': 'no-store',
        },
    )


def _asset_import_job_visible(conn, user, row: dict) -> bool:
    """Tenant/scope check for an import job row (review #28).

    Direct service-level calls (no resolved session dictionary) keep the
    legacy unfiltered behavior used by the other asset helpers.
    """
    if not isinstance(user, dict):
        return True
    scope = rack_scope_service.allowed_resource_scope(conn, user, 'asset', 'view')
    if scope.tenant_id and str(row.get('tenant_id') or '') != str(scope.tenant_id):
        return False
    if scope.site_ids is not None or scope.device_group_ids is not None:
        # Jobs are not bound to a site; site/device-group restricted callers
        # may only follow the jobs they started themselves.
        owner = str(row.get('created_by') or '')
        return bool(owner) and owner == str(user.get('username') or user.get('id') or '')
    return True


@router.get('/assets/import-jobs/{batch_id}')
def get_asset_import_job(batch_id: str, _user=require_role("Viewer")):
    """Progress/result of an import's background enrichment job (review #28)."""
    from services import asset_import_job_service

    conn = get_db_connection()
    try:
        row = asset_import_job_service.get_job(batch_id, conn=conn)
        if not row or not _asset_import_job_visible(conn, _user, row):
            raise HTTPException(status_code=404, detail='Import job not found')
        return asset_import_job_service.serialize_job(row)
    finally:
        conn.close()


@router.get('/assets/{asset_id}')
def get_asset(asset_id: str, _user=require_role("Viewer")):
    """Single asset row (same fields as list items) for rack drawer / cross-module detail."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            '''SELECT pa.*, s.tenant_id AS site_tenant_id,
               s.site_name AS site_name,
               s.site_code AS site_code,
               d.id AS device_id,
               COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled,
               d.collection_policy_json AS _device_collection_policy,
               d.onboarding_status AS onboarding_status,
               COALESCE(NULLIF(pa.normal_username,''), d.normal_username, '') AS normal_username,
               COALESCE(NULLIF(pa.admin_username,''),  d.admin_username,  '') AS admin_username,
               COALESCE(NULLIF(pa.username,''),        d.username,        '') AS username,
               sc.credential_name AS snmp_credential_name
            FROM physical_assets pa
            LEFT JOIN devices d ON d.asset_id = pa.id
            LEFT JOIN sites s ON s.id = pa.site_id
            LEFT JOIN credentials sc ON sc.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), d.snmp_credential_id)
            WHERE pa.id = ?''',
            (asset_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, row, 'view')
        item = dict(row)
        _sanitize_asset_item(item)
        item['placement'] = _asset_placement_map(conn, [asset_id], _user).get(asset_id)
        from services.asset_chassis_serial_service import get_asset_chassis_members_map
        from services.stack_member_service import get_stack_member_counts_map, list_stack_members

        item['chassis_members'] = get_asset_chassis_members_map(conn, [asset_id]).get(asset_id, [])
        sc = get_stack_member_counts_map(conn, [asset_id]).get(asset_id) or {}
        item['stack_member_count'] = int(sc.get('stack_member_count') or 0)
        item['placed_member_count'] = int(sc.get('placed_member_count') or 0)
        item['unplaced_member_count'] = int(sc.get('unplaced_member_count') or 0)
        item['stack_members'] = list_stack_members(asset_id, include_history=False, conn=conn)
        item['web_profiles'] = _get_asset_web_profiles(conn, asset_id)
        return item
    finally:
        conn.close()


@router.get('/assets/{asset_id}/web-profiles')
def list_asset_web_profiles(asset_id: str, _user=require_role("Viewer")):
    conn = get_db_connection()
    try:
        asset = conn.execute(
            '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, asset, 'view')
        return {'items': _get_asset_web_profiles(conn, asset_id)}
    finally:
        conn.close()


class SSHAccessProfileInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    profile_name: str = Field(default='SSH', max_length=100)
    target_host: str = Field(default='', max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    enabled: bool = True

    @field_validator('profile_name', mode='before')
    @classmethod
    def normalize_profile_name(cls, value):
        name = str(value or 'SSH').strip()
        if any(ord(char) < 0x20 for char in name):
            raise ValueError('SSH profile name contains control characters')
        return name[:100] or 'SSH'

    @field_validator('target_host', mode='before')
    @classmethod
    def validate_target_host(cls, value):
        try:
            return normalize_target_host(value, allow_empty=True)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc


def _public_ssh_access_profile(row) -> dict:
    profile = dict(row)
    profile['enabled'] = bool(profile.get('enabled'))
    return profile


def _load_asset_for_access_profile(conn, asset_id: str, user: dict, action: str):
    asset = conn.execute(
        '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
             FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
            WHERE pa.id = ?''',
        (asset_id,),
    ).fetchone()
    if not asset:
        raise HTTPException(status_code=404, detail='Asset not found')
    _enforce_asset_row_scope(user, asset, action)
    return asset


@router.get('/assets/{asset_id}/ssh-profiles')
def list_asset_ssh_profiles(asset_id: str, _user=require_role('Viewer')):
    conn = get_db_connection()
    try:
        _load_asset_for_access_profile(conn, asset_id, _user, 'view')
        rows = conn.execute(
            '''SELECT id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at
                 FROM asset_ssh_access_profiles
                WHERE asset_id = ? ORDER BY port, profile_name, id''',
            (asset_id,),
        ).fetchall()
        return {'items': [_public_ssh_access_profile(row) for row in rows]}
    finally:
        conn.close()


@router.post('/assets/{asset_id}/ssh-profiles', status_code=201)
def create_asset_ssh_profile(
    asset_id: str,
    body: SSHAccessProfileInput,
    _user=require_role('Operator'),
):
    conn = get_db_connection()
    try:
        _load_asset_for_access_profile(conn, asset_id, _user, 'update')
        profile_id = f'ssh-profile-{uuid.uuid4().hex}'
        now = _utc_now()
        conn.execute(
            '''INSERT INTO asset_ssh_access_profiles
                   (id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            (profile_id, asset_id, body.profile_name, body.target_host, body.enabled, body.port, now, now),
        )
        conn.commit()
        row = conn.execute(
            '''SELECT id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at
                 FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?''',
            (profile_id, asset_id),
        ).fetchone()
        return _public_ssh_access_profile(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.put('/assets/{asset_id}/ssh-profiles/{profile_id}')
def update_asset_ssh_profile(
    asset_id: str,
    profile_id: str,
    body: SSHAccessProfileInput,
    _user=require_role('Operator'),
):
    conn = get_db_connection()
    try:
        _load_asset_for_access_profile(conn, asset_id, _user, 'update')
        updated = conn.execute(
            '''UPDATE asset_ssh_access_profiles
                  SET profile_name = ?, target_host = ?, enabled = ?, port = ?, updated_at = ?
                WHERE id = ? AND asset_id = ?''',
            (body.profile_name, body.target_host, body.enabled, body.port, _utc_now(), profile_id, asset_id),
        )
        if getattr(updated, 'rowcount', 0) != 1:
            raise HTTPException(status_code=404, detail='SSH profile not found')
        conn.commit()
        row = conn.execute(
            '''SELECT id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at
                 FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?''',
            (profile_id, asset_id),
        ).fetchone()
        return _public_ssh_access_profile(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.delete('/assets/{asset_id}/ssh-profiles/{profile_id}')
def delete_asset_ssh_profile(
    asset_id: str,
    profile_id: str,
    _user=require_role('Administrator'),
):
    conn = get_db_connection()
    try:
        _load_asset_for_access_profile(conn, asset_id, _user, 'update')
        deleted = conn.execute(
            'DELETE FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?',
            (profile_id, asset_id),
        )
        if getattr(deleted, 'rowcount', 0) != 1:
            raise HTTPException(status_code=404, detail='SSH profile not found')
        conn.commit()
        return {'ok': True}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post('/assets/{asset_id}/web-profiles')
def create_asset_web_profile(asset_id: str, body: WebAccessProfileInput, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        asset = conn.execute(
            '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, asset, 'update')
        existing = _get_asset_web_profiles(conn, asset_id)
        body.id = None
        try:
            profiles = replace_asset_web_profiles(conn, asset_id, [*existing, body])
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        conn.commit()
        return _sanitize_web_profile(profiles[-1])
    finally:
        conn.close()


@router.put('/assets/{asset_id}/web-profiles/{profile_id}')
def update_asset_web_profile(asset_id: str, profile_id: str, body: WebAccessProfileInput, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        asset = conn.execute(
            '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, asset, 'update')
        existing = _get_asset_web_profiles(conn, asset_id)
        if not any(str(item['id']) == profile_id for item in existing):
            raise HTTPException(status_code=404, detail='Web profile not found')
        body.id = profile_id
        replacement = [body if str(item['id']) == profile_id else item for item in existing]
        try:
            profiles = replace_asset_web_profiles(conn, asset_id, replacement)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        conn.commit()
        return _sanitize_web_profile(next(item for item in profiles if item['id'] == profile_id))
    finally:
        conn.close()


@router.delete('/assets/{asset_id}/web-profiles/{profile_id}')
def delete_asset_web_profile(asset_id: str, profile_id: str, _user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        asset = conn.execute(
            '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, asset, 'update')
        row = conn.execute(
            'SELECT id FROM asset_web_access_profiles WHERE id = ? AND asset_id = ?',
            (profile_id, asset_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Web profile not found')
        conn.execute(
            'DELETE FROM asset_web_access_profiles WHERE id = ? AND asset_id = ?',
            (profile_id, asset_id),
        )
        conn.commit()
        return {'ok': True}
    finally:
        conn.close()


# ── Create ───────────────────────────────────────────────────────────

@router.post('/assets')
def create_asset(
    body: AssetCreate,
    background_tasks: BackgroundTasks = None,
    _user=require_role("Operator"),
):
    conn = get_db_connection()
    try:
        _pre_resolve_credential(conn, body)
        requested_tag_ids = _resolve_asset_tag_ids(conn, body)
        try:
            body.site_id = resolve_canonical_site_id(conn, body.site_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
        asset_id = f"asset-{uuid.uuid4().hex[:12]}"
        snmp_profile_type = _resolve_snmp_credential_binding(conn, body)
        declared_identity = {
            'vendor': str(body.vendor or '').strip(),
            'platform': str(body.platform or '').strip(),
            'model': str(body.model or '').strip(),
        }
        now = _utc_now()
        asset_origin = body.asset_origin if body.asset_origin in ('new', 'legacy') else 'new'
        body.platform = _normalize_asset_platform(body.vendor, body.platform, body.asset_type)
        legacy_production = asset_origin == 'legacy' and body.lifecycle_status == 'production'
        initial_lifecycle = 'production' if legacy_production else 'staging'
        if legacy_production:
            reason = (body.takeover_exempt_reason or '').strip()
            normal_username = (body.normal_username or body.username or '').strip()
            normal_password = (body.normal_password or body.password or '').strip()
            if len(reason) < 5:
                raise HTTPException(status_code=422, detail='存量设备直接投产必须填写至少 5 个字符的免上收原因。')
            if not normal_username or not normal_password:
                raise HTTPException(status_code=422, detail='存量设备直接投产必须配置普通账号用户名和密码。')

        duplicates = _find_asset_identity_duplicates(conn, body.model_dump())
        if duplicates:
            raise HTTPException(status_code=409, detail=_identity_duplicate_detail(duplicates))

        asset_columns = (
            'id', 'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
            'site_id', 'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
            'u_height', 'planned_start_u', 'management_ip', 'business_ip', 'device_role',
            'vlan', 'uplink_switch', 'uplink_port',
            'status', 'lifecycle_status', 'asset_origin', 'purchase_date', 'warranty_expiry', 'department', 'notes',
            'platform', 'connection_method', 'username', 'password',
            'normal_username', 'normal_password', 'admin_username', 'admin_password',
            'enable_password', 'auth_model',
            'snmp_community', 'snmp_port', 'snmp_credential_id', 'management_port',
            'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
            'ssh_algorithm_profile', 'device_category', 'function', 'zone', 'power_watts',
            'credential_id', 'admin_credential_id',
            'created_at', 'updated_at',
        )
        asset_values = (
            asset_id, body.asset_type, body.asset_tag, body.serial_number, body.vendor,
            body.model, body.hostname, body.site_id, body.rack, body.rack_unit,
            body.rack_id, body.rack_position, body.rack_mount_kind,
            max(1, min(60, body.u_height)), body.planned_start_u,
            body.management_ip, body.business_ip, body.device_role,
            body.vlan, body.uplink_switch, body.uplink_port,
            body.status, initial_lifecycle, asset_origin,
            body.purchase_date, body.warranty_expiry, body.department, body.notes,
            body.platform, body.connection_method,
            body.username, _safe_encrypt(body.password),
            getattr(body, 'normal_username', '') or '',
            _safe_encrypt(getattr(body, 'normal_password', '') or ''),
            getattr(body, 'admin_username', '') or '',
            _safe_encrypt(getattr(body, 'admin_password', '') or ''),
            _safe_encrypt(getattr(body, 'enable_password', '') or ''),
            getattr(body, 'auth_model', '') or 'single',
            _safe_encrypt_snmp_community(body.snmp_community), body.snmp_port,
            body.snmp_credential_id or '', _management_port_for_storage(body),
            body.winrm_enabled, body.winrm_port, body.winrm_auth_mode, body.winrm_tls_mode,
            body.winrm_cert_fingerprint, normalize_ssh_algorithm_profile(body.ssh_algorithm_profile),
            body.device_category,
            getattr(body, 'function', '') or '', getattr(body, 'zone', 'Unknown') or 'Unknown', body.power_watts,
            body.credential_id or '',
            body.admin_credential_id or '',
            now, now
        )
        conn.execute(
            f"INSERT INTO physical_assets ({', '.join(asset_columns)}) "
            f"VALUES ({', '.join('?' for _ in asset_columns)})",
            asset_values,
        )

        # Plan-A: auto-create linked device for managed assets
        device_id = None
        if body.asset_type in ('network_device', 'server'):
            device_id = _create_linked_device(conn, asset_id, body, _user)
            _sync_asset_tags(conn, asset_id, requested_tag_ids)
            if legacy_production:
                conn.execute(
                    "UPDATE devices SET lifecycle_status = 'production', rotation_status = 'exempt', "
                    "is_managed = 0 WHERE id = ?",
                    (device_id,),
                )
            logger.info('Auto-created device %s for asset %s (%s)', device_id, asset_id, body.asset_type)

        if legacy_production:
            conn.execute(
                "UPDATE physical_assets SET credential_governance_mode = 'legacy_exempt', "
                "takeover_exempt_reason = ?, takeover_exempt_at = ?, is_managed = 0 WHERE id = ?",
                ((body.takeover_exempt_reason or '').strip(), now, asset_id),
            )

        try:
            _sync_rack_device_from_asset(conn, asset_id, body, _user)
        except ValueError as e:
            conn.rollback()
            raise HTTPException(status_code=400, detail=str(e))

        _sync_device_type_power(conn, body.vendor, body.model, body.power_watts, body.device_role, body.u_height)

        try:
            replace_asset_web_profiles(conn, asset_id, body.web_profiles)
        except ValueError as exc:
            conn.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        created_row = conn.execute(
            'SELECT * FROM physical_assets WHERE id = ?', (asset_id,)
        ).fetchone()
        _audit_asset_event(
            conn,
            event_type='asset.create',
            summary='Physical asset created',
            user=_user,
            asset_id=asset_id,
            target_name=body.hostname or body.asset_tag,
            after=created_row,
            details={'asset_type': body.asset_type, 'source': 'api'},
        )
        conn.commit()
        import_job_batch_id = None
        if body.asset_type == 'network_device' and device_id:
            enrichment_item = {
                'device_id': device_id,
                'asset_tag': body.asset_tag or '',
                'hostname': body.hostname or '',
                'ip': body.management_ip or '',
                'snmp_configured': bool(snmp_profile_type or body.snmp_community),
                'declared_vendor': declared_identity['vendor'],
                'declared_platform': declared_identity['platform'],
                'declared_model': declared_identity['model'],
                'rack_id': body.rack_id,
                'rack_position': body.rack_position,
                'rack_mount_kind': body.rack_mount_kind,
                'rack_height_u': body.rack_height_u,
                'rack_placement_status': body.rack_placement_status,
                'rack_placement_source': body.rack_placement_source,
                'rack_dimension_status': body.rack_dimension_status,
                'rack_location_note': body.rack_location_note,
                'rack_model_key': body.rack_model_key,
                'planned_start_u': body.planned_start_u,
                'u_height': body.u_height,
                'device_role': body.device_role,
                'power_watts': body.power_watts,
            }
            if background_tasks is not None:
                import_job_batch_id = _create_import_job(_user, prefix='asset-create', total=1)
                background_tasks.add_task(
                    _finish_manual_network_asset_enrichment,
                    enrichment_item,
                    _user,
                    import_job_batch_id,
                )
            else:
                _finish_manual_network_asset_enrichment(enrichment_item, _user)
        else:
            _trigger_asset_monitoring_sync()
        return {
            'id': asset_id,
            'device_id': device_id,
            'legacy_exempt': legacy_production,
            'enrichment_pending': bool(
                body.asset_type == 'network_device'
                and device_id
                and background_tasks is not None
            ),
            **_import_job_response_fields(import_job_batch_id),
        }
    finally:
        conn.close()


# ── Update ───────────────────────────────────────────────────────────

@router.put('/assets/{asset_id}')
def update_asset(asset_id: str, body: AssetUpdate, run_bg_rotate: bool = True, _user=require_role("Operator")):
    conn = get_db_connection()
    try:
        row = conn.execute(
            '''SELECT pa.*, s.tenant_id AS site_tenant_id,
                      COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled
               FROM physical_assets pa
               LEFT JOIN devices d ON d.asset_id = pa.id
               LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, row, 'update')

        production_asset = str(row['lifecycle_status'] or '').strip().lower() == 'production'
        requested_management_ip = getattr(body, 'management_ip', None)
        if production_asset and requested_management_ip is not None:
            if not str(requested_management_ip).strip():
                raise HTTPException(status_code=422, detail='已投产设备的管理 IP 不能为空。')
            if _asset_identity_key(requested_management_ip) != _asset_identity_key(row['management_ip']):
                duplicate_ips = _find_asset_identity_duplicates(
                    conn,
                    {'management_ip': requested_management_ip},
                    exclude_asset_id=asset_id,
                    fields=('management_ip',),
                )
                if duplicate_ips:
                    raise HTTPException(status_code=409, detail=_identity_duplicate_detail(duplicate_ips))

        immutable_changes = []
        for field in _ASSET_IMMUTABLE_AFTER_CREATE_FIELDS:
            requested = getattr(body, field, None)
            if requested is None:
                continue
            # Production inventory corrections are allowed for the discovered
            # hardware model and management address. The management address is
            # checked for uniqueness above and is synced to the linked device.
            if production_asset and field in {'model', 'management_ip'}:
                continue
            stored = row[field]
            unchanged = (
                _asset_identity_key(requested) == _asset_identity_key(stored)
                if field in _ASSET_IDENTITY_FIELDS
                else str(requested or '').strip() == str(stored or '').strip()
            )
            if unchanged:
                setattr(body, field, stored)
            else:
                immutable_changes.append(field)
        if immutable_changes:
            labels = {
                'asset_type': '资产类型',
                'asset_tag': '资产编号',
                'serial_number': '序列号',
                'vendor': '厂商',
                'model': '型号',
                'hostname': '主机名',
                'management_ip': '管理 IP',
                'u_height': '设备高度',
            }
            changed_labels = '、'.join(labels[field] for field in immutable_changes)
            raise HTTPException(
                status_code=422,
                detail=f'资产创建后以下档案字段不可编辑：{changed_labels}。如需更正，请联系管理员执行档案更正。',
            )

        # Resolve the import/client compatibility alias only after the target
        # asset has passed the resource-scope check.  This prevents callers
        # without access to the asset from probing credential names through
        # validation errors.
        snmp_binding_supplied = (
            getattr(body, 'snmp_credential_name', None) is not None
            or getattr(body, 'snmp_credential_id', None) is not None
        )
        requested_snmp_binding = str(
            getattr(body, 'snmp_credential_id', None)
            or getattr(body, 'snmp_credential_name', None)
            or ''
        ).strip()
        current_snmp_binding = str(row['snmp_credential_id'] or '').strip()
        if snmp_binding_supplied and requested_snmp_binding != current_snmp_binding:
            _resolve_snmp_credential_binding(conn, body)
        elif snmp_binding_supplied and not requested_snmp_binding:
            body.snmp_credential_id = ''
        elif not getattr(body, 'snmp_community', None) and getattr(body, 'community', None):
            body.snmp_community = str(body.community or '').strip()

        requested_tag_ids = _resolve_asset_tag_ids(conn, body)

        if body.site_id is not None:
            if str(body.site_id or '').strip() == str(row['site_id'] or '').strip():
                # The asset row has already passed its update-scope check. Keep
                # an unchanged site value canonical without resolving aliases
                # or repeating the site-scope query on ordinary edits.
                body.site_id = row['site_id']
            else:
                try:
                    body.site_id = resolve_canonical_site_id(conn, body.site_id)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc))
                _enforce_asset_site_scope(conn, _user, body.site_id, 'update')

        # Normalize and validate bound credential references before any
        # lifecycle checks or asset writes. This also refreshes the local
        # compatibility cache from the authoritative vault row.
        if _asset_credential_input_changed(row, body):
            _pre_resolve_credential(conn, body)

        effective_vendor = body.vendor if body.vendor is not None else row['vendor']
        effective_asset_type = body.asset_type if body.asset_type is not None else row['asset_type']
        effective_platform = body.platform if body.platform is not None else row['platform']
        normalized_platform = _normalize_asset_platform(
            effective_vendor,
            effective_platform,
            effective_asset_type,
        )
        if normalized_platform != effective_platform or body.platform is not None or body.vendor is not None:
            body.platform = normalized_platform

        # Detect lifecycle transition for auto password rotation
        old_lifecycle = row['lifecycle_status'] if 'lifecycle_status' in row.keys() else 'staging'
        new_lifecycle = body.lifecycle_status if body.lifecycle_status is not None else old_lifecycle
        transitioning_to_production = (new_lifecycle == 'production' and old_lifecycle != 'production')
        legacy_exempt = transitioning_to_production and body.production_mode == 'legacy_exempt'
        if legacy_exempt and (row['asset_origin'] or 'new') != 'legacy':
            raise HTTPException(status_code=422, detail='只有标记为存量设备的资产才能使用免上收投产。')

        # ── Pre-flight: block production transition if onboarding not complete ──
        if transitioning_to_production and row['asset_type'] in ('network_device', 'server'):
            device_row = conn.execute(
                'SELECT id, onboarding_status, username, password, ip_address, '
                'normal_username, normal_password, admin_username, admin_password, auth_model, '
                'credential_source, credential_id, vault_path '
                'FROM devices WHERE asset_id = ?',
                (asset_id,)
            ).fetchone()
            if not device_row:
                raise HTTPException(
                    status_code=422,
                    detail='投产前请先完成设备关联与口令上收准备，当前资产缺少关联设备记录。'
                )
            if device_row:
                device_row = dict(device_row)
                ob_status = device_row['onboarding_status'] or 'pending_credentials'
                if ob_status not in ('verified', 'active'):
                    status_labels = {
                        'pending_credentials': '待设置凭据',
                        'credentials_set': '待验证连通性',
                    }
                    hint = status_labels.get(ob_status, ob_status)
                    raise HTTPException(
                        status_code=422,
                        detail=f'投产前请先完成口令上手流程（当前状态: {hint}）。请在设备详情中完成凭据设置与连通性验证。'
                    )
                # Also check credentials exist - merge values from request body
                # (body may carry new username/password that hasn't been persisted yet)
                from services.vault_service import resolve_device_credentials
                creds = resolve_device_credentials(device_row)

                auth_model = getattr(body, 'auth_model', None) or device_row.get('auth_model', 'single')

                ip = (getattr(body, 'management_ip', None) or device_row.get('ip_address', '') or '').strip()

                missing = []
                if not ip:
                    missing.append('管理IP')

                if legacy_exempt:
                    reason = (body.takeover_exempt_reason or '').strip()
                    if len(reason) < 5:
                        raise HTTPException(status_code=422, detail='存量设备免上收投产必须填写至少 5 个字符的豁免原因。')
                    normal_username = (
                        getattr(body, 'normal_username', None)
                        or creds.get('normal_username')
                        or creds.get('username')
                        or ''
                    ).strip()
                    normal_password = (
                        getattr(body, 'normal_password', None)
                        or creds.get('normal_password')
                        or creds.get('password')
                        or ''
                    ).strip()
                    if not normal_username: missing.append('普通用户名')
                    if not normal_password: missing.append('普通密码')
                elif auth_model == 'dual':
                    # For dual mode: body password fields take priority; if left blank (edit mode),
                    # fall back to existing DB values. Also accept legacy/resolved 'password' field as fallback
                    # for both normal and admin passwords so old single-mode records don't block production transition.
                    n_uname = (getattr(body, 'normal_username', None) or creds.get('normal_username') or creds.get('username') or '').strip()
                    n_pwd_body = getattr(body, 'normal_password', None)
                    n_pwd = (n_pwd_body if n_pwd_body else None) or \
                            creds.get('normal_password') or \
                            creds.get('password') or ''
                    n_pwd = n_pwd.strip()

                    a_uname = (getattr(body, 'admin_username', None) or creds.get('admin_username') or creds.get('username') or '').strip()
                    a_pwd_body = getattr(body, 'admin_password', None)
                    a_pwd = (a_pwd_body if a_pwd_body else None) or \
                            creds.get('admin_password') or \
                            creds.get('password') or ''
                    a_pwd = a_pwd.strip()

                    if not n_uname: missing.append('普通用户名')
                    if not n_pwd:   missing.append('普通密码')
                    if not a_uname: missing.append('特权用户名')
                    if not a_pwd:   missing.append('特权密码')
                else:
                    uname = (getattr(body, 'username', None) or creds.get('username') or '').strip()
                    pwd_body = getattr(body, 'password', None)
                    pwd = (pwd_body if pwd_body else None) or \
                          creds.get('password') or ''
                    pwd = pwd.strip()
                    if not uname: missing.append('用户名')
                    if not pwd:   missing.append('密码')

                if missing:
                    raise HTTPException(
                        status_code=422,
                        detail=f'投产前请先配置设备凭据（缺少: {", ".join(missing)}）'
                    )

        updates = []
        params = []
        changed_fields: set[str] = set()
        updatable = [
            'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
            'site_id', 'rack', 'rack_unit', 'u_height', 'planned_start_u', 'management_ip', 'business_ip', 'device_role',
            'vlan', 'uplink_switch', 'uplink_port',
            'status', 'lifecycle_status', 'asset_origin', 'purchase_date', 'warranty_expiry', 'department', 'notes',
            'platform', 'connection_method', 'username', 'password',
            'normal_username', 'normal_password', 'admin_username', 'admin_password', 'enable_password', 'auth_model',
            'snmp_community', 'snmp_port', 'management_port', 'device_category', 'function', 'zone', 'power_watts', 'credential_id', 'admin_credential_id', 'snmp_credential_id',
            'ssh_algorithm_profile',
            'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint'
        ]
        for field in updatable:
            val = getattr(body, field, None)
            if val is not None:
                if field == 'snmp_credential_id':
                    val = str(val or '').strip()
                if field == 'lifecycle_status' and transitioning_to_production:
                    continue
                if field in ('password', 'normal_password', 'admin_password', 'enable_password', 'snmp_community'):
                    # Empty string = "keep existing" — skip the update
                    if val != '':
                        updates.append(f'{field} = ?')
                        params.append(_safe_encrypt(val))
                        changed_fields.add(field)
                else:
                    if field in row.keys() and val == row[field]:
                        continue
                    updates.append(f'{field} = ?')
                    params.append(_safe_encrypt_snmp_community(val) if field == 'snmp_community' else val)
                    changed_fields.add(field)

        if 'serial_number' in changed_fields:
            updates.append('serial_number_source = ?')
            params.append('operator' if str(body.serial_number or '').strip() else '')
            changed_fields.add('serial_number_source')

        if body.snmp_collection_enabled is not None:
            current_snmp_enabled = bool(row['snmp_collection_enabled']) if 'snmp_collection_enabled' in row.keys() else True
            if bool(body.snmp_collection_enabled) != current_snmp_enabled:
                changed_fields.add('snmp_collection_enabled')

        if body.snmp_optical_power_mode is not None:
            from services.collection_plan_service import parse_collection_policy

            linked = conn.execute(
                'SELECT id, collection_policy_json FROM devices WHERE asset_id = ? FOR UPDATE',
                (asset_id,),
            ).fetchone()
            if not linked:
                raise HTTPException(status_code=409, detail='资产尚未关联采集设备')
            policy = parse_collection_policy(linked['collection_policy_json'])
            previous_policy = dict(policy)
            if body.snmp_optical_power_mode == 'auto':
                policy.pop('snmp_optical_power', None)
            else:
                policy['snmp_optical_power'] = body.snmp_optical_power_mode == 'on'
            if policy != previous_policy:
                conn.execute(
                    'UPDATE devices SET collection_policy_json = ? WHERE id = ?',
                    (json.dumps(policy, ensure_ascii=False), linked['id']),
                )
                changed_fields.add('snmp_optical_power_mode')

        placement_fields = (
            'rack_id', 'rack_position', 'rack_mount_kind', 'rack_height_u',
            'rack_placement_status', 'rack_placement_source', 'rack_dimension_status',
            'rack_location_note', 'rack_model_key',
        )
        changed_placement_fields = {
            field for field in placement_fields
            if getattr(body, field, None) is not None
            and (field not in row.keys() or getattr(body, field) != row[field])
        }
        should_sync_rack = bool(changed_fields & _ASSET_RACK_SYNC_FIELDS) or bool(changed_placement_fields)
        should_sync_device = bool(changed_fields & _ASSET_DEVICE_SYNC_FIELDS)
        should_sync_device_type = bool(changed_fields & _ASSET_DEVICE_TYPE_FIELDS)
        should_sync_monitoring = bool(changed_fields & _ASSET_MONITORING_SYNC_FIELDS)

        if legacy_exempt:
            exempt_reason = (body.takeover_exempt_reason or '').strip()
            exempt_at = _utc_now()
            if updates:
                updates.append('updated_at = ?')
                params.extend([exempt_at, asset_id])
                conn.execute(f"UPDATE physical_assets SET {', '.join(updates)} WHERE id = ?", tuple(params))
                if should_sync_device_type:
                    _sync_device_type_power(
                        conn,
                        body.vendor if body.vendor is not None else row['vendor'],
                        body.model if body.model is not None else row['model'],
                        body.power_watts if body.power_watts is not None else row['power_watts'],
                        body.device_role if body.device_role is not None else row['device_role'],
                        body.u_height if body.u_height is not None else row['u_height'],
                    )
                if should_sync_rack:
                    try:
                        merged_row = {**dict(row), **body.model_dump(exclude_unset=True)}
                        _sync_rack_device_from_asset(
                            conn,
                            asset_id,
                            merged_row,
                            _user,
                            sync_device_type=False,
                        )
                    except ValueError as exc:
                        conn.rollback()
                        raise HTTPException(status_code=400, detail=str(exc))
            if should_sync_device and row['asset_type'] in ('network_device', 'server'):
                _sync_device_from_asset(conn, asset_id, body, changed_fields)
            conn.execute(
                "UPDATE physical_assets SET lifecycle_status = 'production', is_managed = 0, "
                "credential_governance_mode = 'legacy_exempt', takeover_exempt_reason = ?, "
                "takeover_exempt_at = ?, takeover_error = '', updated_at = ? WHERE id = ?",
                (exempt_reason, exempt_at, exempt_at, asset_id),
            )
            conn.execute(
                "UPDATE devices SET lifecycle_status = 'production', rotation_status = 'exempt', "
                "is_managed = 0, takeover_error = '' WHERE asset_id = ?",
                (asset_id,),
            )
            if body.web_profiles is not None:
                try:
                    replace_asset_web_profiles(conn, asset_id, body.web_profiles)
                except ValueError as exc:
                    conn.rollback()
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            _sync_asset_tags(conn, asset_id, requested_tag_ids)
            updated_row = conn.execute(
                'SELECT * FROM physical_assets WHERE id = ?', (asset_id,)
            ).fetchone()
            _audit_asset_event(
                conn,
                event_type='asset.update',
                summary='Physical asset updated',
                user=_user,
                asset_id=asset_id,
                target_name=updated_row['hostname'] if updated_row else asset_id,
                before=row,
                after=updated_row,
                details={
                    'source': 'api',
                    'legacy_exempt': True,
                    **({'snmp_collection_enabled': bool(body.snmp_collection_enabled)}
                       if 'snmp_collection_enabled' in changed_fields else {}),
                },
            )
            conn.commit()
            if should_sync_monitoring:
                _trigger_asset_monitoring_sync()
            return {
                'ok': True,
                'password_rotated': False,
                'rotation_pending': False,
                'rotation_detail': None,
                'lifecycle_reverted': False,
                'legacy_exempt': True,
            }

        rotation_result = None
        if updates or transitioning_to_production or should_sync_device:
            if updates:
                updates.append('updated_at = ?')
                params.append(_utc_now())
                params.append(asset_id)
                conn.execute(f"UPDATE physical_assets SET {', '.join(updates)} WHERE id = ?", tuple(params))

            if should_sync_device_type:
                _sync_device_type_power(
                    conn,
                    body.vendor if body.vendor is not None else row['vendor'],
                    body.model if body.model is not None else row['model'],
                    body.power_watts if body.power_watts is not None else row['power_watts'],
                    body.device_role if body.device_role is not None else row['device_role'],
                    body.u_height if body.u_height is not None else row['u_height'],
                )

            if should_sync_rack:
                try:
                    merged_row = {**dict(row), **body.model_dump(exclude_unset=True)}
                    _sync_rack_device_from_asset(
                        conn,
                        asset_id,
                        merged_row,
                        _user,
                        sync_device_type=False,
                    )
                except ValueError as e:
                    conn.rollback()
                    raise HTTPException(status_code=400, detail=str(e))

            # Plan-A: sync basic info to linked device
            current_type = body.asset_type if body.asset_type is not None else row['asset_type']
            if should_sync_device and current_type in ('network_device', 'server'):
                _sync_device_from_asset(conn, asset_id, body, changed_fields)
                # Also sync lifecycle_status to linked device
                if 'lifecycle_status' in changed_fields and not transitioning_to_production:
                    conn.execute(
                        'UPDATE devices SET lifecycle_status = ? WHERE asset_id = ?',
                        (body.lifecycle_status, asset_id)
                    )

            # Normal edits stay in one transaction. A production transition is
            # committed before its background rotation starts reading state.
            if transitioning_to_production:
                conn.commit()


            # Auto-rotate default password when transitioning to production
            # Run in background thread to avoid blocking HTTP response (~8-10s SSH)
            if transitioning_to_production:
                device_row = conn.execute(
                    'SELECT id FROM devices WHERE asset_id = ?', (asset_id,)
                ).fetchone()
                if device_row:
                    _device_id = device_row['id'] if isinstance(device_row, dict) else device_row[0]
                    # Mark rotation pending immediately
                    conn.execute(
                        "UPDATE devices SET rotation_status = 'rotating' WHERE id = ?",
                        (_device_id,)
                    )
                    conn.commit()

                    def _bg_rotate(dev_id: str, a_id: str, old_lc: str):
                        try:
                            from services.password_rotation_service import rotate_password
                            # Fetch current device state to check auth_model and management_port
                            bg_conn_init = get_db_connection()
                            try:
                                dev_state = bg_conn_init.execute('SELECT auth_model, hostname FROM devices WHERE id = ?', (dev_id,)).fetchone()
                            finally:
                                bg_conn_init.close()

                            auth_model = dev_state['auth_model'] if dev_state else 'single'
                            hostname = dev_state['hostname'] if dev_state else dev_id

                            # Start the atomic takeover sequence.
                            logger.info(f"[Takeover] Starting Admin role for {hostname}")
                            admin_result = rotate_password(dev_id, role='admin')
                            if not admin_result or not admin_result.get('success'):
                                raise Exception(f"特权账号改密失败: {admin_result.get('message') if admin_result else '连接超时'}")
                            logger.info(f"[Takeover] Admin role success for {hostname}")

                            if auth_model == 'dual':
                                logger.info(f"[Takeover] Starting Normal role for {hostname}")
                                normal_result = rotate_password(dev_id, role='normal')
                                if not normal_result or not normal_result.get('success'):
                                    raise Exception(f"普通账号改密失败: {normal_result.get('message') if normal_result else '连接超时'}")
                                logger.info(f"[Takeover] Normal role success for {hostname}")

                            logger.info(f"[Takeover] Takeover success for {hostname}. Transitioning to production.")
                            # SUCCESS: Commit lifecycle change and clear errors
                            bg_conn = get_db_connection()
                            try:
                                bg_conn.execute(
                                    "UPDATE devices SET rotation_status = 'completed', onboarding_status = 'active', lifecycle_status = 'production', status = 'online', is_managed = 1, takeover_error = '' WHERE id = ?",
                                    (dev_id,)
                                )
                                tag_service.sync_device_status_tag(bg_conn, dev_id, 'online')
                                bg_conn.execute(
                                    "UPDATE physical_assets SET lifecycle_status = 'production', is_managed = 1, takeover_error = '' WHERE id = ?",
                                    (a_id,)
                                )
                                bg_conn.commit()
                            finally:
                                bg_conn.close()

                        except Exception as e:
                            err_msg = str(e)
                            logger.error(f"[Takeover] FAILED for {dev_id}: {err_msg}")
                            try:
                                bg_conn_fail = get_db_connection()
                                # Rollback lifecycle status on failure
                                bg_conn_fail.execute(
                                    "UPDATE devices SET rotation_status = 'failed', lifecycle_status = ?, takeover_error = ? WHERE id = ?",
                                    (old_lc, err_msg, dev_id)
                                )
                                bg_conn_fail.execute(
                                    'UPDATE physical_assets SET lifecycle_status = ?, takeover_error = ? WHERE id = ?',
                                    (old_lc, err_msg, a_id)
                                )
                                bg_conn_fail.commit()
                                bg_conn_fail.close()
                            except Exception:
                                pass

                    if run_bg_rotate:
                        threading.Thread(
                            target=_bg_rotate,
                            args=(_device_id, asset_id, old_lifecycle),
                            daemon=True,
                        ).start()
                    rotation_result = {'pending': True}

        if requested_tag_ids is not None:
            _sync_asset_tags(conn, asset_id, requested_tag_ids)

        if body.web_profiles is not None:
            try:
                replace_asset_web_profiles(conn, asset_id, body.web_profiles)
            except ValueError as exc:
                conn.rollback()
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        updated_row = conn.execute(
            'SELECT * FROM physical_assets WHERE id = ?', (asset_id,)
        ).fetchone()
        _audit_asset_event(
            conn,
            event_type='asset.update',
            summary='Physical asset updated',
            user=_user,
            asset_id=asset_id,
            target_name=updated_row['hostname'] if updated_row else asset_id,
            before=row,
            after=updated_row,
            details={
                'source': 'api',
                'production_transition': transitioning_to_production,
                **({'snmp_collection_enabled': bool(body.snmp_collection_enabled)}
                   if 'snmp_collection_enabled' in changed_fields else {}),
            },
        )
        # If no earlier branch committed this update, the audit row and all
        # asset mutations are committed together.  A second commit is safe
        # for the legacy path and keeps the function's existing contract.
        conn.commit()
        if should_sync_monitoring:
            _trigger_asset_monitoring_sync()
        return {
            'ok': True,
            'password_rotated': rotation_result is not None and rotation_result.get('success', False),
            'rotation_pending': rotation_result is not None and rotation_result.get('pending', False),
            'rotation_detail': rotation_result.get('message', '') if rotation_result and not rotation_result.get('pending') else None,
            'lifecycle_reverted': rotation_result is not None and not rotation_result.get('success', False) and not rotation_result.get('pending', False),
        }
    finally:
        conn.close()


# ── Delete ───────────────────────────────────────────────────────────

def _delete_asset_in_connection(conn, asset_id: str, user) -> str | None:
    row = conn.execute(
        '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
           FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
          WHERE pa.id = ?''',
        (asset_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Asset not found')
    _enforce_asset_row_scope(user, row, 'delete')
    deleted_device_id = _delete_linked_device(conn, asset_id)

    # Remove rack placements through the canonical placement service so the
    # asset projection is cleared and the rack layout revision is bumped.
    rack_device_rows = conn.execute(
        'SELECT id FROM rack_devices WHERE asset_id = ?', (asset_id,)
    ).fetchall()
    if rack_device_rows:
        from services import rack_service
        for rack_device_row in rack_device_rows:
            rack_service.delete_rack_device(conn, rack_device_row['id'], commit=False)

    # Preserve PAM audit history while invalidating tokens tied to this asset.
    now_iso = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')
    conn.execute(
        "UPDATE pam_sessions SET archived = 1, updated_at = ? WHERE asset_id = ?",
        (now_iso, asset_id),
    )
    conn.execute(
        "UPDATE pam_access_requests SET updated_at = ? WHERE asset_id = ?",
        (now_iso, asset_id),
    )
    conn.execute('DELETE FROM pam_session_tokens WHERE asset_id = ?', (asset_id,))
    _cleanup_telemetry_fk_references(conn, asset_id=asset_id)
    conn.execute('DELETE FROM physical_assets WHERE id = ?', (asset_id,))
    _audit_asset_event(
        conn,
        event_type='asset.delete',
        summary='Physical asset deleted',
        user=user,
        asset_id=asset_id,
        target_name=asset_id,
        before=row,
        details={'source': 'api'},
    )
    return deleted_device_id


def _trigger_asset_monitoring_sync() -> None:
    try:
        from services.collector_sync_service import trigger_async_monitoring_sync
        trigger_async_monitoring_sync()
    except Exception:
        pass


# ── Import background job tracking (review #28) ─────────────────────

_IMPORT_ENROLLMENT_OK_STATUSES = frozenset({
    'added_and_bound',
    'profile_updated_and_bound',
    'found_after_retry_and_bound',
    'profile_updated_after_retry_and_bound',
    'local_snmp',
})


def _create_import_job(
    user,
    batch_id: str | None = None,
    *,
    prefix: str = 'asset-import',
    total: int = 0,
) -> str | None:
    """Persist a ``pending`` enrichment job; returns None instead of raising."""
    try:
        from services import asset_import_job_service

        job_id = batch_id or asset_import_job_service.new_batch_id(prefix)
        tenant_id = tenant_id_for_write(user=user if isinstance(user, dict) else None)
        created_by = (
            str(user.get('username') or user.get('id') or '') if isinstance(user, dict) else ''
        )
        if asset_import_job_service.create_job(
            job_id, tenant_id=tenant_id, created_by=created_by or None, total=total,
        ):
            return job_id
    except Exception:  # noqa: BLE001
        logger.warning('Asset import job could not be created', exc_info=True)
    return None


def _import_job_response_fields(job_batch_id: str | None) -> dict:
    if not job_batch_id:
        return {'batch_id': None, 'import_job': None}
    return {'batch_id': job_batch_id, 'import_job': {'batch_id': job_batch_id, 'status': 'pending'}}


def _import_identity_result_ok(item: dict, output) -> bool:
    if isinstance(output, BaseException) or not isinstance(output, dict):
        return False
    status = str(output.get('status') or '')
    if item.get('refresh_existing'):
        return bool(status) and 'fail' not in status
    return bool(output.get('detected_vendor')) or status == 'identified'


def _finish_manual_network_asset_enrichment(item: dict, actor, job_batch_id: str | None = None) -> None:
    """Run the same post-commit network-device enrichment used by imports."""
    import asyncio

    progress = None
    outcome: dict = {'created': 1}
    if job_batch_id:
        try:
            from services.asset_import_job_service import ImportJobProgress

            progress = ImportJobProgress(job_batch_id)
            progress.expect(item.get('device_id'), 'enrollment')
            progress.expect(item.get('device_id'), 'identification')
            progress.start()
        except Exception:  # noqa: BLE001
            logger.warning('Asset import job %s could not start', job_batch_id, exc_info=True)
            progress = None

    def _record(stage: str, ok: bool) -> None:
        if progress is None:
            return
        try:
            progress.record(item.get('device_id'), stage, ok)
        except Exception:  # noqa: BLE001
            logger.debug('Asset import job progress update failed', exc_info=True)

    async def _enrich_device() -> None:
        try:
            from services.librenms_enrollment_service import enroll_imported_network_device

            result = await enroll_imported_network_device(item['device_id'], actor=actor)
            logger.info(
                'Manual asset LibreNMS enrollment finished for device %s (%s)',
                item['device_id'],
                str(result.get('status') or 'unknown'),
            )
            enrollment_status = str(result.get('status') or 'api_failed')
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                'Manual asset LibreNMS enrollment failed for device %s (%s)',
                item['device_id'],
                type(exc).__name__,
            )
            enrollment_status = 'api_failed'
            result = {'message': f'LibreNMS 纳管异常（{type(exc).__name__}）'}
        enrollment_ok = enrollment_status in _IMPORT_ENROLLMENT_OK_STATUSES
        outcome['librenms_enrollment'] = {
            'total': 1,
            'succeeded': int(enrollment_ok and enrollment_status != 'local_snmp'),
            'local_snmp': int(enrollment_status == 'local_snmp'),
            'failed': int(not enrollment_ok),
            'failed_items': [] if enrollment_ok else [{
                **{key: item.get(key) for key in ('device_id', 'hostname', 'ip')},
                'status': enrollment_status,
                'message': str((result or {}).get('message') or ''),
            }],
        }
        _record('enrollment', enrollment_ok)

        try:
            from services.snmp_import_identification_service import identify_imported_device

            result = await identify_imported_device(item, asyncio.Semaphore(1))
            if result.get('status') == 'identified':
                result['rack_sync'] = _sync_enriched_asset_rack_device(item, actor)
            logger.info(
                'Manual asset SNMP identification finished for device %s (%s)',
                item['device_id'],
                str(result.get('status') or 'unknown'),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                'Manual asset SNMP identification failed for device %s (%s)',
                item['device_id'],
                type(exc).__name__,
            )
            result = {'status': 'identification_failed', 'message': 'SNMP 身份识别失败，资产已保存'}
        if not isinstance(result, dict):
            result = {'status': 'identification_failed', 'message': 'SNMP 身份识别未返回结果'}
        identity_ok = _import_identity_result_ok(item, result)
        hostname_result = result.get('hostname_sync')
        if isinstance(hostname_result, dict):
            hostname_ok = hostname_result.get('status') != 'failed'
            outcome['hostname_sync'] = {
                'total': 1,
                'succeeded': int(hostname_ok),
                'failed': int(not hostname_ok),
                'failed_items': [] if hostname_ok else [{
                    **{key: item.get(key) for key in ('device_id', 'ip')},
                    'error': hostname_result.get('error') or '',
                }],
            }
        outcome['snmp_identification'] = {
            'total': 1,
            'identified': int(identity_ok),
            'unresolved': int(not identity_ok),
            'items': [{
                **{key: item.get(key) for key in ('device_id', 'hostname', 'ip')},
                **{key: value for key, value in result.items() if key not in {'hostname_sync', 'rack_sync'}},
            }],
        }
        _record('identification', identity_ok)

    try:
        asyncio.run(_enrich_device())
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            'Manual asset post-commit enrichment failed for device %s (%s)',
            item.get('device_id') or '',
            type(exc).__name__,
        )
        if progress is not None:
            try:
                progress.fail(exc)
            except Exception:  # noqa: BLE001
                logger.warning('Asset import job %s failure could not be saved', job_batch_id, exc_info=True)
            progress = None
    finally:
        _trigger_asset_monitoring_sync()
    if progress is not None:
        try:
            from services.asset_import_job_service import summarize_import_response

            progress.finish(summarize_import_response(outcome, progress.counts(final=True)))
        except Exception:  # noqa: BLE001
            logger.warning('Asset import job %s result could not be saved', job_batch_id, exc_info=True)


@router.post('/assets/batch-delete')
def batch_delete_assets(body: BatchAssetDeleteRequest, _user=require_role("Administrator")):
    conn = get_db_connection()
    deleted_ids: list[str] = []
    deleted_device_ids: list[str] = []
    failed_items: list[dict[str, str]] = []
    try:
        for index, asset_id in enumerate(body.asset_ids, start=1):
            savepoint = f'asset_batch_delete_{index}'
            conn.execute(f'SAVEPOINT {savepoint}')
            try:
                deleted_device_id = _delete_asset_in_connection(conn, asset_id, _user)
                conn.execute(f'RELEASE SAVEPOINT {savepoint}')
                deleted_ids.append(asset_id)
                if deleted_device_id:
                    deleted_device_ids.append(deleted_device_id)
            except HTTPException as exc:
                conn.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
                conn.execute(f'RELEASE SAVEPOINT {savepoint}')
                detail = exc.detail
                message = detail.get('message') if isinstance(detail, dict) else detail
                failed_items.append({
                    'asset_id': asset_id,
                    'message': str(message or '删除失败'),
                })
            except Exception as exc:  # noqa: BLE001
                conn.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
                conn.execute(f'RELEASE SAVEPOINT {savepoint}')
                logger.exception('Asset batch delete failed for asset %s', asset_id)
                failed_items.append({
                    'asset_id': asset_id,
                    'message': str(exc) if isinstance(exc, ValueError) else '删除失败，请稍后重试',
                })

        conn.commit()
        _invalidate_deleted_device_snmp_result_cache(deleted_device_ids)
        if deleted_ids:
            _trigger_asset_monitoring_sync()
        return {
            'ok': True,
            'deleted': len(deleted_ids),
            'deleted_ids': deleted_ids,
            'failed': len(failed_items),
            'failed_items': failed_items,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post('/assets/batch-snmp-sync')
def batch_snmp_sync_assets(
    body: BatchAssetSnmpSyncRequest,
    _user=require_role("Operator"),
):
    """Retry SNMP hostname/model synchronization for selected network assets."""
    asset_ids = list(dict.fromkeys(str(asset_id).strip() for asset_id in body.asset_ids if str(asset_id).strip()))
    if not asset_ids:
        raise HTTPException(status_code=422, detail='请选择至少一台设备')

    targets: list[dict] = []
    results: list[dict] = []
    conn = get_db_connection()
    try:
        for asset_id in asset_ids:
            row = conn.execute(
                '''SELECT pa.*, s.tenant_id AS site_tenant_id,
                          d.id AS linked_device_id, d.hostname AS device_hostname,
                          d.ip_address AS device_ip, d.vendor AS device_vendor, d.model AS device_model,
                          d.platform AS device_platform, d.snmp_credential_id AS device_snmp_credential_id,
                          d.snmp_community AS device_snmp_community
                     FROM physical_assets pa
                     LEFT JOIN sites s ON s.id = pa.site_id
                     LEFT JOIN devices d ON d.asset_id = pa.id
                    WHERE pa.id = ?''',
                (asset_id,),
            ).fetchone()
            if not row:
                results.append({
                    'asset_id': asset_id,
                    'device_id': '',
                    'hostname': '',
                    'management_ip': '',
                    'status': 'failed',
                    'message': '资产不存在或已删除',
                    'hostname_sync': {'status': 'failed', 'hostname': '', 'error': '资产不存在或已删除'},
                    'detected_model': '',
                    'synced_model': '',
                    'model_source': '',
                    'rack_sync': {'status': 'skipped', 'message': '未执行机柜同步'},
                })
                continue

            asset = dict(row)
            # Validate all selected rows before any network request begins. A
            # single out-of-scope item therefore cannot cause partial probing.
            _enforce_asset_row_scope(_user, asset, 'update')
            device_id = str(asset.get('linked_device_id') or '').strip()
            hostname = str(asset.get('hostname') or asset.get('device_hostname') or '').strip()
            management_ip = str(asset.get('management_ip') or asset.get('device_ip') or '').strip()
            if asset.get('asset_type') != 'network_device':
                results.append({
                    'asset_id': asset_id,
                    'device_id': device_id,
                    'hostname': hostname,
                    'management_ip': management_ip,
                    'status': 'skipped',
                    'message': '仅支持同步网络设备',
                    'hostname_sync': {'status': 'skipped', 'hostname': '', 'error': '仅支持同步网络设备'},
                    'detected_model': '',
                    'synced_model': '',
                    'model_source': '',
                    'rack_sync': {'status': 'skipped', 'message': '未执行机柜同步'},
                })
                continue
            if not device_id:
                results.append({
                    'asset_id': asset_id,
                    'device_id': '',
                    'hostname': hostname,
                    'management_ip': management_ip,
                    'status': 'skipped',
                    'message': '资产尚未关联网络设备记录',
                    'hostname_sync': {'status': 'skipped', 'hostname': '', 'error': '设备记录不存在'},
                    'detected_model': '',
                    'synced_model': '',
                    'model_source': '',
                    'rack_sync': {'status': 'skipped', 'message': '未执行机柜同步'},
                })
                continue

            targets.append({
                'device_id': device_id,
                'asset_id': asset_id,
                'asset_tag': str(asset.get('asset_tag') or ''),
                'hostname': hostname,
                'ip': management_ip,
                'snmp_configured': bool(
                    asset.get('snmp_credential_id')
                    or asset.get('snmp_community')
                    or asset.get('device_snmp_credential_id')
                    or asset.get('device_snmp_community')
                ),
                'declared_vendor': str(asset.get('vendor') or asset.get('device_vendor') or ''),
                'declared_platform': str(asset.get('platform') or asset.get('device_platform') or ''),
                # Keep a model already present in the inventory. Operators
                # can clear it before retrying MIB discovery if it needs repair.
                'declared_model': str(asset.get('model') or asset.get('device_model') or ''),
                'audit_before': asset,
                'rack_id': asset.get('rack_id'),
                'rack_position': asset.get('rack_position'),
                'rack_mount_kind': asset.get('rack_mount_kind'),
                'rack_height_u': asset.get('rack_height_u'),
                'rack_placement_status': asset.get('rack_placement_status'),
                'rack_placement_source': asset.get('rack_placement_source'),
                'rack_dimension_status': asset.get('rack_dimension_status'),
                'rack_location_note': asset.get('rack_location_note'),
                'rack_model_key': asset.get('rack_model_key'),
                'planned_start_u': asset.get('planned_start_u'),
                'u_height': asset.get('u_height'),
                'device_role': asset.get('device_role'),
                'power_watts': asset.get('power_watts'),
            })
    finally:
        conn.close()

    async_outputs: list[dict] = []
    if targets:
        import asyncio

        from services.snmp_import_identification_service import identify_imported_device

        async def _identify_one(item: dict, identity_semaphore, model_semaphore) -> dict:
            try:
                result = await identify_imported_device(item, identity_semaphore, model_semaphore)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    'Manual asset SNMP identity sync failed for device %s (%s)',
                    item['device_id'],
                    type(exc).__name__,
                )
                result = {
                    'device_id': item['device_id'],
                    'hostname': item.get('hostname') or '',
                    'ip': item.get('ip') or '',
                    'status': 'identification_failed',
                    'message': 'SNMP 同步暂时失败，请检查设备连通性和凭据后重试',
                    'hostname_sync': {
                        'status': 'failed',
                        'hostname': '',
                        'error': 'SNMP 同步暂时失败',
                    },
                }
            return result

        async def _identify_selected_devices() -> list[dict]:
            identity_semaphore = asyncio.Semaphore(min(5, len(targets)))
            model_semaphore = asyncio.Semaphore(_import_model_probe_concurrency())  # review #28
            return await asyncio.gather(
                *(
                    _identify_one(item, identity_semaphore, model_semaphore)
                    for item in targets
                )
            )

        async_outputs = asyncio.run(_identify_selected_devices())

    results_by_asset: dict[str, dict] = {}
    for item, identity_result in zip(targets, async_outputs):
        hostname_sync = dict(identity_result.get('hostname_sync') or {})
        identity_status = str(identity_result.get('status') or 'identification_failed')
        detected_model = str(identity_result.get('detected_model') or '').strip()
        synced_model = str(identity_result.get('synced_model') or '').strip()
        model_value = synced_model or detected_model
        model_source = str(identity_result.get('model_source') or '')
        model_refreshed = bool(model_value and model_source in {'entity_mib', 'vendor_mib'})
        hostname_synced = str(hostname_sync.get('status') or '') == 'synced'

        rack_sync = (
            _sync_enriched_asset_rack_device(item, _user)
            if identity_status == 'identified'
            else {'status': 'skipped', 'message': '设备身份未识别，机柜型号未更新'}
        )
        if identity_status == 'collection_disabled':
            sync_status = 'skipped'
        elif identity_status == 'identified' and hostname_synced and model_refreshed:
            sync_status = 'synced'
        elif hostname_synced or model_refreshed or identity_status == 'identified':
            sync_status = 'partial'
        else:
            sync_status = 'failed'

        if sync_status == 'synced':
            message = '主机名和型号已同步'
        elif sync_status == 'partial' and hostname_synced and not model_refreshed:
            message = (
                '主机名已同步，本次未获取到新型号，当前型号已保留'
                if model_value
                else '主机名已同步，但未获取到型号；可检查设备 SNMP 型号表后重试'
            )
        elif sync_status == 'partial' and model_value and not hostname_synced:
            host_error = str(hostname_sync.get('error') or '').strip()
            model_message = '型号已同步' if model_refreshed else '本次未获取到新型号，当前型号已保留'
            message = model_message + '，主机名未同步' + (f'：{host_error}' if host_error else '')
        else:
            message = str(identity_result.get('message') or 'SNMP 同步失败，请检查凭据和设备连通性后重试')

        response_item = {
            'asset_id': item['asset_id'],
            'device_id': item['device_id'],
            'hostname': str(hostname_sync.get('hostname') or identity_result.get('hostname') or item['hostname']),
            'management_ip': str(identity_result.get('ip') or item['ip']),
            'status': sync_status,
            'message': message,
            'hostname_sync': hostname_sync,
            'detected_model': detected_model,
            'synced_model': synced_model,
            'model_source': model_source,
            'rack_sync': rack_sync,
            'serial_sync': dict(identity_result.get('serial_sync') or {}),
        }
        serial_sync = response_item['serial_sync']
        if serial_sync.get('status') in {'synced', 'partial'} and serial_sync.get('members_count'):
            response_item['message'] += f"；已采集 {serial_sync['members_count']} 个机箱 SN"
            if sync_status == 'failed':
                sync_status = 'partial'
                response_item['status'] = sync_status
        elif serial_sync.get('status') in {'failed', 'conflict', 'partial', 'superseded'}:
            response_item['message'] += '；' + str(serial_sync.get('message') or '整机 SN 未完整同步')
            if sync_status == 'synced':
                sync_status = 'partial'
                response_item['status'] = sync_status
        results_by_asset[item['asset_id']] = response_item

        # Keep manual identity changes in the asset audit trail. The projection
        # excludes Community and all other credential material.
        audit_conn = get_db_connection()
        try:
            after = audit_conn.execute(
                'SELECT * FROM physical_assets WHERE id = ?', (item['asset_id'],)
            ).fetchone()
            before = item.get('audit_before') or {}
            after_row = dict(after) if after else {}
            changed = any(
                str(before.get(field) or '').strip() != str(after_row.get(field) or '').strip()
                for field in ('hostname', 'vendor', 'platform', 'model', 'serial_number')
            )
            if after_row and (changed or sync_status == 'failed' or serial_sync.get('status') in {'synced', 'partial', 'conflict'}):
                _audit_asset_event(
                    audit_conn,
                    event_type='asset.snmp_identity_sync',
                    summary='Manual SNMP identity synchronization',
                    user=_user,
                    asset_id=item['asset_id'],
                    target_name=item.get('asset_tag') or item.get('hostname') or item['asset_id'],
                    status='failed' if sync_status == 'failed' else 'success',
                    before=before,
                    after=after_row,
                    details={
                        'source': 'asset_management_manual_snmp_sync',
                        'sync_status': sync_status,
                        'identity_status': identity_status,
                        'hostname_sync_status': str(hostname_sync.get('status') or ''),
                        'model_source': str(identity_result.get('model_source') or ''),
                        'rack_sync_status': str((rack_sync or {}).get('status') or ''),
                        'serial_sync_status': str(serial_sync.get('status') or ''),
                        'chassis_members_count': int(serial_sync.get('members_count') or 0),
                    },
                )
                audit_conn.commit()
        except Exception as exc:  # noqa: BLE001
            audit_conn.rollback()
            logger.warning(
                'Manual asset SNMP audit write failed for asset %s (%s)',
                item['asset_id'],
                type(exc).__name__,
            )
        finally:
            audit_conn.close()

    ordered_results = [
        results_by_asset.get(item['asset_id'])
        for item in targets
    ]
    ordered_results = [item for item in ordered_results if item is not None]
    # Keep preflight skipped/missing results in the same order the UI submitted.
    all_results_by_asset = {str(item.get('asset_id') or ''): item for item in results}
    all_results_by_asset.update({item['asset_id']: item for item in ordered_results})
    ordered_results = [all_results_by_asset[asset_id] for asset_id in asset_ids]

    return {
        'requested': len(asset_ids),
        'synced': sum(item['status'] == 'synced' for item in ordered_results),
        'partial': sum(item['status'] == 'partial' for item in ordered_results),
        'failed': sum(item['status'] == 'failed' for item in ordered_results),
        'skipped': sum(item['status'] == 'skipped' for item in ordered_results),
        'results': ordered_results,
    }

@router.delete('/assets/{asset_id}')
def delete_asset(asset_id: str, _user=require_role("Administrator")):
    conn = get_db_connection()
    try:
        deleted_device_id = _delete_asset_in_connection(conn, asset_id, _user)
        conn.commit()
        _invalidate_deleted_device_snmp_result_cache(
            [deleted_device_id] if deleted_device_id else []
        )
        _trigger_asset_monitoring_sync()
        return {'ok': True}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Rotation status polling ──────────────────────────────────────────

@router.get('/assets/{asset_id}/rotation-status')
def get_rotation_status(asset_id: str, _user=require_role("Viewer")):
    """Poll rotation progress after async production transition."""
    conn = get_db_connection()
    try:
        asset = conn.execute(
            '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, asset, 'view')
        row = conn.execute(
            'SELECT d.rotation_status, d.lifecycle_status, d.password_last_rotated, d.takeover_error '
            'FROM devices d WHERE d.asset_id = ?', (asset_id,)
        ).fetchone()
        if not row:
            return {'rotation_status': 'none'}
        return {
            'rotation_status': row['rotation_status'] or '',
            'lifecycle_status': row['lifecycle_status'] or 'staging',
            'password_last_rotated': row['password_last_rotated'] or '',
            'takeover_error': row['takeover_error'] or '',
        }
    finally:
        conn.close()


# ── Import (batch) ───────────────────────────────────────────────────

def _friendly_import_site_value(value: object) -> str:
    """Return a user-facing site label without leaking internal fallback IDs."""
    raw = str(value or '').strip()
    if raw.casefold() in {'site-default', 'default_site', 'default site'}:
        return '系统默认站点'
    return raw or '（空）'


def _asset_import_site_error(
    body: AssetCreate,
    row_number: int,
    requested_site: object,
    *,
    reason: str,
) -> dict:
    """Build a safe, actionable site validation error for import callers."""
    asset_label = str(body.hostname or body.asset_tag or '').strip()
    if not asset_label:
        asset_label = f'第 {row_number} 条资产'
    site_label = _friendly_import_site_value(requested_site)

    if reason == 'reserved_system_site':
        message = (
            f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”是系统保留站点，'
            '不能作为业务资产归属。请在 CMDB 站点管理中选择实际业务站点；'
            '如果资产暂时没有站点，请清空“站点/数据中心”列。'
        )
    elif reason == 'unknown_site':
        message = (
            f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”未在 CMDB 站点中找到。'
            '请填写已存在的站点 ID、编码或名称；如果资产暂时没有站点，请清空“站点/数据中心”列。'
        )
    else:
        message = (
            f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”无效，'
            '请在 CMDB 站点管理中选择实际业务站点，或清空“站点/数据中心”列。'
        )

    return {
        'code': 'ASSET_SITE_INVALID',
        'reason': reason,
        'row': row_number,
        'field': 'site_id',
        'asset_label': asset_label,
        'site_label': site_label,
        'message': message,
    }

@router.post('/assets/import')
def import_assets(
    items: list[AssetImportCreate],
    atomic: bool = False,
    detailed: bool = False,
    background_tasks: BackgroundTasks = None,
    _user=require_role("Operator"),
):
    if atomic and any(item.telemetry_config is not None for item in items):
        raise HTTPException(status_code=422, detail={
            'code': 'ASSET_TELEMETRY_ATOMIC_UNSUPPORTED',
            'message': 'Telemetry 配置在资产提交后由独立PG服务登记，当前批量模式不支持与资产行组成一个原子事务；请使用默认的逐行导入模式。',
        })
    conn = get_db_connection()
    batch_id = f"asset-import-{uuid.uuid4().hex[:12]}"
    try:
        now = _utc_now()
        created = 0
        skipped = 0
        skipped_items = []
        failed_items: list[dict] = []
        row_results: list[dict] = []
        pending_hostname_sync: list[dict] = []
        pending_librenms_enrollment: list[dict] = []
        pending_snmp_identification: list[dict] = []
        pending_telemetry_imports: list[dict] = []
        import_job_progress = None  # review #28: set when a background job is queued

        def _eligible_snmp_identification_items(imported_device_ids: set[str]) -> list[dict]:
            unique_items: dict[str, dict] = {}
            for item in pending_snmp_identification:
                device_id = str(item.get('device_id') or '')
                if not device_id or (
                    device_id not in imported_device_ids
                    and not item.get('refresh_existing')
                ):
                    continue
                current = unique_items.get(device_id)
                if current is None or (
                    current.get('refresh_existing') and not item.get('refresh_existing')
                ):
                    unique_items[device_id] = item
            return list(unique_items.values())

        def _safe_import_error(exc: Exception) -> dict:
            detail = exc.detail if isinstance(exc, HTTPException) else None
            if isinstance(detail, dict):
                safe_detail = {
                    'code': str(detail.get('code') or 'ASSET_IMPORT_ROW_FAILED'),
                    'message': str(detail.get('message') or '资产导入失败'),
                }
                # Keep only non-sensitive context that helps the UI identify
                # the failed import item.  Never pass through arbitrary detail
                # fields from an exception.
                for key in ('reason', 'row', 'field', 'asset_label', 'site_label'):
                    if detail.get(key) is not None:
                        safe_detail[key] = detail[key]
                return safe_detail
            if isinstance(detail, str):
                # Expected SNMP validation errors must reach the import UI.
                # Only allow known messages; never return arbitrary exception
                # text or echo a community/password supplied by the caller.
                snmp_errors = (
                    ('SNMP凭据不存在:', 'ASSET_SNMP_CREDENTIAL_NOT_FOUND', 'SNMP 凭据名称或 ID 在凭据中心中不存在。'),
                    ('SNMP凭据类型不受支持:', 'ASSET_SNMP_CREDENTIAL_TYPE_UNSUPPORTED', '绑定的凭据不是 SNMPv2/v3 Profile。'),
                    ('SNMPv2 凭据未配置 Community', 'ASSET_SNMP_CREDENTIAL_INCOMPLETE', 'SNMPv2 Profile 未配置 Community。'),
                    ('SNMPv3 凭据缺少', 'ASSET_SNMP_CREDENTIAL_INCOMPLETE', 'SNMPv3 Profile 缺少用户名或有效安全级别。'),
                    ('SNMPv3 凭据未配置', 'ASSET_SNMP_CREDENTIAL_INCOMPLETE', 'SNMPv3 Profile 缺少所选安全级别要求的认证或加密密码。'),
                    ('SNMPv2 凭据无法解密', 'ASSET_SNMP_CREDENTIAL_UNREADABLE', 'SNMP Profile 无法解密，请重新保存凭据或检查服务器加密配置。'),
                    ('SNMPv3 认证算法', 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED', 'SNMPv3 Profile 的认证算法不受支持。'),
                    ('SNMPv3 加密算法', 'ASSET_SNMP_CREDENTIAL_ALGORITHM_UNSUPPORTED', 'SNMPv3 Profile 的加密算法不受支持。'),
                    ('SNMP Community 无法安全存储', 'ASSET_SNMP_COMMUNITY_STORAGE_UNAVAILABLE', '服务器无法安全保存 SNMP Community，请联系管理员检查加密配置。'),
                )
                for prefix, code, message in snmp_errors:
                    if detail.startswith(prefix):
                        return {'code': code, 'message': message, 'field': 'snmp_credential_name'}
            if isinstance(exc, ValueError):
                return {'code': 'ASSET_IMPORT_VALIDATION_FAILED', 'message': str(exc)}
            logger.exception('Asset import row failed')
            return {'code': 'ASSET_IMPORT_ROW_FAILED', 'message': '资产导入行处理失败，请检查数据后重试。'}

        def _import_one(body: AssetImportCreate, row_number: int) -> dict:
            if body.telemetry_config and body.asset_type != 'network_device':
                raise HTTPException(status_code=422, detail={
                    'code': 'ASSET_TELEMETRY_NETWORK_ONLY',
                    'message': '首发 Telemetry 配置只适用于华为或华三网络设备。',
                    'row': row_number,
                    'field': 'telemetry_config',
                })
            imported_hostname = str(body.hostname or '').strip()
            if not imported_hostname:
                try:
                    # An IP is a stable fallback when the asset hostname is
                    # unknown. Validate it before using it as the stored name.
                    fallback_hostname = _validate_asset_ip_address(body.management_ip)
                except ValueError:
                    fallback_hostname = ''
                if not fallback_hostname:
                    raise HTTPException(status_code=422, detail={
                        'code': 'ASSET_HOSTNAME_REQUIRED',
                        'message': '请填写主机名或有效管理IP',
                        'row': row_number,
                        'field': 'hostname',
                    })
                imported_hostname = fallback_hostname
            body.hostname = imported_hostname
            _pre_resolve_credential(conn, body)
            snmp_profile_type = _resolve_snmp_credential_binding(conn, body)
            declared_identity = {
                'vendor': str(body.vendor or '').strip(),
                'platform': str(body.platform or '').strip(),
                'model': str(body.model or '').strip(),
            }
            requested_tag_ids = _resolve_asset_tag_ids(conn, body)
            requested_site = body.site_id
            try:
                body.site_id = resolve_canonical_site_id(conn, body.site_id)
            except ReservedSystemSiteError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=_asset_import_site_error(
                        body,
                        row_number,
                        requested_site,
                        reason='reserved_system_site',
                    ),
                ) from exc
            except ValueError as exc:
                reason = 'unknown_site' if str(exc).startswith('Unknown CMDB site:') else 'invalid_site'
                raise HTTPException(
                    status_code=422,
                    detail=_asset_import_site_error(
                        body,
                        row_number,
                        requested_site,
                        reason=reason,
                    ),
                ) from exc
            _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
            asset_id = f"asset-{uuid.uuid4().hex[:12]}"
            body.platform = _normalize_asset_platform(body.vendor, body.platform, body.asset_type)
            asset_origin = body.asset_origin if body.asset_origin in ('new', 'legacy') else 'new'
            legacy_production = asset_origin == 'legacy' and body.lifecycle_status == 'production'
            initial_lifecycle = 'production' if legacy_production else 'staging'
            if legacy_production:
                reason = (body.takeover_exempt_reason or '').strip()
                normal_username = (body.normal_username or body.username or '').strip()
                normal_password = (body.normal_password or body.password or '').strip()
                if len(reason) < 5:
                    raise HTTPException(status_code=422, detail={
                        'code': 'LEGACY_EXEMPT_REASON_REQUIRED',
                        'message': '存量设备直接投产必须填写至少 5 个字符的免上收原因',
                    })
                if not normal_username or not normal_password:
                    raise HTTPException(status_code=422, detail={
                        'code': 'LEGACY_CREDENTIAL_REQUIRED',
                        'message': '存量设备直接投产必须配置普通账号用户名和密码',
                    })
            duplicates = _find_asset_identity_duplicates(conn, body.model_dump())
            if duplicates:
                duplicate_device_id = ''
                duplicate_enrollment_status: dict[str, str] | None = None
                duplicate_snmp_status: dict[str, object] | None = None
                duplicate_telemetry_status: dict[str, str] | None = None
                if body.asset_type == 'network_device':
                    existing_asset_ids = {str(item['existing_id']) for item in duplicates}
                    if len(existing_asset_ids) == 1:
                        existing_asset_id = next(iter(existing_asset_ids))
                        existing_network_device = conn.execute(
                            '''SELECT pa.id AS asset_id, pa.asset_tag, pa.hostname,
                                      COALESCE(NULLIF(pa.vendor, ''), NULLIF(d.vendor, ''), '') AS asset_vendor,
                                      COALESCE(NULLIF(pa.platform, ''), NULLIF(d.platform, ''), '') AS asset_platform,
                                      COALESCE(NULLIF(pa.model, ''), NULLIF(d.model, ''), '') AS asset_model,
                                      COALESCE(NULLIF(pa.management_ip, ''), NULLIF(d.ip_address, '')) AS ip,
                                      COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') AS snmp_credential_id,
                                      COALESCE(NULLIF(pa.snmp_port, 0), NULLIF(d.snmp_port, 0), 161) AS snmp_port,
                                      COALESCE(NULLIF(pa.snmp_community, ''), NULLIF(d.snmp_community, ''), '') AS snmp_community,
                                      COALESCE(NULLIF(profile.credential_type, ''), '') AS snmp_profile_type,
                                      COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled,
                                      d.id AS device_id
                               FROM physical_assets pa
                               JOIN devices d ON d.asset_id = pa.id
                               LEFT JOIN credentials profile
                                 ON profile.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''))
                               WHERE pa.id = ? AND pa.asset_type = 'network_device'
                               LIMIT 1''',
                            (existing_asset_id,),
                        ).fetchone()
                        if existing_network_device:
                            duplicate_device_id = str(existing_network_device['device_id'])
                            requested_credential_id = str(getattr(body, 'snmp_credential_id', '') or '')
                            existing_credential_id = str(existing_network_device['snmp_credential_id'] or '')
                            requested_community = str(getattr(body, 'snmp_community', '') or '').strip()
                            requested_profile_specified = bool(requested_credential_id or requested_community)
                            same_profile = False
                            if requested_credential_id:
                                same_profile = requested_credential_id == existing_credential_id
                            elif not existing_credential_id:
                                stored_community = str(existing_network_device['snmp_community'] or '')
                                existing_community = decrypt_credential(stored_community)
                                same_profile = (
                                    existing_community is not None
                                    and str(existing_community) == requested_community
                                )

                            try:
                                requested_ip = ipaddress.ip_address(str(body.management_ip or '').strip()).compressed.casefold()
                            except ValueError:
                                requested_ip = ''
                            try:
                                existing_ip = ipaddress.ip_address(str(existing_network_device['ip'] or '').strip()).compressed.casefold()
                            except ValueError:
                                existing_ip = ''
                            same_management_ip = bool(requested_ip) and requested_ip == existing_ip
                            same_management_target = (
                                same_management_ip
                                and int(body.snmp_port or 161) == int(existing_network_device['snmp_port'] or 161)
                            )
                            if body.telemetry_config:
                                requested_asset_tag = str(body.asset_tag or '').strip().casefold()
                                existing_asset_tag = str(existing_network_device['asset_tag'] or '').strip().casefold()
                                same_asset_tag = bool(requested_asset_tag) and requested_asset_tag == existing_asset_tag
                                if same_asset_tag and same_management_ip:
                                    pending_telemetry_imports.append({
                                        'device_id': duplicate_device_id,
                                        'row': row_number,
                                        'asset_tag': existing_network_device['asset_tag'] or body.asset_tag or '',
                                        'hostname': existing_network_device['hostname'] or body.hostname or '',
                                        'config': body.telemetry_config.model_dump(mode='json'),
                                    })
                                else:
                                    duplicate_telemetry_status = {
                                        'status': 'failed',
                                        'code': 'ASSET_TELEMETRY_TARGET_MISMATCH',
                                        'message': 'Telemetry配置未应用：需要匹配已有资产编号和管理IP；资产导入规则不会改写已有资产身份。',
                                    }
                            same_enrollment_target = same_management_target and same_profile
                            existing_snmp_configured = bool(
                                existing_credential_id
                                or existing_network_device['snmp_community']
                            )
                            if same_enrollment_target:
                                pending_librenms_enrollment.append({
                                    'device_id': duplicate_device_id,
                                    'row': row_number,
                                    'asset_tag': existing_network_device['asset_tag'] or body.asset_tag or '',
                                    'hostname': existing_network_device['hostname'] or body.hostname or '',
                                    'ip': existing_network_device['ip'] or body.management_ip or '',
                                })
                            else:
                                duplicate_enrollment_status = {
                                    'status': 'skipped_duplicate_profile_mismatch',
                                    'message': '该行匹配到已有资产，导入规则不会修改其管理 IP、端口或 SNMP Profile；请在资产管理中编辑原资产后应用所选 Profile。',
                                }
                            if not same_management_target:
                                serial_skip_message = '导入行的管理 IP 或 SNMP 端口与已登记资产不一致，未对该重复资产发起 SN 采集。'
                            elif not bool(existing_network_device['snmp_collection_enabled']):
                                serial_skip_message = '该设备已关闭 SNMP 采集，本次未读取整机 SN。'
                            elif not existing_snmp_configured:
                                serial_skip_message = '已登记资产没有可用的 SNMP Profile 或 Community，无法读取整机 SN。'
                            elif requested_profile_specified and not same_profile:
                                serial_skip_message = '导入行指定的 SNMP Profile 与已登记资产不一致；为避免用错凭据，本次未读取整机 SN。'
                            else:
                                serial_skip_message = ''
                            if (
                                same_management_target
                                and bool(existing_network_device['snmp_collection_enabled'])
                                and existing_snmp_configured
                                and (not requested_profile_specified or same_profile)
                            ):
                                pending_snmp_identification.append({
                                    'device_id': duplicate_device_id,
                                    'row': row_number,
                                    'asset_tag': existing_network_device['asset_tag'] or body.asset_tag or '',
                                    'hostname': existing_network_device['hostname'] or body.hostname or '',
                                    'ip': existing_network_device['ip'] or body.management_ip or '',
                                    'refresh_existing': True,
                                    'snmp_configured': True,
                                    'declared_vendor': existing_network_device['asset_vendor'] or '',
                                    'declared_platform': existing_network_device['asset_platform'] or '',
                                    'declared_model': existing_network_device['asset_model'] or '',
                                })
                            else:
                                duplicate_snmp_status = {
                                    'status': 'skipped',
                                    'message': serial_skip_message,
                                    'serial_sync': {
                                        'status': 'skipped',
                                        'members_count': 0,
                                        'message': serial_skip_message,
                                    },
                                }
                            pending_hostname_sync.append({
                                'device_id': duplicate_device_id,
                                'row': row_number,
                                'asset_tag': existing_network_device['asset_tag'] or body.asset_tag or '',
                                'hostname': existing_network_device['hostname'] or body.hostname or '',
                                'ip': existing_network_device['ip'] or body.management_ip or '',
                            })
                skipped_item = {
                    'row': row_number,
                    'asset_tag': body.asset_tag,
                    'hostname': body.hostname,
                    'reason': 'duplicate_identity',
                    'duplicate_fields': [item['field'] for item in duplicates],
                    'duplicate_labels': [item['label'] for item in duplicates],
                    'duplicate_values': [item['value'] for item in duplicates],
                    'existing_hostname': next(
                        (item['existing_hostname'] for item in duplicates if item['existing_hostname']),
                        '',
                    ),
                }
                if duplicate_device_id:
                    skipped_item['device_id'] = duplicate_device_id
                if duplicate_snmp_status:
                    skipped_item['snmp_identification'] = duplicate_snmp_status
                if duplicate_enrollment_status:
                    skipped_item['librenms_enrollment'] = duplicate_enrollment_status
                if duplicate_telemetry_status:
                    skipped_item['telemetry_setup'] = duplicate_telemetry_status
                skipped_items.append(skipped_item)
                return {'status': 'skipped', **skipped_item}

            rack_reference = body.rack_id or body.rack
            if rack_reference:
                from services import rack_service

                if requested_site and requested_site != body.site_id:
                    rack_site = rack_service.resolve_site_record(conn, requested_site, allow_single_active_fallback=False)
                    if rack_site['id'] != body.site_id:
                        raise ValueError('站点名称或编码有歧义，请填写唯一的站点编码。')
                resolved_rack = rack_service.resolve_rack_reference(conn, rack_reference, site_id=body.site_id)
                if not resolved_rack:
                    raise ValueError(f"站点内找不到机柜 {rack_reference}，请先导入机柜或核对柜名、柜编码。")
                if isinstance(_user, dict):
                    rack_scope_service.enforce_loaded_rack(_user, resolved_rack, 'update')
                if not body.site_id:
                    body.site_id = resolve_canonical_site_id(conn, resolved_rack['site_id'])
                    _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
                body.rack_id = resolved_rack['id']
                body.rack = resolved_rack['name']

            asset_columns = (
                'id', 'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
                'site_id', 'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
                'u_height', 'planned_start_u', 'management_ip', 'business_ip', 'device_role',
                'vlan', 'uplink_switch', 'uplink_port',
                'status', 'lifecycle_status', 'asset_origin', 'purchase_date', 'warranty_expiry', 'department', 'notes',
                'platform', 'connection_method', 'username', 'password',
                'normal_username', 'normal_password', 'admin_username', 'admin_password',
                'enable_password', 'auth_model',
                'snmp_community', 'snmp_port', 'snmp_credential_id', 'management_port',
                'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
                'ssh_algorithm_profile', 'device_category', 'function', 'zone', 'power_watts',
                'credential_governance_mode', 'takeover_exempt_reason', 'takeover_exempt_at', 'is_managed',
                'credential_id', 'admin_credential_id',
                'created_at', 'updated_at',
            )
            asset_values = (
                asset_id, body.asset_type, body.asset_tag, body.serial_number, body.vendor,
                body.model, body.hostname, body.site_id, body.rack, body.rack_unit,
                body.rack_id, body.rack_position, body.rack_mount_kind,
                max(1, min(60, body.u_height)), body.planned_start_u,
                body.management_ip, body.business_ip, body.device_role,
                body.vlan, body.uplink_switch, body.uplink_port,
                body.status, initial_lifecycle, asset_origin,
                body.purchase_date, body.warranty_expiry, body.department, body.notes,
                body.platform, body.connection_method, body.username, _safe_encrypt(body.password),
                getattr(body, 'normal_username', '') or '',
                _safe_encrypt(getattr(body, 'normal_password', '') or ''),
                getattr(body, 'admin_username', '') or '',
                _safe_encrypt(getattr(body, 'admin_password', '') or ''),
                _safe_encrypt(getattr(body, 'enable_password', '') or ''),
                getattr(body, 'auth_model', '') or 'single',
                _safe_encrypt_snmp_community(body.snmp_community), body.snmp_port,
                body.snmp_credential_id or '', _management_port_for_storage(body),
                body.winrm_enabled, body.winrm_port, body.winrm_auth_mode, body.winrm_tls_mode,
                body.winrm_cert_fingerprint, normalize_ssh_algorithm_profile(body.ssh_algorithm_profile),
                body.device_category, getattr(body, 'function', '') or '', getattr(body, 'zone', 'Unknown') or 'Unknown', body.power_watts,
                'legacy_exempt' if legacy_production else 'managed',
                (body.takeover_exempt_reason or '').strip() if legacy_production else '',
                now if legacy_production else None,
                0 if legacy_production else 1,
                body.credential_id or '',
                body.admin_credential_id or '',
                now, now
            )
            conn.execute(
                f"INSERT INTO physical_assets ({', '.join(asset_columns)}) "
                f"VALUES ({', '.join('?' for _ in asset_columns)})",
                asset_values,
            )
            device_id = None
            if body.asset_type in ('network_device', 'server'):
                device_id = _create_linked_device(conn, asset_id, body, _user)
                _sync_asset_tags(conn, asset_id, requested_tag_ids)
                if device_id and body.telemetry_config:
                    pending_telemetry_imports.append({
                        'device_id': device_id,
                        'row': row_number,
                        'asset_tag': body.asset_tag or '',
                        'hostname': body.hostname or '',
                        'config': body.telemetry_config.model_dump(mode='json'),
                    })
                if body.asset_type == 'network_device' and device_id:
                    enrichment_item = {
                        'device_id': device_id,
                        'row': row_number,
                        'asset_tag': body.asset_tag or '',
                        'hostname': body.hostname or '',
                        'ip': body.management_ip or '',
                        'rack_id': body.rack_id,
                        'rack_position': body.rack_position,
                        'rack_mount_kind': body.rack_mount_kind,
                        'rack_height_u': body.rack_height_u,
                        'rack_placement_status': body.rack_placement_status,
                        'rack_placement_source': body.rack_placement_source,
                        'rack_dimension_status': body.rack_dimension_status,
                        'rack_location_note': body.rack_location_note,
                        'rack_model_key': body.rack_model_key,
                        'planned_start_u': body.planned_start_u,
                        'u_height': body.u_height,
                        'device_role': body.device_role,
                        'power_watts': body.power_watts,
                    }
                    if str(body.management_ip or '').strip():
                        pending_librenms_enrollment.append(enrichment_item)
                        # The identity probe also reads sysName.0 and owns hostname writeback,
                        # avoiding a second network request for each newly created device.
                        pending_snmp_identification.append({
                            **enrichment_item,
                            'snmp_configured': bool(snmp_profile_type or body.snmp_community),
                            'declared_vendor': declared_identity['vendor'],
                            'declared_platform': declared_identity['platform'],
                            'declared_model': declared_identity['model'],
                        })
                    else:
                        # Keep the import result explicit when a new asset has no
                        # management IP; there is no network target to enroll or identify.
                        pending_hostname_sync.append(enrichment_item)
                if legacy_production:
                    conn.execute(
                        "UPDATE devices SET lifecycle_status = 'production', rotation_status = 'exempt', is_managed = 0 WHERE id = ?",
                        (device_id,),
                    )

            # A placement failure is a failed row, never a successful import
            # with a warning in the server log.
            _sync_rack_device_from_asset(conn, asset_id, body, _user)
            try:
                replace_asset_web_profiles(conn, asset_id, body.web_profiles)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail={
                    'code': 'ASSET_WEB_PROFILE_INVALID', 'message': str(exc),
                }) from exc

            remote_desktop_profile_audit = []
            if body.remote_desktop_profiles:
                from services.pam_remote_desktop import save_asset_profile

                for profile in body.remote_desktop_profiles:
                    try:
                        saved_profile = save_asset_profile(
                            conn,
                            asset_id,
                            profile.protocol,
                            profile.model_dump(),
                            str(_user.get('username') or ''),
                        )
                    except HTTPException as exc:
                        detail = exc.detail if isinstance(exc.detail, str) else '远程桌面配置无效，请检查协议、端口和凭据库 ID。'
                        raise HTTPException(status_code=422, detail={
                            'code': 'ASSET_REMOTE_DESKTOP_PROFILE_INVALID',
                            'message': detail,
                        }) from exc
                    remote_desktop_profile_audit.append({
                        'protocol': saved_profile['protocol'],
                        'enabled': saved_profile['enabled'],
                        'port': saved_profile['port'],
                    })

            imported_row = conn.execute(
                'SELECT * FROM physical_assets WHERE id = ?', (asset_id,)
            ).fetchone()
            _audit_asset_event(
                conn,
                event_type='asset.import',
                summary='Physical asset imported',
                user=_user,
                asset_id=asset_id,
                target_name=body.hostname or body.asset_tag,
                after=imported_row,
                details={
                    'asset_type': body.asset_type,
                    'source': 'batch_import',
                    'batch_id': batch_id,
                    'row': row_number,
                    'remote_desktop_profiles': remote_desktop_profile_audit,
                },
            )
            return {
                'status': 'created',
                'row': row_number,
                'asset_id': asset_id,
                'device_id': device_id,
                'hostname': body.hostname,
                'asset_tag': body.asset_tag,
            }

        for row_number, body in enumerate(items, start=1):
            if isinstance(body, AssetCreate) and not isinstance(body, AssetImportCreate):
                # Direct callers can bypass FastAPI's request-model coercion.
                # Normalize legacy AssetCreate instances to the import model,
                # whose remote-desktop profile list defaults to empty.
                body = AssetImportCreate.model_validate(body.model_dump())
            savepoint = f"asset_import_row_{row_number}"
            if detailed and not atomic:
                conn.execute(f'SAVEPOINT {savepoint}')
            try:
                result = _import_one(body, row_number)
                if result['status'] == 'created':
                    created += 1
                else:
                    skipped += 1
                row_results.append(result)
                if detailed and not atomic:
                    # The normal import mode is partial-success: commit each
                    # valid row so a later validation failure cannot undo it.
                    conn.commit()
            except Exception as exc:
                if atomic:
                    conn.rollback()
                    error = _safe_import_error(exc)
                    raise HTTPException(status_code=422, detail={
                        'code': 'ASSET_IMPORT_ATOMIC_FAILED',
                        'message': '资产批量导入已回滚，未提交任何行。',
                        'details': {'batch_id': batch_id, 'row': row_number, **error},
                    }) from exc
                if detailed:
                    conn.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
                    conn.execute(f'RELEASE SAVEPOINT {savepoint}')
                    error = _safe_import_error(exc)
                    item = {
                        'status': 'failed',
                        'row': row_number,
                        'asset_tag': body.asset_tag,
                        'hostname': body.hostname,
                        **error,
                    }
                    failed_items.append(item)
                    row_results.append(item)
                    continue
                conn.rollback()
                raise
        conn.commit()

        active_device_ids = {
            str(item.get('device_id') or '')
            for item in row_results
            if item.get('status') in {'created', 'skipped'} and item.get('device_id')
        }
        imported_device_ids = {
            str(item.get('device_id') or '')
            for item in row_results
            if item.get('status') == 'created' and item.get('device_id')
        }
        pending_hostname_sync = [
            item for item in pending_hostname_sync
            if str(item.get('device_id') or '') in active_device_ids
        ]
        pending_librenms_enrollment = [
            item for item in pending_librenms_enrollment
            if str(item.get('device_id') or '') in active_device_ids
        ]
        pending_snmp_identification = _eligible_snmp_identification_items(imported_device_ids)
        pending_telemetry_imports = [
            item for item in pending_telemetry_imports
            if str(item.get('device_id') or '') in active_device_ids
        ]
        telemetry_setup_results: list[dict] = []
        if pending_telemetry_imports:
            from schemas.telemetry import TelemetryDeviceConfigUpsert, TelemetrySubscriptionCreate
            from services import telemetry_config_service

            for pending in pending_telemetry_imports:
                device_id = str(pending.get('device_id') or '')
                payload = pending.get('config') or {}
                status = 'registered'
                message = '设备配置与停用订阅已登记；启用前会按设备型号复核协议档，设备侧协议仍需人工配置。'
                code = ''
                config_saved = False
                registered_subscriptions = 0
                publish_job_id = ''
                try:
                    current_config = telemetry_config_service.get_device_config(device_id, _user)
                    saved_config = telemetry_config_service.upsert_device_config(
                        device_id,
                        TelemetryDeviceConfigUpsert(
                            profile_id=payload.get('profile_id', ''),
                            collector_id=payload.get('collector_id', ''),
                            credential_id=payload.get('credential_id'),
                            tls_profile_id=payload.get('tls_profile_id'),
                            device_source_address=payload.get('device_source_address'),
                            allowed_sources=payload.get('allowed_sources') or [],
                            enabled=bool(payload.get('enabled', False)),
                            revision=int((current_config or {}).get('revision') or payload.get('revision') or 1),
                        ),
                        _user,
                    )
                    config_saved = True
                    publish_job_id = str((saved_config.get('publish_job') or {}).get('job_id') or '')
                    for subscription in payload.get('subscriptions') or []:
                        telemetry_config_service.create_subscription(
                            device_id,
                            TelemetrySubscriptionCreate(
                                name=subscription.get('name', ''),
                                template_id=subscription.get('template_id', ''),
                                template_version=int(subscription.get('template_version') or 0),
                                interval_seconds=int(subscription.get('interval_seconds') or 0),
                                path_filters=subscription.get('path_filters') or [],
                            ),
                            _user,
                            reuse_identical=True,
                        )
                        registered_subscriptions += 1
                except Exception as exc:
                    status = 'partial' if config_saved else 'failed'
                    code = str(getattr(exc, 'code', '') or 'TELEMETRY_IMPORT_FAILED')
                    message = str(getattr(exc, 'message', '') or (
                        '设备Telemetry配置已保存，但部分订阅未登记；资产本身已保存。'
                        if config_saved else 'Telemetry 配置登记失败；资产本身已保存。'
                    ))
                    logger.warning(
                        'Telemetry import configuration failed for device %s (%s)',
                        device_id,
                        type(exc).__name__,
                    )
                if publish_job_id:
                    try:
                        telemetry_config_service.process_publish_job(publish_job_id)
                    except Exception as exc:
                        status = 'partial' if config_saved else 'failed'
                        code = str(getattr(exc, 'code', '') or 'TELEMETRY_PUBLISH_FAILED')
                        message = str(getattr(exc, 'message', '') or 'Telemetry配置已保存，但发布接收器配置失败。')
                        logger.warning(
                            'Telemetry import publish failed for device %s (%s)',
                            device_id,
                            type(exc).__name__,
                        )
                result = {
                    'device_id': device_id,
                    'row': pending.get('row'),
                    'asset_tag': pending.get('asset_tag') or '',
                    'status': status,
                    'code': code,
                    'message': message,
                    'subscriptions': registered_subscriptions,
                }
                telemetry_setup_results.append(result)
                for row_result in row_results:
                    if str(row_result.get('device_id') or '') == device_id:
                        row_result['telemetry_setup'] = {
                            'status': status,
                            'code': code,
                            'message': message,
                            'subscriptions': result['subscriptions'],
                        }
            known_telemetry_rows = {int(item.get('row') or 0) for item in telemetry_setup_results}
            for row_result in row_results:
                row_number = int(row_result.get('row') or 0)
                setup = row_result.get('telemetry_setup')
                if row_number and row_number not in known_telemetry_rows and isinstance(setup, dict):
                    telemetry_setup_results.append({
                        'device_id': str(row_result.get('device_id') or ''),
                        'row': row_number,
                        'asset_tag': str(row_result.get('asset_tag') or ''),
                        'status': str(setup.get('status') or 'failed'),
                        'code': str(setup.get('code') or ''),
                        'message': str(setup.get('message') or ''),
                        'subscriptions': int(setup.get('subscriptions') or 0),
                    })
            pending_telemetry_imports = []

        # Surface row-level Telemetry binding rejections even when no import
        # was queued (for example, a duplicate asset with a mismatched IP).
        known_telemetry_rows = {int(item.get('row') or 0) for item in telemetry_setup_results}
        for row_result in row_results:
            row_number = int(row_result.get('row') or 0)
            setup = row_result.get('telemetry_setup')
            if row_number and row_number not in known_telemetry_rows and isinstance(setup, dict):
                telemetry_setup_results.append({
                    'device_id': str(row_result.get('device_id') or ''),
                    'row': row_number,
                    'asset_tag': str(row_result.get('asset_tag') or ''),
                    'status': str(setup.get('status') or 'failed'),
                    'code': str(setup.get('code') or ''),
                    'message': str(setup.get('message') or ''),
                    'subscriptions': int(setup.get('subscriptions') or 0),
                })

        queued_snmp_device_ids = sorted({
            str(item.get('device_id') or '')
            for item in (
                pending_hostname_sync + pending_librenms_enrollment + pending_snmp_identification
            )
            if str(item.get('device_id') or '')
        })
        if queued_snmp_device_ids:
            placeholders = ','.join('?' for _ in queued_snmp_device_ids)
            disabled_rows = conn.execute(
                f'''SELECT id FROM devices
                     WHERE id IN ({placeholders})
                       AND COALESCE(snmp_collection_enabled, TRUE) = FALSE''',
                queued_snmp_device_ids,
            ).fetchall()
            disabled_device_ids = {str(row['id']) for row in disabled_rows}
            pending_hostname_sync = [
                item for item in pending_hostname_sync
                if str(item.get('device_id') or '') not in disabled_device_ids
            ]
            pending_librenms_enrollment = [
                item for item in pending_librenms_enrollment
                if str(item.get('device_id') or '') not in disabled_device_ids
            ]
            pending_snmp_identification = [
                item for item in pending_snmp_identification
                if str(item.get('device_id') or '') not in disabled_device_ids
            ]

        def _finish_import_post_commit() -> dict:
            nonlocal pending_hostname_sync, pending_librenms_enrollment, pending_snmp_identification
            imported_device_ids = {
                str(item.get('device_id') or '')
                for item in row_results
                if item.get('status') == 'created' and item.get('device_id')
            }
            pending_snmp_identification = _eligible_snmp_identification_items(imported_device_ids)
            identified_device_ids = {
                str(item.get('device_id') or '') for item in pending_snmp_identification
            }
            pending_hostname_sync = [
                item for item in pending_hostname_sync
                if str(item.get('device_id') or '') not in identified_device_ids
            ]
            if import_job_progress is not None:
                try:
                    for item in pending_librenms_enrollment:
                        import_job_progress.expect(item.get('device_id'), 'enrollment')
                    for item in pending_hostname_sync:
                        import_job_progress.expect(item.get('device_id'), 'hostname')
                    for item in pending_snmp_identification:
                        import_job_progress.expect(item.get('device_id'), 'identification')
                    import_job_progress.start()
                except Exception:  # noqa: BLE001
                    logger.warning('Asset import job %s could not start', batch_id, exc_info=True)

            def _record_job_stage(device_id, stage: str, ok: bool) -> None:
                if import_job_progress is None:
                    return
                try:
                    import_job_progress.record(device_id, stage, ok)
                except Exception:  # noqa: BLE001
                    logger.debug('Asset import job progress update failed', exc_info=True)

            librenms_enrollment_results: list[dict] = []
            if pending_librenms_enrollment:
                import asyncio as _aio
                unique_enrollment_targets: dict[str, dict] = {}
                for item in pending_librenms_enrollment:
                    grouped = unique_enrollment_targets.setdefault(
                        item['device_id'],
                        {**item, 'rows': []},
                    )
                    if item.get('row') not in grouped['rows']:
                        grouped['rows'].append(item.get('row'))
                pending_librenms_enrollment = list(unique_enrollment_targets.values())

                async def _enroll_imported_device(item: dict, semaphore) -> dict:
                    from services.librenms_enrollment_service import enroll_imported_network_device

                    try:
                        async with semaphore:
                            result = await enroll_imported_network_device(item['device_id'], actor=_user)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            'LibreNMS enrollment failed for imported device %s (%s)',
                            item['device_id'],
                            type(exc).__name__,
                        )
                        result = {
                            'status': 'api_failed',
                            'message': 'LibreNMS 纳管暂时失败；资产已保存，可重新导入该行重试',
                        }
                    return {
                        **item,
                        'status': str(result.get('status') or 'api_failed'),
                        'message': str(result.get('message') or ''),
                        'profile_applied': bool(result.get('profile_applied')),
                    }

                async def _enroll_all_imported_devices() -> list:
                    semaphore = _aio.Semaphore(min(5, len(pending_librenms_enrollment)))
                    return await _aio.gather(
                        *(_enroll_imported_device(item, semaphore) for item in pending_librenms_enrollment),
                        return_exceptions=True,
                    )

                enrollment_outputs = _aio.run(_enroll_all_imported_devices())
                for item, output in zip(pending_librenms_enrollment, enrollment_outputs):
                    if isinstance(output, BaseException):
                        logger.warning(
                            'LibreNMS enrollment task failed for imported device %s (%s)',
                            item['device_id'],
                            type(output).__name__,
                        )
                        librenms_enrollment_results.append({
                            **item,
                            'status': 'api_failed',
                            'message': 'LibreNMS 纳管暂时失败；资产已保存，可重新导入该行重试',
                            'profile_applied': False,
                        })
                    else:
                        librenms_enrollment_results.append(output)
                for enrollment_result in librenms_enrollment_results:
                    _record_job_stage(
                        enrollment_result.get('device_id'),
                        'enrollment',
                        str(enrollment_result.get('status') or '') in _IMPORT_ENROLLMENT_OK_STATUSES,
                    )

                enrollment_by_row: dict[int, dict] = {}
                for enrollment_result in librenms_enrollment_results:
                    covered_rows = enrollment_result.get('rows') or [enrollment_result.get('row')]
                    for covered_row in covered_rows:
                        if covered_row is not None:
                            enrollment_by_row[int(covered_row)] = enrollment_result
                for row_result in row_results:
                    enrollment_result = enrollment_by_row.get(int(row_result.get('row') or 0))
                    if enrollment_result:
                        row_result['librenms_enrollment'] = {
                            'status': enrollment_result['status'],
                            'message': enrollment_result['message'],
                            'profile_applied': enrollment_result['profile_applied'],
                        }

            async def _sync_imported_hostname(item: dict, semaphore) -> dict:
                result = {
                    **item,
                    'status': 'failed',
                    'error': '',
                }

                conn_read = get_db_connection()
                try:
                    device_row = conn_read.execute(
                        'SELECT * FROM devices WHERE id = ?', (item['device_id'],)
                    ).fetchone()
                    if not device_row:
                        result['error'] = '设备记录不存在'
                        return result
                    device = dict(device_row)
                finally:
                    conn_read.close()

                result['previous_hostname'] = str(device.get('hostname') or '')
                try:
                    credentials = resolve_collector_credentials(device)
                    snmp = credentials.get('snmp') or {}
                    snmp_ip = str(snmp.get('server') or device.get('ip_address') or '').strip()
                    community = str(snmp.get('community') or '').strip()
                    port = int(snmp.get('port') or 161)
                    if not snmp_ip:
                        result['error'] = '缺少管理 IP'
                        return result
                    result['ip'] = snmp_ip
                    if not snmp.get('configured'):
                        result['error'] = '未配置可用的 SNMP 凭据'
                        return result

                    from services.snmp_service import _snmp_get, _snmp_get_v3
                    async with semaphore:
                        if str(snmp.get('version') or '').strip().casefold() in {'3', 'v3', 'snmpv3'}:
                            raw_sys_name = await _snmp_get_v3(
                                snmp_ip,
                                str(snmp.get('username') or ''),
                                '1.3.6.1.2.1.1.5.0',
                                port,
                                timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,
                                auth_password=str(snmp.get('auth_password') or ''),
                                auth_protocol=str(snmp.get('auth_protocol') or ''),
                                priv_password=str(snmp.get('priv_password') or ''),
                                priv_protocol=str(snmp.get('priv_protocol') or ''),
                                context_name=str(snmp.get('context_name') or ''),
                                security_level=str(snmp.get('security_level') or ''),
                            )
                        else:
                            if not community:
                                result['error'] = '未配置可用的 SNMP 凭据'
                                return result
                            raw_sys_name = await _snmp_get(
                                snmp_ip,
                                community,
                                '1.3.6.1.2.1.1.5.0',
                                port,
                                timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,
                            )
                    if not str(raw_sys_name or '').strip():
                        result['error'] = '设备未返回 SNMP sysName.0'
                        return result
                except Exception as exc:
                    logger.warning(
                        'Asset import SNMP hostname read failed for device %s (%s)',
                        item['device_id'],
                        type(exc).__name__,
                    )
                    result['error'] = f'SNMP 主机名读取失败（{type(exc).__name__}）'
                    return result

                from services.hostname_sync_service import (
                    clean_system_hostname,
                    schedule_monitoring_target_sync_if_hostname_changed,
                    sync_device_hostname_metadata,
                )
                clean_name = clean_system_hostname(raw_sys_name)
                if not clean_name:
                    result['error'] = '设备未返回有效的 SNMP sysName.0'
                    return result

                conn_write = get_db_connection()
                try:
                    sync_result = sync_device_hostname_metadata(conn_write, item['device_id'], raw_sys_name)
                    if not sync_result:
                        conn_write.rollback()
                        result['error'] = '主机名无法写回 CMDB：设备记录不存在'
                        return result
                    conn_write.commit()
                except Exception as exc:
                    conn_write.rollback()
                    logger.warning(
                        'Asset import hostname write failed for device %s (%s)',
                        item['device_id'],
                        type(exc).__name__,
                    )
                    result['error'] = 'SNMP 主机名无法写回 CMDB'
                    return result
                finally:
                    conn_write.close()

                schedule_monitoring_target_sync_if_hostname_changed(sync_result)
                result.update({
                    'status': 'synced',
                    'hostname': clean_name,
                    'error': '',
                })
                return result

            hostname_sync_results: list[dict] = []
            if pending_hostname_sync:
                import asyncio as _aio
                pending_hostname_sync = list({item['device_id']: item for item in pending_hostname_sync}.values())

                async def _sync_all_imported_hostnames() -> list:
                    semaphore = _aio.Semaphore(min(10, len(pending_hostname_sync)))
                    return await _aio.gather(
                        *(_sync_imported_hostname(item, semaphore) for item in pending_hostname_sync),
                        return_exceptions=True,
                    )

                sync_outputs = _aio.run(_sync_all_imported_hostnames())
                for item, output in zip(pending_hostname_sync, sync_outputs):
                    if isinstance(output, BaseException):
                        logger.warning(
                            'Asset import hostname sync failed for device %s (%s)',
                            item['device_id'],
                            type(output).__name__,
                        )
                        hostname_sync_results.append({
                            **item,
                            'status': 'failed',
                            'error': f'主机名同步任务异常（{type(output).__name__}）',
                        })
                    else:
                        hostname_sync_results.append(output)
                for hostname_result in hostname_sync_results:
                    _record_job_stage(
                        hostname_result.get('device_id'), 'hostname', hostname_result.get('status') == 'synced',
                    )

            snmp_identification_results: list[dict] = []
            if pending_snmp_identification:
                import asyncio as _aio
                from services.snmp_import_identification_service import identify_imported_device

                async def _identify_all_imported_devices() -> list:
                    semaphore = _aio.Semaphore(min(5, len(pending_snmp_identification)))
                    model_semaphore = _aio.Semaphore(_import_model_probe_concurrency())  # review #28

                    async def _identify_untracked(item: dict):
                        if item.get('refresh_existing'):
                            from services.snmp_import_identification_service import sync_imported_device_chassis_serials
                            return await sync_imported_device_chassis_serials(
                                item, semaphore, model_semaphore,
                            )
                        return await identify_imported_device(
                            item,
                            semaphore,
                            model_semaphore,
                            user=_user if isinstance(_user, dict) else None,
                            auto_bind_platform=True,
                        )

                    async def _identify(item: dict):
                        try:
                            output = await _identify_untracked(item)
                        except Exception:
                            _record_job_stage(item.get('device_id'), 'identification', False)
                            raise
                        _record_job_stage(
                            item.get('device_id'), 'identification', _import_identity_result_ok(item, output),
                        )
                        return output

                    return await _aio.gather(
                        *(_identify(item) for item in pending_snmp_identification),
                        return_exceptions=True,
                    )

                identity_outputs = _aio.run(_identify_all_imported_devices())
                for item, output in zip(pending_snmp_identification, identity_outputs):
                    if isinstance(output, BaseException):
                        logger.warning(
                            'Asset import SNMP identity task failed for device %s (%s)',
                            item['device_id'],
                            type(output).__name__,
                        )
                        snmp_identification_results.append({
                            **{key: item.get(key) for key in ('device_id', 'row', 'asset_tag', 'hostname', 'ip')},
                            'status': 'identification_failed',
                            'message': 'SNMP 身份识别失败，资产已保存',
                            'platform_binding_status': 'skipped',
                            'platform_profile_id': None,
                            'platform_profile_name': None,
                            'platform_binding_message': 'SNMP 身份识别任务失败，未执行平台自动绑定',
                        })
                        hostname_sync_results.append({
                            **item,
                            'status': 'failed',
                            'hostname': '',
                            'error': f'主机名同步任务异常（{type(output).__name__}）',
                        })
                    else:
                        if output.get('status') == 'identified' and not item.get('refresh_existing'):
                            output['rack_sync'] = _sync_enriched_asset_rack_device(item, _user)
                        hostname_result = output.get('hostname_sync')
                        if isinstance(hostname_result, dict) and not item.get('refresh_existing'):
                            hostname_sync_results.append({
                                **item,
                                **hostname_result,
                                'previous_hostname': hostname_result.get('previous_hostname') or item.get('hostname') or '',
                            })
                        snmp_identification_results.append({
                            key: value for key, value in output.items() if key != 'hostname_sync'
                        })

            hostname_sync_by_device = {
                item['device_id']: item for item in hostname_sync_results
            }
            for row_result in row_results:
                hostname_result = hostname_sync_by_device.get(row_result.get('device_id'))
                if hostname_result:
                    row_result['hostname_sync'] = {
                        'status': hostname_result['status'],
                        'hostname': hostname_result.get('hostname') or '',
                        'error': hostname_result.get('error') or '',
                    }
                    if hostname_result['status'] == 'synced':
                        row_result['hostname'] = hostname_result['hostname']

            snmp_identification_by_device = {
                item['device_id']: item for item in snmp_identification_results
            }
            for row_result in row_results:
                identity_result = snmp_identification_by_device.get(row_result.get('device_id'))
                if identity_result:
                    row_result['snmp_identification'] = {
                        key: identity_result.get(key)
                        for key in (
                            'status', 'message', 'detected_vendor', 'detected_platform',
                            'detected_model', 'synced_model', 'model_source',
                            'identity_source', 'rack_sync',
                            'platform_binding_status', 'platform_profile_id',
                            'platform_profile_name', 'platform_binding_message',
                            'serial_sync',
                        )
                        if identity_result.get(key) is not None
                    }

            if created > 0:
                try:
                    from services.collector_sync_service import trigger_async_monitoring_sync
                    trigger_async_monitoring_sync()
                except Exception:
                    pass
            hostname_sync_failures = [
                item for item in hostname_sync_results if item['status'] == 'failed'
            ]
            enrollment_success_statuses = {
                'added_and_bound',
                'profile_updated_and_bound',
                'found_after_retry_and_bound',
                'profile_updated_after_retry_and_bound',
            }
            enrollment_local_statuses = {'local_snmp'}
            enrollment_failures = [
                item for item in librenms_enrollment_results
                if item['status'] not in enrollment_success_statuses | enrollment_local_statuses
            ]
            librenms_enrollment_items: list[dict] = []
            for row_result in row_results:
                row_number = int(row_result.get('row') or 0)
                if not row_number or str(getattr(items[row_number - 1], 'asset_type', '') or '') != 'network_device':
                    continue
                enrollment_result = row_result.get('librenms_enrollment') or {}
                row_status = str(row_result.get('status') or '')
                default_enrollment_status = (
                    'not_attempted_import_failed' if row_status == 'failed'
                    else 'skipped' if row_status == 'skipped'
                    else 'not_attempted'
                )
                librenms_enrollment_items.append({
                    'row': row_number,
                    'device_id': row_result.get('device_id') or '',
                    'asset_tag': row_result.get('asset_tag') or '',
                    'hostname': row_result.get('hostname') or '',
                    'ip': str(getattr(items[row_number - 1], 'management_ip', '') or ''),
                    'asset_status': row_status,
                    'status': enrollment_result.get('status') or default_enrollment_status,
                    'message': enrollment_result.get('message') or row_result.get('message') or '',
                    'profile_applied': bool(enrollment_result.get('profile_applied')),
                })
            identified_identity_statuses = {
                'identified',
            }
            identified_count = sum(
                1 for item in snmp_identification_results
                if item.get('detected_vendor') or item.get('status') in identified_identity_statuses
            )
            response = {
                'created': created,
                'skipped': skipped,
                'skipped_items': skipped_items,
                'hostname_sync': {
                    'total': len(hostname_sync_results),
                    'succeeded': len(hostname_sync_results) - len(hostname_sync_failures),
                    'failed': len(hostname_sync_failures),
                    'failed_items': hostname_sync_failures,
                },
                'librenms_enrollment': {
                    'total': len(librenms_enrollment_results),
                    'succeeded': sum(1 for item in librenms_enrollment_results if item['status'] in enrollment_success_statuses),
                    'local_snmp': sum(1 for item in librenms_enrollment_results if item['status'] in enrollment_local_statuses),
                    'failed': len(enrollment_failures),
                    'failed_items': enrollment_failures,
                    'items': librenms_enrollment_items,
                },
                'snmp_identification': {
                    'total': len(snmp_identification_results),
                    'identified': identified_count,
                    'unresolved': len(snmp_identification_results) - identified_count,
                    'items': snmp_identification_results,
                },
                'telemetry_setup': {
                    'total': len(telemetry_setup_results),
                    'registered': sum(1 for item in telemetry_setup_results if item['status'] == 'registered'),
                    'failed': sum(1 for item in telemetry_setup_results if item['status'] in {'failed', 'partial'}),
                    'items': telemetry_setup_results,
                },
            }
            return response
        has_pending_network_work = bool(
            pending_hostname_sync or pending_librenms_enrollment or pending_snmp_identification
        )
        if background_tasks is not None and (has_pending_network_work or created > 0):
            def _run_import_post_commit_safely() -> None:
                try:
                    background_response = _finish_import_post_commit()
                except Exception as exc:
                    logger.exception('Asset import post-commit enrichment failed for batch %s', batch_id)
                    if import_job_progress is not None:
                        try:
                            import_job_progress.fail(exc)
                        except Exception:  # noqa: BLE001
                            logger.warning('Asset import job %s failure could not be saved', batch_id, exc_info=True)
                    return
                if import_job_progress is not None:
                    try:
                        from services.asset_import_job_service import summarize_import_response

                        import_job_progress.finish(
                            summarize_import_response(
                                background_response, import_job_progress.counts(final=True),
                            )
                        )
                    except Exception:  # noqa: BLE001
                        logger.warning('Asset import job %s result could not be saved', batch_id, exc_info=True)

            background_tasks.add_task(_run_import_post_commit_safely)
            pending_hostname_ids = {str(item.get("device_id") or "") for item in pending_hostname_sync}
            pending_hostname_ids.update(
                str(item.get("device_id") or "")
                for item in pending_snmp_identification
                if not item.get("refresh_existing")
            )
            pending_enrollment_by_device = {str(item.get("device_id") or ""): item for item in pending_librenms_enrollment}
            pending_snmp_by_device = {str(item.get("device_id") or ""): item for item in pending_snmp_identification}
            for row_result in row_results:
                device_id = str(row_result.get("device_id") or "")
                if not device_id:
                    continue
                if device_id in pending_hostname_ids:
                    row_result["hostname_sync"] = {"status": "pending", "hostname": "", "error": ""}
                if device_id in pending_enrollment_by_device:
                    row_result["librenms_enrollment"] = {"status": "pending", "message": "后台纳管处理中", "profile_applied": False}
                if device_id in pending_snmp_by_device:
                    row_result["snmp_identification"] = {
                        "status": "pending",
                        "message": (
                            "重复资产将使用现有 SNMP 配置重新采集整机 SN"
                            if pending_snmp_by_device[device_id].get("refresh_existing")
                            else "SNMP 识别将在后台继续"
                        ),
                        **({
                            "serial_sync": {
                                "status": "pending",
                                "members_count": 0,
                                "message": "正在按实体关系采集机框及堆叠成员 SN",
                            }
                        } if pending_snmp_by_device[device_id].get("refresh_existing") else {}),
                    }
            pending_hostname_count = len(pending_hostname_ids - {""})
            pending_enrollment_items = list(pending_enrollment_by_device.values())
            pending_snmp_items = list(pending_snmp_by_device.values())
            enrichment_pending = bool(pending_hostname_count or pending_enrollment_items or pending_snmp_items)
            import_job_batch_id = None
            if enrichment_pending:
                # The task only runs after this response is sent, so the job
                # row and tracker exist before the background work starts.
                # total = number of devices queued for background identification.
                pending_job_device_ids = (
                    pending_hostname_ids | set(pending_enrollment_by_device) | set(pending_snmp_by_device)
                ) - {''}
                import_job_batch_id = _create_import_job(_user, batch_id, total=len(pending_job_device_ids))
                if import_job_batch_id:
                    try:
                        from services.asset_import_job_service import ImportJobProgress

                        import_job_progress = ImportJobProgress(import_job_batch_id)
                    except Exception:  # noqa: BLE001
                        logger.warning('Asset import job tracker unavailable for batch %s', batch_id, exc_info=True)
            response = {
                "created": created,
                "skipped": skipped,
                "skipped_items": skipped_items,
                "enrichment_pending": enrichment_pending,
                "hostname_sync": {"total": pending_hostname_count, "succeeded": 0, "failed": 0, "pending": pending_hostname_count, "failed_items": []},
                "librenms_enrollment": {"total": len(pending_enrollment_items), "succeeded": 0, "local_snmp": 0, "failed": 0, "pending": len(pending_enrollment_items), "failed_items": [], "items": [{"device_id": item.get("device_id"), "row": item.get("row"), "hostname": item.get("hostname") or "", "ip": item.get("ip") or "", "status": "pending"} for item in pending_enrollment_items]},
                "snmp_identification": {"total": len(pending_snmp_items), "identified": 0, "unresolved": 0, "pending": len(pending_snmp_items), "items": [{"device_id": item.get("device_id"), "row": item.get("row"), "asset_tag": item.get("asset_tag") or "", "hostname": item.get("hostname") or "", "ip": item.get("ip") or "", "status": "pending", "message": "SNMP 识别将在后台继续"} for item in pending_snmp_items]},
                "telemetry_setup": {
                    "total": len(telemetry_setup_results),
                    "registered": sum(1 for item in telemetry_setup_results if item['status'] == 'registered'),
                    "failed": sum(1 for item in telemetry_setup_results if item['status'] in {'failed', 'partial'}),
                    "items": telemetry_setup_results,
                },
            }
            response.update(_import_job_response_fields(import_job_batch_id))
        else:
            response = _finish_import_post_commit()
            response.update(_import_job_response_fields(None))

        if detailed or atomic:
            response.update({
                'batch_id': batch_id,
                'atomic': atomic,
                'failed': len(failed_items),
                'failed_items': failed_items,
                'results': row_results,
            })
        return response
    finally:
        conn.close()

@router.get("/assets/{asset_id}/verify")
def verify_asset_connectivity(asset_id: str, _user=require_role("Operator")):
    """
    Perform a quick connectivity check:
    1. Ping management IP
    2. Try the configured SSH management port (defaults to 22)
    3. If credentials exist, try SSH login (fast)
    """
    conn = get_db_connection()
    connectivity_slot_acquired = False
    try:
        asset = conn.execute(
            '''SELECT pa.*, s.tenant_id AS site_tenant_id
               FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
              WHERE pa.id = ?''',
            (asset_id,),
        ).fetchone()
        if not asset:
            raise HTTPException(status_code=404, detail="Asset not found")
        _enforce_asset_row_scope(_user, asset, 'verify')

        asset = dict(asset)
        ip = asset.get('management_ip')
        if not ip:
            _audit_asset_event(
                conn,
                event_type='asset.connectivity_verify',
                summary='Asset connectivity verification rejected: no management IP',
                user=_user,
                asset_id=asset_id,
                target_name=asset.get('hostname') or asset_id,
                status='failure',
                details={'reason': 'missing_management_ip'},
            )
            conn.commit()
            return {"success": False, "error": "No management IP configured", "ping": False, "ssh": False}

        # The target is always loaded from the already-authorized asset row;
        # validate it again at the network boundary so legacy rows cannot turn
        # this endpoint into a hostname/metadata/loopback probe.
        ip = _validate_connectivity_target(ip)
        from services.connection_profile import resolve_ssh_port
        try:
            ssh_port = _validate_connectivity_port(resolve_ssh_port(asset))
        except HTTPException:
            raise
        except Exception as exc:
            raise _connectivity_http_error(
                'CONNECTIVITY_PORT_INVALID',
                '资产的 SSH 管理端口配置无效。',
            ) from exc
        _acquire_connectivity_slot(asset_id)
        connectivity_slot_acquired = True

        results = {
            "ping": False,
            "ssh": False,
            "latency": 0,
            "ssh_error": None,
            "ping_error": None
        }

        # 1. Ping Test
        try:
            latency = ping3.ping(ip, timeout=_CONNECTIVITY_TIMEOUT_SECONDS)
            if latency is not None and latency is not False:
                results["ping"] = True
                results["latency"] = round(latency * 1000, 2)
            else:
                results["ping_error"] = "Ping timeout"
        except Exception:
            # Keep network/library details in server logs only.
            results["ping_error"] = "Ping failed or timed out"

        # 2. SSH Port Test (Quick check)
        try:
            with socket.create_connection((ip, ssh_port), timeout=_CONNECTIVITY_TIMEOUT_SECONDS):
                results["ssh_port_open"] = True
        except Exception:
            results["ssh_port_open"] = False
            results["ssh_error"] = "SSH port closed or unreachable"
            _audit_asset_event(
                conn,
                event_type='asset.connectivity_verify',
                summary='Asset connectivity verification completed',
                user=_user,
                asset_id=asset_id,
                target_name=asset.get('hostname') or asset_id,
                status='failure',
                details={
                    'target': ip,
                    'port': ssh_port,
                    'ping': bool(results.get('ping')),
                    'ssh_port_open': False,
                },
            )
            conn.commit()
            return results

        # 3. SSH Login Test (if credentials found)
        # Check physical_assets first, then linked device
        ssh_profile = normalize_ssh_algorithm_profile(asset.get('ssh_algorithm_profile'))
        username = asset.get('username')
        password_enc = asset.get('password')
        password = decrypt_credential(password_enc) if password_enc else ''

        if not username or not password:
            dev = conn.execute('SELECT * FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
            if dev:
                device = dict(dev)
                ssh_profile = normalize_ssh_algorithm_profile(
                    device.get('ssh_algorithm_profile') or ssh_profile
                )
                collector_credentials = resolve_collector_credentials(device, ssh_role='normal')
                ssh_credentials = collector_credentials['ssh']
                username = str(ssh_credentials['username'] or '')
                password = str(ssh_credentials['password'] or '')
                # FORCE linux if it's a server
                if asset['asset_type'] == 'server':
                    platform = 'linux'
                else:
                    platform = dev['platform']
            else:
                platform = _platform_from_vendor(asset['vendor'], asset['asset_type'])
        else:
            if asset['asset_type'] == 'server':
                platform = 'linux'
            else:
                platform = _platform_from_vendor(asset['vendor'], asset['asset_type'])

        if username and password:
            try:
                # Use Scrapli for a quick "fast" login
                # We just want to see if we can get a prompt
                import platform as platform_module
                device_config = {
                    "host": ip,
                    "port": ssh_port,
                    "auth_username": username,
                    "auth_password": password,
                    "platform": platform or "linux",
                    "auth_strict_key": False,
                    "timeout_socket": _CONNECTIVITY_SSH_TIMEOUT_SECONDS,
                    "timeout_transport": _CONNECTIVITY_SSH_TIMEOUT_SECONDS,
                }

                # Keep the onboarding probe on the same cross-vendor SSH
                # algorithm profile as the normal drivers.
                if platform_module.system() == 'Windows':
                    device_config['transport'] = 'paramiko'
                    device_config['transport_options'] = {
                        'paramiko_open_options': {
                            **build_paramiko_compatibility_kwargs(ssh_profile),
                        }
                    }
                else:
                    device_config['transport_options'] = {
                        'open_cmd': build_system_ssh_open_cmd(ssh_profile),
                    }

                if asset['asset_type'] == 'server':
                    # FOR SERVERS: Use direct Paramiko to avoid prompt detection complexity
                    import paramiko
                    client = paramiko.SSHClient()
                    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                    try:
                        client.connect(
                            hostname=ip,
                            username=username,
                            password=password,
                            port=ssh_port,
                            timeout=_CONNECTIVITY_SSH_TIMEOUT_SECONDS,
                            **build_paramiko_compatibility_kwargs(ssh_profile),
                        )
                        results["ssh"] = True
                        results["ssh_summary"] = "SSH 登录验证成功 (直接认证通过)"
                    finally:
                        client.close()
                else:
                    # FOR NETWORK DEVICES: Use Scrapli for full stateful check
                    with Scrapli(**device_config) as conn_ssh:
                        results["ssh"] = True
                        results["ssh_summary"] = f"SSH 登录验证成功 ({platform} 提示符已捕获)"
            except Exception as e:
                err_str = str(e)
                logger.error(f"Asset verification failed for {ip}: {err_str}", exc_info=True)
                # Humanize the error for the UI
                err_code = get_ssh_error_code(err_str)
                if err_code == 'ssh_authentication_failed':
                    results["ssh_error"] = "认证失败：用户名或密码错误，或服务器禁用了密码登录"
                elif err_code == 'ssh_transport_timeout':
                    results["ssh_error"] = "连接超时：网络不通或 SSH 服务未响应"
                elif 'ScrapliConnectionNotOpened' in err_str:
                    results["ssh_error"] = "连接未建立：请检查 IP 和端口"
                else:
                    # 不将原始 Python 异常暴露给前端
                    results["ssh_error"] = "服务内部异常，请联系管理员查看后端日志"
        else:
            results["ssh_error"] = "No credentials provided for login test"

        _audit_asset_event(
            conn,
            event_type='asset.connectivity_verify',
            summary='Asset connectivity verification completed',
            user=_user,
            asset_id=asset_id,
            target_name=asset.get('hostname') or asset_id,
            status='success' if results.get('ping') or results.get('ssh_port_open') else 'failure',
            details={
                'target': ip,
                'port': ssh_port,
                'ping': bool(results.get('ping')),
                'ssh_port_open': bool(results.get('ssh_port_open')),
                'ssh': bool(results.get('ssh')),
            },
        )
        return results
    finally:
        conn.close()
        if connectivity_slot_acquired:
            _CONNECTIVITY_SEMAPHORE.release()


TAKEOVER_CONCURRENCY = int(os.environ.get('TAKEOVER_CONCURRENCY', '10'))
TAKEOVER_MAX_LIMIT = 100

def _run_batch_takeover(tasks: list[dict]):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from services.password_rotation_service import rotate_password

    start_time = time.time()
    total_tasks = len(tasks)
    logger.info(f"[Batch Takeover] Starting batch takeover task for {total_tasks} devices... Concurrency limit: {TAKEOVER_CONCURRENCY} at a time.")

    success_count = 0
    failed_count = 0

    def _worker(task):
        nonlocal success_count, failed_count
        dev_id = task['dev_id']
        a_id = task['a_id']
        old_lc = task['old_lc']
        hostname = task['hostname']

        try:
            # Re-fetch current device state to check auth_model
            bg_conn_init = get_db_connection()
            try:
                dev_state = bg_conn_init.execute('SELECT auth_model, hostname FROM devices WHERE id = ?', (dev_id,)).fetchone()
            finally:
                bg_conn_init.close()

            auth_model = dev_state['auth_model'] if dev_state else 'single'
            hostname = dev_state['hostname'] if dev_state else dev_id

            # Start the atomic takeover sequence.
            logger.info(f"[Takeover] Starting Admin role for {hostname}")
            admin_result = rotate_password(dev_id, role='admin')
            if not admin_result or not admin_result.get('success'):
                raise Exception(f"特权账号改密失败: {admin_result.get('message') if admin_result else '连接超时'}")
            logger.info(f"[Takeover] Admin role success for {hostname}")

            if auth_model == 'dual':
                logger.info(f"[Takeover] Starting Normal role for {hostname}")
                normal_result = rotate_password(dev_id, role='normal')
                if not normal_result or not normal_result.get('success'):
                    raise Exception(f"普通账号改密失败: {normal_result.get('message') if normal_result else '连接超时'}")
                logger.info(f"[Takeover] Normal role success for {hostname}")

            # SUCCESS: Commit lifecycle change and clear errors
            logger.info(f"[Takeover] Takeover success for {hostname}. Transitioning to production.")
            bg_conn = get_db_connection()
            try:
                bg_conn.execute(
                    "UPDATE devices SET rotation_status = 'completed', onboarding_status = 'active', lifecycle_status = 'production', status = 'online', is_managed = 1, takeover_error = '' WHERE id = ?",
                    (dev_id,)
                )
                tag_service.sync_device_status_tag(bg_conn, dev_id, 'online')
                bg_conn.execute(
                    "UPDATE physical_assets SET lifecycle_status = 'production', is_managed = 1, takeover_error = '' WHERE id = ?",
                    (a_id,)
                )
                bg_conn.commit()
            finally:
                bg_conn.close()
            success_count += 1

        except Exception as e:
            err_msg = str(e)
            logger.error(f"[Takeover] FAILED for {dev_id}: {err_msg}")
            failed_count += 1
            try:
                bg_conn_fail = get_db_connection()
                # Rollback lifecycle status on failure
                bg_conn_fail.execute(
                    "UPDATE devices SET rotation_status = 'failed', lifecycle_status = ?, takeover_error = ? WHERE id = ?",
                    (old_lc, err_msg, dev_id)
                )
                bg_conn_fail.execute(
                    'UPDATE physical_assets SET lifecycle_status = ?, takeover_error = ? WHERE id = ?',
                    (old_lc, err_msg, a_id)
                )
                bg_conn_fail.commit()
                bg_conn_fail.close()
            except Exception:
                pass

    with ThreadPoolExecutor(max_workers=TAKEOVER_CONCURRENCY) as executor:
        executor.map(_worker, tasks)

    duration = round(time.time() - start_time, 2)
    logger.info(f"[Batch Takeover] Done - {success_count} succeeded, {failed_count} failed. Concurrency limit: {TAKEOVER_CONCURRENCY}. Total elapsed time: {duration} seconds.")


@router.post('/assets/takeover/batch')
def batch_takeover(body: BatchTakeoverRequest, _user=require_role("Administrator")):
    """
    Batch transition multiple assets to production state, triggering atomic takeover.
    """
    if len(body.asset_ids) > TAKEOVER_MAX_LIMIT:
        raise HTTPException(status_code=400, detail=f'批量上收的设备数量超过上限（最多支持 {TAKEOVER_MAX_LIMIT} 台设备）')

    results = []
    tasks = []

    conn = get_db_connection()
    try:
        for asset_id in body.asset_ids:
            try:
                # First check old lifecycle
                row = conn.execute(
                    '''SELECT pa.id, pa.lifecycle_status, pa.site_id,
                              s.tenant_id AS site_tenant_id
                         FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
                        WHERE pa.id = ?''',
                    (asset_id,),
                ).fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail='Asset not found')
                _enforce_asset_row_scope(_user, row, 'update')
                old_lc = row['lifecycle_status']

                # Check linked device
                device_row = conn.execute(
                    'SELECT id, hostname, ip_address, credential_id, admin_credential_id '
                    'FROM devices WHERE asset_id = ?',
                    (asset_id,),
                ).fetchone()
                if not device_row:
                    raise HTTPException(status_code=404, detail='Linked device not found')
                dev_id = device_row['id']
                hostname = device_row['hostname']

                # A device bound to the credential center must be changed through
                # the credential sync workflow.  Starting takeover here would
                # only fail later in the background worker and leave the user
                # with a misleading "started" message.
                credential_ids = [
                    value for value in (device_row['credential_id'], device_row['admin_credential_id'])
                    if value
                ]
                shared_credential_ids: list[str] = []
                shared_credential_names: list[str] = []
                for credential_id in credential_ids:
                    credential_row = conn.execute(
                        'SELECT id, credential_name, account_role FROM credentials WHERE id = ?',
                        (credential_id,),
                    ).fetchone()
                    if credential_is_shared(conn, credential_id, dict(credential_row) if credential_row else None, device_hostname=hostname):
                        shared_credential_ids.append(credential_id)
                        if credential_row:
                            shared_credential_names.append(str(credential_row['credential_name'] or credential_id))

                if shared_credential_ids:
                    results.append({
                        'id': asset_id,
                        'status': 'blocked_credential',
                        'hostname': hostname,
                        'management_ip': device_row['ip_address'] or '',
                        'credential_id': device_row['credential_id'] if device_row['credential_id'] in shared_credential_ids else '',
                        'admin_credential_id': device_row['admin_credential_id'] if device_row['admin_credential_id'] in shared_credential_ids else '',
                        'credential_name': '、'.join(shared_credential_names),
                        'message': '该设备已绑定凭据，不能执行批量口令上收；请从凭据中心发起密码同步',
                    })
                    continue

                # Run update_asset with run_bg_rotate=False
                update_asset(
                    asset_id,
                    AssetUpdate(lifecycle_status='production'),
                    run_bg_rotate=False,
                    _user=_user,
                )

                tasks.append({
                    'dev_id': dev_id,
                    'a_id': asset_id,
                    'old_lc': old_lc,
                    'hostname': hostname
                })

                results.append({
                    'id': asset_id,
                    'status': 'triggered',
                    'hostname': hostname,
                    'management_ip': device_row['ip_address'] or '',
                    'message': 'Takeover process started in background'
                })
            except HTTPException as e:
                results.append({
                    'id': asset_id,
                    'status': 'error',
                    'message': str(e.detail)
                })
            except Exception as e:
                results.append({
                    'id': asset_id,
                    'status': 'error',
                    'message': str(e)
                })
    finally:
        conn.close()

    if tasks:
        import threading
        threading.Thread(
            target=_run_batch_takeover,
            args=(tasks,),
            daemon=True
        ).start()

    return {
        'results': results,
        'triggered_count': sum(1 for item in results if item['status'] == 'triggered'),
        'blocked_count': sum(1 for item in results if item['status'] == 'blocked_credential'),
    }


# ── Stack Member Inventory & Reconciliation ───────────────────────────────────

class StackMemberImportRow(BaseModel):
    row_number: Optional[int] = None
    stack_asset_tag: str = Field(..., min_length=1, max_length=128)
    member_number: int = Field(..., ge=1, le=64)
    physical_asset_tag: str = Field(default='', max_length=128)
    serial_number: str = Field(default='', max_length=128)
    model: str = Field(default='', max_length=128)
    rack_id: Optional[str] = None
    rack_name: str = Field(default='', max_length=128)
    u_start: Optional[int] = Field(default=None, ge=1, le=60)
    u_height: int = Field(default=1, ge=1, le=48)
    notes: str = Field(default='', max_length=500)


class StackMemberImportRequest(BaseModel):
    rows: list[StackMemberImportRow] = Field(..., min_length=1, max_length=1000)


class StackMemberReplaceRequest(BaseModel):
    new_serial_number: str = Field(..., min_length=1, max_length=128)
    new_physical_asset_tag: str = Field(default='', max_length=128)
    new_model: str = Field(default='', max_length=128)
    notes: str = Field(default='', max_length=500)
    transfer_placement: bool = False


def _load_scoped_asset_for_stack(conn, asset_id: str, user, action: str = 'view'):
    row = conn.execute(
        '''SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id
           FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id
          WHERE pa.id = ?''',
        (asset_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='Asset not found')
    _enforce_asset_row_scope(user, row, action)
    return row


@router.get('/assets/{asset_id}/stack-members')
def api_list_stack_members(
    asset_id: str,
    include_history: bool = Query(default=False),
    user=require_role("Viewer"),
):
    """List physical chassis members registered under a logical stack asset."""
    from services.stack_member_service import list_stack_members
    conn = get_db_connection()
    try:
        _load_scoped_asset_for_stack(conn, asset_id, user, 'view')
        return {'items': list_stack_members(asset_id, include_history=include_history, conn=conn)}
    finally:
        conn.close()


@router.post('/assets/{asset_id}/stack-members', status_code=201)
def api_create_stack_member(
    asset_id: str,
    body: StackMemberCreate,
    user=require_role("Operator"),
):
    """Manually register a physical member under a logical stack asset."""
    from services.stack_member_service import create_stack_member
    conn = get_db_connection()
    try:
        asset_row = _load_scoped_asset_for_stack(conn, asset_id, user, 'update')
        tenant_id = str(asset_row['site_tenant_id'] or '').strip() or tenant_id_for_write(user=user)
        try:
            created = create_stack_member(
                asset_id,
                member_number=body.member_number,
                serial_number=body.serial_number,
                physical_asset_tag=body.physical_asset_tag,
                model=body.model,
                u_height=body.u_height,
                role=body.role,
                notes=body.notes,
                tenant_id=tenant_id,
                audit_context={
                    'actor_username': user.get('username', ''),
                    'actor_role': user.get('role', ''),
                },
                conn=conn,
            )
            conn.commit()
        except LookupError as exc:
            conn.rollback()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            conn.rollback()
            msg = str(exc)
            status = 409 if any(k in msg.lower() for k in ('already', 'duplicate', 'conflict', '已存在')) else 422
            raise HTTPException(status_code=status, detail=msg) from exc
        invalidate_read_cache('rack_page')
        return created
    finally:
        conn.close()


@router.patch('/assets/stack-members/{member_id}')
def api_update_stack_member(
    member_id: str,
    body: StackMemberUpdate,
    user=require_role("Operator"),
):
    """Update physical stack member metadata (never independently mutates rack placement)."""
    from services.stack_member_service import update_stack_member
    conn = get_db_connection()
    try:
        member_row = conn.execute(
            'SELECT id, asset_id FROM asset_stack_members WHERE id = ?',
            (member_id,),
        ).fetchone()
        if not member_row:
            raise HTTPException(status_code=404, detail=f'Stack member not found: {member_id}')
        _load_scoped_asset_for_stack(conn, str(member_row['asset_id']), user, 'update')
        updates = body.model_dump(exclude_unset=True)
        try:
            updated = update_stack_member(
                member_id,
                audit_context={
                    'actor_username': user.get('username', ''),
                    'actor_role': user.get('role', ''),
                },
                conn=conn,
                **updates,
            )
            conn.commit()
        except LookupError as exc:
            conn.rollback()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            conn.rollback()
            msg = str(exc)
            status = 409 if any(k in msg.lower() for k in ('already', 'duplicate', 'conflict', '已存在')) else 422
            raise HTTPException(status_code=status, detail=msg) from exc
        invalidate_read_cache('rack_page')
        return updated
    finally:
        conn.close()


@router.post('/assets/stack-members/import-preview')
def api_preview_stack_member_import(
    body: StackMemberImportRequest,
    user=require_role("Operator"),
):
    """Preview stack member sheet rows with conflict detection before commit."""
    from services.stack_member_service import preview_stack_member_import
    tenant_id = tenant_id_for_write(user=user)
    return preview_stack_member_import(
        [row.model_dump() for row in body.rows],
        tenant_id=tenant_id,
    )


@router.post('/assets/stack-members/import-commit', status_code=201)
def api_commit_stack_member_import(
    body: StackMemberImportRequest,
    user=require_role("Operator"),
):
    """Idempotently commit validated stack member rows linked to logical stack assets."""
    from services.stack_member_service import commit_stack_member_import
    tenant_id = tenant_id_for_write(user=user)
    try:
        result = commit_stack_member_import(
            [row.model_dump() for row in body.rows],
            tenant_id=tenant_id,
            audit_context={
                'actor_username': user.get('username', ''),
                'actor_role': user.get('role', ''),
            },
        )
        invalidate_read_cache('rack_page')
        return result
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post('/assets/{asset_id}/stack-members/reconcile-snmp')
def api_reconcile_stack_members(
    asset_id: str,
    user=require_role("Operator"),
):
    """Reconcile active stack members against SNMP chassis observations without overwriting operator data."""
    from services.stack_member_service import reconcile_stack_members_with_snmp
    conn = get_db_connection()
    try:
        _load_scoped_asset_for_stack(conn, asset_id, user, 'update')
    finally:
        conn.close()
    result = reconcile_stack_members_with_snmp(asset_id)
    invalidate_read_cache('rack_page')
    return result


@router.post('/assets/stack-members/{member_id}/replace')
def api_replace_stack_member(
    member_id: str,
    body: StackMemberReplaceRequest,
    user=require_role("Operator"),
):
    """Retire a chassis member and install a replacement at the same stack slot and rack position."""
    from services.stack_member_service import replace_stack_member
    conn = get_db_connection()
    try:
        member_row = conn.execute(
            'SELECT id, asset_id FROM asset_stack_members WHERE id = ?',
            (member_id,),
        ).fetchone()
        if not member_row:
            raise HTTPException(status_code=404, detail=f'Stack member not found: {member_id}')
        _load_scoped_asset_for_stack(conn, str(member_row['asset_id']), user, 'update')
    finally:
        conn.close()
    try:
        result = replace_stack_member(
            member_id,
            new_serial_number=body.new_serial_number,
            new_physical_asset_tag=body.new_physical_asset_tag,
            new_model=body.new_model,
            notes=body.notes,
            transfer_placement=body.transfer_placement,
            audit_context={
                'actor_username': user.get('username', ''),
                'actor_role': user.get('role', ''),
            },
        )
        invalidate_read_cache('rack_page')
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
