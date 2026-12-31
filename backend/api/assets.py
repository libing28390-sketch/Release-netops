"""
assets.py - Physical Asset Management (PAM) API
Provides CRUD for servers and network devices with physical/location metadata.
When asset_type='network_device', a linked record in the `devices` table is
auto-created / synced / cascade-deleted so that the asset registry serves as
the single source of truth (Plan-A).
"""
import json
import os
import re
import uuid
import logging
import threading
import time
import ipaddress
from collections import deque
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import ClassVar, Literal, Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator
from database import get_db_connection
from core.crypto import encrypt_credential, decrypt_credential
from core.rbac import enforce_resource_scope, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write
from core.context import request_id_var
from drivers.ssh_compat import (build_paramiko_compatibility_kwargs, build_system_ssh_open_cmd, get_ssh_error_code, normalize_ssh_algorithm_profile)
from services import tag_service, rack_scope_service
from services.vault_service import credential_is_shared, resolve_collector_credentials
from services.site_identity_service import (ReservedSystemSiteError, is_reserved_system_site, resolve_canonical_site_id)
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
_ASSET_IMMUTABLE_AFTER_CREATE_FIELDS = ( 'asset_type', 'asset_tag', 'vendor', 'model', 'hostname', 'management_ip', 'u_height',)
_ASSET_IDENTITY_LABELS = {'hostname': '主机名', 'asset_tag': '资产编号', 'serial_number': '序列号', 'management_ip': '管理IP'}
_RACK_ENRICHMENT_FIELDS = (
    'rack_id', 'rack_position', 'rack_mount_kind', 'rack_height_u',
    'rack_placement_status', 'rack_placement_source', 'rack_dimension_status',
    'rack_location_note', 'rack_model_key', 'planned_start_u', 'u_height',
    'device_role', 'power_watts',
)
_ASSET_RACK_SYNC_FIELDS = frozenset({  *_RACK_ENRICHMENT_FIELDS, 'hostname', 'rack', 'rack_unit', 'serial_number', 'vendor', 'model', 'asset_origin', })
_ASSET_DEVICE_SYNC_FIELDS = frozenset({
    'asset_type', 'hostname', 'management_ip', 'serial_number', 'model', 'device_role', 'site_id', 'lifecycle_status',
    'vendor', 'platform', 'connection_method', 'ssh_algorithm_profile', 'snmp_port', 'snmp_collection_enabled',
    'snmp_credential_id', 'auth_model', 'device_category', 'function', 'zone', 'power_watts', 'management_port',
    'snmp_community', 'username', 'normal_username', 'admin_username', 'password', 'normal_password',
    'admin_password', 'enable_password', 'credential_id', 'admin_credential_id',
})
_ASSET_MONITORING_SYNC_FIELDS = frozenset({
    'asset_type', 'hostname', 'management_ip', 'status', 'lifecycle_status', 'vendor', 'platform',
    'connection_method', 'management_port', 'snmp_port', 'snmp_credential_id', 'snmp_community',
    'snmp_collection_enabled', 'credential_id', 'admin_credential_id',
})
_ONLINE_STATUS_SQL = "COALESCE(NULLIF(LOWER(BTRIM(d.status)), ''), 'pending')"
_DCIM_PLACEMENT_PAYLOAD_FIELDS = (
    'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
    'rack_height_u', 'rack_placement_status', 'rack_placement_source',
    'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'planned_start_u',
)
_DISALLOWED_PILOT_VALUE_FIELDS = (
    'password', 'normal_password', 'admin_password', 'enable_password',
    'username', 'normal_username', 'admin_username',
    'credential_id', 'admin_credential_id',
    'snmp_community', 'community', 'snmp_credential_id', 'snmp_credential_name',
    'winrm_cert_fingerprint', 'takeover_exempt_reason',
    'web_profiles', 'remote_desktop_profiles', 'telemetry_config',
)
_DISALLOWED_PILOT_EXTRA_EXACT = frozenset({
    'auto_rotate', 'enable_rotation', 'password_rotation', 'snmp_v3', 'community',
    'ssh_key', 'ssh_private_key', 'ssh_password', 'ssh_username', 'ssh_port',
    'ssh_user', 'telemetry_enabled',
})
_DISALLOWED_PILOT_EXTRA_PREFIXES = (
    'snmp_v3_', 'snmp_', 'ssh_', 'telemetry_', 'winrm_', 'auto_rotate', 'pam_', 'rotation_',
)
_DISALLOWED_PILOT_EXTRA_SUBSTRINGS = ('password', 'secret', 'private_key', 'snmp_community', 'community')
_DISALLOWED_DCIM_EXTRA_EXACT = frozenset({'u_start', 'rack', 'device_type_id', 'planned_start_u'})

def _asset_license_flags() -> tuple[bool, bool, bool, bool]:
    """Return (has_monitoring, has_pam, has_dcim, is_ledger_only) from active license."""
    from core.device_access_policy import has_any_device_access_module
    from core.license import get_license_status
    st = get_license_status()
    has_mon = st.has_module('monitoring')
    has_pam = st.has_module('pam')
    has_dcim = st.has_module('dcim')
    return has_mon, has_pam, has_dcim, (not has_any_device_access_module(st))

def _require_asset_protocol(protocol: str, *, required_module: str, message: str, row_number: int | None = None) -> None:
    from core.device_access_policy import allowed_device_protocols
    from core.license import get_license_status
    if protocol not in allowed_device_protocols(get_license_status()):
        _raise_module_disabled(required_module, row_number=row_number, message=message)

def _online_status_sql(has_monitoring: bool) -> str:
    return _ONLINE_STATUS_SQL if has_monitoring else "'unmonitored'"

def _raise_module_disabled(module: str, *, field: str | None = None, row_number: int | None = None, message: str | None = None) -> None:
    detail: dict = {
        'code': 'LICENSE_MODULE_DISABLED',
        'module': module,
        'error_type': 'module_disabled',
        'message': message or f"当前许可证未启用 {module} 模块，不支持此操作。",
    }
    if field is not None:
        detail['field'] = field
    if row_number is not None:
        detail['row'] = row_number
    detail['details'] = {k: detail[k] for k in ('module', 'error_type', 'field', 'row') if k in detail}
    raise HTTPException(status_code=403, detail=detail)

def _raise_disallowed_pilot_field(field: str, *, row_number: int | None = None) -> None:
    detail: dict = {
        'code': 'FIELD_NOT_ALLOWED_IN_LICENSE_MODE',
        'error_type': 'disallowed_field',
        'field': field,
        'message': f"当前纯资产台账模式不允许提交字段「{field}」（当前未启用任何设备接入模块）。",
    }
    if row_number is not None:
        detail['row'] = row_number
    detail['details'] = {k: detail[k] for k in ('field', 'error_type', 'row') if k in detail}
    raise HTTPException(status_code=422, detail=detail)

def _is_non_empty_payload_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True

def _reject_disallowed_dcim_fields(body, *, has_dcim: bool, existing_row=None, row_number: int | None = None) -> None:
    if has_dcim:
        return
    row_keys = set(existing_row.keys()) if existing_row is not None else set()
    fields_set = getattr(body, 'model_fields_set', set()) or set()
    for field in _DCIM_PLACEMENT_PAYLOAD_FIELDS:
        if field not in fields_set:
            continue
        val = getattr(body, field, None)
        if existing_row is not None and field in row_keys:
            if (val is None and field not in ('planned_start_u', 'rack_id')) or val == existing_row[field]:
                continue
            if not _is_non_empty_payload_value(val) and not _is_non_empty_payload_value(existing_row[field]):
                continue
        elif not _is_non_empty_payload_value(val):
            continue
        _raise_module_disabled(
            'dcim',
            field=field,
            row_number=row_number,
            message=f"当前许可证未启用 dcim 模块，不允许修改机柜/上架字段「{field}」。",
        )
    extras = getattr(body, 'model_extra', None) or {}
    for key, val in extras.items():
        norm = str(key or '').strip().lower()
        if (norm in _DISALLOWED_DCIM_EXTRA_EXACT or norm.startswith('rack_')) and _is_non_empty_payload_value(val):
            _raise_module_disabled(
                'dcim',
                field=str(key),
                row_number=row_number,
                message=f"当前许可证未启用 dcim 模块，不允许设置机柜/上架字段「{key}」。",
            )

def _reject_disallowed_pilot_fields(body, *, is_ledger_only: bool, existing_row=None, row_number: int | None = None) -> None:
    if not is_ledger_only:
        return
    row_keys = set(existing_row.keys()) if existing_row is not None else set()
    fields_set = getattr(body, 'model_fields_set', set()) or set()
    for field in _DISALLOWED_PILOT_VALUE_FIELDS:
        if not hasattr(body, field):
            continue
        val = getattr(body, field, None)
        if not _is_non_empty_payload_value(val):
            continue
        if existing_row is not None and field in row_keys and val == existing_row[field]:
            continue
        _raise_disallowed_pilot_field(field, row_number=row_number)
    if 'snmp_collection_enabled' in fields_set and getattr(body, 'snmp_collection_enabled', None) is True:
        if existing_row is None or not bool(existing_row['snmp_collection_enabled'] if 'snmp_collection_enabled' in row_keys else False):
            _raise_disallowed_pilot_field('snmp_collection_enabled', row_number=row_number)
    if 'snmp_optical_power_mode' in fields_set:
        op_mode = str(getattr(body, 'snmp_optical_power_mode', '') or '').strip().lower()
        if op_mode and op_mode != 'auto':
            if existing_row is None or str(existing_row['snmp_optical_power_mode'] if 'snmp_optical_power_mode' in row_keys else '').strip().lower() != op_mode:
                _raise_disallowed_pilot_field('snmp_optical_power_mode', row_number=row_number)
    if 'winrm_enabled' in fields_set and getattr(body, 'winrm_enabled', None) is True:
        if existing_row is None or not bool(existing_row['winrm_enabled'] if 'winrm_enabled' in row_keys else False):
            _raise_disallowed_pilot_field('winrm_enabled', row_number=row_number)
    if 'ssh_algorithm_profile' in fields_set:
        prof = str(getattr(body, 'ssh_algorithm_profile', '') or '').strip().lower()
        if prof and prof != 'auto':
            if existing_row is None or str(existing_row['ssh_algorithm_profile'] if 'ssh_algorithm_profile' in row_keys else '').strip().lower() != prof:
                _raise_disallowed_pilot_field('ssh_algorithm_profile', row_number=row_number)
    if 'snmp_port' in fields_set:
        sp = getattr(body, 'snmp_port', None)
        if sp not in (None, 161):
            if existing_row is None or (existing_row['snmp_port'] if 'snmp_port' in row_keys else None) != sp:
                _raise_disallowed_pilot_field('snmp_port', row_number=row_number)
    extras = getattr(body, 'model_extra', None) or {}
    for key, val in extras.items():
        if val is None or (isinstance(val, str) and not val.strip()):
            continue
        norm = str(key or '').strip().lower()
        if (
            norm in _DISALLOWED_PILOT_EXTRA_EXACT
            or norm.startswith(_DISALLOWED_PILOT_EXTRA_PREFIXES)
            or any(sub in norm for sub in _DISALLOWED_PILOT_EXTRA_SUBSTRINGS)
        ):
            _raise_disallowed_pilot_field(str(key), row_number=row_number)

def _scalar_count(conn, sql: str, params: tuple = ()) -> int:
    row = conn.execute(sql, params).fetchone()
    if row is None:
        return 0
    if isinstance(row, dict):
        return int(next(iter(row.values())) or 0)
    return int(row[0] or 0)

def _build_protected_references_http_error(refs: dict[str, int], *, has_dcim: bool, operation: str = 'delete') -> HTTPException:
    total = sum(refs.values())
    if not has_dcim:
        return HTTPException(
            status_code=409,
            detail={
                'code': 'ASSET_PROTECTED_REFERENCES',
                'message': '该资产存在受保护的跨模块关联引用，无法执行此操作。',
                'operation': operation,
                'reference_count': total,
                'details': {'operation': operation, 'reference_count': total},
            },
        )
    return HTTPException(
        status_code=409,
        detail={
            'code': 'ASSET_PROTECTED_REFERENCES',
            'message': '该资产仍被机柜、ODF、光纤或空间布局引用，请先解除关联后再执行此操作。',
            'operation': operation,
            'reference_count': total,
            'references': refs,
            'details': {'operation': operation, 'reference_count': total, 'references': refs},
        },
    )

def _batch_protected_asset_reference_errors(conn, asset_ids: list[str], *, has_dcim: bool, operation: str = 'delete') -> dict[str, HTTPException]:
    """Batch-check protected DCIM/ODF/fiber/spatial references across multiple assets."""
    ids = list(dict.fromkeys(str(aid) for aid in asset_ids if aid))
    if not ids:
        return {}
    ph = ','.join('?' for _ in ids)
    refs_by_asset: dict[str, dict[str, int]] = {}

    def _add_ref(asset_id: str, key: str, count: int) -> None:
        if count > 0:
            bucket = refs_by_asset.setdefault(asset_id, {})
            bucket[key] = bucket.get(key, 0) + count

    for row in conn.execute(
        "SELECT target_asset_id, COUNT(*) AS cnt FROM ("
        f"SELECT rd.id, rd.asset_id AS target_asset_id FROM rack_devices rd WHERE rd.asset_id IN ({ph}) "
        "UNION "
        "SELECT rd.id, asm.asset_id AS target_asset_id FROM rack_devices rd "
        "JOIN asset_stack_members asm ON asm.id = rd.stack_member_id "
        f"WHERE COALESCE(rd.stack_member_id, '') <> '' AND asm.asset_id IN ({ph})"
        ") matched_rd GROUP BY target_asset_id",
        ids + ids,
    ).fetchall():
        _add_ref(str(row['target_asset_id']), 'rack_devices', int(row['cnt'] or 0))

    asset_by_device: dict[str, str] = {}
    for row in conn.execute(f"SELECT id, asset_id FROM devices WHERE asset_id IN ({ph})", ids).fetchall():
        did = str(row['id'] or '')
        aid = str(row['asset_id'] or '')
        if did and aid:
            asset_by_device[did] = aid

    if asset_by_device:
        device_ids = list(asset_by_device.keys())
        dph = ','.join('?' for _ in device_ids)
        for row in conn.execute(
            "SELECT device_id, COUNT(*) AS cnt FROM ("
            f"SELECT id, a_device_id AS device_id FROM odf_ports WHERE a_device_id IN ({dph}) "
            "AND (LOWER(COALESCE(status, 'occupied')) NOT IN ('idle', 'free', 'available') "
            "OR LOWER(COALESCE(allocation_state, '')) IN ('occupied', 'reserved')) "
            "UNION "
            f"SELECT id, z_device_id AS device_id FROM odf_ports WHERE z_device_id IN ({dph}) "
            "AND (LOWER(COALESCE(status, 'occupied')) NOT IN ('idle', 'free', 'available') "
            "OR LOWER(COALESCE(allocation_state, '')) IN ('occupied', 'reserved'))"
            ") matched_odf GROUP BY device_id",
            device_ids + device_ids,
        ).fetchall():
            aid = asset_by_device.get(str(row['device_id'] or ''))
            if aid:
                _add_ref(aid, 'odf_ports', int(row['cnt'] or 0))

        for row in conn.execute(
            f"SELECT fe.device_id, COUNT(*) AS cnt FROM fiber_endpoints fe WHERE fe.device_id IN ({dph}) AND ("
            "LOWER(COALESCE(fe.status, 'active')) IN ('active', 'reserved', 'fault') "
            "OR EXISTS (SELECT 1 FROM fiber_connections fc WHERE fc.src_endpoint_id = fe.id OR fc.dst_endpoint_id = fe.id)"
            ") GROUP BY fe.device_id",
            device_ids,
        ).fetchall():
            aid = asset_by_device.get(str(row['device_id'] or ''))
            if aid:
                _add_ref(aid, 'fiber_endpoints', int(row['cnt'] or 0))

    for row in conn.execute(
        f"SELECT asset_id, COUNT(*) AS cnt FROM spatial_layout_items WHERE asset_id IN ({ph}) GROUP BY asset_id",
        ids,
    ).fetchall():
        _add_ref(str(row['asset_id']), 'spatial_layout_items', int(row['cnt'] or 0))

    return {
        aid: _build_protected_references_http_error(refs, has_dcim=has_dcim, operation=operation)
        for aid, refs in refs_by_asset.items()
        if refs
    }

def _assert_no_protected_asset_references(conn, asset_id: str, *, has_dcim: bool, operation: str = 'delete') -> None:
    """Block destructive asset deletion or site moves while active DCIM/ODF/fiber references exist."""
    refs: dict[str, int] = {}
    rack_cnt = _scalar_count(
        conn,
        "SELECT COUNT(*) FROM rack_devices WHERE asset_id = ? "
        "OR (COALESCE(stack_member_id, '') <> '' AND stack_member_id IN (SELECT id FROM asset_stack_members WHERE asset_id = ?))",
        (asset_id, asset_id),
    )
    if rack_cnt > 0:
        refs['rack_devices'] = rack_cnt
    dev_row = conn.execute('SELECT id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
    device_id = str((dev_row['id'] if isinstance(dev_row, dict) else dev_row[0]) or '') if dev_row else ''
    if device_id:
        odf_cnt = _scalar_count(
            conn,
            "SELECT COUNT(*) FROM odf_ports "
            "WHERE (a_device_id = ? OR z_device_id = ?) "
            "AND (LOWER(COALESCE(status, 'occupied')) NOT IN ('idle', 'free', 'available') "
            "OR LOWER(COALESCE(allocation_state, '')) IN ('occupied', 'reserved'))",
            (device_id, device_id),
        )
        if odf_cnt > 0:
            refs['odf_ports'] = odf_cnt
        fiber_cnt = _scalar_count(
            conn,
            "SELECT COUNT(*) FROM fiber_endpoints fe "
            "WHERE fe.device_id = ? AND ("
            "LOWER(COALESCE(fe.status, 'active')) IN ('active', 'reserved', 'fault') "
            "OR EXISTS (SELECT 1 FROM fiber_connections fc WHERE fc.src_endpoint_id = fe.id OR fc.dst_endpoint_id = fe.id))",
            (device_id,),
        )
        if fiber_cnt > 0:
            refs['fiber_endpoints'] = fiber_cnt
    spatial_cnt = _scalar_count(
        conn,
        'SELECT COUNT(*) FROM spatial_layout_items WHERE asset_id = ?',
        (asset_id,),
    )
    if spatial_cnt > 0:
        refs['spatial_layout_items'] = spatial_cnt
    if not refs:
        return
    raise _build_protected_references_http_error(refs, has_dcim=has_dcim, operation=operation)
_PUBLIC_ASSET_FIELDS = frozenset({
    'id', 'asset_type', 'asset_tag', 'serial_number', 'serial_number_source', 'vendor', 'model',
    'hostname', 'site_id', 'site_name', 'site_code', 'rack', 'rack_unit', 'rack_id', 'rack_position',
    'rack_mount_kind', 'rack_height_u', 'rack_placement_status', 'rack_placement_source',
    'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'u_height', 'planned_start_u',
    'management_ip', 'business_ip', 'mac_address', 'physical_location', 'device_role', 'vlan', 'uplink_switch', 'uplink_port', 'status',
    'online_status', 'lifecycle_status', 'onboarding_status', 'asset_origin', 'purchase_date',
    'warranty_expiry', 'department', 'notes', 'platform', 'connection_method', 'username',
    'normal_username', 'admin_username', 'ssh_algorithm_profile', 'password', 'normal_password',
    'admin_password', 'enable_password', 'snmp_community', 'snmp_port', 'management_port',
    'device_category', 'function', 'zone', 'snmp_collection_enabled', 'snmp_optical_power_mode',
    'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
    'power_watts', 'device_id', 'is_managed', 'takeover_error', 'credential_id', 'admin_credential_id',
    'snmp_credential_id', 'snmp_credential_name', 'password_set', 'normal_password_set',
    'admin_password_set', 'enable_password_set', 'snmp_community_set', 'created_at', 'updated_at',
})
_CONNECTIVITY_MAX_CONCURRENT = max(1, min(int(os.environ.get('ASSET_VERIFY_MAX_CONCURRENCY', '4')), 32))
_CONNECTIVITY_TIMEOUT_SECONDS = max(0.2, min(float(os.environ.get('ASSET_VERIFY_TIMEOUT_SECONDS', '1')), 5.0))
_CONNECTIVITY_SSH_TIMEOUT_SECONDS = max(1.0, min(float(os.environ.get('ASSET_VERIFY_SSH_TIMEOUT_SECONDS', '5')), 10.0))
_CONNECTIVITY_RATE_LIMIT = max(1, min(int(os.environ.get('ASSET_VERIFY_RATE_LIMIT', '10')), 60))
_CONNECTIVITY_RATE_WINDOW_SECONDS = max(10.0, min(float(os.environ.get('ASSET_VERIFY_RATE_WINDOW_SECONDS', '60')), 600.0))
_CONNECTIVITY_SEMAPHORE = threading.BoundedSemaphore(_CONNECTIVITY_MAX_CONCURRENT)
_CONNECTIVITY_RATE_LOCK = threading.Lock()
_CONNECTIVITY_RATE_BUCKETS: dict[str, deque[float]] = {}
_ALLOWED_PRIVATE_NETWORKS = tuple( ipaddress.ip_network(cidr) for cidr in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7'))
_CLOUD_METADATA_NETWORKS = tuple( ipaddress.ip_network(cidr) for cidr in ('169.254.169.254/32', '100.100.100.200/32'))

def _import_model_probe_concurrency() -> int:
    try:
        return max(1, min(24, int(os.environ.get("ASSET_IMPORT_MODEL_PROBE_CONCURRENCY", "10"))))
    except (TypeError, ValueError):
        return 10

@contextmanager
def _db_tx():
    conn = get_db_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _connectivity_http_error(code: str, message: str, *, status_code: int = 422) -> HTTPException:
    return HTTPException(status_code=status_code, detail={'code': code, 'message': message})

def _validate_connectivity_target(value: object) -> str:
    try:
        address = ipaddress.ip_address(str(value or '').strip())
    except ValueError as exc:
        raise _connectivity_http_error('CONNECTIVITY_TARGET_INVALID', '资产管理地址必须是有效的 IP 地址。') from exc
    meta_addr = getattr(address, 'ipv4_mapped', None) or address
    if any(meta_addr in net for net in _CLOUD_METADATA_NETWORKS):
        raise _connectivity_http_error('CONNECTIVITY_TARGET_NOT_ALLOWED', '云元数据地址不允许进行连通性验证。')
    if address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast or address.is_reserved:
        raise _connectivity_http_error('CONNECTIVITY_TARGET_NOT_ALLOWED', '环回、链路本地、组播、未指定或保留地址不允许进行连通性验证。')
    if address.is_private:
        if not any(address in net for net in _ALLOWED_PRIVATE_NETWORKS):
            raise _connectivity_http_error('CONNECTIVITY_TARGET_NOT_ALLOWED', '该私有或共享地址段不在允许的机房管理地址范围内。')
    elif not address.is_global:
        raise _connectivity_http_error('CONNECTIVITY_TARGET_NOT_ALLOWED', '该地址段不允许进行连通性验证。')
    return str(address)

def _validate_connectivity_port(value: object) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise _connectivity_http_error('CONNECTIVITY_PORT_INVALID', 'SSH 管理端口必须是 1 到 65535 之间的整数。') from exc
    if not 1 <= port <= 65535:
        raise _connectivity_http_error('CONNECTIVITY_PORT_INVALID', 'SSH 管理端口必须是 1 到 65535 之间的整数。')
    return port

def _acquire_connectivity_slot(asset_id: str) -> None:
    if not _CONNECTIVITY_SEMAPHORE.acquire(blocking=False):
        raise _connectivity_http_error('CONNECTIVITY_BUSY', '当前连通性验证请求过多，请稍后重试。', status_code=429)
    now = time.monotonic()
    try:
        with _CONNECTIVITY_RATE_LOCK:
            bucket = _CONNECTIVITY_RATE_BUCKETS.setdefault(str(asset_id), deque())
            cutoff = now - _CONNECTIVITY_RATE_WINDOW_SECONDS
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= _CONNECTIVITY_RATE_LIMIT:
                raise _connectivity_http_error('CONNECTIVITY_RATE_LIMITED', '该资产的连通性验证次数已达到限制，请稍后重试。', status_code=429)
            bucket.append(now)
    except Exception:
        _CONNECTIVITY_SEMAPHORE.release()
        raise

def _find_asset_identity_duplicates(conn, values: dict, exclude_asset_id: str = '', fields: tuple[str, ...] | None = None) -> list[dict]:
    requested: list[tuple[str, str]] = []
    for field in (_ASSET_IDENTITY_FIELDS if fields is None else fields):
        value = str(values.get(field) or '').strip()
        if value:
            requested.append((field, value))
    if not requested:
        return []
    select_cols = list(dict.fromkeys(['id', 'hostname', *(field for field, _ in requested)]))
    clauses = [f"(LOWER(TRIM({field})) = LOWER(TRIM(?)) AND TRIM(COALESCE({field}, '')) <> '')" for field, _ in requested]
    params: list[str] = [value for _, value in requested]
    query = f"SELECT {', '.join(select_cols)} FROM physical_assets WHERE ({' OR '.join(clauses)})"
    if exclude_asset_id:
        query += ' AND id != ?'
        params.append(exclude_asset_id)
    rows = conn.execute(query, params).fetchall()
    duplicates = []
    for field, value in requested:
        target_key = value.lower()
        existing = next((row for row in rows if str(row[field] or '').strip().lower() == target_key), None)
        if existing is not None:
            duplicates.append({'field': field, 'label': _ASSET_IDENTITY_LABELS[field], 'value': value, 'existing_id': existing['id'], 'existing_hostname': existing['hostname'] or ''})
    return duplicates

def _asset_identity_key(value: object) -> str:
    return str(value or '').strip().lower()

def _identity_duplicate_detail(duplicates: list[dict]) -> str:
    return '资产唯一性校验失败：' + '、'.join(f"{i['label']}「{i['value']}」" for i in duplicates) + '已存在，请修改后再提交。'

def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')

def _tenant_id_from_authenticated_user(user: dict) -> str:
    return tenant_id_for_write(user=user)

def _management_port_for_storage(body) -> int:
    method = str(getattr(body, 'connection_method', '') or 'ssh').lower()
    if method in {'web', 'none', 'icmp_only', 'snmp_only'}:
        return 0
    value = getattr(body, 'management_port', None)
    if method == 'tcp_probe':
        return int(value or 80)
    if method == 'winrm':
        return int(getattr(body, 'winrm_port', None) or value or 5986)
    return int(value or (830 if method == 'netconf' else 22))

def _query_web_profiles_map(conn, asset_ids: list[str], *, include_target_host: bool = True) -> dict[str, list[dict]]:
    ids = [aid for aid in asset_ids if aid]
    if not ids:
        return {}
    host_col = "target_host, " if include_target_host else ""
    order_col = "enabled DESC, profile_name, scheme, port" if include_target_host else "profile_name, scheme, port"
    result: dict[str, list[dict]] = {}
    for row in conn.execute(
        f"SELECT id, asset_id, profile_name, scheme, {host_col}port, path, enabled, credential_mode, "
        f"normal_username, normal_password, admin_username, admin_password, credential_id, admin_credential_id, "
        f"created_at, updated_at FROM asset_web_access_profiles WHERE asset_id IN ({','.join('?' for _ in ids)}) ORDER BY {order_col}",
        ids,
    ).fetchall():
        p = _sanitize_web_profile(dict(row))
        result.setdefault(str(p['asset_id']), []).append(p)
    return result

def _get_asset_web_profiles(conn, asset_id: str) -> list[dict]:
    return _query_web_profiles_map(conn, [asset_id]).get(asset_id, [])

def _stack_count_fields(sc: dict | None) -> dict[str, int]:
    d = sc or {}
    return {k: int(d.get(k) or 0) for k in ('stack_member_count', 'placed_member_count', 'unplaced_member_count')}

def _validate_legacy_prod(body, *, structured: bool = False, row_number: int | None = None) -> None:
    def _err(code: str, msg: str, field: str):
        detail = {'code': code, 'message': msg, 'row': row_number, 'field': field} if structured else msg
        raise HTTPException(status_code=422, detail=detail)
    if len((body.takeover_exempt_reason or '').strip()) < 5:
        _err('LEGACY_EXEMPT_REASON_REQUIRED', '存量设备直接投产必须填写至少 5 个字符的免上收原因' + ('' if structured else '。'), 'takeover_exempt_reason')
    if not (body.normal_username or body.username or '').strip():
        _err('LEGACY_CREDENTIAL_REQUIRED', '存量设备直接投产必须配置普通账号用户名和密码' + ('' if structured else '。'), 'normal_username')
    if not (body.normal_password or body.password or '').strip():
        _err('LEGACY_CREDENTIAL_REQUIRED', '存量设备直接投产必须配置普通账号用户名和密码' + ('' if structured else '。'), 'normal_password')

def _mark_legacy_prod_device(conn, device_id: str | None = None, asset_id: str | None = None) -> None:
    if device_id:
        conn.execute("UPDATE devices SET lifecycle_status = 'production', rotation_status = 'exempt', is_managed = 0 WHERE id = ?", (device_id,))
    elif asset_id:
        conn.execute("UPDATE devices SET lifecycle_status = 'production', rotation_status = 'exempt', is_managed = 0, takeover_error = '' WHERE asset_id = ?", (asset_id,))

def _record_job_stage(progress, device_id, stage: str, ok: bool) -> None:
    if progress is not None:
        try:
            progress.record(device_id, stage, ok)
        except Exception:
            logger.debug('Asset import job progress update failed', exc_info=True)

def _fail_import_job(progress, job_id: str | None, exc: Exception) -> None:
    if progress is not None:
        try:
            progress.fail(exc)
        except Exception:
            logger.warning('Asset import job %s failure could not be saved', job_id, exc_info=True)

def _finish_import_job(progress, job_id: str | None, payload: dict) -> None:
    if progress is not None:
        try:
            from services.asset_import_job_service import summarize_import_response
            progress.finish(summarize_import_response(payload, progress.counts(final=True)))
        except Exception:
            logger.warning('Asset import job %s result could not be saved', job_id, exc_info=True)

_ASSET_BASE_JOIN = "FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id LEFT JOIN sites s ON s.id = pa.site_id"

def _sanitize_web_profile(item: dict) -> dict:
    item['enabled'] = bool(item.get('enabled'))
    for field in ('normal_password', 'admin_password'):
        item[f'{field}_set'] = bool(item.get(field))
        item[field] = ''
    return item

def _sanitize_asset_item(item: dict) -> dict:
    """Return the explicit public asset projection without secret columns."""
    source = dict(item)
    for sensitive in ('password', 'normal_password', 'admin_password', 'enable_password'):
        if sensitive in source:
            source[f'{sensitive}_set'] = bool(source.get(sensitive))
    if 'snmp_community' in source or 'snmp_credential_id' in source:
        source['snmp_community_set'] = bool(source.get('snmp_community') or source.get('snmp_credential_id'))
    source['ssh_algorithm_profile'] = normalize_ssh_algorithm_profile(source.get('ssh_algorithm_profile'))
    if '_device_collection_policy' in source:
        from services.collection_plan_service import parse_collection_policy
        op = parse_collection_policy(source['_device_collection_policy']).get('snmp_optical_power')
        source['snmp_optical_power_mode'] = 'on' if op is True else 'off' if op is False else 'auto'
    projected = {k: source[k] for k in _PUBLIC_ASSET_FIELDS if k in source}
    for key in ('password', 'normal_password', 'admin_password', 'enable_password', 'snmp_community'):
        if key in projected:
            projected[key] = ''
    item.clear()
    item.update(projected)
    return item

def _scope_sql_clauses( scope, *, site_col: str, dg_exists_sql: str, tenant_site_col: str,) -> tuple[list[str], list[str], bool]:
    """Build SQL clauses/params from a rack_scope_service scope; 3rd item is False when empty."""
    clauses, params, obj_preds, obj_params = [], [], [], []
    if scope.site_ids:
        ph = ','.join('?' for _ in scope.site_ids)
        obj_preds.append(f'{site_col} IN ({ph})')
        obj_params.extend(scope.site_ids)
    if scope.device_group_ids:
        ph = ','.join('?' for _ in scope.device_group_ids)
        obj_preds.append(dg_exists_sql.format(ph=ph))
        obj_params.extend(scope.device_group_ids)
    if scope.site_ids is not None or scope.device_group_ids is not None:
        if not obj_preds:
            return ['1 = 0'], [], False
        clauses.append('(' + ' OR '.join(obj_preds) + ')')
        params.extend(obj_params)
    if scope.tenant_id:
        clauses.append( f'EXISTS (SELECT 1 FROM sites _sc_site WHERE _sc_site.id = {tenant_site_col} AND _sc_site.tenant_id = ?)')
        params.append(scope.tenant_id)
    return clauses, params, True

def _asset_placement_map(conn, asset_ids: list[str], user: object = None) -> dict[str, dict]:
    """Return canonical placement DTOs keyed by physical asset ID."""
    normalized_ids = sorted({str(a).strip() for a in asset_ids if str(a).strip()})
    if not normalized_ids:
        return {}
    clauses, params = [f"rd.asset_id IN ({','.join('?' for _ in normalized_ids)})"], list(normalized_ids)
    if isinstance(user, dict):
        for scope, site_col, dg_sql, t_col in (
            (rack_scope_service.allowed_resource_scope(conn, user, 'asset', 'view'), 'pa.site_id', 'EXISTS (SELECT 1 FROM devices _pas_d WHERE _pas_d.asset_id = pa.id AND _pas_d.device_group_id IN ({ph}))', 'pa.site_id'),
            (rack_scope_service.allowed_rack_scope(conn, user, 'view'), 'r.site_id', 'EXISTS (SELECT 1 FROM rack_devices _prs_rd JOIN devices _prs_d ON _prs_d.asset_id = _prs_rd.asset_id WHERE _prs_rd.rack_id = r.id AND _prs_d.device_group_id IN ({ph}))', 'r.site_id'),
        ):
            sc, sp, ok = _scope_sql_clauses(scope, site_col=site_col, dg_exists_sql=dg_sql, tenant_site_col=t_col)
            if not ok:
                return {}
            clauses.extend(sc); params.extend(sp)
    rows = conn.execute(
        f"SELECT rd.id AS placement_id, rd.asset_id, rd.rack_id, r.rack_code, r.rack_name, r.name AS rack_display_name, "
        f"r.site_id AS rack_site_id, r.location_id AS rack_location_id, rl.name AS rack_location_name, r.room AS rack_room, "
        f"r.row AS rack_row, r.mount_form AS rack_mount_form, r.ip_rating AS rack_ip_rating, rs.site_code AS rack_site_code, "
        f"rs.site_name AS rack_site_name, rd.device_type_id, rd.start_u, rd.position, rd.mount_kind, rd.height_u, "
        f"rd.placement_status, rd.placement_source, rd.dimension_status, rd.location_note, rd.model_key, rd.status, "
        f"rd.serial_number, rd.updated_at FROM rack_devices rd JOIN physical_assets pa ON pa.id = rd.asset_id "
        f"JOIN racks r ON r.id = rd.rack_id LEFT JOIN sites rs ON rs.id = r.site_id LEFT JOIN locations rl ON rl.id = r.location_id "
        f"WHERE {' AND '.join(clauses)} ORDER BY rd.asset_id, rd.updated_at DESC, rd.id",
        params,
    ).fetchall()
    placements: dict[str, dict] = {}
    for row in rows:
        src = dict(row); aid = str(src.get('asset_id') or '').strip()
        if not aid or aid in placements:
            continue
        start_u, height_u = src.get('start_u'), src.get('height_u')
        try:
            end_u = int(start_u) + int(height_u) - 1 if start_u is not None and height_u is not None else None
        except (TypeError, ValueError):
            end_u = None
        placements[aid] = {
            'id': src.get('placement_id'), 'asset_id': aid, 'rack_id': src.get('rack_id'), 'device_type_id': src.get('device_type_id'),
            'rack_name': src.get('rack_display_name') or src.get('rack_name') or '',
            'rack_location_name': src.get('rack_location_name') or src.get('rack_room') or '',
            'start_u': start_u, 'end_u': end_u, 'height_u': height_u, 'status': src.get('status') or 'active',
            'placement_source': src.get('placement_source') or 'legacy_rack_device',
            **{k: src.get(k) or '' for k in ('rack_code', 'rack_site_id', 'rack_site_code', 'rack_site_name', 'rack_location_id', 'rack_room', 'rack_row', 'rack_mount_form', 'rack_ip_rating', 'location_note', 'model_key', 'serial_number')},
            **{k: src.get(k) or 'unknown' for k in ('position', 'mount_kind', 'placement_status', 'dimension_status')},
        }
    return placements
_ASSET_AUDIT_FIELDS = frozenset({
    'id', 'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname', 'site_id',
    *_RACK_ENRICHMENT_FIELDS, 'management_ip', 'business_ip', 'status', 'lifecycle_status',
    'asset_origin', 'platform', 'connection_method', 'device_id', 'is_managed', 'ssh_algorithm_profile',
    'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
    'credential_id', 'admin_credential_id', 'snmp_credential_id',
})

def _asset_audit_projection(value: object) -> dict:
    if value is None:
        return {}
    source = dict(value) if hasattr(value, 'keys') else dict(value or {})
    return {key: source.get(key) for key in _ASSET_AUDIT_FIELDS if key in source}

def _audit_asset_event(
    conn, *, event_type: str, summary: str, user: object, asset_id: str | None = None,
    target_name: str | None = None, status: str = 'success', before: object = None,
    after: object = None, details: dict | None = None,
) -> None:
    actor = user if isinstance(user, dict) else {}
    request_id = request_id_var.get('-')
    log_audit_event(
        event_type=event_type, category='asset', severity='info' if status == 'success' else 'warning',
        status=status, summary=summary, actor_id=actor.get('user_id') or actor.get('id'),
        actor_username=actor.get('username'), actor_role=actor.get('role'),
        target_type='physical_asset', target_id=asset_id, target_name=target_name,
        request_id='' if request_id == '-' else request_id,
        before=_asset_audit_projection(before), after=_asset_audit_projection(after),
        details=details or {}, conn=conn,
    )

def _asset_scope_clauses(conn, user, *, action: str = 'view', alias: str = 'pa') -> tuple[list[str], list[str]]:
    if not isinstance(user, dict):
        return [], []
    scope = rack_scope_service.allowed_resource_scope(conn, user, 'asset', action)
    clauses, params, _ = _scope_sql_clauses(
        scope,
        site_col=f'{alias}.site_id',
        dg_exists_sql=f'EXISTS (SELECT 1 FROM devices asset_scope_device WHERE asset_scope_device.asset_id = {alias}.id AND asset_scope_device.device_group_id IN ({{ph}}))',
        tenant_site_col=f'{alias}.site_id',
    )
    return clauses, params

def _enforce_asset_row_scope(user, row, action: str = 'view') -> None:
    if isinstance(user, dict):
        rack_scope_service.enforce_loaded_resource(user, dict(row), 'asset', action)

def _enforce_asset_site_scope(conn, user, site_id: str, action: str = 'create') -> None:
    if not isinstance(user, dict):
        return
    requested = str(site_id or '').strip()
    if requested:
        rack_scope_service.enforce_site(conn, user, requested, action, resource_type='asset')
        return
    enforce_resource_scope(user, 'asset', action)
    if TENANT_ISOLATION_ENABLED and user.get('role') != 'Administrator' and str(user.get('tenant_id') or '').strip():
        raise HTTPException(status_code=422, detail={'code': 'ASSET_SITE_REQUIRED', 'message': '租户范围内的资产必须绑定有效站点后才能保存。'})
# ── helpers: devices ↔ physical_assets sync ──────────────────────────
_VENDOR_PLATFORM_MAP: tuple[tuple[tuple[str, ...], str], ...] = (
    (('cisco',), 'cisco_iosxe'),
    (('huawei',), 'huawei_vrp'),
    (('h3c', 'comware'), 'h3c_comware'),
    (('arista',), 'arista_eos'),
    (('juniper',), 'juniper_junos'),
    (('ruijie', 'rgos', '锐捷'), 'ruijie_rgos'),
    (('zte', 'zhongxing', '中兴'), 'zte_zxros'),
    (('raisecom', '瑞斯康达'), 'raisecom_ros'),
    (('maipu', '迈普'), 'maipu'),
    (('hillstone', 'stoneos', '山石'), 'hillstone_stoneos'),
)

def _platform_from_vendor(vendor: str, asset_type: str = 'network_device') -> str:
    """Map an asset vendor to the canonical persisted platform identity."""
    v = (vendor or '').lower()
    for markers, platform in _VENDOR_PLATFORM_MAP:
        if any(m in v for m in markers):
            return platform
    if 'dptech' in v or '迪普' in v:
        return 'dptech_conplat_fw' if (any(k in v for k in ('fw', 'firewall', '防火墙')) or asset_type == 'firewall') else 'dptech_conplat'
    if asset_type == 'server' or any(x in v for x in ('ubuntu', 'debian', 'centos', 'redhat', 'linux')):
        return 'linux'
    return 'cisco_iosxe'
_VENDOR_PLATFORM_RULES: tuple[tuple[str, set[str], str], ...] = (
    ('cisco', {'cisco', 'ios', 'iosxe', 'cisco_ios', 'cisco_iosxe', 'cisco_xe', 'cisco_nxos', 'nxos', 'nexus', 'cisco_xr', 'cisco_iosxr', 'iosxr', 'cisco_asa', 'asa'}, 'cisco_ios'),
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
_SERVER_PLATFORMS = {'linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows', 'windows_server', 'esxi', 'synology', 'nas', 'storage', 'nvr', 'dvr', 'ups', 'snmp_hardware'}
_PLATFORM_ALIASES = {
    **dict.fromkeys((
        'huawei yunshan os', 'huawei_yunshan_os', 'yunshan', 'yunshanos', 'yunshan_os', 'yunshan os',
        '华为云杉', '华为 yunshan os（云杉）', '华为 yunshan os (云杉)',
    ), 'huawei_yunshan'),
    **dict.fromkeys(('h3c', 'comware'), 'h3c_comware'),
    **dict.fromkeys(('hillstone', 'stoneos', 'hillstone stoneos', '山石', '山石 stoneos'), 'hillstone_stoneos'),
}

def _normalize_asset_platform(vendor: str, platform: str, asset_type: str = 'network_device') -> str:
    if asset_type == 'dumb_device':
        return ''
    raw = str(platform or '').strip()
    normalized = _PLATFORM_ALIASES.get(raw.lower(), raw.lower())
    if asset_type == 'server':
        return raw if normalized in _SERVER_PLATFORMS else 'linux'
    vendor_normalized = str(vendor or '').strip().lower()
    for vendor_marker, allowed, default_platform in _VENDOR_PLATFORM_RULES:
        if vendor_marker in vendor_normalized:
            if normalized in allowed:
                if normalized == 'huawei_yunshan':
                    return normalized
                return default_platform if default_platform == 'hillstone_stoneos' else raw
            if raw:
                logger.warning("Correcting incompatible asset platform vendor=%s platform=%s -> %s", vendor, raw, default_platform)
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
        raise HTTPException( status_code=500,  detail='SNMP Community 无法安全存储，请先配置 CREDENTIAL_ENCRYPTION_KEY。',) from exc

def _validate_snmp_credential_row(row, *, requested: str) -> str:
    ctype = str(row['credential_type'] or '').strip().lower()
    if ctype == 'snmpv2':
        community = decrypt_credential(str(row['snmp_community'] or ''))
        if community is None:
            raise HTTPException(status_code=422, detail='SNMPv2 凭据无法解密，请检查加密密钥或重新保存凭据')
        if not str(community).strip():
            raise HTTPException(status_code=422, detail='SNMPv2 凭据未配置 Community')
        return ctype
    if ctype == 'snmpv3':
        username, level = str(row['username'] or '').strip(), str(row['snmp_security_level'] or '').strip().lower()
        if level not in {'noauthnopriv', 'authnopriv', 'authpriv'} or not username:
            raise HTTPException(status_code=422, detail='SNMPv3 凭据缺少有效用户名或安全级别')
        if level != 'noauthnopriv' and not (decrypt_credential(row['snmp_auth_password']) or '').strip():
            raise HTTPException(status_code=422, detail='SNMPv3 凭据未配置认证密码')
        if level == 'authpriv' and not (decrypt_credential(row['snmp_priv_password']) or '').strip():
            raise HTTPException(status_code=422, detail='SNMPv3 凭据未配置加密密码')
        if level != 'noauthnopriv' and str(row['snmp_auth_protocol'] or 'SHA').strip().upper() not in {'MD5', 'SHA', 'SHA-224', 'SHA-256', 'SHA-384', 'SHA-512'}:
            raise HTTPException(status_code=422, detail='SNMPv3 认证算法不受 LibreNMS 支持')
        if level == 'authpriv' and str(row['snmp_priv_protocol'] or 'AES').strip().upper() not in {'AES', 'DES'}:
            raise HTTPException(status_code=422, detail='SNMPv3 加密算法不受 LibreNMS 添加设备 API 支持')
        return ctype
    raise HTTPException(status_code=422, detail=f'SNMP凭据类型不受支持: {requested}')

def _fetch_validated_snmp_row(conn, requested: str) -> tuple[object, str]:
    row = conn.execute('SELECT * FROM credentials WHERE id = ? OR credential_name = ?', (requested, requested)).fetchone()
    if not row:
        raise HTTPException(status_code=422, detail=f'SNMP凭据不存在: {requested}')
    return row, _validate_snmp_credential_row(row, requested=requested)

def _resolve_snmp_credential_binding(conn, body) -> str:
    if not getattr(body, 'snmp_community', None) and getattr(body, 'community', None):
        body.snmp_community = str(getattr(body, 'community') or '').strip()
    requested = str(getattr(body, 'snmp_credential_id', '') or '').strip() or str(getattr(body, 'snmp_credential_name', '') or '').strip()
    if not requested:
        body.snmp_credential_id = ''
        return ''
    row, ctype = _fetch_validated_snmp_row(conn, requested)
    body.snmp_credential_id = str(row['id'])
    if hasattr(body, 'snmp_credential_name'):
        body.snmp_credential_name = str(row['credential_name'] or '')
    if ctype == 'snmpv2' and not getattr(body, 'snmp_community', None):
        body.snmp_community = decrypt_credential(row['snmp_community']) or str(row['snmp_community'] or '').strip()
    return ctype

def _create_device_local_credential(
    conn, *, hostname: str, device_id: str, suffix: str = '', username: str = '',
    password: str = '', enable_password: str = '', snmp_community: str = '',
) -> str:
    credential_id = f"cred-{uuid.uuid4().hex[:12]}"
    conn.execute(
        "INSERT INTO credentials (id, credential_name, credential_type, username, account_role, "
        "encrypted_password, enable_password, snmp_community, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            credential_id, f"cred-{hostname or 'device'}-{device_id[:8]}{suffix.strip()}", 'ssh_password',
            username or '', 'unbound',
            _safe_encrypt(password) if password else '',
            _safe_encrypt(enable_password) if enable_password else '',
            _safe_encrypt_snmp_community(snmp_community) if snmp_community else '',
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    return credential_id

def _fetch_credential_row(conn, ref: str, cols: str = 'id, username, encrypted_password, enable_password, snmp_community'):
    return conn.execute(f'SELECT {cols} FROM credentials WHERE id = ? OR credential_name = ?', (ref, ref)).fetchone()

def _decrypt_cred_fields(row) -> tuple[str, str, str, str]:
    c = dict(row)
    return (
        c.get('username') or '',
        decrypt_credential(c.get('encrypted_password')) or '',
        decrypt_credential(c.get('enable_password')) or '',
        decrypt_credential(c.get('snmp_community')) or '',
    )

def _pre_resolve_credential(conn, body) -> None:
    existing_cred_id = getattr(body, 'credential_id', '') or ''
    if existing_cred_id:
        cred_row = _fetch_credential_row(conn, existing_cred_id)
        if not cred_row:
            raise HTTPException(status_code=422, detail=f'普通凭据不存在: {existing_cred_id}')
        body.credential_id = cred_row['id']
        c_user, dec_pwd, dec_enable, dec_snmp = _decrypt_cred_fields(cred_row)
        body.username = body.normal_username = c_user
        body.normal_password, body.enable_password = dec_pwd, dec_enable
        if not getattr(body, 'snmp_community', None):
            body.snmp_community = dec_snmp
    existing_admin_cred_id = getattr(body, 'admin_credential_id', '') or ''
    if existing_admin_cred_id:
        cred_row = _fetch_credential_row(conn, existing_admin_cred_id, 'id, username, encrypted_password, enable_password')
        if not cred_row:
            raise HTTPException(status_code=422, detail=f'特权凭据不存在: {existing_admin_cred_id}')
        body.admin_credential_id = cred_row['id']
        c_user, dec_pwd, dec_enable, _ = _decrypt_cred_fields(cred_row)
        body.admin_username, body.admin_password, body.enable_password = c_user, dec_pwd, dec_enable

def _asset_credential_input_changed(row, body) -> bool:
    for field in ('credential_id', 'admin_credential_id'):
        requested = getattr(body, field, None)
        if requested is not None and str(requested or '').strip() != str(row[field] or '').strip():
            return True
    for field in ('username', 'normal_username', 'admin_username'):
        requested = getattr(body, field, None)
        if requested is not None and str(requested or '') != str(row[field] or ''):
            return True
    return any( bool(getattr(body, field, None))  for field in ('password', 'normal_password', 'admin_password', 'enable_password', 'snmp_community'))

def _create_linked_device(
    conn, asset_id: str, body, user: dict, *,
    has_monitoring: bool = True, is_ledger_only: bool = False, lifecycle_status: str | None = None,
) -> str:
    """Create a devices row linked to a physical_assets row."""
    device_id, tenant_id = str(uuid.uuid4()), _tenant_id_from_authenticated_user(user)
    platform = _normalize_asset_platform(body.vendor, getattr(body, 'platform', ''), body.asset_type)
    fields_set = getattr(body, 'model_fields_set', set()) or set()
    method = (
        (getattr(body, 'connection_method', '') or 'none')
        if (not is_ledger_only or 'connection_method' in fields_set)
        else 'none'
    )
    port = getattr(body, 'snmp_port', None) or 161
    mgmt_port = (
        _management_port_for_storage(body)
        if (not is_ledger_only or 'management_port' in fields_set or 'connection_method' in fields_set)
        else 0
    )
    uname, pwd, community = (getattr(body, 'username', '') or ''), (getattr(body, 'password', '') or ''), (getattr(body, 'snmp_community', '') or '')
    normal_user, normal_pwd = (getattr(body, 'normal_username', '') or ''), (getattr(body, 'normal_password', '') or '')
    admin_user, admin_pwd, enable_pwd = (getattr(body, 'admin_username', '') or ''), (getattr(body, 'admin_password', '') or ''), (getattr(body, 'enable_password', '') or '')
    auth_model = getattr(body, 'auth_model', '') or 'single'
    if auth_model == 'single' and (normal_user or admin_user or normal_pwd or admin_pwd):
        auth_model = 'dual'
    if auth_model == 'dual':
        uname, pwd = (uname or admin_user), (pwd or admin_pwd)
    has_creds = bool((uname and pwd) or (admin_user and admin_pwd) or (normal_user and normal_pwd))
    existing_cred_id, existing_admin_cred_id = (getattr(body, 'credential_id', '') or ''), (getattr(body, 'admin_credential_id', '') or '')
    is_bound = is_admin_bound = False
    credential_id = admin_credential_id = ''
    if existing_cred_id and (cred_row := _fetch_credential_row(conn, existing_cred_id)):
        credential_id, has_creds, is_bound = cred_row['id'], True, True
        c_user, dec_pwd, dec_enable, dec_snmp = _decrypt_cred_fields(cred_row)
        uname, normal_user, normal_pwd = uname or c_user, normal_user or c_user, normal_pwd or dec_pwd
        enable_pwd, community = enable_pwd or dec_enable, community or dec_snmp
    if existing_admin_cred_id and (cred_row := _fetch_credential_row(conn, existing_admin_cred_id, 'id, username, encrypted_password, enable_password')):
        admin_credential_id, has_creds, is_admin_bound = cred_row['id'], True, True
        c_user, dec_pwd, dec_enable, _ = _decrypt_cred_fields(cred_row)
        admin_user, admin_pwd, enable_pwd = admin_user or c_user, admin_pwd or dec_pwd, enable_pwd or dec_enable
    existing_snmp_cred_id = getattr(body, 'snmp_credential_id', '') or ''
    if existing_snmp_cred_id and not community and (snmp_row := _fetch_credential_row(conn, existing_snmp_cred_id, 'id, credential_name, credential_type, snmp_community')):
        community = decrypt_credential(snmp_row['snmp_community']) or str(snmp_row['snmp_community'] or '').strip() or community
    if not is_bound and (normal_user or normal_pwd or (auth_model != 'dual' and (uname or pwd or (community and not existing_snmp_cred_id)))):
        credential_id = _create_device_local_credential(conn, hostname=body.hostname, device_id=device_id, username=normal_user or uname, password=normal_pwd or (pwd if auth_model != 'dual' else ''), enable_password=enable_pwd if auth_model != 'dual' else '', snmp_community=community)
    if not is_admin_bound and auth_model == 'dual' and (admin_user or admin_pwd):
        admin_credential_id = _create_device_local_credential(conn, hostname=body.hostname, device_id=device_id, suffix='-admin', username=admin_user, password=admin_pwd, enable_password=enable_pwd)
    enc_comm, optical_mode = _safe_encrypt_snmp_community(community), getattr(body, 'snmp_optical_power_mode', 'on')
    dev_status = 'pending' if has_monitoring else 'unmonitored'
    snmp_enabled = bool(getattr(body, 'snmp_collection_enabled', True)) if has_monitoring else False
    row_vals = {
        'id': device_id, 'tenant_id': tenant_id, 'asset_id': asset_id, 'hostname': body.hostname, 'ip_address': body.management_ip,
        'platform': platform, 'status': dev_status, 'compliance': 'unknown', 'username': uname, 'password': '', 'sn': body.serial_number,
        'model': body.model, 'version': '', 'role': body.device_role, 'site': body.site_id, 'site_id': body.site_id, 'uptime': '0d 0h',
        'connection_method': method, 'vendor': body.vendor, 'snmp_community': enc_comm, 'snmp_port': port,
        'snmp_credential_id': existing_snmp_cred_id, 'snmp_collection_enabled': snmp_enabled,
        'ssh_algorithm_profile': normalize_ssh_algorithm_profile(getattr(body, 'ssh_algorithm_profile', None)),
        'normal_username': normal_user, 'normal_password': '', 'admin_username': admin_user, 'admin_password': '', 'enable_password': '',
        'auth_model': auth_model, 'device_category': getattr(body, 'device_category', '') or '', 'function': getattr(body, 'function', '') or '',
        'zone': getattr(body, 'zone', 'Unknown') or 'Unknown', 'power_watts': getattr(body, 'power_watts', 0) or 0,
        'onboarding_status': 'verified' if (has_creds and not is_ledger_only) else 'pending_credentials',
        'credential_id': credential_id or '', 'admin_credential_id': admin_credential_id or '', 'management_port': mgmt_port,
        **({'lifecycle_status': lifecycle_status} if lifecycle_status else {}),
    }
    if has_monitoring and body.asset_type == 'network_device' and optical_mode in {'on', 'off'}:
        row_vals['collection_policy_json'] = json.dumps({'snmp_optical_power': optical_mode == 'on'})
    from core.license import enforce_quota
    enforce_quota(conn, "max_devices", increment=1, require_module="cmdb")
    conn.execute(f"INSERT INTO devices ({', '.join(row_vals)}) VALUES ({', '.join('?' for _ in row_vals)})", tuple(row_vals.values()))
    conn.execute("UPDATE physical_assets SET credential_id = ?, admin_credential_id = ?, snmp_credential_id = ?, snmp_community = CASE WHEN snmp_community IS NULL OR snmp_community = '' THEN ? ELSE snmp_community END WHERE id = ?", (credential_id or '', admin_credential_id or '', existing_snmp_cred_id, enc_comm, asset_id))
    tag_service.sync_device_status_tag(conn, device_id, dev_status, commit=False)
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
        tag_service.set_device_tags( conn,  str(device_row['id']),  tag_ids,  created_by='asset-management',  commit=False,)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
_DEVICE_DIRECT_SYNC_MAP: tuple[tuple[str, str], ...] = (
    ('hostname', 'hostname'), ('management_ip', 'ip_address'), ('serial_number', 'sn'),
    ('model', 'model'), ('device_role', 'role'), ('site_id', 'site'), ('site_id', 'site_id'),
    ('vendor', 'vendor'), ('connection_method', 'connection_method'), ('snmp_port', 'snmp_port'),
    ('snmp_collection_enabled', 'snmp_collection_enabled'), ('snmp_credential_id', 'snmp_credential_id'),
    ('auth_model', 'auth_model'), ('device_category', 'device_category'), ('function', 'function'),
    ('zone', 'zone'), ('power_watts', 'power_watts'), ('management_port', 'management_port'),
    ('username', 'username'), ('normal_username', 'normal_username'), ('admin_username', 'admin_username'),
)

def _sync_device_from_asset(conn, asset_id: str, body, changed_fields: set[str] | None = None) -> None:
    """Push basic-info changes from asset to its linked device row."""
    row = conn.execute('SELECT id, hostname, credential_id, admin_credential_id, snmp_credential_id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
    if not row:
        return
    device_id, credential_id, admin_credential_id = row['id'], row['credential_id'], row['admin_credential_id']
    effective_hostname = str(getattr(body, 'hostname', None) or row['hostname'] or '').strip()
    username, pwd, enable_pwd, community = (getattr(body, k, None) for k in ('username', 'password', 'enable_password', 'snmp_community'))
    normal_username, normal_pwd, admin_username, admin_pwd = (getattr(body, k, None) for k in ('normal_username', 'normal_password', 'admin_username', 'admin_password'))
    _sync = lambda fields: changed_fields is None or bool(changed_fields & fields)
    sync_primary = _sync({'credential_id', 'username', 'normal_username', 'password', 'normal_password', 'enable_password', 'snmp_community'})
    sync_admin = _sync({'admin_credential_id', 'admin_username', 'admin_password', 'enable_password'})
    sync_snmp = _sync({'snmp_credential_id', 'snmp_community'})
    def _sync_role_binding(input_id, current_id, id_col: str, prefix: str, include_snmp: bool):
        if input_id is None or str(input_id or '').strip() == str(current_id or '').strip():
            return current_id
        if input_id:
            cred_row = _fetch_credential_row(conn, input_id, 'id, username, encrypted_password, enable_password' + (', snmp_community' if include_snmp else ''))
            if cred_row and cred_row['id'] != current_id:
                new_id = cred_row['id']; c_user, dec_pwd, dec_enable, dec_snmp = _decrypt_cred_fields(cred_row)
                set_sql = f'{id_col} = ?, {prefix}_username = ?, {prefix}_password = ?, enable_password = ?' + (', snmp_community = ?' if include_snmp else '')
                vals = [new_id, c_user, _safe_encrypt(dec_pwd), _safe_encrypt(dec_enable)] + ([_safe_encrypt_snmp_community(dec_snmp)] if include_snmp else [])
                conn.execute(f'UPDATE devices SET {set_sql} WHERE id = ?', (*vals, device_id))
                conn.execute(f'UPDATE physical_assets SET {set_sql} WHERE id = ?', (*vals, asset_id))
                return new_id
            return current_id
        if current_id:
            conn.execute(f'UPDATE devices SET {id_col} = NULL WHERE id = ?', (device_id,))
            conn.execute(f"UPDATE physical_assets SET {id_col} = '' WHERE id = ?", (asset_id,))
            return None
        return current_id
    if sync_primary:
        credential_id = _sync_role_binding(getattr(body, 'credential_id', None), credential_id, 'credential_id', 'normal', True)
    if sync_admin:
        admin_credential_id = _sync_role_binding(getattr(body, 'admin_credential_id', None), admin_credential_id, 'admin_credential_id', 'admin', False)
    input_snmp_id = getattr(body, 'snmp_credential_id', None)
    snmp_id_changed = input_snmp_id is not None and str(input_snmp_id or '').strip() != str(row['snmp_credential_id'] or '').strip()
    if sync_snmp and snmp_id_changed:
        if input_snmp_id and (cred_row := _fetch_credential_row(conn, input_snmp_id, 'id, credential_name, snmp_community')):
            enc_snmp = _safe_encrypt_snmp_community(decrypt_credential(cred_row['snmp_community']) or str(cred_row['snmp_community'] or '').strip())
            conn.execute('UPDATE devices SET snmp_credential_id = ?, snmp_community = ? WHERE id = ?', (cred_row['id'], enc_snmp, device_id))
            conn.execute('UPDATE physical_assets SET snmp_credential_id = ?, snmp_community = ? WHERE id = ?', (cred_row['id'], enc_snmp, asset_id))
        elif not input_snmp_id:
            conn.execute("UPDATE devices SET snmp_credential_id = '' WHERE id = ?", (device_id,))
            conn.execute("UPDATE physical_assets SET snmp_credential_id = '' WHERE id = ?", (asset_id,))
    elif sync_snmp and community not in (None, '') and str(row['snmp_credential_id'] or '').strip():
        # Operator explicitly entered a new manual SNMP community without binding a new SNMP credential:
        # detach the stale snmp_credential_id so resolve_device_credentials uses the updated community.
        conn.execute("UPDATE devices SET snmp_credential_id = '' WHERE id = ?", (device_id,))
        conn.execute("UPDATE physical_assets SET snmp_credential_id = '' WHERE id = ?", (asset_id,))
    if sync_primary and credential_id:
        cred_row = conn.execute('SELECT credential_name, account_role, username, encrypted_password, enable_password, snmp_community FROM credentials WHERE id = ?', (credential_id,)).fetchone()
        if cred_row:
            from services.vault_service import credential_is_shared
            is_local_cred = not credential_is_shared(conn, credential_id, dict(cred_row), device_hostname=effective_hostname)
            if is_local_cred:
                local_password = normal_pwd if normal_pwd is not None else pwd
                conn.execute('UPDATE credentials SET username = ?, encrypted_password = ?, enable_password = ?, snmp_community = ? WHERE id = ?', (
                    normal_username if normal_username is not None else cred_row['username'],
                    _safe_encrypt(local_password) if local_password not in (None, '') else cred_row['encrypted_password'],
                    _safe_encrypt(enable_pwd) if enable_pwd not in (None, '') else cred_row['enable_password'],
                    _safe_encrypt_snmp_community(community) if community not in (None, '') else cred_row['snmp_community'], credential_id,
                ))
    elif sync_primary and not admin_credential_id and any(v not in (None, '') for v in (normal_username, normal_pwd, username, pwd, enable_pwd, community)):
        credential_id = _create_device_local_credential(conn, hostname=body.hostname or 'device', device_id=device_id, username=normal_username or username or '', password=normal_pwd or (pwd or ''), enable_password=enable_pwd or '', snmp_community=community or '')
        conn.execute('UPDATE devices SET credential_id = ? WHERE id = ?', (credential_id, device_id))
    if sync_admin and not admin_credential_id and (admin_username not in (None, '') or admin_pwd not in (None, '')):
        admin_credential_id = _create_device_local_credential(conn, hostname=body.hostname or 'device', device_id=device_id, suffix='-admin', username=admin_username or '', password=admin_pwd or '', enable_password=enable_pwd or '')
        conn.execute('UPDATE devices SET admin_credential_id = ? WHERE id = ?', (admin_credential_id, device_id))
        conn.execute('UPDATE physical_assets SET admin_credential_id = ? WHERE id = ?', (admin_credential_id, asset_id))
    _wanted = lambda f: changed_fields is None or f in changed_fields
    updates = {col: getattr(body, field, None) for field, col in _DEVICE_DIRECT_SYNC_MAP if _wanted(field)}
    if getattr(body, 'platform', None) is not None and _wanted('platform'):
        updates['platform'] = _normalize_asset_platform(getattr(body, 'vendor', None) or '', body.platform or '', getattr(body, 'asset_type', None) or 'network_device')
    if getattr(body, 'ssh_algorithm_profile', None) is not None and _wanted('ssh_algorithm_profile'):
        updates['ssh_algorithm_profile'] = normalize_ssh_algorithm_profile(body.ssh_algorithm_profile)
    if getattr(body, 'snmp_community', None) not in (None, '') and _wanted('snmp_community'):
        updates['snmp_community'] = _safe_encrypt_snmp_community(body.snmp_community)
    if sync_primary or sync_admin:
        updates.update({'password': '', 'normal_password': '', 'admin_password': '', 'enable_password': ''})
    if (pairs := [(col, val) for col, val in updates.items() if val is not None]):
        conn.execute(f"UPDATE devices SET {', '.join(f'{c} = ?' for c, _ in pairs)} WHERE id = ?", [v for _, v in pairs] + [device_id])

def _enforce_rack_scope_by_id(conn, user, rack_id: str) -> None:
    if not isinstance(user, dict):
        return
    scope_row = conn.execute( 'SELECT r.*, s.tenant_id AS site_tenant_id FROM racks r LEFT JOIN sites s ON s.id = r.site_id WHERE r.id = ?',  (rack_id,),).fetchone()
    if scope_row:
        rack_scope_service.enforce_loaded_rack(user, dict(scope_row), 'update')

_SINGLE_GEOMETRY_FIELDS = ('rack', 'rack_id', 'planned_start_u', 'rack_position', 'rack_mount_kind')
_NULLABLE_UPDATE_FIELDS = frozenset({'planned_start_u', 'rack_id'})

def _sync_rack_device_from_asset(
    conn,
    asset_id: str,
    obj,
    user: dict | None = None,
    *,
    sync_device_type: bool = True,
    explicit_fields: set[str] | None = None,
    changed_geometry_fields: set[str] | None = None,
) -> bool:
    def get_val(key, default=None):
        val = getattr(obj, key, None)
        if val is not None: return val
        try:
            if (val := obj[key]) is not None: return val
        except (KeyError, TypeError, IndexError):
            pass
        return default
    def _to_int(val, default=None):
        try: return default if val in (None, '', 'null') else int(val)
        except (ValueError, TypeError): return default
    existing_rows = [
        dict(r) for r in conn.execute(
            "SELECT id, rack_id, device_type_id, start_u, position, mount_kind, height_u, "
            "placement_status, placement_source, dimension_status, location_note, model_key, "
            "serial_number, name, stack_member_id "
            "FROM rack_devices WHERE asset_id = ? ORDER BY created_at ASC, id ASC",
            (asset_id,),
        ).fetchall()
    ]
    active_member_row = conn.execute(
        "SELECT COUNT(*) FROM asset_stack_members WHERE asset_id = ? AND status = 'active'",
        (asset_id,),
    ).fetchone()
    active_member_count = int(active_member_row[0] or 0) if active_member_row else 0
    is_multi_or_stack = (
        len(existing_rows) >= 2
        or any(str(r.get('stack_member_id') or '').strip() for r in existing_rows)
        or active_member_count >= 2
    )
    if is_multi_or_stack:
        if changed_geometry_fields:
            raise ValueError("堆叠或多机位资产请在 DCIM 机柜视图或堆叠成员管理中调整机位")
        return False
    existing = existing_rows[0] if len(existing_rows) == 1 else None
    def _explicit(field: str) -> bool:
        return explicit_fields is not None and field in explicit_fields
    def _pick_str(field: str, existing_col: str, default: str = '', *, allow_empty: bool = False) -> str:
        raw = get_val(field)
        if explicit_fields is not None:
            if _explicit(field):
                if allow_empty:
                    return str(raw or '').strip()
                if raw not in (None, ''):
                    return str(raw).strip()
            if existing is not None:
                ev = existing.get(existing_col)
                if ev is not None and (allow_empty or str(ev).strip()):
                    return str(ev).strip()
            return default
        if raw is not None and (allow_empty or str(raw).strip()):
            return str(raw).strip()
        if existing is not None and existing.get(existing_col) is not None:
            return str(existing.get(existing_col)).strip()
        return default
    hostname, rack, rack_id, site_id = (get_val(k) for k in ('hostname', 'rack', 'rack_id', 'site_id'))
    site_id = str(site_id or '').strip()
    u_height = _to_int(get_val('u_height', 1), 1)
    if explicit_fields is not None:
        planned_start_u = _to_int(get_val('planned_start_u')) if _explicit('planned_start_u') else (
            _to_int(existing.get('start_u')) if existing is not None else _to_int(get_val('planned_start_u'))
        )
        raw_rh = get_val('rack_height_u') if _explicit('rack_height_u') else (
            existing.get('height_u') if existing is not None else get_val('rack_height_u')
        )
        rack_position = _pick_str('rack_position', 'position') or None
        rack_mount_kind = _pick_str('rack_mount_kind', 'mount_kind') or None
        rack_location_note = _pick_str('rack_location_note', 'location_note', '', allow_empty=True)
        rack_model_key = _pick_str('rack_model_key', 'model_key', '', allow_empty=True)
        serial_number = _pick_str('serial_number', 'serial_number', str(get_val('serial_number') or ''), allow_empty=True)
        name_val = _pick_str('hostname', 'name', str(hostname or ''), allow_empty=True)
    else:
        planned_start_u = _to_int(get_val('planned_start_u')) if get_val('planned_start_u') not in (None, '', 'null') else (
            _to_int(existing.get('start_u')) if existing is not None else None
        )
        raw_rh = get_val('rack_height_u')
        if raw_rh in (None, '', 'null') and existing is not None:
            raw_rh = existing.get('height_u')
        rack_position = _pick_str('rack_position', 'position') or None
        rack_mount_kind = _pick_str('rack_mount_kind', 'mount_kind') or None
        rack_location_note = str(get_val('rack_location_note', '') or '') if get_val('rack_location_note') not in (None, '') else str((existing or {}).get('location_note') or '')
        rack_model_key = str(get_val('rack_model_key', '') or '') if get_val('rack_model_key') not in (None, '') else str((existing or {}).get('model_key') or '')
        serial_number = str(get_val('serial_number', '') or '')
        name_val = str(hostname or (existing or {}).get('name') or '')
    from services import rack_service
    rack_reference = str(rack_id or '').strip() or str(rack or '').strip()
    if not rack_reference:
        if existing:
            _enforce_rack_scope_by_id(conn, user, existing['rack_id'])
            rack_service.delete_rack_device(conn, existing['id'], commit=False)
            return True
        return False
    if not (resolved_rack := rack_service.resolve_rack_reference(conn, rack_reference, site_id=site_id)):
        raise ValueError(f"Rack '{rack_reference}' does not exist")
    _enforce_rack_scope_by_id(conn, user, resolved_rack['id'])
    if existing and str(existing.get('rack_id') or '') != str(resolved_rack['id']):
        _enforce_rack_scope_by_id(conn, user, existing['rack_id'])
    eff_mount_kind = str(rack_mount_kind or '').strip().lower()
    non_u_mount = eff_mount_kind in ('zero_u', 'side_mount', 'floor', 'unknown')
    has_explicit_non_u_fields = (
        explicit_fields is not None
        and (
            (_explicit('rack_mount_kind') and str(get_val('rack_mount_kind') or '').strip().lower() in ('zero_u', 'side_mount', 'floor', 'unknown'))
            or (_explicit('rack_location_note') and bool(str(get_val('rack_location_note') or '').strip()))
        )
    )
    if planned_start_u is None and not non_u_mount:
        if existing:
            if str(existing.get('mount_kind') or 'u_mount').strip().lower() == 'u_mount' and not has_explicit_non_u_fields:
                _enforce_rack_scope_by_id(conn, user, existing['rack_id'])
                rack_service.delete_rack_device(conn, existing['id'], commit=False)
                return True
        elif not rack_mount_kind and not rack_position and not rack_location_note:
            canonical_rack_name = str(resolved_rack.get('name') or resolved_rack.get('rack_name') or resolved_rack.get('rack_code') or '')
            if str(rack_id or '').strip() != str(resolved_rack['id']) or str(rack or '').strip() != canonical_rack_name:
                conn.execute("UPDATE physical_assets SET rack_id = ?, rack = ? WHERE id = ?", (resolved_rack['id'], canonical_rack_name, asset_id))
            return True
    if existing and existing.get('device_type_id') and not sync_device_type:
        dt_id = existing['device_type_id']
        dt_default_mount_kind, dt_dimension_status = existing.get('mount_kind') or 'u_mount', existing.get('dimension_status') or 'unknown'
    else:
        from services import rack_placement_service
        dt_row = rack_placement_service._resolve_or_create_device_type_for_asset(
            conn, asset_id=asset_id, fallback_height_u=u_height,
        )
        dt_id = dt_row['id']
        dt_default_mount_kind = dt_row['default_mount_kind'] or 'u_mount'
        dt_dimension_status = dt_row['dimension_status'] or 'unknown'
    mount_kind = eff_mount_kind or str(dt_default_mount_kind or 'u_mount').strip().lower()
    default_source = 'legacy_asset' if str(get_val('asset_origin', '')).lower() == 'legacy' else 'asset_import'
    if explicit_fields is not None:
        placement_status = _pick_str('rack_placement_status', 'placement_status', 'estimated' if mount_kind == 'u_mount' else 'unknown')
        placement_source = _pick_str('rack_placement_source', 'placement_source', str(get_val('placement_source') or default_source))
        dimension_status = _pick_str('rack_dimension_status', 'dimension_status', dt_dimension_status)
    else:
        placement_status = get_val('rack_placement_status') or (existing.get('placement_status') if existing else None) or ('estimated' if mount_kind == 'u_mount' else 'unknown')
        placement_source = get_val('rack_placement_source') or get_val('placement_source') or (existing.get('placement_source') if existing else None) or default_source
        dimension_status = get_val('rack_dimension_status') or (existing.get('dimension_status') if existing else None) or dt_dimension_status
    placement_kwargs = dict(
        name=name_val, rack_id=resolved_rack['id'], device_type_id=dt_id, start_u=planned_start_u,
        position=rack_position or ('front' if mount_kind == 'u_mount' else 'unknown'), mount_kind=mount_kind,
        height_u=(u_height if mount_kind == 'u_mount' else None) if raw_rh in (None, '', 'null') else _to_int(raw_rh),
        placement_status=placement_status, placement_source=placement_source, dimension_status=dimension_status,
        location_note=rack_location_note, model_key=rack_model_key, serial_number=serial_number, asset_id=asset_id, commit=False,
    )
    rack_service.update_rack_device(conn, existing['id'], **placement_kwargs) if existing else rack_service.create_rack_device(conn, **placement_kwargs)
    return True

def _sync_enriched_asset_rack_device(item: dict, actor) -> dict[str, str]:
    """Resolve a newly detected model into the asset's rack device type."""
    _has_mon, _has_pam, has_dcim, _ledger = _asset_license_flags()
    if not has_dcim:
        return {'status': 'skipped', 'message': '当前许可证未启用 dcim 模块，跳过机柜同步'}
    device_id = str(item.get('device_id') or '').strip()
    with closing(get_db_connection()) as conn:
        try:
            device_row = conn.execute('SELECT asset_id FROM devices WHERE id = ?', (device_id,)).fetchone()
            asset_id = str(dict(device_row or {}).get('asset_id') or '').strip()
            if not asset_id:
                return {'status': 'skipped', 'message': '设备未关联实体资产'}
            asset_row = conn.execute('SELECT * FROM physical_assets WHERE id = ?', (asset_id,)).fetchone()
            if not asset_row:
                return {'status': 'skipped', 'message': '实体资产已不存在'}
            asset = dict(asset_row)
            if not str(asset.get('model') or '').strip():
                return {'status': 'unresolved', 'message': 'SNMP 未获取到可用于机柜关联的型号'}
            for field in _RACK_ENRICHMENT_FIELDS:
                if asset.get(field) in (None, '') and item.get(field) not in (None, ''):
                    asset[field] = item[field]
            placements = conn.execute('SELECT * FROM rack_devices WHERE asset_id = ? ORDER BY created_at ASC, id ASC', (asset_id,)).fetchall()
            active_member_row = conn.execute("SELECT COUNT(*) FROM asset_stack_members WHERE asset_id = ? AND status = 'active'", (asset_id,)).fetchone()
            active_member_count = int(active_member_row[0] or 0) if active_member_row else 0
            if len(placements) >= 2 or any(str(dict(r).get('stack_member_id') or '').strip() for r in placements) or active_member_count >= 2:
                return {'status': 'skipped', 'message': '堆叠或多机位资产跳过自动机柜型号同步'}
            placement = placements[0] if placements else None
            placement_values = dict(placement) if placement else {}
            if not placement and not (asset.get('rack_id') or asset.get('rack')):
                return {'status': 'skipped', 'message': '资产未配置机柜位置'}
            if placement:
                for af, pf in (
                    ('rack_id', 'rack_id'), ('planned_start_u', 'start_u'), ('rack_position', 'position'),
                    ('rack_mount_kind', 'mount_kind'), ('rack_height_u', 'height_u'),
                    ('rack_placement_status', 'placement_status'), ('rack_dimension_status', 'dimension_status'),
                    ('rack_location_note', 'location_note'),
                ):
                    if asset.get(af) in (None, ''):
                        asset[af] = placement_values.get(pf)
            model_key = str((placement_values.get('model_key') if placement else None) or asset.get('rack_model_key') or '').strip()
            if model_key.casefold().startswith('generic_'):
                asset['rack_model_key'] = ''
                if placement:
                    conn.execute('UPDATE rack_devices SET model_key = ? WHERE id = ?', ('', placement_values['id']))
            rack_synced = _sync_rack_device_from_asset(conn, asset_id, asset, actor)
            conn.commit()
            if rack_synced:
                invalidate_read_cache('rack_page')
            refreshed = conn.execute('SELECT 1 FROM rack_devices WHERE asset_id = ? LIMIT 1', (asset_id,)).fetchone()
            return { 'status': 'synced' if refreshed else 'skipped',  'message': '机柜设备型号已同步' if refreshed else '资产尚未安装到机柜',}
        except Exception as exc:
            conn.rollback()
            logger.warning('Asset import rack model sync failed for device %s (%s)', device_id, type(exc).__name__)
            return {'status': 'failed', 'message': '型号已保存，但机柜设备类型同步失败'}

def _cleanup_telemetry_fk_references(conn, *, device_id: str | None = None, asset_id: str | None = None) -> None:
    conditions, params = [], []
    if device_id:
        conditions.append('device_id = ?')
        params.append(device_id)
    if asset_id:
        conditions.append('asset_id = ?')
        params.append(asset_id)
    if not conditions:
        return
    cfg_rows = conn.execute(f"SELECT id FROM telemetry_device_configs WHERE {' OR '.join(conditions)}", params).fetchall()
    cfg_ids = [r['id'] if isinstance(r, dict) else r[0] for r in cfg_rows]
    if not cfg_ids:
        return
    cfg_ph = ','.join('?' for _ in cfg_ids)
    sub_rows = conn.execute(f'SELECT id FROM telemetry_subscriptions WHERE config_id IN ({cfg_ph})', cfg_ids).fetchall()
    sub_ids = [r['id'] if isinstance(r, dict) else r[0] for r in sub_rows]
    if sub_ids:
        sub_ph = ','.join('?' for _ in sub_ids)
        conn.execute(f'DELETE FROM telemetry_subscription_runtime WHERE subscription_id IN ({sub_ph})', sub_ids)
        conn.execute(f'DELETE FROM telemetry_config_jobs WHERE subscription_id IN ({sub_ph}) OR device_config_id IN ({cfg_ph})', [*sub_ids, *cfg_ids])
    else:
        conn.execute(f'DELETE FROM telemetry_config_jobs WHERE device_config_id IN ({cfg_ph})', cfg_ids)
    conn.execute(f'DELETE FROM telemetry_subscriptions WHERE config_id IN ({cfg_ph})', cfg_ids)
    conn.execute(f'DELETE FROM telemetry_device_configs WHERE id IN ({cfg_ph})', cfg_ids)
_DEVICE_FK_DELETE_TABLES = (
    'ip_addresses', 'ip_inventory', 'ipam_fhrp_group_members', 'jobs', 'config_snapshots',
    'topology_discovery_run_devices', 'compliance_findings', 'device_health_samples',
    'device_telemetry_samples', 'device_telemetry_hourly', 'config_drift_results',
    'capacity_snapshots', 'inspection_results',
)
_DEVICE_PAIR_FK_DELETE_TABLES = ('links', 'topology_links', 'topology_observations')

def cleanup_device_fk_references(conn, device_id: str, asset_id: str | None = None) -> None:
    """Clean up all non-cascading (NO ACTION / RESTRICT) FK references to a device."""
    interface_cursor = conn.execute('SELECT id FROM interfaces WHERE device_id = ?', (device_id,))
    interface_rows = interface_cursor.fetchall() if hasattr(interface_cursor, 'fetchall') else []
    interface_ids = [r['id'] if isinstance(r, dict) else r[0] for r in interface_rows]
    conn.execute('UPDATE prefixes SET gateway_device_id = NULL WHERE gateway_device_id = ?', (device_id,))
    if interface_ids:
        ph = ','.join('?' for _ in interface_ids)
        conn.execute(f'DELETE FROM ip_addresses WHERE interface_id IN ({ph})', interface_ids)
        conn.execute(f'UPDATE prefixes SET gateway_interface_id = NULL WHERE gateway_interface_id IN ({ph})', interface_ids)
        conn.execute(f'DELETE FROM topology_links WHERE source_interface_id IN ({ph}) OR target_interface_id IN ({ph})', [*interface_ids, *interface_ids])
    _cleanup_telemetry_fk_references(conn, device_id=device_id, asset_id=asset_id)
    for table in _DEVICE_FK_DELETE_TABLES:
        conn.execute(f'DELETE FROM {table} WHERE device_id = ?', (device_id,))
    for table in _DEVICE_PAIR_FK_DELETE_TABLES:
        conn.execute(f'DELETE FROM {table} WHERE source_device_id = ? OR target_device_id = ?', (device_id, device_id))
    conn.execute("DELETE FROM tag_assignments WHERE resource_type='device' AND resource_id = ?", (device_id,))
    from services.wan_link_service import delete_wan_links_for_device
    delete_wan_links_for_device(conn, device_id)

def _delete_linked_device(conn, asset_id: str) -> str | None:
    row = conn.execute('SELECT id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
    if not row:
        return None
    device_id = row['id'] if isinstance(row, dict) else row[0]
    cleanup_device_fk_references(conn, device_id, asset_id=asset_id)
    conn.execute('DELETE FROM devices WHERE id = ?', (device_id,))
    return str(device_id)

def _invalidate_deleted_device_snmp_result_cache(device_ids: list[str] | tuple[str, ...]) -> None:
    try:
        from services.snmp_service import invalidate_snmp_result_cache_scope
    except Exception as exc:  # noqa: BLE001
        logger.warning('Unable to load SNMP result cache invalidator (%s)', type(exc).__name__)
        return
    for device_id in dict.fromkeys(str(item or '').strip() for item in device_ids):
        if device_id:
            try:
                invalidate_snmp_result_cache_scope(device_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning('Failed to invalidate SNMP result cache after deleting device %s (%s)', device_id, type(exc).__name__)

def _validate_asset_mac_address(raw_value: object) -> str:
    raw = str(raw_value or '').strip()
    if not raw:
        return ''
    hex_digits = re.sub(r'[:.\-\s]', '', raw).lower()
    if len(hex_digits) != 12 or not re.fullmatch(r'[0-9a-f]{12}', hex_digits):
        raise ValueError(f"MAC 地址 '{raw}' 格式不正确，请使用 aa:bb:cc:dd:ee:ff 或 aa-bb-cc-dd-ee-ff")
    return ':'.join(hex_digits[i:i + 2] for i in range(0, 12, 2))


def _validate_asset_ip_address(raw_value: object, field_name: str = '管理IP') -> str:
    raw = str(raw_value or '').strip()
    if not raw:
        return ''
    try:
        ipaddress.ip_address(raw)
        return raw
    except ValueError:
        raise ValueError(f"{field_name} '{raw}' 不是有效的 IPv4 或 IPv6 地址")

def _coerce_int(v, default, lo=None, hi=None):
    if v is None or v == '':
        return default
    try:
        vi = int(v)
    except (ValueError, TypeError):
        return default
    if (lo is not None and vi < lo) or (hi is not None and vi > hi):
        return None if default is None else max(lo, min(hi, vi))
    return vi

def _normalize_batch_ids(value: list[str]) -> list[str]:
    normalized = list(dict.fromkeys(str(aid).strip() for aid in value if str(aid).strip()))
    if not normalized:
        raise ValueError('asset_ids must contain at least one asset ID')
    return normalized

class _AssetInput(BaseModel):
    model_config = ConfigDict(extra='allow')
    _partial: ClassVar[bool] = False
    @field_validator('management_ip', 'business_ip', mode='before', check_fields=False)
    @classmethod
    def validate_ips(cls, v, info):
        return None if (cls._partial and v is None) else _validate_asset_ip_address(v, '管理IP' if info.field_name == 'management_ip' else '业务IP')
    @field_validator('mac_address', mode='before', check_fields=False)
    @classmethod
    def validate_mac_address(cls, v):
        return None if (cls._partial and v is None) else _validate_asset_mac_address(v)
    @field_validator('ssh_algorithm_profile', mode='before', check_fields=False)
    @classmethod
    def validate_ssh_algorithm_profile(cls, v):
        return None if (cls._partial and v is None) else normalize_ssh_algorithm_profile(v)
    @field_validator('connection_method', 'winrm_auth_mode', 'winrm_tls_mode', mode='before', check_fields=False)
    @classmethod
    def validate_enums(cls, v, info):
        if cls._partial and v is None:
            return None
        default, allowed, msg = {
            'connection_method': ('ssh', {'ssh', 'netconf', 'winrm', 'web', 'icmp_only', 'tcp_probe', 'snmp_only', 'none'}, 'Connection method must be ssh, netconf, winrm, web, icmp_only, tcp_probe, snmp_only or none'),
            'winrm_auth_mode': ('ntlm', {'ntlm', 'basic'}, 'WinRM authentication mode must be ntlm or basic'),
            'winrm_tls_mode': ('pin_fingerprint', {'verify_ca', 'pin_fingerprint', 'insecure_lab'}, 'WinRM TLS mode must be verify_ca, pin_fingerprint or insecure_lab'),
        }[info.field_name]
        value = str(v if cls._partial else v or default).strip().lower()
        if value not in allowed:
            raise ValueError(msg)
        return value
    @field_validator('winrm_port', mode='before', check_fields=False)
    @classmethod
    def validate_windows_ports(cls, v):
        if cls._partial and v is None:
            return None
        if not 1 <= (value := int(v)) <= 65535:
            raise ValueError('Windows management port must be between 1 and 65535')
        return value
    @field_validator('power_watts', mode='before', check_fields=False)
    @classmethod
    def validate_power_watts(cls, v):
        return _coerce_int(v, 0)

class AssetCreate(_AssetInput):
    asset_type: str
    asset_tag: str = ''
    serial_number: str = ''
    vendor: str = ''
    model: str = ''
    hostname: str = ''
    site_id: str = ''
    rack: str = ''
    rack_unit: str = ''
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
    mac_address: str = ''
    physical_location: str = ''
    device_role: str = ''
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
    platform: str = ''
    connection_method: str = 'ssh'
    ssh_algorithm_profile: str = 'auto'
    username: str = ''
    password: str = ''
    normal_username: str = ''
    normal_password: str = ''
    admin_username: str = ''
    admin_password: str = ''
    enable_password: str = ''
    auth_model: str = 'single'
    snmp_community: str = ''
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
    snmp_credential_name: Optional[str] = ''
    tag_ids: list[str] = []
    tag_codes: str = ''
    web_profiles: list[WebAccessProfileInput] = Field(default_factory=list)
    @field_validator('u_height', mode='before')
    @classmethod
    def validate_u_height(cls, v):
        return _coerce_int(v, 1, 1, 60)
    @field_validator('planned_start_u', mode='before')
    @classmethod
    def validate_planned_start_u(cls, v):
        return _coerce_int(v, None, 1, 60)
    @field_validator('snmp_port', mode='before')
    @classmethod
    def validate_snmp_port(cls, v):
        return _coerce_int(v, 161)
    @field_validator('management_port', mode='before')
    @classmethod
    def validate_management_port(cls, v):
        return _coerce_int(v, 22, 0, 65535)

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
    device_source_address: Optional[str] = Field(default=None, max_length=64)
    credential_id: Optional[str] = Field(default=None, max_length=160)
    tls_profile_id: Optional[str] = Field(default=None, max_length=160)
    allowed_sources: list[str] = Field(min_length=1, max_length=32)
    enabled: bool = False
    revision: int = Field(default=1, gt=0)
    subscriptions: list[AssetImportTelemetrySubscription] = Field(default_factory=list, max_length=32)

class AssetImportCreate(AssetCreate):
    remote_desktop_profiles: list[AssetImportRemoteDesktopProfile] = Field(default_factory=list)
    telemetry_config: Optional[AssetImportTelemetryConfig] = None

AssetUpdate = create_model(
    'AssetUpdate',
    __base__=_AssetInput,
    _partial=(ClassVar[bool], True),
    production_mode=(Optional[str], None),
    **{name: (Optional[field.annotation], None) for name, field in AssetCreate.model_fields.items()},
)

class BatchTakeoverRequest(BaseModel):
    asset_ids: list[str]

class BatchAssetDeleteRequest(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=1000)
    normalize_asset_ids = field_validator('asset_ids')(_normalize_batch_ids)

class BatchAssetSnmpSyncRequest(BaseModel):
    asset_ids: list[str] = Field(min_length=1)
    normalize_asset_ids = field_validator('asset_ids')(_normalize_batch_ids)
# ── Summary ──────────────────────────────────────────────────────────
_ASSET_SEVERITIES = frozenset({"critical", "major", "warning", "healthy"})

def _asset_severity_sql(has_monitoring: bool = True) -> str:
    if not has_monitoring:
        return "'unknown'"
    online = _ONLINE_STATUS_SQL
    lc = "LOWER(COALESCE(NULLIF(TRIM(d.lifecycle_status), ''), pa.lifecycle_status, ''))"
    st = "LOWER(COALESCE(pa.status, ''))"
    return (
        f"CASE WHEN {online} = 'offline' OR {st} IN ('inactive', 'decommissioned') OR {lc} = 'decommissioned' THEN 'critical' "
        f"WHEN {st} = 'maintenance' OR {lc} = 'maintenance' THEN 'major' "
        f"WHEN ((COALESCE(pa.warranty_expiry, '') <> '' AND pa.warranty_expiry <= ? AND pa.warranty_expiry >= ?) OR {st} = 'in_storage' OR {lc} = 'staging') THEN 'warning' "
        f"WHEN {online} = 'online' THEN 'healthy' ELSE 'unknown' END"
    )

@router.get('/assets/summary')
def asset_summary(_user=require_role("Viewer")):
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    online_sql = _online_status_sql(has_monitoring)
    severity_sql = _asset_severity_sql(has_monitoring)
    with closing(get_db_connection()) as conn:
        sc, sp = _asset_scope_clauses(conn, _user)
        _w = lambda extra='': (' WHERE ' + ' AND '.join([*sc, *([extra] if extra else [])])) if (sc or extra) else ''
        now_str, future_str = _utc_now()[:10], (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%d')
        agg = conn.execute(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN pa.asset_type = 'server' THEN 1 ELSE 0 END), 0) AS servers, "
            "COALESCE(SUM(CASE WHEN pa.asset_type = 'network_device' THEN 1 ELSE 0 END), 0) AS network, "
            "COALESCE(SUM(CASE WHEN pa.asset_type = 'dumb_device' THEN 1 ELSE 0 END), 0) AS dumb_devices, "
            "COALESCE(SUM(CASE WHEN COALESCE(pa.warranty_expiry, '') <> '' AND pa.warranty_expiry <= ? AND pa.warranty_expiry >= ? THEN 1 ELSE 0 END), 0) AS warranty_soon "
            f"FROM physical_assets pa{_w()}",
            [future_str, now_str, *sp],
        ).fetchone()
        total = int(agg['total'] or 0)
        servers = int(agg['servers'] or 0)
        network = int(agg['network'] or 0)
        dumb_devices = int(agg['dumb_devices'] or 0)
        warranty_soon = int(agg['warranty_soon'] or 0)
        by_status = {r['status']: r['cnt'] for r in conn.execute(f'SELECT pa.status, COUNT(*) AS cnt FROM physical_assets pa{_w()} GROUP BY pa.status', sp)}
        by_vendor = {r['vendor']: r['cnt'] for r in conn.execute('SELECT pa.vendor, COUNT(*) AS cnt FROM physical_assets pa' + _w("pa.vendor != ''") + ' GROUP BY pa.vendor ORDER BY cnt DESC', sp)}
        by_site = {r['site_name']: r['cnt'] for r in conn.execute(f"SELECT COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), 'unassigned') AS site_name, COUNT(*) AS cnt FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id{_w()} GROUP BY s.site_name, s.site_code ORDER BY cnt DESC", sp)}
        by_department = {r['department']: r['cnt'] for r in conn.execute('SELECT pa.department, COUNT(*) AS cnt FROM physical_assets pa' + _w("pa.department != ''") + ' GROUP BY pa.department ORDER BY cnt DESC', sp)}
        by_online, by_platform = {}, {}
        by_severity = {s: 0 for s in _ASSET_SEVERITIES} if has_monitoring else {'unknown': 0}
        sev_params = [future_str, now_str, *sp] if has_monitoring else list(sp)
        for row in conn.execute(
            f"SELECT {online_sql} AS online_status, COALESCE(NULLIF(TRIM(pa.platform), ''), 'unknown') AS platform, "
            f"{severity_sql} AS severity, COUNT(DISTINCT pa.id) AS cnt FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id"
            + _w("pa.asset_type IN ('network_device', 'server')") + " GROUP BY 1, 2, 3 ORDER BY 2, 1", sev_params,
        ):
            c = int(row['cnt']); ov = str(row['online_status'] or ('unknown' if has_monitoring else 'unmonitored')).strip().lower() or ('unknown' if has_monitoring else 'unmonitored'); pv = str(row['platform'] or 'unknown').strip() or 'unknown'; sv = str(row['severity'] or '').strip().lower()
            by_online[ov] = by_online.get(ov, 0) + c; by_platform[pv] = by_platform.get(pv, 0) + c
            by_severity[sv] = by_severity.get(sv, 0) + c
        by_type = {'server': servers, 'network_device': network}
        if dumb_devices > 0:
            by_type['dumb_device'] = dumb_devices
        return {'total': total, 'by_type': by_type, 'by_online_status': by_online, 'by_severity': by_severity, 'by_platform': by_platform, 'warranty_expiring_soon': warranty_soon, 'by_status': by_status, 'by_vendor': by_vendor, 'by_site': by_site, 'by_department': by_department}
# ── List / Search ────────────────────────────────────────────────────

@router.get('/assets')
def list_assets(
    asset_type: str = 'all', vendor: str = '', site_id: str = '', department: str = '',
    device_category: str = '', lifecycle_status: str = '', status: str = 'all',
    severity: str = 'all', device_role: str = '', tag_ids: str = '', tag_match_all: bool = True,
    q: str = '', page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=1000),
    include_facets: bool = False, sort_key: str = '', sort_direction: str = 'asc',
    _user=require_role("Viewer"),
):
    has_monitoring, _has_pam, has_dcim, _ledger = _asset_license_flags()
    allowed_severities = _ASSET_SEVERITIES | {'unknown'}
    if severity != 'all' and severity not in allowed_severities:
        raise HTTPException(status_code=422, detail='Invalid severity')
    online_sql = _online_status_sql(has_monitoring)
    severity_sql = _asset_severity_sql(has_monitoring)
    with closing(get_db_connection()) as conn:
        conditions, params = _asset_scope_clauses(conn, _user)
        for col, val, skip in (
            ('pa.asset_type', asset_type, 'all'), ('pa.site_id', site_id, ''),
            ('pa.department', department, ''), ('pa.device_category', device_category, ''),
            ("COALESCE(NULLIF(d.lifecycle_status, ''), NULLIF(pa.lifecycle_status, ''), 'staging')", lifecycle_status, 'all'),
            ('pa.device_role', device_role, ''),
        ):
            if val and val != skip:
                conditions.append(f'{col} = ?')
                params.append(val)
        req_tags = [i.strip() for i in tag_ids.split(',') if i.strip()][:100]
        if req_tags:
            t_exists = ["EXISTS (SELECT 1 FROM tag_assignments dt_filter WHERE dt_filter.resource_type='device' AND dt_filter.resource_id = d.id AND dt_filter.tag_id = ?)" for _ in req_tags]
            if tag_match_all:
                conditions.extend(t_exists)
            else:
                conditions.append(f"({' OR '.join(t_exists)})")
            params.extend(req_tags)
        if q:
            from database import _USE_PG
            _search_cols = (
                "pa.asset_tag", "pa.serial_number", "pa.hostname",
                "pa.vendor", "pa.model", "pa.management_ip",
                "pa.business_ip", "pa.mac_address", "pa.physical_location",
                "pa.rack", "s.site_name", "s.site_code",
            )
            search_clauses = [f"{col} ILIKE ?" for col in _search_cols] if _USE_PG else [f"LOWER({col}) LIKE LOWER(?)" for col in _search_cols]
            params.extend([f'%{q}%'] * len(_search_cols))
            q_member = q.strip().lower()
            if q_member:
                search_clauses.append(
                    "EXISTS (SELECT 1 FROM asset_chassis_members acm "
                    "WHERE acm.asset_id = pa.id AND LOWER(acm.serial_number) LIKE ?)"
                )
                search_clauses.append(
                    "EXISTS (SELECT 1 FROM asset_stack_members asm "
                    "WHERE asm.asset_id = pa.id AND asm.status = 'active' AND LOWER(asm.serial_number) LIKE ?)"
                )
                params.extend([f'%{q_member}%', f'%{q_member}%'])
            conditions.append(f"({' OR '.join(search_clauses)})")
        if severity != 'all':
            conditions.append("pa.asset_type IN ('network_device', 'server')")
            conditions.append(f"({severity_sql}) = ?")
            if has_monitoring:
                now_str, future_str = _utc_now()[:10], (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%d')
                params.extend([future_str, now_str, severity])
            else:
                params.append(severity)
        facets = {}
        if include_facets:
            facet_where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
            status_counts, vendors = {}, set()
            for row in conn.execute(
                f"SELECT pa.status, pa.vendor, COUNT(*) AS cnt {_ASSET_BASE_JOIN}{facet_where} GROUP BY pa.status, pa.vendor",
                params,
            ):
                if row['vendor']:
                    vendors.add(row['vendor'])
                if not vendor or row['vendor'] == vendor:
                    key = row['status'] or 'unknown'
                    status_counts[key] = status_counts.get(key, 0) + int(row['cnt'])
            facets = {'status_counts': status_counts, 'vendors': sorted(vendors)}
        if vendor:
            conditions.append('pa.vendor = ?')
            params.append(vendor)
        if status != 'all':
            conditions.append(f'{online_sql} = ?' if status in ('online', 'offline', 'pending', 'unmonitored') else 'pa.status = ?')
            params.append(status)
        sort = {'hostname': 'pa.hostname', 'vendor': 'pa.vendor', 'site_name': "COALESCE(NULLIF(s.site_name,''),s.site_code)", 'status': 'pa.status'}.get(sort_key)
        direction = 'DESC' if sort_direction == 'desc' else 'ASC'
        ordering = f'{sort} {direction}' if sort else 'pa.created_at DESC'
        where = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''
        total = conn.execute(f'SELECT COUNT(*) {_ASSET_BASE_JOIN}{where}', params).fetchone()[0]
        if total == 0:
            return {**facets, 'items': [], 'total': 0, 'page': page, 'page_size': page_size, 'total_pages': 1}
        rows = conn.execute(
            f"""SELECT pa.*, d.id AS device_id, COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled,
                       d.collection_policy_json AS _device_collection_policy, s.site_name, s.site_code, s.tenant_id AS site_tenant_id,
                       d.lifecycle_status AS device_lifecycle_status, d.onboarding_status AS onboarding_status,
                       {online_sql} AS online_status,
                       COALESCE(NULLIF(pa.normal_username,''), d.normal_username, '') AS normal_username,
                       COALESCE(NULLIF(pa.admin_username,''), d.admin_username, '') AS admin_username,
                       COALESCE(NULLIF(pa.username,''), d.username, '') AS username,
                       sc.credential_name AS snmp_credential_name
                {_ASSET_BASE_JOIN} LEFT JOIN credentials sc ON sc.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), d.snmp_credential_id)
                {where} ORDER BY {ordering}, pa.id, d.id LIMIT ? OFFSET ?""",
            params + [page_size, (page - 1) * page_size],
        ).fetchall()
        items = []
        for r in rows:
            item = dict(r)
            if item.get('device_lifecycle_status'):
                item['lifecycle_status'] = item['device_lifecycle_status']
            item.pop('device_lifecycle_status', None)
            items.append(_sanitize_asset_item(item))
        item_ids = [str(i.get('id') or '') for i in items]
        placement_map = _asset_placement_map(conn, item_ids, _user) if has_dcim else {}
        from services.asset_chassis_serial_service import get_asset_chassis_members_map
        from services.stack_member_service import get_stack_member_counts_map
        chassis_map, stack_map = get_asset_chassis_members_map(conn, item_ids), get_stack_member_counts_map(conn, item_ids)
        device_ids = [str(i.get('device_id') or '') for i in items if i.get('device_id')]
        tag_map: dict[str, list[dict]] = {}
        if device_ids:
            for tr in conn.execute(
                f"SELECT dt.resource_id AS device_id, td.id, td.category, td.code, td.code AS value, td.label, td.label_zh, "
                f"td.color, td.icon, td.description, td.sort_order, td.built_in, td.created_at, td.source_type, td.is_system "
                f"FROM tag_assignments dt JOIN tag_definitions td ON td.id = dt.tag_id "
                f"WHERE dt.resource_type='device' AND dt.resource_id IN ({','.join('?' for _ in device_ids)}) "
                "ORDER BY td.category, td.sort_order, td.code", device_ids,
            ).fetchall():
                t = dict(tr); tag_map.setdefault(str(t.pop('device_id')), []).append(t)
        web_map = _query_web_profiles_map(conn, item_ids, include_target_host=True)
        for item in items:
            aid = str(item.get('id') or '')
            item.update({'placement': placement_map.get(aid), 'chassis_members': chassis_map.get(aid, []), **_stack_count_fields(stack_map.get(aid)), 'tags': tag_map.get(str(item.get('device_id') or ''), []), 'web_profiles': web_map.get(aid, [])})
        return {**facets, 'items': items, 'total': total, 'page': page, 'page_size': page_size, 'total_pages': max(1, -(-total // page_size))}

@router.get('/assets/tree')
def asset_tree(_user=require_role("Viewer")):
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    online_sql = _online_status_sql(has_monitoring)
    with closing(get_db_connection()) as conn:
        sc, sp = _asset_scope_clauses(conn, _user)
        group_cols = "pa.site_id, s.site_name, s.site_code, pa.asset_type, pa.device_category, pa.device_role"
        if has_monitoring:
            group_cols += f", {online_sql}"
        rows = conn.execute(
            f"""SELECT COALESCE(NULLIF(pa.asset_type, ''), 'other') AS asset_type,
                       COALESCE(NULLIF(pa.device_category, ''), 'other') AS device_category,
                       COALESCE(NULLIF(pa.site_id, ''), 'unassigned') AS site_id,
                       COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), 'Unassigned site') AS site_name,
                       {online_sql} AS online_status, COUNT(*) AS asset_count
                FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id LEFT JOIN devices d ON d.asset_id = pa.id
                {('WHERE ' + ' AND '.join(sc)) if sc else ''}
                GROUP BY {group_cols}
                ORDER BY site_name, pa.asset_type, pa.device_category, pa.device_role, online_status""",
            sp,
        ).fetchall()
        return {'items': [dict(r) for r in rows]}

_IMPORT_TELEMETRY_NOTES = (
    '按资产编号关联“网络设备”工作表。', '来自 Telemetry 管理页的官方协议档 ID。', '来自 Telemetry 管理页的专用接收器 ID；不能填写 SNMP 采集器 ID。',
    '来自 Telemetry 管理页的活动 TLS 配置 ID；不得填写证书或私钥内容。', '设备侧配置的 Telemetry 上送源 IP；可留空。',
    '接收端实际观察到的来源 IP 白名单（必填），多个地址以逗号分隔。', '此资产下的订阅名称；同一设备内必须唯一。', '已发布订阅模板的 ID。',
    '订阅模板的已发布版本号（正整数）。', '采样周期秒数（5~86400）。', '可选；多个路径以逗号分隔，留空使用模板全部路径。',
    '留空默认“否”（保持停用），完成设备侧 gRPC Dial-out 配置后再启用。',
)
_IMPORT_GUIDE_ROWS = (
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
)
_IMPORT_STATIC_LISTS = (
    ('nv', 'NetworkVendors', ['Cisco', 'Huawei', 'H3C', 'Arista', 'Juniper', 'Ruijie', 'ZTE', 'Raisecom', 'Maipu', 'DPtech', 'DCN', 'FiberHome', 'Nokia', 'Aruba', 'Extreme Networks', 'Ruckus', 'MikroTik', 'Ubiquiti', 'D-Link', 'TP-Link', 'Dell', 'Brocade', 'Ciena', 'Alcatel-Lucent Enterprise', 'Allied Telesis', 'Edgecore', 'Fortinet', 'Palo Alto', 'Hillstone', 'Sangfor', 'Check Point', 'Sophos', 'SonicWall', 'WatchGuard', 'F5', 'A10 Networks', 'Barracuda', 'Venustech', 'NSFOCUS', 'Topsec', 'Qi An Xin'], True),
    ('np', 'NetworkPlatforms', ['Cisco IOS', 'Cisco NX-OS', 'Cisco IOS-XE', 'Cisco IOS-XR', 'Cisco ASA/Firepower', 'Huawei VRPv5', 'Huawei VRPv8', 'Huawei YunShan OS', 'Huawei SmartAX', 'Huawei USG', 'H3C Comware', 'Arista EOS', 'Juniper JunOS', 'Juniper SRX', 'Ruijie RGOS', 'ZTE ZXROS', 'Raisecom ROS', 'Maipu Network OS', 'DPTech Conplat (Switch)', 'DPTech Conplat FW (Firewall)', 'DCN Network OS', 'FiberHome Fengine', 'Nokia SR OS', 'Aruba AOS-CX', 'Aruba AOS', 'Extreme EXOS', 'Extreme VOSS', 'Ruckus FastIron', 'MikroTik RouterOS', 'Ubiquiti EdgeOS/EdgeSwitch', 'Ubiquiti UniFi', 'D-Link Network', 'TP-Link Omada', 'Dell OS10', 'Brocade FastIron', 'Ciena SAOS', 'ALE AOS', 'AlliedWare Plus', 'Edgecore OcNOS', 'FortiOS', 'PAN-OS', 'Hillstone StoneOS', 'Sangfor NGAF / Network Secure', 'Check Point Gaia', 'Sophos Firewall', 'SonicOS', 'WatchGuard Fireware', 'F5 BIG-IP', 'A10 ACOS', 'Barracuda CloudGen Firewall', 'Venustech USG', 'NSFOCUS Firewall/WAF', 'Topsec Firewall', 'Qi An Xin Firewall'], True),
    ('nc', 'NetworkCategories', ['交换机', '路由器', '防火墙', '负载均衡', '无线控制器', '无线AP', 'SD-WAN边缘', 'VPN网关', '其他网络设备'], False),
    ('nr', 'NetworkRoles', ['核心层', '汇聚层', '接入层', '边缘设备', '交换机', '路由器', '防火墙', '无线控制器', '无线接入点', '负载均衡', 'WAF', 'VPN 网关', 'SD-WAN 边缘', 'OOB 管理交换机', '其他网络设备'], False),
    ('orig', 'AssetOrigins', ['新设备', '存量设备'], False),
    ('life', 'LifecycleStates', ['待投产', '已投产', '维护中', '已退役'], False),
    ('sv', 'ServerVendors', ['Dell', 'HP', 'Lenovo', 'Inspur', 'Huawei', 'Generic Server'], False),
    ('sp', 'ServerPlatforms', ['Linux (Generic)', 'Ubuntu', 'CentOS', 'Debian', 'Red Hat (RHEL)', 'Windows Server', 'VMware ESXi', 'Synology NAS (DSM)', 'NVR / DVR (SNMP)', 'Storage / SNMP Hardware'], False),
    ('sc', 'ServerCategories', ['机架式服务器', '刀片服务器', '塔式服务器', '高密度服务器', 'GPU服务器', '存储服务器', '虚拟化宿主机', '其他服务器'], False),
    ('sr', 'ServerRoles', ['业务服务器', '数据库服务器', 'Web服务器', '文件服务器', '中间件服务器', '虚拟化宿主机', '存储服务器', '备份服务器', '其他服务器'], False),
    ('mp', 'MgmtProtocols', ['SSH', 'NETCONF', 'HTTP', 'HTTPS', 'NONE'], False),
    ('yn', 'YesNo', ['是', '否'], False),
    ('cm', 'CredModes', ['继承资产凭据', '独立凭据'], False),
    ('rp', 'RdpProtocols', ['RDP', 'VNC'], False),
    ('rs', 'RdpSecurity', ['nla', 'any', 'tls', 'rdp'], False),
)
_IMPORT_BINDINGS = (
    ('网络设备', (('D', 'nv', False), ('F', 'np', False), ('H', 'nc', True), ('I', 'nr', True), ('J', 'site', False), ('K', 'rack', False), ('N', 'cred', False), ('O', 'cred', False), ('Q', 'orig', True), ('R', 'life', True))),
    ('服务器', (('E', 'sv', False), ('G', 'sp', False), ('I', 'sc', True), ('J', 'sr', True), ('N', 'site', False), ('O', 'rack', False), ('R', 'cred', False), ('S', 'cred', False), ('T', 'orig', True), ('U', 'life', True))),
    ('管理入口', (('C', 'mp', True), ('F', 'yn', True), ('G', 'cm', True), ('H', 'cred', False), ('I', 'cred', False))),
    ('远程桌面', (('C', 'rp', True), ('D', 'yn', True), ('G', 'rs', True), ('I', 'yn', True))),
    ('Telemetry采集', (('L', 'yn', True),)),
)

def _build_asset_import_template(snmp_credential_names: list[str], *, site_names: list[str] | None = None, rack_names: list[str] | None = None, access_credential_names: list[str] | None = None) -> bytes:
    """Build the streamlined 6-sheet asset import workbook with refined styling and direct column dropdowns."""
    from io import BytesIO
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    fill_opt, fill_req, fill_ex = (PatternFill(start_color=c, end_color=c, fill_type='solid') for c in ('1E293B', '1D4ED8', 'F1F5F9'))
    s_hdr, s_body = Side(style='thin', color='334155'), Side(style='thin', color='E2E8F0')
    hdr_border = Border(left=s_hdr, right=s_hdr, top=Side(style='thin', color='1E293B'), bottom=Side(style='medium', color='0F172A'))
    body_border = Border(left=s_body, right=s_body, top=s_body, bottom=s_body)
    hdr_font, body_font, ex_font = (Font(name='Microsoft YaHei', size=10, bold=b, color=c) for b, c in ((True, 'FFFFFF'), (False, '0F172A'), (False, '334155')))
    hdr_align, body_align = Alignment(horizontal='center', vertical='center', wrap_text=True), Alignment(horizontal='left', vertical='center', wrap_text=True)
    _clean = lambda vals: sorted({str(v).strip() for v in (vals or []) if str(v or '').strip()}, key=str.casefold)
    clean_sites, clean_racks, clean_access_creds = _clean(site_names), _clean(rack_names), _clean(access_credential_names)
    sample_site = clean_sites[0] if clean_sites else 'WH-DC-01'
    def init_sheet(title: str, columns: list[tuple[str, int, bool]], example_row: list[object] | None = None):
        ws = wb.create_sheet(title); ws.views.sheetView[0].showGridLines = True; ws.row_dimensions[1].height = 28
        for i, (label, width, req) in enumerate(columns, start=1):
            c = ws.cell(row=1, column=i, value=label)
            c.fill, c.font, c.alignment, c.border = (fill_req if req else fill_opt), hdr_font, hdr_align, hdr_border
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
        if example_row is not None:
            ws.row_dimensions[2].height = 24
            for i, val in enumerate(example_row, start=1):
                c = ws.cell(row=2, column=i, value=val); c.fill, c.font, c.alignment, c.border = fill_ex, ex_font, body_align, body_border
        ws.freeze_panes = 'A2'; return ws
    sheets = {
        '网络设备': init_sheet('网络设备', [('资产编号 *', 18, True), ('管理IP *', 16, True), ('主机名', 16, False), ('厂商', 16, False), ('型号', 18, False), ('平台', 22, False), ('序列号', 20, False), ('设备分类', 14, False), ('角色', 14, False), ('站点', 16, False), ('机柜', 14, False), ('起始U位', 10, False), ('U高度', 10, False), ('绑定普通凭据', 18, False), ('绑定特权凭据', 18, False), ('SNMP凭据名称（选填）', 22, False), ('录入来源 *', 14, True), ('投产状态 *', 14, True), ('免上收投产原因', 22, False), ('备注', 28, False)], ['NET-DC01-001', '192.168.10.11', 'sw-core-01', 'Huawei', 'CE6865', 'Huawei VRPv8', '2102351ABC001', '交换机', '核心层', sample_site, '', '', 1, '', '', '', '新设备', '待投产', '', '核心交换机示例（导入前请替换或删除）']),
        '服务器': init_sheet('服务器', [('资产编号 *', 18, True), ('管理IP *', 16, True), ('业务IP', 16, False), ('主机名', 16, False), ('厂商', 16, False), ('型号', 18, False), ('平台', 18, False), ('序列号', 20, False), ('设备分类', 16, False), ('角色', 14, False), ('VLAN', 12, False), ('上联交换机', 16, False), ('上联端口', 14, False), ('站点', 16, False), ('机柜', 14, False), ('起始U位', 10, False), ('U高度', 10, False), ('绑定普通凭据', 18, False), ('绑定特权凭据', 18, False), ('录入来源 *', 14, True), ('投产状态 *', 14, True), ('免上收投产原因', 22, False), ('备注', 28, False)], ['SRV-DC01-001', '10.0.1.10', '192.168.1.10', 'web-srv-01', 'Dell', 'PowerEdge R750', 'Linux (Generic)', 'CZJ2345G0HN', '机架式服务器', '业务服务器', 'VLAN100', 'sw-core-01', 'GE0/0/1', sample_site, '', '', 2, '', '', '新设备', '待投产', '', '业务服务器示例（导入前请替换或删除）']),
        '管理入口': init_sheet('管理入口', [('资产编号', 18, False), ('主机名', 20, False), ('管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）', 42, False), ('端口（可留空自动默认）', 24, False), ('登录路径（Web填写，如 /login）', 30, False), ('是否启用', 12, False), ('凭据模式（默认继承资产）', 28, False), ('绑定凭据（推荐）', 22, False), ('绑定特权凭据（推荐）', 26, False), ('备注（填写场景）', 42, False)], ['SRV-DC01-001', 'web-srv-01', 'HTTPS', 443, '/login', '是', '继承资产凭据', '', '', '仅需额外配置 Web/NETCONF/NONE 时填写；默认已自动开通 SSH:22']),
        '远程桌面': init_sheet('远程桌面', [('资产编号 *', 18, True), ('主机名 *', 16, True), ('远程桌面协议 *', 16, True), ('是否启用', 12, False), ('端口', 10, False), ('RDP 域', 14, False), ('RDP 安全模式', 16, False), ('RDP 证书 SHA-256 指纹', 28, False), ('允许剪贴板', 14, False), ('配置名称', 18, False)], ['SRV-DC01-001', 'web-srv-01', 'RDP', '是', 3389, '', 'nla', '', '否', 'RDP 管理示例']),
        'Telemetry采集': init_sheet('Telemetry采集', [('资产编号 *', 18, True), ('协议档 ID *', 24, True), ('采集器 ID *', 20, True), ('TLS 配置 ID *', 22, True), ('设备上送源 IP（可选）', 22, False), ('接收端允许来源 IP *', 22, True), ('订阅名称 *', 20, True), ('模板 ID *', 22, True), ('模板版本 *', 12, True), ('周期秒 *', 12, True), ('采集路径（可选）', 28, False), ('启用设备配置', 14, False)], ['NET-DC01-001', 'huawei-grpc-dialout', 'collector-01', 'tls-prod-01', '', '192.168.10.11', 'if-traffic-30s', 'tpl-huawei-if', 1, 30, '', '否']),
    }
    for i, note in enumerate(_IMPORT_TELEMETRY_NOTES, start=1):
        sheets['Telemetry采集'].cell(row=1, column=i).comment = Comment(note, 'NetOps')
    guide_sheet = init_sheet('填写说明', [('项目', 20, False), ('规则', 16, False), ('说明', 82, False)])
    for r_idx, r_vals in enumerate(_IMPORT_GUIDE_ROWS, start=2):
        guide_sheet.row_dimensions[r_idx].height = 24
        for c_idx, val in enumerate(r_vals, start=1):
            c = guide_sheet.cell(row=r_idx, column=c_idx, value=val); c.font, c.alignment, c.border = body_font, body_align, body_border
    lists_sheet = wb.create_sheet('_Lists'); lists_sheet.sheet_state = 'hidden'; next_col = 1
    def reg_list(header: str, values: list[str], defined_name: str | None = None) -> str:
        nonlocal next_col
        col_l = openpyxl.utils.get_column_letter(next_col)
        lists_sheet.cell(row=1, column=next_col, value=header).data_type = 's'
        for idx, val in enumerate(values, start=2):
            lists_sheet.cell(row=idx, column=next_col, value=val).data_type = 's'
        ref = f"'_Lists'!${col_l}$2:${col_l}${len(values) + 1}"
        if defined_name: wb.defined_names.add(DefinedName(defined_name, attr_text=ref))
        next_col += 1; return f'={ref}'
    def bind_dd(ws, col: str, formula: str | None, *, strict: bool = True) -> None:
        if not formula: return
        dv = DataValidation(type='list', formula1=formula, allow_blank=True, errorStyle='stop' if strict else 'warning')
        dv.errorTitle, dv.error, dv.promptTitle, dv.prompt = '选项无效', '请从下拉列表中选择系统支持的选项。', '下拉选择', '请点击单元格右侧下拉箭头选择。'
        dv.showErrorMessage, dv.showInputMessage = True, False
        ws.add_data_validation(dv); dv.add(f'{col}2:{col}2000')
    refs = {k: reg_list(h, vals, h if named else None) for k, h, vals, named in _IMPORT_STATIC_LISTS}
    refs.update({'site': reg_list('Sites', clean_sites) if clean_sites else None, 'rack': reg_list('Racks', clean_racks) if clean_racks else None, 'cred': reg_list('AccessCredentials', clean_access_creds) if clean_access_creds else None})
    for sname, cols in _IMPORT_BINDINGS:
        for col, key, strict in cols: bind_dd(sheets[sname], col, refs[key], strict=strict)
    if (names := _clean(snmp_credential_names)):
        hs = wb.create_sheet('_SNMPCredentials'); hs['A1'] = 'SNMP credential profile names'; hs.sheet_state = 'hidden'
        for r_num, cname in enumerate(names, start=2): hs.cell(row=r_num, column=1, value=cname).data_type = 's'
        ref = f"'_SNMPCredentials'!$A$2:$A${len(names) + 1}"
        wb.defined_names.add(DefinedName('SNMPCredentialNames', attr_text=ref))
        snmp_dv = DataValidation(type='list', formula1=f'={ref}', allow_blank=True, errorStyle='stop')
        snmp_dv.errorTitle, snmp_dv.error = 'SNMP 凭据无效', '请选择凭据中心中已存在且配置完整的 SNMPv2/v3 Profile。'
        snmp_dv.promptTitle, snmp_dv.prompt = '选择 SNMP Profile', '只列出凭据中心中配置完整的 SNMPv2/v3 Profile；不使用凭据中心时可留空。'
        snmp_dv.showErrorMessage = snmp_dv.showInputMessage = True
        sheets['网络设备'].add_data_validation(snmp_dv); snmp_dv.add('P2:P2000')
    output = BytesIO(); wb.save(output); return output.getvalue()

def _asset_import_template_site_names(conn) -> list[str]:
    rows = conn.execute("SELECT id, site_code, COALESCE(NULLIF(BTRIM(site_name), ''), site_code) AS label FROM sites ORDER BY label").fetchall()
    return [str(r['label'] or '').strip() for r in rows if not is_reserved_system_site(r['id']) and not is_reserved_system_site(r['site_code']) and str(r['label'] or '').strip()]

@router.get('/assets/import-template', response_class=Response)
def download_asset_import_template(_user=require_role('Operator')):
    with closing(get_db_connection()) as conn:
        rows = conn.execute(
            "SELECT credential_name FROM credentials WHERE credential_name IS NOT NULL AND ("
            "(LOWER(COALESCE(credential_type, '')) = 'snmpv2' AND NULLIF(BTRIM(COALESCE(snmp_community, '')), '') IS NOT NULL) OR "
            "(LOWER(COALESCE(credential_type, '')) = 'snmpv3' AND NULLIF(BTRIM(COALESCE(username, '')), '') IS NOT NULL "
            "AND LOWER(COALESCE(snmp_security_level, '')) IN ('noauthnopriv', 'authnopriv', 'authpriv') "
            "AND (LOWER(COALESCE(snmp_security_level, '')) = 'noauthnopriv' OR NULLIF(BTRIM(COALESCE(snmp_auth_password, '')), '') IS NOT NULL) "
            "AND (LOWER(COALESCE(snmp_security_level, '')) = 'noauthnopriv' OR UPPER(COALESCE(NULLIF(BTRIM(snmp_auth_protocol), ''), 'SHA')) IN ('MD5', 'SHA', 'SHA-224', 'SHA-256', 'SHA-384', 'SHA-512')) "
            "AND (LOWER(COALESCE(snmp_security_level, '')) <> 'authpriv' OR (NULLIF(BTRIM(COALESCE(snmp_priv_password, '')), '') IS NOT NULL AND UPPER(COALESCE(NULLIF(BTRIM(snmp_priv_protocol), ''), 'AES')) IN ('AES', 'DES'))))) "
            "ORDER BY credential_name"
        ).fetchall()
        credential_names = [str(r['credential_name'] or '').strip() for r in rows]
        def _safe_names(sql_or_fn):
            try:
                return sql_or_fn() if callable(sql_or_fn) else [str(r[0] or '').strip() for r in conn.execute(sql_or_fn).fetchall() if str(r[0] or '').strip()]
            except Exception:
                return []
        site_names = _safe_names(lambda: _asset_import_template_site_names(conn))
        rack_names = _safe_names("SELECT name FROM racks WHERE name IS NOT NULL AND BTRIM(name) <> '' ORDER BY name")
        access_credential_names = _safe_names("SELECT credential_name FROM credentials WHERE credential_name IS NOT NULL AND BTRIM(credential_name) <> '' AND LOWER(COALESCE(credential_type, '')) NOT IN ('snmpv2', 'snmpv3') ORDER BY credential_name")
    try:
        content = _build_asset_import_template(credential_names, site_names=site_names, rack_names=rack_names, access_credential_names=access_credential_names)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to build asset import template')
        raise HTTPException(status_code=500, detail='资产导入模板暂时不可用。') from exc
    return Response(
        content=content,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename="asset_import_template.xlsx"', 'Cache-Control': 'no-store'},
    )

def _asset_import_job_visible(conn, user, row: dict) -> bool:
    if not isinstance(user, dict):
        return True
    scope = rack_scope_service.allowed_resource_scope(conn, user, 'asset', 'view')
    if scope.tenant_id and str(row.get('tenant_id') or '') != str(scope.tenant_id):
        return False
    if scope.site_ids is not None or scope.device_group_ids is not None:
        owner = str(row.get('created_by') or '')
        return bool(owner) and owner == str(user.get('username') or user.get('id') or '')
    return True

@router.get('/assets/import-jobs/{batch_id}')
def get_asset_import_job(batch_id: str, _user=require_role("Viewer")):
    from services import asset_import_job_service
    with closing(get_db_connection()) as conn:
        row = asset_import_job_service.get_job(batch_id, conn=conn)
        if not row or not _asset_import_job_visible(conn, _user, row):
            raise HTTPException(status_code=404, detail='Import job not found')
        return asset_import_job_service.serialize_job(row)

@router.get('/assets/{asset_id}')
def get_asset(asset_id: str, _user=require_role("Viewer")):
    has_monitoring, _has_pam, has_dcim, _ledger = _asset_license_flags()
    online_sql = _online_status_sql(has_monitoring)
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            "SELECT pa.*, s.tenant_id AS site_tenant_id, s.site_name, s.site_code, d.id AS device_id, "
            "COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled, d.collection_policy_json AS _device_collection_policy, d.onboarding_status, "
            f"{online_sql} AS online_status, "
            "COALESCE(NULLIF(pa.normal_username,''), d.normal_username, '') AS normal_username, "
            "COALESCE(NULLIF(pa.admin_username,''), d.admin_username, '') AS admin_username, "
            "COALESCE(NULLIF(pa.username,''), d.username, '') AS username, sc.credential_name AS snmp_credential_name "
            f"{_ASSET_BASE_JOIN} LEFT JOIN credentials sc ON sc.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), d.snmp_credential_id) WHERE pa.id = ?",
            (asset_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, row, 'view')
        from services.asset_chassis_serial_service import get_asset_chassis_members_map
        from services.stack_member_service import get_stack_member_counts_map, list_stack_members
        return {
            **_sanitize_asset_item(dict(row)),
            'placement': _asset_placement_map(conn, [asset_id], _user).get(asset_id) if has_dcim else None,
            'chassis_members': get_asset_chassis_members_map(conn, [asset_id]).get(asset_id, []),
            **_stack_count_fields(get_stack_member_counts_map(conn, [asset_id]).get(asset_id)),
            'stack_members': list_stack_members(asset_id, include_history=False, conn=conn),
            'web_profiles': _get_asset_web_profiles(conn, asset_id),
        }

@router.get('/assets/{asset_id}/web-profiles')
def list_asset_web_profiles(asset_id: str, _user=require_role("Viewer")):
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'view')
        return {'items': _get_asset_web_profiles(conn, asset_id)}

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
        if any(ord(c) < 0x20 for c in name):
            raise ValueError('SSH profile name contains control characters')
        return name[:100] or 'SSH'
    @field_validator('target_host', mode='before')
    @classmethod
    def validate_target_host(cls, value):
        try:
            return normalize_target_host(value, allow_empty=True)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from exc
_SSH_PROFILE_COLS = 'id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at'

def _public_ssh_access_profile(row) -> dict:
    p = dict(row)
    p['enabled'] = bool(p.get('enabled'))
    return p

def _load_scoped_asset(conn, asset_id: str, user: dict, action: str):
    asset = conn.execute(
        'SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.id = ?',
        (asset_id,),
    ).fetchone()
    if not asset:
        raise HTTPException(status_code=404, detail='Asset not found')
    _enforce_asset_row_scope(user, asset, action)
    return asset

def _replace_web_profiles(conn, asset_id: str, profiles):
    try:
        return replace_asset_web_profiles(conn, asset_id, profiles)
    except ValueError as exc:
        conn.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc

def _saved_ssh_profile(conn, asset_id: str, profile_id: str) -> dict:
    return _public_ssh_access_profile(conn.execute(f'SELECT {_SSH_PROFILE_COLS} FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?', (profile_id, asset_id)).fetchone())

@router.get('/assets/{asset_id}/ssh-profiles')
def list_asset_ssh_profiles(asset_id: str, _user=require_role('Viewer')):
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'view')
        rows = conn.execute(f'SELECT {_SSH_PROFILE_COLS} FROM asset_ssh_access_profiles WHERE asset_id = ? ORDER BY port, profile_name, id', (asset_id,)).fetchall()
        return {'items': [_public_ssh_access_profile(r) for r in rows]}

@router.post('/assets/{asset_id}/ssh-profiles', status_code=201)
def create_asset_ssh_profile(asset_id: str, body: SSHAccessProfileInput, _user=require_role('Operator')):
    _require_asset_protocol('ssh', required_module='pam', message='当前许可证未启用支持 SSH 的设备接入模块，不支持配置 SSH 访问入口。')
    with _db_tx() as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        pid, now = f'ssh-profile-{uuid.uuid4().hex}', _utc_now()
        conn.execute(
            'INSERT INTO asset_ssh_access_profiles (id, asset_id, profile_name, target_host, enabled, port, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (pid, asset_id, body.profile_name, body.target_host, body.enabled, body.port, now, now),
        )
        return _saved_ssh_profile(conn, asset_id, pid)

@router.put('/assets/{asset_id}/ssh-profiles/{profile_id}')
def update_asset_ssh_profile(asset_id: str, profile_id: str, body: SSHAccessProfileInput, _user=require_role('Operator')):
    _require_asset_protocol('ssh', required_module='pam', message='当前许可证未启用支持 SSH 的设备接入模块，不支持修改 SSH 访问入口。')
    with _db_tx() as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        updated = conn.execute(
            'UPDATE asset_ssh_access_profiles SET profile_name = ?, target_host = ?, enabled = ?, port = ?, updated_at = ? WHERE id = ? AND asset_id = ?',
            (body.profile_name, body.target_host, body.enabled, body.port, _utc_now(), profile_id, asset_id),
        )
        if getattr(updated, 'rowcount', 0) != 1:
            raise HTTPException(status_code=404, detail='SSH profile not found')
        return _saved_ssh_profile(conn, asset_id, profile_id)

@router.delete('/assets/{asset_id}/ssh-profiles/{profile_id}')
def delete_asset_ssh_profile(asset_id: str, profile_id: str, _user=require_role('Administrator')):
    _require_asset_protocol('ssh', required_module='pam', message='当前许可证未启用支持 SSH 的设备接入模块，不支持删除 SSH 访问入口。')
    with _db_tx() as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        deleted = conn.execute('DELETE FROM asset_ssh_access_profiles WHERE id = ? AND asset_id = ?', (profile_id, asset_id))
        if getattr(deleted, 'rowcount', 0) != 1:
            raise HTTPException(status_code=404, detail='SSH profile not found')
        return {'ok': True}

@router.post('/assets/{asset_id}/web-profiles')
def create_asset_web_profile(asset_id: str, body: WebAccessProfileInput, _user=require_role("Operator")):
    _require_asset_protocol('web', required_module='pam', message='当前许可证未启用 pam 模块，不支持配置 Web 访问凭据。')
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        existing = _get_asset_web_profiles(conn, asset_id)
        body.id = None
        profiles = _replace_web_profiles(conn, asset_id, [*existing, body])
        conn.commit()
        return _sanitize_web_profile(profiles[-1])

@router.put('/assets/{asset_id}/web-profiles/{profile_id}')
def update_asset_web_profile(asset_id: str, profile_id: str, body: WebAccessProfileInput, _user=require_role("Operator")):
    _require_asset_protocol('web', required_module='pam', message='当前许可证未启用 pam 模块，不支持修改 Web 访问凭据。')
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        existing = _get_asset_web_profiles(conn, asset_id)
        if not any(str(i['id']) == profile_id for i in existing):
            raise HTTPException(status_code=404, detail='Web profile not found')
        body.id = profile_id
        profiles = _replace_web_profiles(conn, asset_id, [body if str(i['id']) == profile_id else i for i in existing])
        conn.commit()
        return _sanitize_web_profile(next(i for i in profiles if i['id'] == profile_id))

@router.delete('/assets/{asset_id}/web-profiles/{profile_id}')
def delete_asset_web_profile(asset_id: str, profile_id: str, _user=require_role("Administrator")):
    _require_asset_protocol('web', required_module='pam', message='当前许可证未启用 pam 模块，不支持删除 Web 访问凭据。')
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'update')
        if not conn.execute('SELECT id FROM asset_web_access_profiles WHERE id = ? AND asset_id = ?', (profile_id, asset_id)).fetchone():
            raise HTTPException(status_code=404, detail='Web profile not found')
        conn.execute('DELETE FROM asset_web_access_profiles WHERE id = ? AND asset_id = ?', (profile_id, asset_id))
        conn.commit()
        return {'ok': True}
# ── Create ───────────────────────────────────────────────────────────

def _asset_insert_params(asset_id: str, body, now: str, asset_origin: str, legacy_prod: bool, *, is_ledger_only: bool = False) -> tuple:
    fields_set = getattr(body, 'model_fields_set', set()) or set()
    allowed_lc = ('production', 'staging', 'maintenance', 'decommissioned', 'planned')
    if body.asset_type == 'dumb_device' and body.lifecycle_status in ('production', 'staging', 'maintenance', 'decommissioned'):
        eff_lifecycle = body.lifecycle_status
    elif is_ledger_only and body.lifecycle_status in allowed_lc:
        eff_lifecycle = body.lifecycle_status
    else:
        eff_lifecycle = 'production' if legacy_prod else 'staging'
    eff_conn_method = body.connection_method if (not is_ledger_only or 'connection_method' in fields_set) else 'none'
    eff_mgmt_port = _management_port_for_storage(body) if (not is_ledger_only or 'management_port' in fields_set or 'connection_method' in fields_set) else 0
    gov_mode = 'ledger_only' if is_ledger_only else ('legacy_exempt' if legacy_prod else 'managed')
    is_managed = 0 if (is_ledger_only or legacy_prod) else 1
    return (
        asset_id, body.asset_type, body.asset_tag, body.serial_number, body.vendor,
        body.model, body.hostname, body.site_id, body.rack, body.rack_unit,
        body.rack_id, body.rack_position, body.rack_mount_kind,
        max(1, min(60, body.u_height)), body.planned_start_u,
        body.management_ip, body.business_ip, getattr(body, 'mac_address', '') or '', (getattr(body, 'physical_location', '') or '').strip(), body.device_role, body.vlan, body.uplink_switch, body.uplink_port,
        body.status, eff_lifecycle, asset_origin,
        body.purchase_date, body.warranty_expiry, body.department, body.notes,
        body.platform, eff_conn_method, body.username, _safe_encrypt(body.password),
        getattr(body, 'normal_username', '') or '', _safe_encrypt(getattr(body, 'normal_password', '') or ''),
        getattr(body, 'admin_username', '') or '', _safe_encrypt(getattr(body, 'admin_password', '') or ''),
        _safe_encrypt(getattr(body, 'enable_password', '') or ''), getattr(body, 'auth_model', '') or 'single',
        _safe_encrypt_snmp_community(body.snmp_community), body.snmp_port,
        body.snmp_credential_id or '', eff_mgmt_port,
        body.winrm_enabled, body.winrm_port, body.winrm_auth_mode, body.winrm_tls_mode,
        body.winrm_cert_fingerprint, normalize_ssh_algorithm_profile(body.ssh_algorithm_profile),
        body.device_category, getattr(body, 'function', '') or '', getattr(body, 'zone', 'Unknown') or 'Unknown', body.power_watts,
        gov_mode, (body.takeover_exempt_reason or '').strip() if legacy_prod else '',
        now if legacy_prod else None, is_managed,
        body.credential_id or '', body.admin_credential_id or '', now, now,
    )

def _build_enrichment_item(device_id: str, body, **extra) -> dict:
    return {
        'device_id': device_id, 'asset_tag': body.asset_tag or '', 'hostname': body.hostname or '',
        'ip': body.management_ip or '', **{f: getattr(body, f, None) for f in _RACK_ENRICHMENT_FIELDS}, **extra,
    }

@router.post('/assets')
def create_asset(body: AssetCreate, background_tasks: BackgroundTasks = None, _user=require_role("Operator")):
    has_monitoring, has_pam, has_dcim, is_ledger_only = _asset_license_flags()
    _reject_disallowed_dcim_fields(body, has_dcim=has_dcim)
    _reject_disallowed_pilot_fields(body, is_ledger_only=is_ledger_only)
    if not is_ledger_only and body.web_profiles:
        _require_asset_protocol('web', required_module='pam', message='当前许可证未启用 pam 模块，不支持配置 Web 访问凭据。')
    with closing(get_db_connection()) as conn:
        if not is_ledger_only:
            _pre_resolve_credential(conn, body)
        requested_tag_ids = _resolve_asset_tag_ids(conn, body)
        try:
            body.site_id = resolve_canonical_site_id(conn, body.site_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
        asset_id = f"asset-{uuid.uuid4().hex[:12]}"
        snmp_profile_type = '' if is_ledger_only else _resolve_snmp_credential_binding(conn, body)
        declared_identity = {k: str(getattr(body, k) or '').strip() for k in ('vendor', 'platform', 'model')}
        now = _utc_now()
        asset_origin = body.asset_origin if body.asset_origin in ('new', 'legacy') else 'new'
        body.platform = _normalize_asset_platform(body.vendor, body.platform, body.asset_type)
        is_dumb = body.asset_type == 'dumb_device'
        legacy_prod = (not is_dumb) and (not is_ledger_only) and asset_origin == 'legacy' and body.lifecycle_status == 'production'
        if legacy_prod:
            _validate_legacy_prod(body)
        duplicates = _find_asset_identity_duplicates(conn, body.model_dump())
        if duplicates:
            raise HTTPException(status_code=409, detail=_identity_duplicate_detail(duplicates))
        insert_params = _asset_insert_params(asset_id, body, now, asset_origin, legacy_prod, is_ledger_only=is_ledger_only)
        eff_lifecycle = insert_params[24]
        conn.execute(_ASSET_INSERT_SQL, insert_params)
        device_id = None
        if body.asset_type in ('network_device', 'server'):
            device_id = _create_linked_device(conn, asset_id, body, _user, has_monitoring=has_monitoring, is_ledger_only=is_ledger_only, lifecycle_status=eff_lifecycle)
            _sync_asset_tags(conn, asset_id, requested_tag_ids)
            if legacy_prod:
                _mark_legacy_prod_device(conn, device_id=device_id)
            logger.info('Auto-created device %s for asset %s (%s)', device_id, asset_id, body.asset_type)
        rack_synced = False
        if has_dcim:
            try:
                rack_synced = bool(_sync_rack_device_from_asset(conn, asset_id, body, _user))
            except ValueError as e:
                conn.rollback()
                raise HTTPException(status_code=400, detail=str(e))
        if not is_ledger_only:
            _replace_web_profiles(conn, asset_id, body.web_profiles)
        created_row = conn.execute('SELECT * FROM physical_assets WHERE id = ?', (asset_id,)).fetchone()
        _audit_asset_event(
            conn, event_type='asset.create', summary='Physical asset created', user=_user,
            asset_id=asset_id, target_name=body.hostname or body.asset_tag, after=created_row,
            details={'asset_type': body.asset_type, 'source': 'api'},
        )
        conn.commit()
        if rack_synced:
            invalidate_read_cache('rack_page')
        import_job_batch_id = None
        should_enrich = has_monitoring and body.asset_type == 'network_device' and bool(device_id)
        if should_enrich:
            enrichment_item = _build_enrichment_item(
                device_id, body, snmp_configured=bool(snmp_profile_type or body.snmp_community),
                declared_vendor=declared_identity['vendor'], declared_platform=declared_identity['platform'],
                declared_model=declared_identity['model'],
            )
            if background_tasks is not None:
                import_job_batch_id = _create_import_job(_user, prefix='asset-create', total=1)
                background_tasks.add_task(_finish_manual_network_asset_enrichment, enrichment_item, _user, import_job_batch_id)
            else:
                _finish_manual_network_asset_enrichment(enrichment_item, _user)
        elif has_monitoring:
            _trigger_asset_monitoring_sync()
        return {
            'id': asset_id, 'device_id': device_id, 'legacy_exempt': legacy_prod,
            'enrichment_pending': bool(should_enrich and background_tasks is not None),
            **_import_job_response_fields(import_job_batch_id),
        }
# ── Update ───────────────────────────────────────────────────────────
_IMMUTABLE_LABELS = {
    'asset_type': '资产类型', 'asset_tag': '资产编号', 'serial_number': '序列号', 'vendor': '厂商',
    'model': '型号', 'hostname': '主机名', 'management_ip': '管理 IP', 'u_height': '设备高度',
}
_UPDATABLE_ASSET_FIELDS = (
    'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
    'site_id', 'rack', 'rack_id', 'rack_unit', 'u_height', 'planned_start_u', 'management_ip', 'business_ip', 'mac_address', 'physical_location', 'device_role',
    'vlan', 'uplink_switch', 'uplink_port', 'status', 'lifecycle_status', 'asset_origin',
    'purchase_date', 'warranty_expiry', 'department', 'notes', 'platform', 'connection_method',
    'username', 'password', 'normal_username', 'normal_password', 'admin_username', 'admin_password',
    'enable_password', 'auth_model', 'snmp_community', 'snmp_port', 'management_port', 'device_category',
    'function', 'zone', 'power_watts', 'credential_id', 'admin_credential_id', 'snmp_credential_id',
    'ssh_algorithm_profile', 'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
)
_PLACEMENT_FIELDS = _RACK_ENRICHMENT_FIELDS[:9]

@router.put('/assets/{asset_id}')
def update_asset(asset_id: str, body: AssetUpdate, run_bg_rotate: bool = True, _user=require_role("Operator")):
    has_monitoring, has_pam, has_dcim, is_ledger_only = _asset_license_flags()
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            """SELECT pa.*, s.tenant_id AS site_tenant_id, COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled
               FROM physical_assets pa LEFT JOIN devices d ON d.asset_id = pa.id LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.id = ?""",
            (asset_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Asset not found')
        _enforce_asset_row_scope(_user, row, 'update')
        _reject_disallowed_dcim_fields(body, has_dcim=has_dcim, existing_row=row)
        _reject_disallowed_pilot_fields(body, is_ledger_only=is_ledger_only, existing_row=row)
        if not is_ledger_only and body.web_profiles:
            _require_asset_protocol('web', required_module='pam', message='当前许可证未启用 pam 模块，不支持配置 Web 访问凭据。')
        prod = str(row['lifecycle_status'] or '').strip().lower() == 'production'
        req_ip = getattr(body, 'management_ip', None)
        eff_method_for_ip = str(getattr(body, 'connection_method', None) or row['connection_method'] or '').strip().lower()
        allow_empty_ip_prod = is_ledger_only or (row['asset_type'] == 'dumb_device' and eff_method_for_ip == 'none')
        if prod and req_ip is not None:
            if not str(req_ip).strip() and not allow_empty_ip_prod:
                raise HTTPException(status_code=422, detail='已投产设备的管理 IP 不能为空。')
            if str(req_ip).strip() and _asset_identity_key(req_ip) != _asset_identity_key(row['management_ip']):
                dup_ips = _find_asset_identity_duplicates(conn, {'management_ip': req_ip}, exclude_asset_id=asset_id, fields=('management_ip',))
                if dup_ips:
                    raise HTTPException(status_code=409, detail=_identity_duplicate_detail(dup_ips))
        immutable_changes = []
        for field in _ASSET_IMMUTABLE_AFTER_CREATE_FIELDS:
            req = getattr(body, field, None)
            if req is None or (prod and field in {'model', 'management_ip'}):
                continue
            stored = row[field]
            unchanged = (_asset_identity_key(req) == _asset_identity_key(stored)) if field in _ASSET_IDENTITY_FIELDS else (str(req or '').strip() == str(stored or '').strip())
            if unchanged:
                setattr(body, field, stored)
            else:
                immutable_changes.append(field)
        if immutable_changes:
            raise HTTPException(status_code=422, detail=f"资产创建后以下档案字段不可编辑：{'、'.join(_IMMUTABLE_LABELS[f] for f in immutable_changes)}。如需更正，请联系管理员执行档案更正。")
        if not is_ledger_only:
            snmp_supplied = getattr(body, 'snmp_credential_name', None) is not None or getattr(body, 'snmp_credential_id', None) is not None
            req_snmp = str(getattr(body, 'snmp_credential_id', None) or getattr(body, 'snmp_credential_name', None) or '').strip()
            if snmp_supplied and req_snmp != str(row['snmp_credential_id'] or '').strip():
                _resolve_snmp_credential_binding(conn, body)
            elif snmp_supplied and not req_snmp:
                body.snmp_credential_id = ''
            elif not getattr(body, 'snmp_community', None) and getattr(body, 'community', None):
                body.snmp_community = str(body.community or '').strip()
        requested_tag_ids = _resolve_asset_tag_ids(conn, body)
        if body.site_id is not None:
            if str(body.site_id or '').strip() == str(row['site_id'] or '').strip():
                body.site_id = row['site_id']
            else:
                try:
                    body.site_id = resolve_canonical_site_id(conn, body.site_id)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc))
                if str(body.site_id or '').strip() != str(row['site_id'] or '').strip():
                    _assert_no_protected_asset_references(conn, asset_id, has_dcim=has_dcim, operation='site_move')
                _enforce_asset_site_scope(conn, _user, body.site_id, 'update')
        if not is_ledger_only and _asset_credential_input_changed(row, body):
            _pre_resolve_credential(conn, body)
        eff_vendor = body.vendor if body.vendor is not None else row['vendor']
        eff_type = body.asset_type if body.asset_type is not None else row['asset_type']
        eff_plat = body.platform if body.platform is not None else row['platform']
        norm_plat = _normalize_asset_platform(eff_vendor, eff_plat, eff_type)
        if norm_plat != eff_plat or body.platform is not None or body.vendor is not None:
            body.platform = norm_plat
        old_life = row['lifecycle_status'] if 'lifecycle_status' in row.keys() else 'staging'
        new_life = body.lifecycle_status if body.lifecycle_status is not None else old_life
        to_prod = new_life == 'production' and old_life != 'production'
        if is_ledger_only and body.production_mode == 'legacy_exempt':
            raise HTTPException(status_code=422, detail={'code': 'LEGACY_EXEMPT_NOT_APPLICABLE', 'message': '当前纯资产台账模式无需也不支持免上收投产标记。'})
        legacy_exempt = has_pam and to_prod and body.production_mode == 'legacy_exempt'
        if legacy_exempt and (row['asset_origin'] or 'new') != 'legacy':
            raise HTTPException(status_code=422, detail='只有标记为存量设备的资产才能使用免上收投产。')
        if to_prod and has_pam and row['asset_type'] in ('network_device', 'server'):
            drow = conn.execute(
                'SELECT id, onboarding_status, username, password, ip_address, normal_username, normal_password, '
                'admin_username, admin_password, auth_model, credential_source, credential_id, vault_path FROM devices WHERE asset_id = ?',
                (asset_id,),
            ).fetchone()
            if not drow:
                raise HTTPException(status_code=422, detail='投产前请先完成设备关联与口令上收准备，当前资产缺少关联设备记录。')
            drow = dict(drow)
            ob = drow['onboarding_status'] or 'pending_credentials'
            if ob not in ('verified', 'active'):
                hint = {'pending_credentials': '待设置凭据', 'credentials_set': '待验证连通性'}.get(ob, ob)
                raise HTTPException(status_code=422, detail=f'投产前请先完成口令上手流程（当前状态: {hint}）。请在设备详情中完成凭据设置与连通性验证。')
            from services.vault_service import resolve_device_credentials
            creds = resolve_device_credentials(drow)
            auth_model = getattr(body, 'auth_model', None) or drow.get('auth_model', 'single')
            missing = []
            if not (getattr(body, 'management_ip', None) or drow.get('ip_address', '') or '').strip():
                missing.append('管理IP')
            if legacy_exempt:
                if len((body.takeover_exempt_reason or '').strip()) < 5:
                    raise HTTPException(status_code=422, detail='存量设备免上收投产必须填写至少 5 个字符的豁免原因。')
                roles = [('normal_', '普通')]
            else:
                roles = [('normal_', '普通'), ('admin_', '特权')] if auth_model == 'dual' else [('', '')]
            for prefix, role in roles:
                for f, lbl in (('username', '用户名'), ('password', '密码')):
                    val = getattr(body, prefix + f, None) or creds.get(prefix + f) or (creds.get(f) if prefix else None)
                    if not (val or '').strip():
                        missing.append(role + lbl)
            if missing:
                raise HTTPException(status_code=422, detail=f'投产前请先配置设备凭据（缺少: {", ".join(missing)}）')
        updates, params, changed_fields = [], [], set()
        row_keys = set(row.keys())
        fields_set = set(getattr(body, 'model_fields_set', set()) or set())
        defer_prod_lifecycle = has_pam and to_prod and row['asset_type'] in ('network_device', 'server')
        for field in _UPDATABLE_ASSET_FIELDS:
            val = getattr(body, field, None)
            if field == 'lifecycle_status' and defer_prod_lifecycle:
                continue
            if field == 'rack_id' and val is not None:
                val = str(val).strip() or None
            if val is None:
                if field in _NULLABLE_UPDATE_FIELDS and field in fields_set and field in row_keys and row[field] is not None:
                    updates.append(f'{field} = ?')
                    params.append(None)
                    changed_fields.add(field)
                continue
            if field == 'snmp_credential_id':
                val = str(val or '').strip()
            if field in ('password', 'normal_password', 'admin_password', 'enable_password', 'snmp_community'):
                if val != '':
                    updates.append(f'{field} = ?')
                    params.append(_safe_encrypt(val))
                    changed_fields.add(field)
            else:
                if field in row_keys and val == row[field]:
                    continue
                updates.append(f'{field} = ?')
                params.append(val)
                changed_fields.add(field)
        merged_for_rack = {**dict(row), **body.model_dump(exclude_unset=True)}
        site_changed = 'site_id' in changed_fields
        rack_site_resync = site_changed and 'rack' in fields_set and 'rack_id' not in fields_set
        if 'rack' in fields_set and 'rack_id' not in fields_set:
            if str(body.rack or '').strip() != str(row['rack'] or '').strip() or site_changed:
                merged_for_rack['rack_id'] = None
                if not str(body.rack or '').strip() and 'rack_id' in row_keys and row['rack_id'] is not None and 'rack_id' not in changed_fields:
                    updates.append('rack_id = ?')
                    params.append(None)
                    changed_fields.add('rack_id')
        elif 'rack_id' in fields_set and 'rack' not in fields_set:
            if str(body.rack_id or '').strip() == '' and 'rack_id' in row_keys and row['rack_id'] is not None:
                merged_for_rack['rack'] = ''
                if 'rack' in row_keys and str(row['rack'] or '').strip() and 'rack' not in changed_fields:
                    updates.append('rack = ?')
                    params.append('')
                    changed_fields.add('rack')
        if 'serial_number' in changed_fields:
            updates.append('serial_number_source = ?')
            params.append('operator' if str(body.serial_number or '').strip() else '')
            changed_fields.add('serial_number_source')
        if has_monitoring and body.snmp_collection_enabled is not None and bool(body.snmp_collection_enabled) != (bool(row['snmp_collection_enabled']) if 'snmp_collection_enabled' in row_keys else True):
            changed_fields.add('snmp_collection_enabled')
        if has_monitoring and body.snmp_optical_power_mode is not None:
            from services.collection_plan_service import parse_collection_policy
            linked = conn.execute('SELECT id, collection_policy_json FROM devices WHERE asset_id = ? FOR UPDATE', (asset_id,)).fetchone()
            if not linked:
                raise HTTPException(status_code=409, detail='资产尚未关联采集设备')
            policy = parse_collection_policy(linked['collection_policy_json'])
            prev_pol = dict(policy)
            if body.snmp_optical_power_mode == 'auto':
                policy.pop('snmp_optical_power', None)
            else:
                policy['snmp_optical_power'] = body.snmp_optical_power_mode == 'on'
            if policy != prev_pol:
                conn.execute('UPDATE devices SET collection_policy_json = ? WHERE id = ?', (json.dumps(policy, ensure_ascii=False), linked['id']))
                changed_fields.add('snmp_optical_power_mode')
        def _geometry_changed(field: str) -> bool:
            if field not in fields_set:
                return False
            incoming = getattr(body, field, None)
            stored = row[field] if field in row_keys else None
            if field == 'planned_start_u':
                def _int_or_none(v):
                    try: return None if v in (None, '', 'null') else int(v)
                    except (ValueError, TypeError): return None
                return _int_or_none(incoming) != _int_or_none(stored)
            return str(incoming or '').strip() != str(stored or '').strip()
        changed_geometry = {f for f in _SINGLE_GEOMETRY_FIELDS if _geometry_changed(f)}
        changed_placement = {f for f in _PLACEMENT_FIELDS if f in fields_set and (f not in row_keys or getattr(body, f) != row[f])}
        should_sync_rack = has_dcim and (bool(changed_fields & _ASSET_RACK_SYNC_FIELDS) or bool(changed_placement) or rack_site_resync)
        should_sync_device = bool(changed_fields & _ASSET_DEVICE_SYNC_FIELDS)
        should_sync_mon = has_monitoring and bool(changed_fields & _ASSET_MONITORING_SYNC_FIELDS)
        exempt_at = _utc_now() if legacy_exempt else None
        if updates:
            updates.append('version = COALESCE(version, 1) + 1')
            updates.append('updated_at = ?')
            params.extend([exempt_at if legacy_exempt else _utc_now(), asset_id])
            conn.execute(f"UPDATE physical_assets SET {', '.join(updates)} WHERE id = ?", tuple(params))
        rack_synced = False
        if should_sync_rack:
            try:
                rack_synced = bool(_sync_rack_device_from_asset(
                    conn, asset_id, merged_for_rack, _user, sync_device_type=False,
                    explicit_fields=fields_set, changed_geometry_fields=changed_geometry,
                ))
            except ValueError as exc:
                conn.rollback()
                raise HTTPException(status_code=400, detail=str(exc))
        if should_sync_device and (row['asset_type'] if legacy_exempt else eff_type) in ('network_device', 'server'):
            _sync_device_from_asset(conn, asset_id, body, changed_fields)
            if 'lifecycle_status' in changed_fields and (not to_prod or not has_pam):
                conn.execute('UPDATE devices SET lifecycle_status = ? WHERE asset_id = ?', (body.lifecycle_status, asset_id))
        rotation_pending = False
        if legacy_exempt:
            conn.execute(
                "UPDATE physical_assets SET lifecycle_status = 'production', is_managed = 0, credential_governance_mode = 'legacy_exempt', "
                "takeover_exempt_reason = ?, takeover_exempt_at = ?, takeover_error = '', updated_at = ? WHERE id = ?",
                ((body.takeover_exempt_reason or '').strip(), exempt_at, exempt_at, asset_id),
            )
            _mark_legacy_prod_device(conn, asset_id=asset_id)
        elif to_prod and has_pam:
            conn.commit()
            drow = conn.execute('SELECT id FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
            if drow:
                did = drow['id'] if isinstance(drow, dict) else drow[0]
                conn.execute("UPDATE devices SET rotation_status = 'rotating' WHERE id = ?", (did,))
                conn.commit()
                if run_bg_rotate:
                    threading.Thread(target=_rotate_asset_to_production, args=(did, asset_id, old_life), daemon=True).start()
                rotation_pending = True
        if not legacy_exempt and requested_tag_ids is not None and eff_type in ('network_device', 'server'):
            _sync_asset_tags(conn, asset_id, requested_tag_ids)
        if not is_ledger_only and body.web_profiles is not None:
            _replace_web_profiles(conn, asset_id, body.web_profiles)
        if legacy_exempt:
            _sync_asset_tags(conn, asset_id, requested_tag_ids)
        updated_row = conn.execute('SELECT * FROM physical_assets WHERE id = ?', (asset_id,)).fetchone()
        _audit_asset_event(
            conn, event_type='asset.update', summary='Physical asset updated', user=_user,
            asset_id=asset_id, target_name=updated_row['hostname'] if updated_row else asset_id,
            before=row, after=updated_row,
            details={
                'source': 'api',
                **({'legacy_exempt': True} if legacy_exempt else {'production_transition': to_prod}),
                **({'snmp_collection_enabled': bool(body.snmp_collection_enabled)} if 'snmp_collection_enabled' in changed_fields else {}),
            },
        )
        conn.commit()
        if rack_synced:
            invalidate_read_cache('rack_page')
        if should_sync_mon:
            _trigger_asset_monitoring_sync()
        return {
            'ok': True, 'password_rotated': False, 'rotation_pending': rotation_pending,
            'rotation_detail': None, 'lifecycle_reverted': False,
            **({'legacy_exempt': True} if legacy_exempt else {}),
        }
# ── Delete ───────────────────────────────────────────────────────────

def _delete_asset_in_connection(conn, asset_id: str, user) -> str | None:
    _has_mon, _has_pam, has_dcim, _ledger = _asset_license_flags()
    row = _load_scoped_asset(conn, asset_id, user, 'delete')
    _assert_no_protected_asset_references(conn, asset_id, has_dcim=has_dcim, operation='delete')
    deleted_device_id = _delete_linked_device(conn, asset_id)
    now_iso = _utc_now()
    conn.execute("UPDATE pam_sessions SET archived = 1, updated_at = ? WHERE asset_id = ?", (now_iso, asset_id))
    conn.execute("UPDATE pam_access_requests SET updated_at = ? WHERE asset_id = ?", (now_iso, asset_id))
    conn.execute('DELETE FROM pam_session_tokens WHERE asset_id = ?', (asset_id,))
    _cleanup_telemetry_fk_references(conn, asset_id=asset_id)
    conn.execute('DELETE FROM physical_assets WHERE id = ?', (asset_id,))
    _audit_asset_event(conn, event_type='asset.delete', summary='Physical asset deleted', user=user, asset_id=asset_id, target_name=asset_id, before=row, details={'source': 'api'})
    return deleted_device_id

def _trigger_asset_monitoring_sync() -> None:
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_monitoring:
        return
    try:
        from services.collector_sync_service import trigger_async_monitoring_sync
        trigger_async_monitoring_sync()
    except Exception:
        pass
_ENROLLMENT_SUCCESS_STATUSES = {'added_and_bound', 'profile_updated_and_bound', 'found_after_retry_and_bound', 'profile_updated_after_retry_and_bound'}
_IMPORT_ENROLLMENT_OK_STATUSES = frozenset(_ENROLLMENT_SUCCESS_STATUSES | {'local_snmp'})

def _create_import_job(user, batch_id: str | None = None, *, prefix: str = 'asset-import', total: int = 0) -> str | None:
    try:
        from services import asset_import_job_service
        job_id = batch_id or asset_import_job_service.new_batch_id(prefix)
        tenant_id = tenant_id_for_write(user=user if isinstance(user, dict) else None)
        created_by = str(user.get('username') or user.get('id') or '') if isinstance(user, dict) else ''
        if asset_import_job_service.create_job(job_id, tenant_id=tenant_id, created_by=created_by or None, total=total):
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
        return status == 'serial_sync_only' and (output.get('serial_sync') or {}).get('status') not in {'failed', 'error'}
    return (status == 'identified' and (output.get('rack_sync') or {}).get('status') != 'failed'
            and (output.get('hostname_sync') or {}).get('status') == 'synced'
            and bool(output.get('synced_model') or output.get('detected_model')))


def _import_sync_detail(item, result):
    host = result.get('hostname_sync') or {}
    status = result.get('status') or 'identification_failed'
    model = result.get('synced_model') or result.get('detected_model')
    return {
        'row': item.get('row'), 'status': status,
        'rack_status': (result.get('rack_sync') or {}).get('status') or 'skipped',
        'hostname_status': host.get('status') or 'failed',
        'hostname': host.get('hostname') if host.get('status') == 'synced' else '',
        'model_status': ('kept' if result.get('model_source') in {'existing', 'operator'} else 'synced')
                        if status == 'identified' and model else 'unresolved',
        'model': model if status == 'identified' else '',
    }


def _finish_manual_network_asset_enrichment(item: dict, actor, job_batch_id: str | None = None) -> None:
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_monitoring:
        return
    import asyncio
    progress, outcome = None, {'created': 1}
    if job_batch_id:
        try:
            from services.asset_import_job_service import ImportJobProgress
            progress = ImportJobProgress(job_batch_id)
            progress.expect(item.get('device_id'), 'enrollment')
            progress.expect(item.get('device_id'), 'identification')
            progress.start()
        except Exception:
            logger.warning('Asset import job %s could not start', job_batch_id, exc_info=True)
            progress = None
    def _record(stage: str, ok: bool) -> None:
        _record_job_stage(progress, item.get('device_id'), stage, ok)
    async def _enrich_device() -> None:
        try:
            from services.librenms_enrollment_service import enroll_imported_network_device
            result = await enroll_imported_network_device(item['device_id'], actor=actor)
            enr_status = str(result.get('status') or 'api_failed')
        except Exception as exc:
            logger.warning('Manual asset LibreNMS enrollment failed for device %s (%s)', item['device_id'], type(exc).__name__)
            enr_status, result = 'api_failed', {'message': f'LibreNMS 纳管异常（{type(exc).__name__}）'}
        enr_ok = enr_status in _IMPORT_ENROLLMENT_OK_STATUSES
        outcome['librenms_enrollment'] = {
            'total': 1, 'succeeded': int(enr_ok and enr_status != 'local_snmp'),
            'local_snmp': int(enr_status == 'local_snmp'), 'failed': int(not enr_ok),
            'failed_items': [] if enr_ok else [{**{k: item.get(k) for k in ('device_id', 'hostname', 'ip')}, 'status': enr_status, 'message': str((result or {}).get('message') or '')}],
        }
        _record('enrollment', enr_ok)
        try:
            from services.snmp_import_identification_service import identify_imported_device
            result = await identify_imported_device(item, asyncio.Semaphore(1), user=actor if isinstance(actor, dict) else None, auto_bind_platform=True)
            if isinstance(result, dict) and result.get('status') == 'identified':
                result['rack_sync'] = _sync_enriched_asset_rack_device(item, actor)
        except Exception as exc:
            logger.warning('Manual asset SNMP identification failed for device %s (%s)', item['device_id'], type(exc).__name__)
            result = {'status': 'identification_failed', 'message': 'SNMP 身份识别失败，资产已保存'}
        if not isinstance(result, dict):
            result = {'status': 'identification_failed', 'message': 'SNMP 身份识别未返回结果'}
        id_ok = _import_identity_result_ok(item, result)
        hres = result.get('hostname_sync')
        if isinstance(hres, dict):
            h_ok = hres.get('status') == 'synced'
            outcome['hostname_sync'] = {
                'total': 1, 'succeeded': int(h_ok), 'failed': int(not h_ok),
                'failed_items': [] if h_ok else [{**{k: item.get(k) for k in ('device_id', 'ip')}, 'error': hres.get('error') or ''}],
            }
        outcome['snmp_identification'] = {
            'total': 1, 'identified': int(id_ok), 'unresolved': int(not id_ok),
            'items': [{**{k: item.get(k) for k in ('device_id', 'hostname', 'ip')}, **{k: v for k, v in result.items() if k not in {'hostname_sync', 'rack_sync'}}}],
        }
        _record('identification', id_ok)
    try:
        asyncio.run(_enrich_device())
    except Exception as exc:
        logger.warning('Manual asset post-commit enrichment failed for device %s (%s)', item.get('device_id') or '', type(exc).__name__)
        _fail_import_job(progress, job_batch_id, exc); progress = None
    finally:
        _trigger_asset_monitoring_sync()
    _finish_import_job(progress, job_batch_id, outcome)

@router.post('/assets/batch-delete')
def batch_delete_assets(body: BatchAssetDeleteRequest, _user=require_role("Administrator")):
    _has_mon, _has_pam, has_dcim, _ledger = _asset_license_flags()
    conn = get_db_connection()
    deleted_ids, deleted_device_ids, failed_items = [], [], []
    try:
        protected_errors: dict[str, HTTPException] = {}
        unique_ids = list(dict.fromkeys(body.asset_ids))
        if unique_ids:
            ph = ','.join('?' for _ in unique_ids)
            scoped_ids: list[str] = []
            for sr in conn.execute(
                f'SELECT pa.id, pa.site_id, s.tenant_id AS site_tenant_id '
                f'FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id '
                f'WHERE pa.id IN ({ph})',
                unique_ids,
            ).fetchall():
                try:
                    _enforce_asset_row_scope(_user, sr, 'delete')
                    scoped_ids.append(str(sr['id']))
                except HTTPException:
                    continue
            if scoped_ids:
                protected_errors = _batch_protected_asset_reference_errors(conn, scoped_ids, has_dcim=has_dcim, operation='delete')
        for index, asset_id in enumerate(body.asset_ids, start=1):
            prefail = protected_errors.get(asset_id)
            if prefail is not None:
                msg = prefail.detail.get('message') if isinstance(prefail.detail, dict) else prefail.detail
                err_code = prefail.detail.get('code') if isinstance(prefail.detail, dict) else None
                entry = {'asset_id': asset_id, 'message': str(msg or '删除失败')}
                if err_code:
                    entry['code'] = str(err_code)
                failed_items.append(entry)
                continue
            sp = f'asset_batch_delete_{index}'
            conn.execute(f'SAVEPOINT {sp}')
            try:
                did = _delete_asset_in_connection(conn, asset_id, _user)
                conn.execute(f'RELEASE SAVEPOINT {sp}')
                deleted_ids.append(asset_id)
                if did:
                    deleted_device_ids.append(did)
            except Exception as exc:
                conn.execute(f'ROLLBACK TO SAVEPOINT {sp}')
                conn.execute(f'RELEASE SAVEPOINT {sp}')
                if isinstance(exc, HTTPException):
                    msg = exc.detail.get('message') if isinstance(exc.detail, dict) else exc.detail
                    err_code = exc.detail.get('code') if isinstance(exc.detail, dict) else None
                else:
                    logger.exception('Asset batch delete failed for asset %s', asset_id)
                    msg = str(exc) if isinstance(exc, ValueError) else '删除失败，请稍后重试'
                    err_code = None
                entry = {'asset_id': asset_id, 'message': str(msg or '删除失败')}
                if err_code:
                    entry['code'] = str(err_code)
                failed_items.append(entry)
        conn.commit()
        _invalidate_deleted_device_snmp_result_cache(deleted_device_ids)
        if deleted_ids:
            _trigger_asset_monitoring_sync()
        return {'ok': True, 'deleted': len(deleted_ids), 'deleted_ids': deleted_ids, 'failed': len(failed_items), 'failed_items': failed_items}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _snmp_sync_skip_item(asset_id: str, status: str, message: str, *, device_id: str = '', hostname: str = '', management_ip: str = '', host_err: str | None = None) -> dict:
    return {
        'asset_id': asset_id, 'device_id': device_id, 'hostname': hostname, 'management_ip': management_ip,
        'status': status, 'message': message,
        'hostname_sync': {'status': status, 'hostname': '', 'error': host_err or message},
        'detected_model': '', 'synced_model': '', 'model_source': '',
        'rack_sync': {'status': 'skipped', 'message': '未执行机柜同步'},
    }

@router.post('/assets/batch-snmp-sync')
def batch_snmp_sync_assets(body: BatchAssetSnmpSyncRequest, _user=require_role("Operator")):
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_monitoring:
        _raise_module_disabled('monitoring', message='当前许可证未启用 monitoring 模块，不支持 SNMP 同步。')
    asset_ids = list(dict.fromkeys(str(aid).strip() for aid in body.asset_ids if str(aid).strip()))
    if not asset_ids:
        raise HTTPException(status_code=422, detail='请选择至少一台设备')
    targets, results = [], []
    with closing(get_db_connection()) as conn:
        for asset_id in asset_ids:
            row = conn.execute(
                """SELECT pa.*, s.tenant_id AS site_tenant_id, d.id AS linked_device_id, d.hostname AS device_hostname,
                          d.ip_address AS device_ip, d.vendor AS device_vendor, d.model AS device_model,
                          d.platform AS device_platform, d.snmp_credential_id AS device_snmp_credential_id,
                          d.snmp_community AS device_snmp_community
                     FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id LEFT JOIN devices d ON d.asset_id = pa.id WHERE pa.id = ?""",
                (asset_id,),
            ).fetchone()
            if not row:
                results.append(_snmp_sync_skip_item(asset_id, 'failed', '资产不存在或已删除'))
                continue
            asset = dict(row)
            _enforce_asset_row_scope(_user, asset, 'update')
            did = str(asset.get('linked_device_id') or '').strip()
            host = str(asset.get('hostname') or asset.get('device_hostname') or '').strip()
            ip = str(asset.get('management_ip') or asset.get('device_ip') or '').strip()
            if asset.get('asset_type') != 'network_device':
                results.append(_snmp_sync_skip_item(asset_id, 'skipped', '仅支持同步网络设备', device_id=did, hostname=host, management_ip=ip))
                continue
            if not did:
                results.append(_snmp_sync_skip_item(asset_id, 'skipped', '资产尚未关联网络设备记录', hostname=host, management_ip=ip, host_err='设备记录不存在'))
                continue
            targets.append({
                'device_id': did, 'asset_id': asset_id, 'asset_tag': str(asset.get('asset_tag') or ''), 'hostname': host, 'ip': ip,
                'snmp_configured': bool(asset.get('snmp_credential_id') or asset.get('snmp_community') or asset.get('device_snmp_credential_id') or asset.get('device_snmp_community')),
                'declared_vendor': str(asset.get('vendor') or asset.get('device_vendor') or ''),
                'declared_platform': str(asset.get('platform') or asset.get('device_platform') or ''),
                'declared_model': str(asset.get('model') or asset.get('device_model') or ''), 'audit_before': asset,
                **{k: asset.get(k) for k in ('rack_id', 'rack_position', 'rack_mount_kind', 'rack_height_u', 'rack_placement_status', 'rack_placement_source', 'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'planned_start_u', 'u_height', 'device_role', 'power_watts')},
            })
    async_outputs: list[dict] = []
    if targets:
        from services.snmp_import_identification_service import identify_imported_device
        async def _identify_one(it, sem, msem):
            try:
                return await identify_imported_device(it, sem, msem, user=_user, auto_bind_platform=True)
            except Exception as exc:
                logger.warning('Manual asset SNMP identity sync failed for device %s (%s)', it['device_id'], type(exc).__name__)
                return {'device_id': it['device_id'], 'hostname': it.get('hostname') or '', 'ip': it.get('ip') or '', 'status': 'identification_failed', 'message': 'SNMP 同步暂时失败，请检查设备连通性和凭据后重试', 'hostname_sync': {'status': 'failed', 'hostname': '', 'error': 'SNMP 同步暂时失败'}}
        async_outputs = _run_import_stage(targets, _identify_one, limit=12, use_model_sem=True)
    results_by_asset: dict[str, dict] = {}
    for item, id_res in zip(targets, async_outputs):
        hsync = dict(id_res.get('hostname_sync') or {})
        id_st = str(id_res.get('status') or 'identification_failed')
        det_m, syn_m = str(id_res.get('detected_model') or '').strip(), str(id_res.get('synced_model') or '').strip()
        m_val, m_src = syn_m or det_m, str(id_res.get('model_source') or '')
        m_ref, h_syn = bool(m_val and m_src in {'entity_mib', 'vendor_mib'}), str(hsync.get('status') or '') == 'synced'
        rack_sync = _sync_enriched_asset_rack_device(item, _user) if id_st == 'identified' else {'status': 'skipped', 'message': '设备身份未识别，机柜型号未更新'}
        if id_st == 'collection_disabled':
            sync_st = 'skipped'
        elif id_st == 'identified' and h_syn and m_ref:
            sync_st = 'synced'
        elif h_syn or m_ref or id_st == 'identified':
            sync_st = 'partial'
        else:
            sync_st = 'failed'
        if sync_st == 'synced':
            msg = '主机名和型号已同步'
        elif sync_st == 'partial' and h_syn and not m_ref:
            msg = '主机名已同步，本次未获取到新型号，当前型号已保留' if m_val else '主机名已同步，但未获取到型号；可检查设备 SNMP 型号表后重试'
        elif sync_st == 'partial' and m_val and not h_syn:
            herr = str(hsync.get('error') or '').strip()
            msg = ('型号已同步' if m_ref else '本次未获取到新型号，当前型号已保留') + '，主机名未同步' + (f'：{herr}' if herr else '')
        else:
            msg = str(id_res.get('message') or 'SNMP 同步失败，请检查凭据和设备连通性后重试')
        ser = dict(id_res.get('serial_sync') or {})
        if ser.get('status') in {'synced', 'partial'} and ser.get('members_count'):
            msg += f"；已采集 {ser['members_count']} 个机箱 SN"
            if sync_st == 'failed':
                sync_st = 'partial'
        elif ser.get('status') in {'failed', 'conflict', 'partial', 'superseded'}:
            msg += '；' + str(ser.get('message') or '整机 SN 未完整同步')
            if sync_st == 'synced':
                sync_st = 'partial'
        results_by_asset[item['asset_id']] = {
            'asset_id': item['asset_id'], 'device_id': item['device_id'],
            'hostname': str(hsync.get('hostname') or id_res.get('hostname') or item['hostname']),
            'management_ip': str(id_res.get('ip') or item['ip']), 'status': sync_st, 'message': msg,
            'hostname_sync': hsync, 'detected_model': det_m, 'synced_model': syn_m, 'model_source': m_src,
            'rack_sync': rack_sync, 'serial_sync': ser,
        }
        with closing(get_db_connection()) as aconn:
            try:
                after = aconn.execute('SELECT * FROM physical_assets WHERE id = ?', (item['asset_id'],)).fetchone()
                before, after_row = item.get('audit_before') or {}, (dict(after) if after else {})
                changed = any(str(before.get(f) or '').strip() != str(after_row.get(f) or '').strip() for f in ('hostname', 'vendor', 'platform', 'model', 'serial_number'))
                if after_row and (changed or sync_st == 'failed' or ser.get('status') in {'synced', 'partial', 'conflict'}):
                    _audit_asset_event(
                        aconn, event_type='asset.snmp_identity_sync', summary='Manual SNMP identity synchronization',
                        user=_user, asset_id=item['asset_id'], target_name=item.get('asset_tag') or item.get('hostname') or item['asset_id'],
                        status='failed' if sync_st == 'failed' else 'success', before=before, after=after_row,
                        details={
                            'source': 'asset_management_manual_snmp_sync', 'sync_status': sync_st, 'identity_status': id_st,
                            'hostname_sync_status': str(hsync.get('status') or ''), 'model_source': m_src,
                            'rack_sync_status': str((rack_sync or {}).get('status') or ''),
                            'serial_sync_status': str(ser.get('status') or ''), 'chassis_members_count': int(ser.get('members_count') or 0),
                        },
                    )
                    aconn.commit()
            except Exception as exc:
                aconn.rollback()
                logger.warning('Manual asset SNMP audit write failed for asset %s (%s)', item['asset_id'], type(exc).__name__)
    all_by_asset = {str(i.get('asset_id') or ''): i for i in results}
    all_by_asset.update(results_by_asset)
    ordered = [all_by_asset[aid] for aid in asset_ids]
    return {
        'requested': len(asset_ids),
        'synced': sum(i['status'] == 'synced' for i in ordered), 'partial': sum(i['status'] == 'partial' for i in ordered),
        'failed': sum(i['status'] == 'failed' for i in ordered), 'skipped': sum(i['status'] == 'skipped' for i in ordered),
        'results': ordered,
    }

@router.delete('/assets/{asset_id}')
def delete_asset(asset_id: str, _user=require_role("Administrator")):
    with _db_tx() as conn:
        deleted_device_id = _delete_asset_in_connection(conn, asset_id, _user)
    _invalidate_deleted_device_snmp_result_cache([deleted_device_id] if deleted_device_id else [])
    _trigger_asset_monitoring_sync()
    return {'ok': True}

@router.get('/assets/{asset_id}/rotation-status')
def get_rotation_status(asset_id: str, _user=require_role("Viewer")):
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, _user, 'view')
        row = conn.execute('SELECT rotation_status, lifecycle_status, password_last_rotated, takeover_error FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()
        if not row:
            return {'rotation_status': 'none'}
        return {
            'rotation_status': row['rotation_status'] or '', 'lifecycle_status': row['lifecycle_status'] or 'staging',
            'password_last_rotated': row['password_last_rotated'] or '', 'takeover_error': row['takeover_error'] or '',
        }
# ── Import (batch) ───────────────────────────────────────────────────

def _friendly_import_site_value(value: object) -> str:
    """Return a user-facing site label without leaking internal fallback IDs."""
    raw = str(value or '').strip()
    if raw.casefold() in {'site-default', 'default_site', 'default site'}:
        return '系统默认站点'
    return raw or '（空）'
_SNMP_IMPORT_ERRORS = (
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
_ASSET_INSERT_COLUMNS = (
    'id', 'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
    'site_id', 'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
    'u_height', 'planned_start_u', 'management_ip', 'business_ip', 'mac_address', 'physical_location', 'device_role',
    'vlan', 'uplink_switch', 'uplink_port',
    'status', 'lifecycle_status', 'asset_origin', 'purchase_date', 'warranty_expiry', 'department', 'notes',
    'platform', 'connection_method', 'username', 'password',
    'normal_username', 'normal_password', 'admin_username', 'admin_password',
    'enable_password', 'auth_model',
    'snmp_community', 'snmp_port', 'snmp_credential_id', 'management_port',
    'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode', 'winrm_cert_fingerprint',
    'ssh_algorithm_profile', 'device_category', 'function', 'zone', 'power_watts',
    'credential_governance_mode', 'takeover_exempt_reason', 'takeover_exempt_at', 'is_managed',
    'credential_id', 'admin_credential_id', 'created_at', 'updated_at',
)
_ASSET_INSERT_SQL = f"INSERT INTO physical_assets ({', '.join(_ASSET_INSERT_COLUMNS)}) VALUES ({', '.join('?' for _ in _ASSET_INSERT_COLUMNS)})"

def _asset_import_site_error(body: AssetCreate, row_number: int, requested_site: object, *, reason: str) -> dict:
    asset_label = str(body.hostname or body.asset_tag or '').strip() or f'第 {row_number} 条资产'
    site_label = _friendly_import_site_value(requested_site)
    if reason == 'reserved_system_site':
        message = f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”是系统保留站点，不能作为业务资产归属。请在 CMDB 站点管理中选择实际业务站点；如果资产暂时没有站点，请清空“站点/数据中心”列。'
    elif reason == 'unknown_site':
        message = f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”未在 CMDB 站点中找到。请填写已存在的站点 ID、编码或名称；如果资产暂时没有站点，请清空“站点/数据中心”列。'
    else:
        message = f'第 {row_number} 条资产“{asset_label}”的站点“{site_label}”无效，请在 CMDB 站点管理中选择实际业务站点，或清空“站点/数据中心”列。'
    return {'code': 'ASSET_SITE_INVALID', 'reason': reason, 'row': row_number, 'field': 'site_id', 'asset_label': asset_label, 'site_label': site_label, 'message': message}

def _safe_import_error(exc: Exception) -> dict:
    detail = exc.detail if isinstance(exc, HTTPException) else None
    if isinstance(detail, dict):
        out = {'code': str(detail.get('code') or 'ASSET_IMPORT_ROW_FAILED'), 'message': str(detail.get('message') or '资产导入失败')}
        for k in ('reason', 'row', 'field', 'error_type', 'module', 'asset_label', 'site_label'):
            if detail.get(k) is not None:
                out[k] = detail[k]
        return out
    if isinstance(detail, str):
        for prefix, code, msg in _SNMP_IMPORT_ERRORS:
            if detail.startswith(prefix):
                return {'code': code, 'message': msg, 'field': 'snmp_credential_name'}
    if isinstance(exc, ValueError):
        return {'code': 'ASSET_IMPORT_VALIDATION_FAILED', 'message': str(exc)}
    logger.exception('Asset import row failed')
    return {'code': 'ASSET_IMPORT_ROW_FAILED', 'message': '资产导入行处理失败，请检查数据后重试。'}

def _telemetry_summary(results: list[dict]) -> dict:
    return {
        'total': len(results),
        'registered': sum(1 for r in results if r['status'] == 'registered'),
        'failed': sum(1 for r in results if r['status'] in {'failed', 'partial'}),
        'items': results,
    }

def _norm_ip_key(value: object) -> str:
    try:
        return ipaddress.ip_address(str(value or '').strip()).compressed.casefold()
    except ValueError:
        return ''

async def _sync_imported_hostname_one(item: dict, semaphore) -> dict:
    result = {**item, 'status': 'failed', 'error': ''}
    conn_r = get_db_connection()
    try:
        row = conn_r.execute('SELECT * FROM devices WHERE id = ?', (item['device_id'],)).fetchone()
        if not row:
            result['error'] = '设备记录不存在'
            return result
        device = dict(row)
    finally:
        conn_r.close()
    result['previous_hostname'] = str(device.get('hostname') or '')
    try:
        snmp = (resolve_collector_credentials(device)).get('snmp') or {}
        snmp_ip = str(snmp.get('server') or device.get('ip_address') or '').strip()
        community, port = str(snmp.get('community') or '').strip(), int(snmp.get('port') or 161)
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
                    snmp_ip, str(snmp.get('username') or ''), '1.3.6.1.2.1.1.5.0', port,
                    timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,
                    auth_password=str(snmp.get('auth_password') or ''), auth_protocol=str(snmp.get('auth_protocol') or ''),
                    priv_password=str(snmp.get('priv_password') or ''), priv_protocol=str(snmp.get('priv_protocol') or ''),
                    context_name=str(snmp.get('context_name') or ''), security_level=str(snmp.get('security_level') or ''),
                )
            else:
                if not community:
                    result['error'] = '未配置可用的 SNMP 凭据'
                    return result
                raw_sys_name = await _snmp_get(snmp_ip, community, '1.3.6.1.2.1.1.5.0', port, timeout=SNMP_COLLECTION_TIMEOUT_SECONDS)
        if not str(raw_sys_name or '').strip():
            result['error'] = '设备未返回 SNMP sysName.0'
            return result
    except Exception as exc:
        logger.warning('Asset import SNMP hostname read failed for device %s (%s)', item['device_id'], type(exc).__name__)
        result['error'] = f'SNMP 主机名读取失败（{type(exc).__name__}）'
        return result
    from services.hostname_sync_service import ( clean_system_hostname, schedule_monitoring_target_sync_if_hostname_changed, sync_device_hostname_metadata,)
    clean_name = clean_system_hostname(raw_sys_name)
    if not clean_name:
        result['error'] = '设备未返回有效的 SNMP sysName.0'
        return result
    conn_w = get_db_connection()
    try:
        sync_res = sync_device_hostname_metadata(conn_w, item['device_id'], raw_sys_name)
        if not sync_res:
            conn_w.rollback()
            result['error'] = '主机名无法写回 CMDB：设备记录不存在'
            return result
        conn_w.commit()
    except Exception as exc:
        conn_w.rollback()
        logger.warning('Asset import hostname write failed for device %s (%s)', item['device_id'], type(exc).__name__)
        result['error'] = 'SNMP 主机名无法写回 CMDB'
        return result
    finally:
        conn_w.close()
    schedule_monitoring_target_sync_if_hostname_changed(sync_res)
    result.update({'status': 'synced', 'hostname': clean_name, 'error': ''})
    return result

def _run_import_stage(items: list[dict], worker_coro, *, limit: int, use_model_sem: bool = False) -> list:
    import asyncio
    async def _run():
        sem = asyncio.Semaphore(min(limit, len(items)))
        if use_model_sem:
            msem = asyncio.Semaphore(_import_model_probe_concurrency())
            return await asyncio.gather(*(worker_coro(it, sem, msem) for it in items), return_exceptions=True)
        return await asyncio.gather(*(worker_coro(it, sem) for it in items), return_exceptions=True)
    return asyncio.run(_run())

def _apply_telemetry_imports(pending_items: list[dict], row_results: list[dict], user) -> list[dict]:
    results: list[dict] = []
    if pending_items:
        from schemas.telemetry import TelemetryDeviceConfigUpsert, TelemetrySubscriptionCreate
        from services import telemetry_config_service
        for pending in pending_items:
            did, pl = str(pending.get('device_id') or ''), pending.get('config') or {}
            t_status, t_code, t_saved, t_subs, pub_job = 'registered', '', False, 0, ''
            t_msg = '设备配置与停用订阅已登记；启用前会按设备型号复核协议档，设备侧协议仍需人工配置。'
            try:
                cur_cfg = telemetry_config_service.get_device_config(did, user)
                saved_cfg = telemetry_config_service.upsert_device_config(did, TelemetryDeviceConfigUpsert(
                    profile_id=pl.get('profile_id', ''), collector_id=pl.get('collector_id', ''),
                    credential_id=pl.get('credential_id'), tls_profile_id=pl.get('tls_profile_id'),
                    device_source_address=pl.get('device_source_address'), allowed_sources=pl.get('allowed_sources') or [],
                    enabled=bool(pl.get('enabled', False)), revision=int((cur_cfg or {}).get('revision') or pl.get('revision') or 1),
                ), user)
                t_saved = True; pub_job = str((saved_cfg.get('publish_job') or {}).get('job_id') or '')
                for sub in pl.get('subscriptions') or []:
                    telemetry_config_service.create_subscription(did, TelemetrySubscriptionCreate(
                        name=sub.get('name', ''), template_id=sub.get('template_id', ''),
                        template_version=int(sub.get('template_version') or 0),
                        interval_seconds=int(sub.get('interval_seconds') or 0), path_filters=sub.get('path_filters') or [],
                    ), user, reuse_identical=True)
                    t_subs += 1
            except Exception as exc:
                t_status, t_code = ('partial' if t_saved else 'failed'), str(getattr(exc, 'code', '') or 'TELEMETRY_IMPORT_FAILED')
                t_msg = str(getattr(exc, 'message', '') or ('设备Telemetry配置已保存，但部分订阅未登记；资产本身已保存。' if t_saved else 'Telemetry 配置登记失败；资产本身已保存。'))
                logger.warning('Telemetry import configuration failed for device %s (%s)', did, type(exc).__name__)
            if pub_job:
                try:
                    telemetry_config_service.process_publish_job(pub_job)
                except Exception as exc:
                    t_status, t_code = ('partial' if t_saved else 'failed'), str(getattr(exc, 'code', '') or 'TELEMETRY_PUBLISH_FAILED')
                    t_msg = str(getattr(exc, 'message', '') or 'Telemetry配置已保存，但发布接收器配置失败。')
                    logger.warning('Telemetry import publish failed for device %s (%s)', did, type(exc).__name__)
            entry = {'status': t_status, 'code': t_code, 'message': t_msg, 'subscriptions': t_subs}
            results.append({'device_id': did, 'row': pending.get('row'), 'asset_tag': pending.get('asset_tag') or '', **entry})
            for rr in row_results:
                if str(rr.get('device_id') or '') == did:
                    rr['telemetry_setup'] = dict(entry)
    known = {int(i.get('row') or 0) for i in results}
    for rr in row_results:
        rn, setup = int(rr.get('row') or 0), rr.get('telemetry_setup')
        if rn and rn not in known and isinstance(setup, dict):
            results.append({'device_id': str(rr.get('device_id') or ''), 'row': rn, 'asset_tag': str(rr.get('asset_tag') or ''), 'status': str(setup.get('status') or 'failed'), 'code': str(setup.get('code') or ''), 'message': str(setup.get('message') or ''), 'subscriptions': int(setup.get('subscriptions') or 0)})
    return results

@router.post('/assets/import')
def import_assets(items: list[AssetImportCreate], atomic: bool = False, detailed: bool = False, background_tasks: BackgroundTasks = None, _user=require_role("Operator")):
    has_monitoring, has_pam, has_dcim, is_ledger_only = _asset_license_flags()
    if atomic and any(item.telemetry_config is not None for item in items) and not is_ledger_only:
        raise HTTPException(status_code=422, detail={ 'code': 'ASSET_TELEMETRY_ATOMIC_UNSUPPORTED',  'message': 'Telemetry 配置在资产提交后由独立PG服务登记，当前批量模式不支持与资产行组成一个原子事务；请使用默认的逐行导入模式。',})
    conn = get_db_connection()
    batch_id = f"asset-import-{uuid.uuid4().hex[:12]}"
    try:
        now = _utc_now()
        created = skipped = 0
        any_rack_synced = False
        skipped_items, failed_items, row_results = [], [], []
        pending_hostname_sync, pending_librenms_enrollment, pending_snmp_identification, pending_telemetry_imports = [], [], [], []
        import_job_progress = None
        def _eligible_snmp_identification_items(imported_ids: set[str]) -> list[dict]:
            uniq: dict[str, dict] = {}
            for item in pending_snmp_identification:
                did = str(item.get('device_id') or '')
                if not did or (did not in imported_ids and not item.get('refresh_existing')):
                    continue
                cur = uniq.get(did)
                if cur is None or (cur.get('refresh_existing') and not item.get('refresh_existing')):
                    uniq[did] = item
            return list(uniq.values())
        def _import_one(body: AssetImportCreate, row_number: int) -> dict:
            nonlocal any_rack_synced
            _reject_disallowed_dcim_fields(body, has_dcim=has_dcim, row_number=row_number)
            _reject_disallowed_pilot_fields(body, is_ledger_only=is_ledger_only, row_number=row_number)
            if not is_ledger_only and body.web_profiles:
                _require_asset_protocol('web', required_module='pam', row_number=row_number, message='当前许可证未启用 pam 模块，不支持配置 Web 访问凭据。')
            if not is_ledger_only and body.remote_desktop_profiles:
                for _rd_profile in body.remote_desktop_profiles:
                    _require_asset_protocol(str(_rd_profile.protocol or '').strip().lower(), required_module='pam', row_number=row_number, message='当前许可证未启用 pam 模块，不支持配置远程桌面入口。')
            if body.telemetry_config and body.asset_type != 'network_device':
                raise HTTPException(status_code=422, detail={'code': 'ASSET_TELEMETRY_NETWORK_ONLY', 'message': '首发 Telemetry 配置只适用于华为或华三网络设备。', 'row': row_number, 'field': 'telemetry_config'})
            imported_hostname = str(body.hostname or '').strip()
            if not imported_hostname:
                try:
                    fallback = _validate_asset_ip_address(body.management_ip)
                except ValueError:
                    fallback = ''
                if not fallback:
                    raise HTTPException(status_code=422, detail={'code': 'ASSET_HOSTNAME_REQUIRED', 'message': '请填写主机名或有效管理IP', 'row': row_number, 'field': 'hostname'})
                imported_hostname = fallback
            body.hostname = imported_hostname
            if not is_ledger_only:
                _pre_resolve_credential(conn, body)
            snmp_profile_type = '' if is_ledger_only else _resolve_snmp_credential_binding(conn, body)
            declared_identity = {k: str(getattr(body, k) or '').strip() for k in ('vendor', 'platform', 'model')}
            requested_tag_ids = _resolve_asset_tag_ids(conn, body)
            requested_site = body.site_id
            try:
                body.site_id = resolve_canonical_site_id(conn, body.site_id)
            except ReservedSystemSiteError as exc:
                raise HTTPException(status_code=422, detail=_asset_import_site_error(body, row_number, requested_site, reason='reserved_system_site')) from exc
            except ValueError as exc:
                reason = 'unknown_site' if str(exc).startswith('Unknown CMDB site:') else 'invalid_site'
                raise HTTPException(status_code=422, detail=_asset_import_site_error(body, row_number, requested_site, reason=reason)) from exc
            _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
            asset_id = f"asset-{uuid.uuid4().hex[:12]}"
            body.platform = _normalize_asset_platform(body.vendor, body.platform, body.asset_type)
            asset_origin = body.asset_origin if body.asset_origin in ('new', 'legacy') else 'new'
            is_dumb = body.asset_type == 'dumb_device'
            legacy_prod = (not is_dumb) and (not is_ledger_only) and asset_origin == 'legacy' and body.lifecycle_status == 'production'
            if legacy_prod:
                _validate_legacy_prod(body, structured=True, row_number=row_number)
            duplicates = _find_asset_identity_duplicates(conn, body.model_dump())
            if duplicates:
                dup_device_id = ''
                dup_enroll = dup_snmp = dup_tele = None
                if has_monitoring and body.asset_type == 'network_device':
                    existing_ids = {str(i['existing_id']) for i in duplicates}
                    if len(existing_ids) == 1:
                        ex = conn.execute(
                            """SELECT pa.id AS asset_id, pa.asset_tag, pa.hostname,
                                      COALESCE(NULLIF(pa.vendor, ''), NULLIF(d.vendor, ''), '') AS asset_vendor,
                                      COALESCE(NULLIF(pa.platform, ''), NULLIF(d.platform, ''), '') AS asset_platform,
                                      COALESCE(NULLIF(pa.model, ''), NULLIF(d.model, ''), '') AS asset_model,
                                      COALESCE(NULLIF(pa.management_ip, ''), NULLIF(d.ip_address, '')) AS ip,
                                      COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''), '') AS snmp_credential_id,
                                      COALESCE(NULLIF(pa.snmp_port, 0), NULLIF(d.snmp_port, 0), 161) AS snmp_port,
                                      COALESCE(NULLIF(pa.snmp_community, ''), NULLIF(d.snmp_community, ''), '') AS snmp_community,
                                      COALESCE(NULLIF(profile.credential_type, ''), '') AS snmp_profile_type,
                                      COALESCE(d.snmp_collection_enabled, TRUE) AS snmp_collection_enabled, d.id AS device_id
                               FROM physical_assets pa JOIN devices d ON d.asset_id = pa.id
                               LEFT JOIN credentials profile ON profile.id = COALESCE(NULLIF(pa.snmp_credential_id, ''), NULLIF(d.snmp_credential_id, ''))
                               WHERE pa.id = ? AND pa.asset_type = 'network_device' LIMIT 1""",
                            (next(iter(existing_ids)),),
                        ).fetchone()
                        if ex:
                            dup_device_id = str(ex['device_id'])
                            req_cid, ex_cid = str(getattr(body, 'snmp_credential_id', '') or ''), str(ex['snmp_credential_id'] or '')
                            req_comm = str(getattr(body, 'snmp_community', '') or '').strip()
                            req_prof_set = bool(req_cid or req_comm)
                            if req_cid:
                                same_prof = req_cid == ex_cid
                            elif not ex_cid:
                                ex_comm = decrypt_credential(str(ex['snmp_community'] or ''))
                                same_prof = ex_comm is not None and str(ex_comm) == req_comm
                            else:
                                same_prof = False
                            req_ip, ex_ip = _norm_ip_key(body.management_ip), _norm_ip_key(ex['ip'])
                            same_ip = bool(req_ip) and req_ip == ex_ip
                            same_target = same_ip and int(body.snmp_port or 161) == int(ex['snmp_port'] or 161)
                            base_dup = {'device_id': dup_device_id, 'row': row_number, 'asset_tag': ex['asset_tag'] or body.asset_tag or '', 'hostname': ex['hostname'] or body.hostname or '', 'ip': ex['ip'] or body.management_ip or ''}
                            if body.telemetry_config:
                                req_tag, ex_tag = str(body.asset_tag or '').strip().casefold(), str(ex['asset_tag'] or '').strip().casefold()
                                if bool(req_tag) and req_tag == ex_tag and same_ip:
                                    pending_telemetry_imports.append({**base_dup, 'config': body.telemetry_config.model_dump(mode='json')})
                                else:
                                    dup_tele = {'status': 'failed', 'code': 'ASSET_TELEMETRY_TARGET_MISMATCH', 'message': 'Telemetry配置未应用：需要匹配已有资产编号和管理IP；资产导入规则不会改写已有资产身份。'}
                            ex_snmp_ok = bool(ex_cid or ex['snmp_community'])
                            if same_target and same_prof:
                                pending_librenms_enrollment.append(base_dup)
                            else:
                                dup_enroll = {'status': 'skipped_duplicate_profile_mismatch', 'message': '该行匹配到已有资产，导入规则不会修改其管理 IP、端口或 SNMP Profile；请在资产管理中编辑原资产后应用所选 Profile。'}
                            if not same_target:
                                skip_msg = '导入行的管理 IP 或 SNMP 端口与已登记资产不一致，未对该重复资产发起 SN 采集。'
                            elif not bool(ex['snmp_collection_enabled']):
                                skip_msg = '该设备已关闭 SNMP 采集，本次未读取整机 SN。'
                            elif not ex_snmp_ok:
                                skip_msg = '已登记资产没有可用的 SNMP Profile 或 Community，无法读取整机 SN。'
                            elif req_prof_set and not same_prof:
                                skip_msg = '导入行指定的 SNMP Profile 与已登记资产不一致；为避免用错凭据，本次未读取整机 SN。'
                            else:
                                skip_msg = ''
                            if not skip_msg:
                                pending_snmp_identification.append({**base_dup, 'refresh_existing': True, 'snmp_configured': True, 'declared_vendor': ex['asset_vendor'] or '', 'declared_platform': ex['asset_platform'] or '', 'declared_model': ex['asset_model'] or ''})
                            else:
                                dup_snmp = {'status': 'skipped', 'message': skip_msg, 'serial_sync': {'status': 'skipped', 'members_count': 0, 'message': skip_msg}}
                            pending_hostname_sync.append(base_dup)
                skipped_item = {
                    'row': row_number, 'asset_tag': body.asset_tag, 'hostname': body.hostname, 'reason': 'duplicate_identity',
                    'duplicate_fields': [i['field'] for i in duplicates], 'duplicate_labels': [i['label'] for i in duplicates],
                    'duplicate_values': [i['value'] for i in duplicates],
                    'existing_hostname': next((i['existing_hostname'] for i in duplicates if i['existing_hostname']), ''),
                }
                for k, v in (('device_id', dup_device_id), ('snmp_identification', dup_snmp), ('librenms_enrollment', dup_enroll), ('telemetry_setup', dup_tele)):
                    if v:
                        skipped_item[k] = v
                skipped_items.append(skipped_item)
                return {'status': 'skipped', **skipped_item}
            rack_ref = body.rack_id or body.rack
            if rack_ref:
                from services import rack_service
                if requested_site and requested_site != body.site_id:
                    if rack_service.resolve_site_record(conn, requested_site, allow_single_active_fallback=False)['id'] != body.site_id:
                        raise HTTPException(status_code=422, detail={'code': 'ASSET_SITE_AMBIGUOUS', 'message': '站点名称或编码有歧义，请填写唯一的站点编码。', 'row': row_number, 'field': 'site_id'})
                resolved_rack = rack_service.resolve_rack_reference(conn, rack_ref, site_id=body.site_id)
                if not resolved_rack:
                    raise HTTPException(status_code=422, detail={'code': 'ASSET_RACK_NOT_FOUND', 'message': f"站点内找不到机柜 {rack_ref}，请先导入机柜或核对柜名、柜编码。", 'row': row_number, 'field': 'rack'})
                if isinstance(_user, dict):
                    rack_scope_service.enforce_loaded_rack(_user, resolved_rack, 'update')
                if not body.site_id:
                    body.site_id = resolve_canonical_site_id(conn, resolved_rack['site_id'])
                    _enforce_asset_site_scope(conn, _user, body.site_id, 'create')
                body.rack_id, body.rack = resolved_rack['id'], resolved_rack['name']
            insert_params = _asset_insert_params(asset_id, body, now, asset_origin, legacy_prod, is_ledger_only=is_ledger_only)
            eff_lifecycle = insert_params[24]
            conn.execute(_ASSET_INSERT_SQL, insert_params)
            device_id = None
            if body.asset_type in ('network_device', 'server'):
                device_id = _create_linked_device(conn, asset_id, body, _user, has_monitoring=has_monitoring, is_ledger_only=is_ledger_only, lifecycle_status=eff_lifecycle)
                _sync_asset_tags(conn, asset_id, requested_tag_ids)
                if device_id and has_monitoring and body.telemetry_config:
                    pending_telemetry_imports.append({'device_id': device_id, 'row': row_number, 'asset_tag': body.asset_tag or '', 'hostname': body.hostname or '', 'config': body.telemetry_config.model_dump(mode='json')})
                if has_monitoring and body.asset_type == 'network_device' and device_id:
                    enrich = _build_enrichment_item(device_id, body, row=row_number)
                    if str(body.management_ip or '').strip():
                        pending_librenms_enrollment.append(enrich)
                        pending_snmp_identification.append({**enrich, 'snmp_configured': bool(snmp_profile_type or body.snmp_community), 'declared_vendor': declared_identity['vendor'], 'declared_platform': declared_identity['platform'], 'declared_model': declared_identity['model']})
                    else:
                        pending_hostname_sync.append(enrich)
                if legacy_prod:
                    _mark_legacy_prod_device(conn, device_id=device_id)
            if has_dcim:
                if _sync_rack_device_from_asset(conn, asset_id, body, _user):
                    any_rack_synced = True
            if not is_ledger_only:
                try:
                    replace_asset_web_profiles(conn, asset_id, body.web_profiles)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail={'code': 'ASSET_WEB_PROFILE_INVALID', 'message': str(exc), 'row': row_number, 'field': 'web_profiles'}) from exc
            rd_audit = []
            if not is_ledger_only and body.remote_desktop_profiles:
                from services.pam_remote_desktop import save_asset_profile
                for profile in body.remote_desktop_profiles:
                    try:
                        saved = save_asset_profile(conn, asset_id, profile.protocol, profile.model_dump(), str(_user.get('username') or ''))
                    except HTTPException as exc:
                        raise HTTPException(status_code=422, detail={'code': 'ASSET_REMOTE_DESKTOP_PROFILE_INVALID', 'message': exc.detail if isinstance(exc.detail, str) else '远程桌面配置无效，请检查协议、端口和凭据库 ID。', 'row': row_number, 'field': 'remote_desktop_profiles'}) from exc
                    rd_audit.append({'protocol': saved['protocol'], 'enabled': saved['enabled'], 'port': saved['port']})
            imported_row = conn.execute('SELECT * FROM physical_assets WHERE id = ?', (asset_id,)).fetchone()
            _audit_asset_event(
                conn, event_type='asset.import', summary='Physical asset imported', user=_user,
                asset_id=asset_id, target_name=body.hostname or body.asset_tag, after=imported_row,
                details={'asset_type': body.asset_type, 'source': 'batch_import', 'batch_id': batch_id, 'row': row_number, 'remote_desktop_profiles': rd_audit},
            )
            return {'status': 'created', 'row': row_number, 'asset_id': asset_id, 'device_id': device_id, 'hostname': body.hostname, 'asset_tag': body.asset_tag}
        for row_number, body in enumerate(items, start=1):
            if isinstance(body, AssetCreate) and not isinstance(body, AssetImportCreate):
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
                    conn.commit()
            except Exception as exc:
                if atomic:
                    conn.rollback()
                    safe_err = _safe_import_error(exc)
                    if isinstance(exc, HTTPException) and exc.status_code == 403:
                        raise HTTPException(status_code=403, detail={**safe_err, 'details': {'batch_id': batch_id, 'row': row_number, **safe_err}}) from exc
                    raise HTTPException(status_code=422, detail={'code': 'ASSET_IMPORT_ATOMIC_FAILED', 'message': '资产批量导入已回滚，未提交任何行。', 'details': {'batch_id': batch_id, 'row': row_number, **safe_err}}) from exc
                if detailed:
                    conn.execute(f'ROLLBACK TO SAVEPOINT {savepoint}')
                    conn.execute(f'RELEASE SAVEPOINT {savepoint}')
                    item = {'status': 'failed', 'row': row_number, 'asset_tag': body.asset_tag, 'hostname': body.hostname, **_safe_import_error(exc)}
                    failed_items.append(item)
                    row_results.append(item)
                    continue
                conn.rollback()
                raise
        conn.commit()
        if any_rack_synced:
            invalidate_read_cache('rack_page')
        active_ids = {str(i.get('device_id') or '') for i in row_results if i.get('status') in {'created', 'skipped'} and i.get('device_id')}
        imported_ids = {str(i.get('device_id') or '') for i in row_results if i.get('status') == 'created' and i.get('device_id')}
        pending_hostname_sync = [i for i in pending_hostname_sync if str(i.get('device_id') or '') in active_ids]
        pending_librenms_enrollment = [i for i in pending_librenms_enrollment if str(i.get('device_id') or '') in active_ids]
        pending_snmp_identification = _eligible_snmp_identification_items(imported_ids)
        pending_telemetry_imports = [i for i in pending_telemetry_imports if str(i.get('device_id') or '') in active_ids]
        telemetry_setup_results = _apply_telemetry_imports(pending_telemetry_imports, row_results, _user)
        queued_ids = sorted({str(i.get('device_id') or '') for i in (pending_hostname_sync + pending_librenms_enrollment + pending_snmp_identification) if str(i.get('device_id') or '')})
        if queued_ids:
            disabled_ids = {str(r['id']) for r in conn.execute(
                f"SELECT id FROM devices WHERE id IN ({','.join('?' for _ in queued_ids)}) AND COALESCE(snmp_collection_enabled, TRUE) = FALSE",
                queued_ids,
            ).fetchall()}
            pending_hostname_sync = [i for i in pending_hostname_sync if str(i.get('device_id') or '') not in disabled_ids]
            pending_librenms_enrollment = [i for i in pending_librenms_enrollment if str(i.get('device_id') or '') not in disabled_ids]
            pending_snmp_identification = [i for i in pending_snmp_identification if str(i.get('device_id') or '') not in disabled_ids]
        def _finish_import_post_commit() -> dict:
            nonlocal pending_hostname_sync, pending_librenms_enrollment, pending_snmp_identification
            import asyncio as _aio
            imp_ids = {str(i.get('device_id') or '') for i in row_results if i.get('status') == 'created' and i.get('device_id')}
            pending_snmp_identification = _eligible_snmp_identification_items(imp_ids)
            ident_ids = {str(i.get('device_id') or '') for i in pending_snmp_identification}
            pending_hostname_sync = [i for i in pending_hostname_sync if str(i.get('device_id') or '') not in ident_ids]
            if import_job_progress is not None:
                try:
                    for lst, stage in ((pending_librenms_enrollment, 'enrollment'), (pending_hostname_sync, 'hostname'), (pending_snmp_identification, 'identification')):
                        for it in lst:
                            import_job_progress.expect(it.get('device_id'), stage)
                    import_job_progress.start()
                except Exception:
                    logger.warning('Asset import job %s could not start', batch_id, exc_info=True)
            if pending_librenms_enrollment:
                from services.librenms_enrollment_service import enroll_imported_network_device
            if pending_snmp_identification:
                from services.snmp_import_identification_service import identify_imported_device, sync_imported_device_chassis_serials
            enrollments = {}
            for it in pending_librenms_enrollment:
                group = enrollments.setdefault(it['device_id'], {**it, 'rows': []})
                group['rows'].append(it.get('row'))
            hosts = {it['device_id']: it for it in pending_hostname_sync}
            identities = {it['device_id']: it for it in pending_snmp_identification}
            librenms_results, hostname_results, snmp_id_results = [], [], []

            async def _enrich_batch():
                # Preserve per-device dependencies without a barrier between whole stages.
                queue = iter(dict.fromkeys([*enrollments, *hosts, *identities]))
                probes = _aio.Semaphore(12)
                model_probes = _aio.Semaphore(_import_model_probe_concurrency())
                host_probes = _aio.Semaphore(10)
                progress_lock = _aio.Lock()

                async def record(did, stage, ok, detail=None):
                    if import_job_progress is None:
                        return
                    async with progress_lock:
                        try:
                            await _aio.to_thread(import_job_progress.record, did, stage, ok, detail=detail)
                        except Exception:
                            logger.warning('Import job progress unavailable for %s', did, exc_info=True)

                async def worker():
                    for did in queue:
                        if did in enrollments:
                            it = enrollments[did]
                            try:
                                r = await enroll_imported_network_device(did, actor=_user)
                                er = {**it, 'status': str(r.get('status') or 'api_failed'),
                                      'message': str(r.get('message') or ''), 'profile_applied': bool(r.get('profile_applied'))}
                            except Exception as exc:
                                logger.warning('Import enrollment failed for %s (%s)', did, type(exc).__name__)
                                er = {**it, 'status': 'api_failed', 'message': '纳管失败，已保留资产', 'profile_applied': False}
                            librenms_results.append(er)
                            await record(did, 'enrollment', er['status'] in _IMPORT_ENROLLMENT_OK_STATUSES)
                        if did in hosts:
                            it = hosts[did]
                            try:
                                hr = await _sync_imported_hostname_one(it, host_probes)
                            except Exception as exc:
                                logger.warning('Import hostname failed for %s (%s)', did, type(exc).__name__)
                                hr = {**it, 'status': 'failed', 'error': '主机名同步失败'}
                            hostname_results.append(hr)
                            await record(did, 'hostname', hr['status'] == 'synced', {
                                'row': it.get('row'), 'hostname_status': hr['status'], 'model_status': 'skipped',
                                'hostname': hr.get('hostname') if hr['status'] == 'synced' else '',
                            })
                        if did not in identities:
                            continue
                        it = identities[did]
                        existing = it.get('refresh_existing')
                        try:
                            if existing:
                                out = await sync_imported_device_chassis_serials(it, probes, model_probes)
                            else:
                                out = await identify_imported_device(it, probes, model_probes,
                                    user=_user if isinstance(_user, dict) else None, auto_bind_platform=True)
                            if not isinstance(out, dict):
                                raise ValueError('Missing identification result')
                        except Exception as exc:
                            logger.warning('Import identity failed for %s (%s)', did, type(exc).__name__)
                            out = {**{k: it.get(k) for k in ('device_id','row','asset_tag','hostname','ip')},
                                   'status': 'identification_failed', 'message': 'SNMP 身份识别失败，资产已保存'}
                        if not existing:
                            hres = out.get('hostname_sync') or {'status': 'failed', 'error': '主机名同步未完成'}
                            hostname_results.append({**it, **hres, 'previous_hostname': hres.get('previous_hostname') or it.get('hostname') or ''})
                            if out.get('status') == 'identified':
                                try:
                                    out['rack_sync'] = await _aio.to_thread(_sync_enriched_asset_rack_device, it, _user)
                                except Exception:
                                    logger.warning('Rack sync failed for %s', did, exc_info=True)
                                    out['rack_sync'] = {'status': 'failed'}
                        snmp_id_results.append({k: v for k, v in out.items() if k != 'hostname_sync'})
                        detail = None if existing else _import_sync_detail(it, out)
                        await record(did, 'identification', _import_identity_result_ok(it, out), detail)
                await _aio.gather(*(worker() for _ in range(12)))

            if enrollments or hosts or identities:
                _aio.run(_enrich_batch())
            for results in (librenms_results, hostname_results, snmp_id_results):
                results.sort(key=lambda i: int(i.get('row') or 0))
            enr_by_row = {int(rn): er for er in librenms_results for rn in er['rows'] if rn is not None}
            for rr in row_results:
                if er := enr_by_row.get(int(rr.get('row') or 0)):
                    rr['librenms_enrollment'] = {k: er[k] for k in ('status', 'message', 'profile_applied')}
            host_by_dev = {i['device_id']: i for i in hostname_results}
            ident_by_dev = {i['device_id']: i for i in snmp_id_results}
            for rr in row_results:
                did = rr.get('device_id')
                hr = host_by_dev.get(did)
                if hr:
                    rr['hostname_sync'] = {'status': hr['status'], 'hostname': hr.get('hostname') or '', 'error': hr.get('error') or ''}
                    if hr['status'] == 'synced':
                        rr['hostname'] = hr['hostname']
                ir = ident_by_dev.get(did)
                if ir:
                    rr['snmp_identification'] = {
                        k: ir.get(k) for k in (
                            'status', 'message', 'detected_vendor', 'detected_platform', 'detected_model', 'synced_model',
                            'model_source', 'identity_source', 'rack_sync', 'platform_binding_status',
                            'platform_profile_id', 'platform_profile_name', 'platform_binding_message', 'serial_sync',
                        ) if ir.get(k) is not None
                    }
            if created > 0:
                _trigger_asset_monitoring_sync()
            host_fails = [i for i in hostname_results if i['status'] != 'synced']
            enr_fails = [i for i in librenms_results if i['status'] not in (_ENROLLMENT_SUCCESS_STATUSES | {'local_snmp'})]
            enr_items = []
            for rr in row_results:
                rn = int(rr.get('row') or 0)
                if not rn or str(getattr(items[rn - 1], 'asset_type', '') or '') != 'network_device':
                    continue
                er, rs = rr.get('librenms_enrollment') or {}, str(rr.get('status') or '')
                default_st = 'not_attempted_import_failed' if rs == 'failed' else 'skipped' if rs == 'skipped' else 'not_attempted'
                enr_items.append({
                    'row': rn, 'device_id': rr.get('device_id') or '', 'asset_tag': rr.get('asset_tag') or '',
                    'hostname': rr.get('hostname') or '', 'ip': str(getattr(items[rn - 1], 'management_ip', '') or ''),
                    'asset_status': rs, 'status': er.get('status') or default_st,
                    'message': er.get('message') or rr.get('message') or '', 'profile_applied': bool(er.get('profile_applied')),
                })
            ident_cnt = sum(1 for i in snmp_id_results if i.get('status') == 'identified')
            return {
                'created': created, 'skipped': skipped, 'skipped_items': skipped_items,
                'hostname_sync': {'total': len(hostname_results), 'succeeded': len(hostname_results) - len(host_fails), 'failed': len(host_fails), 'failed_items': host_fails},
                'librenms_enrollment': {'total': len(librenms_results), 'succeeded': sum(1 for i in librenms_results if i['status'] in _ENROLLMENT_SUCCESS_STATUSES), 'local_snmp': sum(1 for i in librenms_results if i['status'] == 'local_snmp'), 'failed': len(enr_fails), 'failed_items': enr_fails, 'items': enr_items},
                'snmp_identification': {'total': len(snmp_id_results), 'identified': ident_cnt, 'unresolved': len(snmp_id_results) - ident_cnt, 'items': snmp_id_results},
                'telemetry_setup': _telemetry_summary(telemetry_setup_results),
            }
        has_net_work = has_monitoring and bool(pending_hostname_sync or pending_librenms_enrollment or pending_snmp_identification)
        if background_tasks is not None and (has_net_work or (has_monitoring and created > 0)):
            def _run_bg() -> None:
                try:
                    bg_resp = _finish_import_post_commit()
                except Exception as exc:
                    logger.exception('Asset import post-commit enrichment failed for batch %s', batch_id)
                    _fail_import_job(import_job_progress, batch_id, exc); return
                _finish_import_job(import_job_progress, batch_id, bg_resp)
            background_tasks.add_task(_run_bg)
            p_host_ids = {str(i.get('device_id') or '') for i in pending_hostname_sync} | {str(i.get('device_id') or '') for i in pending_snmp_identification if not i.get('refresh_existing')}
            p_enr_map = {str(i.get('device_id') or ''): i for i in pending_librenms_enrollment}
            p_snmp_map = {str(i.get('device_id') or ''): i for i in pending_snmp_identification}
            for rr in row_results:
                did = str(rr.get('device_id') or '')
                if not did:
                    continue
                if did in p_host_ids:
                    rr['hostname_sync'] = {'status': 'pending', 'hostname': '', 'error': ''}
                if did in p_enr_map:
                    rr['librenms_enrollment'] = {'status': 'pending', 'message': '后台纳管处理中', 'profile_applied': False}
                if did in p_snmp_map:
                    ref = p_snmp_map[did].get('refresh_existing')
                    rr['snmp_identification'] = {
                        'status': 'pending', 'message': '重复资产将使用现有 SNMP 配置重新采集整机 SN' if ref else 'SNMP 识别将在后台继续',
                        **({'serial_sync': {'status': 'pending', 'members_count': 0, 'message': '正在按实体关系采集机框及堆叠成员 SN'}} if ref else {}),
                    }
            p_host_cnt = len(p_host_ids - {''})
            p_enr_items, p_snmp_items = list(p_enr_map.values()), list(p_snmp_map.values())
            enrichment_pending = bool(p_host_cnt or p_enr_items or p_snmp_items)
            import_job_batch_id = None
            if enrichment_pending:
                import_job_batch_id = _create_import_job(_user, batch_id, total=len((p_host_ids | set(p_enr_map) | set(p_snmp_map)) - {''}))
                if import_job_batch_id:
                    try:
                        from services.asset_import_job_service import ImportJobProgress
                        import_job_progress = ImportJobProgress(import_job_batch_id)
                    except Exception:
                        logger.warning('Asset import job tracker unavailable for batch %s', batch_id, exc_info=True)
            response = {
                'created': created, 'skipped': skipped, 'skipped_items': skipped_items, 'enrichment_pending': enrichment_pending,
                'hostname_sync': {'total': p_host_cnt, 'succeeded': 0, 'failed': 0, 'pending': p_host_cnt, 'failed_items': []},
                'librenms_enrollment': {'total': len(p_enr_items), 'succeeded': 0, 'local_snmp': 0, 'failed': 0, 'pending': len(p_enr_items), 'failed_items': [], 'items': [{'device_id': i.get('device_id'), 'row': i.get('row'), 'hostname': i.get('hostname') or '', 'ip': i.get('ip') or '', 'status': 'pending'} for i in p_enr_items]},
                'snmp_identification': {'total': len(p_snmp_items), 'identified': 0, 'unresolved': 0, 'pending': len(p_snmp_items), 'items': [{'device_id': i.get('device_id'), 'row': i.get('row'), 'asset_tag': i.get('asset_tag') or '', 'hostname': i.get('hostname') or '', 'ip': i.get('ip') or '', 'status': 'pending', 'message': 'SNMP 识别将在后台继续'} for i in p_snmp_items]},
                'telemetry_setup': _telemetry_summary(telemetry_setup_results),
            }
            response.update(_import_job_response_fields(import_job_batch_id))
        else:
            response = _finish_import_post_commit()
            response.update(_import_job_response_fields(None))
        if detailed or atomic:
            response.update({'batch_id': batch_id, 'atomic': atomic, 'failed': len(failed_items), 'failed_items': failed_items, 'results': row_results})
        return response
    finally:
        conn.close()

@router.get("/assets/{asset_id}/verify")
def verify_asset_connectivity(asset_id: str, _user=require_role("Operator")):
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_monitoring:
        _raise_module_disabled('monitoring', message='当前许可证未启用 monitoring 模块，不支持连通性探测。')
    conn = get_db_connection()
    slot_acquired = False
    try:
        asset_row = conn.execute('SELECT pa.*, s.tenant_id AS site_tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE pa.id = ?', (asset_id,)).fetchone()
        if not asset_row:
            raise HTTPException(status_code=404, detail="Asset not found")
        _enforce_asset_row_scope(_user, asset_row, 'verify')
        asset = dict(asset_row); ip = asset.get('management_ip')
        if not ip:
            _audit_asset_event(conn, event_type='asset.connectivity_verify', summary='Asset connectivity verification rejected: no management IP', user=_user, asset_id=asset_id, target_name=asset.get('hostname') or asset_id, status='failure', details={'reason': 'missing_management_ip'})
            conn.commit()
            return {"success": False, "error": "No management IP configured", "ping": False, "ssh": False}
        ip = _validate_connectivity_target(ip)
        from services.connection_profile import resolve_ssh_port
        try:
            ssh_port = _validate_connectivity_port(resolve_ssh_port(asset))
        except HTTPException:
            raise
        except Exception as exc:
            raise _connectivity_http_error('CONNECTIVITY_PORT_INVALID', '资产的 SSH 管理端口配置无效。') from exc
        _acquire_connectivity_slot(asset_id); slot_acquired = True
        results = {"ping": False, "ssh": False, "latency": 0, "ssh_error": None, "ping_error": None}
        try:
            latency = ping3.ping(ip, timeout=_CONNECTIVITY_TIMEOUT_SECONDS)
            if latency is not None and latency is not False:
                results["ping"], results["latency"] = True, round(latency * 1000, 2)
            else:
                results["ping_error"] = "Ping timeout"
        except Exception:
            results["ping_error"] = "Ping failed or timed out"
        try:
            with socket.create_connection((ip, ssh_port), timeout=_CONNECTIVITY_TIMEOUT_SECONDS):
                results["ssh_port_open"] = True
        except Exception:
            results["ssh_port_open"], results["ssh_error"] = False, "SSH port closed or unreachable"
            _audit_asset_event(conn, event_type='asset.connectivity_verify', summary='Asset connectivity verification completed', user=_user, asset_id=asset_id, target_name=asset.get('hostname') or asset_id, status='failure', details={'target': ip, 'port': ssh_port, 'ping': bool(results.get('ping')), 'ssh_port_open': False})
            conn.commit(); return results
        ssh_profile, username, password = normalize_ssh_algorithm_profile(asset.get('ssh_algorithm_profile')), asset.get('username'), (decrypt_credential(asset['password']) if asset.get('password') else '')
        platform = 'linux' if asset['asset_type'] == 'server' else _platform_from_vendor(asset['vendor'], asset['asset_type'])
        if (not username or not password) and (dev := conn.execute('SELECT * FROM devices WHERE asset_id = ?', (asset_id,)).fetchone()):
            device = dict(dev); ssh_profile = normalize_ssh_algorithm_profile(device.get('ssh_algorithm_profile') or ssh_profile)
            screds = resolve_collector_credentials(device, ssh_role='normal')['ssh']
            username, password = str(screds['username'] or ''), str(screds['password'] or '')
            platform = 'linux' if asset['asset_type'] == 'server' else dev['platform']
        if username and password:
            try:
                import platform as platform_module
                if asset['asset_type'] == 'server':
                    import paramiko
                    client = paramiko.SSHClient(); client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                    try:
                        client.connect(hostname=ip, username=username, password=password, port=ssh_port, timeout=_CONNECTIVITY_SSH_TIMEOUT_SECONDS, **build_paramiko_compatibility_kwargs(ssh_profile))
                        results["ssh"], results["ssh_summary"] = True, "SSH 登录验证成功 (直接认证通过)"
                    finally:
                        client.close()
                else:
                    dev_cfg = {"host": ip, "port": ssh_port, "auth_username": username, "auth_password": password, "platform": platform or "linux", "auth_strict_key": False, "timeout_socket": _CONNECTIVITY_SSH_TIMEOUT_SECONDS, "timeout_transport": _CONNECTIVITY_SSH_TIMEOUT_SECONDS}
                    dev_cfg.update({'transport': 'paramiko', 'transport_options': {'paramiko_open_options': {**build_paramiko_compatibility_kwargs(ssh_profile)}}} if platform_module.system() == 'Windows' else {'transport_options': {'open_cmd': build_system_ssh_open_cmd(ssh_profile)}})
                    with Scrapli(**dev_cfg):
                        results["ssh"], results["ssh_summary"] = True, f"SSH 登录验证成功 ({platform} 提示符已捕获)"
            except Exception as e:
                err_str = str(e); logger.error(f"Asset verification failed for {ip}: {err_str}", exc_info=True)
                ec = get_ssh_error_code(err_str)
                results["ssh_error"] = {"ssh_authentication_failed": "认证失败：用户名或密码错误，或服务器禁用了密码登录", "ssh_transport_timeout": "连接超时：网络不通或 SSH 服务未响应"}.get(ec, "连接未建立：请检查 IP 和端口" if 'ScrapliConnectionNotOpened' in err_str else "服务内部异常，请联系管理员查看后端日志")
        else:
            results["ssh_error"] = "No credentials provided for login test"
        _audit_asset_event(conn, event_type='asset.connectivity_verify', summary='Asset connectivity verification completed', user=_user, asset_id=asset_id, target_name=asset.get('hostname') or asset_id, status='success' if results.get('ping') or results.get('ssh_port_open') else 'failure', details={'target': ip, 'port': ssh_port, 'ping': bool(results.get('ping')), 'ssh_port_open': bool(results.get('ssh_port_open')), 'ssh': bool(results.get('ssh'))})
        return results
    finally:
        conn.close()
        if slot_acquired:
            _CONNECTIVITY_SEMAPHORE.release()
TAKEOVER_CONCURRENCY = int(os.environ.get('TAKEOVER_CONCURRENCY', '10'))
TAKEOVER_MAX_LIMIT = 100

def _rotate_asset_to_production(dev_id: str, a_id: str, old_lc: str) -> bool:
    _has_mon, has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_pam:
        return False
    try:
        from services.password_rotation_service import rotate_password
        with closing(get_db_connection()) as conn:
            state = conn.execute('SELECT auth_model, hostname FROM devices WHERE id = ?', (dev_id,)).fetchone()
        hostname = state['hostname'] if state else dev_id
        roles = [('admin', '特权')] + ([('normal', '普通')] if state and state['auth_model'] == 'dual' else [])
        for role, label in roles:
            res = rotate_password(dev_id, role=role)
            if not res or not res.get('success'):
                raise RuntimeError(f"{label}账号改密失败: {res.get('message') if res else '连接超时'}")
        with closing(get_db_connection()) as conn:
            conn.execute("UPDATE devices SET rotation_status = 'completed', onboarding_status = 'active', lifecycle_status = 'production', status = 'online', is_managed = 1, takeover_error = '' WHERE id = ?", (dev_id,))
            tag_service.sync_device_status_tag(conn, dev_id, 'online')
            conn.execute("UPDATE physical_assets SET lifecycle_status = 'production', is_managed = 1, takeover_error = '' WHERE id = ?", (a_id,))
            conn.commit()
        return True
    except Exception as exc:
        err_msg = str(exc)
        logger.error(f"[Takeover] FAILED for {dev_id}: {err_msg}")
        try:
            with closing(get_db_connection()) as conn:
                conn.execute("UPDATE devices SET rotation_status = 'failed', lifecycle_status = ?, takeover_error = ? WHERE id = ?", (old_lc, err_msg, dev_id))
                conn.execute('UPDATE physical_assets SET lifecycle_status = ?, takeover_error = ? WHERE id = ?', (old_lc, err_msg, a_id))
                conn.commit()
        except Exception:
            logger.error("[Takeover] Could not persist failure for %s", dev_id)
        return False

def _run_batch_takeover(tasks: list[dict]):
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=TAKEOVER_CONCURRENCY) as ex:
        ok = sum(ex.map(lambda t: _rotate_asset_to_production(t['dev_id'], t['a_id'], t['old_lc']), tasks))
    logger.info(f"[Batch Takeover] Done - {ok} succeeded, {len(tasks) - ok} failed in {round(time.time() - t0, 2)}s.")

@router.post('/assets/takeover/batch')
def batch_takeover(body: BatchTakeoverRequest, _user=require_role("Administrator")):
    _has_mon, has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_pam:
        _raise_module_disabled('pam', message='当前许可证未启用 pam 模块，不支持批量口令上收。')
    if len(body.asset_ids) > TAKEOVER_MAX_LIMIT:
        raise HTTPException(status_code=400, detail=f'批量上收的设备数量超过上限（最多支持 {TAKEOVER_MAX_LIMIT} 台设备）')
    asset_ids = list(body.asset_ids)
    unique_ids = list(dict.fromkeys(asset_ids))
    results_slots: list[dict | None] = [None] * len(asset_ids)
    ready: list[tuple[int, str, str, object, str, str]] = []
    tasks = []
    with closing(get_db_connection()) as conn:
        assets_by_id: dict[str, dict] = {}
        devices_by_asset_id: dict[str, dict] = {}
        creds_by_id: dict[str, dict] = {}
        ref_counts_by_cid: dict[str, int] = {}
        if unique_ids:
            ph = ','.join('?' for _ in unique_ids)
            for r in conn.execute(
                f'SELECT pa.id, pa.lifecycle_status, pa.site_id, s.tenant_id AS site_tenant_id '
                f'FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id '
                f'WHERE pa.id IN ({ph})',
                unique_ids,
            ).fetchall():
                rd = dict(r)
                assets_by_id[str(rd['id'])] = rd
            for dr in conn.execute(
                f'SELECT id, asset_id, hostname, ip_address, credential_id, admin_credential_id '
                f'FROM devices WHERE asset_id IN ({ph})',
                unique_ids,
            ).fetchall():
                dd = dict(dr)
                aid_key = str(dd['asset_id'])
                if aid_key not in devices_by_asset_id:
                    devices_by_asset_id[aid_key] = dd
            cred_ids = list(dict.fromkeys(
                str(cid)
                for dd in devices_by_asset_id.values()
                for cid in (dd.get('credential_id'), dd.get('admin_credential_id'))
                if cid
            ))
            if cred_ids:
                cph = ','.join('?' for _ in cred_ids)
                for cr in conn.execute(
                    f'SELECT id, credential_name, account_role FROM credentials WHERE id IN ({cph})',
                    cred_ids,
                ).fetchall():
                    cd = dict(cr)
                    creds_by_id[str(cd['id'])] = cd
                unbound_cids = [
                    cid for cid in cred_ids
                    if cid in creds_by_id
                    and str((creds_by_id[cid]).get('account_role') or 'unbound').strip().lower() == 'unbound'
                ]
                if unbound_cids:
                    uph = ','.join('?' for _ in unbound_cids)
                    for rr in conn.execute(
                        'SELECT cid, COUNT(*) AS cnt FROM ('
                        f'SELECT id, credential_id AS cid FROM devices WHERE credential_id IN ({uph}) '
                        'UNION '
                        f'SELECT id, admin_credential_id AS cid FROM devices WHERE admin_credential_id IN ({uph})'
                        ') refs GROUP BY cid',
                        unbound_cids + unbound_cids,
                    ).fetchall():
                        ref_counts_by_cid[str(rr['cid'])] = int(rr['cnt'] or 0)
        for idx, asset_id in enumerate(asset_ids):
            try:
                row = assets_by_id.get(str(asset_id))
                if not row:
                    raise HTTPException(status_code=404, detail='Asset not found')
                _enforce_asset_row_scope(_user, row, 'update')
                drow = devices_by_asset_id.get(str(asset_id))
                if not drow:
                    raise HTTPException(status_code=404, detail='Linked device not found')
                dev_id, hostname = drow['id'], drow['hostname']
                shared_ids, shared_names = [], []
                for cid in (v for v in (drow['credential_id'], drow['admin_credential_id']) if v):
                    crow = creds_by_id.get(str(cid))
                    if credential_is_shared(
                        conn,
                        cid,
                        crow if crow is not None else {},
                        device_hostname=hostname,
                        reference_count=ref_counts_by_cid.get(str(cid)),
                    ):
                        shared_ids.append(cid)
                        if crow:
                            shared_names.append(str(crow['credential_name'] or cid))
                if shared_ids:
                    results_slots[idx] = {'id': asset_id, 'status': 'blocked_credential', 'hostname': hostname, 'management_ip': drow['ip_address'] or '', 'credential_id': drow['credential_id'] if drow['credential_id'] in shared_ids else '', 'admin_credential_id': drow['admin_credential_id'] if drow['admin_credential_id'] in shared_ids else '', 'credential_name': '、'.join(shared_names), 'message': '该设备已绑定凭据，不能执行批量口令上收；请从凭据中心发起密码同步'}
                    continue
                ready.append((idx, asset_id, dev_id, row['lifecycle_status'], hostname, drow['ip_address'] or ''))
            except HTTPException as e:
                results_slots[idx] = {'id': asset_id, 'status': 'error', 'message': str(e.detail)}
            except Exception as e:
                results_slots[idx] = {'id': asset_id, 'status': 'error', 'message': str(e)}
    for idx, asset_id, dev_id, old_lc, hostname, ip_addr in ready:
        try:
            update_asset(asset_id, AssetUpdate(lifecycle_status='production'), run_bg_rotate=False, _user=_user)
            tasks.append({'dev_id': dev_id, 'a_id': asset_id, 'old_lc': old_lc, 'hostname': hostname})
            results_slots[idx] = {'id': asset_id, 'status': 'triggered', 'hostname': hostname, 'management_ip': ip_addr, 'message': 'Takeover process started in background'}
        except HTTPException as e:
            results_slots[idx] = {'id': asset_id, 'status': 'error', 'message': str(e.detail)}
        except Exception as e:
            results_slots[idx] = {'id': asset_id, 'status': 'error', 'message': str(e)}
    results = [item for item in results_slots if item is not None]
    if tasks:
        threading.Thread(target=_run_batch_takeover, args=(tasks,), daemon=True).start()
    return {
        'results': results,
        'triggered_count': sum(1 for i in results if i['status'] == 'triggered'),
        'blocked_count': sum(1 for i in results if i['status'] == 'blocked_credential'),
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

def _check_stack_member_update(conn, member_id: str, user) -> None:
    member = conn.execute('SELECT id, asset_id FROM asset_stack_members WHERE id = ?', (member_id,)).fetchone()
    if not member:
        raise HTTPException(status_code=404, detail=f'Stack member not found: {member_id}')
    _load_scoped_asset(conn, str(member['asset_id']), user, 'update')

def _stack_audit_context(user) -> dict:
    return {'actor_username': user.get('username', ''), 'actor_role': user.get('role', '')}

@contextmanager
def _stack_member_write(conn):
    try:
        yield
        conn.commit()
    except LookupError as exc:
        conn.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        conn.rollback()
        msg = str(exc)
        raise HTTPException(status_code=409 if any(k in msg.lower() for k in ('already', 'duplicate', 'conflict', '已存在')) else 422, detail=msg) from exc
    invalidate_read_cache('rack_page')

@router.get('/assets/{asset_id}/stack-members')
def api_list_stack_members(asset_id: str, include_history: bool = Query(default=False), user=require_role("Viewer")):
    from services.stack_member_service import list_stack_members
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, user, 'view')
        return {'items': list_stack_members(asset_id, include_history=include_history, conn=conn)}

@router.post('/assets/{asset_id}/stack-members', status_code=201)
def api_create_stack_member(asset_id: str, body: StackMemberCreate, user=require_role("Operator")):
    from services.stack_member_service import create_stack_member
    with closing(get_db_connection()) as conn:
        asset_row = _load_scoped_asset(conn, asset_id, user, 'update')
        tid = str(asset_row['site_tenant_id'] or '').strip() or tenant_id_for_write(user=user)
        with _stack_member_write(conn):
            return create_stack_member(asset_id, member_number=body.member_number, serial_number=body.serial_number, physical_asset_tag=body.physical_asset_tag, model=body.model, u_height=body.u_height, role=body.role, notes=body.notes, tenant_id=tid, audit_context=_stack_audit_context(user), conn=conn)

@router.patch('/assets/stack-members/{member_id}')
def api_update_stack_member(member_id: str, body: StackMemberUpdate, user=require_role("Operator")):
    from services.stack_member_service import update_stack_member
    with closing(get_db_connection()) as conn:
        _check_stack_member_update(conn, member_id, user)
        with _stack_member_write(conn):
            return update_stack_member(member_id, audit_context=_stack_audit_context(user), conn=conn, **body.model_dump(exclude_unset=True))

@router.post('/assets/stack-members/import-preview')
def api_preview_stack_member_import(body: StackMemberImportRequest, user=require_role("Operator")):
    from services.stack_member_service import preview_stack_member_import
    return preview_stack_member_import([r.model_dump() for r in body.rows], tenant_id=tenant_id_for_write(user=user))

def _run_stack_op(fn):
    try:
        result = fn()
        invalidate_read_cache('rack_page')
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.post('/assets/stack-members/import-commit', status_code=201)
def api_commit_stack_member_import(body: StackMemberImportRequest, user=require_role("Operator")):
    from services.stack_member_service import commit_stack_member_import
    return _run_stack_op(lambda: commit_stack_member_import([r.model_dump() for r in body.rows], tenant_id=tenant_id_for_write(user=user), audit_context=_stack_audit_context(user)))

@router.post('/assets/{asset_id}/stack-members/reconcile-snmp')
def api_reconcile_stack_members(asset_id: str, user=require_role("Operator")):
    has_monitoring, _has_pam, _has_dcim, _ledger = _asset_license_flags()
    if not has_monitoring:
        _raise_module_disabled('monitoring', message='当前许可证未启用 monitoring 模块，不支持堆叠成员 SNMP 核对。')
    from services.stack_member_service import reconcile_stack_members_with_snmp
    with closing(get_db_connection()) as conn:
        _load_scoped_asset(conn, asset_id, user, 'update')
    result = reconcile_stack_members_with_snmp(asset_id)
    invalidate_read_cache('rack_page')
    return result

@router.post('/assets/stack-members/{member_id}/replace')
def api_replace_stack_member(member_id: str, body: StackMemberReplaceRequest, user=require_role("Operator")):
    from services.stack_member_service import replace_stack_member
    with closing(get_db_connection()) as conn:
        _check_stack_member_update(conn, member_id, user)
    return _run_stack_op(lambda: replace_stack_member(member_id, new_serial_number=body.new_serial_number, new_physical_asset_tag=body.new_physical_asset_tag, new_model=body.new_model, notes=body.notes, transfer_placement=body.transfer_placement, audit_context=_stack_audit_context(user)))
